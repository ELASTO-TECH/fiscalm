"""Whose a card on the firm's statement is, when its own purchases show it: nobody is asked then.

A person's answer stands for good (Ledger.assign_card), so the proof is strong: at least PROOFS debits of the card each
paid an invoice made out to one of the installation's firms, to the exact amount, close to its day and with its
supplier's name on the line, and none of them fits an invoice of another firm.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date

from fiscalm import companies, history
from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura
from fiscalm.ledger import Ledger

PROOFS = 3
NEAR_DAYS = 5  # a card pays an invoice on about its day


def assign(L: Ledger) -> dict[str, str]:
    """Give each card without an owner to the firm its purchases show: {card: firm}."""
    free: dict[tuple[str, str], list[tuple[str, statements.Tx]]] = defaultdict(list)
    for r in L.db.execute(
        "SELECT s.tx_key, s.company, s.tx, json_extract(s.tx, '$.card_last4') AS card FROM statement_txs s "
        "WHERE s.direction='debit' AND card!='' AND NOT EXISTS (SELECT 1 FROM card_owners o "
        "WHERE o.company=s.company AND o.card=json_extract(s.tx, '$.card_last4'))"
    ):
        free[(r["company"], r["card"])].append((r["tx_key"], statements.Tx.from_dict(json.loads(r["tx"]))))
    if not free:
        return {}
    invoices = {co: _received(L, co) for co in companies.all(L)}
    out = {}
    for (company, card), lines in free.items():
        paid = {co: _paid([t for _, t in lines], rows) for co, rows in invoices.items()}
        shown = [co for co, fits in paid.items() if fits]
        # an invoice two of the debits could have paid proves neither, but it is another firm's all the same
        sure = {i for fits in paid[shown[0]] if len(fits) == 1 for i in fits} if len(shown) == 1 else ()
        if len(sure) >= PROOFS and L.assign_card(company, lines[0][0], shown[0]):
            out[card] = shown[0]
    return out


def _received(L: Ledger, company: str) -> list:
    rows = [r for r in L.efactura_rows(company=company) if (r["doc_type"] or "invoice") == "invoice"]
    return [r for r in [*rows, *history.rivals(L, company, "received")] if r["issue_date"] and r["total"]]


def _paid(txs: list[statements.Tx], invoices: list) -> list[set[int]]:
    """For each of the invoices some of the debits surely fit, which ones."""
    out = []
    for r in invoices:
        day = date.fromisoformat(r["issue_date"][:10])
        fits = {
            i
            for i, t in enumerate(txs)
            if abs((statements.bought_on(t) - day).days) <= NEAR_DAYS and efactura._fits(r, t) not in ("", "amount")
        }
        out += [fits] if fits else []
    return out
