"use client";
import { cents, curOf, fromCents, lei } from "@/lib/format";
import type { Invoice } from "@/lib/types";
import { SheetHead } from "./Sheets";
import { Summary } from "./ui";

export const SELECTION_CHANGED = "Datele de plată s-au schimbat. Verifică din nou facturile în listă.";

/** "1.626,50 lei", "120,00 lei + 20,00 EUR": what the chosen invoices still have to be paid, by currency. */
export function totalOf(list: Invoice[]): string {
  const by = new Map<string, bigint>();
  for (const r of list) by.set(curOf(r.currency), (by.get(curOf(r.currency)) ?? 0n) + cents(r.left));
  return [...by].map(([cur, c]) => `${lei(fromCents(c))}\u00a0${cur}`).join(" + ");
}

export const invoiceLabel = (r: Invoice) => `${r.supplier}, nr. ${r.number}`;

/** Check the same invoices and net amounts shown in the selection bar, even across pages. */
export function PaymentSelection({ title, invoices }: { title: string; invoices: Invoice[] }) {
  const total = totalOf(invoices);
  const one = invoices.length === 1;
  return <>
    <SheetHead title={title} sub={one ? `${invoiceLabel(invoices[0])}, ${total}` : total} />
    {!one && <details className="-mt-3 mb-3">
      <Summary>Facturi alese ({invoices.length})</Summary>
      <ul className="m-0 list-none p-0 text-sm">
        {invoices.map(r => <li key={`${r.company}:${r.id}`} className="flex flex-wrap justify-between gap-x-3 border-0 border-b border-solid border-line py-2">
          <span className="min-w-0 wrap-anywhere">{invoiceLabel(r)}</span>{" "}
          <b className="ml-auto text-right font-semibold whitespace-nowrap tabular-nums">{lei(r.left)} {curOf(r.currency)}</b>
        </li>)}
      </ul>
    </details>}
  </>;
}
