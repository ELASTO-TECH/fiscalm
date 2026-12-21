"use client";
// Choosing received invoices to pay in Cheltuieli › De plătit and Restante: a box on each invoice the engine lets the person
// act on, and one bar with what was chosen and what can be done with it.
import { useCallback, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { nOf, cap } from "@/lib/format";
import { parts, type Invoice, type State } from "@/lib/types";
import { allowedInShadow } from "@/lib/api";
import { buttonStyle, iconButtonStyle, Input, rowRef } from "./Controls";
import { I } from "./ui";
import { useApp, useCan } from "./context";
import { AddToFile, useCanFile } from "./AddToFile";
import { MarkPaid, markPaidLabel } from "./MarkPaid";
import { totalOf } from "./PaymentSelection";

const key = (r: Invoice) => `${r.company}:${r.id}`;

/** The state of an invoice's own company in what the route shows (one firm, or all of them). */
export function useStateOf(): (r: Invoice) => State | undefined {
  const { view } = useApp();
  return useCallback((r: Invoice) => parts(view).find((x) => x.co === r.company), [view]);
}

/** Putting an invoice in a payment file follows the shared mode policy for its actions. */
const filesIn = (s: State | undefined) => !!s && (s.live || allowedInShadow("payment_file_add"));

/** Whether a person can choose it: open, and the engine lets them mark it paid or put it in a file. In a file already,
 * held or marked, it can't be chosen and its row says where it is. */
export const pickable = (r: Invoice, s: State | undefined) => r.status === "open" && (r.can_mark_paid || (filesIn(s) && r.can_approve));

/** The chosen invoices of one list (`place`: the firm and filter shown), by company and id, kept across
 * its pages. Another place starts with nothing chosen, for good: coming back does not bring an old choice back. `rows`:
 * the invoices the list just read; a chosen one is taken as read now, and dropped once the engine no longer lets this
 * person choose it (put in the file, held, marked meanwhile). The engine re-checks every POST. */
export function usePicked(place: string, rows: Invoice[]) {
  const [state, setState] = useState<{ place: string; picked: Map<string, Invoice> }>({ place, picked: new Map() });
  if (state.place !== place) setState({ place, picked: new Map() });
  const picked = state.place === place ? state.picked : new Map<string, Invoice>();
  const toggle = useCallback((r: Invoice, on: boolean) => setState((x) => {
    const next = new Map(x.place === place ? x.picked : []);
    if (on) next.set(key(r), r); else next.delete(key(r));
    return { place, picked: next };
  }), [place]);
  const clear = useCallback(() => setState({ place, picked: new Map() }), [place]);
  const stateOf = useStateOf(), write = useCan("member");
  const fresh = new Map(rows.map((r) => [key(r), r]));
  const list = [...picked.keys()].map((k) => fresh.get(k) ?? picked.get(k)!).filter((r) => write && pickable(r, stateOf(r)));
  // Keep the latest row even when a search or a page turn hides it. A dropped choice must not return.
  const selected = new Map(list.map(r => [key(r), r]));
  if (picked.size !== selected.size || list.some(r => picked.get(key(r)) !== r)) setState({ place, picked: selected });
  return { has: (r: Invoice) => selected.has(key(r)), selected, toggle, clear, place, list };
}
export type Picked = ReturnType<typeof usePicked>;

/** One invoice's row with its box. `whole`: the row is not a link (inside a sheet), so all of it toggles the box;
 * otherwise the row still opens the invoice. */
export function PickRow({ r, sel, whole = false, children }: { r: Invoice; sel: Picked; whole?: boolean; children: ReactNode }) {
  const { busy } = useApp();
  const write = useCan("member"), s = useStateOf()(r);
  const can = write && pickable(r, s);
  const on = can && sel.has(r);
  const box = <Input type="checkbox" className="size-5! disabled:opacity-40" checked={on} disabled={!can || busy}
    aria-label={`Alege ${r.supplier}, nr. ${r.number}`} onChange={({ currentTarget }) => {
      sel.toggle(r, currentTarget.checked);
      // The new bar changes scroll margins. Keep this box visible when it appears.
      if (!whole && currentTarget.checked) requestAnimationFrame(() => currentTarget.scrollIntoView({ block: "nearest" }));
    }} />;
  const boxCell = "grid min-h-11 w-11 shrink-0 place-items-center self-stretch sm:pl-3";
  const row = <div className="min-w-0 flex-1 [&>.row]:pl-0 sm:[&>.row]:pl-2 max-[480px]:[&_.ic]:hidden">{children}</div>;
  const cls = `flex min-w-0 items-center ${on ? "bg-selected" : ""}`;
  return whole
    ? <label ref={rowRef} className={`${cls} m-0 cursor-pointer has-disabled:cursor-default`}><span className={boxCell}>{box}</span>{row}</label>
    : <div ref={rowRef} className={cls}><label className={`${boxCell} cursor-pointer has-disabled:cursor-default`}>{box}</label>{row}</div>;
}

/** The chosen invoices' bar: ink on the page, so its controls draw their focus ring in the page's colour. */
export const barStyle = "[&_:focus-visible]:outline-canvas! fixed inset-x-2 bottom-[calc(var(--tabbar)+env(safe-area-inset-bottom)+12px)] z-[6] flex flex-wrap items-center gap-x-2 rounded-panel bg-ink px-2 pb-2 text-canvas shadow-pop sm:flex-nowrap sm:py-2 min-[1100px]:bottom-6 min-[1100px]:left-[calc(var(--sp,0px)+24px)] min-[1100px]:right-6 min-[1100px]:mx-auto min-[1100px]:max-w-[720px]";
const barButton = `${buttonStyle} min-w-0 flex-auto! border-transparent px-2! sm:px-4!`;

/** Tabbing back to search or the filters can leave half the control behind the bar, or above the window.
 * Check after the browser scrolls on focus. Leave the bar itself and any open sheet alone. */
function keepFocusClear(bar: HTMLElement) {
  const page = bar.closest("main");
  let frame = 0;
  const reveal = () => {
    const field = document.activeElement;
    if (!(field instanceof HTMLElement) || !page?.contains(field) || bar.contains(field)) return;
    if (field.tabIndex < 0 || !field.matches(":focus-visible")) return;
    const rect = field.getBoundingClientRect(), edge = bar.getBoundingClientRect().top - 8;
    if (!rect.height) return;
    if (rect.top < 8) window.scrollBy(0, rect.top - 8);
    else if (rect.bottom > edge) {
      const down = Math.min(rect.bottom - edge, rect.top - 8);
      if (down > 0) window.scrollBy(0, down);
    }
  };
  const focus = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(reveal); };
  page?.addEventListener("focusin", focus);
  return () => { page?.removeEventListener("focusin", focus); cancelAnimationFrame(frame); };
}

type Review = { action: "file" | "mark"; invoices: Invoice[]; left?: Invoice[] };

/** Recheck the amounts and choices a person saw. The engine still checks the write, including invoices off this page. */
function changed(review: Review, sel: Picked): boolean {
  return review.invoices.some(r => {
    const now = sel.selected.get(key(r));
    if (!now || now.left !== r.left || now.currency !== r.currency) return true;
    if (review.action === "mark") return !now.can_mark_paid;
    return !now.can_approve || now.accounts.length !== r.accounts.length || now.accounts.some((a, i) =>
      a.index !== r.accounts[i].index || a.bank !== r.accounts[i].bank || a.ending !== r.accounts[i].ending);
  });
}

/** The bar over the list while something is chosen: how many and how much, Marchează ca plătită (the
 * "Cum ai plătit?" sheet, when the engine lets each of them be marked) and Pune în fișier (the file chooser, for the
 * invoices the engine lets in a file; it names the others' reasons when it answers). */
export function PickedBar({ sel, table }: { sel: Picked; table: RefObject<HTMLDivElement | null> }) {
  const { busy } = useApp();
  const stateOf = useStateOf();
  const [review, setReview] = useState<Review | null>(null);
  const first = review?.invoices[0] ?? sel.list[0];
  const s = first ? stateOf(first) : undefined;
  const files = useCanFile(s);
  const done = (sent: boolean) => { setReview(null); if (sent) sel.clear(); };
  const list = sel.list;
  const totalText = totalOf(list);
  const mark = list.length > 0 && list.every((r) => r.can_mark_paid);
  const approve = list.filter((r) => r.can_approve);
  const bar = useRef<HTMLDivElement>(null);
  const amounts = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const el = bar.current, panel = table.current, totals = amounts.current;
    if (!el || !panel || !totals) return;
    // At the height limit, a refreshed total can wrap without resizing either box.
    // Allow the desktop inset (24px) and an 8px gap. The phone nav has its own scroll padding.
    const measure = () => {
      panel.style.setProperty("--pick-gap", `${el.offsetHeight + 32}px`);
      // WebKit needs a tab stop to scroll the totals by keyboard. Skip it when they fit.
      if (totals.scrollHeight > totals.clientHeight) totals.tabIndex = 0;
      else totals.removeAttribute("tabindex");
    };
    measure();
    const stop = keepFocusClear(el);
    const watch = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    watch?.observe(el);
    watch?.observe(totals);
    return () => { stop(); watch?.disconnect(); panel.style.removeProperty("--pick-gap"); };
  }, [table, list.length, totalText]);
  const onCancel = () => {
    // The search or page may hide every checked box.
    const target = table.current?.querySelector<HTMLInputElement>("input:checked:enabled") ?? table.current;
    sel.clear();
    target?.focus();
  };
  return <>
    {list.length ? <div ref={bar} className={barStyle} role="region" aria-label="Facturi alese">
      <p className="m-0 flex min-w-0 flex-1 flex-wrap items-baseline justify-between gap-x-2 py-1 pl-2 sm:block" aria-live="polite">
        <b className="font-medium">{cap(nOf(list.length, "o factură", "facturi"))}</b>{" "}
        <small ref={amounts} role="group" aria-label="Totaluri"
          className="block max-h-[25dvh] overflow-auto text-[13px] font-semibold wrap-anywhere tabular-nums min-[360px]:text-sm">{totalText}</small>
      </p>
      <button type="button" className={`${iconButtonStyle} border-transparent hover:bg-canvas/12`} aria-label="Renunță" disabled={busy} onClick={onCancel}><I n="x" /></button>
      <div className="flex basis-full gap-2 sm:basis-auto">
        <button type="button" className={`${barButton} bg-canvas/12 text-canvas hover:bg-canvas/20`} aria-haspopup="dialog"
          disabled={busy || !mark} onClick={() => setReview({ action: "mark", invoices: list })}>{markPaidLabel(list.length)}</button>
        {files ? <button type="button" className={`${barButton} bg-canvas text-ink hover:bg-canvas/90`} aria-haspopup="dialog" disabled={busy || !approve.length}
          onClick={() => setReview({ action: "file", invoices: approve, left: list.filter((r) => !r.can_approve) })}>Pune în fișier</button> : null}
      </div>
    </div> : null}
    {review?.action === "mark" ? <MarkPaid invoices={review.invoices} stale={changed(review, sel)} onDone={r => done(!!r)} /> : null}
    {review?.action === "file" && s ? <AddToFile s={s} invoices={review.invoices} left={review.left} stale={changed(review, sel)} onDone={done} /> : null}
  </>;
}
