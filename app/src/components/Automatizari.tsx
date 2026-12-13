"use client";
import { Actions, Button, Form, Label, Panel, Select, rowIconStyle, rowStyle, rowTextStyle, sectionHeadingStyle, settingsPageStyle } from "./Controls";
// Automatizări: the engine's rules (`rules` in api/state), grouped by what they prepare, each with its state, what it last did and
// why it is held. The engine decides every state, reason and whether a rule can be stopped or started; the app only words them.
import { useState, type FormEvent, type ReactNode } from "react";
import { post } from "@/lib/api";
import { dm, nOf, type Tone } from "@/lib/format";
import type { Route } from "@/lib/nav";
import { coName, isAll, parts, type Rule, type State } from "@/lib/types";
import { useApp, useCan } from "./context";
import type { Ask } from "./Confirm";
import { REFUSED_WHY } from "./derive";
import { RecurrenceRow } from "./Recurring";
import { ABOUT as REMINDERS_ABOUT, ReminderRule, TITLE as REMINDERS } from "./ReminderRule";
import { RememberedList } from "./RememberedList";
import { I, L, ROW_TINT, TONE_TEXT, Title, ICON_TINT } from "./ui";

/** A rule's row that opens where it is set: its focus ring inside, like `Row`'s. */
const linkRow = `${rowStyle} flex-wrap text-ink sm:flex-nowrap hover:bg-inset focus-visible:rounded-card focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-focus`;

/** The page's groups, in order, and the kinds each one holds. */
const GROUPS: [string, Rule["kind"][]][] = [
  ["Facturare", ["spv_auto_upload", "shop_auto_issue"]], ["Încasări", ["client_reminders"]], ["Plăți", ["supplier_autopay"]], ["Documente", ["accountant_pack", "receipt_upload"]],
];

/** Why the engine holds a rule, in words; `paused` needs none (the state says Regulă oprită), an unknown code shows nothing. */
const WHY: Partial<Record<NonNullable<Rule["reason"]>, [Tone, string]>> = {
  shadow_mode: ["", "Funcționează doar în Live."],
  anaf_not_connected: ["", "Lipsește conexiunea la ANAF."],
  supplier_inactive: ["late", REFUSED_WHY.supplier_inactive[1]],
  invoice_refused: ["late", "O factură a furnizorului nu intră în fișierul de plăți. Motivul e pe factură."],
  revoked: ["", "Linkul a fost revocat."],
  expired: ["", "Linkul a expirat."],
  exhausted: ["", "Limita de fișiere a fost atinsă."],
  invalid_settings: ["late", "Alege din nou numărul de zile ca să primești reamintiri."],
};

type Shown = { icon: string; title: string; about: string; to?: Partial<Route> };

function shown(r: Rule): Shown {
  switch (r.kind) {
    case "spv_auto_upload":
      return { icon: "paper-plane-tilt", title: "Trimitere automată în SPV", about: "Doar pentru facturile cu transmitere obligatorie." };
    case "shop_auto_issue":
      return { icon: "plugs", title: `Emitere automată, ${r.label || "magazin"}`, about: "Se emit facturi pentru comenzile din magazin.",
        to: { co: r.company, tab: "setari", sec: "integrari", int: r.id.split(":")[2] } };
    case "accountant_pack":
      return { icon: "envelope-simple", title: "Dosarul lunar pentru contabil", about: "Descarcă dosarul și trimite-l contabilului prin e-mail.",
        to: { co: r.company, tab: "rapoarte" } };
    case "receipt_upload":
      return { icon: "link-simple", title: r.label || "Bondrop", about: "Link Bondrop pentru bonuri și alte documente.",
        to: { co: r.company, tab: "setari", sec: "acces" } };
    case "supplier_autopay":
      return { icon: "currency-circle-dollar", title: r.label || "Furnizor", about: "Facturile eligibile intră în fișierul de plăți." };
    case "client_reminders":
      return { icon: "clock", title: REMINDERS, about: REMINDERS_ABOUT };
  }
}

/** Reasons that keep the whole rule from running: it is never active then, its reason says what it waits for. */
const WAITS: Rule["reason"][] = ["shadow_mode", "anaf_not_connected"];

/** The rule's state, then what waits on it and what it last did: "Regulă oprită. 3 facturi așteaptă trimiterea manuală." Empty
 * for a rule that waits with nothing else to say. */
function status(r: Rule, today: string): string {
  const xs: string[] = [];
  if (r.kind === "receipt_upload") {
    if (r.enabled) xs.push("Link activ");
  } else if (r.kind !== "accountant_pack" && (!r.enabled || !WAITS.includes(r.reason))) {
    xs.push(r.enabled ? "Regulă activă" : "Regulă oprită");
  }
  if (r.waiting_manual) xs.push(`${nOf(r.waiting_manual, "O factură așteaptă", "facturi așteaptă")} trimiterea manuală`);
  if (r.waiting_queue) xs.push(`La următoarea verificare după pornire, ${nOf(r.waiting_queue, "o factură poate intra", "facturi pot intra")} în fișierul de plăți`);
  if (r.settings && "upload_after_days" in r.settings) xs.push(`Se trimit ${sendDay(r.settings.upload_after_days)}`);
  const last = r.last;
  if (last?.count && (r.kind === "accountant_pack" || r.kind === "receipt_upload")) {
    const count = r.kind === "accountant_pack" ? nOf(last.count, "Un dosar pregătit", "dosare pregătite")
      : nOf(last.count, "Un fișier primit", "fișiere primite");
    const when = last.date ? `${last.count > 1 ? ", ultimul" : ""} pe ${dm(last.date, today)}` : "";
    xs.push(count + when);
    return `${xs.join(". ")}.`;
  }
  return xs.length > 1 || r.settings && "upload_after_days" in r.settings ? `${xs.join(". ")}.` : xs[0] ?? "";
}

/** When the SPV rule sends an invoice, as its row and its choice say it. */
const sendDay = (n: number) => n === 0 ? "la prima verificare după emitere" : n === 1 ? "la o zi după emitere" : `la ${n} zile după emitere`;

/** A pause changes how invoices issued during it can reach SPV, even after the rule starts again. */
function ruleQuestion(r: Rule, firm: string): Ask | undefined {
  if (r.kind === "spv_auto_upload") return r.can_pause
    ? { text: `Oprești trimiterea automată în SPV pentru ${firm}? Facturile emise în pauză vor trebui trimise manual, chiar dacă repornești regula.`, yes: "Oprește trimiterea" }
    : { text: `Activezi trimiterea automată în SPV pentru ${firm}? Facturile de dinaintea pauzei se pot trimite la următoarea verificare în Live. Pe cele emise în pauză le trimiți manual.`, yes: "Activează trimiterea" };
  if (r.can_pause) return;
  if (r.kind === "shop_auto_issue") return {
    text: `Activezi emiterea automată pentru ${firm}? În Live, comenzile din ${r.label || "magazin"} devin facturi.`, yes: "Activează emiterea",
  };
  if (r.kind === "supplier_autopay") return {
    text: `Adaugi automat în fișierul de plăți al firmei ${firm} facturile eligibile de la ${r.label || "acest furnizor"}? `
      + (r.waiting_queue ? `${nOf(r.waiting_queue, "O factură poate intra", "facturi pot intra")} la următoarea verificare. ` : "")
      + "Poți descărca fișierul doar în Live. Plata se face separat, la bancă.",
    yes: "Activează regula",
  };
}

/** One rule: its name, what it does, its state and why it is held, Oprește or Pornește when the engine allows it, and
 * Modifică when it has settings to change (the SPV rule only while it runs: off, its day has no effect). */
function RuleRow({ r, today, firm }: { r: Rule; today: string; firm: string }) {
  const [editing, setEditing] = useState(false);
  const { run, busy } = useApp();
  const x = shown(r);
  const why = r.reason ? WHY[r.reason] : undefined;
  const tone: Tone = why?.[0] === "late" ? "late" : r.enabled && !r.reason ? "ok" : "";
  const allowed = useCan("manage_rules"), integrate = useCan("manage_integrations"), mode = useCan("manage_firms");
  const links = useCan("manage_tokens");
  const days = r.settings && "upload_after_days" in r.settings ? r.settings.upload_after_days : null;
  const editable = allowed && !!r.can_edit && days !== null;
  if (editing && !editable) setEditing(false); // another administrator may have paused the rule
  const edit = editable && !editing;
  const change = allowed && (r.can_pause || r.can_resume);
  const verb = r.can_pause ? "Oprește" : "Pornește";
  const inner = (
    <>
      <span className={`${rowIconStyle} ${tone} ${ROW_TINT[tone] ?? ICON_TINT}`}><I n={x.icon} /></span>
      <span className={rowTextStyle}>
        <b>{x.title}</b>
        <small className="text-muted">{x.about}</small>
        {status(r, today) ? <small className={TONE_TEXT[tone === "ok" ? "ok" : ""]}>{status(r, today)}</small> : null}
        {why ? <small className={TONE_TEXT[why[0]]}>{why[1]}{r.reason === "anaf_not_connected" && integrate ? <>{" "}
          <L to={{ co: r.company, tab: "setari", sec: "integrari" }} at="k-anaf" className="font-semibold text-ink underline">Conectează ANAF</L></> : null}
          {r.reason === "shadow_mode" && mode ? <>{" "}<L to={{ co: r.company, tab: "setari", sec: "mod" }} className="font-semibold text-ink underline">Setări › Mod</L></> : null}</small> : null}
      </span>
      {edit || change ? <span className={edit && change ? "flex w-full shrink-0 gap-2 pl-12 sm:w-auto sm:pl-0" : "contents"}>
        {edit ? <Button id={`spv-${r.company}-edit`} type="button" variant="secondary" disabled={busy} aria-label={`Modifică regula ${x.title}`}
          onClick={() => setEditing(true)}>Modifică</Button> : null}
        {change ? (
          <Button type="button" variant="secondary" disabled={busy || (editing && days !== null)} aria-label={`${verb} regula ${x.title}`}
            onClick={() => run(r.company, () => post(r.can_pause ? "rule-pause" : "rule-resume", { co: r.company, id: r.id }), ruleQuestion(r, firm), () => false)}>
            {verb}
          </Button>
        ) : null}
      </span> : null}
    </>
  );
  const accessible = r.kind === "receipt_upload" ? links : r.kind !== "shop_auto_issue" || integrate;
  const row = x.to && !change && accessible
    ? <L to={x.to} at={r.kind === "receipt_upload" ? "h-links" : undefined} className={linkRow}>{inner}</L>
    : <div className={`${rowStyle} flex-wrap sm:flex-nowrap`}>{inner}</div>;
  if (!editing || days === null) return row;
  return <>{row}<SpvDay r={r} days={days} onClose={() => {
    setEditing(false);
    setTimeout(() => document.getElementById(`spv-${r.company}-edit`)?.focus());
  }} /></>;
}

/** The SPV rule's day, chosen under its row; the engine refuses it while the rule is off. */
function SpvDay({ r, days, onClose }: { r: Rule; days: number; onClose: () => void }) {
  const { run, busy } = useApp();
  const [day, setDay] = useState(String(days));
  const id = `spv-${r.company}-day`;
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const res = await run(r.company, () => post("rule-spv-delay", { co: r.company, days: day }), undefined, () => false);
    if (res?.ok) onClose();
  };
  return (
    <Form className="border-0 border-t border-solid border-line bg-inset p-5 sm:p-6" onSubmit={save} aria-label="Modifică regula Trimitere automată în SPV">
      <Label htmlFor={id}>Când se trimit facturile</Label>
      <Select id={id} value={day} disabled={busy} onChange={(e) => setDay(e.target.value)}>
        {[0, 1, 2, 3, 4, 5].map((n) => <option key={n} value={String(n)}>{sendDay(n).replace(/^la/, "La")}</option>)}
      </Select>
      <p className="mt-2 text-sm text-muted">Intervalul se calculează în zile calendaristice de la emitere.</p>
      <Actions>
        <Button type="submit" disabled={busy}>Salvează</Button>
        <Button type="button" variant="secondary" disabled={busy} onClick={onClose}>Renunță</Button>
      </Actions>
    </Form>
  );
}

/** Bondrop before its first link: where links are made. */
function NoLinks({ co }: { co: string }) {
  return (
    <L to={{ co, tab: "setari", sec: "acces" }} at="h-links" className={linkRow}>
      <span className={`${rowIconStyle} ${ICON_TINT}`}><I n="link-simple" /></span>
      <span className={rowTextStyle}><b>Creează un link Bondrop</b><small className="text-muted">Încarcă bonuri și alte documente de pe telefon.</small></span>
    </L>
  );
}

/** Recurring invoices start from a saved draft (its sheet has Repetă lunar): the way to Vânzări's drafts. */
function NewRecurring({ co }: { co: string }) {
  const allowed = useCan("member");
  if (!allowed) return null;
  return (
    <L to={{ co, tab: "vanzari" }} at="drafts-h" className={linkRow}>
      <span className={`${rowIconStyle} ${ICON_TINT}`}><I n="plus" /></span>
      <span className={rowTextStyle}><b>Configurează emiterea lunară</b><small className="text-muted">Alege o ciornă sau creează una în Vânzări.</small></span>
    </L>
  );
}

/** A company's rules by group, Facturare with its recurring invoices; a group with nothing in it is left out, except
 * Facturare and Documente's ways to a new recurring invoice and to Bondrop. */
function Groups({ s, head }: { s: State; head: (name: string, id: string) => ReactNode }) {
  const links = useCan("manage_tokens");
  const kept = (s.record_counts?.remembered ?? s.transactions.remembered.length) ? (
    <section key="kept" aria-labelledby={`r-${s.co}-kept`}>
      {head("Reguli salvate", `r-${s.co}-kept`)}
      <RememberedList s={s} />
    </section>
  ) : null;
  return [...GROUPS.map(([name, kinds]) => {
    const rules = s.rules.filter((r) => kinds.includes(r.kind));
    const invoicing = kinds.includes("spv_auto_upload");
    const bondrop = links && kinds.includes("receipt_upload") && !rules.some((r) => r.kind === "receipt_upload");
    if (!rules.length && !bondrop && !invoicing) return null;
    const id = `r-${s.co}-${name}`;
    return (
      <section key={name} aria-labelledby={id}>
        {head(name, id)}
        <Panel padded={false}>
          {rules.map((r) => (r.kind === "client_reminders"
            ? <ReminderRule key={r.id} r={r} why={r.reason ? WHY[r.reason] : undefined} />
            : <RuleRow key={r.id} r={r} today={s.today} firm={coName(s)} />))}
          {invoicing ? s.recurrences.map((x) => <RecurrenceRow key={x.id} x={x} today={s.today} firm={coName(s)} />) : null}
          {invoicing ? <NewRecurring co={s.co} /> : null}
          {bondrop ? <NoLinks co={s.co} /> : null}
        </Panel>
      </section>
    );
  }), kept];
}

export function Automatizari() {
  const { view } = useApp();
  const all = isAll(view);
  return (
    <div className={settingsPageStyle}>
      <Title>Automatizări</Title>
      {all ? parts(view).map((s) => (
        <section key={s.co} aria-labelledby={`r-${s.co}`}>
          <div className={sectionHeadingStyle}><h2 id={`r-${s.co}`}>{coName(s)}</h2></div>
          <Groups s={s} head={(name, id) => <h3 id={id} className="mb-3 mt-6 text-base font-semibold">{name}</h3>} />
        </section>
      )) : <Groups s={view} head={(name, id) => <div className={sectionHeadingStyle}><h2 id={id}>{name}</h2></div>} />}
    </div>
  );
}
