"use client";
import { Button, Panel, Skeleton, bannerStyle, filterLinkStyle, sectionHeadingStyle } from "./Controls";
import { useCallback, useState } from "react";
import { getBrowse } from "@/lib/api";
import { ClearFilters, ListCount, ListTools, PageNav, usePage } from "./Paging";
import { cap, curOf, dm, lei, luna, nOf, phrase, type Tone } from "@/lib/format";
import { openSheet, type Route } from "@/lib/nav";
import type { CompanyEntry, State, Transaction, TransactionSaid } from "@/lib/types";
import { Accounts, UploadMenu } from "./Accounts";
import { HeldMoney } from "./Dashboard";
import { useCompanies } from "./Companies";
import { useApp, useCan, useCompany } from "./context";
import { bankLine, bankSign, fold } from "./derive";
import { Empty, L, Row, Title } from "./ui";

const FILTERS: [Route["f"], string][] = [["", "De explicat"], ["all", "Toate"], ["in", "Intrări"], ["out", "Ieșiri"]];

/** One transaction: who (the bank's text), what explains it or "De explicat", the signed amount and the account. One the
 * engine explained opens what explains it, a credit a Decontare waits on opens it; one De explicat or explained by the user
 * opens its own sheet. */
export function TxRow({ t, s, description }: { t: Transaction; s: State; description: TransactionSaid | null }) {
  const credit = t.direction === "credit";
  const who = t.counterparty || t.details || (credit ? "Intrare în cont" : "Ieșire din cont");
  const tone: Tone = t.explanation ? "ok" : "";
  // a missing document says by itself what is left to do
  const pending = (!description || description.proposal) && (t.awaiting ? "Aștept factura" : "De explicat");
  const sub = phrase(pending, description?.text, dm(t.date, s.today));
  const orig = t.orig ? `${lei(t.orig.amount)} ${curOf(t.orig.currency)}` : "";
  return (
    <Row icon={credit ? "arrow-down-left" : "arrow-up-right"} title={who} sub={sub} subcls={tone} badge={tone}
      val={`${credit ? "+" : "−"}${lei(t.amount)} ${curOf(t.currency)}`}
      vsub={phrase(orig, t.account ? `cont ${t.account}` : "")} cls="tx"
      to={(t.explanation && t.explanation.kind !== "history" && !("link" in t.explanation && t.explanation.link)) || (t.proposal?.kind === "settlement" && !t.can_link) ? description?.to : { tx: t.id }} />
  );
}

export function Tranzactii() {
  const s = useCompany();
  const { route, hash, go, view } = useApp();
  const [query, setQuery] = useState("");
  // a month asked for in the link is kept even without transactions: the list then says so
  const month = /^\d{4}-(0[1-9]|1[0-2])$/.test(route.month) ? route.month : "";
  const { from, to } = route;
  const range = from || to ? phrase(month && cap(luna(month)), `${dm(from, s.today) || "…"} – ${dm(to, s.today) || "…"}`) : "";
  const q = fold(query.trim());
  const filter = route.f === "" || route.f === "in" || route.f === "out" ? route.f : "all";
  const read = useCallback((cursor: string, signal?: AbortSignal) => getBrowse(s.co, "tranzactii", { cursor, f: filter, month, from, to, q }, signal), [s, filter, month, from, to, q]);
  const page = usePage(read, q ? 200 : 0, s.co, undefined, `${s.co}|${filter}|${month}|${from}|${to}|${q}`, { keepPage: true });
  const months = [...new Set([...page.months, ...(month ? [month] : [])])].sort().reverse();
  const pick = (m: string) => go({ co: route.co, tab: "tranzactii", f: route.f, month: m }, { replace: true });
  const companies = useCompanies();
  const c = companies.data?.companies.find((x) => x.key === s.co);
  const manage = useCan("manage_firms") && view.can_manage_companies === true;
  const upload = hash === "#incarca-extras" && !openSheet(route);
  const filtered = q || month || from || to || route.f === "in" || route.f === "out";
  const caughtUp = !filtered && !route.f && !!page.months.length;
  return (
    <div className="grid min-w-0 grid-cols-1 gap-x-6 xl:grid-cols-[minmax(0,1fr)_300px]">
      <div className="col-span-full flex flex-wrap items-center justify-between gap-3">
        <Title>Tranzacții</Title>
        {manage && c ? <UploadMenu key={c.key} c={c} accounts={c.accounts ?? []} reload={companies.reload} statement={upload} />
          : manage && !companies.data && !companies.failed ? <Skeleton className="h-11 w-52 rounded-control min-[1100px]:h-[38px]" /> : null}
      </div>
      <div className="min-w-0">
        <ListTools range={range} monthLabel={range ? "Perioada" : "Luna"} month={month} months={months} onMonth={pick}
          query={query} onQuery={setQuery} label="Caută nume, sumă sau factură"
          filters={FILTERS.map(([f, label]) => (
            <L key={f} to={{ tab: "tranzactii", f, month, from, to }} className={filterLinkStyle} current={route.f === f}>
              {label}{f === "" && s.transactions.to_explain ? <>{" "}<small className="n text-xs tabular-nums">{s.transactions.to_explain}</small></> : null}
            </L>
          ))}
          count={<ListCount page={page} text={cap(nOf(page.total, "o tranzacție", "tranzacții"))} />} />
        <Panel padded={false} role="region" aria-label="Tranzacții" aria-busy={page.loading} className="card rounded-panel!">
          <PageNav page={page} />
          <div className="divide-x-0 divide-y divide-solid divide-line/60">
            {page.data.map((row) => <TxRow key={row.id} t={row.transaction} s={s} description={row.said} />)}
          </div>
          {!page.loading && !page.error && !page.total ? <Empty ok={caughtUp} action={filtered
            ? <ClearFilters clear={() => setQuery("")} />
            : caughtUp ? <L to={{ tab: "tranzactii", f: "all" }} className="btn">Vezi toate tranzacțiile</L>
              : manage && c ? <L to={{ tab: "tranzactii" }} at="incarca-extras" className="btn">Încarcă extrasul</L> : null} /> : null}
        </Panel>
      </div>
      <aside className="min-w-0" aria-label="Conturi și extrase">
        <CompanyAccounts {...companies} c={c} manage={manage} />
        <Statements s={s} />
        <HeldMoney />
      </aside>
    </div>
  );
}

/** The company's accounts (api/companies), the same read as Încarcă. */
function CompanyAccounts({ data, failed, reload, c, manage }: ReturnType<typeof useCompanies> & { c: CompanyEntry | undefined; manage: boolean }) {
  const s = useCompany();
  // as Firme: a failed read keeps what was shown and says it may be old, with a retry
  const banner = failed ? (
    <div className={bannerStyle} role="alert">
      <b>{data ? "Lista nu a putut fi actualizată. Datele afișate pot fi vechi." : "Conturile nu au putut fi încărcate."}</b>
      <Button type="button" className="btn g" onClick={reload}>Reîncearcă</Button>
    </div>
  ) : null;
  return (
    <>
      {banner}
      {c?.accounts ? <Accounts c={c} accounts={c.accounts} manage={manage} balances={s.dashboard.balances} /> : null}
    </>
  );
}

/** The statements of the months before this one (the engine's reports carry them), as Bancă showed them. */
function Statements({ s }: { s: State }) {
  const months = s.reports.filter((r) => r.bank).map((r) => ({ month: r.month, v: r.bank! }));
  return (
    <>
      <div className={sectionHeadingStyle}><h2 id="h-extrase">Extrase lunare</h2></div>
      <Panel padded={false}>
        {months.length ? months.map(({ month, v }) => {
          const name = cap(luna(month));
          if (v.error) return <Row key={month} icon="bank" title={name} sub={bankLine(v)[0]} subcls="late" />;
          if (!v.statement || v.missing.length) return <Row key={month} icon="bank" title={name} sub={bankLine(v)[0]} />;
          const [c, t]: [Tone, string] = v.balanced ? ["ok", "Totalurile se potrivesc"]
            : v.balanced === false ? ["late", "Diferențe de verificat"] : ["", "Neverificat încă"];
          return <Row key={month} icon="bank" title={name} sub={`Primit. ${t}`} subcls={c} badge={c} sign={bankSign(v)} />;
        }) : <Empty />}
      </Panel>
    </>
  );
}
