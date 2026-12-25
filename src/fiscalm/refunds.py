"""Money that came back: a payment nothing explains and the credit, or credits of one day, by which its merchant
returned exactly that sum. Said each time Tranzacții is read and written nowhere, as an old invoice is
(history_matches): both sides need no document, and a person may still explain them otherwise."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from fiscalm import companies, order_mail
from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura

BACK_DAYS = 60  # a merchant returns the money within these days


def pairs(free: dict[str, statements.Tx], own: frozenset[str]) -> list[tuple[str, list[str]]]:
    """(debit, its credits) among the `free` lines, by key: one credit of the debit's whole sum, or all the merchant's
    credits of one day together. A debit with two such answers, or a credit of two debits, stays as it was."""
    back: dict[tuple, list[str]] = defaultdict(list)
    for key, t in free.items():
        if t.direction == "credit":
            for who in _merchant(t, own):
                back[(who, t.currency)].append(key)
    found: dict[str, set[tuple[str, ...]]] = {}
    for key, t in free.items():
        if t.direction != "debit" or statements.pays_nothing(t):
            continue
        for who in _merchant(t, own):
            near = [c for c in back[(who, t.currency)] if 0 <= (free[c].date - t.date).days <= BACK_DAYS]
            found.setdefault(key, set()).update(_sums(near, free, t.amount))
    claims = defaultdict(int)
    for groups in found.values():
        for credit in {c for group in groups for c in group}:
            claims[credit] += 1
    return [
        (key, list(group))
        for key, groups in found.items()
        if len(groups) == 1 and all(claims[c] == 1 for group in groups for c in group)
        for group in groups
    ]


def _sums(credits: list[str], free: dict[str, statements.Tx], due: Decimal) -> set[tuple[str, ...]]:
    days = defaultdict(list)
    for c in credits:
        days[free[c].date].append(c)
    whole = {(c,) for c in credits if free[c].amount == due}
    return whole | {tuple(sorted(cs)) for cs in days.values() if len(cs) > 1 and sum(free[c].amount for c in cs) == due}


def _merchant(t: statements.Tx, own: frozenset[str]) -> set[str]:
    """What says who the other side is: its account (never one of the firm's), its site, or its whole name."""
    if companies.normalize_iban(t.counterparty_iban) in own:
        return set()
    keys = efactura.line_keys(t, own)
    return {f"{k} {v}" for k, v in keys.items() if k != "card"} | (
        {f"site {site}"} if (site := order_mail.site(t.counterparty)) else set()
    )
