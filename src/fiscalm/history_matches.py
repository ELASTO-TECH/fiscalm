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
from functools import lru_cache

from fiscalm import companies, history
from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura
from fiscalm.efactura.credits import credit_number
from fiscalm.invoicing import issued
from fiscalm.ledger import Ledger

# In a line's text as issued._norm writes it: the words before an invoice's number, then a number of any series, after
# at most two other words ("FACTURA ENERGIE 3384") but no date's ("FACTURA DIN 14 09 2026").
_SAYS = r"(?<![A-Z0-9])(?:FACT(?:UR[A-Z]*)?|FCT|FF|FV|F|INV|INVOICE)(?![A-Z]) ?(?:(?:SERIA|SERIE|NR|NO|NUMAR[A-Z]*) ?)*"
_NAMES_ONE = re.compile(_SAYS + r"(?:(?!(?:DIN|LUNA|DATA)\b)[A-Z]+ ){0,2}(?!(?:DIN|LUNA|DATA)\b)[A-Z]* ?\d")
_SEVERAL = re.compile(r"\b(?:FACTURI|FACTURILE|FACTURILOR|INVOICES)\b")
# What a bank writes of its own: a tax id, BT's reference, the bank's BIC and its own reference ("/RFB/123").
_BANK = re.compile(
    r"\b(?:C\W?I\W?F|C\W?U\W?I)\W{0,3}(?:RO\W?)?\d+|\bBTGO\W{0,2}F\d+|\b[A-Z]{4}RO\d\d\b|/RFB/\W{0,2}\d+"
)
_CODE = re.compile(r"(?<![A-Z0-9])(?!(?:RO|NR|OP)\W?\d)[A-Z]{1,6}[-/]?\d+(?![A-Z0-9])")  # "ALT-100", maybe a number
_NO_SERIES = "PLATA|PLATI|OP|LA|DIN|DE|RON|LEI|LUNA|DATA|IAN|FEB|MAR|APR|MAI|IUN|IUL|AUG|SEPT?|OCT|N[OE]I|DEC"
_WORD = rf"(?!(?:{_NO_SERIES})\b)[A-Z]{{1,6}}"  # before a number: maybe its series
# Right before or after an invoice's number: another one ("FZ 100 SI 101", "FZ 100 / ALT 101").
_BEFORE = re.compile(rf"(?<![A-Z0-9]){_WORD} \d+(?: (?:SI|PLUS))? $")
_AFTER = re.compile(rf" (?:(?:SI|PLUS) (?:[A-Z]+ ?)?|{_WORD} )\d")

# A line that may have paid or collected the same invoice as another is at most this many days before it.
APART = max(efactura.EARLY_DAYS + efactura.LATE_DAYS, issued.COLLECT_DAYS_BEFORE + issued.COLLECT_DAYS_AFTER)


def explained(L: Ledger, company: str, lines: dict[str, statements.Tx], free: Collection[str]) -> dict[str, dict]:
    """The history invoice (a history.rows row) each of the `free` lines paid or collected, by the line's key. `lines`:
    every line nothing explains yet, these among them, whatever its day: any may be the one an invoice was settled by."""
    known = history.rows(L, company)
    old = {f"history:{r['xml_sha']}": r for r in known if r["doc_type"] == "invoice"}
    sums = {(r["direction"], Decimal(r["total"]), r["currency"]) for r in old.values()}
    due = {key: t for key, t in lines.items() if _sizes(t) & sums}  # the rest needs no candidate read for it
    fits = _paid(L, company, due) | _collected(L, company, due)
    said = {key: {i: _said(due[key], old[i]["number"]) for i in found if i in old} for key, found in fits.items()}
    claims = Counter(ident for found in fits.values() for ident in found)  # by a line that names another one too
    named = Counter(ident for names in said.values() for ident, how in names.items() if how == "this")
    notes = _credit_notes(L, company, known) if claims else []
    out = {}
    for key in fits.keys() & set(free):
        this = [ident for ident, how in said[key].items() if how == "this"]
        found = [i for i in fits[key] if i in this or i not in old] if this else list(fits[key])
        if not this and "another" in said[key].values():
            continue  # it is for an invoice fiscalm doesn't have, whatever else it fits
        r = old.get(found[0]) if len(found) == 1 else None
        alone = r and (named if this else claims)[found[0]] == 1
        if alone and (this or _proved(r, due[key], fits[key][found[0]])) and not _reversed(r, due[key], notes):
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
    free, rivals = efactura.free_debit(L, company, unsettled=debits), efactura.rivals(L, company)
    received = {r["message_id"]: r for r in history.rivals(L, company, "received")}
    return {
        key: {ident: efactura._fits(received[ident], t) if ident in received else "" for _, ident in rivals(t)}
        for key, t in debits.items()
        if free(t)
    }


def _collected(L: Ledger, company: str, lines: dict[str, statements.Tx]) -> dict[str, dict[str, str]]:
    """Every invoice each credit fits, and how; none for the firm's own money. One that names an invoice the firm has by
    its whole number fits no other, and one that shows a client fits another client's only by its number."""
    own = companies.get(company, L=L).own_ibans
    credits = {key: t for key, t in lines.items() if t.direction == "credit" and t.counterparty_iban not in own}
    if not credits:
        return {}
    pool, out = issued._Pool(L, company, set()), {}
    old = {r["message_id"]: r for r in history.rivals(L, company, "issued")}
    for key, t in credits.items():
        names, kind = pool.named(t)
        fits = {r["message_id"]: how for r in pool.rows if (how := pool.fits(r, t))}
        fits = {i: how for i, how in fits.items() if kind != "series" or i in names}
        named = {i for i in fits if i in old and _said(t, old[i]["number"]) == "this"}
        out[key] = {i: how for i, how in fits.items() if how != "other" or i in named}  # "other": shows another client
    return out


@lru_cache(maxsize=4096)
def _text(description: str) -> tuple[str, tuple[str, ...]]:
    """A line's text without the bank's own fields and the codes in it, as issued._norm writes them."""
    raw = description.upper()
    for own in (efactura._BANK_FIELDS, _BANK):
        raw = own.sub(lambda m, said=raw: m[0] if _numbers_one(said[: m.start()], m[0]) else " ", raw)
    return issued._norm(raw), tuple(map(issued._norm, _CODE.findall(raw)))


def _numbers_one(before: str, field: str) -> bool:
    """What reads as a bank's own field is an invoice's number: after the word for one ("factura TID 101"), or written
    as one ("REF-101")."""
    return bool(re.match(r"[A-Z]+-\d", field) or re.search(_SAYS + "$", issued._norm(before) + " "))


def _said(t: statements.Tx, number: str) -> str:
    """What the line's text says of the invoice `number`: "this" is the only one it names, it names "another" (or
    several), or nothing ("")."""
    return _names(number, *_text(t.description or t.title or ""))


def _names(number: str, text: str, codes: tuple[str, ...]) -> str:
    series, digits = map(_spaced, re.fullmatch(r"([A-Z ]*)(.*)", issued._norm(number)).groups())
    own = rf"(?<![A-Z0-9]){series} ?" if series else _SAYS
    this = re.compile(rf"(?:{_SAYS}(?:{own})?|{own}){digits}(?![A-Z0-9])")
    found = this.search(text) if digits else None
    rest = this.sub(" ", text) if found else text
    another = _NAMES_ONE.search(rest) or (series and re.search(rf"{own}\d", rest))
    another = another or any(not this.fullmatch(code) for code in codes)
    if not found:  # its digits after another word may be another series ("ALT 100" is not FZ 100)
        other = digits and re.search(rf"(?<![A-Z0-9]){_WORD} {digits}(?![A-Z0-9])", text)
        return "another" if another or other else ""
    several = _SEVERAL.search(text) or _BEFORE.search(text[: found.start()]) or _AFTER.match(text[found.end() :])
    return "another" if another or several else "this"


def _proved(r: dict, t: statements.Tx, how: str) -> bool:
    """The line shows the invoice's supplier or client; a debit that shows nobody, on about its day."""
    if t.direction == "credit":
        return how in issued.CLIENT_PROOF
    return how != "amount" or abs((t.date - date.fromisoformat(r["issue_date"])).days) <= efactura.EARLY_DAYS


def _spaced(part: str) -> str:
    """A pattern for part of an invoice's number: a bank breaks a long text anywhere, even inside it, and zeros before a
    number may be left out, or typed as the letter O."""
    runs = re.findall(r"[A-Z]+|\d+", part)
    spaced = [("0*" if n.isdigit() else "") + " ?".join(n.lstrip("0") or "0") for n in runs]
    return " ?".join(spaced).replace("0", "[0O]")


def _credit_notes(L: Ledger, company: str, known: list[dict]) -> list[tuple]:
    """(direction, currency, day, reference, party, sum) of every credit note, in history or tracked. The reference is
    the number of an invoice the firm has, else "": what a note writes otherwise names none for sure."""
    rows = [(r["direction"], r, r["party_tax_id"] or r["party_cui"]) for r in known]
    rows += [("issued", r, r["client_cui"]) for r in L.issued_rows(company=company)]
    rows += [("received", r, r["supplier_tax_id"] or r["supplier_cui"]) for r in L.efactura_rows(company=company)]
    numbers = {credit_number(r["number"]) for _, r, _ in rows if r["doc_type"] == "invoice"} - {""}
    return [
        (way, r["currency"], r["issue_date"] or "", ref if ref in numbers else "", _digits(party), total)
        for way, r, party in rows
        if r["doc_type"] == "credit_note" and r["total"]
        for ref, total in [(credit_number(r["billing_ref"]), abs(Decimal(r["total"])))]
    ]


def _digits(tax_id: str | None) -> str:
    return re.sub(r"\D", "", tax_id or "")


def _reversed(r: dict, t: statements.Tx, notes: list[tuple]) -> bool:
    """A credit note of its party, dated from the invoice's day to the line's, names it, or names none and has its sum."""
    party, number = _digits(r["party_tax_id"] or r["party_cui"]), credit_number(r["number"])
    return any(
        (way, currency) == (r["direction"], r["currency"])
        and r["issue_date"] <= day <= t.date.isoformat()
        and (who == party or not (who and party))
        and (ref == number if ref else total == Decimal(r["total"]))
        for way, currency, day, ref, who, total in notes
    )
