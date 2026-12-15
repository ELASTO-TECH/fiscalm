import { cents, fromCents } from "./format";
import type { InvoiceLine } from "./types";

/** The price a person types on a line: the amount with VAT on a line priced with VAT (a shop order's), else the net. */
export const linePrice = (l: InvoiceLine) => l.gross_unit_price ?? l.unit_price;

/** A decimal as the engine reads it ("12,5", "3.25"), scaled to an integer: null for anything else. */
export function invoiceDecimal(v: string): { n: bigint; scale: number } | null {
  const m = v.trim().match(/^([+-]?)(\d*)(?:[.,](\d*))?$/);
  if (!m || !(m[2] + (m[3] ?? ""))) return null;
  const fraction = m[3] ?? "";
  if (fraction.length > 12 || m[2].replace(/^0+/, "").length > 16) return null;
  const n = BigInt((m[2] || "0") + fraction);
  if (n > 10n ** BigInt(15 + fraction.length)) return null;
  return { n: m[1] === "-" ? -n : n, scale: fraction.length };
}

/** n / 10^scale rounded half away from zero to cents, as the engine's ROUND_HALF_UP does. */
function toCents(n: bigint, scale: number): bigint {
  if (scale <= 2) return n * 10n ** BigInt(2 - scale);
  const d = 10n ** BigInt(scale - 2);
  const q = (n < 0n ? -n : n) * 2n + d;
  const r = q / (2n * d);
  return n < 0n ? -r : r;
}

type LiveTotals = { net: string; total: string; byVat: { category: string; rate: string; vat: string }[] };

/** The totals of the lines on screen, in exact decimals, for display only: each line's net rounded to cents, VAT per
 * category and rate on the sum of its nets. Null when a line can't be read, or its price includes VAT (the engine's own
 * rounding then applies): the engine computes the invoice's totals again when it saves. */
export function liveTotals(lines: InvoiceLine[]): LiveTotals | null {
  const groups = new Map<string, { category: string; rate: string; net: bigint }>();
  for (const l of lines) {
    const q = invoiceDecimal(l.quantity || "0"), p = invoiceDecimal(l.unit_price || "0"), r = invoiceDecimal(l.vat_rate || "0");
    if (!q || !p || !r || l.gross_unit_price !== undefined) return null;
    while (r.scale > 0 && r.n % 10n === 0n) [r.n, r.scale] = [r.n / 10n, r.scale - 1]; // "21.00" is "21"
    const key = `${l.vat_category} ${r.n}e-${r.scale}`;
    const g = groups.get(key) ?? { category: l.vat_category, rate: l.vat_rate, net: 0n };
    g.net += toCents(q.n * p.n, q.scale + p.scale);
    groups.set(key, g);
  }
  let net = 0n, vat = 0n;
  const byVat = [...groups.values()].map((g) => {
    const r = invoiceDecimal(g.rate)!;
    const v = toCents(g.net * r.n, r.scale + 4); // net in cents × rate %, back to cents
    net += g.net;
    vat += v;
    return { category: g.category, rate: g.rate, vat: fromCents(v) };
  });
  return { net: fromCents(net), total: fromCents(net + vat), byVat };
}

/** Issued lines keep their price mode per VAT group. Round each VAT-inclusive line once,
 * then add the net-priced groups with their VAT. The saved net price can be stale during an edit. */
export function editedTotal(lines: InvoiceLine[]): string | null {
  const net: InvoiceLine[] = [];
  let gross = 0n;
  for (const l of lines) {
    if (l.gross_unit_price === undefined) {
      net.push(l);
      continue;
    }
    const q = invoiceDecimal(l.quantity), p = invoiceDecimal(l.gross_unit_price);
    if (!q || !p) return null;
    gross += toCents(q.n * p.n, q.scale + p.scale);
  }
  const sum = liveTotals(net);
  return sum && fromCents(cents(sum.total) + gross);
}
