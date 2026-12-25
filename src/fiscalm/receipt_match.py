"""Which receipt or foreign invoice (documents, recon._receipts) each card debit paid for.

A pair needs money that agrees and a merchant that doesn't disagree. Money: exactly what the document says a card paid,
in the currency the shop charged; or, when the bank states no original amount, that sum converted at the rate the
firm's own statements show for those days. Merchant: a word of the document's vendor on the bank's line, or what the
installation learned of the two names (merchants.known). The surest pairs are taken first, each document and each
debit once; a converted sum explains only when no document of another sum fits the debit too, and an exact amount whose
names say nothing only when it fits no other debit and no other document (AGENTS.md rule 2). What is left may be
proposed to a person, never explained.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import date
from decimal import Decimal
from functools import cache

from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura

MATCH_DAYS = 12  # a document is dated this close to its purchase
PARTLY_DAYS = 3  # a tip or partial charge is dated this close to its receipt
LATE_DAYS = 95  # a foreign subscription may be charged this long after its invoice (usage billing)
RATE_DAYS = 45  # a rate the statements show counts for purchases this close to it
RATE_OFF = Decimal("0.04")  # what a bank's own rate may differ by from one day, or card, to another
TIP = Decimal("1.25")  # a debit up to this many times its receipt: a tip added on the card
Said = Callable[[statements.Tx, str], bool | None]  # merchants.known: the line's merchant is this vendor, or isn't


def paid(receipt: dict) -> Decimal:
    """What a card paid of it: a receipt partly paid with vouchers by its card part (documents.card_amount)."""
    return Decimal(receipt.get("card_amount") or receipt["amount"])


def other_card(t: statements.Tx, receipt: dict) -> bool:
    """The debit and the receipt each name a card, and not the same one: the receipt is another purchase."""
    return bool(t.card_last4 and receipt["card_last4"] and t.card_last4 != receipt["card_last4"])


def rates(txs: Iterable[statements.Tx]) -> Callable[[str, str, date], Decimal | None]:
    """The rate a purchase in one currency was booked at in another, on about a day: the middle one of the three
    closest the statements show. None when they show none within RATE_DAYS."""
    seen: dict[tuple[str, str], list[tuple[date, Decimal]]] = defaultdict(list)
    for t in txs:
        amount, currency = t.charged
        if currency != t.currency and amount:
            seen[(currency, t.currency)].append((t.date, t.amount / abs(amount)))

    @cache
    def rate(currency: str, booked: str, day: date) -> Decimal | None:
        near = sorted((abs((day - on).days), value) for on, value in seen.get((currency, booked), ()))[:3]
        values = sorted(value for days, value in near if days <= RATE_DAYS)
        return values[len(values) // 2] if values else None

    return rate


class _Pairs:
    """Every pair of a debit and a document that may be one purchase, by how sure it is."""

    def __init__(self, txs: list[statements.Tx], receipts: list[dict], said: Said | None, rate: Callable):
        self.txs, self.receipts, self.said, self.rate = txs, receipts, said, rate
        self.named_one = cache(self._named)
        self.tx_days = [statements.bought_on(t).toordinal() for t in txs]
        self.doc_days = [date.fromisoformat(r["doc_date"]).toordinal() for r in receipts]
        self.doc_paid = [paid(r) for r in receipts]
        # an earlier document may be paid by a debit nobody sees
        self.first = date.fromordinal(min(self.tx_days)).isoformat()

    def _named(self, i: int, vendor: str) -> bool | None:
        """The debit's merchant is this vendor (True), is another one (False), or the names don't say."""
        t = self.txs[i]
        known = self.said(t, vendor) if self.said and vendor else None
        if known is not None:
            return known
        return True if vendor and efactura.name_on(vendor, f"{t.counterparty} {t.description or t.title}") else None

    def _non_exact_kind(self, t: statements.Tx, size: Decimal, doc_currency: str, days: int) -> str | None:
        amount, currency = t.charged
        if currency == doc_currency:
            if abs(days) <= PARTLY_DAYS and (size < amount <= size * TIP or amount < size):
                return "near"
            return None
        if self._converted(t, size, doc_currency):
            return "rate"
        if currency == t.currency and not self.rate(doc_currency, currency, t.date):
            return "near"
        return None

    def of(self, i: int, n: int) -> tuple[str, int] | None:
        """(how, days apart): "exact" money with the name, "late" too but long after, "rate" converted with the name,
        "amount" exact without a name, "near" the name and an amount that only a person can judge; else None."""
        t, r = self.txs[i], self.receipts[n]
        if other_card(t, r):
            return None
        days = self.tx_days[i] - self.doc_days[n]
        (amount, currency), size = t.charged, self.doc_paid[n]
        exact = (amount, currency) == (size, r["currency"])
        if t.category == statements.DOMESTIC and not (exact and self.named_one(i, r["vendor"] or "")):
            return None  # a transfer to a Romanian account: its invoice comes by e-Factura, unless this is surely it
        near = abs(days) <= MATCH_DAYS
        late = exact and currency != t.currency and MATCH_DAYS < days <= LATE_DAYS and r["doc_date"] >= self.first
        if not (near or late):
            return None
        if not exact:
            kind = self._non_exact_kind(t, size, r["currency"], days)
            return (kind, abs(days)) if kind and self.named_one(i, r["vendor"] or "") else None
        named = self.named_one(i, r["vendor"] or "")
        if named is False or late and not named:
            return None
        return ("late" if late else "exact" if named else "amount"), abs(days)

    def _converted(self, t: statements.Tx, size: Decimal, currency: str) -> bool:
        if t.charged != (t.amount, t.currency) or currency == t.currency:
            return False  # the bank says what the shop charged: only that amount is the document's
        rate = self.rate(currency, t.currency, t.date)
        return rate is not None and abs(t.amount - size * rate) <= t.amount * RATE_OFF

    def all(self) -> dict[str, list[tuple[int, int, int]]]:
        """how -> (days apart, debit, document). Only pairs whose money can agree are looked at: an exact sum by its
        amount, a same-currency partial or tip within PARTLY_DAYS, and a foreign document within MATCH_DAYS."""
        by_sum: dict[tuple[Decimal, str], list[int]] = defaultdict(list)
        by_day_cur: dict[tuple[int, str], list[int]] = defaultdict(list)
        by_day: dict[int, list[int]] = defaultdict(list)
        for n, r in enumerate(self.receipts):
            day, cur = self.doc_days[n], r["currency"]
            by_sum[(self.doc_paid[n], cur)].append(n)
            by_day_cur[(day, cur)].append(n)
            by_day[day].append(n)
        currencies = {r["currency"] for r in self.receipts}
        out = defaultdict(list)
        for i, t in enumerate(self.txs):
            day, (_, cur) = self.tx_days[i], t.charged
            cands = set(by_sum.get(t.charged, ()))
            for d in range(day - PARTLY_DAYS, day + PARTLY_DAYS + 1):
                cands.update(by_day_cur.get((d, cur), ()))
            if cur == t.currency and currencies - {cur}:
                for d in range(day - MATCH_DAYS, day + MATCH_DAYS + 1):
                    cands.update(by_day.get(d, ()))
            for n in sorted(cands):
                if found := self.of(i, n):
                    out[found[0]].append((found[1], i, n))
        return out


def unnamed(txs: list[statements.Tx], receipts: list[dict], rate: Callable) -> list[tuple[statements.Tx, dict]]:
    """The debits and documents whose money agrees while their names say nothing: what is worth asking who is who."""
    if not txs:
        return []
    anyone = _Pairs(txs, receipts, lambda t, vendor: True, rate).all()
    named = _Pairs(txs, receipts, None, rate).named_one
    found = sorted({(i, n) for how in ("exact", "rate", "late") for _, i, n in anyone[how]})
    return [(txs[i], receipts[n]) for i, n in found if named(i, receipts[n]["vendor"] or "") is None]


def match_receipts(
    txs: list[statements.Tx], receipts: list[dict], said: Said | None = None, rate: Callable | None = None
) -> dict[int, tuple[str, dict]]:
    """Map tx index -> (confidence, receipt row): "exact" explains the debit, "vendor" is only worth a question. `rate`:
    `rates` of more statements than `txs`."""
    if not txs:
        return {}
    pairs = _Pairs(txs, receipts, said, rate or rates(txs)).all()
    out: dict[int, tuple[str, dict]] = {}
    used: set[int] = set()

    def left(how: str) -> list[tuple[int, int, int]]:
        return sorted(p for p in pairs[how] if p[1] not in out and p[2] not in used)

    def take(i: int, n: int, how: str) -> None:
        out[i] = (how, dict(receipts[n]))
        used.add(n)

    def rivals(found: list[tuple[int, int, int]]) -> tuple[dict[int, set[int]], dict[int, set[int]]]:
        debits, documents = defaultdict(set), defaultdict(set)
        for _, i, n in found:
            debits[n].add(i)
            documents[i].add(n)
        return debits, documents

    def alone(found: list[tuple[int, int, int]], how: str) -> None:
        debits, documents = rivals(found)
        for _, i, n in found:
            if len(debits[n]) == len(documents[i]) == 1:
                take(i, n, how)

    def nearest(found: list[tuple[int, int, int]], how: str) -> None:
        for _, i, n in found:
            if i not in out and n not in used:
                take(i, n, how)

    nearest(left("exact"), "exact")  # the same shop, the same sum: the closest day first
    # a converted sum is only about the document's: equal ones, enough for every debit they fit, are as good as exact;
    # of different ones, or for more debits than there are, a person says
    debits, documents = rivals(left("rate"))
    sums = {i: {(paid(receipts[n]), receipts[n]["currency"]) for n in fit} for i, fit in documents.items()}
    enough = {i for i, fit in documents.items() if len(set().union(*(debits[n] for n in fit))) <= len(fit)}
    nearest([p for p in left("rate") if len(sums[p[1]]) == 1 and p[1] in enough], "exact")
    nearest(left("rate"), "vendor")
    alone(left("late"), "exact")
    alone(left("amount"), "exact")
    alone(left("near"), "vendor")
    return out


def _fits(t: statements.Tx, r: dict) -> bool:
    """A card debit of exactly what the receipt says a card paid, close to its day, on no other card of the firm."""
    near = abs((statements.bought_on(t) - date.fromisoformat(r["doc_date"])).days) <= MATCH_DAYS
    mine = bool(t.card_last4) and (r["wallet"] or not other_card(t, r))
    return mine and near and t.charged == (paid(r), r["currency"])


def wallet_matches(txs: dict[str, statements.Tx], receipts: list[dict]) -> dict[str, dict]:
    """The debits (by key) that the receipts of a phone or a watch paid: such a receipt prints a number of the
    wallet's own, so its card says nothing, and only a debit and a receipt that fit nobody else are a pair. `txs`: every
    debit no more than a receipt explains, and `receipts`: every one there is. match_receipts gives a receipt that fits
    two debits of its shop to the closest, so a debit or a receipt it already paired is a rival all the same."""
    found = {}
    for r in receipts:
        debits = [key for key, t in txs.items() if _fits(t, r)] if r["wallet"] else []
        if len(debits) == 1 and sum(_fits(txs[debits[0]], other) for other in receipts) == 1:
            found[debits[0]] = r
    return found


def receipt_may_fit(t: statements.Tx, receipts: list[dict], said: Said | None = None) -> bool:
    """A receipt could explain the debit, surely (match_receipts) or as one of several."""
    return any(_Pairs([t], receipts, said, rates([t])).all().values()) or any(_fits(t, r) for r in receipts)
