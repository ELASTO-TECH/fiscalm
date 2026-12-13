"use client";
import { Anchor, Button, Input, Label, Form, Actions, Panel, Textarea, buttonStyle, buttonTone, amountRowStyle, detailListStyle, rowStyle, rowTextStyle, rowIconStyle, statusStyle, statusTextStyle, noteLeftStyle } from "./Controls";
// An invoice issued in fiscalm, in its sheet: where it stands in SPV, its files, sending it again, storno.
// What can be done comes from the engine (can_upload, can_resolve, can_storno); the app only shows it.
import { useEffect, useRef, useState, type ReactNode, type Ref } from "react";
import { getDetail, invoiceFile, postInvoicing, type InvoicingOp } from "@/lib/api";
import { andList, curOf, dayMonth, lei, nOf, type Tone } from "@/lib/format";
import { editedTotal, invoiceDecimal, linePrice } from "@/lib/invoice-totals";
import { useFirmLabel } from "./FirmScope";
import type { InvoiceLine, InvoicingResult, Issued, SpvState } from "@/lib/types";
import { useApp, useCan, useCompany, type After } from "./context";
import type { Ask } from "./Confirm";
import { findIssued } from "./derive";
import { I, L, ICON_TINT } from "./ui";

const SPV_LABEL: Record<SpvState, [Tone, string]> = {
  not_required: ["", "Trimitere neobligatorie"],
  none: ["soon", "Netrimisă"], uploading: ["soon", "Se trimite"], uploaded: ["soon", "Trimisă, se așteaptă răspunsul ANAF"],
  accepted: ["ok", "Acceptată de ANAF"], rejected: ["late", "Respinsă de ANAF"], unknown: ["late", "Rezultat necunoscut"],
  error: ["late", "Eroare la trimitere"],
};
const TEST_LABEL: Record<SpvState, string> = {
  not_required: "Nu trebuie trimisă la ANAF Test",
  none: "Netrimisă la ANAF Test",
  uploading: "Se trimite la ANAF Test",
  uploaded: "Trimisă la ANAF Test. Se așteaptă răspunsul",
  accepted: "Acceptată de ANAF Test",
  rejected: "Respinsă de ANAF Test",
  unknown: "Nu se știe dacă factura a ajuns la ANAF Test",
  error: "Eroare la trimiterea la ANAF Test",
};
const SPV_OTHER: [Tone, string] = ["late", "Stare necunoscută"];

/** At most this many of ANAF's reasons are shown; the XML and SPV have them all. */
const MAX_ERRORS = 10;

/** The SPV state as shown: an upload the engine offers to resolve (in flight too long) reads as unknown. */
const shownState = (r: Issued): SpvState => {
  const st = r.spv?.state ?? "none";
  return st === "uploading" && r.can_resolve ? "unknown" : st;
};

export function spvTestLabel(r: Issued): string {
  return r.spv?.environment === "test"
    ? TEST_LABEL[shownState(r)] ?? "Stare necunoscută la ANAF Test" : "";
}

/** In the list, an ANAF Test upload that needs attention; the app-wide Sandbox banner says what ANAF Test is. */
const TEST_PROBLEM: Partial<Record<SpvState, string>> = {
  rejected: "respinsă de ANAF Test", unknown: "rezultat ANAF Test necunoscut", error: "eroare la trimiterea la ANAF Test",
};

/** What the list says about an invoice whose SPV upload needs attention; empty when nothing does. */
export function spvProblem(r: Issued): string {
  if (r.spv?.environment === "test") return TEST_PROBLEM[shownState(r)] ?? "";
  if (r.rejected) return "Respinsă de ANAF";
  if (r.origin !== "fiscalm") return "";
  const st = shownState(r);
  return st === "unknown" ? "Rezultat SPV necunoscut" : st === "error" ? "Eroare la trimiterea în SPV" : "";
}

/** A request for this company's invoicing; the sheet stays open unless `after` says where to go. */
function useSend() {
  const { run } = useApp();
  const s = useCompany();
  return (op: InvoicingOp, body: Record<string, unknown>, confirm?: Ask, after: After<InvoicingResult> = () => false) =>
    run(s.co, () => postInvoicing(op, { ...body, co: s.co }), confirm, after);
}

/** Where an invoice issued in fiscalm stands in SPV, and what can be done about it. Nothing for one read from SPV. */
export function IssuedSpv({ r }: { r: Issued }) {
  const allowed = useCan("member");
  const manage = useCan("manage_integrations");
  const s = useCompany();
  const { busy } = useApp();
  const send = useSend();
  const id = r.local_id;
  if (r.origin !== "fiscalm" || !id) return null;
  const st = shownState(r);
  const [tone, statusLabel] = SPV_LABEL[st] ?? SPV_OTHER;
  // The day the scheduled run sends it; once that day has passed without a send, it reads as not sent.
  const on = st === "none" ? r.spv?.upload_on : null;
  const scheduled = on && on >= s.today ? `Se trimite în SPV pe ${dayMonth(on)}` : "";
  const label = spvTestLabel(r) || scheduled || statusLabel;
  const test = r.spv?.environment === "test";
  const target = test ? "la ANAF Test" : "în SPV";
  const upload = `${st === "none" || st === "not_required" ? "Trimite" : "Trimite din nou"} ${target}`;
  const byLocal = (lid: string) => s.issued.find((x) => x.local_id === lid);
  const original = r.storno_of ? byLocal(r.storno_of) : undefined;
  const reversals = (r.reversed_by ?? []).map(byLocal).filter((x): x is Issued => !!x);
  return (
    <>
      <Panel className="my-4">
        <dl className={`${detailListStyle} py-2`}><dt>{test ? "ANAF Test" : "SPV"}</dt><dd className={`st whitespace-normal wrap-anywhere ${tone} ${statusTextStyle} ${statusStyle[tone]}`}>{label}</dd></dl>
        {r.spv?.errors.slice(0, MAX_ERRORS).map((e, i) => <dl key={i} className={`${detailListStyle} py-2 text-danger`}><dt>Motiv</dt><dd>{e}</dd></dl>)}
        {original ? (
          <dl className={`${detailListStyle} py-2`}><dt>Stornare pentru</dt><dd><L to={{ iss: original.id }} label={`Factura ${original.number}`}>{original.number}</L></dd></dl>
        ) : null}
        {reversals.length ? (
          <dl className={`${detailListStyle} py-2`}><dt>Stornată prin</dt><dd>
            {reversals.map((x, i) => <span key={x.id}>{i ? ", " : ""}<L to={{ iss: x.id }} label={`Factura ${x.number}`}>{x.number}</L></span>)}
          </dd></dl>
        ) : null}
      </Panel>
      {allowed && r.can_upload ? (
        <Actions>
          <Button type="button" className="btn" disabled={busy}
            onClick={() => send("upload", { id }, { text: `Trimiți factura ${r.number} ${target}?`, yes: upload })}>
            {upload}
          </Button>
        </Actions>
      ) : null}
      {allowed && !r.can_upload && ["none", "rejected", "error"].includes(st) && s.system.anaf.status !== "ok" ? (
        manage ? <Actions><L to={{ tab: "setari", sec: "integrari" }} at="k-anaf" className="btn g">Conectează ANAF</L></Actions>
          : <p className={noteLeftStyle}>Cere unui administrator să conecteze ANAF pentru a trimite factura.</p>
      ) : null}
      {allowed && r.can_resolve && r.spv?.attempt ? (
        <Resolve key={r.spv.attempt} id={id} number={r.number} test={test}
          attempt={r.spv.attempt} canSearch={!!r.spv.can_search} />
      ) : null}
    </>
  );
}

/** An invoice issued in fiscalm: its PDF and XML, and the storno, below its details. Nothing for one read from SPV. */
/** A fresh invoice's first step: its PDF to send (primary) and its XML, as buttons right under its state. */
export function IssuedDownloads({ r, children }: { r: Issued; children?: ReactNode }) {
  const s = useCompany();
  const id = r.local_id;
  if (r.origin !== "fiscalm" || !id) return null;
  const file = { download: true, target: "_blank", rel: "noopener noreferrer" };
  return (
    <Actions className="btns mt-0 mb-4">
      {r.pdf ? <a className={`btn ${buttonStyle} ${buttonTone.primary}`} href={invoiceFile(s.co, id, "pdf")} {...file}>Descarcă PDF</a> : null}
      <Anchor href={invoiceFile(s.co, id, "xml")} {...file}>Descarcă XML</Anchor>
      {children}
    </Actions>
  );
}

/** The invoice's files (unless `IssuedDownloads` already leads with them) and its storno. */
export function IssuedFiles({ r, links = true, children }: { r: Issued; links?: boolean; children: ReactNode }) {
  const allowed = useCan("member");
  const s = useCompany();
  const id = r.local_id;
  if (r.origin !== "fiscalm" || !id) return null;
  return (
    <>
      {links ? <Panel padded={false} className="my-4 divide-x-0 divide-y divide-solid divide-line">
        {r.pdf ? (
          <a className={`${rowStyle} hover:bg-inset`} href={invoiceFile(s.co, id, "pdf")} download target="_blank" rel="noopener noreferrer">
            <span className={`${rowIconStyle} ${ICON_TINT}`}><I n="file-text" /></span>
            <span className={rowTextStyle}><b>Factură PDF</b><small>Descarcă</small></span>
          </a>
        ) : null}
        <a className={`${rowStyle} hover:bg-inset`} href={invoiceFile(s.co, id, "xml")} download target="_blank" rel="noopener noreferrer">
          <span className={`${rowIconStyle} ${ICON_TINT}`}><I n="file-text" /></span>
          <span className={rowTextStyle}><b>XML e-Factura</b><small>Descarcă</small></span>
        </a>
      </Panel> : null}
      {children}
      {allowed && r.can_storno && r.storno ? <Storno key={`storno-${id}`} r={r} id={id} preview={r.storno} /> : null}
    </>
  );
}

/** An upload whose outcome isn't known: fiscalm looks for it in SPV's list of sent invoices (with ANAF connected), or the
 * user looks and records what is there, so it is never sent twice. */
function Resolve({ id, number, test, attempt, canSearch }: {
  id: string; number: string; test: boolean; attempt: string; canSearch: boolean;
}) {
  const where = test ? "la ANAF Test" : "în SPV";
  const { busy } = useApp();
  const send = useSend();
  const [index, setIndex] = useState("");
  const value = index.trim();
  // Never truncate a pasted index into a different, valid one. ANAF identifiers have up to 30 digits.
  const ok = /^[0-9]{1,30}$/.test(value);
  const invalid = !!value && !ok;
  const save = () => {
    if (busy || !ok) return;
    void send("resolve-upload", { id, attempt, checked_in_spv: true, upload_id: value },
      { text: `Ai verificat ${where} că indexul ${value} corespunde facturii ${number}?`, yes: "Salvează indexul" });
  };
  return (
    <Form className="my-5 rounded-card bg-inset p-4" onSubmit={(e) => { e.preventDefault(); save(); }}>
      <p className={`${noteLeftStyle} mb-3!`}>
        Verifică factura {number} {where} înainte să o trimiți din nou.
      </p>
      {canSearch ? <Actions><Button type="button" className="btn" disabled={busy}
        onClick={() => send("recover-upload", { id, attempt })}>Caută {where}</Button></Actions> : null}
      <Label htmlFor="spv-index">Indexul de încărcare din {test ? "ANAF Test" : "SPV"}</Label>
      <Input id="spv-index" className="tabular-nums aria-invalid:border-danger" disabled={busy} value={index} onChange={(e) => setIndex(e.target.value)} inputMode="numeric"
        autoComplete="off" aria-invalid={invalid} aria-describedby="spv-index-note" />
      <p className={`${noteLeftStyle} mt-2!`} id="spv-index-note" role={invalid ? "alert" : undefined}>
        {invalid ? "Indexul trebuie să aibă între 1 și 30 de cifre." : "Îl găsești în lista de mesaje e-Factura, la factura trimisă."}
      </p>
      <Actions>
        <Button type="submit" className={canSearch ? "btn g" : "btn"} disabled={busy || !ok}>Salvează indexul</Button>
        {!value ? <Button type="button" className="btn g" disabled={busy}
          onClick={() => send("resolve-upload", { id, attempt, checked_in_spv: true, upload_id: null },
            { text: `Ai verificat că factura ${number} nu apare ${where}? Factura poate fi trimisă din nou, inclusiv automat dacă se aplică regula.`,
              yes: "Marchează ca netrimisă", danger: true })}>Marchează ca netrimisă</Button> : null}
      </Actions>
    </Form>
  );
}

/** An invoice SPV has no copy of yet (never sent, or rejected) changes in place: its note, due date and lines' text,
 * quantity and price (with VAT for a line priced that way). Lines go only when one changed, and only when the sheet has
 * them all; what isn't sent the engine keeps as issued, as it keeps number, issue date, client, VAT and currency. */
export function EditUnsent({ r, id, base, close }: {
  r: Issued; id: string; base: NonNullable<Issued["edit"]>; close: () => void;
}) {
  const { busy } = useApp();
  const send = useSend();
  const firm = useFirmLabel();
  const [notes, setNotes] = useState(base.notes);
  const [due, setDue] = useState(base.due_date);
  const [lines, setLines] = useState(base.lines);
  const [conflict, setConflict] = useState(false);
  const first = useRef<HTMLInputElement>(null);
  const save = useRef<HTMLButtonElement>(null);
  const notice = useRef<HTMLParagraphElement>(null);
  const stale = conflict || r.edit?.version !== base.version;
  useEffect(() => { first.current?.focus(); }, []);
  useEffect(() => {
    if (!busy && document.activeElement === document.body) (notice.current ?? save.current)?.focus();
  }, [busy, stale]);
  const allLines = base.lines.length === base.line_count;
  const changed = JSON.stringify(lines) !== JSON.stringify(base.lines);
  const setLine = (i: number, patch: Partial<InvoiceLine>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const errors = allLines ? lines.map(editIssue) : [];
  const dateError = !due ? "Alege data scadenței."
    : r.issue_date && due < r.issue_date ? `Scadența nu poate fi înainte de ${dayMonth(r.issue_date)} ${r.issue_date.slice(0, 4)}.` : "";
  const invalid = stale || !!dateError || errors.some(Boolean);
  const updated = changed && !invalid ? editedTotal(lines) : null;
  const total = updated ? `${lei(updated)} ${curOf(r.currency)}` : "";
  const disabled = invalid || (!changed && due === base.due_date && notes === base.notes);
  const submit = async () => {
    if (busy || disabled) return;
    const rows: [string, string][] = [["Firmă", firm], ["Client", r.client], ["Scadență", `${dayMonth(due)} ${due.slice(0, 4)}`]];
    if (total) rows.push(["Total estimat", total]);
    else if (!changed) rows.push(["Total", `${lei(r.total)} ${curOf(r.currency)}`]);
    const res = await send("issued-edit", { id, version: base.version, due_date: due, notes, ...(changed ? { lines } : {}) },
      { text: `Modifici factura ${r.number}?`, yes: "Salvează factura",
        details: { rows, note: "Numărul și data emiterii rămân aceleași." } });
    if (res?.ok) close();
    else if (res?.code === "stale_draft") setConflict(true);
  };
  return (
    <Form className="my-5 [&_[aria-invalid=true]]:border-danger" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <fieldset disabled={busy}>
        <p className={`${noteLeftStyle} mb-3!`}>Numărul și data emiterii rămân aceleași.</p>
        {allLines ? lines.map((l, i) => <EditLine key={i} l={l} i={i} error={errors[i]} first={first} change={patch => setLine(i, patch)} />)
          : <p className={noteLeftStyle}>Factura are {nOf(base.line_count, "o linie", "linii")}. Poți modifica doar scadența și mențiunile.</p>}
        <Label htmlFor="edit-due">Scadența</Label>
        <Input id="edit-due" ref={allLines ? undefined : first} type="date" min={r.issue_date ?? undefined} value={due}
          aria-invalid={!!dateError || undefined} aria-describedby={dateError ? "edit-due-error" : undefined} onChange={(e) => setDue(e.target.value)} />
        {dateError && <p id="edit-due-error" role="status" className="mt-2! text-sm text-danger">{dateError}</p>}
        <Label htmlFor="edit-notes">Mențiuni</Label>
        <Textarea id="edit-notes" value={notes} onChange={(e) => setNotes(e.target.value)} maxLength={300} rows={3} />
        {total ? <dl className={`${amountRowStyle} py-3`}><dt>Total estimat</dt><dd>{total}</dd></dl> : null}
        {stale && <p ref={notice} tabIndex={-1} role="status" className="my-2! text-sm text-danger">
          Factura s-a schimbat între timp. Revino la factură ca să vezi ce s-a salvat.
        </p>}
        <Actions>
          <Button ref={save} type="submit" className="btn" disabled={disabled}>Salvează factura</Button>
          <Button type="button" className="btn g" onClick={close}>Renunță</Button>
        </Actions>
      </fieldset>
    </Form>
  );
}

function editIssue(l: InvoiceLine) {
  if (!l.description.trim()) return { field: "description", text: "Completează descrierea." };
  const qty = invoiceDecimal(l.quantity), price = invoiceDecimal(linePrice(l));
  if (!qty) return { field: "quantity", text: "Scrie cantitatea ca număr, de exemplu 1,5." };
  if (!qty.n) return { field: "quantity", text: "Cantitatea nu poate fi zero." };
  if (!price) return { field: "price", text: "Scrie prețul ca număr, de exemplu 12,50." };
  if (price.n < 0n) return { field: "price", text: "Prețul nu poate fi negativ." };
}

function EditLine({ l, i, error, first, change }: {
  error: ReturnType<typeof editIssue>;
  l: InvoiceLine; i: number; first: Ref<HTMLInputElement>; change: (patch: Partial<InvoiceLine>) => void;
}) {
  const errorId = `edit-l${i}-error`;
  const mark = (field: string) => error?.field === field ? { "aria-invalid": true, "aria-describedby": errorId } : {};
  return (
    <fieldset className="@container mb-3">
      <legend className="font-semibold">Linia {i + 1}</legend>
      <Label htmlFor={`edit-l${i}-d`}>Descriere</Label>
      <Input id={`edit-l${i}-d`} ref={i === 0 ? first : undefined} value={l.description} autoComplete="off"
        {...mark("description")} onChange={(e) => change({ description: e.target.value })} />
      <div className="grid grid-cols-1 items-end gap-3 @min-[19rem]:grid-cols-2">
        <div>
          <Label htmlFor={`edit-l${i}-q`}>Cantitate</Label>
          <Input className="text-right tabular-nums" id={`edit-l${i}-q`} value={l.quantity} inputMode="decimal" autoComplete="off"
            {...mark("quantity")} onChange={(e) => change({ quantity: e.target.value.trim() })} />
        </div>
        <div>
          <Label htmlFor={`edit-l${i}-p`}>{l.gross_unit_price !== undefined ? "Preț unitar, cu TVA" : "Preț unitar, fără TVA"}</Label>
          <Input className="text-right tabular-nums" id={`edit-l${i}-p`} value={linePrice(l)} inputMode="decimal" autoComplete="off"
            {...mark("price")} onChange={(e) => change(l.gross_unit_price !== undefined ? { gross_unit_price: e.target.value.trim() } : { unit_price: e.target.value.trim() })} />
        </div>
      </div>
      {error && <p id={errorId} role="status" className="mt-2! text-sm text-danger">{error.text}</p>}
    </fieldset>
  );
}

/** Resolve the canonical storno identity from its response context or bounded detail. A failed ALL refresh keeps the
 * existing fallback to its company; navigation while the write/read is pending is never pulled back. */
function Storno({ r, id, preview }: { r: Issued; id: string; preview: NonNullable<Issued["storno"]> }) {
  const s = useCompany();
  const name = useFirmLabel();
  const { version, remaining, lines } = preview;
  const amount = `${lei(preview.total)} ${curOf(r.currency)}`;
  const scope = lines.length ? `${lines.length === 1 ? "linia" : "liniile"} ${andList(lines.map(String))}`
    : remaining ? `cele ${nOf(remaining, "o linie", "linii")} rămase` : "";
  const effect = remaining ? `Se stornează doar ${scope}, în valoare de ${amount}.` : `Se stornează integral suma de ${amount}.`;
  const { busy, route, go, refresh } = useApp();
  const send = useSend();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const opener = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  useEffect(() => {
    if (wasOpen.current && !open) opener.current?.focus();
    wasOpen.current = open;
  }, [open]);
  const submit = async () => {
    if (busy || !reason.trim()) return;
    const at = window.location.href;
    const body = { id, reason: reason.trim(), version, ...(remaining ? { remaining } : {}) };
    const res = await send("storno", body, {
      text: `Stornezi factura ${r.number}?`, yes: "Emite factura de stornare", danger: true,
      details: {
        rows: [["Firmă", name], ["Client", r.client], ["Motiv", body.reason],
          ["Total de stornat", amount]],
        note: remaining ? `Se stornează doar ${scope}.` : "Factura se stornează integral.",
      },
    });
    if (!res?.ok || window.location.href !== at) return;
    setOpen(false);
    setReason("");
    if (!res.id) return;
    let made = res.state ? findIssued(res.state, res.id) : null;
    if (!made) {
      try { made = findIssued((await getDetail(s.co, "issued", res.id)).state, res.id); } catch { return; }
    }
    if (!made || window.location.href !== at) return;
    const current = route.co === s.co || await refresh();
    if (window.location.href !== at) return;
    go({ ...route, co: current ? route.co : s.co, iss: made[0].id }, { replace: true });
  };
  if (!open) {
    return (
      <Actions>
        <Button ref={opener} type="button" variant="danger" disabled={busy} onClick={() => { setReason(""); setOpen(true); }}>
          {remaining ? "Stornează liniile rămase" : "Stornează factura"}
        </Button>
      </Actions>
    );
  }
  return (
    <Form className="my-5 rounded-card bg-inset p-4" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <p className={noteLeftStyle}>{effect}</p>
      <Label htmlFor="storno-reason">Motivul stornării</Label>
      <Input id="storno-reason" disabled={busy} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={200}
        autoComplete="off" autoFocus aria-describedby="storno-note" />
      <p id="storno-note" className={`${noteLeftStyle} pt-1.5`}>Motivul apare pe factura de stornare.</p>
      <Actions>
        <Button type="submit" variant="danger" disabled={busy || !reason.trim()}>Emite factura de stornare</Button>
        <Button type="button" className="btn g" disabled={busy} onClick={() => setOpen(false)}>Renunță</Button>
      </Actions>
    </Form>
  );
}
