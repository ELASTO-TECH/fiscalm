"use client";
import { Button, Select, buttonStyle, buttonTone, rowStyle, surfaceStyle, Input, Label, Actions, settingsPageStyle, noteLeftStyle, legendStyle } from "./Controls";
import { Mod } from "./Mode";
// The quieter tabs: Sarcini, Setări and the phone's Mai mult (its link is in the top bar); the answers to a mailed document in doubt;
// the Adaugă menu.
import { useCallback, useId, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { curOf, dm, lei } from "@/lib/format";
import { NEW_PARTNER, NEW_PRODUCT, type Route, type Tab } from "@/lib/nav";
import { pal } from "@/lib/palette";
import { FirmMark, markOf } from "./CompanyLogo";
import { getBrowse } from "@/lib/api";
import { isAll, type Co, type Issued, type MailQuestion } from "@/lib/types";
import { useApp, useCan, useCompany } from "./context";
import { Acces } from "./Access";
import { Users } from "./Users";
import { Firme } from "./Companies";
import { Facturare } from "./InvoiceSeries";
export { Tasks as Sarcini } from "./Tasks";
import { Contabil } from "./Accountant";
import { ConfigCard, Integrari, SystemCard } from "./Settings";
import { CloseX, Sheet, SheetHead } from "./Sheets";
import { PageNav, usePage } from "./Paging";
import { Act, I, L, Row, Spinner, Title } from "./ui";
import { UPLOAD_LABEL, useExpenseUpload } from "./ExpenseUpload";

/** Opens Factură nouă over the current page, for a partner when given; disabled under Toate firmele, where it isn't clear
 * which company issues it. */
export function NewInvoice({ className, onGo, partner = "", children }: {
  className: string; onGo?: () => void; partner?: string; children: ReactNode;
}) {
  const { view } = useApp();
  const allowed = useCan("member");
  if (!allowed) return null;
  return isAll(view) ? <Button type="button" className={className} variant="secondary" disabled>{children}</Button>
    : <L to={{ new: "1", for: partner }} className={className} onGo={onGo}>{children}</L>;
}

/** Choose the company here when working across firms. Opening or dismissing the menu never changes the page. */
export function NewMenu({ className, children }: { className: string; children: ReactNode }) {
  const { view } = useApp();
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  // The chosen files belong to the menu, so closing the sheet cannot cancel the remaining batches.
  const upload = useExpenseUpload(close);
  if (!upload) return null;
  return <>
    <button type="button" className={className} aria-label={upload.busy ? "Se încarcă documentele…" : "Adaugă"}
      aria-haspopup="dialog" aria-expanded={open} aria-disabled={upload.busy} aria-busy={upload.busy} onClick={() => !upload.busy && setOpen(true)}>
      {upload.busy ? <Spinner /> : children}
    </button>
    {open && createPortal(<NewChoices key={view.co} close={close} upload={upload} />, document.body)}
  </>;
}

const choice = `${rowStyle} w-full cursor-pointer rounded-field border-0 bg-transparent text-left font-medium text-ink hover:bg-inset focus-visible:-outline-offset-2 disabled:cursor-default disabled:text-muted disabled:hover:bg-transparent aria-disabled:cursor-default aria-disabled:text-muted [&>svg]:size-5 [&>svg]:shrink-0`;

function NewChoices({ close, upload }: { close: () => void; upload: NonNullable<ReturnType<typeof useExpenseUpload>> }) {
  const { view } = useApp();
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
        {view.companies.some(other => other.key !== c.key && other.name === c.name) ? `${c.name} (${c.key})` : c.name}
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
        {link({ tab: "setari", sec: "acces" }, "link-simple", "Linkuri pentru bonuri (Bondrop)", "h-links")}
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
          <Row key={r.id} icon="invoice" title={r.client} sub={`nr. ${r.number}, ${dm(r.issue_date, today)}`}
            val={`${lei(r.total)} ${curOf(r.currency)}`} to={{ co, iss: r.id }} onGo={onGo} />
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
    "upload-firm": "Pentru ce firmă e documentul?",
    "no-firm": "Pe document nu apare nicio firmă.",
    "two-firms": "Pe document apar mai multe firme.",
    "other-firm": "Documentul numește altă firmă decât cea aleasă pentru acest expeditor.",
    "buyer-unclear": "Nu reiese clar din document că firma este cumpărătorul.",
    total: "Suma totală nu reiese clar din document.",
    "outside-scope": "Această adresă de e-mail nu include firma de pe document. Pentru facturi, adaugă firma la această adresă în Setări › Integrări, apoi atribuie documentul. Extrasele și ordinele de plată se încarcă manual.",
    "op-sender": "Ordin de plată (OP) de la o adresă care nu este a contabilului firmei. Importă-l dacă îl recunoști. Adresa se adaugă în Setări › Contabil.",
  }[m.reason];
}

/** The answers to a mailed document in doubt: the total when several were read, whether to remember the sender, one
 * button per firm it may be for, and "Nu este factură". The engine checks each answer again (mail_invoices.answer). */
export function MailAnswer({ m }: { m: MailQuestion }) {
  const state = useCompany();
  const [total, setTotal] = useState<number | null>(m.totals.length > 1 ? null : 0);
  // The sender's next documents go the same way; not for a document outside the inbox's firms (the engine ignores it).
  const scoped = m.reason === "outside-scope" || m.reason === "upload-firm" || m.reason === "op-sender";
  const op = m.reason === "op-sender";
  const [remember, setRemember] = useState(!scoped);
  const id = `qa${useId().replace(/:/g, "")}`; // one per instance: Rapoarte and its sheet show the same question
  const firms = state.companies.filter((c) => m.companies.includes(c.key));
  const pick = m.totals.length > 1 && total === null;
  const extra = { ...(m.totals.length > 1 && total !== null ? { total: String(total) } : {}), ...(remember ? { remember: "1" } : {}) };
  return (
    <div className="min-w-0 space-y-4">
      {m.totals.length > 1 ? (
        <fieldset className="m-0 min-w-0 border-0 p-0">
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
      {scoped ? null : <Label className="cursor-pointer" htmlFor={`${id}-remember`}>
        <Input id={`${id}-remember`} type="checkbox" checked={remember}
          onChange={(e) => setRemember(e.target.checked)} />
        Salvează regula pentru expeditor
      </Label>}
      <Actions>
        {firms.map((c) => (
          <Act key={c.key} action={m.reason === "upload-firm" ? "upload-assign" : "mail-answer"} body={{ key: m.key, who: c.key, ...(m.reason === "upload-firm" ? {} : extra) }} label={op ? "Importă ordinul de plată" : `Atribuie ${c.name}`}
            cls={c.key === state.co ? "btn" : "btn g"} off={pick} describedBy={pick ? `${id}-pick` : undefined} />
        ))}
        {m.reason !== "upload-firm" && <Act action="mail-answer" body={{ key: m.key, who: "none", ...(remember ? { remember: "1" } : {}) }}
          label={op ? "Nu îl importa" : "Nu este factură"} cls="btn g" />}
      </Actions>
    </div>
  );
}

export function Setari() {
  const { route } = useApp();
  const firms = useCan("manage_firms"), integrations = useCan("manage_integrations"), usersAllowed = useCan("manage_users");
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
