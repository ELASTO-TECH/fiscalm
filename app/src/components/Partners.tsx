"use client";
import { Actions, Button, Input, Label, Panel, Textarea, sectionHeadingStyle, detailListStyle, bannerLateStyle, noteLeftStyle } from "./Controls";
// Parteneri: who the company trades with (the engine's `partners`), the list under Facturi and a partner's sheet, which
// leads to every invoice with them; each invoice leads back here (docs/information-architecture.md).
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { andList, cap, curOf, dm, lei, nOf, nonzero, partnerAddress, phrase, sums } from "@/lib/format";
import { ApiError, getBrowse, getPartnerPages, post } from "@/lib/api";
import { isAll, parts, type Co, type InvoicingResult, type Partner, type State, type PartnerPages, type PartnerRows, type PartnerCollection, type Page, type Turnover } from "@/lib/types";
import { Company, useApp, useCan, useCompany } from "./context";
import { ClearFilters, ListTools, PageNav, usePage } from "./Paging";
import { HistoryRow, IssuedRow, ReceivedRow } from "./Facturi";
import { ClientForm, editable, InvoicingFailed, useInvoicing } from "./Invoicing";
import { CloseX, SHEET_SHAPES, Sheet, SheetHead, SheetLoading } from "./Sheets";
import { NEW_PARTNER, NO_SHEET } from "@/lib/nav";
import { NewPartner } from "./NewPartner";
import { NewInvoice } from "./Tabs";
import { ChooseFirm, firmLabel } from "./FirmScope";
import type { Ask } from "./Confirm";
import { supplierFileQuestion } from "./derive";
import { TxRow } from "./Tranzactii";
import { RememberedList } from "./RememberedList";
import { REPORT_FIELDS } from "./ReportUpload";
import { Act, Empty, I, L, Row, Summary, Sums } from "./ui";

const ROLE: Record<string, string> = { supplier: "Furnizor", client: "Client", courier: "Curier", processor: "Procesator" };

/** The name to show: the partner's, else its tax id; a partner known by neither has no id at all (the engine). */
export const partnerName = (p: Pick<Partner, "name" | "cui">) => p.name || `CUI ${p.cui}`;

/** "Furnizor", "Client" or "Furnizor și client". */
export const roles = (p: Pick<Partner, "roles">) => andList(p.roles.map((r) => ROLE[r] ?? r));

const owes = (m: Partner["payable"]) => Number(m.total) > 0 || m.other.length > 0;

/** "386,40 lei" or "20,00 EUR", the first amount of a balance (lei first). */
function first(m: Partner["payable"]): string {
  return Number(m.total) > 0 ? `${lei(m.total)} lei` : m.other.length ? `${lei(m.other[0].total)} ${curOf(m.other[0].currency)}` : "";
}

/** Every amount of a balance: "386,40 lei, 20,00 EUR și 5,00 USD". */
function all(m: Partner["payable"]): string {
  return andList([Number(m.total) > 0 ? `${lei(m.total)} lei` : "", ...m.other.map((o) => `${lei(o.total)} ${curOf(o.currency)}`)]
    .filter(Boolean));
}

/** "Vânzări 1.428,00 lei", "cheltuieli 595,00 lei": what was invoiced with the partner over time, history included (the
 * engine's `turnover`), never what is owed. */
const invoiced = (t: Turnover) => [nonzero(t.sales) && `Vânzări ${sums(t.sales)}`, nonzero(t.expenses) && `Cheltuieli ${sums(t.expenses)}`];

/** A partner's row; a firm ANAF lists as inactive stands out (the engine's latest registry check). */
export function PartnerRow({ p, tag }: { p: Partner; tag?: string }) {
  const [val, vsub] = owes(p.payable) ? [first(p.payable), "De plătit"] : owes(p.receivable) ? [first(p.receivable), "De încasat"] : ["", ""];
  const inactive = p.anaf_status?.inactive === true;
  return (
    <Row icon={inactive ? "warning-circle" : "user"} title={partnerName(p)} sub={phrase(tag, roles(p), p.cui && p.name ? `CUI ${p.cui}` : "", ...invoiced(p.turnover))}
      val={val} vsub={vsub} to={{ p: p.id }} badge={p.late || inactive ? "late" : ""} mark={inactive ? "Inactivă la ANAF" : ""}
      cls={inactive ? "inactive" : ""} />
  );
}

/** Facturi › Parteneri: everyone, those with a balance, those with overdue invoices; search by name or CUI. */
export function PartnerList({ filters }: { filters: ReactNode }) {
  const { view, route } = useApp();
  const [query, setQuery] = useState("");
  const ss = parts(view);
  const read = useCallback((cursor: string, signal?: AbortSignal) => getBrowse(view.co, "parteneri", { cursor, q: query, f: route.f }, signal), [view, query, route.f]);
  const page = usePage(read, query ? 200 : 0, `${view.co}|${route.f}|${query}`);
  return (
    <>
      <ListTools filters={filters} query={query} onQuery={setQuery} label="Caută partener sau CUI" />
      <Panel padded={false} aria-busy={page.loading}>
        <PageNav page={page} />
        {page.data.map((p) => {
          const source = ss.find((s) => s.co === p.company);
          return <PartnerRow key={p.id} p={p} tag={ss.length > 1 ? source ? firmLabel(source) : p.company : ""} />;
        })}
        {!page.loading && !page.error && !page.total ? <Empty action={route.f || query ? <ClearFilters clear={() => setQuery("")} /> : null} /> : null}
      </Panel>
    </>
  );
}

/** Parteneri's header button: a firm added by its CUI, for one company at a time. */
export function NewPartnerButton() {
  const { view } = useApp();
  if (!useCan("member")) return null;
  const label = <><I n="plus" />Partener nou</>;
  return isAll(view) ? <ChooseFirm action={{ to: { p: NEW_PARTNER } }}>{label}</ChooseFirm>
    : <L to={{ p: NEW_PARTNER }} className="btn primary">{label}</L>;
}

/** A partner's sheet, or Partener nou. */
export function PartnerSheet({ id, onClose }: { id: string; onClose: () => void }) {
  const { view, route, go } = useApp();
  const member = useCan("member");
  useEffect(() => {
    if (!member && id === NEW_PARTNER) go({ ...route, ...NO_SHEET }, { replace: true });
  }, [go, id, member, route]);
  if (id !== NEW_PARTNER) return <KnownPartner id={id} onClose={onClose} />;
  return member ? <NewPartner key={view.co} onClose={onClose} /> : null;
}

/** A partner's sheet: who they are, what is owed each way, and every invoice with them (each opens its own sheet; back
 * returns here). */
function KnownPartner({ id, onClose }: { id: string; onClose: () => void }) {
  const { view } = useApp();
  const scope = `${view.co}|${id}`;
  const read = useCallback(async (_cursor: string, signal?: AbortSignal) => {
    try {
      const result = await getPartnerPages(view.co, { id }, signal);
      return { data: [result], total: 1, next_cursor: null };
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return { data: [], total: 0, next_cursor: null };
      throw e;
    }
  }, [view, id]);
  const page = usePage(read, 0, scope);
  const [previous, setPrevious] = useState<{ scope: string; data: PartnerPages }>();
  const incoming = page.data[0];
  if (incoming && previous?.data !== incoming) setPrevious({ scope, data: incoming });
  const data = incoming ?? (previous?.scope === scope ? previous.data : undefined);
  if (!page.loading && !page.error && !incoming) return null;
  if (!data) return <SheetLoading shape={SHEET_SHAPES.partner} loading={page.loading} status={<PageNav page={page} />} onClose={onClose} />;
  const s = data.state;
  return <PartnerBody s={s} p={s.partners[0]} initial={data} status={page.loading || page.error ? <PageNav page={page} /> : null} onClose={onClose} />;
}

function PartnerHistory<C extends PartnerCollection>({ s, partner, collection, first, children, cls = "card", heading }: {
  s: State; partner: string; collection: C; first: Page<PartnerRows[C]>; cls?: string; heading?: ReactNode; children: (row: PartnerRows[C]) => ReactNode;
}) {
  const read = useCallback(async (cursor: string, signal?: AbortSignal) =>
    (await getPartnerPages(s.co, { id: partner, collection, cursor }, signal)).pages[collection]!, [s, partner, collection]);
  const page = usePage(read, 0, read, first);
  const label = { invoices: "Facturi primite", issued: "Facturi emise", transactions: "Tranzacții asociate", held: "La curieri și procesatori",
    settlements: "Decontări", remembered: "Reguli salvate", report_formats: "Formate de raport salvate" }[collection];
  return <Panel padded={cls.includes("pad")} className={`${cls} my-4`}>{heading}<PageNav page={page} label={label} />{page.data.map(children)}</Panel>;
}

const VAT: Record<string, string> = { registered: "Înregistrat în scopuri de TVA în România",
  not_registered: "Nestabilit și neînregistrat în scopuri de TVA în România" };

/** The engine's last refresh failure, in words (never the code). */
const ANAF_ERROR: Record<NonNullable<Partner["anaf_error"]>, string> = {
  unavailable: "Ultima verificare n-a primit răspuns.",
  not_found: "ANAF nu găsește acest CUI.",
  invalid_response: "Răspunsul ANAF de la ultima verificare nu a putut fi citit.",
};

const yesNo = (b: boolean | null) => (b === null ? "" : b ? "Da" : "Nu");

/** What ANAF's public registry said at the engine's last check, as rows of the details card: an unknown flag is left out.
 * Nothing for private persons and foreign partners (the engine doesn't look them up). */
function anafRows(p: Partner, today: string): [string, string][] {
  const a = p.anaf_status;
  if (!p.anaf_eligible || !a) return [];
  const rows: [string, string][] = [
    ["Plătitor de TVA", a.vat_payer && a.vat_since ? `Da, din ${dm(a.vat_since, today)}` : yesNo(a.vat_payer)],
    ["e-Factura", yesNo(a.efactura_registered)], ["TVA la încasare", yesNo(a.vat_on_collection)], ["Inactiv", yesNo(a.inactive)],
  ];
  return rows.filter(([, v]) => v);
}

/** One line under the details: the date of the ANAF data fiscalm holds and, muted, how the last check failed; a firm never
 * checked says so. */
function AnafLine({ p, today }: { p: Partner; today: string }) {
  if (!p.anaf_eligible) return null;
  const a = p.anaf_status;
  const failed = p.anaf_error ? ANAF_ERROR[p.anaf_error] : a ? "" : "Nu a fost verificat încă la ANAF.";
  return <p className={`${noteLeftStyle} mt-3!`}>{a ? <span className="text-ink">{`Date ANAF din ${dm(a.checked_at, today)}.`}</span> : null}{a && failed ? " " : ""}{failed}</p>;
}

function PartnerBody({ s, p, initial, status, onClose }: { s: State; p: Partner; initial: PartnerPages; status: ReactNode; onClose: () => void }) {
  const { view } = useApp();
  const allowed = useCan("member");
  const [editing, setEditing] = useState(false);
  const edit = useRef<HTMLButtonElement>(null);
  const pages = initial.pages;
  const received = pages.invoices!.total, issued = pages.issued!.total;
  const tag = parts(view).length > 1;
  const firm = firmLabel(s);
  const autopayRule = p.cui
    ? s.rules.find((r) => r.kind === "supplier_autopay" && !r.enabled && r.id === `${s.co}:supplier_autopay:${p.cui}`)
    : undefined;
  const done = () => {
    setEditing(false);
    setTimeout(() => edit.current?.focus());
  };
  const facts: [string, string][] = [
    ["CUI", p.cui ?? ""], ["Cod de TVA", p.vat_id && p.vat_id !== p.cui ? p.vat_id : ""], ["Adresă", p.address ? partnerAddress(p.address) : ""],
    ["TVA", VAT[p.ro_vat_status ?? ""] ?? ""],
    [p.iban_last4.length > 1 ? "Conturi bancare" : "Cont bancar", p.iban_last4.map((x) => `•••• ${x}`).join(", ")],
  ];
  const anaf = anafRows(p, s.today);
  const inactive = p.anaf_status?.inactive === true;
  const name = useRef<HTMLHeadingElement>(null);
  return (
    <Sheet onClose={onClose} label={partnerName(p)} cls={SHEET_SHAPES.partner.cls}>
      <CloseX onClose={onClose} />
      <SheetHead title={partnerName(p)} titleRef={name} sub={<span className="font-normal text-muted">{phrase(roles(p), tag ? firm : "")}</span>} />
      {status}
      {allowed && editing ? <Company s={s}><ClientEdit p={p} onDone={done} /></Company> : <>
        {inactive ? <p className={`banner ${bannerLateStyle} shadow-none`}><I n="warning-circle:fill" />Firma figurează ca inactivă la ANAF.</p> : null}
        {received || issued ? <Panel className="card my-4">
          <dl className={detailListStyle}>
            {p.roles.includes("supplier") ? <div className="contents">
              <dt>De plătit</dt><dd className={p.late && owes(p.payable) ? "late text-danger tabular-nums" : "tabular-nums"}>{all(p.payable) || "Nimic"}</dd>
            </div> : null}
            {issued ? <div className="contents"><dt>De încasat</dt><dd className="tabular-nums">{all(p.receivable) || "Nimic"}</dd></div> : null}
            <dt>Facturi</dt><dd>{cap(phrase(received ? nOf(received, "o factură primită", "facturi primite") : "",
              issued ? nOf(issued, "o factură emisă", "facturi emise") : ""))}</dd>
            {(["sales", "expenses"] as const).filter((k) => nonzero(p.turnover[k])).map((k) => <div key={k} className="contents">
              <dt>{k === "sales" ? "Vânzări" : "Cheltuieli"}</dt><dd className="tabular-nums"><Sums s={p.turnover[k]} />
                {nonzero(p.turnover.history[k]) ? <span className="block text-muted">din care <Sums s={p.turnover.history[k]} /> din istoric</span> : null}</dd>
            </div>)}
          </dl>
        </Panel> : null}
        {allowed && (p.roles.includes("client") || p.client_id) ? (
          <Actions>
            {isAll(view) ? <L to={{ co: s.co, p: p.id }} className="btn">Deschide în {firm}</L> : <>
              <NewInvoice className="btn" partner={p.id}>Factură nouă</NewInvoice>
              {p.client_id ? <Button ref={edit} type="button" className="btn g" onClick={() => setEditing(true)}>Modifică</Button> : null}
            </>}
          </Actions>
        ) : null}
        {facts.some(([, v]) => v) || p.anaf_eligible ? (
          <details className="my-4" open={!received && !issued}>
            <Summary>Detalii</Summary>
            <Panel className="card my-3">
              <dl className={detailListStyle}>
                {[...facts, ...anaf].filter(([, v]) => v).map(([k, v]) => <div key={k} className="contents"><dt>{k}</dt><dd className={k === "Inactiv" && inactive ? "late text-danger" : ""}>{v}</dd></div>)}
              </dl>
              <AnafLine p={p} today={s.today} />
            </Panel>
          </details>
        ) : null}
        {pages.held!.total ? <section><div className={sectionHeadingStyle}><h2>La curieri și procesatori</h2></div>
          <PartnerHistory s={s} partner={p.id} collection="held" first={pages.held!}>{(h) => <Row key={h.invoice} icon="receipt"
            title={h.number || "Factură emisă"} val={`${lei(h.amount)} ${curOf(h.currency)}`} to={{ co: s.co, iss: h.invoice }} />}</PartnerHistory></section> : null}
        {received ? (
          <section aria-labelledby="p-in">
            <div className={sectionHeadingStyle}><h2 id="p-in">Facturi primite</h2></div>
            <PartnerHistory s={s} partner={p.id} collection="invoices" first={pages.invoices!}>{(r) => "kind" in r
              ? <HistoryRow key={r.id} r={r} today={s.today} byNumber /> : <ReceivedRow key={r.id} r={r} today={s.today} byNumber />}</PartnerHistory>
          </section>
        ) : null}
        {issued ? (
          <section aria-labelledby="p-out">
            <div className={sectionHeadingStyle}><h2 id="p-out">Facturi emise</h2></div>
            <PartnerHistory s={s} partner={p.id} collection="issued" first={pages.issued!}>{(r) => "kind" in r
              ? <HistoryRow key={r.id} r={r} today={s.today} byNumber /> : <IssuedRow key={r.id} r={r} today={s.today} byNumber />}</PartnerHistory>
          </section>
        ) : null}
        {pages.settlements!.total ? <PartnerHistory s={s} partner={p.id} collection="settlements" first={pages.settlements!} cls="">
          {(r) => <Row key={r.id} icon="bank" title={r.reference ? `Decontare ${r.reference}` : `Decontare din ${dm(r.date, s.today)}`} val={`${lei(r.net)} ${curOf(r.currency)}`} to={{ co: s.co, set: r.id }} />}</PartnerHistory> : null}
        {p.autopay !== null && p.autopay !== undefined ? <Tick co={s.co} id={`autopay-${p.id}`} label="Pune automat în fișierul de plăți" on={p.autopay}
          shown="Facturile eligibile intră automat în fișierul de plăți."
          confirm={supplierFileQuestion(firm, partnerName(p), autopayRule?.waiting_queue)}
          can={!!p.can_set_autopay} action="rule-supplier-autopay" body={{ cui: p.cui ?? "" }}
          about="Regula se aplică și facturilor deja primite. Plata se face separat, la bancă." /> : null}
        {p.not_mailed !== null && p.not_mailed !== undefined ? <Tick co={s.co} id={`not-mailed-${p.id}`} label="Exclude documentele din dosarul pentru contabil"
          confirm={{ text: `Excluzi documentele de la ${partnerName(p)} din dosarul pentru contabil al firmei ${firm}? Regula se aplică și documentelor pe care nu le-ai trimis încă.`, yes: "Exclude documentele" }}
          shown="Documentele nu intră în dosarul pentru contabil." on={p.not_mailed} can={!!p.can_set_not_mailed} action="rule-partner-not-mailed" body={{ partner: p.id }} /> : null}
        {pages.remembered!.total ? (
          <section aria-labelledby="p-kept">
            <div className={sectionHeadingStyle}><h2 id="p-kept">Reguli salvate</h2></div>
            <RememberedList s={s} partner={p.id} first={pages.remembered!} />
          </section>
        ) : null}
        {pages.report_formats!.total ? <Company s={s}><PartnerHistory s={s} partner={p.id} collection="report_formats" first={pages.report_formats!} cls="card pad" heading={<h2>Formate de raport salvate</h2>}>
          {(f) => <div key={`${p.id}:${f.signature}`} className="flex flex-wrap items-center justify-between gap-3 py-2">
            <p className="m-0 min-w-0 flex-1 basis-56 wrap-anywhere">{Object.entries(f.mapping).map(([k, v]) => `${REPORT_FIELDS.find(([key]) => key === k)?.[1] ?? "Coloană"}: ${v}`).join(", ")}</p>
            <Act action="settlement-format-delete" body={{ partner: p.id, signature: f.signature }} label="Șterge formatul" cls="btn g"
              confirm={{ text: f.senders.length
                ? `Ștergi formatul pentru ${partnerName(p)} la ${firm}? Se șterg și adresele expeditorilor. Importul prin e-mail se oprește pentru acest format. Rapoartele deja importate rămân.`
                : "Ștergi formatul? La următorul raport alegi din nou coloanele.", yes: "Șterge formatul", danger: true }} />
            <FormatSenders key={`${p.id}:${f.signature}:${f.senders.join(",")}`} partner={p.id} signature={f.signature} saved={f.senders} />
          </div>}</PartnerHistory></Company> : null}
        {pages.transactions!.total ? (
          <section aria-labelledby="p-tx">
            <div className={sectionHeadingStyle}><h2 id="p-tx">Tranzacții asociate</h2></div>
            <PartnerHistory s={s} partner={p.id} collection="transactions" first={pages.transactions!}>{(r) => <TxRow key={r.id} t={r.transaction} s={s} description={r.said} />}</PartnerHistory>
          </section>
        ) : null}
      </>}
    </Sheet>
  );
}

/** The exact addresses whose mailed reports in this format are imported for this payer; administrators only. */
function FormatSenders({ partner, signature, saved }: { partner: string; signature: string; saved: string[] }) {
  const [senders, setSenders] = useState(saved.join("\n"));
  const admin = useCan("manage_firms"), { busy } = useApp();
  const id = `senders-${signature.slice(0, 12)}`;
  const stop = saved.length > 0 && !senders.trim();
  if (!admin && !saved.length) return null;
  return <details className="w-full">
    <Summary>{`Expeditori de rapoarte${saved.length ? ` (${saved.length})` : ""}`}</Summary>
    {admin ? <>
      <Label htmlFor={id}>Adrese de e-mail</Label>
      <p className={noteLeftStyle} id={`${id}-note`}>Cel mult 10 adrese, câte una pe rând. Rapoartele în acest format se importă automat. Confirmă încasările după ce verifici extrasul.</p>
      <Textarea id={id} value={senders} rows={2} maxLength={2550} readOnly={busy} aria-describedby={`${id}-note`}
        onChange={(e) => setSenders(e.target.value)} />
      <Actions><Act action="settlement-format-senders" body={{ partner, signature, senders }}
        label={stop ? "Oprește importul prin e-mail" : "Salvează adresele"}
        off={senders === saved.join("\n")} why="Nicio modificare de salvat." /></Actions>
    </> : <p className={noteLeftStyle}>{saved.join(", ")}</p>}
  </details>;
}

/** Modifică: the saved client's details in the invoicing form, saved with its id (`client-save`). A changed CUI can give the
 * partner a new id; the sheet follows it. */
function ClientEdit({ p, onDone }: { p: Partner; onDone: () => void }) {
  const s = useCompany();
  const { route, go } = useApp();
  const { data, failed, set, retry, retrying } = useInvoicing(s.co);
  const box = useRef<HTMLFieldSetElement>(null);
  const c = data?.clients.find((x) => x.id === p.client_id);
  const shown = !!data;
  useEffect(() => {
    if (shown) box.current?.querySelector<HTMLElement>("input, button")?.focus();
  }, [shown]);
  const saved = (_: string, r: InvoicingResult) => {
    const moved = r.state?.partners.find((x) => x.client_id === p.client_id);
    if (moved && moved.id !== p.id) go({ ...route, p: moved.id }, { replace: true });
    onDone();
  };
  if (!data) return failed ? <InvoicingFailed retry={retry} retrying={retrying} /> : null;
  return (
    <div className="mt-5">
      <fieldset className="m-0 min-w-0 rounded-card border border-solid border-line p-4" ref={box}>
        <legend className="px-1 text-base font-semibold">Client</legend>
        {c ? <ClientForm inv={data} set={set} id={c.id} initial={editable(c)} onSaved={saved} onCancel={onDone} />
          : <>
            <p className={noteLeftStyle} role="alert">Clientul nu mai este salvat.</p>
            <Actions><Button type="button" className="btn g" onClick={onDone}>Renunță</Button></Actions>
          </>}
      </fieldset>
    </div>
  );
}

/** The partner's name in an invoice's sheet: a link to the partner when the engine knows one. */
/** A tick on the partner's sheet: a setting of this firm, confirmed before enabling it; the sheet stays open and the tick changes in
 * place with the state the engine sends back. For an administrator, allowed before the install goes live (it prepares, never
 * pays or sends). Anyone else sees only `shown`, when the setting is on. */
function Tick({ co, id, label, shown, on, can, about, action, body, confirm }: { co: Co; id: string; label: string; shown: string; on: boolean;
  can: boolean; about?: string; confirm: Ask; action: "rule-supplier-autopay" | "rule-partner-not-mailed"; body: Record<string, string> }) {
  const { run, busy } = useApp();
  const allowed = useCan("manage_rules");
  const change = (v: boolean) => void run(co, () => post(action, { co, ...body, on: v ? "1" : "0" }), v ? confirm : undefined, () => false);
  if (!can || !allowed) return on ? <p className={`${noteLeftStyle} my-4`}>{shown}</p> : null;
  const note = about ?? "";
  return (
    <Panel className="card my-4">
      <Label className="cursor-pointer" htmlFor={id}>
        <Input id={id} type="checkbox" checked={on} disabled={busy} aria-describedby={note ? `${id}-about` : undefined}
          onChange={(e) => change(e.target.checked)} />
        {label}
      </Label>
      {note ? <p className={`${noteLeftStyle} mt-2! pl-6`} id={`${id}-about`}>{note}</p> : null}
    </Panel>
  );
}

export function PartnerLink({ id, name, cui }: { id: string | null; name: string; cui?: string | null }) {
  const shown = name || (cui ? `CUI ${cui}` : "");
  return id ? <L to={{ p: id }} className="inline-flex items-center gap-1 text-ink no-underline hover:underline [&_svg]:size-3.5 [&_svg]:text-muted" label={`Partener: ${shown}`}>{shown}<I n="caret-right" /></L>
    : <>{shown}</>;
}

