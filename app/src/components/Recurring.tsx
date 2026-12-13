"use client";
import { Button, Input, Label, Actions, Panel, noteLeftStyle, rowStyle, rowTextStyle, rowIconStyle } from "./Controls";
// Recurring invoices (docs/openapi.json): a rule that issues an invoice each month from a saved draft.
// The engine computes the client, the total and the next invoice's day and issues with every check of a manual issue (a
// refusal leaves a draft and a task); the app shows them, stops, starts and deletes a rule, and makes one from a draft (Repetă lunar).
import { useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { postInvoicing } from "@/lib/api";
import { cap, curOf, daysAfter, daysTo, dm, lei, luna, nOf, type Tone } from "@/lib/format";
import type { Draft, InvoicingResult, Recurrence } from "@/lib/types";
import { useFirmLabel } from "./FirmScope";
import { useApp, useCan, useCompany } from "./context";
import type { Ask } from "./Confirm";
import { I, L, ROW_TINT, TONE_TEXT, ICON_TINT } from "./ui";

/** Why the engine holds a rule; `manual` (stopped by someone) needs none. */
const WHY: Record<NonNullable<Recurrence["reason"]>, [Tone, string] | null> = {
  manual: null,
  missing_client: ["late", "Clientul nu mai există. Creează o regulă nouă dintr-o ciornă cu alt client."],
  missing_series: ["late", "Adaugă din nou seria în Setări › Facturare, apoi pornește regula."],
  invalid_template: ["late", "Datele facturii nu mai sunt valide. Creează o regulă nouă dintr-o ciornă actualizată."],
  rate_unavailable: ["soon", "Cursul BNR nu a putut fi citit. Verificarea se reia automat."],
  unsupported_currency: ["late", "BNR nu publică un curs pentru această monedă. Pentru o regulă nouă, alege altă monedă."],
};

/** One recurring invoice: its client, amount and due days, its state and next draft, and Oprește / Pornește / Șterge when
 * The engine accepts them (`can_pause`, `can_resume`, `can_delete`). */
export function RecurrenceRow({ x, today, firm }: { x: Recurrence; today: string; firm: string }) {
  const { run, busy } = useApp();
  const allowed = useCan("member");
  const why = x.reason ? WHY[x.reason] : null;
  const tone: Tone = why?.[0] ?? (x.paused ? "" : "ok");
  const name = x.client ?? "Client șters";
  const amount = x.total ? `${lei(x.total)} ${curOf(x.template.currency)} pe lună` : "Factură lunară";
  const due = x.due_days ? `scadența la ${nOf(x.due_days, "o zi", "zile")}` : "scadența în ziua emiterii";
  const toggle = x.can_pause ? "Oprește" : x.can_resume ? "Pornește" : null;
  const state = [x.paused ? "Oprită" : "Pornită"];
  if (x.next_date) state.push(`Următoarea emitere este programată pe ${dm(x.next_date, today)}`);
  const last = x.last_period && x.last_invoice?.at.startsWith(x.last_period) ? x.last_invoice : null;
  if (x.last_period && !last) state.push(`În ${luna(x.last_period)} s-a pregătit o ciornă`);
  if (x.last_skipped) state.push(`${cap(nOf(x.last_skipped.count, "o lună", "luni"))} fără factură, până în ${luna(x.last_skipped.through_period)}`);
  const send = (op: "recurrence-pause" | "recurrence-resume" | "recurrence-delete", confirm?: Ask) =>
    run(x.company, () => postInvoicing(op, { co: x.company, id: x.id }), confirm, () => false);
  const immediate = dueToday(today, x.start_period, x.day, x.last_period)
    ? " Factura pentru luna aceasta se poate emite la următoarea verificare automată." : "";
  const retry = x.reason === "invalid_template" || x.reason === "unsupported_currency"
    ? " Dacă problema persistă, regula se oprește din nou." : "";
  const change = () => x.can_pause ? send("recurrence-pause") : send("recurrence-resume", {
    text: `Reiei emiterea lunară pentru ${name} la ${firm}?${immediate}${retry}`,
    yes: "Reia emiterea",
  });
  const remove = async () => {
    const r = await send("recurrence-delete", { text: `Ștergi regula de emitere lunară pentru ${name}? Facturile emise și ciornele rămân.`, yes: "Șterge regula", danger: true });
    if (r?.ok) document.querySelector<HTMLElement>("h1")?.focus();
  };
  return (
    <div className={`row flex-wrap sm:flex-nowrap ${rowStyle}`}>
      <span className={`ic ${tone} ${rowIconStyle} ${ROW_TINT[tone] ?? ICON_TINT}`}><I n="invoice" /></span>
      <span className={`t ${rowTextStyle} basis-[calc(100%_-_3.25rem)] sm:basis-auto`}>
        <b>{name}</b>
        <small className="text-muted">{amount}, {due}.</small>
        <small className={tone === "ok" ? `ok ${TONE_TEXT.ok}` : TONE_TEXT[""]}>{state.length > 1 ? `${state.join(". ")}.` : state[0]}</small>
        {last && x.last_period ? <small className="text-muted">În {luna(x.last_period)} s-a emis factura{" "}
          <L to={{ co: x.company, tab: "vanzari", iss: last.id }} className="font-semibold text-ink underline">{last.number}</L>.</small> : null}
        {why ? <small className={`${why[0]} ${TONE_TEXT[why[0]]}`}>
          {x.reason === "missing_series" && `Seria ${x.series} nu mai există. `}{why[1]}
        </small> : null}
      </span>
      <span className="ml-12 flex flex-wrap gap-2 sm:ml-auto sm:shrink-0">
        {allowed && toggle ? (
          <Button type="button" variant="secondary" disabled={busy} aria-label={`${toggle} emiterea lunară pentru ${name}`}
            onClick={change}>
            {toggle}
          </Button>
        ) : null}
        {allowed && x.can_delete ? (
          <Button type="button" variant="danger" disabled={busy} aria-label={`Șterge regula de emitere lunară pentru ${name}`} onClick={remove}>
            Șterge
          </Button>
        ) : null}
      </span>
    </div>
  );
}

const whole = (v: string) => (/^\d{1,3}$/.test(v.trim()) ? Number(v) : null);

/** Whether the engine's `due` accepts this schedule today (including a clamped day on a shorter month's last day). */
const dueToday = (today: string, start: string, day: number, last?: string | null) => {
  const month = today.slice(0, 7);
  return month >= start && (!last || month > last)
    && (day <= Number(today.slice(8, 10)) || daysAfter(today, 1).slice(0, 7) !== month);
};

/** Pin the chosen first month and the draft version shown. Later edits must not change the template being confirmed. */
export function RepeatMonthly({ draft, onDone }: { draft: Draft; onDone: (r: InvoicingResult | null) => void }) {
  const s = useCompany();
  const { run, busy } = useApp();
  const firm = useFirmLabel();
  const [day, setDay] = useState(draft.issue_date.slice(8, 10).replace(/^0/, ""));
  const [dueDays, setDueDays] = useState(String(Math.max(0, daysTo(draft.due_date, draft.issue_date) ?? 0)));
  const month = s.today.slice(0, 7);
  const [first, setFirst] = useState(() => daysAfter(month + "-01", 32).slice(0, 7));
  const [duplicates, setDuplicates] = useState<Record<string, string>>({});
  const rules = useRef<HTMLAnchorElement>(null);
  const when = whole(day), due = whole(dueDays);
  const problem = !when || when > 31 ? "Alege o zi între 1 și 31." : due === null || due > 365 ? "Alege un termen între 0 și 365 de zile."
    : !/^\d{4}-(0[1-9]|1[0-2])$/.test(first) || first < month ? "Alege luna curentă sau o lună viitoare." : "";
  const context = `${s.co}:${draft.id}:${draft.version}`;
  const schedule = !problem && when !== null && due !== null ? `${context}:${when}:${due}:${first}` : "";
  const duplicate = schedule ? duplicates[schedule] ?? "" : "";
  const live = useRef(context);
  useLayoutEffect(() => {
    live.current = context;
    return () => { live.current = ""; };
  }, [context]);
  useLayoutEffect(() => {
    if (duplicate && document.activeElement === document.body) rules.current?.focus();
  }, [duplicate]);
  const immediate = !problem && when && dueToday(s.today, first, when)
    ? "Factura pentru luna aceasta se poate emite la următoarea verificare automată." : "";
  const create = async () => {
    if (busy || problem || duplicate || when === null || due === null) return;
    const sentContext = context, sentSchedule = schedule;
    const body = { co: s.co, draft_id: draft.id, version: draft.version, day: when, due_days: due, first_period: first };
    const total = `${lei(draft.totals.total)} ${curOf(draft.currency)}`;
    const question: Ask = {
      text: "Activezi emiterea lunară?", yes: "Activează emiterea lunară",
      details: {
        rows: [["Firmă", firm], ["Client", draft.client.name], ["Serie", draft.series], ["Luna de început", luna(first)],
          ["Ziua din lună", String(when)], ["Scadență", due ? nOf(due, "o zi", "zile") : "La emitere"], ["Totalul ciornei", total]],
        note: immediate
          ? `${immediate} Modificările ulterioare ale ciornei nu schimbă regula.`
          : "Facturile se emit automat. Modificările ulterioare ale ciornei nu schimbă regula.",
      },
    };
    const r = await run(s.co, () => postInvoicing("recurrence-create", body), question, () => false);
    if (live.current !== sentContext) return;
    if (r?.code === "duplicate_recurrence") setDuplicates((prev) => ({ ...prev, [sentSchedule]: r.message }));
    else if (r?.ok || r?.code === "stale_draft") onDone(r);
  };
  const enter = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
    e.preventDefault();
    void create();
  };
  return (
    <Panel id="repeat" className="my-5" role="group" aria-labelledby="repeat-h">
      <p className="mt-0 mb-2 text-base font-semibold" aria-live="polite">Facturi lunare{!problem && ` din ${luna(first)}`}</p>
      <p className={noteLeftStyle}>Dacă modifici ciorna mai târziu, regula rămâne neschimbată.</p>
      <fieldset disabled={busy} className="my-4 grid min-w-0 grid-cols-2 gap-x-4 gap-y-3">
        <div><Label htmlFor="repeat-day">Ziua din lună</Label>
        <Input autoFocus id="repeat-day" value={day} onChange={(e) => setDay(e.target.value)} inputMode="numeric" autoComplete="off" onKeyDown={enter} /></div>
        <div><Label htmlFor="repeat-due">Scadență, în zile</Label>
        <Input id="repeat-due" value={dueDays} onChange={(e) => setDueDays(e.target.value)} inputMode="numeric" autoComplete="off" onKeyDown={enter} /></div>
        <div className="col-span-2"><Label htmlFor="repeat-first">Luna de început</Label>
        <Input id="repeat-first" type="month" placeholder="AAAA-LL" min={month} required value={first} onChange={(e) => setFirst(e.target.value)} onKeyDown={enter} /></div>
      </fieldset>
      {problem || duplicate ? <p role="alert" className="mt-2 text-sm text-danger">{problem || duplicate}</p> : <>
        {when && when > 28 ? <p className={noteLeftStyle}>În lunile mai scurte, factura se emite în ultima zi.</p> : null}
        {immediate && <p className={noteLeftStyle}>{immediate}</p>}
      </>}
      <Actions>
        {duplicate ? <L ref={rules} className="btn primary" to={{ co: s.co, tab: "automatizari" }}
          at={`r-${s.co}-Facturare`}>Vezi regulile de emitere</L>
          : <Button type="button" disabled={busy || !!problem} onClick={create}>Activează emiterea lunară</Button>}
        <Button type="button" variant="secondary" disabled={busy} onClick={() => onDone(null)}>Renunță</Button>
      </Actions>
    </Panel>
  );
}
