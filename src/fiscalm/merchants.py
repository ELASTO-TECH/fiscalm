"""Who the bank's merchant is: the AI's answers (ai_merchants) about one merchant text and one supplier name, kept so
each pair is asked about once. An answer is a name's proof, never money's: the matchers use it as if the bank had, or
had not, written the supplier's name, and still need the exact amount and a single candidate."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable

from fiscalm.bank import statements
from fiscalm.ledger import Ledger

KEPT = "merchants:"  # meta, by firm: {"MERCHANT|SUPPLIER": "same" | "different" | "unsure"}
Known = Callable[[statements.Tx, str], bool | None]


def words(text: str | None) -> str:
    """A merchant's words, without numbers: a till's, a phone's and a branch's number change from one line to the next."""
    plain = unicodedata.normalize("NFKD", statements.masked(text or "")).encode("ascii", "ignore").decode().upper()
    return " ".join(re.findall(r"[A-Z]+", plain))


def supplier_key(text: str | None) -> str:
    """A supplier's normalized identity, keeping distinguishing digits, Unicode letters, and mask markers."""
    plain = "".join(
        c for c in unicodedata.normalize("NFKD", statements.masked(text or "")) if not unicodedata.combining(c)
    )
    return " ".join(re.findall(r"[^\W_]+|•+[^\W_]*", plain)).upper()


def pair(t: statements.Tx, supplier: str | None) -> str | None:
    """The key of a line's merchant and a supplier; None when either has no name."""
    merchant, name = words(t.counterparty), supplier_key(supplier)
    return f"{merchant}|{name}" if len(merchant) >= 3 and len(name) >= 3 else None


def answers(L: Ledger, company: str) -> dict[str, str]:
    return json.loads(L.get_meta(KEPT + company) or "{}")


def keep(L: Ledger, company: str, found: dict[str, str]) -> None:
    with L.tx():
        L.set_meta(KEPT + company, json.dumps(answers(L, company) | found, ensure_ascii=False, sort_keys=True))


def known(L: Ledger, company: str) -> Known:
    """Whether a line's merchant is this supplier: True, False, or None when nobody was asked or it isn't clear.
    A masked supplier key (containing '•') never returns True because masking drops distinguishing digits."""
    kept = answers(L, company)

    def lookup(t: statements.Tx, supplier: str) -> bool | None:
        key = pair(t, supplier) or ""
        if "•" in key:
            return None
        return {"same": True, "different": False}.get(kept.get(key, ""))

    return lookup
