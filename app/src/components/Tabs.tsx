"use client";
import { Select, buttonStyle, buttonTone, rowStyle, surfaceStyle, Input, Label, Actions, settingsPageStyle, noteLeftStyle, legendStyle } from "./Controls";
import { Mod } from "./Mode";
// The quieter tabs: Sarcini, Setări and the phone's Mai mult (its link is in the top bar); the answers to a mailed document in doubt;
// the Adaugă menu.
import { useCallback, useId, useState, type ReactNode } from "react";
import { curOf, dm, lei } from "@/lib/format";
import { isBankReturn, NEW_PARTNER, NEW_PRODUCT, type Route, type Tab } from "@/lib/nav";
import { pal } from "@/lib/palette";
import { FirmMark, markOf } from "./CompanyLogo";
import { ChooseFirm, choiceName } from "./FirmScope";
import { getBrowse } from "@/lib/api";
import { isAll, type Co, type Issued, type MailQuestion } from "@/lib/types";
import { useApp, useCan, useCompany, type Ctx } from "./context";
import { Acces } from "./Access";
import { Users } from "./Users";
import { BankReturn, Firme } from "./Companies";
import { Facturare } from "./InvoiceSeries";
export { Tasks as Sarcini } from "./Tasks";
import { Contabil } from "./Accountant";
import { ConfigCard, Integrari, SystemCard } from "./Settings";
import { CloseX, Sheet, SheetHead, useSheetButton } from "./Sheets";
import { PageNav, usePage } from "./Paging";
import { Act, I, L, Row, Spinner, Title } from "./ui";
import { UPLOAD_LABEL, useDocumentUpload } from "./ExpenseUpload";

/** A partner-specific invoice starts in that partner's company. */
export function NewInvoice({ className, partner = "", children }: {
  className: string; partner?: string; children: ReactNode;
}) {
  const { view } = useApp();
  const allowed = useCan("member");
  if (!allowed) return null;
  if (isAll(view)) return partner ? null : <ChooseFirm action={{ to: { new: "1" } }}>{children}</ChooseFirm>;
  return <L to={{ new: "1", for: partner }} className={className}>{children}</L>;
}

/** The app owns the transfer. Switching company or changing between phone and desktop replaces the navigation. */
export function useNewMenu(ctx: Ctx | null) {
  const [open, setOpen] = useState(false);
  const button = useSheetButton(open);
  const close = () => setOpen(false);
  const upload = useDocumentUpload(ctx, close);
  return upload ? { open, setOpen, close, upload, button } : null;
}

export type MenuProps = { menu: ReturnType<typeof useNewMenu> };

export function NewMenu({ menu, className, children }: MenuProps & { className: string; children: ReactNode }) {
  if (!menu) return null;
  const { open, setOpen, upload, button } = menu;
  return <button ref={button} type="button" className={className} aria-label={upload.busy ? "Se încarcă documentele…" : "Adaugă"}
    aria-haspopup="dialog" aria-expanded={open} aria-disabled={upload.busy} aria-busy={upload.busy} onClick={() => !upload.busy && setOpen(true)}>
    {upload.busy ? <Spinner /> : children}
  </button>;
}

const choice = `${rowStyle} w-full cursor-pointer rounded-field border-0 bg-transparent text-left font-medium text-ink hover:bg-inset focus-visible:-outline-offset-2 disabled:cursor-default disabled:text-muted disabled:hover:bg-transparent aria-disabled:cursor-default aria-disabled:text-muted [&>svg]:size-5 [&>svg]:shrink-0`;

export function NewChoices({ close, upload }: { close: () => void; upload: NonNullable<ReturnType<typeof useDocumentUpload>> }) {
  const { view } = useApp();
  const links = useCan("manage_tokens");
  const [picked, setPicked] = useState("");
  const all = isAll(view);
  const firm = view.companies.find(c => c.key === (all ? picked : view.co));
  const co = firm?.key;
  const link = (to: Partial<Route>, icon: string, label: string, at?: string) => {
    const content = <><I n={icon} />{label}</>;
    return co ? <L to={{ ...to, co }} at={at} className={choice} onGo={close}>{content}</L>
      : <button type="button" disabled className={choice}>{content}</button>;
  };
  return <Sheet label="Adaugă" onClose={close}>
    <CloseX onClose={close} />
    <SheetHead title="Adaugă" sub={!all && firm ? <span className="flex items-center gap-2 font-normal text-muted">
      <FirmMark co={firm.key} logo={firm.logo} letters={markOf(firm.name)} pal={pal(firm.palette)} className="size-6 text-xs" />
      {firm.name}
    </span> : null} />
    {all && <Select aria-label="Firmă" value={co ?? ""} onChange={e => setPicked(e.target.value)} disabled={upload.busy}>
      <option value="" disabled>Alege firma</option>
      {view.companies.map(c => <option key={c.key} value={c.key}>
        {choiceName(c, view.companies)}
      </option>)}
    </Select>}
    <div className="mt-4 grid min-w-0 gap-3">
      {upload.input}
      <button type="button" className={`${buttonStyle} ${buttonTone.primary} w-full`} disabled={!co || upload.busy}
        aria-busy={upload.busy} onClick={() => co && (all ? upload.pickFor(co) : upload.pick())}>
        <I n="camera" />{upload.busy ? "Se încarcă…" : UPLOAD_LABEL}
      </button>
      <div className={`${surfaceStyle} divide-y divide-line`}>
        {link({ new: "1" }, "invoice", "Factură nouă")}
        {co ? <StornoPick key={co} co={co} today={view.today} onGo={close} />
          : <button type="button" className={choice} disabled><I n="arrow-counter-clockwise" />Factură de stornare</button>}
        {links && link({ tab: "setari", sec: "acces" }, "link-simple", "Linkuri pentru bonuri (Bondrop)", "h-links")}
      </div>
      <div className={`${surfaceStyle} divide-y divide-line`}>
        {link({ p: NEW_PARTNER }, "user", "Partener nou")}
        {link({ tab: "produse", prod: NEW_PRODUCT }, "package", "Produs sau serviciu")}
      </div>
    </div>
  </Sheet>;
}

/** Storno: the issued invoices the engine would reverse (`can_storno`), newest first; each opens its sheet, where the storno is. */
function StornoPick({ co, today, onGo }: { co: Co; today: string; onGo: () => void }) {
  const [open, setOpen] = useState(false);
  const read = useCallback((cursor: string, signal?: AbortSignal) => getBrowse(co, "vanzari", { f: "storno", cursor }, signal), [co]);
  const page = usePage(read);
  const empty = !page.loading && !page.error && !page.total;
  return (
    <>
      <button type="button" className={`${choice} aria-disabled:hover:bg-transparent`} aria-disabled={empty} aria-expanded={open && !empty} aria-controls="nou-storno"
        aria-label="Factură de stornare"
        aria-describedby={empty ? "nou-storno-none" : undefined} onClick={() => { if (!empty) setOpen(!open); }}>
        <I n="arrow-counter-clockwise" />
        <span>Factură de stornare
          {empty && <small id="nou-storno-none" className="block text-[13px] font-normal">Nicio factură de stornat.</small>}
        </span>
        {!empty && <span className="ml-auto text-muted"><I n={open ? "caret-down" : "caret-right"} /></span>}
      </button>
      <div id="nou-storno" className={`${surfaceStyle} overflow-hidden`} role="group" aria-label="Alege factura de stornat" hidden={!open || empty}>
        {page.loading || page.error ? <PageNav page={page} /> : null}
        {page.data.filter((r): r is Issued => !("kind" in r)).slice(0, 6).map((r) => (
          <Row key={r.id} icon="invoice" title={r.client}
            sub={`nr. ${r.number}, ${dm(r.issue_date, today)}${r.storno?.remaining ? ", rest de stornat" : ""}`}
            val={`${lei(r.storno?.total ?? r.total)} ${curOf(r.currency)}`} to={{ co, iss: r.id }} onGo={onGo} />
        ))}
        {page.total > 6 ? <Row icon="invoice" title="Toate facturile emise" to={{ co, tab: "vanzari" }} onGo={onGo} /> : null}
      </div>
    </>
  );
}

const MORE: [Tab, string, string][] = [
  ["vanzari", "invoice", "Vânzări"], ["plati", "currency-circle-dollar", "Fișiere de plăți"], ["parteneri", "user", "Parteneri"],
  ["produse", "package", "Produse"],   ["rapoarte", "clipboard-text", "Rapoarte"], ["automatizari", "sparkle", "Automatizări"],
];
/** The sections the phone's tab bar leaves to Mai mult (Setări has the gear beside it in the top bar). */
export const MORE_TABS: readonly Tab[] = ["mai-mult", ...MORE.map(([k]) => k)];

/** The phone's Mai mult: the sections without a slot in the tab bar. */
export function MaiMult() {
  return (
    <div>
      <Title>Mai mult</Title>
      <nav className={`card ${surfaceStyle} mt-5 p-0`} aria-label="Mai mult">
        {MORE.map(([k, icon, label]) => <Row key={k} icon={icon} title={label} to={{ tab: k }} />)}
      </nav>
    </div>
  );
}

/** Why a mailed document waits for an answer, in one sentence. */
export function questionLine(m: MailQuestion): string {
  return {
    "upload-firm": "Alege firma pentru document",
    "no-firm": "Pe document nu apare nicio firmă.",
    "two-firms": "Pe document apar mai multe firme.",
    "other-firm": "Pe document apare altă firmă decât cea din regula pentru acest expeditor.",
    "buyer-unclear": "Nu e clar cine a cumpărat.",
    total: "Verifică suma totală de pe document.",
    "outside-scope": "Firma de pe document nu e inclusă în această căsuță de e-mail. Pentru facturi, adaugă firma în setările căsuței. Extrasele și ordinele de plată se încarcă manual.",
    "op-sender": "Ordinul de plată vine de la o adresă care nu e salvată la Contabil. Importă-l doar dacă îl recunoști.",
  }[m.reason];
}

/** The report and sheet share the choices but each keeps its own selected total and sender preference. */
export function MailAnswer({ m }: { m: MailQuestion }) {
  const state = useCompany();
  const { busy } = useApp();
  const allowed = useCan("member"), integrations = useCan("manage_integrations");
  const [total, setTotal] = useState<number | null>(m.totals.length > 1 ? null : 0);
  const replace = m.reason === "other-firm";
  const [checked, setChecked] = useState(!replace);
  const remember = !!m.rule_address && checked;
  const id = `qa${useId().replace(/:/g, "")}`; // one per instance: Rapoarte and its sheet show the same question
  const pick = m.totals.length > 1 && total === null;
  if (!allowed) return null;
  return (
    <div className="min-w-0 space-y-4">
      {m.reason === "outside-scope" && integrations &&
        <L to={{ co: state.co, tab: "setari", sec: "integrari" }} at="k-mail" className="btn g">Verifică setările de e-mail</L>}
      {m.totals.length > 1 ? (
        <fieldset className="m-0 min-w-0 border-0 p-0" disabled={busy}>
          <legend className={legendStyle}>Suma totală</legend>
          {m.totals.map((t, i) => (
            <Label key={i} className="cursor-pointer">
              <Input type="radio" name={`${id}-total`} checked={total === i} onChange={() => setTotal(i)} />
              {lei(t.amount)} {curOf(t.currency)}
            </Label>
          ))}
          {pick ? <p className={noteLeftStyle} id={`${id}-pick`}>Alege mai întâi suma totală.</p> : null}
        </fieldset>
      ) : null}
      {m.rule_address && <div className={m.totals.length > 1 ? "pt-3" : undefined}>
        <Label className="cursor-pointer" htmlFor={`${id}-remember`}>
          <Input id={`${id}-remember`} type="checkbox" disabled={busy} checked={remember} aria-describedby={`${id}-effect`}
            onChange={(e) => setChecked(e.target.checked)} />
          {replace ? "Înlocuiește regula pentru expeditor" : "Salvează regula pentru expeditor"}
        </Label>
        <p id={`${id}-effect`} className={noteLeftStyle}>{remember
          ? "Alegerea se poate aplica și altor documente de la aceeași adresă." : "Alegerea se aplică doar acestui document."}</p>
      </div>}
      <MailActions m={m} total={total} remember={remember} missingTotal={pick ? `${id}-pick` : undefined} />
    </div>
  );
}

function MailActions({ m, total, remember, missingTotal }: {
  m: MailQuestion; total: number | null; remember: boolean; missingTotal?: string;
}) {
  const state = useCompany();
  const extra = { ...(m.totals.length > 1 && total !== null ? { total: String(total) } : {}), ...(remember ? { remember: "1" } : {}) };
  const firms = state.companies.filter((c) => m.companies.includes(c.key));
  const op = m.reason === "op-sender", upload = m.reason === "upload-firm";
  const skip = remember ? { text: `Ignori și facturile viitoare de la ${m.rule_address} pentru toate firmele, în toate căsuțele de e-mail? Ca să excluzi doar acest document, debifează regula.`,
    yes: "Ignoră facturile viitoare", danger: true } : { text: op ? "Renunți la importul acestui ordin de plată?" : "Excluzi acest document din dosarul contabilului?",
    yes: op ? "Nu importa ordinul" : "Exclude documentul", danger: true };
  return (
    <Actions>
      {firms.map((c) => {
        const name = choiceName(c, state.companies);
        return <Act key={c.key} action={upload ? "upload-assign" : "mail-answer"} body={{ key: m.key, who: c.key, ...(upload ? {} : extra) }}
          label={op ? `Importă pentru ${name}` : `Adaugă la ${name}`} cls={firms.length === 1 ? "btn" : "btn g"}
          confirm={op ? { text: `Imporți ordinul de plată pentru ${name}? Plata se confirmă prin extras.`, yes: "Importă ordinul" } : undefined}
          off={!!missingTotal} describedBy={missingTotal} />;
      })}
      {!upload && <Act action="mail-answer" body={{ key: m.key, who: "none", ...(remember ? { remember: "1" } : {}) }}
        label={op ? "Nu importa" : "Nu este factură"} cls="btn g" confirm={skip} />}
    </Actions>
  );
}

export function Setari() {
  const { route, hash } = useApp();
  const firms = useCan("manage_firms"), integrations = useCan("manage_integrations"), usersAllowed = useCan("manage_users");
  if (isBankReturn(route, hash)) return <BankReturn />;
  if (route.sec === "mod" && firms) return <Mod />;
  if (route.sec === "utilizatori" && usersAllowed) return <Users />;
  if (route.sec === "contabil") return <Contabil />;
  if (route.sec === "facturare") return <Facturare />;
  if (route.sec === "firme" && firms) return <Firme key={route.co} />;
  if (route.sec === "integrari" && integrations) return <Integrari />;
  if (route.sec === "acces") return <Acces key={route.co} />;
  return (
    <div className={settingsPageStyle}>
      <Title>Setări</Title>
      <div className="grid items-start gap-x-6 min-[1100px]:grid-cols-2">
        <ConfigCard />
        <SystemCard />
      </div>
    </div>
  );
}
