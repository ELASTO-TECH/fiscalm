"use client";
import { UPLOAD_LABEL, useExpenseUpload } from "./ExpenseUpload";
import { Button, buttonStyle, buttonTone, leadStyle, noteLeftStyle, surfaceStyle } from "./Controls";
import { CodTasks, SettlementTasks } from "./Settlements";
import { useCallback, useState, type ReactElement, type ReactNode } from "react";
import { FIXTURES, actionRole, allowedInShadow, getCandidates, packFile, post } from "@/lib/api";
import { cap, curOf, daysTo, dm, dmt, lei, luna, lunaName, nOf, phrase, weekday } from "@/lib/format";
import { FirmStatementUpload } from "./Accounts";
import { choiceName } from "./FirmScope";
import { coName, isAll, parts, type Ambiguous, type Invoice, type MailProof, type PartnerTask, type PaymentFile, type ReminderTask, type Report, type State, type TaskEntry, type View } from "@/lib/types";
import { Company, useApp, useCan, useCompany } from "./context";
import { anafExpiringSoon, FILE_LIVE_ONLY, findIssued, openInvoices, PAID_HOW, refusalReason, packLabel } from "./derive";
import { ANAF_PORTAL } from "./AnafConnect";
import { NewInvoice, questionLine } from "./Tabs";
import { Dashboard, Overview } from "./Dashboard";
import { bankTasks } from "./BankConnect";
import { PageNav, usePage } from "./Paging";
import { FirmMark, markOf } from "./CompanyLogo";
import { pal } from "@/lib/palette";
import { AccountingLinks, SetupCard } from "./SetupCard";
import { Act, I, L, Task, Title, Summary } from "./ui";

/** A month's pack that can be downloaded now: ready (prepared on the tap) or prepared and not yet marked sent. */
const packToSend = (s: State) => s.reports.find((r) => r.status === "ready" || r.status === "prepared");

/** "Descarcă dosarul": a ready month is prepared on the person's tap (pack-prepare, local) and the ZIP of the version it
 * froze is downloaded; a prepared one downloads as it is, unless the month changed since (`stale`): then the tap prepares
 * a new version, and the old one is never offered. */
function PackDownload({ r }: { r: Report }) {
  const { run, busy } = useApp();
  const s = useCompany();
  const canPrepare = useCan(actionRole("pack-prepare"));
  const { month, version, stale } = r;
  const className = `${buttonStyle} ${buttonTone.primary}`;
  if (r.status !== "ready" && version && !stale) return <a className={className} href={packFile(s.co, month, version)}>Descarcă dosarul</a>;
  if (!canPrepare) return null;
  const download = async () => {
    const res = await run(s.co, () => post("pack-prepare", { co: s.co, month }), undefined, () => false);
    const prepared = res?.ok && res.state?.co === s.co ? res.state.reports.find((x) => x.month === month) : null;
    if (!prepared?.version || prepared.stale || FIXTURES) return;
    const link = document.createElement("a");
    link.href = packFile(s.co, month, prepared.version); document.body.append(link); link.click(); link.remove();
  };
  return <button type="button" className={className} disabled={busy} onClick={download}>{stale ? "Actualizează și descarcă" : "Descarcă dosarul"}</button>;
}

export function PackButtons({ month }: { month: string }) {
  const s = useCompany();
  const r = s.reports.find(x => x.month === month);
  if (!r || (r.status !== "ready" && !r.version)) return null;
  // preparing never waits for them: the pack lists them as missing in its rezumat.csv. Only the debits (the engine's
  // bank.open_debits, in a whole report and in a summary alike): a credit without an explanation is no missing document
  const open = r.status !== "ready" && !r.stale ? [] : r.bank?.open_debits ?? [];
  const unexplained = open.reduce((n, o) => n + o.count, 0);
  const total = open.map((o) => `${lei(o.total)} ${curOf(o.currency)}`).join(" + ");
  const firm = s.companies.find((c) => c.key === s.co);
  const prepared = r.status === "prepared" && r.version && r.prepared_at ? `Pregătit pe ${dmt(r.prepared_at, s.today)}. ` : "";
  return <>
    {prepared || r.stale || unexplained > 0 || r.held > 0 || r.late > 0 ? <p className={`${noteLeftStyle} w-full pl-11 lg:pl-0 [&_a]:font-semibold [&_a]:text-ink [&_a]:underline [&_a]:underline-offset-4`}>
      {prepared}{r.stale ? "După pregătirea dosarului s-au schimbat documente sau tranzacții. " : null}
      {unexplained > 0 ? <L to={{ co: s.co, tab: "tranzactii", month }}>{`${cap(nOf(unexplained, "o plată fără document", "plăți fără document"))}, ${total}`}</L> : null}
      {unexplained > 0 && r.held > 0 ? ". " : null}
      {r.held > 0 ? <L to={{ co: s.co, tab: "cheltuieli", side: "bonuri" }}>{cap(nOf(r.held, "un document în afara dosarului", "documente în afara dosarului"))}</L> : null}
      {(unexplained > 0 || r.held > 0) && r.late > 0 ? ". " : null}
      {r.late > 0 ? <L to={{ co: s.co, tab: "rapoarte", month }}>{cap(nOf(r.late, "un document dintr-o lună anterioară", "documente din luni anterioare"))}</L> : null}
    </p> : null}
    <PackDownload r={r} />
    {r.status === "prepared" && r.version ? <Act action="pack-sent" body={{ month, version: r.version, mark: r.mark }}
      label={r.stale ? "Am trimis versiunea anterioară" : "Marchează ca trimis"} cls="btn g"
      confirm={r.stale ? {
        text: `Ai trimis deja dosarul pe ${luna(month)} pentru ${firm ? choiceName(firm, s.companies) : s.co}? Marchezi ca trimise doar documentele din versiunea anterioară.`,
        yes: "Marchează ca trimis",
      } : undefined} /> : null}
    {r.status === "sent" && r.version ? <Act action="pack-unsent" body={{ month, version: r.version, mark: r.mark }} label="Anulează marcarea ca trimis" cls="btn g" /> : null}
  </>;
}

/** The pack's task, in words for what this person may do: only someone who can mark it sent is asked to send it. */
function PackTask({ r, title, co }: { r: Report; title: string; co?: string }) {
  const sends = useCan(actionRole("pack-sent"));
  const body = !sends ? r.status === "ready" ? "Doar un membru sau un administrator poate pregăti dosarul."
    : "Doar un membru sau un administrator poate marca dosarul ca trimis."
    : r.stale ? "Dacă nu l-ai trimis încă, descarcă dosarul actualizat."
      : r.status === "ready" ? "Descarcă dosarul și trimite-l contabilului." : "După ce îl trimiți contabilului, marchează dosarul ca trimis.";
  return <Task co={co} icon="paper-plane-tilt" title={title} body={body}><PackButtons month={r.month} /></Task>;
}

/** One button per candidate. A debit can fit an invoice or a prepared payment, including a tax order. */
export const ambiguousBody = (a: Ambiguous, today: string) =>
  `Plată de ${lei(a.amount)} ${curOf(a.currency)} pe ${dm(a.date, today)} către ${a.counterparty || a.description}. ${(a.candidate_count ?? a.candidates.length) > 1
    ? "Alege ce ai plătit."
    : "Verifică dacă suma și beneficiarul corespund."}`;

/** Include invoice identifiers on paged lists since a duplicate can be on another page.
 * A payment id contains the full IBAN. Only its separately masked account suffix can be shown. */
function candidateDetail(c: Ambiguous["candidates"][number], all: Ambiguous["candidates"], paged: boolean) {
  if (c.kind === "payment") return c.iban_last4 && `cont ••••${c.iban_last4}`;
  const cuis = all.flatMap((x) => x.kind === "efactura" && x.id !== c.id && x.supplier === c.supplier && x.number === c.number
    ? [x.supplier_cui] : []);
  if (!paged && !cuis.length) return "";
  const repeated = paged || cuis.includes(c.supplier_cui);
  return phrase(c.supplier_cui && `CUI ${c.supplier_cui}`, repeated && `nr. intern ${c.id}`);
}

function CandidateButtons({ candidates, tx, today, paged = false }: {
  candidates: Ambiguous["candidates"]; tx: string; today: string; paged?: boolean;
}) {
  return candidates.map((c) => {
    const amount = `${lei(c.amount)} ${curOf(c.currency)}`;
    const date = c.date ? `din ${dm(c.date, today)}` : "";
    const invoice = c.kind === "efactura";
    const detail = candidateDetail(c, candidates, paged);
    const who = c.supplier ? `${invoice ? " de la" : " către"} ${c.supplier}` : "";
    const title = invoice ? `factura ${c.number}${who}` : `plata${who}`;
    const target = [title + (detail ? ` (${detail})` : ""), !invoice && c.number, amount, date].filter(Boolean).join(", ");
    return <Act key={c.id} action="resolve-debit" body={{ tx, target: c.id }} cls="btn g min-w-0 wrap-anywhere"
      label={cap(target)}
      confirm={{ text: `Asociezi tranzacția din extras cu ${target}?`, yes: "Asociază plata" }} />;
  });
}

function CandidatePages({ a, today }: { a: Ambiguous; today: string }) {
  const { co } = useCompany();
  const read = useCallback((cursor: string) => getCandidates(co, a.tx, cursor), [co, a]);
  const page = usePage(read, 0, `${co}|${a.tx}`);
  return <><PageNav page={page} label="Paginare facturi și plăți" /><CandidateButtons paged candidates={page.data} tx={a.tx} today={today} /></>;
}

export function ResolveBtns({ a, today }: { a: Ambiguous; today: string }) {
  return <div className="grid w-full gap-2">
    {(a.candidate_count ?? a.candidates.length) > 50 ? <CandidatePages a={a} today={today} />
      : <CandidateButtons candidates={a.candidates} tx={a.tx} today={today} />}
  </div>;
}

/** "Plată găsită în e-mail": a payment mail the AI read that proved nothing on its own. One button per invoice it may
 * prove (the pick makes the mail its proof), and one to say it is no payment. */
const mailProofBody = (m: MailProof, today: string) => `${m.from}, ${dm(m.date, today)}${m.subject ? `: „${m.subject}”` : ""}. ${tooMany(m)
  ? `Se potrivește cu ${nOf(m.candidate_count, "o factură", "facturi")}. Marchează factura ca plătită din fișa ei.`
  : m.candidate_count > 1 ? "Se potrivește cu mai multe facturi. Alege factura plătită." : "Confirmă dacă este plata facturii."}`;
/** A task page carries at most 50 candidates: never a choice among some of them. */
const tooMany = (m: MailProof) => m.candidate_count > m.candidates.length;

/** What a choice says: the supplier too, and the invoice's id when two choices would still read the same. */
function choiceLabel(c: MailProof["candidates"][number], all: MailProof["candidates"], today: string) {
  const say = (x: typeof c) => `${x.supplier}, factura ${x.number}, ${lei(x.amount)} ${curOf(x.currency)}, din ${dm(x.date, today)}`;
  return all.filter((x) => say(x) === say(c)).length > 1 ? `${say(c)} (nr. intern ${c.id})` : say(c);
}

function MailProofButtons({ m, today }: { m: MailProof; today: string }) {
  return <div className="grid w-full gap-2">
    {tooMany(m) ? null : m.candidates.map((c) => <Act key={c.id} action="mail-proof" body={{ id: m.id, target: c.id }} cls="btn g"
      label={choiceLabel(c, m.candidates, today)}
      confirm={{ text: `E-mailul devine dovada plății pentru ${choiceLabel(c, m.candidates, today)}?`, yes: "Confirmă plata" }} />)}
    <Act action="mail-proof" body={{ id: m.id, target: "" }} cls="btn g" label="Nu este o plată" />
  </div>;
}

function ReminderText({ t }: { t: ReminderTask }) {
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState(false);
  return <details className="w-full text-sm [&_p]:my-2">
    <Summary>{t.label}</Summary>
    <p><b>{t.subject}</b></p>
    <p className="whitespace-pre-wrap leading-relaxed">{t.body}</p>
    <Button type="button" className="btn" onClick={async () => {
      try {
        await navigator.clipboard.writeText(t.subject + "\n\n" + t.body);
        setCopied(true); setError(false);
      } catch { setError(true); }
    }}>{copied ? "Copiat" : "Copiază textul"}</Button>
    {error || copied ? <p role="status">{error ? "Textul nu a putut fi copiat. Selectează textul și copiază-l manual." : copied ? "Textul a fost copiat." : ""}</p> : null}
  </details>;
}

/** A credit note that names no invoice and fits several of the supplier's: the person says which one it cancels, or none
 * (credit-pick); until then every one of them stays to pay. */
function creditQuestionCard(s: State, r: Invoice, own: string | undefined): ReactElement {
  const amount = `${lei(r.total.replace("-", ""))} ${curOf(r.currency)}`;
  return <Task co={own} key={`${s.co}cq${r.id}`} icon="warning-circle" title={`Verifică stornarea de la ${r.supplier}`}
    body={`Stornarea ${r.number} de ${amount} se potrivește cu mai multe facturi. Alege factura pe care o anulează sau „Niciuna”. Până alegi, facturile rămân de plată.`}>
    <div className="grid w-full gap-2">
      {r.credit_question?.map((c) => <Act key={c.id} action="credit-pick" body={{ id: r.id, target: c.id }} cls="btn g"
        label={`Factura ${c.number}, din ${dm(c.date, s.today)}`}
        confirm={{ text: `Factura ${c.number} nu se mai plătește?`, yes: "Stornează factura" }} />)}
      <Act action="credit-pick" body={{ id: r.id, target: "-" }} cls="btn g" label="Niciuna"
        confirm={{ text: "Stornarea nu anulează niciuna dintre aceste facturi?", yes: "Niciuna" }} />
    </div>
  </Task>;
}

function reminderCard(s: State, t: ReminderTask, own: string | undefined): ReactElement {
  const r = findIssued(s, t.id)?.[0];
  return <Task co={own} key={`${s.co}rem${t.id}`} icon="envelope-simple"
    title={r ? `Încasare restantă de la ${r.client}` : "Încasare restantă"} late
    body={t.warning ?? (r ? `Factura ${r.number}, ${lei(r.owed)} ${curOf(r.currency)} de încasat.` : "Copiază mesajul și trimite-l clientului prin e-mail.")}>
    {r ? <L to={{ co: s.co, iss: r.id }} className="btn g">Vezi factura</L> : null}
    <ReminderText t={t} />
  </Task>;
}

/** The engine's warning about a partner ANAF lists as inactive (or a client it lists as removed) while invoices are still open
 * between the two: its label and detail as the engine words them, with the partner and the date of the check. Keyed on kind and
 * id, since a partner that is both supplier and client can have one of each. */
function partnerCard(s: State, t: PartnerTask, own?: string): ReactElement {
  const p = s.partners.find((x) => x.id === t.id);
  return (
    <Task co={own} key={`${s.co}${t.kind}${t.id}`} icon="warning-circle" title={t.label}
      body={`${p ? `${p.name}, verificat` : "Verificat"} la ANAF pe ${dm(t.checked_at, s.today)}. ${t.detail}`}>
      {p ? <L to={{ p: t.id }} className="btn g">Vezi partenerul</L> : null}
    </Task>
  );
}

/** A draft's task: its sheet, for whoever may open it (App: members). */
function DraftLink({ co, id }: { co: string; id: string }) {
  return useCan("member") ? <L to={{ co, tab: "vanzari", new: id }} className="btn g">Vezi ciorna</L> : null;
}

/** A connection's task: Setări › Integrări at that kind's section, for whoever can change integrations. */
export function IntegrationLink({ kind, children }: { kind: "anaf" | "mail"; children: ReactNode }) {
  const { co } = useCompany();
  return useCan("manage_integrations") ? <L to={{ co, tab: "setari", sec: "integrari" }} at={`k-${kind}`} className="btn g">{children}</L> : null;
}

export type FileTaskAccess = { download: boolean; import: boolean; answer: boolean; delete: boolean };
const NO_FILE_ACCESS: FileTaskAccess = { download: false, import: false, answer: false, delete: false };

export function useFileTaskAccess(): FileTaskAccess {
  const download = useCan(actionRole("payment_file_download"));
  const imp = useCan(actionRole("payment_file_import"));
  const restore = useCan(actionRole("payment_file_restore"));
  const imported = useCan(actionRole("payment_file_missing_import"));
  const del = useCan(actionRole("payment_file_delete"));
  return { download, import: imp, answer: restore && imported, delete: del };
}

export type TaskOpts = { tag?: boolean; fileAccess?: FileTaskAccess };

/** A payment file's task, answered on its sheet: a question about it (an unknown file in its folder is urgent), whether
 * its current download was imported, or that it waits to be checked or downloaded again after a change. */
function fileCard(s: State, f: PaymentFile, access: FileTaskAccess, own?: string): ReactElement {
  const where = f.import_in ?? "aplicația băncii";
  const late = f.question === "orphan";
  const pending = f.payment_count - f.confirmed_count - f.skipped_count;
  const total = pending === f.payment_count
    ? `${cap(nOf(pending, "o plată", "plăți"))}, ${lei(f.total)} ${curOf(f.currency)}.`
    : `${cap(nOf(pending, "o plată", "plăți"))} de verificat.`;
  const name = `„${f.name}”`;
  const answerInMode = s.live || (allowedInShadow("payment_file_restore") && allowedInShadow("payment_file_missing_import"));
  let title = `Fișier de plăți ${name}`, body = total;
  if (late) {
    title = access.delete ? `Verifică fișierul ${name}` : `Fișier fără plăți ${name}`;
    body = access.delete
      ? `Fișierul există pe disc, dar nu are plăți înregistrate în fiscalm. Verifică-l înainte de importul în ${where}.`
      : "Fișierul există pe disc, fără plăți înregistrate în fiscalm.";
  } else if (f.question === "missing") {
    title = `Lipsește fișierul ${name}`;
    body = !access.answer ? "Importul în bancă nu a fost confirmat."
      : answerInMode ? `Verifică dacă l-ai importat în ${where}.` : FILE_LIVE_ONLY;
  } else if (f.downloaded_at && !f.changed_since_download) {
    title = access.import ? `Ai importat ${name} în ${where}?` : `Import neconfirmat pentru ${name}`;
    body = `Descărcat pe ${dmt(f.downloaded_at, s.today)}.`;
  } else if (f.changed_since_download) {
    title = `Fișierul ${name} s-a schimbat după descărcare`;
    if (access.download) body = `${total} Verifică fișierul înainte de importul în ${where}.`;
  }
  return <Task co={own} key={`${s.co}pf${f.id}`} icon={late ? "warning-circle" : "tray-arrow-down"} title={title} body={body} late={late}>
    <L to={{ co: f.co, tab: "plati", pf: String(f.id) }} className="btn g">Vezi fișierul</L>
  </Task>;
}

/** A task and whether it is urgent: shown in red only for money overdue and what fails until a person acts (an exported
 * payment for a credited invoice, an unknown payment file, a connection to sign in again, an e-Factura invoice that
 * can't be read and is never read again). Questions, waits and delays that retry
 * on their own are not urgent. The engine's `tasks.references` keeps the same marks. */
export type Card = { node: ReactElement; urgent: boolean };

/** Every task card of a company. tag: Toate firmele,
 * where a company's own card carries its name and is keyed by it (the cards about mail and connections are the same for
 * both). A card is urgent when its Task is `late`, so the red mark and the count can't disagree. */
export function taskCards(s: State, { tag = false, fileAccess = NO_FILE_ACCESS }: TaskOpts = {}): Card[] {
  const out: Card[] = [];
  const add = (node: ReactElement) => out.push({ node, urgent: !!(node.props as { late?: boolean }).late });
  const { co, today, live } = s;
  const own = tag ? coName(s) : undefined;
  for (const node of SettlementTasks({ s, co: own })) add(node);
  for (const node of CodTasks({ s, co: own })) add(node);
  // As the engine's tasks.references: a file with a question, or (Live) an open file with payments to download or import.
  for (const f of s.files) {
    if (f.question || (live && f.status === "open" && f.payment_count > f.confirmed_count + f.skipped_count)) {
      add(fileCard(s, f, fileAccess, own));
    }
  }
  for (const r of openInvoices(s).filter((r) => r.due_date && r.due_date < today)) {
    const n = -(daysTo(r.due_date, today) ?? 0);
    add(
      <Task co={own} key={`${co}late${r.id}`} icon="warning-circle" title={`Plată restantă către ${r.supplier}`} late
        body={`Factura ${r.number}, ${lei(r.left)} ${curOf(r.currency)} de plată. Scadența a trecut de ${nOf(n, "o zi", "zile")}.`}>
        <L to={{ inv: r.id }} className="btn g">Vezi factura</L>
      </Task>,
    );
  }
  for (const r of s.invoices.filter((r) => r.unproved)) {
    const how = r.paid_method ? ` ${PAID_HOW[r.paid_method]}` : "";
    const when = r.paid_at ? ` pe ${dm(r.paid_at, today)}` : "";
    add(
      <Task co={own} key={`${co}unp${r.id}`} icon="warning-circle" title={`Plata către ${r.supplier} nu apare în extras`}
        body={`Factura ${r.number} este marcată ca plătită${how}${when}. Verifică plata de ${lei(r.left)} ${curOf(r.currency)}. Anulează marcarea dacă e greșită.`}>
        <L to={{ inv: r.id }} className="btn g">Vezi factura</L>
      </Task>,
    );
  }
  for (const a of s.ambiguous) {
    add(
      <Task co={own} key={`${co}amb${a.tx}`} icon="warning-circle" title="Verifică plata din extras" body={ambiguousBody(a, today)}>
        {a.can_resolve ? <ResolveBtns a={a} today={today} /> : null}
      </Task>,
    );
  }
  for (const d of s.transactions.double_debits) {
    const n = nOf(d.count, "o debitare", "debitări");
    add(
      <Task co={own} key={`${co}dbl${d.id}`} icon="warning-circle" title="Posibilă debitare dublă"
        body={`${d.who ? `${d.who}: ` : ""}${n} de câte ${lei(d.amount)} ${curOf(d.currency)} pe ${dm(d.date, today)}. Verifică la bancă și contestă dacă e nevoie.`}>
        <L to={{ co, tx: d.latest }} className="btn g">Vezi tranzacția</L>
      </Task>,
    );
  }
  for (const m of s.mail_proofs ?? []) {
    add(<Task co={own} key={`${co}mp${m.id}`} icon="envelope-simple" title="Plată găsită în e-mail" body={mailProofBody(m, today)}>
      <MailProofButtons m={m} today={today} />
    </Task>);
  }
  for (const r of s.invoices.filter((r) => r.credit_question?.length)) add(creditQuestionCard(s, r, own));
  for (const r of s.invoices.filter((r) => r.amount_changed)) {
    add(<Task co={own} key={`${co}credit${r.id}`} icon="warning-circle" title="Stornarea a schimbat suma de plată" late
      body={r.payment_state === "imported" ? "Suma importată în bancă diferă de restul de plată. Verifică plata la bancă."
        : "Verifică plata la bancă. Suma din fișier nu mai corespunde facturii, iar descărcarea e blocată."}>
      <L to={{ inv: r.id }} className="btn g">Vezi factura</L>
    </Task>);
  }
  for (const x of s.refused) {
    const r = s.invoices.find((i) => i.id === x.id);
    if (!r) continue;
    // The step that confirms the account is on the invoice's sheet: one tap away, with room to say what to check first.
    add(
      <Task co={own} key={`${co}ref${x.id}`} icon="warning-circle" title={`Factura de la ${r.supplier} nu e în fișierul de plăți`}
        body={refusalReason(s, x)}>
        <L to={{ inv: r.id }} className="btn g">Vezi factura</L>
      </Task>,
    );
  }
  for (const t of s.reminder_tasks) add(reminderCard(s, t, own));
  for (const t of s.partner_tasks) add(partnerCard(s, t, own));
  if (s.statement_hold) {
    const { month, count } = s.statement_hold;
    add(
      <Task co={own} key={`${co}stm`} icon="bank" title={`Lipsește extrasul din ${luna(month)}`}
        body={`${cap(nOf(count, "o plată așteaptă", "plăți așteaptă"))} verificarea extrasului, pentru a evita plata dublă.`}>
        <FirmStatementUpload co={co} month={month} />
      </Task>,
    );
  }
  for (const r of s.reports) {
    const name = lunaName(r.month);
    if (r.status === "ready" || r.status === "prepared") {
      // the pack's state names the task, as in Rapoarte: "De pregătit" is prepared by the download, "De trimis" waits for the person
      add(<PackTask co={own} key={`${co}pk${r.month}`} r={r} title={`Dosarul pe ${name}: ${packLabel(r)[1].toLowerCase()}`} />);
    }
  }
  for (const m of s.to_check) {
    add(
      <Task key={`m${m.key}`} icon="envelope-simple" title={m.reason === "upload-firm" ? "Alege firma pentru document" : m.reason === "op-sender" ? "Verifică ordinul de plată primit prin e-mail" : "Verifică factura primită prin e-mail"}
        body={m.reason === "upload-firm" ? "Documentul încărcat nu este încă atribuit unei firme." : [m.supplier || m.subject, questionLine(m)].filter(Boolean).join(". ")}>
        <L to={{ mail: m.key }} className="btn g">Vezi documentul</L>
      </Task>,
    );
  }
  for (const d of s.documents) {
    if (!d.held || (d.unread !== "unreadable" && d.unread !== "no_ai") || !d.files.length) continue;
    add(
      <Task co={own} key={`${co}doc${d.id}`} icon="receipt" title="Completează datele documentului" body="Adaugă data și suma.">
        <L to={{ co, doc: d.id }} className="btn g">Vezi documentul</L>
      </Task>,
    );
  }
  for (const x of s.recurring_refused) {
    add(<Task co={own} key={`${co}rec${x.id}`} icon="invoice" late title={`Factura lunară pentru ${x.client} nu a fost emisă`} body={x.why}>
      <DraftLink co={co} id={x.id} />
    </Task>);
  }
  for (const task of s.emag_tasks ?? []) {
    add(<Task co={own} key={`emag${task.id}`} icon="warning-circle" title={`Comandă eMAG ${task.external_id}`}
      body={task.reason === "return_review" ? "Verifică returul și, dacă e cazul, stornează factura inițială." : "Verifică comanda sau factura atașată."}>
      <L to={{ co, ord: `${co}:${task.id}` }} className="btn g">Vezi comanda</L>
    </Task>);
  }
  for (const task of s.order_tasks ?? []) {
    if (task.kind !== "order_vat_review" || !task.draft_id) continue;
    add(<Task co={own} key={`${co}ordvat${task.order_id}`} icon="warning-circle" title="Verifică TVA pentru această comandă"
      body="Verifică pozițiile cu TVA 0% din ciornă înainte să emiți factura.">
      <DraftLink co={co} id={task.draft_id} />
    </Task>);
  }
  for (const node of bankTasks(s, own)) add(node);
  const a = s.system.anaf;
  if (anafExpiringSoon(a)) {
    add(<Task co={own} key={`anaf-exp-${co}`} icon="link-simple" title={`Conexiunea ANAF expiră pe ${dm(a.expires, today)}`}
      body="Fără ea nu se mai citesc facturile din e-Factura. Autorizează din nou cu certificatul digital.">
      <IntegrationLink kind="anaf">Reconectează ANAF</IntegrationLink>
    </Task>);
  }
  if (a.status === "error") {
    add(<Task co={own} key={`anaf-err-${co}`} icon="link-simple" title="Nu s-au putut citi facturile din SPV" late={a.reconnect}
      body={a.reconnect ? "Pot lipsi facturi noi. Reconectează ANAF cu certificatul digital."
        : "Pot lipsi facturi noi. Citirea se reia la următoarea verificare."}>
      <IntegrationLink kind="anaf">{a.reconnect ? "Reconectează ANAF" : "Vezi conexiunea ANAF"}</IntegrationLink>
    </Task>);
  }
  if (a.status === "expired") {
    add(<Task co={own} key={`anaf-off-${co}`} icon="link-simple" title="Conexiunea ANAF a expirat" late
      body="Facturile noi din e-Factura nu se mai citesc până la o nouă autorizare cu certificatul digital.">
      <IntegrationLink kind="anaf">Reconectează ANAF</IntegrationLink>
    </Task>);
  }
  if (s.system.mail.stale) {
    add(<Task key="mail" icon="envelope-simple" title="Sincronizare e-mail întârziată" late={s.system.mail.reconnect}
      body={`Ultima citire a mesajelor: ${dmt(s.system.mail.last_ok, today)}. Pot lipsi documente.`}>
      <IntegrationLink kind="mail">Verifică adresa de e-mail</IntegrationLink>
    </Task>);
  }
  for (const r of s.unreadable) {
    add(<Task co={own} key={`${co}u${r.id}`} icon="warning-circle" title="Factura din e-Factura nu a putut fi citită" late
      body={`${r.listed ? `Primită pe ${dm(r.listed, today)}. ` : ""}Verifică factura în SPV.`}>
      <a className={`${buttonStyle} ${buttonTone.secondary}`} href={ANAF_PORTAL} target="_blank" rel="noopener noreferrer">Deschide SPV</a>
    </Task>);
  }
  return out;
}

const quickActionStyle = `${buttonStyle} ${buttonTone.secondary} min-w-0 max-w-full justify-start rounded-field! px-3! text-left! max-[899px]:py-1! wrap-anywhere [&_svg]:text-muted`;
// The upload input is hidden. An odd last action takes the whole row on phones.
const quickActionsStyle = "grid grid-cols-2 gap-2 min-[900px]:flex min-[900px]:flex-wrap [&>:nth-child(odd_of_:not(input)):last-child]:col-span-2";

function QuickActions({ starting }: { starting: boolean }) {
  const { view, route } = useApp();
  const allowed = useCan("member");
  if (!allowed) return null;
  if (!isAll(view)) return <CompanyActions starting={starting} />;
  return (
    <nav aria-label="Alege firma" className={quickActionsStyle}>
      {view.companies.map((c) => <L key={c.key} className={quickActionStyle} to={{ co: c.key, tab: "home", per: route.per }}>
        <FirmMark co={c.key} logo={c.logo} pal={pal(c.palette)} letters={markOf(c.name)} className="size-6 text-[11px]" />
        {c.name}
      </L>)}
    </nav>
  );
}

function CompanyActions({ starting }: { starting: boolean }) {
  const s = useCompany();
  const rp = packToSend(s);
  return (
    <div className={quickActionsStyle}>
      <NewInvoice className={quickActionStyle}><I n="plus" />Factură nouă</NewInvoice>
      <UploadTile />
      {!starting && <L className={quickActionStyle} to={{ tab: "cheltuieli", f: "open" }}><I n="list-checks" />Pregătește plățile</L>}
      {rp ? <L to={{ tab: "rapoarte", month: rp.month }} at="pachet" className={quickActionStyle}>
        <I n="file-text" /><span>Dosar pentru contabil <small className="block font-normal text-muted">{cap(luna(rp.month))}</small></span>
      </L> : null}
    </div>
  );
}

/** "Încarcă bon sau factură" as a quick action (ExpenseUpload.tsx). */
function UploadTile() {
  const up = useExpenseUpload();
  return up ? (
    <>
      {up.input}
      <button type="button" className={quickActionStyle} disabled={up.busy} aria-busy={up.busy} onClick={up.pick}>
        <I n="camera" />{up.busy ? "Se încarcă…" : UPLOAD_LABEL}
      </button>
    </>
  ) : null;
}

/** A card sees only its inputs, rather than rebuilding every other task from the legacy full-state reader. */
function cardState(source: State, patch: TaskEntry["patch"]): State {
  const empty = Object.fromEntries(Object.entries(source).filter(([, v]) => Array.isArray(v)).map(([k]) => [k, []]));
  return {
    ...source, ...empty, companies: source.companies,
    statement_hold: null,
    cod: source.cod ? { ...source.cod, tasks: [], rows: [] } : undefined,
    system: { ...source.system, anaf: { ...source.system.anaf, status: "not_set_up" }, mail: { ...source.system.mail, stale: false } },
    ...patch,
  };
}

/** Render one server-selected card using only its bounded inputs. */
export function taskCardNode(source: State, entry: TaskEntry, opts: TaskOpts = {}): ReactNode {
  const state = cardState(source, entry.patch);
  const card = taskCards(state, opts).find((c) => String(c.node.key) === entry.key);
  return card ? <Company key={entry.key} s={state}>{card.node}</Company> : null;
}

export const taskAnchor = (key: string) => `task-${encodeURIComponent(key)}`;

/** A highlighted task as Acasă lists it, red when urgent. */
type TaskLine = { key: string; title: string; body: string; late: boolean };

/** Complete server counts and the already-selected three task highlights, each as its card would say it. */
export function homeTasks(view: View, fileAccess: FileTaskAccess = NO_FILE_ACCESS): { total: number; brief: TaskLine[]; urgent: number } {
  const ss = parts(view);
  const { total, urgent, highlights } = view.task_summary;
  return { total, urgent, brief: highlights.flatMap((entry) => {
    const source = ss.find((s) => s.co === entry.company);
    const node = source ? taskCards(cardState(source, entry.patch), { tag: ss.length > 1, fileAccess }).find((c) => String(c.node.key) === entry.key)?.node : null;
    if (!node) return [];
    const { title, co, body } = node.props as { title: string; co?: string; body?: string };
    return [{ key: entry.key, title, body: [co, body].filter(Boolean).join(". "), late: entry.urgent }];
  }) };
}

/** The engine picks up to three highlights. Each links to its own card in Sarcini. */
function Attention({ brief, all, urgent }: { brief: TaskLine[]; all: number; urgent: number }) {
  if (!all) return null;
  return (
    <section className={`${surfaceStyle} @container flex flex-1 flex-col overflow-hidden`} aria-labelledby="atentie">
      <div className="flex flex-wrap items-center justify-between gap-x-2 px-3 py-1 @min-[340px]:px-4 min-[1100px]:py-2">
        <h2 id="atentie" className="m-0 py-1 text-sm font-semibold @min-[340px]:text-base">Necesită atenție</h2>
        <div className="ml-auto flex flex-wrap items-center gap-x-4 text-[13px] font-medium">
          {urgent ? <L to={{ tab: "sarcini", f: "urgent" }} className="inline-flex min-h-11 items-center text-danger underline underline-offset-4 min-[1100px]:min-h-9">Urgente ({urgent})</L> : null}
          <L to={{ tab: "sarcini" }} className="flex min-h-11 items-center gap-1 text-muted no-underline hover:text-ink min-[1100px]:min-h-9 [&_svg]:hidden @min-[340px]:[&_svg]:block [&_svg]:size-4">{`Toate (${all})`}<I n="arrow-right" /></L>
        </div>
      </div>
      <ul className="asks m-0 grid flex-1 list-none p-0">
        {brief.map((t) => <li key={t.key} className="task border-0 border-t border-solid border-line">
          <L to={{ tab: "sarcini" }} at={taskAnchor(t.key)} className="flex h-full min-h-12 items-center gap-2 px-3 py-2.5 @min-[340px]:gap-3 @min-[340px]:px-4 min-[1100px]:py-3 text-ink no-underline hover:bg-inset focus-visible:-outline-offset-2">
            <span aria-hidden="true" className={`ic grid size-6 shrink-0 place-items-center rounded-full @min-[340px]:size-8 [&_svg]:size-[18px] ${t.late ? "late bg-danger/8 text-danger" : "bg-wait/10 text-wait"}`}><I n={t.late ? "warning-circle" : "clock"} /></span>
            <span className="h min-w-0 flex-1 wrap-anywhere">
              <b className="block font-medium @min-[340px]:text-sm">{t.title}</b>
              {t.body ? <span className="mt-0.5 block text-[13px] leading-5 text-muted">{t.body}</span> : null}
            </span>
            <span className="flex text-muted [&_svg]:size-4"><I n="caret-right" /></span>
          </L>
        </li>)}
      </ul>
    </section>
  );
}

export function Home() {
  const { view, route } = useApp();
  const { total, brief, urgent } = homeTasks(view, useFileTaskAccess());
  const admin = useCan("manage_firms");
  const setup = admin && view.co !== "ALL" && "setup" in view && !view.setup?.hidden ? view.setup : null;
  const starting = setup?.empty && !total && !route.per;
  const steps = setup ? <SetupCard card={setup} co={view.co} /> : null;
  const financials = <>
    <Overview short={setup && !starting ? !total : total > 0 && brief.length < 3}>
      <Attention brief={brief} all={total} urgent={urgent} />
      {!starting && steps}
    </Overview>
    <Dashboard />
  </>;
  return (
    <div className="home pb-4">
      <div className="hdr mb-3 flex flex-col gap-2 min-[900px]:gap-3 min-[900px]:mb-4 min-[900px]:flex-row min-[900px]:flex-wrap min-[900px]:items-center min-[900px]:justify-between min-[1100px]:mb-6">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3 min-[900px]:block">
          <Title className="mb-0!">Acasă</Title>
          <p className={`${leadStyle} mb-0!`}>{weekday(view.today)}</p>
        </div>
        <QuickActions starting={!!starting} />
      </div>
      {starting ? <>
        <div className="grid gap-3 md:grid-cols-2 md:gap-4">{steps}<AccountingLinks /></div>
        <details key={view.co} className="mt-3 md:mt-4">
          <Summary className="mb-2">Situația financiară</Summary>
          {financials}
        </details>
      </> : financials}
    </div>
  );
}
