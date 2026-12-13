"use client";
// Choosing firms for one operation or for a connection. The engine decides which connection reads each firm.
// Disambiguate repeated display names in both selectors, including the saved choice.
import { useId, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Button, Input, Label, legendStyle, rowStyle, surfaceStyle } from "./Controls";
import type { Co, Companies, Coverage, FirmScope, Integration, State } from "@/lib/types";
import type { Route } from "@/lib/nav";
import { pal } from "@/lib/palette";
import { FirmMark, markOf } from "./CompanyLogo";
import { useApp, useCompany } from "./context";
import { CloseX, Sheet, SheetHead } from "./Sheets";
import { I, L } from "./ui";

type Choice = { to: Partial<Route>; at?: (co: Co) => string } | { pick: (co: Co) => void };

export function choiceName(c: Companies[number], firms: Companies) {
  return firms.some(other => other.name === c.name && other.key !== c.key) ? `${c.name} (${c.key})` : c.name;
}

/** Use the same name on the confirmation as on the firm picker, including a key for namesakes. */
export function firmLabel({ co, companies }: Pick<State, "co" | "companies">) {
  const firm = companies.find((c) => c.key === co);
  return firm ? choiceName(firm, companies) : co;
}

export function useFirmLabel() {
  return firmLabel(useCompany());
}

/** Under Toate firmele, an explicit choice scopes just this operation. No company is preselected. */
export function ChooseFirm({ action, children, busy }: { action: Choice; children: ReactNode; busy?: boolean }) {
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  return <>
    <Button type="button" aria-haspopup="dialog" aria-expanded={open} aria-busy={busy} disabled={busy}
      variant={"pick" in action ? "secondary" : "primary"} onClick={() => setOpen(true)}>{children}</Button>
    {open && createPortal(<Sheet label="Alege firma" onClose={close}>
      <CloseX onClose={close} />
      <SheetHead title="Alege firma" />
      <FirmChoices action={action} close={close} />
    </Sheet>, document.body)}
  </>;
}

export function FirmChoices({ action, close }: { action: Choice; close?: () => void }) {
  const { view } = useApp();
  const style = `${rowStyle} w-full cursor-pointer border-0 bg-transparent text-left text-ink hover:bg-inset focus-visible:-outline-offset-2`;
  return <div className={`${surfaceStyle} mt-4 divide-y divide-line overflow-hidden`}>
    {view.companies.map(c => {
      const name = choiceName(c, view.companies);
      const row = <>
        <FirmMark co={c.key} logo={c.logo} letters={markOf(c.name)} pal={pal(c.palette)} className="size-9 text-xs" />
        <span className="min-w-0 flex-1 font-semibold [overflow-wrap:anywhere]">{name}
          {c.legal_name && c.legal_name !== c.name ? <small className="block font-normal text-muted">{c.legal_name}</small> : null}
        </span>
        <I n="caret-right" />
      </>;
      return "to" in action ? <L key={c.key} className={style} to={{ ...action.to, co: c.key }} at={action.at?.(c.key)} onGo={close} label={name}>{row}</L>
        : <button key={c.key} className={style} type="button" aria-label={name} onClick={() => { close?.(); action.pick(c.key); }}>{row}</button>;
    })}
  </div>;
}

/** How a connection's firms read on its row: "Toate firmele" or their names. Nothing with a single firm. */
export function scopeLine(scope: FirmScope | undefined, firms: Companies): string {
  if (firms.length < 2 || scope === undefined) return "";
  if (scope === "all") return "Toate firmele";
  const names = firms.filter((c) => scope.includes(c.key)).map((c) => choiceName(c, firms));
  return names.length ? names.join(", ") : "Nicio firmă";
}

/** Whether two scopes name the same firms (the engine may list them in another order). */
export function sameScope(a: FirmScope, b: FirmScope): boolean {
  if (a === "all" || b === "all") return a === b;
  return a.length === b.length && a.every((k) => b.includes(k));
}

/** Whether the person chose this scope: there is a choice (two firms or more) and it differs from the saved one (none
 * for a new connection). An unchanged saved scope is never sent again or questioned: the engine keeps it. */
const chosen = (scope: FirmScope, firms: Companies, saved?: FirmScope) => firms.length > 1 && (saved === undefined || !sameScope(scope, saved));

/** Why a chosen scope can't be saved: no firm at all (Oprește pauses a connection). */
export const scopeReason = (scope: FirmScope, firms: Companies, saved?: FirmScope) =>
  chosen(scope, firms, saved) && scope !== "all" && !scope.length ? "Alege cel puțin o firmă." : "";

/** The scope as sent: only a chosen one. A new connection without one is "all" for the engine. */
export const scopeBody = (scope: FirmScope, firms: Companies, saved?: FirmScope): { firm_scope?: FirmScope } =>
  chosen(scope, firms, saved) ? { firm_scope: scope } : {};

/** "Firme": Toate firmele, checked by default; unchecking it lists every firm, all checked, to leave some out. */
export function FirmScopeField({ value, onChange, firms, disabled = false }: {
  value: FirmScope; onChange: (v: FirmScope) => void; firms: Companies; disabled?: boolean;
}) {
  const note = useId();
  if (firms.length < 2) return null;
  const toggle = (key: string, on: boolean) => {
    const chosen = value === "all" ? [] : value;
    onChange(firms.map((c) => c.key).filter((k) => k === key ? on : chosen.includes(k)));
  };
  return (
    <fieldset className="m-0 mt-4 min-w-0 border-0 p-0" disabled={disabled}>
      <legend className={legendStyle}>Firme</legend>
      <Label className="cursor-pointer !mt-0"><Input type="checkbox" checked={value === "all"} aria-describedby={value === "all" ? note : undefined}
        onChange={(e) => onChange(e.target.checked ? "all" : firms.map((c) => c.key))} />Toate firmele</Label>
      {value === "all" && <p id={note} className="mt-1 mb-0 pl-7 text-sm text-muted">Include și firmele pe care le adaugi ulterior.</p>}
      {value !== "all" ? <div className="pl-7">
        {firms.map((c) => <Label key={c.key} className="cursor-pointer !mt-3"><Input type="checkbox" checked={value.includes(c.key)}
          onChange={(e) => toggle(c.key, e.target.checked)} />{choiceName(c, firms)}</Label>)}
      </div> : null}
    </fieldset>
  );
}

/** The ANAF section's per-firm warnings: a firm two connections cover (the engine reads it with one), and, once there
 * is a connection, a firm none covers. */
export function anafWarnings(coverage: Coverage[] | undefined, items: Integration[], firms: Companies): string[] {
  if (!coverage || !items.some((i) => i.kind === "anaf" && i.enabled)) return [];
  const name = (id: string) => items.find((i) => i.id === id)?.name ?? id;
  return coverage.flatMap((r) => {
    const row = firms.find((c) => c.key === r.firm);
    const firm = row ? choiceName(row, firms) : r.firm;
    if (!r.anaf) return [`Lipsește conexiunea ANAF pentru ${firm}. Facturile din SPV nu se citesc.`];
    if (!r.anaf_also.length) return [];
    return [`Pentru ${firm}, facturile din SPV se citesc prin ${name(r.anaf)}. Firma apare și în ${r.anaf_also.map(name).join(", ")}. Alege o singură conexiune.`];
  });
}
