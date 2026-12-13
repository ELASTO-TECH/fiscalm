"use client";
// Acasă's company settings: what an administrator has not set up yet for the selected firm. Every line opens the
// place in Setări where it is set up; the engine decides what is left (`setup`) and drops a line once it is done.
// Closed, it stays closed for that firm until Setări › Firme shows it again.
import { surfaceStyle } from "./Controls";
import type { SetupCard as Card } from "@/lib/types";
import { useCan, useCompany } from "./context";
import { Act, Row } from "./ui";

const LINES: Record<Card["left"][number]["key"], { title: string; sub: string; icon: string }> = {
  bank: { title: "Adaugă un cont bancar", sub: "Extrase și tranzacții", icon: "bank" },
  history: { title: "Importă facturi", sub: "Facturi emise și primite în alt program", icon: "file-text" },
  shops: { title: "Conectează un magazin", sub: "Comenzi și facturi", icon: "plugs" },
};

export function SetupCard({ card, co }: { card: Card; co: string }) {
  const accounts = useCompany().dashboard.balances.length;
  return (
    <section aria-labelledby="configureaza" className={`${surfaceStyle} flex flex-col overflow-hidden only:flex-1`}>
      <div className="flex items-center justify-between border-b border-line py-1 pr-1 pl-4 text-base font-semibold">
        <h2 id="configureaza">Configurarea firmei</h2>
        <Act action="setup-card-dismiss" body={{}} label="Ascunde" cls="btn lnk" />
      </div>
      <div className="card grid flex-1 divide-y divide-line">
        {card.left.map(({ key, int }) => <Row key={key} chevron icon={LINES[key].icon}
          title={key === "bank" && accounts ? "Conectează banca" : LINES[key].title} sub={LINES[key].sub}
          to={int ? { co, tab: "setari", sec: "integrari", int } : { co, tab: "setari", sec: "firme" }}
          at={int ? undefined : `${key === "bank" ? "conn" : "hist"}-${co}`} />)}
      </div>
    </section>
  );
}

/** These are shortcuts, independent of the dismissible steps the engine tracks for this firm. */
export function AccountingLinks() {
  const integrations = useCan("manage_integrations");
  return (
    <section aria-labelledby="accounting" className={`${surfaceStyle} flex flex-col overflow-hidden`}>
      <h2 id="accounting" className="flex min-h-[52px] items-center border-b border-line px-4 text-base font-semibold">Facturare și contabilitate</h2>
      <div className="card grid flex-1 divide-y divide-line">
        {integrations && <Row chevron icon="plugs" title="Integrări" sub="ANAF e-Factura, e-mail și alte servicii" to={{ tab: "setari", sec: "integrari" }} />}
        <Row chevron icon="receipt" title="Facturare" sub="Datele firmei, seria și numărul de început" to={{ tab: "setari", sec: "facturare" }} />
        <Row chevron icon="calculator" title="Contabil" sub="Date de contact și adrese de e-mail" to={{ tab: "setari", sec: "contabil" }} />
      </div>
    </section>
  );
}
