"use client";

import { Anchor, Button, CopyButton, Input, Label, Actions, surfaceStyle, noteLeftStyle } from "./Controls";
import { type ReactNode, type RefObject, useCallback, useEffect, useRef, useState } from "react";
import { ApiError, Declined, cliLogin, type CliLogin } from "@/lib/api";
import { Spinner } from "./ui";

export const AI_CHOICES: Record<string, string> = {
  anthropic: "Anthropic (cheie API)", openai: "Compatibil OpenAI sau local",
  "claude-cli": "Claude Code (pe server)", "codex-cli": "Codex (pe server)",
};

export function SubscriptionNote() {
  return <p className={noteLeftStyle}>Pentru un server în cloud sau o instalare pentru alte firme, folosește o cheie API.</p>;
}

const LOGIN_STATE: Record<CliLogin["state"], string> = {
  idle: "", waiting: "Autentificarea este în curs.", connected: "Autentificarea a fost confirmată.",
  failed: "Autentificarea nu a reușit. Încearcă din nou.", expired: "Autentificarea a expirat. Încearcă din nou.",
  cancelled: "Autentificarea a fost anulată.", invalid_url: "Linkul de autentificare primit nu este permis.",
};

type Op = "start" | "code" | "cancel" | "logout";
type Pending = "" | "check" | Op;
type CliError = { kind: "status" | Op; status: number };

const alertStyle = "border-0 border-l-[3px] border-solid border-danger py-0.5 pl-3 text-sm leading-snug text-danger";
const statusSpin = "mt-2 flex items-center gap-2 text-muted";
const providerName = (provider: string) => (provider === "claude-cli" ? "Claude Code" : "Codex");

function errorText({ kind, status }: CliError): string {
  if (kind === "status") return "Starea autentificării nu s-a putut verifica.";
  if (kind === "start") return status === 409 ? "Autentificarea nu a putut porni. Verifică starea, apoi încearcă din nou."
    : status === 0 ? "Nu a sosit răspunsul serverului. Verifică starea înainte să încerci din nou."
    : "Autentificarea nu a putut porni. Încearcă din nou.";
  if (kind === "code") return status === 409 ? "Codul nu a fost acceptat. Verifică codul și trimite-l din nou, sau verifică starea."
    : status === 0 ? "Nu a sosit confirmarea pentru cod. Verifică starea înainte să îl trimiți din nou."
    : "Codul nu s-a putut trimite. Încearcă din nou.";
  if (kind === "cancel") return status === 0 ? "Nu a sosit confirmarea pentru anulare. Verifică starea."
    : "Autentificarea nu s-a putut anula. Încearcă din nou sau verifică starea.";
  return status === 0 ? "Nu a sosit confirmarea pentru deconectare. Verifică starea înainte să încerci din nou."
    : "Deconectarea nu a reușit. Încearcă din nou.";
}

function LoginSteps({ session, name, page, code, pending, codeSent, codeRef, linkRef, copied, onCopyLink, onCodeChange, onSubmitCode }: {
  session: CliLogin; name: string; page: string; code: string; pending: Pending; codeSent: boolean;
  codeRef: RefObject<HTMLInputElement | null>; linkRef: RefObject<HTMLAnchorElement | null>;
  copied: "" | "done" | "failed"; onCopyLink: () => void; onCodeChange: (v: string) => void; onSubmitCode: () => void;
}) {
  return (
    <ol className="m-0 list-none space-y-5 p-0">
      <li>
        <p><b>1. Autentifică-te pe pagina {page}.</b></p>
        {session.url ? <Actions className="btns !mt-3">
          <Anchor ref={linkRef} variant="primary" href={session.url} target="_blank" rel="noopener noreferrer">Deschide pagina {page}</Anchor>
          <Button type="button" variant="secondary" onClick={onCopyLink}>{copied === "done" ? "Link copiat" : "Copiază linkul"}</Button>
        </Actions> : <p role="status" className={statusSpin}><Spinner />Se așteaptă linkul de la {name}.</p>}
        {copied === "failed" && session.url ? <>
          <p role="status" className={noteLeftStyle}>Linkul nu s-a putut copia automat. Selectează-l și copiază-l manual.</p>
          <Input className="mt-2" readOnly value={session.url} aria-label={`Linkul paginii ${page}`} onFocus={(e) => e.currentTarget.select()} />
        </> : null}
      </li>
      {session.code && !session.needs_code ? <li>
        <p><b>2. Introdu pe pagina {page} codul <code>{session.code}</code>.</b></p>
        <Actions className="btns !mt-3"><CopyButton key={session.code} value={session.code} label="Copiază codul" /></Actions>
        <p role="status" className={statusSpin}><Spinner />Se așteaptă confirmarea de la {page}.</p>
      </li> : null}
      {session.needs_code ? <li>
        <Label htmlFor="ai-login-code" className="!font-semibold">2. Copiază codul afișat de {page} și lipește-l aici.</Label>
        <Input ref={codeRef} id="ai-login-code" type="password" autoComplete="off" value={code} disabled={pending === "code" || pending === "cancel"}
          onChange={(e) => onCodeChange(e.target.value)} maxLength={2048}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) { e.preventDefault(); if (!pending && code.trim()) onSubmitCode(); } }} />
        {codeSent ? <p role="status" className={statusSpin}><Spinner />Codul a fost trimis. Se așteaptă confirmarea.</p> : null}
      </li> : null}
    </ol>
  );
}

/** The official CLI's own login, in two steps. `children`: the form's button, shown when the login doesn't add the
 * integration itself: adding a new one, a confirmed login calls `onConnected` instead. */
export function AiCli({ provider, adding = false, onChange, onConnected, children }: {
  provider: string; adding?: boolean; onChange?: () => void; onConnected?: () => void; children?: ReactNode;
}) {
  const [session, setSession] = useState<CliLogin | null>(null);
  const [copied, setCopied] = useState<"" | "done" | "failed">("");
  const [code, setCode] = useState("");
  const [codeSent, setCodeSent] = useState(false);
  const [pending, setPending] = useState<Pending>("");
  const [error, setError] = useState<CliError | null>(null);
  const inflight = useRef(false), generation = useRef(0), abort = useRef<AbortController | null>(null);
  const startedAttempt = useRef(""); // observing an existing or replacement login is not consent to add an integration
  const shownAttempt = useRef("");
  const callbacks = useRef({ onChange, onConnected });
  const sectionRef = useRef<HTMLElement>(null), linkRef = useRef<HTMLAnchorElement>(null), codeRef = useRef<HTMLInputElement>(null);
  const focusNext = useRef<"" | "section" | "code">("");
  const name = providerName(provider), page = provider === "claude-cli" ? "Claude" : "OpenAI", busy = pending !== "";

  useEffect(() => { callbacks.current = { onChange, onConnected }; }, [onChange, onConnected]);

  const applySnapshot = useCallback((next: CliLogin, { op, clearError = false }: { op?: Op; clearError?: boolean } = {}) => {
    const prev = shownAttempt.current;
    const replaced = !!prev && next.attempt !== prev;
    const sameProvider = next.provider === provider;
    if (op === "start") startedAttempt.current = sameProvider && next.attempt ? next.attempt : "";
    else if (op && op !== "code") startedAttempt.current = "";
    const confirmed = !!startedAttempt.current && sameProvider
      && next.state === "connected" && next.attempt === startedAttempt.current;
    if (next.state !== "waiting" || !sameProvider || next.attempt !== startedAttempt.current) {
      startedAttempt.current = "";
    }
    shownAttempt.current = sameProvider && next.state === "waiting" ? next.attempt : "";
    if (op || replaced || next.state !== "waiting") setCode("");
    if (replaced || next.state !== "waiting") setCopied("");
    if (op) setCodeSent(op === "code" && next.state === "waiting");
    else if (replaced || next.state !== "waiting") setCodeSent(false);
    setSession((old) => ({ ...next, install_command: next.install_command ?? old?.install_command }));
    setError((old) => (op || clearError || replaced || old?.kind === "status" || next.state !== "waiting" ? null : old));
    if (confirmed) (callbacks.current.onConnected ?? callbacks.current.onChange)?.();
    else if (op === "logout") callbacks.current.onChange?.();
  }, [provider]);

  const readStatus = useCallback((current: number, clearError: boolean) => {
    abort.current?.abort();
    const controller = new AbortController();
    abort.current = controller;
    return cliLogin(provider, undefined, { signal: controller.signal }).then((next) => {
      if (current !== generation.current) return;
      applySnapshot(next, { clearError });
    }, (err) => {
      if (current === generation.current && !(err instanceof Declined)) {
        setError({ kind: "status", status: err instanceof ApiError ? err.status : 0 });
      }
    });
  }, [provider, applySnapshot]);

  const checkStatus = async () => {
    if (inflight.current) return;
    inflight.current = true;
    setPending("check");
    if (sectionRef.current?.contains(document.activeElement)) focusNext.current = "section";
    const current = ++generation.current;
    try {
      await readStatus(current, true);
    } finally {
      if (current === generation.current) {
        inflight.current = false;
        setPending("");
      }
    }
  };

  useEffect(() => {
    if (!inflight.current) void readStatus(++generation.current, false);
    return () => { generation.current += 1; abort.current?.abort(); };
  }, [readStatus]);

  const waiting = session?.state === "waiting";
  const flow = session?.provider === provider && waiting;
  const otherWaiting = waiting && !!session?.provider && session.provider !== provider;

  useEffect(() => {
    // A status read may take longer than a second. Only start the next one after it answers.
    if (!flow || busy || error?.kind === "status") return;
    const timer = window.setTimeout(() => { if (!inflight.current) void readStatus(++generation.current, false); }, 1000);
    return () => window.clearTimeout(timer);
  }, [flow, session, busy, error?.kind, readStatus]);

  useEffect(() => {
    if (busy || !focusNext.current) return;
    const target = focusNext.current; focusNext.current = "";
    const active = document.activeElement;
    if (active && active !== document.body && !sectionRef.current?.contains(active)) return;
    const nextEl = target === "code" && codeRef.current ? codeRef.current
      : flow && codeRef.current && code.trim() ? codeRef.current
      : flow && linkRef.current && !error ? linkRef.current : sectionRef.current;
    nextEl?.focus({ preventScroll: true });
  }, [busy, flow, error, code]);

  const act = async (op: Op) => {
    if (inflight.current) return;
    const trimmed = op === "code" ? code.trim() : "";
    if (op === "code" && !trimmed) return;
    const attempt = op === "code" || op === "cancel" ? session?.attempt ?? "" : "";
    const hadFocus = !!sectionRef.current?.contains(document.activeElement);
    inflight.current = true;
    const current = ++generation.current;
    abort.current?.abort();
    setPending(op);
    if (op === "start") setCopied("");
    try {
      const next = await cliLogin(provider, op, { code: trimmed, attempt });
      if (current !== generation.current) return;
      applySnapshot(next, { op });
      if (hadFocus) focusNext.current = "section";
      if ((op === "logout" || op === "cancel" || next.state === "connected") && next.readiness === undefined) {
        await readStatus(current, true);
      }
    } catch (err) {
      if (current !== generation.current) return;
      if (!(err instanceof Declined)) setError({ kind: op, status: err instanceof ApiError ? err.status : 0 });
      if (hadFocus) focusNext.current = op === "code" ? "code" : "section";
    } finally { if (current === generation.current) { inflight.current = false; setPending(""); } }
  };

  const copyLink = async () => {
    const current = generation.current;
    try {
      if (!navigator.clipboard) throw new Error("no clipboard"); // plain http: not a secure context
      await navigator.clipboard.writeText(session?.url ?? "");
      if (current === generation.current) setCopied("done");
    } catch { if (current === generation.current) setCopied("failed"); }
  };

  // A new integration is added by the login itself (onConnected); the form's button stays for a CLI already logged in
  // or not installed, and for a saved integration.
  const finish = !adding || (!busy && error?.kind !== "status" && !flow && !otherWaiting
    && (session?.readiness === "ready" || session?.readiness === "missing"));
  const statusNote = !session && !error ? null
    : otherWaiting ? `Autentificarea ${providerName(session.provider)} este deja în curs. Încheie sau anulează acea autentificare, apoi verifică din nou.`
    : session && !flow && !error ? LOGIN_STATE[session.state] : "";

  return <>
    <section ref={sectionRef} tabIndex={-1} className={`${surfaceStyle} my-4 flex flex-col gap-4 p-5 focus:outline-none`} aria-label={`Autentificare ${name}`}>
      {!session && !error ? <p role="status" className="flex items-center gap-2 text-muted"><Spinner />Se verifică starea {name}.</p> : null}
      {flow ? <LoginSteps session={session} name={name} page={page} code={code} pending={pending} codeSent={codeSent}
        codeRef={codeRef} linkRef={linkRef} copied={copied} onCopyLink={() => void copyLink()}
        onCodeChange={(v) => { setCode(v); setCodeSent(false); if (error?.kind === "code") setError(null); }}
        onSubmitCode={() => void act("code")} />
        : session?.readiness === "missing" ? <p>{name} nu este instalat pe server.
          {session.install_command && <> Pentru Docker, rulează <code>{session.install_command}</code>.</>}</p>
        : session?.readiness === "ready" && session.state !== "connected" && !otherWaiting ? <p>{name} este autentificat.</p> : null}
      {error ? <div role="alert" className={alertStyle}>{errorText(error)}</div> : null}
      <p role="status" className="empty:hidden">{statusNote}</p>
      <Actions className="btns !mt-0">
        {flow ? <>
          {session.needs_code ? <Button type="button" disabled={busy || !code.trim()} aria-busy={pending === "code"} onClick={() => void act("code")}>
            {pending === "code" ? <><Spinner />Se trimite…</> : "Confirmă"}</Button> : null}
          <Button type="button" variant="secondary" disabled={busy} aria-busy={pending === "cancel"} onClick={() => void act("cancel")}>
            {pending === "cancel" ? <><Spinner />Se anulează…</> : "Anulează"}</Button>
        </> : session && !otherWaiting ? (session.readiness === "ready"
          ? <Button type="button" variant="secondary" disabled={busy || error?.kind === "status"} aria-busy={pending === "logout"} onClick={() => void act("logout")}>
              {pending === "logout" ? <><Spinner />Se deconectează…</> : `Deconectează ${name}`}</Button>
          : <Button type="button" disabled={busy || error?.kind === "status" || session.readiness === "missing"} aria-busy={pending === "start"} onClick={() => void act("start")}>
              {pending === "start" ? <><Spinner />Se pornește…</> : `Conectează ${name}`}</Button>) : null}
        {error || (!flow && (otherWaiting || session?.readiness === "missing")) ? <Button type="button" variant="secondary"
          disabled={busy} aria-busy={pending === "check"} onClick={() => void checkStatus()}>
          {pending === "check" ? <><Spinner />Se verifică…</> : "Verifică din nou"}</Button> : null}
      </Actions>
      <SubscriptionNote />
    </section>
    {finish ? children : null}
  </>;
}
