"use client";
import { Actions, Button, Form, Input, Label, Panel, Select, Textarea, sectionHeadingStyle, surfaceStyle, backLinkStyle, noteLeftStyle, settingsPageStyle } from "./Controls";
// A role on an existing partner. Bank details stay on supplier invoices and their guarded confirmation flow.
import { useCallback, useState } from "react";
import { createPortal } from "react-dom";
import { getBrowse } from "@/lib/api";
import type { Partner, State } from "@/lib/types";
import { useCan, useCompany } from "./context";
import { PageNav, usePage } from "./Paging";
import { NewPartner } from "./NewPartner";
import { ChoiceSearch } from "./TransactionChoices";
import { Act, I, L, Row, Title } from "./ui";

export function Contabil() {
  const s = useCompany();
  return <div className={settingsPageStyle}>
    <L to={{ tab: "setari" }} className={backLinkStyle} label="Înapoi la Setări"><I n="arrow-left" />Setări</L>
    <Title>Contabil</Title>
    <AccountantForm key={`${s.co}:${JSON.stringify([s.accountant.cui, s.accountant.senders, s.accountant.recipient])}`} s={s} />
  </div>;
}

function AccountantForm({ s }: { s: State }) {
  const saved = s.accountant;
  const [cui, setCui] = useState(saved.cui);
  // Keep edits local to their partner, including a round trip through another choice.
  const [contacts, setContacts] = useState(() => ({
    [saved.cui]: { senders: saved.senders.join("\n"), recipient: saved.recipient },
  }));
  const { senders, recipient } = contacts[cui] ?? { senders: "", recipient: "" };
  const [original] = useState(() => saved.partner ?? s.partners.find((p) => p.cui && p.cui === saved.cui));
  const [chosen, setChosen] = useState(original);
  const [adding, setAdding] = useState(false);
  // Editing trusted sender addresses requires an explicit administrator capability.
  const admin = useCan("manage_firms") && s.can_manage_companies === true;
  const changed = cui !== saved.cui || senders !== saved.senders.join("\n") || recipient !== saved.recipient;
  const choose = (value: string, partner?: AccountantPartner) => {
    setCui(value); setChosen(partner);
  };
  return <>
    <Form className={`${surfaceStyle} p-5 sm:p-6`} onSubmit={(e) => e.preventDefault()} aria-label="Datele contabilului">
      <AccountantChoice s={s} value={cui} original={original} selected={chosen} disabled={!admin} onChange={choose} />
      {admin ? <Button type="button" className="btn g mt-3" aria-haspopup="dialog" onClick={() => setAdding(true)}>
        <I n="plus" />Adaugă un partener</Button> : null}
      {cui ? <>
        <Label htmlFor="accountant-recipient">E-mail pentru dosarul lunar (opțional)</Label>
        <Input id="accountant-recipient" type="email" value={recipient} maxLength={254} disabled={!admin}
          onChange={(e) => setContacts({ ...contacts, [cui]: { senders, recipient: e.target.value } })} />
        <Label htmlFor="accountant-senders">Adresele de la care primești ordine de plată (opțional)</Label>
        <p className={noteLeftStyle} id="accountant-senders-note">Scrie câte o adresă pe rând, cel mult 10.</p>
        <Textarea id="accountant-senders" value={senders} rows={2} maxLength={2550} disabled={!admin}
          aria-describedby="accountant-senders-note" onChange={(e) => setContacts({ ...contacts, [cui]: { senders: e.target.value, recipient } })} />
      </> : null}
      {!admin ? <p className={noteLeftStyle}>Doar administratorii pot schimba datele contabilului.</p>
        : cui || saved.cui ? <Actions><Act action="accountant-save" body={{ cui, senders, recipient }} off={!changed}
          label={cui ? "Salvează datele contabilului" : "Elimină contabilul"}
          confirm={cui ? undefined : { text: "Elimini contabilul și adresele de e-mail asociate? Partenerul rămâne în listă.", yes: "Elimină", danger: true }} /></Actions> : null}
    </Form>
    {chosen ? <>
      <div className={sectionHeadingStyle}><h2>Facturi și cont bancar</h2></div>
      <Panel padded={false}><Row icon="user" title={chosen.name || chosen.cui!} sub={`CUI ${chosen.cui}`} to={{ p: chosen.id }} /></Panel>
    </> : null}
    {admin && adding && createPortal(<NewPartner onClose={() => setAdding(false)} onSupplier={p => {
      if (p?.cui) choose(p.cui, p);
      setAdding(false);
    }} />, document.body)}
  </>;
}

type AccountantPartner = Pick<Partner, "id" | "name" | "cui"> & Partial<Pick<Partner, "roles">>;
function AccountantChoice({ s, value, original, selected, disabled, onChange }: {
  s: State; value: string; original?: AccountantPartner; selected?: AccountantPartner; disabled: boolean;
  onChange: (cui: string, partner: AccountantPartner | undefined) => void;
}) {
  const [q, setQ] = useState("");
  const read = useCallback((cursor: string, signal?: AbortSignal) => getBrowse(s.co, "parteneri", { f: "accountant", q, cursor }, signal), [s, q]);
  const page = usePage(read, q ? 200 : 0, s.co, undefined, `${s.co}|${q}`, { keepPage: true });
  // an accountant invoices the firm: its suppliers come first
  const choices = [...new Map([original, selected, ...page.data].filter((p): p is AccountantPartner => !!p).map((p) => [p.cui, p])).values()]
    .sort((a, b) => Number(!!b.roles?.includes("supplier")) - Number(!!a.roles?.includes("supplier")));
  if (!q && !s.accountant.cui && !value && !page.loading && !page.error && !page.total) {
    return <p className={noteLeftStyle}>{disabled ? "Firma nu are un contabil desemnat." : "Adaugă firma de contabilitate ca partener, folosind CUI-ul ei."}</p>;
  }
  return <>
    <ChoiceSearch id="accountant-search" label="Caută partenerul" total={page.total} value={q} onChange={setQ} />
    <Label htmlFor="accountant-partner">Partener</Label>
    <Select id="accountant-partner" value={value} disabled={disabled} onChange={(e) => onChange(e.target.value, choices.find((p) => p.cui === e.target.value))}>
      <option value="">{s.accountant.cui ? "Fără contabil" : "Alege partenerul"}</option>
      {s.accountant.cui && !choices.some((p) => p.cui === s.accountant.cui) ? <option value={s.accountant.cui}>CUI {s.accountant.cui}</option> : null}
      {choices.map((p) => <option key={p.id} value={p.cui!}>{p.name || p.cui} (CUI {p.cui})</option>)}
    </Select>
    <PageNav page={page} label="Parteneri" rows={0} />
  </>;
}
