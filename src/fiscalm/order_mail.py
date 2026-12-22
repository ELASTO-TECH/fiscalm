"""What one shop's order mail proves: which order it confirms and who invoices each amount of it.

Pure rules over a mail (mail.imap.texts) and an AI answer about it, no ledger. The answer is only a proposal: it is
kept when the mail itself bears out every part of it (order). Mails are untrusted: nothing here follows what one says.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from fiscalm import companies
from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura

BEFORE, AFTER = 10, 2  # days around the debit its order mail is dated
MAIL_MAX = 60_000  # characters; a longer mail is left out, never cut: a cut one may hide a charge
CHARGE = {
    "type": "object",
    "required": ["seller", "amount", "shop"],
    "properties": {"seller": {"type": "string"}, "amount": {"type": "string"}, "shop": {"type": "boolean"}},
}
_SITE = re.compile(
    r"(?<![\w.-])(?:www\.)?((?:[a-z0-9-]+\.)*[a-z0-9-]{3,}\.(?:ro|com|net|eu|org|shop|store|[a-z]{2}))(?!\.?[\w-])"
)
# an order's number as a mail introduces it; a mail without one (a newsletter, a ride's receipt) describes no order
_NUMBER = re.compile(r"(?i)(?:#|\bcomand\w*|\border\b)\D{0,20}\d{4}")
_DIGITS = r"(\d{1,3}(?:[ \u00a0.,]\d{3})+|\d+)\s?[.,](\d{2})"
_UNITS = {"RON": "lei|ron", "EUR": "eur|euro|€", "USD": r"usd|\$", "GBP": "gbp|£"}


def site(text: str | None) -> str:
    """The shop's host a line's merchant text names, whole ('PayU*eMAG.ro Bucuresti' -> 'emag.ro'), else ""."""
    named = _SITE.findall(re.sub(r"\.\s+ro\b", ".ro", (text or "").lower().replace("*", " ")))
    return named[0] if len(set(named)) == 1 else ""


def text(m: dict) -> str:
    return f"{m['subject']} {m['text']}"


def usable(m: dict, shop: str, company: str, r: dict, firms: dict[str, companies.Company]) -> bool:
    """A whole mail the shop itself sent (its authenticated domain is the host the bank names) around the debit, read
    for this firm and naming no other one, holding amounts that can add up to the debit."""
    said, away = text(m), (m["date"] - date.fromisoformat(r["date"])).days
    return bool(
        m["complete"]
        and not m.get("collides")
        and m["domain"] == shop
        and -BEFORE <= away <= AFTER
        and (m["firms"] == "all" or company in m["firms"])
        and len(m["text"]) <= MAIL_MAX
        and _NUMBER.search(said)
        and sum(v for _, v in amounts(said, r["currency"]) if v > 0) >= Decimal(r["amount"])
        and not any(k != company and (co.named_in(said) or co.tax_id_match(said)) for k, co in firms.items())
    )


def amounts(said: str, currency: str) -> list[tuple[int, Decimal]]:
    """Every amount the text writes in this currency, where it stands; negative when a minus sign touches it."""
    unit = _UNITS.get(currency, re.escape(currency.lower()))
    rx = re.compile(
        rf"(?i)(?P<minus>[-−])?(?<![\d.,])(?:(?<!\w)(?<!\d\s)(?P<unit>{unit})\s?)?(?P<low>[-−])?(?<![\d.,]){_DIGITS}(?!\d)"
        rf"(?P<after>\s?(?:{unit})(?!\w))?"
    )
    out = []
    for m in rx.finditer(said):
        if m["unit"] or m["after"]:
            whole, cents = m.groups()[3:5]
            value = Decimal(re.sub(r"\D", "", whole) + "." + cents)
            out.append((m.start(), -value if m["minus"] or m["low"] else value))
    return out


def names(said: str, number: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(number)}(?![A-Za-z0-9])", said) is not None


def rival(m: dict, number: str, r: dict) -> bool:
    """Another order of the shop could be the one the debit paid: a mail that writes its whole amount, not this order."""
    said = text(m)
    return not names(said, number) and any(v == Decimal(r["amount"]) for _, v in amounts(said, r["currency"]))


def order(answer: dict, m: dict, shop: str, r: dict) -> dict | None:
    """The answer as an order the mail really describes, or None. The mail writes its number and every seller; every
    charge is an amount of the mail in the debit's currency, beside its own seller's name (_beside) unless the shop
    itself invoices it, used no more often than written; all of them add up to the debit to the cent."""
    said, number = text(m), answer["order"].strip().lstrip("#")
    charges = [_charge(c) for c in answer["charges"]]
    if not charges or None in charges or not _is_number(number) or not names(said, number):
        return None
    parts: dict[str, list] = {}
    for name, seller, amount, _ in charges:
        part = parts.setdefault(name, [seller, Decimal(0)])
        part[1] += amount
    adds_up = sum(p[1] for p in parts.values()) == Decimal(r["amount"]) and all(p[1] > 0 for p in parts.values())
    if not adds_up or not _borne_out(charges, said, r["currency"]):
        return None
    return {
        "tx": r["id"],
        "company": r["company"],
        "shop": shop,
        "order": number,
        "mail": m["key"],
        "date": m["date"].isoformat(),
        "currency": r["currency"],
        "parts": [{"seller": s, "amount": f"{v:.2f}"} for s, v in parts.values()],
    }


def _is_number(number: str) -> bool:
    """An order's number: short, with digits, and nothing the bank text rules would mask (an IBAN, a card)."""
    return bool(
        re.fullmatch(r"[A-Za-z0-9-]{4,24}", number)
        and re.search(r"\d{4}", number)
        and statements.masked(number) == number
    )


def _charge(c: dict) -> tuple[str, str, Decimal, bool] | None:
    """(the seller's normal name, as written, amount, the shop invoices it); the amount plain or as the mail writes it
    ("2299.99", "2.299,99 Lei", "-20,00"). None for anything else."""
    seller = " ".join(c["seller"].split())
    m = re.fullmatch(rf"([-−]?)\s*{_DIGITS}\s*(?:{'|'.join(_UNITS.values())})?", c["amount"].strip(), re.I)
    name = efactura._norm(seller)
    if not m or not name or len(seller) > 80:
        return None
    return name, seller, Decimal(("-" if m[1] else "") + re.sub(r"\D", "", m[2]) + "." + m[3]), c["shop"] is True


def _borne_out(charges: list[tuple[str, str, Decimal, bool]], said: str, currency: str) -> bool:
    """Every charge is written, and every marketplace seller's beside its name, all on the same side of it. Only one
    firm is the shop: its fees and deliveries stand among the sellers' products, its name anywhere in the mail."""
    found = amounts(said, currency)
    used = Counter(amount for _, _, amount, _ in charges)
    shops = {name for name, _, _, shop in charges if shop}
    if len(shops) > 1 or any(name in shops and not shop for name, _, _, shop in charges):
        return False
    if any(n > _times(Counter(v for _, v in found), amount) for amount, n in used.items()):
        return False
    sides = _beside(said, {seller for _, seller, _, _ in charges}, found)
    if sides is None:
        return False
    sold = Counter((name, amount) for name, _, amount, shop in charges if not shop)
    return any(
        all(n <= _times(Counter(v for who, v in side if who == name), amount) for (name, amount), n in sold.items())
        for side in sides
    )


def _times(written: Counter[Decimal], amount: Decimal) -> int:
    """How often an amount is written; a discount (negative) also counts where the mail writes it without its minus."""
    return written[amount] + (written[-amount] if amount < 0 else 0)


def _beside(
    said: str, sellers: Iterable[str], found: list[tuple[int, Decimal]]
) -> tuple[list[tuple[str, Decimal]], ...] | None:
    """Each amount with the seller named last before it, and with the one named first after it; None when the mail
    doesn't write one of the sellers."""
    whole = [r"\W+".join(map(re.escape, re.findall(r"\w+", s))) for s in sorted(sellers, key=len, reverse=True)]
    marks = [(m.start(), efactura._norm(m[0])) for m in re.finditer(rf"(?i)(?<!\w)(?:{'|'.join(whole)})(?!\w)", said)]
    if {efactura._norm(s) for s in sellers} - {name for _, name in marks}:
        return None
    starts = [at for at, _ in marks]
    before = [(marks[n - 1][1], v) for at, v in found if (n := bisect_right(starts, at))]
    after = [(marks[n][1], v) for at, v in found if (n := bisect_right(starts, at)) < len(marks)]
    return before, after
