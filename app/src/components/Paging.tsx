"use client";
import { Button, Input, Select, Skeleton, SkeletonRows, filterBarStyle } from "./Controls";
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { Page } from "@/lib/types";
import { cap, integer, luna } from "@/lib/format";
import { useApp } from "./context";
import { I, L } from "./ui";

/** Keep one response, discard stale reads, and reset cursors whenever the reader's filters or company change. `scope` keeps the
 * months across reads; `query` names the rows' question (firm, screen, filters, search; the scope by default): while the same
 * query and page are read again (the state changed after an action, the app came back to the front) its rows stay on screen,
 * `refreshing`, instead of blanking. Only lists whose cursors can be reused for the same query opt into `keepPage`. */
export function usePage<T>(read: (cursor: string, signal?: AbortSignal) => Promise<Page<T>>, delay = 0, scope: unknown = read, first?: Page<T>,
  query: unknown = scope, { keepPage = false } = {}) {
  const key = keepPage ? query : read;
  const [position, setPosition] = useState({ key, cursors: [""] });
  const [attempt, setAttempt] = useState(0);
  const [stored, setStored] = useState<{ read: typeof read; cursor: string; result: Page<T> | null; error: boolean; attempt: number; scope: unknown; query: unknown; months: string[] }>();
  const cursors = position.key === key ? position.cursors : [""];
  if (position.key !== key) setPosition({ key, cursors });
  const index = cursors.length - 1, cursor = cursors[index];
  useEffect(() => {
    if (!cursor && first) return;
    let current = true;
    const controller = new AbortController();
    const load = () => { void read(cursor, controller.signal).then((result) => {
      if (current) setStored({ read, cursor, result, error: false, attempt, scope, query, months: result.months ?? [] });
    }, () => {
      if (current) setStored((old) => ({ read, cursor, result: old?.read === read ? old.result : null, error: true, attempt, scope, query, months: old && old.scope === scope ? old.months : [] }));
    }); };
    const timer = delay ? setTimeout(load, delay) : null;
    if (!delay) load();
    return () => { current = false; if (timer) clearTimeout(timer); controller.abort(); };
  }, [read, cursor, attempt, delay, scope, query, first]);
  const initial = !cursor ? first : undefined;
  const current = stored?.read === read && stored.cursor === cursor && stored.attempt === attempt;
  const error = !initial && current && stored.error;
  const loading = !initial && !current;
  const kept = loading && stored && stored.query === query && stored.cursor === cursor && !stored.error ? stored.result : null;
  const result = initial ?? (current && !error ? stored.result : kept);
  if (keepPage && cursor && current && result) {
    // The last row may have left the filter. Step back one page then, or start over if the cursor no longer fits.
    const start = index * 50, end = start + result.data.length;
    if (!result.data.length || (result.next_cursor ? end >= result.total : end !== result.total)) {
      setPosition({ key, cursors: !result.data.length && start === result.total ? cursors.slice(0, -1) : [""] });
    }
  }
  const total = result?.total ?? (stored?.read === read ? stored.result?.total : undefined) ?? first?.total ?? 0;
  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  useRetryWhenBack(error, retry);
  return {
    data: result?.data ?? [], refreshing: !!kept, months: stored && stored.scope === scope ? stored.months : [], total, loading, error, index,
    previous: () => !loading && cursors.length > 1 && setPosition({ key, cursors: cursors.slice(0, -1) }),
    next: () => !loading && result?.next_cursor && setPosition({ key, cursors: [...cursors, result.next_cursor] }),
    hasNext: !!result?.next_cursor, retry,
  };
}

/** One read in three states: unknown (no `data`, not `failed`), loaded (`data`) and failed (`failed`; the data an earlier read of
 * the same `key` brought stays, for the caller to mark as old). It reads again when `key` changes (another firm or person:
 * unknown again), when `fresh` changes (the app's state moved on) and on `reload` (Reîncearcă); meanwhile the data stays on
 * screen. Only the latest read answers; `current` says the data is that read's. */
export function useLoaded<T>(read: (signal: AbortSignal) => Promise<T>, key: unknown, fresh?: unknown) {
  const reader = useRef(read);
  useLayoutEffect(() => { reader.current = read; });
  const [n, setN] = useState(0);
  const [got, setGot] = useState<{ key: unknown; fresh: unknown; n: number; data: T | undefined; failed: boolean }>();
  useEffect(() => {
    let live = true;
    const controller = new AbortController();
    reader.current(controller.signal).then((data) => { if (live) setGot({ key, fresh, n, data, failed: false }); },
      () => { if (live) setGot((old) => ({ key, fresh, n, data: old && old.key === key ? old.data : undefined, failed: true })); });
    return () => { live = false; controller.abort(); };
  }, [key, fresh, n]);
  const mine = got?.key === key ? got : undefined;
  const reload = useCallback(() => setN((x) => x + 1), []);
  useRetryWhenBack(!!mine?.failed, reload);
  return { data: mine?.data, failed: !!mine?.failed, current: !!mine && mine.fresh === fresh && mine.n === n,
    reload };
}

/** A read that failed runs again by itself when the browser is back online or its tab comes back to the front. */
export function useRetryWhenBack(failed: boolean, retry: () => void) {
  const again = useRef(retry);
  useLayoutEffect(() => { again.current = retry; });
  useEffect(() => {
    if (!failed) return;
    const back = () => { if (document.visibilityState === "visible") again.current(); };
    window.addEventListener("online", back);
    document.addEventListener("visibilitychange", back);
    return () => { window.removeEventListener("online", back); document.removeEventListener("visibilitychange", back); };
  }, [failed]);
}

/** In place of what a read would have shown: that it failed, and Reîncearcă. */
export function LoadFailed({ retry, text = "Datele nu au putut fi încărcate." }: { retry: () => void; text?: string }) {
  return <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-4 text-sm text-muted" role="alert">
    <p className="m-0">{text}</p>
    <Button type="button" className="btn g" onClick={retry}>Reîncearcă</Button>
  </div>;
}

export function PageButtons({ total, index, loading = false, hasNext, previous, next, label = "Paginare" }: {
  total: number; index: number; loading?: boolean; label?: string; hasNext: boolean; previous: () => void; next: () => void;
}) {
  if (total <= 50) return null;
  return <nav className="@container flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2" aria-label={label} aria-busy={loading}>
    <Button type="button" className="btn g" aria-disabled={loading || index === 0} onClick={previous}>
      <I n="arrow-left" /><span className="sr-only @lg:not-sr-only">Pagina anterioară</span>
    </Button>
    <span role="status" className="text-xs tabular-nums">{integer(index * 50 + 1)}–{integer(Math.min((index + 1) * 50, total))} din {integer(total)}</span>
    <Button type="button" className="btn g" aria-disabled={loading || !hasNext} onClick={next}>
      <span className="sr-only @lg:not-sr-only">Pagina următoare</span><I n="arrow-right" />
    </Button>
  </nav>;
}

/** `rows`: the shapes that stand in for the page while it is read; 0 where the control it pages is already on screen (a
 * select's options), which then only says so to a screen reader. */
export function PageNav({ page, label, rows = 6 }: { page: ReturnType<typeof usePage>; label?: string; rows?: number }) {
  const group = useRef<HTMLDivElement>(null);
  return <div ref={group} tabIndex={-1}>
    <PageButtons label={label} total={page.total} index={page.index} loading={page.loading} hasNext={page.hasNext} previous={page.previous} next={page.next} />
    {page.loading && !page.refreshing ? rows ? <SkeletonRows rows={rows} /> : <span role="status" className="sr-only">Se încarcă…</span> : null}
    {page.error ? <LoadFailed retry={() => { group.current?.focus(); page.retry(); }} /> : null}
  </div>;
}

export const listToolsStyle = "my-3 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2";
/** The fields move below the filters as one group when their column narrows. */
export const listFieldsStyle = (month: boolean) => `@container flex min-w-0 grow flex-wrap items-center gap-2 ${month ? "basis-[620px]" : "basis-80"}`;
export const listMonthStyle = "grow basis-40 @min-[620px]:w-52 @min-[620px]:flex-none @max-[620px]:[&_button]:px-2.5";
export const listSearchStyle = "min-w-0 flex-1 @max-[620px]:order-last @max-[620px]:basis-full";
export const listCountStyle = "m-0 ml-auto shrink-0 text-[13px] text-muted tabular-nums";
/** The count stays beside the filters while the results change. */
export function ListCount({ page, text }: { page: ReturnType<typeof usePage>; text: string }) {
  if (page.total) return <p className={listCountStyle}>{text}</p>;
  return page.loading && !page.refreshing ? <p className={listCountStyle} aria-hidden="true"><Skeleton className="h-3.5 w-24" /></p> : null;
}

/** Clear both local fields and URL filters without leaving the current firm or expense category. */
export function ClearFilters({ clear }: { clear: () => void }) {
  const { route } = useApp();
  return <L to={{ tab: route.tab, side: route.side, f: route.tab === "tranzactii" ? "all" : "" }}
    className="btn" onGo={() => {
      clear();
      document.querySelector<HTMLElement>("main h1")?.focus();
    }}>Șterge filtrele</L>;
}

export function ListTools({ filters, month, months, range, onMonth, monthLabel = "Luna", query, onQuery, label, count }: {
  filters: ReactNode; month?: string; months?: string[]; range?: string; onMonth?: (month: string) => void; monthLabel?: string;
  query: string; onQuery: (query: string) => void; label: string; count?: ReactNode;
}) {
  return (
    <div className={listToolsStyle}>
      <nav className={filterBarStyle} aria-label="Filtru">{filters}</nav>
      <div className={listFieldsStyle(!!onMonth)}>
        {onMonth ? (
          <Select className={range ? "grow basis-52 @min-[620px]:w-60 @min-[620px]:flex-none" : listMonthStyle} aria-label={monthLabel} value={range ? "range" : month} onChange={(e) => onMonth(e.target.value)}>
            <option value="">Toate lunile</option>
            {range ? <option value="range">{range}</option> : null}
            {months?.map((m) => <option key={m} value={m}>{cap(luna(m))}</option>)}
          </Select>
        ) : null}
        <label className={`${listSearchStyle} relative block [&>svg]:pointer-events-none [&>svg]:absolute [&>svg]:top-1/2 [&>svg]:left-4 [&>svg]:size-4 [&>svg]:-translate-y-1/2 [&>svg]:text-muted`}>
          <I n="magnifying-glass" />
          <Input className="pl-10 max-[1100px]:placeholder:text-sm" type="search" value={query} onChange={(e) => onQuery(e.target.value)} placeholder={label}
            aria-label={label} autoComplete="off" enterKeyHint="search" />
        </label>
        {count}
      </div>
    </div>
  );
}
