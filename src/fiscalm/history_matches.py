"""Which bank lines an invoice from before the firm's start (fiscalm.history) explains.

An old invoice is never settled, owed or marked paid: this only says what an old payment or collection was for, each time
Tranzacții is read, and writes nothing. It follows the statement matchers (efactura.rivals, issued._Pool): the line fits
exactly one of all the invoices and payments the firm knows, that one is in history, and no other line fits it too. A
line that names an invoice fiscalm doesn't have waits for that one, and an invoice a credit note reversed before the line
explains nothing.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection
from datetime import date
from decimal import Decimal

from fiscalm import companies, history
from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura
from fiscalm.invoicing import issued
from fiscalm.ledger import Ledger

# In a line's text as issued._norm writes it: the words before an invoice's number, then a number of any series, after
# at most two other words ("FACTURA ENERGIE 3384") but no date's ("FACTURA DIN 14 09 2026").
_SAYS = r"(?<![A-Z0-9])(?:FACT[A-Z]*|FCT|FF|FV|INV|INVOICE) ?(?:(?:SERIA|SERIE|NR|NO|NUMAR[A-Z]*) ?)*"
_NAMES_ONE = re.compile(_SAYS + r"(?:(?!(?:DIN|LUNA|DATA)\b)[A-Z]+ ){0,2}(?!(?:DIN|LUNA|DATA)\b)[A-Z]* ?\d")
_TAX_IDS = re.compile(r"\b(?:C ?I ?F|C ?U ?I) (?:RO ?)?\d+")


def explained(L: Ledger, company: str, lines: dict[str, statements.Tx], free: Collection[str]) -> dict[str, dict]:
    """The history invoice (a history.rows row) each of the `free` lines paid or collected, by the line's key. `lines`:
    every line nothing explains yet, these among them: any of them may be the one an invoice was settled by."""
    known = history.rows(L, company)
    old = {f"history:{r['xml_sha']}": r for r in known if r["doc_type"] == "invoice"}
    sums = {(r["direction"], Decimal(r["total"]), r["currency"]) for r in old.values()}
    due = {key: t for key, t in lines.items() if _sizes(t) & sums}  # the rest needs no candidate read for it
    fits = {}
    for key, found in (_paid(L, company, due) | _collected(L, company, due)).items():
        said = {ident: _names(old[ident]["number"], due[key]) for ident in found if ident in old}
        if "another" in said.values() and "this" not in said.values():
            continue  # it is for an invoice fiscalm doesn't have, whatever else it fits
        fits[key] = {ident: said.get(ident) or how for ident, how in found.items() if said.get(ident) != "another"}
    claims = Counter(ident for found in fits.values() for ident in found)
    notes = _credit_notes(L, company, known) if claims else []
    out = {}
    for key, found in fits.items():
        ident, how = next(iter(found.items())) if len(found) == 1 else ("", "")
        r = old.get(ident)
        if r and key in free and claims[ident] == 1 and _proved(r, due[key], how) and not _reversed(r, due[key], notes):
            out[key] = r
    return out


def _sizes(t: statements.Tx) -> set[tuple[str, Decimal, str | None]]:
    way = "received" if t.direction == "debit" else "issued"
    return {(way, t.amount, t.currency), (way, abs(t.orig_amount or Decimal(0)), t.orig_currency)}


def _paid(L: Ledger, company: str, lines: dict[str, statements.Tx]) -> dict[str, dict[str, str]]:
    """Every invoice and payment each debit fits, and how; none for what never pays one (efactura.free_debit)."""
    debits = {key: t for key, t in lines.items() if t.direction == "debit"}
    if not debits:
        return {}
    free, rivals = efactura.free_debit(L, company), efactura.rivals(L, company)
    received = {r["message_id"]: r for r in history.rivals(L, company, "received")}
    return {
        key: {ident: efactura._fits(received[ident], t) if ident in received else "" for _, ident in rivals(t)}
        for key, t in debits.items()
        if free(t)
    }


def _collected(L: Ledger, company: str, lines: dict[str, statements.Tx]) -> dict[str, dict[str, str]]:
    """Every invoice each credit fits, and how; none for the firm's own money."""
    own = companies.get(company, L=L).own_ibans
    credits = {key: t for key, t in lines.items() if t.direction == "credit" and t.counterparty_iban not in own}
    if not credits:
        return {}
    pool = issued._Pool(L, company, set())
    return {key: {r["message_id"]: how for r, how in pool.candidates(t, ())} for key, t in credits.items()}


def _names(number: str, t: statements.Tx) -> str:
    """What the line's text says of the invoice: "this" is the one it names, it names "another", or nothing ("")."""
    text = _TAX_IDS.sub(" ", issued._norm(efactura._BANK_FIELDS.sub(" ", t.description or t.title or "")))
    series, digits = map(_spaced, re.fullmatch(r"([A-Z ]*)(.*)", issued._norm(number)).groups())
    before = [_SAYS, *([rf"(?<![A-Z0-9]){series} ?"] if series else [])]
    if digits and any(re.search(rf"{words}{digits}(?![A-Z0-9])", text) for words in before):
        return "this"
    return "another" if _NAMES_ONE.search(text) or any(re.search(rf"{words}\d", text) for words in before) else ""


def _proved(r: dict, t: statements.Tx, how: str) -> bool:
    """The line names the invoice, or shows its supplier or client; a debit that shows nobody, on about its day."""
    if how == "this":
        return True
    if t.direction == "credit":
        return how in issued.CLIENT_PROOF
    return how != "amount" or abs((t.date - date.fromisoformat(r["issue_date"])).days) <= efactura.EARLY_DAYS


def _spaced(part: str) -> str:
    """A pattern for part of an invoice's number: a bank breaks a long text anywhere, even inside it, and zeros before a
    number may be left out."""
    runs = re.findall(r"[A-Z]+|\d+", part)
    return " ?".join(("0*" if n.isdigit() else "") + " ?".join(n.lstrip("0") or "0") for n in runs)


def _credit_notes(L: Ledger, company: str, known: list[dict]) -> list[tuple]:
    """(direction, currency, day, reference, party, sum) of every credit note, in history or tracked."""
    rows = [(r["direction"], r, r["party_tax_id"] or r["party_cui"]) for r in known]
    rows += [("issued", r, r["client_cui"]) for r in L.issued_rows(company=company)]
    rows += [("received", r, r["supplier_tax_id"] or r["supplier_cui"]) for r in L.efactura_rows(company=company)]
    return [
        (way, r["currency"], r["issue_date"], issued._ref(r["billing_ref"]), _digits(party), abs(Decimal(r["total"])))
        for way, r, party in rows
        if r["doc_type"] == "credit_note" and r["total"]
    ]


def _digits(tax_id: str | None) -> str:
    return re.sub(r"\D", "", tax_id or "")


def _reversed(r: dict, t: statements.Tx, notes: list[tuple]) -> bool:
    """A credit note dated by the line's day names the invoice, or names none and is its party's for the same sum."""
    party, day = _digits(r["party_tax_id"] or r["party_cui"]), t.date.isoformat()
    return any(
        (way, currency) == (r["direction"], r["currency"])
        and (issue_date or "") <= day
        and (ref == issued._ref(r["number"]) if ref else (who, total) == (party, Decimal(r["total"])))
        for way, currency, issue_date, ref, who, total in notes
    )
