"use client";
import { Actions, Button, Form, Input, Label, rowStyle, rowTextStyle, rowIconStyle } from "./Controls";
// Automatizări › Încasări, Reamintiri de plată: when the engine offers a payment reminder for an overdue issued invoice (a
// Sarcină, then a draft a person sends), set per firm. The engine checks the delay.
import { useState, type FormEvent } from "react";
import { post } from "@/lib/api";
import { nOf } from "@/lib/format";
import type { Rule } from "@/lib/types";
import { useApp, useCan } from "./context";
import { I, ROW_TINT, TONE_TEXT, ICON_TINT } from "./ui";

export const TITLE = "Reamintiri de plată";
export const ABOUT = "Copiază mesajul din Sarcini și trimite-l clientului.";

export function ReminderRule({ r, why }: { r: Rule; why?: [string, string] }) {
  const { run, busy } = useApp();
  const allowed = useCan("manage_rules");
  const [form, setForm] = useState<string | null>(null);
  const s = r.settings && "after_days" in r.settings ? r.settings : null;
  const id = `rem-${r.company}`;
  const open = () => setForm(s ? String(s.after_days) : "");
  const close = () => {
    setForm(null);
    setTimeout(() => document.getElementById(`${id}-edit`)?.focus());
  };
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (busy || !form || !allowed) return;
    const res = await run(r.company, () => post("rule-reminders", { co: r.company, after_days: form.trim() }), undefined, () => false);
    if (res?.ok) close();
  };
  return (
    <>
      <div className={`${rowStyle} flex-wrap sm:flex-nowrap`}>
        <span className={`${rowIconStyle} ${why?.[0] ?? ""} ${ROW_TINT[why?.[0] ?? ""] ?? ICON_TINT}`}><I n="clock" /></span>
        <span className={rowTextStyle}>
          <b>{TITLE}</b>
          <small className="text-muted">{ABOUT}</small>
          {s ? <small className="text-muted">Mesajul apare la {nOf(s.after_days, "o zi", "zile")} după scadență.</small> : null}
          {why ? <small className={TONE_TEXT[why[0] as keyof typeof TONE_TEXT]}>{why[1]}</small> : null}
        </span>
        {allowed && r.can_edit && form === null ? (
          <Button id={`${id}-edit`} type="button" variant="secondary" disabled={busy} aria-label={`Modifică regula ${TITLE}`}
            onClick={open}>Modifică</Button>
        ) : null}
      </div>
      {allowed && form !== null ? (
        <Form className="border-0 border-t border-solid border-line bg-inset p-5 sm:p-6" onSubmit={save} aria-label={`Modifică regula ${TITLE}`}>
          <Label htmlFor={id}>Zile de la scadență</Label>
          <Input id={id} type="number" inputMode="numeric" min={1} max={365} step={1} required value={form}
            onChange={(e) => setForm(e.target.value)} disabled={busy} autoFocus />
          <Actions>
            <Button type="submit" disabled={busy}>Salvează</Button>
            <Button type="button" variant="secondary" disabled={busy} onClick={close}>Renunță</Button>
          </Actions>
        </Form>
      ) : null}
    </>
  );
}
