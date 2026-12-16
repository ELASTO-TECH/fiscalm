"use client";
// Caută: bounded API matches for the company on screen or all companies; sections stay local.
import { Button, noteStyle } from "./Controls";
import { createContext, useContext, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { cap, curOf, dm, docAmount, docName, lei, nOf, phrase } from "@/lib/format";
import { getSearch } from "@/lib/api";
import { accessTitle, href, NO_SHEET, type Route } from "@/lib/nav";
import { parts, type Capabilities, type SearchResults, type View } from "@/lib/types";
import { IdentityContext, useApp } from "./context";
import { fold } from "./derive";
import { choiceName } from "./FirmScope";
import { partnerName, roles } from "./Partners";
import { CloseButton, Sheet, useSheetButton } from "./Sheets";
import { EMPTY, I, targetOf, typing } from "./ui";

export type Hit = { key: string; title: string; sub: string; to: Partial<Route>; at?: string };
export type Group = { title: string; hits: Hit[] };
type LastHit = { query: string; key: string };

const sections = (overview: boolean): [title: string, to: Partial<Route>, sub: string, need?: keyof Capabilities, aliases?: string, at?: string][] => [
  ["Acasă", { tab: "home" }, ""], ["Sarcini", { tab: "sarcini" }, ""], ["Vânzări", { tab: "vanzari" }, ""],
  ["Cheltuieli", { tab: "cheltuieli" }, ""], ["Bonuri și chitanțe", { tab: "cheltuieli", side: "bonuri" }, "Cheltuieli"],
  ["Fișiere de plăți", { tab: "plati" }, ""], ["Tranzacții", { tab: "tranzactii" }, ""], ["Parteneri", { tab: "parteneri" }, ""],
  ["Produse", { tab: "produse" }, "", "read", "servicii catalog"], ["Rapoarte", { tab: "rapoarte" }, "", "read", "dosar lunar"], ["Automatizări", { tab: "automatizari" }, "", "read", "reguli"], ["Setări", { tab: "setari" }, ""],
  ["Firme", { tab: "setari", sec: "firme" }, "Setări", "manage_firms"], ["Integrări", { tab: "setari", sec: "integrari" }, "Setări", "manage_integrations"],
  [accessTitle(overview), { tab: "setari", sec: "acces" }, "Setări", "own_tokens", "cheie api token", overview ? undefined : "h-tokens"],
  ["Bondrop", { tab: "setari", sec: "acces" }, "Setări", "manage_tokens", "linkuri bonuri", "h-links"],
  ["Facturare", { tab: "setari", sec: "facturare" }, "Setări", "read", "serii de facturi serie număr datele firmei siglă TVA"],
  ["Contabil", { tab: "setari", sec: "contabil" }, "Setări"],
  ["Live sau Sandbox", { tab: "setari", sec: "mod" }, "Setări", "manage_firms", "mod"],
  ["Cont", { tab: "setari", sec: "cont" }, "Setări", "read", "autentificare parolă passkey chei de acces coduri de recuperare sesiuni"],
  ["Utilizatori", { tab: "setari", sec: "utilizatori" }, "Setări", "manage_users", "roluri"],
];
const wordsOf = (query: string) => fold(query.trim()).replace(/\bro\s*(?=\d)/g, "").split(/\s+/).filter(Boolean);

/** Bank and history links name an actual firm, even from Toate firmele. Keep the unfiltered list to pages. */
function sectionsFor(view: View, words: string[], can: Partial<Capabilities>): Hit[] {
  const typed = words.join("").length >= 2;
  const matches = (label: string, aliases = "") => {
    const text = fold(typed ? `${label} ${aliases}` : label);
    return words.every(w => text.includes(w));
  };
  // A combined query names the settings page. A single section opens at its own heading.
  const overview = !!can.manage_tokens && (!typed || (matches(accessTitle(true)) && !matches(accessTitle(false)) && !matches("Linkuri")));
  const hits: Hit[] = sections(overview).filter(([title, , sub, need = "read", aliases]) => can[need] && matches(`${title} ${sub}`, aliases))
    .map(([title, to, sub, , , at]) => ({ key: `s${title}`, title, sub, to, at }));
  if (!typed) return hits;
  // A short prefix like "ex" must not put every firm ahead of actual document matches.
  if (can.manage_firms && view.can_manage_companies && words.join("").length >= 3) {
    for (const [section, title, aliases] of [["conn", "Bănci și conturi", "bancă cont bancar iban extrase"], ["hist", "Importă facturi", "facturi anterioare istoric smartbill xml"]]) {
      if (!words.some(w => fold(`${title} ${aliases}`).includes(w))) continue;
      for (const c of view.companies) {
        if (view.co !== "ALL" && view.co !== c.key) continue;
        if (!matches(`${title} ${aliases} ${c.name}`)) continue;
        const at = `${section}-${c.key}`;
        hits.push({ key: at, title, sub: choiceName(c, view.companies), to: { co: c.key, tab: "setari", sec: "firme" }, at });
      }
    }
  }
  if (can.manage_integrations) {
    for (const [kind, title, aliases] of [
      ["anaf", "ANAF e-Factura", "spv efactura certificat"], ["mail", "Cont de e-mail", "email gmail outlook imap"],
      ["shop", "Magazin online", "comenzi shopify woocommerce prestashop emag"], ["storage", "Arhivă Google Drive", ""],
      ["openbanking", "Enable Banking", "open banking"],
    ]) {
      if (matches(title, aliases)) hits.push({ key: kind, title, sub: "Integrări", to: { tab: "setari", sec: "integrari" }, at: `k-${kind}` });
    }
  }
  return hits;
}

/** Format bounded API matches with the same labels and sheet targets; sections stay local. */
export function search(view: View, query: string, can: Partial<Capabilities>, found?: SearchResults): Group[] {
  const words = wordsOf(query);
  const sections: Group = { title: "Secțiuni", hits: sectionsFor(view, words, can) };
  if (!found || words.join("").length < 2) return sections.hits.length ? [sections] : [];
  const tag = (co: string) => parts(view).length > 1 ? view.companies.find((c) => c.key === co)?.name ?? co : "";
  const money = (a: string, c: string | null) => `${lei(a)} ${curOf(c)}`;
  const groups: Group[] = [sections, {
    title: "Parteneri", hits: found.partners.map((p) => ({ key: `p${p.id}`, title: partnerName(p),
      sub: phrase(roles(p), p.cui && p.name ? `CUI ${p.cui}` : "", tag(p.company)), to: { p: p.id } })),
  }, {
    title: "Facturi emise", hits: found.issued.map((r) => ({ key: `e${r.id}`, title: r.client,
      sub: phrase(`nr. ${r.number}`, money(r.total, r.currency), dm(r.issue_date, view.today), tag(r.company)), to: { iss: r.id } })),
  }, {
    title: "Facturi primite", hits: found.invoices.map((r) => ({ key: `i${r.id}`, title: r.supplier,
      sub: phrase(`nr. ${r.number}`, money(r.total, r.currency), dm(r.issue_date, view.today), tag(r.company)), to: { inv: r.id } })),
  }, {
    title: "Bonuri și chitanțe", hits: found.documents.map((d) => ({ key: `d${d.id}`, title: docName(d, view.today),
      sub: phrase(docAmount(d), dm(d.date, view.today), tag(d.company)), to: { doc: d.id } })),
  }];
  return groups.filter((g) => g.hits.length);
}

/** "⌘K" on a Mac, "Ctrl K" elsewhere. */
const shortcut = () => (typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘K" : "Ctrl K");

const SearchContext = createContext<{
  open: boolean; setOpen: (open: boolean) => void; button: RefObject<HTMLButtonElement | null>;
} | null>(null);

/** Phone and desktop replace the trigger. Keep the dialog, query and keyboard selection across that change. */
export function SearchScope({ children }: { children: ReactNode }) {
  const { route } = useApp();
  const page = href({ ...route, ...NO_SHEET });
  const [open, setOpen] = useState(false);
  const button = useSheetButton(open);
  const [last, setLast] = useState<LastHit & { page: string }>();
  if (last && last.page !== page) setLast(undefined);
  const close = (selection?: LastHit) => {
    setLast(selection && { ...selection, page });
    setOpen(false);
  };
  return <SearchContext.Provider value={{ open, setOpen, button }}>
    {children}
    {open && createPortal(<Finder key={route.co} last={last} onClose={close} />, document.body)}
  </SearchContext.Provider>;
}

/** The desktop shortcut only applies outside other dialogs and text fields. */
export function SearchButton({ className, keys = false, children }: { className: string; keys?: boolean; children: ReactNode }) {
  const { open, setOpen, button } = useContext(SearchContext)!;
  useEffect(() => {
    if (!keys) return;
    const f = (e: globalThis.KeyboardEvent) => {
      if (e.key.toLowerCase() !== "k" || !(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey) return;
      if (e.isComposing || e.keyCode === 229 || typing(e.target) || document.querySelector('[role="dialog"]')) return;
      e.preventDefault();
      setOpen(true);
    };
    document.addEventListener("keydown", f);
    return () => document.removeEventListener("keydown", f);
  }, [keys, setOpen]);
  return (
    <button ref={button} type="button" className={className} aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(true)}
      aria-keyshortcuts={keys ? "Meta+K Control+K" : undefined}>
      {children}
      {keys ? <kbd aria-hidden="true">{shortcut()}</kbd> : null}
    </button>
  );
}

/** The dialog: a combobox and its grouped listbox. Arrows move through the results, Enter opens one, Escape closes. */
function Finder({ last, onClose }: { last?: LastHit; onClose: (selection?: LastHit) => void }) {
  const { view, route, go } = useApp();
  const identity = useContext(IdentityContext);
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState(last?.query ?? "");
  const [selected, setSelected] = useState(last?.key);
  useEffect(() => { if (last) input.current?.select(); }, [last]);
  const [result, setResult] = useState<{ view: View; query: string; data?: SearchResults; error?: boolean } | null>(null);
  const [retry, setRetry] = useState(0);
  const ready = wordsOf(query).join("").length >= 2;
  const current = result?.view === view && result.query === query ? result : null;
  const loading = ready && !current;
  const restoring = query === last?.query;
  useEffect(() => {
    if (!ready) return;
    let current = true;
    const controller = new AbortController();
    const timer = setTimeout(() => getSearch(view.co, query, controller.signal).then(
      (data) => current && setResult({ view, query, data }),
      () => current && setResult({ view, query, error: true }),
    ), restoring ? 0 : 200);
    return () => { current = false; clearTimeout(timer); controller.abort(); };
  }, [view, query, ready, retry, restoring]);
  // A local section must not take Enter while the selected document is still loading.
  const groups = useMemo(() => restoring && loading ? [] : search(view, query, identity?.identity.me.can ?? {}, current?.data),
    [restoring, loading, view, query, identity, current?.data]);
  const hits = useMemo(() => groups.flatMap((g) => g.hits), [groups]);
  const active = hits.length ? Math.max(0, hits.findIndex((h) => h.key === selected)) : -1;
  const opt = (i: number) => `${id}-o${i}`;
  useEffect(() => {
    if (active >= 0) document.getElementById(opt(active))?.scrollIntoView?.({ block: "nearest" });
  });
  const open = (h: Hit) => {
    onClose(h.to.tab ? undefined : { query, key: h.key });
    go(targetOf(route, h.to), { focus: true, at: h.at });
  };
  const key = (e: KeyboardEvent) => {
    // An Enter or an arrow that an input method (IME) is still composing belongs to it, not to the list.
    if (!hits.length || e.nativeEvent.isComposing || e.keyCode === 229) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setSelected(hits[(active + (e.key === "ArrowDown" ? 1 : hits.length - 1)) % hits.length].key);
    } else if (e.key === "Enter") {
      e.preventDefault();
      open(hits[active]);
    }
  };
  const click = (e: MouseEvent, h: Hit) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    open(h);
  };
  const dismiss = () => onClose();
  let n = 0;
  return (
    <Sheet label="Caută" cls="find" onClose={dismiss}>
      <div className="mb-4 flex items-center gap-2">
        <label className="m-0 flex min-h-12 min-w-0 flex-1 items-center gap-2 rounded-control border border-solid border-line bg-canvas px-3 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-focus [&>svg]:size-[18px] [&>svg]:text-muted">
          <I n="magnifying-glass" />
          <input ref={input} className="min-h-11 w-full min-w-0 flex-1 border-0 bg-transparent p-0 font-[inherit] text-base text-ink outline-none placeholder:text-muted" data-autofocus role="combobox" aria-label="Caută" aria-expanded={hits.length > 0} aria-controls={`${id}-list`}
            aria-autocomplete="list" aria-activedescendant={active >= 0 ? opt(active) : undefined} value={query}
            onChange={(e) => {
              setResult(null);
              setQuery(e.target.value);
              setSelected(undefined);
            }}
            onKeyDown={key} placeholder="Parteneri, facturi, sume, setări…" autoComplete="off" spellCheck={false} enterKeyHint="go" />
        </label>
        <CloseButton onClose={dismiss} />
      </div>
      <div className="[&_ul]:m-0 [&_ul]:list-none [&_ul]:p-0 [&_.fh]:px-3 [&_.fh]:pt-4 [&_.fh]:pb-2 [&_.fh]:text-xs [&_.fh]:font-medium [&_.fh]:text-muted" id={`${id}-list`} role="listbox" aria-label="Rezultate">
        {groups.map((g, gi) => (
          <ul key={g.title} role="group" aria-labelledby={`${id}-g${gi}`}>
            <li role="presentation" id={`${id}-g${gi}`} className="fh">{g.title}</li>
            {g.hits.map((h) => {
              const i = n++;
              return (
                <li key={h.key} role="presentation">
                  <a className="flex min-h-14 flex-col justify-center gap-1 rounded-control px-3 py-2 text-ink no-underline hover:bg-inset aria-selected:bg-selected [&_b]:text-sm [&_b]:font-medium [&_small]:text-xs [&_small]:text-muted [&_small]:break-words" role="option" id={opt(i)} aria-selected={i === active} tabIndex={-1} href={href(targetOf(route, h.to), h.at)}
                    aria-label={h.sub ? `${h.title}, ${h.sub}` : undefined}
                    onClick={(e) => click(e, h)} onMouseMove={() => i !== active && setSelected(h.key)}>
                    <b>{h.title}</b>
                    {h.sub ? <small>{h.sub}</small> : null}
                  </a>
                </li>
              );
            })}
          </ul>
        ))}
      </div>
      {/* What a query found, announced as it changes: the count only to screen readers (the list shows it), "nothing" to all. */}
      <p role="status" className={hits.length && !loading && !current?.error ? "vh sr-only" : noteStyle}>
        {loading ? "Se încarcă…" : current?.error ? "Datele nu au putut fi încărcate. Încearcă din nou." : !query.trim() ? "" : hits.length ? cap(nOf(hits.length, "un rezultat", "rezultate")) : EMPTY}
      </p>
      {current?.error ? <Button type="button" className="btn g" onClick={() => { input.current?.focus(); setResult(null); setRetry((n) => n + 1); }}>Reîncearcă</Button> : null}
    </Sheet>
  );
}
