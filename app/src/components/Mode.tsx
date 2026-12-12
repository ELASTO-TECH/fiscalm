"use client";
import { Input, backLinkStyle, settingsPageStyle } from "./Controls";
import { useRef, useState } from "react";
import { postInstall } from "@/lib/api";
import { useConfirm, type Ask } from "./Confirm";
import { useApp } from "./context";
import { I, L, Title } from "./ui";

/** What the switch changes, asked before it is sent. */
const questions = (multiple: boolean): Record<string, Ask> => {
  const scope = multiple ? " pentru toate firmele" : "";
  return {
    live: { text: `Treci în Live${scope}? Facturile se trimit la ANAF Producție. Poți descărca fișierele de plăți.`, yes: "Treci în Live" },
    sandbox: { text: `Treci în Sandbox${scope}? Facturile se trimit doar la ANAF Test. Nu mai poți descărca fișierele de plăți.`, yes: "Treci în Sandbox" },
  };
};

/** Tapping the other mode asks its question; a yes switches, a no leaves the active mode chosen. */
export function ModeChoice({ live, onSaved }: { live: boolean; onSaved: () => void | Promise<void> }) {
  const { say, view } = useApp();
  const multiple = view.companies.length > 1;
  const { ask, dialog } = useConfirm();
  const current = live ? "live" : "sandbox";
  const [mode, setMode] = useState(current);
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const requestId = useRef(crypto.randomUUID().replaceAll("-", ""));
  const save = async (next: string) => {
    if (lock.current || next === current) return;
    lock.current = true;
    setMode(next);
    try {
      if (!await ask(questions(multiple)[next])) { setMode(current); return; }
      setBusy(true);
      const r = await postInstall("mode-switch", { mode: next, expected: live ? "live" : "sandbox", confirmed: "yes", request_id: requestId.current });
      // A toast: the switch re-renders this page, which would drop a message kept here.
      if (r.message) say(r.message);
      if (!r.ok) setMode(current);
      await onSaved(); // a refused switch shows the mode in force now
    } catch { setMode(current); say("Modul nu a putut fi confirmat."); void onSaved(); }
    finally { lock.current = false; setBusy(false); }
  };
  return <div className="flex flex-col gap-6">
    <fieldset aria-label="Live sau Sandbox" className="m-0 grid grid-cols-1 gap-3 border-0 p-0 sm:grid-cols-2">
      {multiple && <p className="col-span-full m-0 text-sm text-muted">Modul ales se aplică tuturor firmelor.</p>}
      {[{ value: "sandbox", title: "Sandbox", text: "Facturile se trimit doar la ANAF Test. Fișierele de plăți nu sunt disponibile." }, { value: "live", title: "Live", text: "Facturile se trimit la ANAF Producție. Poți pregăti și descărca fișiere de plăți." }].map(option => <label key={option.value} className="cursor-pointer rounded-card border border-solid border-line bg-surface p-5 has-[:checked]:border-action has-[:checked]:bg-selected has-[:disabled]:cursor-wait">
        <span className="flex items-center gap-3 font-semibold"><Input type="radio" name="mode" aria-label={option.title} checked={mode === option.value} onChange={() => void save(option.value)} disabled={busy}
          aria-describedby={`mode-${option.value}${option.value === current ? " mode-active" : ""}`} />{option.title}
          {option.value === current ? <span id="mode-active" className="ml-auto text-sm font-medium text-action">Activ</span> : null}</span>
        <p id={`mode-${option.value}`} className="mt-3! text-muted">{option.text}</p>
      </label>)}
    </fieldset>
    {dialog}
  </div>;
}

export function Mod() {
  const { view, refresh } = useApp();
  return <div className={settingsPageStyle}><L to={{ tab: "setari" }} className={backLinkStyle} label="Înapoi la Setări"><I n="arrow-left" />Setări</L><Title>Live sau Sandbox</Title>
    <ModeChoice key={String(view.live)} live={view.live} onSaved={() => void refresh()} />
  </div>;
}
