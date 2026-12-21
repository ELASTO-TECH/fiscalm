"use client";
import { Actions, Button, Panel, Skeleton, SkeletonRows, backLinkStyle, rowStyle, rowTextStyle, sectionHeadingStyle, settingsPageStyle } from "./Controls";
// Setări › Facturare: the company's invoice details and series. The engine decides which series is the default and whether one can be
// removed (`remove_refusal`); the app lists them and posts the choice.
import { Fragment, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { coName, type Invoicing } from "@/lib/types";
import { useApp, useCan, useCompany } from "./context";
import { InvoicingFailed, SellerForm, SeriesForm, useInvoicing, useInvoicingRun } from "./Invoicing";
import { CloseX, Sheet, useSheetButton } from "./Sheets";
import { useConfirm } from "./Confirm";
import { Empty, I, L, Title } from "./ui";

export function Facturare() {
  const s = useCompany();
  const { data, failed, set, retry, retrying } = useInvoicing(s.co);
  return <div className={settingsPageStyle}>
    <L to={{ tab: "setari" }} className={backLinkStyle} label="Înapoi la Setări"><I n="arrow-left" />Setări</L>
    <Title>Facturare</Title>
    {data ? <Fragment key={s.co}>
      <InvoiceCompany inv={data} set={set} />
      <SeriesList inv={data} set={set} />
    </Fragment> : failed ? <InvoicingFailed retry={retry} retrying={retrying} /> : <SeriesSkeleton />}
  </div>;
}

type BillingProps = { inv: Invoicing; set: (d: Invoicing) => void };

function InvoiceCompany({ inv, set }: BillingProps) {
  const { busy } = useApp();
  const s = useCompany();
  const member = useCan("member");
  const [editing, setEditing] = useState(false);
  const opener = useSheetButton(editing);
  const unsaved = useRef(false);
  const { ask, dialog } = useConfirm();
  const close = async () => {
    if (busy) return;
    if (unsaved.current && !await ask({ text: "Închizi fără să salvezi datele firmei?", yes: "Închide fără salvare", danger: true })) return;
    setEditing(false);
  };
  const action = inv.seller ? "Modifică datele firmei" : "Completează datele firmei";
  return <section aria-labelledby="invoice-company">
    <div className={sectionHeadingStyle}><h2 id="invoice-company">Datele firmei pe factură</h2></div>
    <Panel padded={false}>
      <div className={`${rowStyle} flex-wrap sm:flex-nowrap`}>
        <div className={`${rowTextStyle} basis-full sm:basis-0 [&_small]:text-muted`}>
          <b>{inv.seller?.legal_name || inv.seller_prefill.legal_name || coName(s)}</b>
          <small>{inv.seller ? [inv.seller.address.city, inv.seller.vat_payer ? "Plătitor de TVA" : "Neplătitor de TVA"].filter(Boolean).join(", ")
            : "Adresa, regimul de TVA și contul bancar"}</small>
        </div>
        {member && <Button ref={opener} variant={inv.seller ? "secondary" : "primary"} disabled={busy} aria-haspopup="dialog" onClick={() => setEditing(true)}>{action}</Button>}
      </div>
    </Panel>
    {member && editing && createPortal(
      <Sheet label={action} onClose={close} busy={busy}>
        <CloseX onClose={close} />
        <SellerForm key={inv.accounts.length} inv={inv} set={set} editing unsavedRef={unsaved} onDone={() => setEditing(false)} />
        {dialog}
      </Sheet>, document.body)}
  </section>;
}

/** The series before they are read: the heading and a card of rows where the list will be. */
function SeriesSkeleton() {
  return <section role="status"><span className="sr-only">Se încarcă…</span>
    <div className={sectionHeadingStyle}><Skeleton className="my-1 h-5 w-40" /></div>
    <Panel padded={false}><SkeletonRows rows={2} icon={false} quiet /></Panel>
  </section>;
}

function SeriesList({ inv, set }: BillingProps) {
  const send = useInvoicingRun(inv.co, set);
  const { busy } = useApp();
  const member = useCan("member");
  const [adding, setAdding] = useState(false);
  const remove = (code: string) => send("series-remove", { code },
    { text: `Ștergi seria ${code}? Nicio factură nu o folosește.`, yes: "Șterge seria", danger: true }, () => false);
  return <section aria-labelledby="serii">
    <div className={sectionHeadingStyle}><h2 id="serii">Serii de facturi</h2></div>
    <Panel padded={false} className="divide-x-0 divide-y divide-solid divide-line">
      {!inv.series.length && <Empty />}
      {inv.series.map((x) => <div key={x.code} className={`${rowStyle} flex-wrap sm:flex-nowrap`}>
        <div className={`${rowTextStyle} basis-full sm:basis-0 [&_small]:text-muted`}>
          <b className="font-semibold!">{x.code}{x.default ? <span className="ml-2 inline-block rounded-control bg-inset px-1.5 align-[1px] text-xs font-semibold leading-5 text-ink">Implicită</span> : null}</b>
          <small>{`Următorul număr: ${x.next_number}`}</small>
          <small>{x.issued === 0 ? "Nicio factură emisă" : x.issued === 1 ? "O factură emisă" : `${x.issued} facturi emise`}</small>
          {member && x.remove_refusal ? <small>{x.remove_refusal}</small> : null}
        </div>
        {member ? <div className="flex flex-wrap gap-2">
          {x.default ? null : <Button variant="secondary" disabled={busy}
            onClick={() => void send("series-default", { code: x.code }, undefined, () => false)}>Setează ca implicită</Button>}
          {x.remove_refusal ? null : <Button variant="secondary" disabled={busy} onClick={() => void remove(x.code)}>Șterge seria</Button>}
        </div> : null}
      </div>)}
    </Panel>
    {member ? adding ? <SeriesForm inv={inv} set={set} onDone={() => {
      setAdding(false);
      setTimeout(() => document.getElementById("series-add")?.focus()); // the form had focus
    }} />
      : <Actions><Button id="series-add" variant="secondary" disabled={busy} onClick={() => setAdding(true)}><I n="plus" /><span>Adaugă o serie</span></Button></Actions> : null}
  </section>;
}
