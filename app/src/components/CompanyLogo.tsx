"use client";
import { Actions, Button, Input, noteLeftStyle, legendStyle, surfaceStyle } from "./Controls";
import { useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from "react";
import type { Invoicing, SellerLogo } from "@/lib/types";
import { LOGO_MAX, logoUrl, postInvoicing, postLogo } from "@/lib/api";
import { I } from "./ui";
import { useApp } from "./context";
import { imageKind } from "@/lib/logo";

/** A company's mark: its first letter, and its first digits if the name has any (ACME: A, STUDIO9: S9). */
export const markOf = (name: string): string =>
  (name.match(/[\p{L}\p{N}]/u)?.[0] ?? "?").toUpperCase() + (name.match(/\d+/)?.[0]?.slice(0, 2) ?? "");

/** A firm's mark: with a logo (its sha), the whole logo fitted on a white tile, never cropped or stretched, so dark and
 * coloured logos stay legible in both themes; without one, or when it fails to load, its letters on its own colour
 * (`--co`, from `pal`). `className` sizes the tile; `children` (a dot) sit on top of either. */
export function FirmMark({ co, logo, letters, pal, style, className, children }: {
  co: string; logo?: string | null; letters: string; pal?: string; style?: CSSProperties; className: string; children?: ReactNode;
}) {
  // The URL that failed, only while it is still the one shown.
  const [failed, setFailed] = useState("");
  const url = logo ? logoUrl(co, logo) : "";
  if (failed && url !== failed) setFailed(""); // another or no logo: a later return to this one is tried again
  const src = url !== failed ? url : "";
  return src ? <span className={`mk relative grid shrink-0 place-items-center rounded-control border border-solid border-line bg-white p-[3px] ${className}`} aria-hidden="true">
    {/* eslint-disable-next-line @next/next/no-img-element -- company-owned logo served by the engine */}
    <img className="size-full object-contain" src={src} alt="" onError={() => setFailed(url)} />{children}
  </span> : <span className={`mk relative grid shrink-0 place-items-center rounded-control bg-[var(--co)] font-semibold text-[var(--co-ink)] ${className}`}
    data-pal={pal} style={style} aria-hidden="true">{letters}{children}</span>;
}

export type PendingLogo = { file: File; preview: string; kind: "image/png" | "image/jpeg" };

async function logoType(file: File) {
  if (file.size > LOGO_MAX) throw new Error("Imaginea poate avea cel mult 512 KB.");
  const kind = await imageKind(file).catch(() => { throw new Error("Imaginea nu poate fi citită."); });
  if (!kind) throw new Error("Se acceptă o imagine PNG sau JPEG.");
  return kind;
}

/** Local selection only. The caller binds these bytes to a server-returned company key. */
export function LogoPicker({ value, onChange, onBusy, disabled }: {
  value: PendingLogo | null; onChange: (logo: PendingLogo | null) => void; onBusy: (busy: boolean) => void; disabled: boolean;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const sequence = useRef(0);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    if (!value) return;
    return () => URL.revokeObjectURL(value.preview);
  }, [value]);
  useEffect(() => () => { sequence.current += 1; }, []);
  const choose = async (file?: File) => {
    if (!file) return; // Cancelling the chooser preserves the previous selection.
    const n = ++sequence.current;
    setProblem(""); onBusy(true);
    try {
      const kind = await logoType(file);
      if (n === sequence.current) onChange({ file, kind, preview: URL.createObjectURL(file) });
    } catch (e) {
      if (n === sequence.current) setProblem(e instanceof Error ? e.message : "Imaginea nu poate fi citită.");
    } finally { if (n === sequence.current) onBusy(false); }
  };
  return <fieldset className="m-0 min-w-0 border-0 p-0" disabled={disabled}>
    <legend className={legendStyle}>Sigla firmei (opțional)</legend>
    <div className="flex items-start gap-4">
      {value ? /* eslint-disable-next-line @next/next/no-img-element -- local file preview */
        <img className="size-16 shrink-0 rounded-control bg-white object-contain p-1" src={value.preview} alt="Sigla aleasă" /> : <span className="grid size-16 shrink-0 place-items-center rounded-control bg-inset text-muted" aria-hidden="true"><I n="image" /></span>}
      <div className="min-w-0"><p id={id} className={`${noteLeftStyle} mx-0 mt-0`}>PNG sau JPEG, maximum 512 KB. 32–1200 px pe latură. Apare și pe facturi.</p>
      <Input ref={input} type="file" accept="image/png,image/jpeg" hidden aria-label="Sigla firmei" onChange={e => {
        void choose(e.target.files?.[0]); e.target.value = "";
      }} />
      <div className="mt-2 flex flex-wrap gap-2">
        <Button type="button" variant="secondary" aria-describedby={id} onClick={() => input.current?.click()}>{value ? "Înlocuiește sigla" : "Încarcă o siglă"}</Button>
        {value ? <Button type="button" variant="quiet" onClick={() => { sequence.current += 1; onBusy(false); onChange(null); setProblem(""); }}>Elimină sigla</Button> : null}
      </div></div>
    </div>
    {problem ? <p className={noteLeftStyle} role="alert">{problem}</p> : null}
  </fieldset>;
}

/** Firme has only the current hash. The seller editor also knows the dimensions printed on the invoice. */
function LogoPreview({ company, logo }: { company: string; logo: SellerLogo | string }) {
  const sha = typeof logo === "string" ? logo : logo.sha;
  const [failed, setFailed] = useState(false);
  if (failed) return <p className={noteLeftStyle} role="alert">Sigla nu poate fi afișată. Reîncarcă pagina.</p>;
  const scale = typeof logo === "string" ? 1 : Math.min(48 / logo.height, 168 / logo.width);
  // eslint-disable-next-line @next/next/no-img-element -- a token-scoped URL from the engine, not an optimisable asset
  return <img className="mt-1 mb-2 box-content block max-h-12 max-w-42 rounded-control bg-white p-1.5 object-contain"
    src={logoUrl(company, sha)} alt="Sigla actuală" onError={() => setFailed(true)}
    width={typeof logo === "string" ? undefined : Math.round(logo.width * scale)}
    height={typeof logo === "string" ? undefined : Math.round(logo.height * scale)} />;
}

/** Existing companies save the logo independently of the surrounding form. In Firme the edited company can
 * differ from the one selected in the app. A file that finishes reading after the editor closes stays local. */
export function CompanyLogoEditor({ company, logo, unavailable, disabled, onReading, onSaved }: {
  disabled: boolean; onReading: (reading: boolean) => void;
  company: string; logo?: string | SellerLogo | null; unavailable?: boolean; onSaved?: (data: Invoicing) => void;
}) {
  const { run } = useApp();
  const id = useId();
  const input = useRef<HTMLInputElement>(null), button = useRef<HTMLButtonElement>(null);
  const [problem, setProblem] = useState("");
  const save = async (file?: File) => {
    setProblem("");
    let kind: PendingLogo["kind"] | undefined;
    if (file) {
      onReading(true);
      try { kind = await logoType(file); }
      catch (e) { setProblem(e instanceof Error ? e.message : "Imaginea nu poate fi citită."); return; }
      finally { onReading(false); }
      if (!input.current) return;
    }
    const result = file && kind
      ? await run(company, () => postLogo(company, file, kind), undefined, () => false)
      : await run(company, () => postInvoicing("logo-remove", { co: company }),
        { text: "Elimini sigla? Facturile noi vor avea numele firmei în locul ei.", yes: "Elimină sigla", danger: true }, () => false);
    if (!input.current || (!file && !result)) return; // Closing the confirmation restores the remove button.
    if (result?.invoicing) onSaved?.(result.invoicing);
    if (result && !result.ok) setProblem(result.message);
    setTimeout(() => button.current?.focus()); // the button was disabled while sending
  };
  return <fieldset disabled={disabled} className={`logo m-0 mb-6 p-5 ${surfaceStyle}`}>
    <legend className="mt-0 mb-4 text-base font-semibold">Sigla pe factură</legend>
    {logo ? <LogoPreview key={typeof logo === "string" ? logo : logo.sha} company={company} logo={logo} />
      : unavailable ? <p className={noteLeftStyle} role="alert">Sigla nu mai poate fi citită. Până o încarci din nou sau o elimini, facturile nu se pot emite.</p>
      : <p className={noteLeftStyle}>Fără siglă, pe factură apare numele firmei.</p>}
    <p className={noteLeftStyle} id={id}>PNG sau JPEG, cel mult 512 KB, între 32 și 1200 de pixeli pe latură. Sigla se salvează imediat și apare pe facturile noi.</p>
    <Input ref={input} type="file" accept="image/png,image/jpeg" hidden aria-label="Sigla firmei"
      onChange={e => { const file = e.target.files?.[0]; if (file) void save(file); e.target.value = ""; }} />
    {problem && <p className={noteLeftStyle} role="alert">{problem}</p>}
    <Actions>
      <Button ref={button} type="button" variant="secondary" aria-describedby={id} onClick={() => input.current?.click()}>
        {logo || unavailable ? "Înlocuiește sigla" : "Încarcă o siglă"}
      </Button>
      {(logo || unavailable) && <Button type="button" variant="secondary" onClick={() => void save()}>Elimină sigla</Button>}
    </Actions>
  </fieldset>;
}
