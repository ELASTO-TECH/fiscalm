"use client";
// "Încarcă bon sau factură": receipt photos and invoice PDFs from this device, straight into the company's receipts
// through api/document-upload, in the batches the Bondrop page sends. On a phone the browser offers the camera too.
import { useContext, useEffect, useRef, useState } from "react";
import { SESSION_CHANGED, SESSION_ENDED, postDocuments } from "@/lib/api";
import { nOf } from "@/lib/format";
import { href } from "@/lib/nav";
import { batches, checkFile, failure } from "@/lib/upload";
import { isAll, type Co } from "@/lib/types";
import { Button } from "./Controls";
import { IdentityContext, useApp, useCan, type Ctx } from "./context";
import { ChooseFirm, choiceName } from "./FirmScope";
import { I, targetOf } from "./ui";

export const UPLOAD_LABEL = "Încarcă bon sau factură";
const SKIPPED = "Doar fotografii și PDF-uri de cel mult 15 MB.";
const BUSY = "S-au încărcat multe fișiere în ultima oră. Încearcă din nou mai târziu.";

async function checkFiles(chosen: File[]) {
  const ok: File[] = [];
  let unreadable = 0;
  let skipped = "";
  for (const file of chosen) {
    const status = await checkFile(file);
    if (status === "ready") ok.push(file);
    else if (status === "unreadable") unreadable++;
    else skipped = SKIPPED;
  }
  const warning = unreadable ? nOf(unreadable, "Un fișier nu s-a putut citi. Încarcă-l din nou.",
    "fișiere nu s-au putut citi. Încarcă-le din nou.") : "";
  return { ok, warning: [skipped, warning].filter(Boolean).join(" ") };
}

/** Stop between batches if the account changed or the owner unmounted. A page owns its own button,
 * while the signed-in app owns the Adaugă transfer even while a new company is loading. */
function useUploadSession(route: Ctx["route"] | undefined) {
  const account = useContext(IdentityContext)?.identity.me.id ?? "";
  const now = useRef({ account, route, mounted: true });
  useEffect(() => { Object.assign(now.current, { account, route }); }, [account, route]);
  useEffect(() => {
    const current = now.current;
    current.mounted = true;
    return () => { current.mounted = false; };
  }, []);
  const pickedFirmRef = useRef<{ co: Co; account: string } | null>(null); // the firm picked under Toate firmele, by whom
  useEffect(() => { // a session change here or in another tab forgets the pick, even before this tab reads the new account
    const forget = (e: Event) => { if (!(e instanceof StorageEvent) || e.key === SESSION_CHANGED || e.key === null) pickedFirmRef.current = null; };
    window.addEventListener("storage", forget);
    window.addEventListener(SESSION_ENDED, forget);
    return () => { window.removeEventListener("storage", forget); window.removeEventListener(SESSION_ENDED, forget); };
  }, []);
  return { now, account, pickedFirmRef };
}

async function sendBatches(co: Co, chosen: File[], over: () => boolean, tx?: string) {
  const { ok, warning } = await checkFiles(chosen);
  const added: string[] = [];
  let known = 0, refused: number | null = null, why = "";
  for (const batch of batches(tx ? ok.slice(0, 1) : ok)) {
    if (over()) return;
    const r = await postDocuments(co, batch, tx);
    if (r.status !== 200) { refused = r.status; why = r.message ?? ""; break; }
    for (const f of r.files) if (f.duplicate) known++; else added.push(f.sha);
  }
  const linked = !!tx && !!ok.length && refused === null;
  const notes = [refused !== null ? (refused === 429 ? BUSY : failure(refused)) : "",
    known ? nOf(known, "Un document era deja încărcat.", "documente erau deja încărcate.") : "", warning];
  const note = tx ? (linked ? "Bonul a fost asociat cu plata." : refused === null ? warning : why || failure(refused))
    : notes.filter(Boolean).join(" ");
  return { added, linked, note };
}

export function useExpenseUpload(tx?: string) {
  return useDocumentUpload(useApp(), undefined, tx);
}

/** A transfer keeps the firm chosen at the start. Only navigate if the person stayed on the same page. */
export function useDocumentUpload(ctx: Ctx | null, done?: () => void, tx?: string) {
  const allowed = useCan("member");
  const { now, account, pickedFirmRef } = useUploadSession(ctx?.route);
  const ref = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  if (!allowed || !ctx) return null;
  const { view, route, go, say, refresh } = ctx;
  const own = isAll(view) ? null : view.co;

  async function send(chosen: File[]) {
    // Under a firm always that firm; under Toate firmele the one just picked, used once and only by the account that picked it.
    const picked = pickedFirmRef.current;
    pickedFirmRef.current = null;
    const co = own ?? (picked?.account === now.current.account ? picked.co : null);
    if (!co || !chosen.length) return;
    const start = now.current.account;
    let changed = false;
    const stop = (e: Event) => { if (!(e instanceof StorageEvent) || e.key === SESSION_CHANGED || e.key === null) changed = true; };
    // A control that is gone (its page left, or the signed-in tree replaced by a sign-out) sends and says nothing more.
    const over = () => changed || !now.current.mounted || now.current.account !== start;
    window.addEventListener("storage", stop);
    window.addEventListener(SESSION_ENDED, stop);
    setBusy(true);
    try {
      const result = await sendBatches(co, chosen, over, tx);
      if (!result || over()) return;
      const { added, linked, note } = result;
      if (added.length || linked) await refresh();
      if (over()) return;
      done?.();
      if (tx) return say(note);
      const moved = !now.current.route || href(now.current.route) !== href(route);
      const firm = view.companies.find(c => c.key === co);
      const name = firm ? choiceName(firm, view.companies) : co;
      if (!added.length) return say(moved ? `Nu s-au adăugat documente pentru ${name}. ${note}` : note);
      if (!moved) {
        if (added.length === 1 && !note) go(own ? targetOf(route, { doc: added[0] }) : { co, tab: "cheltuieli", side: "bonuri", doc: added[0] }, { focus: true });
        else go({ co, tab: "cheltuieli", side: "bonuri" }, { focus: true });
      }
      const destination = moved ? ` pentru ${name}` : "";
      say(added.length === 1 && !note ? `Documentul a fost încărcat${destination}.`
        : `${nOf(added.length, "Un document încărcat", "documente încărcate")}${destination}.${note ? ` ${note}` : ""}`);
    } finally {
      window.removeEventListener("storage", stop);
      window.removeEventListener(SESSION_ENDED, stop);
      setBusy(false);
    }
  }

  return {
    busy,
    company: !!own,
    pick: () => { if (own && !busy) ref.current?.click(); },
    pickFor: (co: Co) => { if (!busy) { pickedFirmRef.current = { co, account }; ref.current?.click(); } },
    input: (
      <input ref={ref} type="file" multiple={!tx} accept="image/*,application/pdf" hidden tabIndex={-1} aria-hidden="true"
        onChange={(e) => { const files = [...(e.target.files ?? [])]; e.target.value = ""; void send(files); }} />
    ),
  };
}

/** The primary button of Cheltuieli's header. Under Toate firmele it first asks which firm the documents are for. */
export function ExpenseUploadButton() {
  const up = useExpenseUpload();
  if (!up) return null;
  const label = <><I n="camera" />{up.busy ? "Se încarcă…" : UPLOAD_LABEL}</>;
  return <>{up.input}{up.company
    ? <Button type="button" variant="secondary" disabled={up.busy} aria-busy={up.busy} onClick={up.pick}>{label}</Button>
    : <ChooseFirm action={{ pick: up.pickFor }} busy={up.busy}>{label}</ChooseFirm>}</>;
}
