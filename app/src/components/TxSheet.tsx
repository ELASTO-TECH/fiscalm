"use client";
import { Button, Input, Select, Label, Form, Actions, Panel, useReason, detailListStyle, noteLeftStyle, sectionHeadingStyle } from "./Controls";
// A transaction's sheet (`tx`): what moved, what explains it, and for a row De explicat (or the user's own explanation)
// the form that explains it: De la cine (Către cine for a debit), Ce acoperă and, when the amounts differ, what the difference is
// (docs/information-architecture.md section 4). The engine decides what can be linked, what closes and what stays owed
// (`tx-link`); the app lists the partner's open invoices, shows the difference and posts the choice.
import { useEffect, useRef, useState, type ReactNode, type Ref } from "react";
import { post } from "@/lib/api";
import { cents, fromCents, curOf, dm, lei, phrase } from "@/lib/format";
import { type CardInvoice, type Label as TransactionLabel, type LinkKind, type MemoryKey, type Partner, type Reason, type Transaction,
  type TxLink, type CoveredRow, type TransactionChoices, type TransactionInvoiceChoice, type TransactionChoiceRows } from "@/lib/types";
import { useApp, useCan, useCompany } from "./context";
import { foundOnly } from "./derive";
import { AddSupplier } from "./NewPartner";
import { partnerName } from "./Partners";
import { KEPT_BY } from "./RememberedList";
import { CloseX, DetailSheet, DocFiles, SHEET_SHAPES, Sheet, SheetHead } from "./Sheets";
import { DetailPages, useDetail } from "./DocumentDetail";
import { PageNav } from "./Paging";
import { ChoiceSearch, useChoicePage, useSelected } from "./TransactionChoices";
import { useExpenseUpload } from "./ExpenseUpload";
import { Act, I, L, Row, Summary } from "./ui";

const transactionFormStyle = "mt-5 min-w-0 [&_fieldset]:m-0 [&_fieldset]:mb-5 [&_fieldset]:min-w-0 [&_fieldset]:border-0 [&_fieldset]:p-0 [&_legend]:mb-3 [&_legend]:text-base [&_legend]:font-semibold";
const transactionChoiceStyle = "min-h-11 cursor-pointer rounded-control bg-inset px-3 py-3 has-[:checked]:bg-selected";

const gridChoice = "m-0! min-h-11 cursor-pointer items-center! gap-2! rounded-control border border-solid border-line px-2.5 py-2 has-checked:border-action has-checked:bg-selected";

/** A difference's name, as the user picks it; a part still owed reads by the transaction's direction. */
export function reasonLabel(r: Reason, direction: Transaction["direction"]): string {
  return { rest: direction === "credit" ? "Rest de încasat" : "Rest de plătit", courier_fee: "Comision curier sau procesator",
    bank_fee: "Comision bancar", fx: "Diferență de curs", other: "Altceva" }[r];
}

const NON_DOCUMENT_KINDS = { label: "Fără document", transfer: "Transfer între conturi", advance: "Avans de trezorerie" };
const KIND_LABEL: Record<LinkKind, string> = { documents: "Factură emisă", ...NON_DOCUMENT_KINDS };
/** A debit's answers: a bon or chitanță uploaded from here explains it (document-upload with `tx`); one whose invoice
 * hasn't come yet waits for it (tx-await), reserving nothing. */
type Kind = LinkKind | "receipt" | "await";
const DEBIT_LABEL: Record<Kind, string> = { documents: "Factură", await: "Aștept factura", receipt: "Bon / chitanță", ...NON_DOCUMENT_KINDS };
/** Fără document's labels (fiscalm.links.LABELS). */
export const LABEL_NAME: Record<TransactionLabel, string> = { bank_fee: "Comision bancar", interest: "Dobândă",
  personal: "Cheltuială personală", other: "Altceva" };

export function TxSheet({ id, onClose }: { id: string; onClose: () => void }) {
  return <DetailSheet kind="transaction" id={id} onClose={onClose}><TxBody key={id} id={id} onClose={onClose} /></DetailSheet>;
}

function TxBody({ id, onClose }: { id: string; onClose: () => void }) {
  const allowed = useCan("member");
  const s = useCompany();
  const t = s.transactions.rows.find((r) => r.id === id)!;
  // the explanation being changed (its id): a different one arriving meanwhile shows instead of the form
  const [editing, setEditing] = useState<string | null>(null);
  const credit = t.direction === "credit";
  const cur = curOf(t.currency);
  const who = t.counterparty || t.details || (credit ? "Intrare în cont" : "Ieșire din cont");
  const link = t.explanation && "link" in t.explanation ? t.explanation.link : undefined;
  const what = useDetail().transaction!.said;
  return (
    <Sheet onClose={onClose} cls={SHEET_SHAPES.transaction.cls} label={`${who}, ${credit ? "+" : "−"}${lei(t.amount)} ${cur}`}>
      <CloseX onClose={onClose} />
      <SheetHead amount={t.amount} sign={credit ? "+" : "−"} cur={cur} sub={who} />
      <dl className={`${detailListStyle} gap-y-1! border-0 border-y border-solid border-line py-3`}>
        <dt>Data</dt><dd>{dm(t.date, s.today)}</dd>
        {t.account ? <><dt>Cont</dt><dd>{`cont ${t.account}`}</dd></> : null}
        {t.orig ? <><dt>Suma originală</dt><dd>{`${lei(t.orig.amount)} ${curOf(t.orig.currency)}`}</dd></> : null}
        {t.details && t.details !== who ? <><dt>Detalii</dt><dd>{t.details}</dd></> : null}
        {t.awaiting && !link ? <><dt>Aștept factura</dt>
          <dd>{phrase(t.awaiting.note, dm(t.awaiting.at.slice(0, 10), s.today))}</dd></> : null}
        {t.order && !link ? <><dt>Comandă</dt><dd>{t.order}</dd></> : null}
        {what && !link ? (
          <><dt>{what.proposal ? "Propunere" : t.explanation ? "Explicație" : "Document"}</dt>
            <dd>{what.to ? <L to={what.to}>{what.text}</L> : what.text}</dd></>
        ) : null}
      </dl>
      {t.explanation?.kind === "collection" && t.explanation.settlement ? <Panel className="my-4">
        <dl className={`${detailListStyle} py-2`}><dt>Comision curier sau procesator</dt><dd>{lei(s.settlements?.find((r) => r.id === (t.explanation?.kind === "collection" ? t.explanation.settlement : null))?.fee ?? "0.00")} {cur}</dd></dl>
      </Panel> : null}
      {t.card && !t.card_owner ? allowed && <CardOwner t={t} /> : link && (!allowed || editing !== link.id) ? <Linked key={link.id} t={t} link={link} onChange={() => setEditing(link.id)} />
        : allowed && foundOnly(t) && editing !== "found"
          ? <Actions><Button type="button" className="btn g" onClick={() => setEditing("found")}>Schimbă explicația</Button></Actions>
        : allowed && t.can_link ? <Explain key={link?.id ?? ""} t={t} link={link} onDone={() => setEditing(null)}
          onCancel={t.explanation ? () => setEditing(null) : undefined} />
        : null}
    </Sheet>
  );
}

function CardOwner({ t }: { t: Transaction }) {
  const { view } = useApp();
  return <section aria-labelledby="card-owner">
    <div className={sectionHeadingStyle}><h2 id="card-owner">Titularul cardului •••• {t.card}</h2></div>
    <Actions>
      {/* the firm whose account it paid from is the likely owner: first and the main button */}
      {[...view.companies].sort((a, b) => Number(b.key === t.company) - Number(a.key === t.company)).map((co) =>
        <Act key={co.key} action="card-owner" body={{ tx: t.id, owner: co.key }} label={`Cardul firmei ${co.name}`} cls={co.key === t.company ? "btn" : "btn g"} />)}
      <Act action="card-owner" body={{ tx: t.id, owner: "personal" }} label="Card personal" cls="btn g" />
    </Actions>
  </section>;
}

/** A part that replaces another inside the open sheet takes the focus when the element that had it went with it (on the
 * sheet's first render the Sheet has already set the focus in its layout effect). */
function useTakeFocus<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  useEffect(() => {
    const el = ref.current;
    if (el && !el.closest(".sheet")?.contains(document.activeElement)) el.focus();
  }, []);
  return ref;
}

/** The user's explanation: what it covers or says the transaction is, when and by whom; changed or undone where it is
 * recorded (`link.tx`, for a transfer maybe the other end). */
function Linked({ t, link, onChange }: { t: Transaction; link: TxLink; onChange: () => void }) {
  const allowed = useCan("member");
  const s = useCompany();
  const heading = useTakeFocus<HTMLHeadingElement>();
  return (
    <section aria-labelledby="tx-linked">
      <div className={sectionHeadingStyle}><h2 id="tx-linked" tabIndex={-1} ref={heading}>{link.kind === "documents" ? "Ce acoperă" : link.kind === "receipt" ? DEBIT_LABEL.receipt : KIND_LABEL[link.kind]}</h2></div>
      {link.kind === "documents" ? <Covered t={t} link={link} /> : <Marked t={t} />}
      <Panel className="my-4">
        <dl className={`${detailListStyle} py-2`}><dt>Explicată</dt><dd>{[dm(link.at.slice(0, 10), s.today),
          link.rule ? BY_RULE[link.rule] : link.by].filter(Boolean).join(", ")}</dd></dl>
      </Panel>
      {allowed && t.can_link ? (
        <Actions>
          {/* a transfer is changed where it is recorded (its documents would be the other direction's) */}
          {link.tx === t.id && link.kind !== "receipt" ? <Button type="button" className="btn g" onClick={onChange}>Schimbă explicația</Button> : null}
          <Act action="tx-unlink" body={{ tx: link.tx, was: link.id }} label="Anulează asocierea" cls="btn g" confirm={{
            text: `Anulezi asocierea tranzacției de ${lei(t.amount)} ${curOf(t.currency)} din ${dm(t.date, s.today)}? ${unlinkEffect(link.kind)}`,
            yes: "Anulează asocierea", danger: true,
          }} />
        </Actions>
      ) : null}
    </section>
  );
}

function unlinkEffect(kind: TxLink["kind"]) {
  if (kind === "documents") return "Facturile și plățile asociate revin la starea anterioară.";
  if (kind === "transfer") return "Ambele tranzacții revin în lista „De explicat”.";
  const back = "Tranzacția revine în lista „De explicat”.";
  return kind === "receipt" ? `${back} Bonul rămâne în „Bonuri și chitanțe”.` : back;
}

/** Who made an explanation no person made (links.apply_rules). */
const BY_RULE = { saved: "prin regula salvată", bank: "conform extrasului", transfer: "transfer identificat în ambele conturi",
  ai: "prin serviciul AI", order: "după e-mailul comenzii" };

/** What a label, an advance, a transfer or a bon says; a transfer's other end and a bon open their own sheets. */
function Marked({ t }: { t: Transaction }) {
  const s = useCompany();
  const e = t.explanation;
  const other = e?.kind === "transfer" && e.other ? s.transactions.rows.find((x) => x.id === e.other) : undefined;
  const bon = useDetail().transaction?.said;
  const rows: [string, ReactNode][] = e?.kind === "label" ? [["Tip", LABEL_NAME[e.label]], ["Notă", e.note ?? ""]]
    : e?.kind === "receipt" ? [["Bon", bon?.to ? <L to={bon.to}>{bon.text}</L> : bon?.text ?? ""]]
    : e?.kind === "advance" ? [["Administratorul sau asociatul", e.who]]
    : [["Celălalt cont", other ? <L to={{ tx: other.id }}>{[other.account ? `cont ${other.account}` : "", dm(other.date, s.today)]
      .filter(Boolean).join(", ")}</L> : "Nu s-a găsit o singură tranzacție pentru acest transfer."]];
  return (
    <Panel className="my-4">
      {rows.filter(([, v]) => v).map(([k, v]) => <dl key={k} className={`${detailListStyle} py-2`}><dt>{k}</dt><dd>{v}</dd></dl>)}
    </Panel>
  );
}

/** What documents a link covers: each part with what is left of it, the partner and the named difference. */
function Covered({ t, link }: { t: Transaction; link: TxLink }) {
  const s = useCompany();
  const rows = useDetail().related.data as CoveredRow[];
  const credit = t.direction === "credit";
  const partner = s.partners.find((p) => p.id === link.partner);
  const diff = cents(link.difference);
  return <>
    <Panel padded={false} className="my-4"><DetailPages />{rows.map((row) => row.kind === "invoice"
      ? <Row key={`i-${row.id}`} icon={credit ? "invoice" : "receipt"} title={`Factura ${row.number}`}
        sub={row.closed || cents(row.left) === 0n ? "Acoperită integral" : `Rămâne ${lei(row.left)} ${curOf(row.currency)} ${credit ? "de încasat" : "de plătit"}`}
        subcls={row.closed ? "ok" : ""} val={`${lei(row.amount)} ${curOf(row.currency)}`} to={credit ? { iss: row.id } : { inv: row.id }} />
      : <Row key={`p-${row.id}`} icon="bank" title={row.payment.payee} sub={row.payment.details || row.payment.ref || "Plată pregătită"} to={{ tab: "plati" }} />)}</Panel>
    <Panel className="my-4">
      {partner ? <dl className={`${detailListStyle} py-2`}><dt>{credit ? "Plătitor" : "Beneficiar"}</dt><dd><L to={{ p: partner.id }}>{partnerName(partner)}</L></dd></dl> : null}
      {link.rule === "order" ? <dl className={`${detailListStyle} py-2`}><dt>Comandă</dt><dd>{link.note}</dd></dl>
        : diff !== 0n && link.reason ? <dl className={`${detailListStyle} py-2`}><dt>Diferența</dt>
        <dd>{`${lei(fromCents(diff < 0n ? -diff : diff))} ${curOf(link.currency)}, ${link.reason === "other" ? link.note : reasonLabel(link.reason as Reason, t.direction)}`}</dd></dl> : null}
    </Panel>
  </>;
}

type PartyLabel = Pick<Partner, "name" | "cui">;

/** Options are replaced page by page; the parent retains only explicitly selected records. */
function Covers({ initial, initialPartner, picked, payment, partner, t, currency, disabled, fresh, onPick, onPay, onTracked }: {
  initial: TransactionChoices["pages"]; initialPartner: string; picked: TransactionInvoiceChoice[]; payment: TransactionChoiceRows["payments"] | null; partner: string;
  t: Transaction; currency?: string; disabled: boolean; fresh: boolean; onPick: (row: TransactionInvoiceChoice) => void;
  onPay: (row: TransactionChoiceRows["payments"]) => void; onTracked: (partner: string | null | undefined, party: PartyLabel) => void;
}) {
  const s = useCompany();
  const [q, setQ] = useState(""), [payQ, setPayQ] = useState("");
  // after an invoice from history is tracked, the sheet's first pages are stale: both lists are read again
  const first = partner === initialPartner && !fresh;
  const offered = useChoicePage(t.id, "invoices", !q && first ? initial.invoices : undefined, q, partner, !partner);
  const prepared = useChoicePage(t.id, "payments", !payQ ? initial.payments : undefined, payQ);
  // none of exactly this amount: the section stays hidden, a search over the whole file finds one paid with a fee
  const [look, setLook] = useState(false);
  const hidden = picked.filter(r => !offered.data.some(item => item.id === r.id));
  const searchable = t.direction === "debit" && (t.currency === "RON" || t.orig?.currency === "RON");
  return <fieldset disabled={disabled}>
    <legend>Ce acoperă</legend>
    <ChoiceSearch id="tx-invoice-search" label="Caută facturile" total={offered.total} value={q} onChange={setQ} />
    <PageNav page={offered} label="Facturi" />
    {partner && !payment && !offered.loading && !offered.error && !offered.total && !q ? <Missing t={t} /> : null}
    {hidden.length > 0 && <details>
      <Summary>Facturi alese în afara listei ({hidden.length})</Summary>
      {hidden.map(r => <Button type="button" className="btn g mb-1 w-full! justify-between!" key={r.id} onClick={() => onPick(r)}
        aria-label={`Scoate factura ${r.number} din selecție`}>
        <span className="min-w-0 wrap-anywhere">{r.number}</span>
        <span className="ml-auto tabular-nums">{lei(r.left)} {curOf(r.currency)}</span><I n="x" /></Button>)}
    </details>}
    {offered.data.map((r) => <Label key={r.id} className={transactionChoiceStyle} htmlFor={`tx-i-${r.id}`}>
      <Input id={`tx-i-${r.id}`} type="checkbox" checked={picked.some(item => item.id === r.id)} onChange={() => onPick(r)}
        disabled={!!currency && currency !== r.currency} />
      <span className="min-w-0 flex-1 wrap-anywhere">{`Factura ${r.number}${r.date ? `, ${dm(r.date, s.today)}` : ""}`}</span>{" "}
      <span className="ml-auto shrink-0 text-xs text-muted tabular-nums">{`${cents(r.left) !== cents(r.total) ? "rest " : ""}${lei(r.left)} ${curOf(r.currency)}`}</span>
    </Label>)}
    {t.direction === "credit" && partner ? <Earlier t={t} partner={partner} first={first ? initial.history : undefined} onTracked={onTracked} /> : null}
    {!prepared.total && !payQ && !look && searchable && !prepared.loading
      ? <p className="mt-3"><Button type="button" className="btn g" onClick={() => setLook(true)}>Caută o plată pregătită</Button></p> : null}
    {prepared.total || payQ || look || payment ? <><p className="mt-5 mb-1 text-base font-semibold">Plăți pregătite</p>
      <p className={noteLeftStyle}>Dacă alegi o plată, se debifează facturile.</p>
      <ChoiceSearch id="tx-payment-search" label="Caută plățile pregătite" total={prepared.total} value={payQ} onChange={setPayQ} always focus={look} />
      <PageNav page={prepared} label="Plăți pregătite" />
      {payment && !prepared.data.some(p => p.id === payment.id) && <Button type="button" className="btn g" onClick={() => onPay(payment)}>
        <I n="x" />Renunță la plata către {payment.payment.payee}</Button>}
      {prepared.data.map((row) => <Label key={row.id} className={transactionChoiceStyle} htmlFor={`tx-p-${row.id}`}>
        <Input id={`tx-p-${row.id}`} type="checkbox" checked={payment?.id === row.id} onChange={() => onPay(row)} />
        <span className="min-w-0 flex-1 wrap-anywhere">{row.payment.payee}{row.payment.details || row.payment.ref ? `, ${row.payment.details || row.payment.ref}` : ""}</span>{" "}
        <span className="ml-auto shrink-0 text-xs text-muted tabular-nums">{`${lei(row.payment.amount)} lei`}</span>
      </Label>)}</> : null}
  </fieldset>;
}

/** No open invoice of the partner in the transaction's currency: what is missing and, for a credit, where an invoice
 * issued before fiscalm comes in (Setări › Firme, Facturi anterioare: SPV XML or PDF). */
function Missing({ t }: { t: Transaction }) {
  const s = useCompany();
  const manage = useCan("manage_firms");
  if (t.direction !== "credit") return <p className={noteLeftStyle}>{`Partenerul nu are facturi deschise în ${curOf(t.currency)}.`}</p>;
  return <p className={`${noteLeftStyle} [&_a]:font-semibold [&_a]:text-ink [&_a]:underline [&_a]:underline-offset-4`}>
    {`Clientul nu are facturi de încasat în ${curOf(t.currency)}. `}
    {manage ? <L to={{ co: s.co, tab: "setari", sec: "firme" }} at={`hist-${s.co}`}>Importă facturi din alt program</L>
      : "Un administrator poate importa facturile emise în alt program."}
  </p>;
}

/** The partner's invoices from history (before the start date) in the credit's currency: never collected as they are.
 * A person who manages firms opens one for its full total (`history-track`); it then shows above, like any open
 * invoice, and the payments already received are linked to it one by one. */
function Earlier({ t, partner, first, onTracked }: {
  t: Transaction; partner: string; first?: TransactionChoices["pages"]["history"]; onTracked: (partner: string | null | undefined, party: PartyLabel) => void;
}) {
  const s = useCompany();
  const { run, busy } = useApp();
  const manage = useCan("manage_firms");
  const rows = useChoicePage(t.id, "history", first, "", partner);
  if (!rows.total) return null;
  return <section aria-labelledby="tx-history" className="mt-5">
    <p id="tx-history" className="mb-1 text-base font-semibold">Facturi din istoric</p>
    <p className={`${noteLeftStyle} mb-3`}>{manage ? "Ca să asociezi o încasare, alege factura pe care vrei să o urmărești."
      : "Un administrator poate trece aceste facturi la „De încasat”."}</p>
    <PageNav page={rows} label="Facturi din istoric" />
    <div className="grid gap-2">{rows.data.map((r) => <div key={r.id} className="flex items-center justify-between gap-3 rounded-control bg-inset px-3 py-2">
      <div className="min-w-0"><p className="wrap-anywhere">{`Factura ${r.number}`}</p>
        <p className="text-xs text-muted tabular-nums">{`${dm(r.issue_date, s.today)}, ${lei(r.total)} ${curOf(r.currency)}`}</p></div>
      {manage ? <Button type="button" className="btn g shrink-0" disabled={busy} onClick={() => void run(s.co, () => post("history-track",
        { co: s.co, sha: r.id.replace(/^history:/, "") }), {
          text: `Treci factura ${r.number} la „De încasat” cu suma integrală de ${lei(r.total)} ${curOf(r.currency)}? Apoi asociezi încasările din extras.`,
          yes: "Urmărește încasarea",
        }, (res) => { if (res.ok) onTracked(res.done?.partner, { name: r.party_name, cui: r.party_cui }); return false; })}>Urmărește încasarea</Button> : null}
    </div>)}</div>
  </section>;
}

/** The amounts side by side and, when they differ, what the difference is: only the reasons the engine says fit it. */
function Difference({ t, money, docs, cur, what, reasons, reason, note, onReason, onNote }: {
  t: Transaction; money: string; docs: bigint; cur: string; what: string; reasons: Reason[]; reason: Reason | "";
  note: string; onReason: (r: Reason) => void; onNote: (n: string) => void;
}) {
  const diff = cents(money) - docs;
  const { busy } = useApp();
  return (
    <>
      <Panel className="my-4">
        <dl className={`${detailListStyle} py-2`}><dt>Tranzacția</dt><dd>{`${lei(money)} ${cur}`}</dd></dl>
        <dl className={`${detailListStyle} py-2`}><dt>{what}</dt><dd>{`${lei(fromCents(docs))} ${cur}`}</dd></dl>
        {diff !== 0n ? <dl className={`${detailListStyle} py-2`}><dt>Diferență</dt>
          <dd>{`${lei(fromCents(diff < 0n ? -diff : diff))} ${cur} ${diff < 0n ? "mai puțin" : "mai mult"}`}</dd></dl> : null}
      </Panel>
      {diff !== 0n ? (
        <fieldset disabled={busy}>
          <legend>Motivul diferenței</legend>
          {reasons.map((r) => (
            <Label key={r} className={transactionChoiceStyle} htmlFor={`tx-r-${r}`}>
              <Input id={`tx-r-${r}`} type="radio" name="tx-reason" checked={reason === r} onChange={() => onReason(r)} />
              {reasonLabel(r, t.direction)}
            </Label>
          ))}
          {reason === "other" ? (
            <>
              <Label htmlFor="tx-note">Descrierea diferenței</Label>
              <Input id="tx-note" value={note} onChange={(e) => onNote(e.target.value)} maxLength={200} autoComplete="off" />
            </>
          ) : null}
        </fieldset>
      ) : null}
    </>
  );
}

function TransactionPartner({ t, value, selected, disabled, choose }: {
  t: Transaction; value: string; selected?: PartyLabel; disabled: boolean; choose: (value: string, partner?: PartyLabel) => void;
}) {
  const initial = useDetail().transaction!.choices;
  const [q, setQ] = useState("");
  const partners = useChoicePage(t.id, "partners", !q ? initial.partners : undefined, q);
  const credit = t.direction === "credit", label = credit ? "Plătitor" : "Furnizorul facturii";
  return <fieldset disabled={disabled}>
    <legend>{label}</legend>
    <ChoiceSearch id="tx-partner-search" label="Caută partenerul" total={partners.total} value={q} onChange={setQ} />
    <PageNav page={partners} label="Parteneri" />
    <Select id="tx-partner" aria-label={label} value={value} disabled={disabled}
      onChange={(e) => choose(e.target.value, partners.data.find((p) => p.id === e.target.value))}>
      <option value="">Alege partenerul</option>
      {value && !partners.data.some((p) => p.id === value) ? <option value={value}>{selected?.name || selected?.cui ? partnerName(selected) : "Partener fără nume"}</option> : null}
      {partners.data.map((p) => <option key={p.id} value={p.id}>{partnerName(p)}</option>)}
    </Select>
    {!credit && <AddSupplier label="Adaugă un furnizor" select={p => { setQ(""); choose(p.id, p); }} />}
  </fieldset>;
}

/** Changing the beneficiary or the documents invalidates the old payment and difference. */
function useCoverage(t: Transaction, link?: TxLink) {
  const s = useCompany();
  const initial = useDetail().transaction!.choices;
  const [was] = useState(link?.id ?? "");
  const offers = link ? [] : initial.proposed?.data ?? [];
  const offer = offers[0];
  const [initialPartner] = useState(link?.partner ?? offer?.partner ?? t.partner ?? "");
  const [partner, setPartner] = useState(initialPartner);
  const [partnerChoice, setPartnerChoice] = useState<PartyLabel | undefined>(s.partners.find((p) => p.id === initialPartner));
  const restored = useSelected(t.id, initial.selected!);
  const [ready, setReady] = useState(!initial.selected!.next_cursor);
  const [chosen, setChosen] = useState(initial.selected!.data.length || offer?.partner !== initialPartner ? initial.selected!.data : offers);
  if (!ready && !restored.loading && !restored.error) {
    setChosen(restored.data[0]); setReady(true);
  }
  const [payment, setPayment] = useState<TransactionChoiceRows["payments"] | null>(null);
  const [reason, setReason] = useState<Reason | "">(link?.kind === "documents" ? (link.reason as Reason | null) ?? "" : "");
  const [note, setNote] = useState(link?.kind === "documents" ? link.note : "");
  const [keep, setKeep] = useState(false);
  const change = (rows: TransactionInvoiceChoice[], pay: typeof payment = null) => {
    setPayment(pay); setChosen(rows); setReason(""); setNote("");
  };
  const choose = (value: string, p?: PartyLabel) => {
    if (value !== partner) { change([]); setKeep(false); }
    setPartner(value); setPartnerChoice(p);
  };
  const onPick = (row: TransactionInvoiceChoice) => change(chosen.some(r => r.id === row.id)
    ? chosen.filter(r => r.id !== row.id) : [...chosen, row].sort((a, b) => a.position - b.position));
  const onPay = (row: TransactionChoiceRows["payments"]) => change([], payment?.id === row.id ? null : row);
  return { was, initial, initialPartner, partner, partnerChoice, choose, ready, restored, chosen, payment, onPick, onPay,
    reason, note, keep, setReason, setNote, setKeep };
}

function LinkForm({ t, link, onDone, onCancel }: {
  t: Transaction; link?: TxLink; onDone: () => void; onCancel?: () => void;
}) {
  const s = useCompany();
  const { run, busy } = useApp();
  const { was, initial, initialPartner, partner, partnerChoice, choose, ready, restored, chosen, payment, onPick, onPay,
    reason, note, keep, setReason, setNote, setKeep } = useCoverage(t, link);
  const [tracked, setTracked] = useState(0); // invoices from history tracked from this form: its lists are read again
  const credit = t.direction === "credit", by = keyFor(t, "documents", "");
  // a card's original amount by its size, as the engine reads it (links.plan)
  const amountIn = (c: string) => t.currency === c ? t.amount : t.orig?.currency === c ? t.orig.amount.replace("-", "") : null;
  const one = payment ? "RON" : chosen[0]?.currency;
  const money = one ? amountIn(one) ?? "0.00" : t.amount;
  const docs = payment ? cents(payment.payment.amount) : chosen.reduce((n, r) => n + cents(r.left), 0n);
  const diff = one ? cents(money) - docs : 0n;
  const reasons = diff !== 0n ? s.transactions.reasons[t.direction][diff < 0n ? "less" : "more"].filter((r) => !(payment && r === "rest")) : [];
  const why = !ready ? "" : !one ? (credit ? "Alege o factură emisă." : "Alege o factură sau o plată pregătită.")
    : diff !== 0n && (!reason || !reasons.includes(reason)) ? "Alege motivul diferenței."
      : diff !== 0n && reason === "other" && !note.trim() ? "Descrie diferența." : "";
  const hint = useReason(why);
  const proposal = !link && initial.proposed?.data.length === 1 ? initial.proposed.data[0] : null;
  const quick = proposal && partner === proposal.partner && ready && !keep && !diff && chosen.length === 1 && chosen[0].id === proposal.id;
  const send = () => void run(s.co, () => post("tx-link", {
    co: s.co, tx: link?.tx ?? t.id, invoices: payment ? "" : chosen.map((r) => r.id).join(","), payment: payment?.payment.item_id ?? "",
    ...(credit && chosen.some((r) => r.partner !== partner) ? { holder: partner } : {}),
    reason: diff !== 0n ? reason : "", note: diff !== 0n && reason === "other" ? note.trim() : "", was, remember: keep && by ? by : "",
  }), undefined, (r) => { if (r.ok) onDone(); return false; });
  return <Form className={transactionFormStyle} onSubmit={(e) => e.preventDefault()}>
    {quick && <Actions>
      <Button type="button" className="btn" disabled={busy} onClick={() => void run(s.co,
        () => post("tx-link", { co: s.co, tx: t.id, invoices: proposal.id }), undefined, () => { onDone(); return false; })}>
        Asociază factura {proposal.number}</Button>
    </Actions>}
    <TransactionPartner t={t} value={partner} selected={partnerChoice} disabled={!ready || busy} choose={choose} />
    {!ready ? <PageNav page={restored} /> : null}
    <Covers key={`${partner}:${tracked}`} fresh={tracked > 0} onTracked={(p, party) => {
      if (p && p !== partner) choose(p, party);
      setTracked((n) => n + 1);
    }} initial={initial} initialPartner={initialPartner} picked={chosen} payment={payment}
      partner={partner} t={t} currency={chosen[0]?.currency} disabled={!ready || busy} onPick={onPick} onPay={onPay} />
    {ready && one ? <Difference t={t} money={money} docs={docs} cur={curOf(one)} reasons={reasons} reason={reason} note={note}
      what={payment ? "Plata pregătită" : chosen.length > 1 ? "Facturile alese" : "Factura aleasă"} onReason={setReason} onNote={setNote} /> : null}
    {by ? <Keep t={t} by={by} on={keep} onChange={setKeep} /> : null}
    <Actions>
      {hint.line}
      <Button type="button" className="btn" disabled={busy || !ready || !!why} aria-describedby={hint.id} onClick={send}>Asociază tranzacția</Button>
      {onCancel ? <Button type="button" className="btn g" disabled={busy} onClick={onCancel}>Renunță</Button> : null}
    </Actions>
  </Form>;
}

function ChoiceGrid<T extends string>({ name, labels, value, onChange, selectedRef }: {
  name: "tx-kind" | "tx-label"; labels: Partial<Record<T, string>>; value: T | ""; onChange: (choice: T) => void; selectedRef?: Ref<HTMLInputElement>;
}) {
  const prefix = name === "tx-kind" ? "tx-k" : "tx-l";
  return <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,9rem),1fr))] gap-2">
    {(Object.keys(labels) as T[]).map((choice) => {
      const id = `${prefix}-${choice}`;
      return <Label key={choice} className={gridChoice} htmlFor={id}>
        <Input id={id} type="radio" name={name} checked={value === choice} ref={value === choice ? selectedRef : undefined} onChange={() => onChange(choice)} />
        {labels[choice]}
      </Label>;
    })}
  </div>;
}

/** What the transaction is, then its form: documents (LinkForm), a bon (Receipt) or a label, a transfer, an advance
 * (MarkForm). A line the bank marks as its fee or interest starts on Fără document with that label; a card payment no
 * partner or invoice points to starts on its bon (a merchant abroad has no invoice to cover). */
function Explain({ t, link, onDone, onCancel }: { t: Transaction; link?: TxLink; onDone: () => void; onCancel?: () => void }) {
  const kept = keptOf(t), missing = t.proposal?.kind === "ai" && t.proposal.as.kind === "missing" ? t.proposal.as : undefined;
  const proposed = useDetail().transaction!.choices.proposed?.data ?? [];
  // one tap confirms one invoice; several (the AI's) start the form preselected, confirmed there
  const offer = link || proposed.length !== 1 ? undefined : proposed[0];
  // a bon only explains a debit nothing explains yet (its matcher skips the user's explanations), so not when changing one
  const debit = t.direction === "debit";
  const labels: Partial<Record<Kind, string>> = !debit ? KIND_LABEL : link ? { ...KIND_LABEL, documents: DEBIT_LABEL.documents } : DEBIT_LABEL;
  const [kind, setKind] = useState<Kind>(link?.kind ?? (debit && t.awaiting ? "await" : kept?.kind
    ?? (t.bank_says && !offer ? "label" : debit && !offer && (missing ? missing.document === "receipt" : t.card && !t.partner && !t.proposal)
      ? "receipt" : "documents")));
  const first = useTakeFocus<HTMLInputElement>();
  const { busy } = useApp();
  return (
    <>
      <div className={transactionFormStyle}><fieldset disabled={busy}>
        <legend>Cum explici tranzacția?</legend>
        <ChoiceGrid name="tx-kind" labels={labels} value={kind} onChange={setKind} selectedRef={first} />
      </fieldset></div>
      {kind === "documents" ? <>
        {debit && missing?.document === "invoice" ? <Upload label="Încarcă factura" /> : null}
        <LinkForm t={t} link={link} onDone={onDone} onCancel={onCancel} />
      </>
        : kind === "receipt" ? <Receipt t={t} />
        : kind === "await" ? <Awaiting t={t} />
        : <MarkForm key={kind} t={t} kind={kind} link={link} onDone={onDone} onCancel={onCancel} />}
    </>
  );
}

/** Bon / chitanță: one photo, uploaded as this debit's bon, or a file already uploaded with no data of its own yet
 * (`tx-receipt`); either takes the debit's amount, day and card. */
function Receipt({ t }: { t: Transaction }) {
  const { today } = useCompany();
  const amount = t.orig ?? t;
  const payment = `${lei(amount.amount.replace("-", ""))} ${curOf(amount.currency)} din ${dm(t.date, today)}`;
  const first = useDetail().transaction?.choices.receipts;
  const unread = useChoicePage(t.id, "receipts", first, "", undefined, !first);
  return <>
    <p className={noteLeftStyle}>Bonul preia data și suma plății.</p>
    <Upload tx={t.id} label="Încarcă bonul" />
    {unread.total ? <section aria-label="Bonuri încărcate fără date" className="grid gap-2">
      <h3 className={sectionHeadingStyle}>Sau alege un bon deja încărcat</h3>
      <PageNav page={unread} label="Bonuri încărcate" />
      {unread.data.map((d) => <Panel key={d.id}>
        <L to={{ doc: d.id }}>{uploadName(d, today)}</L>
        {d.files.length ? <DocFiles d={d} small /> : null}
        <Act action="tx-receipt" body={{ tx: t.id, id: d.id }} label="Asociază bonul" cls="btn g"
          confirm={{ text: `Asociezi acest bon cu plata de ${payment}?`, yes: "Asociază bonul" }} />
      </Panel>)}
    </section> : null}
  </>;
}

/** An upload with no data of its own yet, by what was read of it (its shop, amount and day), else by its upload day. */
function uploadName(d: CardInvoice, today: string): string {
  const { uploaded, read } = d.upload!;
  const amount = read?.amount ? `${lei(read.amount)}${read.currency ? ` ${curOf(read.currency)}` : ""}` : "";
  return phrase(read?.vendor, amount, read?.date && dm(read.date, today)) || `Bon încărcat pe ${dm(uploaded, today)}`;
}

/** A document uploaded from a debit's sheet: as its bon, which takes the debit's sum and day (`tx`), or as an invoice that
 * keeps its own, read like any upload and matched by them. */
function Upload({ tx, label }: { tx?: string; label: string }) {
  const up = useExpenseUpload(tx);
  return up ? <Actions>
    {up.input}
    <Button type="button" className="btn" disabled={up.busy} aria-busy={up.busy} onClick={up.pick}>
      <I n="camera" />{up.busy ? "Se încarcă…" : label}
    </Button>
  </Actions> : null;
}

/** Aștept factura: the debit stays to explain, last in De explicat, with an optional note; it can stop waiting. */
function Awaiting({ t }: { t: Transaction }) {
  const [note, setNote] = useState("");
  if (t.awaiting) return <Actions>
    <Act action="tx-await" body={{ tx: t.id, on: "0" }} label="Nu mai aștept factura" cls="btn g" />
  </Actions>;
  return <div className={transactionFormStyle}>
    <p className={noteLeftStyle}>Tranzacția rămâne la sfârșitul listei „De explicat” până când o asociezi.</p>
    <Label htmlFor="tx-await">Ce factură aștepți (opțional)</Label>
    <Input id="tx-await" value={note} onChange={(e) => setNote(e.target.value)} maxLength={200} autoComplete="off" />
    <Actions><Act action="tx-await" body={{ tx: t.id, on: "1", note: note.trim() }} label="Aștept factura" /></Actions>
  </div>;
}

const MARK: Record<Exclude<LinkKind, "documents">, string> = { label: "Marchează fără document", transfer: "Marchează ca transfer",
  advance: "Marchează ca avans" };

/** Fără document (a label and a note for the accountant), Transfer între conturi, Avans (who). */
function MarkForm({ t, kind, link, onDone, onCancel }: {
  t: Transaction; kind: Exclude<LinkKind, "documents">; link?: TxLink; onDone: () => void; onCancel?: () => void;
}) {
  const s = useCompany();
  const { run, busy } = useApp();
  const [was] = useState(link?.id ?? "");
  const said = keptOf(t), kept = said?.kind === kind ? said : undefined;
  const same = link?.kind === kind ? link : kept;
  const [label, setLabel] = useState<TransactionLabel | "">(kind === "label" ? (same?.reason as TransactionLabel | null) ?? t.bank_says ?? "" : "");
  const [text, setText] = useState(same?.note ?? "");
  // a Fără document or Avans rule applies on its own: saved unless unticked (the bank's own fee needs none)
  const [keep, setKeep] = useState(!t.bank_says);
  const by = kind === "transfer" ? undefined : keyFor(t, kind, label);
  const words = text.trim();
  const why = kind === "advance" && !words ? "Scrie numele administratorului sau al asociatului."
    : kind === "label" && !label ? "Alege tipul tranzacției."
      : kind === "label" && label === "other" && !words ? "Descrie tranzacția în nota pentru contabil." : "";
  const hint = useReason(why);
  const send = () => void run(s.co, () => post("tx-link", {
    co: s.co, tx: link?.tx ?? t.id, kind, reason: kind === "label" ? label : "", note: kind === "label" ? words : "",
    who: kind === "advance" ? words : "", was, remember: keep && by ? by : "",
  }), undefined, (r) => {
    if (r.ok) onDone();
    return false;
  });
  return (
    <Form className={transactionFormStyle} onSubmit={(e) => e.preventDefault()}>
      {kind === "label" ? (
        <fieldset disabled={busy}>
          <legend>Fără document</legend>
          <ChoiceGrid name="tx-label" labels={LABEL_NAME} value={label} onChange={setLabel} />
          <Label htmlFor="tx-mark">Notă pentru contabil</Label>
          <Input id="tx-mark" disabled={busy} value={text} onChange={(e) => setText(e.target.value)} maxLength={200} autoComplete="off" />
        </fieldset>
      ) : kind === "advance" ? (
        <>
          <Label htmlFor="tx-mark">Administratorul sau asociatul</Label>
          <Input id="tx-mark" disabled={busy} value={text} onChange={(e) => setText(e.target.value)} maxLength={100} autoComplete="off" />
        </>
      ) : <p className={noteLeftStyle}>Dacă în alt cont al firmei există o singură tranzacție care se potrivește, ambele apar ca transfer.</p>}
      {by ? <Keep t={t} by={by} on={keep} onChange={setKeep} auto /> : null}
      <Actions>
        <Button type="button" className="btn" disabled={busy || !!why} aria-describedby={hint.id} onClick={send}>{MARK[kind]}</Button>
        {hint.line}
        {onCancel ? <Button type="button" className="btn g" disabled={busy} onClick={onCancel}>Renunță</Button> : null}
      </Actions>
    </Form>
  );
}

/** The explanation a saved rule or the AI proposes: the form starts from it. */
function keptOf(t: Transaction) {
  const p = t.proposal;
  return (p?.kind === "remembered" || p?.kind === "ai") && p.as.kind !== "missing" ? p.as : undefined;
}

/** What an explanation is remembered by (fiscalm.links.memory_keys): a personal card by its card, else the account,
 * else the merchant; nothing for a transfer. */
function keyFor(t: Transaction, kind: LinkKind, label: TransactionLabel | ""): MemoryKey | undefined {
  if (kind === "label" && label === "personal" && t.remember.card) return "card";
  return t.remember.iban ? "iban" : t.remember.name ? "name" : undefined;
}

/** Ține minte: the next transactions of this account, card or merchant get the same explanation on their own
 * (`auto`: Fără document, Avans; also the ones still to explain) or as a proposal (an invoice: picking it stays a person's). */
function Keep({ t, by, on, onChange, auto = false }: { t: Transaction; by: MemoryKey; on: boolean; onChange: (on: boolean) => void; auto?: boolean }) {
  const { busy } = useApp();
  const target = by === "name" && t.card && t.direction === "debit" ? "comerciantul" : KEPT_BY[by].toLowerCase();
  return (
    <div className="my-5 border-0 border-t border-solid border-line pt-4">
      <Label className={transactionChoiceStyle} htmlFor="tx-keep">
        <Input id="tx-keep" type="checkbox" disabled={busy} checked={on} onChange={(e) => onChange(e.target.checked)} aria-describedby="tx-keep-about" />
        Salvează regula
      </Label>
      <p className={noteLeftStyle} id="tx-keep-about">{auto
        ? `Pentru ${target} ${t.remember[by]}, regula se aplică automat tranzacțiilor viitoare și celor încă neexplicate.`
        : `Pentru ${target} ${t.remember[by]}, vei primi o propunere la următoarele tranzacții. Alegi factura de fiecare dată.`}</p>
    </div>
  );
}

/** What a remembered explanation proposes, in words. */
export function keptText(k: { kind: LinkKind; reason: string | null; note: string | null }, partner?: Partner): string {
  if (k.kind === "label") return k.reason === "other" && k.note ? k.note : `Fără document, ${LABEL_NAME[k.reason as TransactionLabel].toLowerCase()}`;
  if (k.kind === "advance") return `Avans, ${k.note ?? ""}`;
  return partner ? `De la ${partnerName(partner)}` : KIND_LABEL[k.kind];
}
