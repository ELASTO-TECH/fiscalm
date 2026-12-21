"use client";
import { filterBarStyle, filterLinkStyle, surfaceStyle } from "./Controls";
import { useCallback, useEffect, useRef } from "react";
import { getTasks } from "@/lib/api";
import { useHash } from "@/lib/nav";
import { parts, type Page, type TaskEntry } from "@/lib/types";
import { useApp } from "./context";
import { taskAnchor, taskCardNode, useFileTaskAccess } from "./Home";
import { PageNav, usePage } from "./Paging";
import { Empty, L, Title } from "./ui";

export function Tasks() {
  const { view, route } = useApp();
  const fileAccess = useFileTaskAccess();
  const group = route.f === "urgent" ? "urgent" : "";
  const target = useHash().slice(1);
  const read = useCallback(async (cursor: string, signal?: AbortSignal): Promise<Page<TaskEntry & { pinned?: boolean }>> => {
    const result = await getTasks(view.co, cursor, group, signal);
    // An urgent task in a later firm can be beyond page one. Show the current highlight above
    // the pager in that case, without changing its counts or fetching intervening pages.
    if (cursor) return result;
    const extras = result.highlights.filter((t) => !result.data.some((row) => row.key === t.key));
    return { ...result, data: [...extras.map((t) => ({ ...t, pinned: true })), ...result.data] };
  }, [view, group]);
  const page = usePage(read, 0, `${view.co}|${group}`);
  const ss = parts(view);
  const scrolled = useRef("");
  // The list can arrive after navigation's scroll. Never pull the reader back on refresh.
  useEffect(() => {
    if (!target.startsWith("task-") || scrolled.current === target || page.loading || page.error || page.index) return;
    scrolled.current = target;
    const card = document.getElementById(target);
    if (!card) return window.scrollTo(0, 0);
    card.scrollIntoView();
    if (document.activeElement?.matches("main h1")) card.focus({ preventScroll: true });
  }, [target, page.loading, page.error, page.index]);
  const show = (entry: TaskEntry) => {
    const source = ss.find((s) => s.co === entry.company);
    const card = source && taskCardNode(source, entry, { tag: ss.length > 1, fileAccess });
    if (!card) return null;
    const id = taskAnchor(entry.key);
    return <div key={id} id={id} tabIndex={-1}
      className={`scroll-mt-4 px-3 focus-visible:-outline-offset-2 sm:px-5 ${id === target ? "bg-selected" : ""}`}>{card}</div>;
  };
  const pinned = page.data.find((entry) => entry.pinned && taskAnchor(entry.key) === target);
  const list = `${surfaceStyle} divide-y divide-line overflow-hidden rounded-panel! empty:hidden`;
  return <div className="narrow max-w-none">
    <Title className="mb-4!">Sarcini {page.total ? <small>{page.total}</small> : null}</Title>
    {(group || view.task_summary.urgent > 0) && <nav aria-label="Filtre pentru sarcini" className={`${filterBarStyle} mb-4`}>
      <L to={{ tab: "sarcini" }} className={filterLinkStyle} current={!group}>Toate</L>
      <L to={{ tab: "sarcini", f: "urgent" }} className={filterLinkStyle} current={!!group}>Urgente</L>
    </nav>}
    {pinned && <div className={list}>{show(pinned)}</div>}
    <PageNav page={page} />
    <div className={`asks tasks ${list}`}>{page.data.filter((entry) => !entry.pinned).map(show)}</div>
    {!page.loading && !page.error && !page.total ? <div className={surfaceStyle}><Empty ok={!group || !view.task_summary.total} /></div> : null}
  </div>;
}
