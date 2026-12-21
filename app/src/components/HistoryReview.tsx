"use client";
import { useState } from "react";
import { getHistoryReview, historyDocument, post } from "@/lib/api";
import { cents, curOf, documentTotal, lei, nOf } from "@/lib/format";
import type { CompanyEntry, HistoryReviewRow } from "@/lib/types";
import { Actions, Button, Input, Select, Label, linkButtonStyle, noteLeftStyle, useReason } from "./Controls";
import { useApp } from "./context";
import { choiceName } from "./FirmScope";
import { LoadFailed, useLoaded } from "./Paging";

export function HistoryReview({ company, reload }: { company: CompanyEntry; reload: () => void }) {
  const { data, failed, reload: retry } = useLoaded(() => getHistoryReview(company.key), company.key, company);
  const rows = data?.rows ?? [];
  if (!rows.length && !failed) return null;
  return <section aria-label="Documente de verificat">
    {failed && <LoadFailed retry={retry} text="Documentele de verificat nu s-au putut încărca." />}
    {!!rows.length && <>
      <h4 className="m-0 text-sm font-semibold">{nOf(rows.length, "Un document de verificat", "documente de verificat")}</h4>
      <p className={noteLeftStyle}>Verifică datele din PDF. Factura intră în istoric fără să fie marcată ca plătită.</p>
      {rows.map((row, i) => <ReviewRow key={row.sha} row={row} co={company.key} reload={reload} first={i === 0}
        label={row.name === "document.pdf" ? (rows.length === 1 ? "" : `PDF ${i + 1} din ${rows.length}`) : row.name} />)}
    </>}
  </section>;
}

type ReviewProps = { row: HistoryReviewRow; co: string; reload: () => void; first: boolean; label: string };

function ReviewRow({ row, co, reload, first, label }: ReviewProps) {
  const { view, busy, run } = useApp();
  const [expanded, setOpen] = useState<boolean>();
  const open = expanded ?? first;
  const [data, setData] = useState({ target: co, direction: row.direction, number: row.number, issue_date: row.issue_date,
    total: row.total.replace(".", ","), currency: row.currency || "RON", party_name: row.party_name, party_tax_id: row.party_tax_id });
  const change = (key: keyof typeof data, value: string) => setData((old) => ({ ...old, [key]: value }));
  const source = view.companies.find((c) => c.key === co);
  const firm = view.companies.find((c) => c.key === data.target);
  const name = firm ? choiceName(firm, view.companies) : "";
  const total = documentTotal(data.total), currency = data.currency.trim().toUpperCase();
  const why = !firm ? "Alege firma." : !data.direction ? "Alege dacă firma a emis sau a primit factura."
    : !data.number.trim() || !data.issue_date ? "Completează numărul și data facturii."
    : !total || cents(total) <= 0n ? "Scrie un total mai mare decât zero, cu cel mult două zecimale."
    : !/^[A-Z]{3}$/.test(currency) ? "Scrie codul monedei, de exemplu RON." : !data.party_name.trim() ? "Scrie numele partenerului." : "";
  const reason = useReason(open ? why : "");
  const save = async (discard: boolean) => {
    if (busy || (!discard && why)) return;
    const body = discard ? { co, sha: row.sha, direction: "none" } : { co, sha: row.sha, ...data, total, currency,
      number: data.number.trim(), party_name: data.party_name.trim(), party_tax_id: data.party_tax_id.trim() };
    const question = discard ? { text: `Excluzi ${label ? `„${label}”` : "acest PDF"} din importul pentru ${source ? choiceName(source, view.companies) : co}? La un nou import pentru aceeași firmă, acest PDF va fi ignorat.`,
      yes: "Exclude documentul", danger: true } : data.target !== co ? {
      text: `Adaugi factura ${data.number} de ${lei(total)} ${curOf(currency)} în istoricul firmei ${name}?`, yes: "Adaugă în istoric" } : undefined;
    const result = await run(co, () => post("history-review", body), question, () => false);
    if (result) reload(); // A refusal can mean another person already handled this PDF.
  };
  return <div className="mt-3 border-0 border-t border-solid border-line pt-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <a className={`${linkButtonStyle} wrap-anywhere`} href={historyDocument(co, row.sha)} target="_blank" rel="noreferrer">{label || "Vezi PDF-ul"}</a>
      <Button type="button" variant="quiet" aria-expanded={open} aria-label={`${open ? "Ascunde datele din" : "Verifică"} ${label || "PDF-ul"}`}
        onClick={() => setOpen(!open)}>{open ? "Ascunde datele" : "Verifică"}</Button>
    </div>
    {open && <>
      <ReviewFields {...{ data, change, name }} />
      <Actions>
        <Button type="button" disabled={busy || !!why} aria-describedby={reason.id} onClick={() => void save(false)}>Confirmă factura</Button>
        <Button type="button" variant="secondary" disabled={busy} onClick={() => void save(true)}>Exclude din import</Button>
      </Actions>
      {reason.line}
    </>}
  </div>;
}

type Fields = Omit<HistoryReviewRow, "name" | "sha" | "reason"> & { target: string };

function ReviewFields({ data, change, name }: { data: Fields; change: (key: keyof Fields, value: string) => void; name: string }) {
  const { busy, view } = useApp();
  const field = (key: keyof Fields, label: string, type = "text") => <Label>{label}
    <Input type={type} inputMode={key === "total" ? "decimal" : undefined} value={data[key]} onChange={(e) => change(key, e.target.value)} /></Label>;
  return <fieldset disabled={busy} className="m-0 grid min-w-0 gap-3 border-0 p-0 min-[384px]:grid-cols-2 [&_label]:m-0 [&_label]:flex [&_label]:flex-col [&_label]:gap-1">
    <Label className="max-sm:col-span-full">Firma<Select disabled={busy} value={data.target} onChange={(e) => {
      if (e.target.value !== data.target) { change("target", e.target.value); change("direction", ""); }
    }}>
      {view.companies.map((c) => <option key={c.key} value={c.key}>{choiceName(c, view.companies)}</option>)}
    </Select></Label>
    <Label className="max-sm:col-span-full">Tipul facturii<Select disabled={busy} value={data.direction} onChange={(e) => change("direction", e.target.value)}>
      <option value="">Alege tipul</option><option value="issued">Emisă de {name}</option><option value="received">Primită de {name}</option>
    </Select></Label>
    {field("number", "Numărul facturii")}{field("issue_date", "Data emiterii", "date")}{field("total", "Total")}
    {field("currency", "Monedă")}{field("party_name", "Partener")}{field("party_tax_id", "CUI partener (opțional)")}
  </fieldset>;
}
