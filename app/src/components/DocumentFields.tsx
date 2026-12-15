"use client";
import { useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import CURRENCIES from "@/lib/document-currencies.json";
import type { CardInvoice } from "@/lib/types";
import { useApp, useCan, useCompany } from "./context";
import { Actions, Button, Form, Input, Label, Select, useReason } from "./Controls";
import { DocFiles, Sheet } from "./Sheets";
import { useWide } from "./Desk";
import { Summary } from "./ui";

/** Metadata only. The engine refuses corrections to proof or sent documents. */
export function DocumentFields({ d }: { d: CardInvoice }) {
  const allowed = useCan("member");
  const [open, setOpen] = useState(false);
  if (!allowed || d.can_correct === false) return null;
  const unknown = d.amount === null;
  const label = !unknown ? "Corectează" : d.date ? "Adaugă suma" : "Completează datele";
  return <>
    {unknown && d.mail && <p className="text-muted">Totalul nu a putut fi citit din document.</p>}
    <Actions><Button variant={unknown ? "primary" : "quiet"} onClick={() => setOpen(true)}>{label}</Button></Actions>
    {open && createPortal(<Correction d={d} title={unknown ? label : "Corectează documentul"}
      onClose={() => setOpen(false)} />, document.body)}
  </>;
}

function Correction({ d, title, onClose }: { d: CardInvoice; title: string; onClose: () => void }) {
  const { busy, act } = useApp();
  const s = useCompany();
  const wide = useWide();
  const preview = d.files.length ? <DocFiles d={d} small={!wide} /> : null;
  const [amount, setAmount] = useState(d.amount?.replace(".", ",") ?? "");
  const [currency, setCurrency] = useState(d.currency);
  const known = CURRENCIES.includes(currency);
  const [date, setDate] = useState(d.date ?? "");
  const oldNumber = d.number ?? d.mail?.number ?? "";
  const [number, setNumber] = useState(oldNumber);
  const match = /^(-?\d{1,12})(?:[.,](\d{0,2}))?$/.exec(amount.trim());
  const total = match ? `${match[1]}.${(match[2] ?? "").padEnd(2, "0")}` : "";
  const why = !amount.trim() ? "Scrie suma de pe document." : !total ? "Scrie suma cu cel mult 12 cifre înainte de virgulă și două după."
    : !known ? "Alege moneda." : d.held && !d.date && !date ? "Completează data documentului." : "";
  const reason = useReason(why);
  // A refused save leaves the editor open. Disabling the fieldset can drop focus to the body.
  const resume = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    if (busy) return;
    if (document.activeElement === document.body) resume.current?.focus();
    resume.current = null;
  }, [busy]);
  const close = () => { if (!busy) onClose(); };
  return <Sheet cls="wide ask tall min-[1100px]:w-[880px]!" onClose={close} label={title} busy={busy}>
    <h2>{title}</h2>
    <div className={preview ? "grid gap-5 min-[1100px]:grid-cols-2" : ""}>
      {preview && (wide ? preview : <details><Summary>Vezi documentul</Summary>{preview}</details>)}
      <Form onSubmit={(e) => {
        e.preventDefault();
        if (why || busy) return;
        const field = document.activeElement;
        resume.current = field instanceof HTMLElement && e.currentTarget.contains(field) ? field : null;
        void act(s.co, "document-correct", { id: d.id, amount: total, currency, date, number: number.trim() });
      }}>
        <fieldset disabled={busy}>
          <Label>Sumă<Input data-autofocus inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /></Label>
          <Label>Monedă<Select disabled={busy} value={currency} onChange={(e) => setCurrency(e.target.value)}>
            {!known && <option value={currency} disabled>{currency}</option>}
            {CURRENCIES.map((c) => <option key={c} value={c}>{c}</option>)}
          </Select></Label>
          <Label>Data documentului<Input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></Label>
          {!date && d.date && <p className="text-muted">Se păstrează data inițială.</p>}
          <Label>Număr document<Input value={number} maxLength={100} onChange={(e) => setNumber(e.target.value)} /></Label>
          {!number.trim() && oldNumber && <p className="text-muted">Se păstrează numărul inițial.</p>}
          <Actions>
            <Button type="submit" disabled={!!why || busy} aria-describedby={reason.id}>{busy ? "Se salvează…" : "Salvează"}</Button>
            <Button type="button" variant="quiet" onClick={close}>Renunță</Button>
          </Actions>
          {reason.line}
        </fieldset>
      </Form>
    </div>
  </Sheet>;
}
