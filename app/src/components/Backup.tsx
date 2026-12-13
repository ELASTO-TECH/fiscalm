"use client";
import { Anchor, Button, Panel, bannerStyle } from "./Controls";
import { backupUrl, getBackup } from "@/lib/api";
import { dmt } from "@/lib/format";
import { useApp } from "./context";
import { Loading } from "./ui";
import { useLoaded } from "./Paging";

export function Backup() {
  const { view } = useApp();
  const { data, failed, current, reload } = useLoaded(getBackup, "backup", view);
  if (data === null) return null;
  if (data === undefined && !failed) return <Loading rows={1} />;
  return <section aria-label="Copii de siguranță">
    <h3 className="mx-0 mt-5 mb-2 text-base font-semibold" tabIndex={-1}>Copii de siguranță</h3>
    {failed && !current ? <Loading rows={1} /> : failed ? <div className={bannerStyle} role="alert">
      <b>Copiile de siguranță nu au putut fi încărcate.</b>
      <Button type="button" variant="secondary" onClick={(e) => {
        e.currentTarget.closest("section")?.querySelector("h3")?.focus();
        reload();
      }}>Reîncearcă</Button>
    </div> : data ? <Panel className="flex flex-wrap items-center justify-between gap-3">
      {data.last_backup ? <>
        <div className="space-y-1 text-sm">
          <b>Ultima copie din {dmt(data.last_backup, view.today)}</b>
          <p className="text-muted">Arhiva conține baza de date și documentele{view.companies.length > 1 ? " tuturor firmelor" : " firmei"}. Păstreaz-o într-un loc sigur.</p>
        </div>
        <Anchor href={backupUrl()} download>Descarcă copia de siguranță</Anchor>
      </> : <div className="space-y-1 text-sm">
        <b>Nu există încă o copie de siguranță.</b>
        <p className="text-muted">Copiile se creează automat pe server. Verifică dacă serviciul de backup este pornit.</p>
      </div>}
    </Panel> : <Loading />}
  </section>;
}
