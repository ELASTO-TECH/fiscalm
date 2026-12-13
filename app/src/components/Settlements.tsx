"use client";
import { Actions, Panel, amountStyle, detailListStyle, sectionHeadingStyle } from "./Controls";
import { curOf, dm, lei, nOf } from "@/lib/format";
import { type Settlement, type State } from "@/lib/types";
import { useCan, useCompany } from "./context";
import { choiceName } from "./FirmScope";
import { CloseX, DetailSheet, SHEET_SHAPES, Sheet, SheetHead } from "./Sheets";
import { DetailPages, useDetail } from "./DocumentDetail";
import { Act, L, Task } from "./ui";

export function SettlementTasks({ s, co }: { s: State; co?: string }) {
  return (s.settlements ?? []).filter((r) => r.status === "pending").map((r) => (
    <Task key={`${s.co}set${r.id}`} co={co} icon="bank" title={`Decontare de la ${r.payer.name}`}
      body={[`${nOf(r.invoice_count, "O factură", "facturi")}, ${lei(r.net)} ${curOf(r.currency)} după comision.`, details(r, s.today)].filter(Boolean).join(" ")}>
      <Confirm r={r} />
      <L to={{ co: s.co, set: r.id }} className="btn g">Vezi decontarea</L>
    </Task>
  ));
}

export function CodTasks({ s, co }: { s: State; co?: string }) {
  return (s.cod?.tasks ?? []).map((t) => {
    const awb = s.cod?.rows.find((r) => r.id === t.id)?.awb.number;
    const returned = t.kind === "cod_returned";
    return <Task key={`${s.co}${t.kind}${t.id}`} co={co} late={!returned} icon={returned ? "arrow-counter-clockwise" : "clock"}
      title={returned ? "Colet returnat" : "Ramburs întârziat"}
      body={`${awb ? `AWB ${awb}. ` : ""}${returned ? "Verifică dacă ai nevoie de o factură de stornare." : "Rambursul nu este confirmat în extras după livrare."}`}>
      <L to={{ co: s.co, iss: t.invoice }} className="btn g">Vezi factura</L>
    </Task>;
  });
}

/** The person's answer to a waiting batch, on its card and its sheet alike: the engine re-checks the credit it names. */
function Confirm({ r }: { r: Settlement }) {
  const s = useCompany();
  if (!r.can_confirm || !r.credit) return null;
  const firm = s.companies.find((c) => c.key === s.co);
  const credit = `${lei(r.credit.amount)} ${curOf(r.credit.currency)} din ${dm(r.credit.date, s.today)}`;
  const result = r.invoice_count === 1 ? "Factura din raport va fi marcată ca încasată."
    : `Cele ${nOf(r.invoice_count, "o factură", "facturi")} din raport vor fi marcate ca încasate.`;
  return <Act action="settlement-confirm" body={{ id: r.id, tx: r.credit.id, confirmed: "yes" }} label="Confirmă decontarea"
    confirm={{ text: `Confirmi încasarea de ${credit} de la ${r.payer.name} pentru ${firm ? choiceName(firm, s.companies) : s.co}? ${result}`,
      yes: "Confirmă decontarea" }} />;
}

function details(r: Settlement, today: string) {
  if (r.status === "collected") return r.human_confirmed ? "Decontare confirmată." : "Decontare confirmată automat, pe baza raportului și a extrasului.";
  if (r.status === "withdrawn") return "Raport retras.";
  if (r.can_confirm && r.credit) {
    const source = r.error === "mail_confirmation_required" ? "Verifică raportul primit prin e-mail." : "Verifică încasarea din extras.";
    return `${source} În cont au intrat ${lei(r.credit.amount)} ${curOf(r.credit.currency)} pe ${dm(r.credit.date, today)}.`;
  }
  const reasons: Record<string, string> = {
    statement_unavailable: "Extrasul încărcat nu poate fi citit. Verifică fișierul și încarcă-l din nou.",
    statement_changed: "Extrasul s-a schimbat. Verifică încasarea înainte să confirmi.",
    credit_unavailable: "Cardul din extras nu este asociat firmei. Verifică titularul cardului.",
    invoice_changed: "O factură s-a schimbat. Verifică facturile din raport.",
    report_changed: "Raportul s-a schimbat între timp. Verifică liniile înainte de confirmare.",
    confirmation_refused: "Decontarea nu a fost confirmată. Verifică din nou încasarea din extras.",
    report_unavailable: "Raportul nu mai este disponibil pentru confirmare.",
    credit_used: "Încasarea din extras este deja asociată cu altă operațiune.",
    competing_reports: "Mai multe rapoarte indică aceeași încasare. Retrage raportul greșit.",
    wrong_company: "Raportul și extrasul sunt pentru firme diferite.",
    invalid_report: "Raportul nu poate fi citit. Retrage-l și încarcă raportul corect.",
  };
  if (r.failed_line) return `Linia ${r.failed_line}: ${lineError(r)}`;
  if (r.error === "credit_missing_or_ambiguous" && r.candidate) {
    if (r.candidate.amount === r.net) return "Suma coincide, dar încasarea nu poate fi asociată cu certitudine. Verifică extrasul.";
    return `Suma netă din raport este de ${lei(r.net)} ${curOf(r.currency)}. Cea mai apropiată încasare este de ${lei(r.candidate.amount)} ${curOf(r.candidate.currency)} pe ${dm(r.candidate.date, today)}, de la ${r.candidate.payer}.`;
  }
  if (r.error === "credit_missing_or_ambiguous") return "Nu s-a identificat încasarea. Verifică extrasul din ziua raportului și din următoarele 14 zile.";
  return reasons[r.error || ""] || "Verifică raportul și încasarea din extras.";
}

/** Why a report line names no single open invoice, with the value it carries when this page of lines has it. */
function lineError(r: Settlement) {
  const line = r.lines.find((l) => l.position === r.failed_line), error = r.error ?? "";
  if (error.endsWith("adjustment")) return "este o rambursare sau o ajustare. Verific-o manual.";
  if (error.endsWith("awb_unknown")) return `${line?.awb ? `AWB ${line.awb}` : "AWB-ul"} nu corespunde niciunei comenzi.`;
  if (error.endsWith("order_unknown")) return `${line?.order ? `comanda ${line.order}` : "comanda"} nu există în comenzile firmei.`;
  if (error.endsWith("invoice_missing_or_ambiguous")) return !line?.reference ? "factura nu poate fi găsită."
    : line.awb || line.order ? `factura ${line.reference} nu există, apare de mai multe ori sau nu e a acestei comenzi.`
      : `factura ${line.reference} nu există sau numărul apare la mai multe facturi.`;
  return error.endsWith("invalid_invoice") ? "factura are date nevalide." : "factura nu este deschisă sau suma diferă.";
}

export function SettlementSheet({ id, onClose }: { id: string; onClose: () => void }) {
  return <DetailSheet kind="settlement" id={id} onClose={onClose}><SettlementBody id={id} onClose={onClose} /></DetailSheet>;
}

function SettlementBody({ id, onClose }: { id: string; onClose: () => void }) {
  const s = useCompany();
  const r = s.settlements!.find((x) => x.id === id)!;
  const manage = useCan("manage_firms") && s.can_manage_companies;
  const tx = useDetail().settlement_tx;
  const missing = r.error === "statement_unavailable" || (r.error === "credit_missing_or_ambiguous" && !r.candidate);
  return <Sheet label="Decontare" cls={SHEET_SHAPES.settlement.cls} onClose={onClose}>
    <CloseX onClose={onClose} />
    <SheetHead title="Decontare" sub={<span className="font-normal text-muted">{r.partner ? <L to={{ co: s.co, p: r.partner }}>{r.payer.name}</L> : r.payer.name}</span>} />
    <Panel>
      <p className="mt-0 mb-2 text-sm text-muted">Total net</p>
      <div className={amountStyle}>{lei(r.net)} <span className="cur">{curOf(r.currency)}</span></div>
      <p className="mt-2 mb-0 text-sm text-muted">{nOf(r.invoice_count, "o factură", "facturi")}</p>
    </Panel>
    <Panel className="my-4">
      <dl className={`${detailListStyle} grid-cols-[max-content_minmax(0,1fr)]! text-right tabular-nums [&_dt]:text-left`}>
        <dt>Data raportului</dt><dd>{dm(r.date, s.today)}</dd>
        {r.reference && <><dt>Referință</dt><dd>{r.reference}</dd></>}
        <dt>Total brut</dt><dd>{lei(r.gross)} {curOf(r.currency)}</dd>
        <dt>Comision</dt><dd>{lei(r.fee)} {curOf(r.currency)}</dd>
      </dl>
      <p className="m-0 pt-4 text-sm leading-relaxed">{details(r, s.today)}</p>
      {tx ? <p className="m-0 pt-2"><L to={{ co: s.co, tx }} className="font-semibold text-ink underline">Vezi tranzacția</L></p>
        : missing && manage ? <Actions><L to={{ co: s.co, tab: "tranzactii" }} at="incarca-extras" className="btn g">Încarcă extrasul</L></Actions> : null}
    </Panel>
    <div className={sectionHeadingStyle}><h3 className="m-0 text-base font-semibold">Facturile din raport</h3></div>
    <Panel padded={false}>
      <DetailPages />
      <ul className="m-0 list-none divide-x-0 divide-y divide-solid divide-line p-0">
        {r.lines.map((line) => <li className="flex items-start justify-between gap-4 p-4 text-sm leading-relaxed" key={line.position}>
          <span className="min-w-0 wrap-anywhere">{line.invoice ? <L to={{ co: s.co, iss: line.invoice }}>Factura {line.reference || line.order || line.awb || "emisă"}</L> : line.reference || line.awb || line.order || "Ajustare"}</span>
          <span className="shrink-0 tabular-nums">{lei(line.gross)} {curOf(r.currency)}</span>
        </li>)}
      </ul>
    </Panel>
    {r.can_confirm && r.credit && <Actions><Confirm r={r} /></Actions>}
    {(!r.can_confirm || r.error === "mail_confirmation_required") && r.status === "pending" && <Actions><Act action="settlement-withdraw" body={{ id: r.id }}
      label="Retrage raportul" cls="btn g" confirm={{
        text: `Retragi raportul ${r.reference ? r.reference + " " : ""}din ${dm(r.date, s.today)} de la ${r.payer.name}? Celelalte rapoarte în așteptare se verifică din nou. Unele încasări se pot confirma automat.`,
        yes: "Retrage raportul", danger: true,
      }} /></Actions>}
  </Sheet>;
}
