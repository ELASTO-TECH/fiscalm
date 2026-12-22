"""Which bank lines an invoice from before the firm's start (fiscalm.history) explains.

An old invoice is never settled, owed or marked paid: this only says what an old payment or collection was for, each time
Tranzacții is read, and writes nothing. It follows the statement matchers: the line must fit exactly one of all the
invoices and payments the firm knows, and that one is in history (efactura.rivals, issued._Pool). An invoice two lines
fit explains neither, and a line that names an invoice fiscalm doesn't have waits for that one.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from decimal import Decimal

from fiscalm import history
from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura
from fiscalm.invoicing import issued
from fiscalm.ledger import Ledger

# "factura 3384", "FF nr. 3384", "fact. seria AB 3384": an invoice named by any number
_NAMED = re.compile(r"\b(?:FACT\w*|FCT|FF|INVOICE)\b\W*(?:(?:SERIA|NR|NUMAR\w*)\b\W*)*(?:[A-Z]{1,6}\W*)?\d{3}")


def explained(L: Ledger, company: str, lines: dict[str, statements.Tx]) -> dict[str, str]:
    """The history invoice ("history:<sha>") each of these unexplained lines (by its key) paid or collected."""
    found = _paid(L, company, lines) | _collected(L, company, lines)
    fits = Counter(found.values())
    return {key: ident for key, ident in found.items() if fits[ident] == 1}


def _of_an_old_sum(old: list[dict], lines: dict[str, statements.Tx], direction: str) -> dict[str, statements.Tx]:
    """The lines of an old invoice's exact amount: the rest needs no candidate read for it."""
    sums = {(Decimal(r["total"]), r["currency"]) for r in old}
    return {
        key: t
        for key, t in lines.items()
        if t.direction == direction
        and ((t.amount, t.currency) in sums or (abs(t.orig_amount or Decimal(0)), t.orig_currency) in sums)
    }


def _paid(L: Ledger, company: str, lines: dict[str, statements.Tx]) -> dict[str, str]:
    old = {r["message_id"]: r for r in history.rivals(L, company, "received")}
    due = _of_an_old_sum(list(old.values()), lines, "debit")
    if not due:
        return {}
    out, rivals = {}, efactura.rivals(L, company)
    for key, t in due.items():
        fits = rivals(t)
        ident = next(iter(fits))[1] if len(fits) == 1 else ""
        if ident in old and _pays(old[ident], t, rivals.named(t)):
            out[key] = ident
    return out


def _pays(r: dict, t: statements.Tx, named: set[str]) -> bool:
    """The debit names the invoice, or names no other and shows its supplier; by the amount alone, on about its day."""
    if efactura._idents(r["number"]) & named:
        return True
    if _names_another(r["number"], t):
        return False
    away = abs((t.date - date.fromisoformat(r["issue_date"])).days)
    return efactura._fits(r, t) != "amount" or away <= efactura.EARLY_DAYS


def _names_another(number: str, t: statements.Tx) -> bool:
    """The debit, which doesn't name this invoice, names some invoice: by a word for one, or by this one's series."""
    text = efactura._BANK_FIELDS.sub(" ", t.description).upper()
    series = re.sub(r"[^A-Z]", "", re.split(r"\d", number.upper())[0])
    own = r"(?<![A-Z0-9])" + r"[^A-Z0-9]{0,2}".join(series) + r"[^A-Z0-9]{0,2}\d"
    return bool(_NAMED.search(text) or series and re.search(own, text))


def _collected(L: Ledger, company: str, lines: dict[str, statements.Tx]) -> dict[str, str]:
    old = {r["message_id"]: r for r in history.rivals(L, company, "issued")}
    due = _of_an_old_sum(list(old.values()), lines, "credit")
    if not due:
        return {}
    out, pool = {}, issued._Pool(L, company, set())
    for key, t in due.items():
        fits = pool.candidates(t, ())
        ident, how = (fits[0][0]["message_id"], fits[0][1]) if len(fits) == 1 else ("", "")
        shown = how in (*issued.CLIENT_PROOF, "ref")
        if ident in old and shown and (ident in pool.named(t)[0] or not pool.unknown_ref(t)):
            out[key] = ident
    return out
