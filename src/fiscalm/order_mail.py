"""What one shop's order mail proves: which order it confirms and who invoices each amount of it.

Pure rules over a mail (mail.imap.texts) and an AI answer about it, no ledger. The answer is only a proposal: it is
kept when the mail itself bears out every part of it (order). Mails are untrusted: nothing here follows what one says.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from decimal import Decimal
from itertools import product
from math import prod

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
# who sells what follows, up to the end of the line: "Produse vândute și livrate de X", "Sold by: X"
_SELLER = re.compile(
    r"(?i)\b(?:v[aâă]ndut\w*(?:\s+\S{2}\s+livrat\w*)?\s+de|sold(?:\s+and\s+(?:shipped|delivered))?\s+by|v[aâă]nz[aă]tor|seller)"
    r"\s*:?\s*([^\n]+)"
)
# what the words right before an amount call it; a charge with no such word is a product
_TOTAL = re.compile(r"(?i)\btotal\b\D{0,40}$")
_FEE = re.compile(
    r"(?i)\b(?:cost\w*|livrare\w*|transport\w*|curier\w*|procesare\w*|servicii\w*|tax[aăe]\w*|delivery|shipping|fees?|handling)\b"
    r"\D{0,40}$"
)
_SPLITS = 5000  # ways of giving the fees to the firms that are tried
_UNITS = {"RON": "lei|ron", "EUR": "eur|euro|€", "USD": r"usd|\$", "GBP": "gbp|£"}


def site(text: str | None) -> str:
    """The shop's host a line's merchant text names, whole ('PayU*eMAG.ro Bucuresti' -> 'emag.ro'), else ""."""
    named = _SITE.findall(re.sub(r"\.\s+ro\b", ".ro", (text or "").lower().replace("*", " ")))
    return named[0] if len(set(named)) == 1 else ""


def text(m: dict) -> str:
    return f"{m['subject']}\n{m['lines']}"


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
        and len(m["lines"]) <= MAIL_MAX
        and _NUMBER.search(said)
        and sum(v for _, _, v in amounts(said, r["currency"]) if v > 0) >= Decimal(r["amount"])
        and not any(k != company and (co.named_in(said) or co.tax_id_match(said)) for k, co in firms.items())
    )


def amounts(said: str, currency: str) -> list[tuple[int, int, Decimal]]:
    """Every amount the text writes in this currency, with where it starts and ends; negative when a minus sign
    touches it."""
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
            out.append((m.start(), m.end(), -value if m["minus"] or m["low"] else value))
    return out


def names(said: str, number: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(number)}(?![A-Za-z0-9])", said) is not None


def rival(m: dict, number: str, r: dict) -> bool:
    """Another order of the shop could be the one the debit paid: a mail that doesn't name this order, whose totals, or
    any charges written one after another, make its whole amount."""
    said, due = text(m), Decimal(r["amount"])
    if names(said, number):
        return False
    values = [v for _, _, v in amounts(said, r["currency"])]
    runs = (sum(values[i:j]) for i in range(len(values)) for j in range(i + 1, len(values) + 1))
    return sum(_totals(said, r["currency"])) == due or any(run == due for run in runs)


def order(answer: dict, m: dict, shop: str, r: dict) -> dict | None:
    """The answer as an order the mail really describes, or None: the mail writes its number and every firm, and its own
    totals are the debit to the cent, each firm's part included (_described)."""
    said, number, due = text(m), answer["order"].strip().lstrip("#"), Decimal(r["amount"])
    if not _is_number(number) or not names(said, number):
        return None
    parts = _parts(answer["charges"])
    if not parts or sum(p["amount"] for p in parts) != due or not _described(parts, said, shop, r["currency"], due):
        return None
    return {
        "tx": r["id"],
        "company": r["company"],
        "shop": shop,
        "order": number,
        "mail": m["key"],
        "date": m["date"].isoformat(),
        "currency": r["currency"],
        "parts": [{"seller": p["seller"], "amount": f"{p['amount']:.2f}"} for p in parts],
    }


def _parts(charges: list[dict]) -> list[dict] | None:
    """What each firm invoices, by its normal name: {name, seller (as written), amount, own (it is the shop)}. None for
    a charge that can't be read, a part that is nothing, a firm said to be the shop only sometimes, or two shops."""
    parts: dict[str, dict] = {}
    for c in map(_charge, charges):
        if c is None:
            return None
        name, seller, amount, own = c
        part = parts.setdefault(name, {"name": name, "seller": seller, "amount": Decimal(0), "own": own})
        if part["own"] != own:
            return None
        part["amount"] += amount
    out = list(parts.values())
    return out if all(p["amount"] > 0 for p in out) and sum(p["own"] for p in out) <= 1 else None


def _described(parts: list[dict], said: str, shop: str, currency: str, due: Decimal) -> bool:
    """The mail says these parts. A marketplace's mail names who sells what (_groups): the answer only decides who
    invoices each fee. A mail that names no seller is the shop's own sale, whole: its largest total is the debit."""
    if not all(_written(p["seller"], said) for p in parts):
        return False
    if not _SELLER.search(said):
        return [p["own"] for p in parts] == [True] and max(_totals(said, currency), default=None) == due
    brand = efactura._norm(shop.rsplit(".", 1)[0])  # how the shop's own goods name it, alone or in its legal name
    legal = {p["name"] for p in parts if p["own"] and f"{p['name']} ".startswith(brand + " ")}
    want = {None if p["own"] else p["name"]: p["amount"] for p in parts}
    return _borne_out(_groups(said, currency), want, {brand, efactura._norm(shop)} | legal)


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


def _written(seller: str, said: str) -> bool:
    words = r"\W+".join(map(re.escape, re.findall(r"\w+", seller)))
    return re.search(rf"(?i)(?<!\w){words}(?!\w)", said) is not None


def _label(said: str, since: int, at: int) -> str:
    """The words right before an amount, back to the one before it at most."""
    return said[max(since, at - 80) : at]


def _totals(said: str, currency: str) -> list[Decimal]:
    found, since = [], 0
    for start, end, value in amounts(said, currency):
        if _TOTAL.search(_label(said, since, start)):
            found.append(value)
        since = end
    return found


def _groups(said: str, currency: str) -> list[tuple[dict[str, Decimal], list[Decimal]]] | None:
    """What a marketplace's mail charges: up to each total it prints, (each named seller's products, the fees and
    discounts written with them). None unless every amount is accounted for: a product comes after its seller's name,
    and each total is what was written since the one before it, or since the start."""
    marks = [(m.start(), m.end(), None, efactura._norm(m[1])) for m in _SELLER.finditer(said)]
    marks += [(start, end, value, "") for start, end, value in amounts(said, currency)]
    groups, before, since = [], Decimal(0), 0
    sold: dict[str, Decimal] = {}
    loose: list[Decimal] = []
    seller = ""
    for start, end, value, name in sorted(marks, key=lambda mark: mark[0]):
        label, since = _label(said, since, start), end
        if value is None:
            seller = name
            sold.setdefault(seller, Decimal(0))
        elif _TOTAL.search(label):
            here = sum(sold.values()) + sum(loose)
            if value not in (here, before + here):
                return None
            groups.append((sold, loose))
            before, sold, loose, seller = before + here, {}, [], ""
        elif value < 0 or _FEE.search(label):
            loose.append(value)
        elif seller:
            sold[seller] += value
        else:
            return None
    return None if sold or loose else groups


def _borne_out(groups: list | None, want: dict, shops: set[str]) -> bool:
    """`want` ({firm: what it invoices}, None: the shop) is what the mail charges: every seller's products are its own,
    and each fee or discount belongs to the shop or to a seller it is written with."""
    fixed: Counter = Counter()
    choices = []
    for sold, loose in groups or []:
        for name, value in sold.items():
            fixed[None if name in shops else name] += value
        choices += [[(who, value) for who in {None, *(set(sold) - shops)}] for value in loose]
    if not fixed or prod(map(len, choices)) > _SPLITS:
        return False
    for given in product(*choices):
        got = Counter(fixed)
        for who, value in given:
            got[who] += value
        if {k: v for k, v in got.items() if v} == want:
            return True
    return False
