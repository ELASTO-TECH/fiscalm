"use client";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { postInvoicing } from "@/lib/api";
import { lookupCui, partnerAddress, phrase } from "@/lib/format";
import { NEW_PARTNER } from "@/lib/nav";
import { coName, isAll, type Client, type Co, type Partner } from "@/lib/types";
import { useApp } from "./context";
import { Actions, Button, Input, Label, Panel, noteLeftStyle } from "./Controls";
import { FirmChoices } from "./FirmScope";
import { CloseX, Sheet, SheetHead } from "./Sheets";
import { I } from "./ui";

/** Only the profile the user has seen for the current CUI can be added. Closing or changing
 * the sheet makes outstanding lookups obsolete. */
function usePartnerLookup(co: Co) {
  const [cui, setCui] = useState("");
  const [client, setClient] = useState<Client>();
  const [problem, setProblem] = useState("");
  const [pending, setPending] = useState(false);
  const request = useRef(0);
  useEffect(() => () => { request.current++; }, []);
  const change = (value: string) => {
    request.current++;
    setCui(value);
    setClient(undefined);
    setProblem("");
    setPending(false);
  };
  const lookup = async () => {
    if (pending || client) return;
    const value = lookupCui(cui);
    if (!value) return setProblem("Introdu un CUI format din 2 până la 10 cifre.");
    const id = ++request.current;
    setProblem("");
    setPending(true);
    const r = await postInvoicing("client-lookup", { co, cui: value }).catch(() => null);
    if (id !== request.current) return;
    setPending(false);
    if (r?.ok && r.client) setClient(r.client as Client);
    else setProblem(r?.message || "ANAF nu a răspuns. Încearcă din nou.");
  };
  return { cui, change, lookup, pending, client, problem };
}

/** A supplier can be added without leaving the transaction or accountant form that needs it. */
export function AddSupplier({ label, select }: { label: string; select: (partner: Partner) => void }) {
  const { busy } = useApp();
  const [open, setOpen] = useState(false);
  return <>
    <Button type="button" className="btn g mt-3" aria-haspopup="dialog" disabled={busy} onClick={() => setOpen(true)}>
      <I n="plus" />{label}</Button>
    {open && createPortal(<NewPartner onClose={() => setOpen(false)} onSupplier={p => {
      if (p) select(p);
      setOpen(false);
    }} />, document.body)}
  </>;
}

export function NewPartner({ onClose, onSupplier }: { onClose: () => void; onSupplier?: (partner?: Partner) => void }) {
  const { view, route, run, busy } = useApp();
  const co = view.co;
  const { cui, change, lookup, pending, client, problem } = usePartnerLookup(co);
  const preview = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    const active = document.activeElement;
    if (client && (active === document.body || preview.current?.closest("form")?.contains(active))) preview.current?.focus();
  }, [client]);
  const add = (role: "supplier" | "client") => {
    if (!client || client.inactive || busy) return;
    void run(co, () => postInvoicing("client-save", { co, client, role }), undefined, (r) => {
      if (!preview.current) return false;
      const p = r.id && r.state?.co === co ? r.state.partners.find((x) => x.client_id === r.id) : undefined;
      if (!onSupplier) return { ...route, p: p?.id ?? "" };
      onSupplier(p);
      return false;
    });
  };
  return (
    <Sheet onClose={onClose} label="Partener nou">
      <CloseX onClose={onClose} />
      <SheetHead title="Partener nou" sub={isAll(view) ? null : <span className="font-normal text-muted">{coName(view)}</span>} />
      {isAll(view) ? <><p className={noteLeftStyle}>Alege firma</p><FirmChoices action={{ to: { p: NEW_PARTNER } }} /></> : (
        <form className="my-5" onSubmit={(e) => { e.preventDefault(); if (!busy) void lookup(); }}>
          <Label htmlFor="partner-cui">CUI</Label>
          <Input id="partner-cui" data-autofocus value={cui} inputMode="numeric" autoComplete="off" readOnly={busy}
            aria-invalid={!!problem} aria-describedby={problem ? "partner-problem" : undefined} onChange={(e) => change(e.target.value)} />
          {problem ? <p id="partner-problem" className={noteLeftStyle} role="alert">{problem}</p> : null}
          {client ? <>
            <Panel className="card my-4" aria-live="polite">
              <p ref={preview} tabIndex={-1} className="m-0 font-semibold">{client.name}</p>
              <p className="m-0 mt-1 text-sm text-muted">{phrase(partnerAddress(client.address), client.vat_payer ? "plătitor de TVA" : "neplătitor de TVA")}</p>
              {client.inactive ? <p className="m-0 mt-2 text-sm text-danger" role="alert">Firma figurează ca inactivă la ANAF și nu poate fi adăugată.</p> : null}
            </Panel>
            <Actions>
              <Button type="button" disabled={busy || client.inactive} onClick={() => add("supplier")}>Adaugă furnizor</Button>
              {!onSupplier && <Button type="button" variant="secondary" disabled={busy || client.inactive} onClick={() => add("client")}>Adaugă client</Button>}
            </Actions>
          </> : <Actions><Button type="submit" disabled={busy || pending || !cui.trim()} aria-busy={pending}>
            {pending ? "Se caută la ANAF…" : "Caută la ANAF"}
          </Button></Actions>}
        </form>
      )}
    </Sheet>
  );
}
