"use client";
// Acasă's Configurează card: what an administrator has not set up yet for the selected firm. Every line opens the
// place in Setări where it is set up; the engine decides what is left (`setup`) and drops a line once it is done.
// Closed, it stays closed for that firm until Setări › Firme shows it again.
import { surfaceStyle } from "./Controls";
import type { SetupCard as Card } from "@/lib/types";
import { Act, Row } from "./ui";

const LINES: Record<Card["left"][number]["key"], { title: string; sub: string; icon: string }> = {
  bank: { title: "Banca", sub: "Import automat de tranzacții", icon: "bank" },
  history: { title: "Facturi anterioare", sub: "Import din vechiul program de facturare", icon: "file-text" },
  shops: { title: "Magazine", sub: "Comenzile devin facturi", icon: "plugs" },
};

export function SetupCard({ card, co }: { card: Card; co: string }) {
  return (
    <section aria-labelledby="configureaza" className={`${surfaceStyle} flex flex-col overflow-hidden only:flex-1`}>
      <div className="flex items-center justify-between border-b border-line py-1 pr-1 pl-4 text-base font-semibold">
        <h2 id="configureaza">Configurează</h2>
        <Act action="setup-card-dismiss" body={{}} label="Ascunde" cls="btn lnk" />
      </div>
      <div className="card grid flex-1 divide-y divide-line">
        {card.left.map(({ key, int }) => <Row key={key} chevron icon={LINES[key].icon} title={LINES[key].title} sub={LINES[key].sub}
          to={int ? { co, tab: "setari", sec: "integrari", int } : { co, tab: "setari", sec: "firme" }}
          at={int ? undefined : `${key === "bank" ? "conn" : "hist"}-${co}`} />)}
      </div>
    </section>
  );
}
