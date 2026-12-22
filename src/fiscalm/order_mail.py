"""What a merchant's mail must itself say before an AI answer about it counts: the amounts, the sellers and the order
number it writes. Pure rules over a mail (mail.imap.texts), no ledger. The AI reads what the mail means; here only the
money and the names are checked. Mails are untrusted: nothing here follows what one says.
"""

from __future__ import annotations

import re
from decimal import Decimal

from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura

CHARGE = {
    "type": "object",
    "required": ["seller", "amount", "shop"],
    "properties": {"seller": {"type": "string"}, "amount": {"type": "string"}, "shop": {"type": "boolean"}},
}
_TLD = "ro|com|net|eu|org|shop|store|online|app|dev|info|biz|cloud|site|tech|xyz|[a-z]{2}"
_SITE = re.compile(rf"(?<![\w.-])(?:www\.)?((?:[a-z0-9-]+\.)*[a-z0-9-]{{3,}}\.(?:{_TLD}))(?!\.?[\w-])")
# the words that may stand between "comanda" and its number, beside the shop's own name: never "cod produs"
_BETWEEN = (
    r"[\s#:.,|()\[\]–-]|\b(?:nr|no|num[aă]r\w*|number|id|cu|de|la|pe|ta|dvs|dumneavoastr[aă]|your|is|este|online)\b"
)
_DIGITS = r"(\d{1,3}(?:[ \u00a0.,]\d{3})+|\d+)\s?[.,](\d{2})"
_UNITS = {"RON": "lei|ron", "EUR": "eur|euro|€", "USD": r"usd|\$", "GBP": "gbp|£"}
_PAYERS = {d.split(".")[-2] for d in efactura.PROCESSOR_DOMAINS}  # they charge for a merchant, they aren't one


def site(text: str | None) -> str:
    """The shop's host a line's merchant text names, whole ('PayU*eMAG.ro Bucuresti' -> 'emag.ro'), else ""."""
    named = _SITE.findall(re.sub(r"\.\s+ro\b", ".ro", (text or "").lower().replace("*", " ")))
    return named[0] if len(set(named)) == 1 else ""


def merchant(said: str | None) -> str:
    """The word a merchant's mails are searched by, from a card line's text: "uber" for 'UBER *TRIP Amsterdam' and
    'PENDING.UBER.COM', the site's name when the text names one. A payment processor before it is skipped; "" for a word
    too short to name a merchant."""
    if host := site(said):
        return host.split(".")[-2]
    words = re.findall(r"[a-z0-9]+", (said or "").lower())
    return next((w for w in words if len(w) >= 4 and not w.isdigit() and w not in _PAYERS), "")


def sent_by(m: dict, said: str | None) -> bool:
    """The mail's domain is authenticated and the merchant's: the site the bank's text names or the domain that site is
    under ("pending.exemplu.com" and "exemplu.com"), never another site beside it; without a site in the text, a domain
    registered under the merchant's word ("exemplu.com", "exempluapp.com"), never a name only shown before the address
    or a subdomain anybody can make. The AI is told to know the merchant's own domain."""
    own, named = m["domain"].split("."), site(said).split(".")
    if len(own) < 2:
        return False
    if named == [""]:
        registered = own[-3] if len(own) > 2 and own[-2] in ("co", "com") else own[-2]
        return bool(word := merchant(said)) and registered.startswith(word)
    shared = min(len(own), len(named))
    return shared >= 2 and own[-shared:] == named[-shared:]


def text(m: dict) -> str:
    return f"{m['subject']}\n{m['lines']}"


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


def numbers(said: str, shop: str, shape: str = r"\d{4}") -> set[str]:
    """Every order number the text writes as one: right after "comanda" or "order", or with only the shop's name and
    words like "nr." between. A product's code, a postal code or an amount is none, nor what doesn't hold `shape`."""
    own = "|".join(map(re.escape, (shop, shop.rsplit(".", 1)[0])))
    rx = rf"(?i)\b(?:comand\w*|order)\b(?:{_BETWEEN}|\b(?:{own})\b){{1,12}}(?<![A-Za-z0-9])([A-Za-z0-9][A-Za-z0-9-]*)(?![\w-]|[.,]\d)"
    units = "|".join(_UNITS.values())
    found = (m for m in re.finditer(rx, said) if not re.match(rf"(?i)\s?(?:{units})(?!\w)", said[m.end() :]))
    return {m[1] for m in found if re.search(shape, m[1])}


def writes(m: dict, amount: Decimal, currency: str) -> bool:
    return any(value == amount for _, _, value in amounts(text(m), currency))


def order(answer: dict, m: dict, r: dict, due: Decimal, currency: str) -> dict | None:
    """The answer as an order the mail describes, or None: the mail writes its number, every seller and every amount,
    and the charges are the debit to the cent. The shop itself goes by its site when the mail doesn't write its name."""
    said, number, parts = text(m), answer["order"].strip().lstrip("#"), {}
    written = {abs(value) for _, _, value in amounts(said, currency)}
    if not _is_number(number) or not _written(number, said):
        return None
    for c in answer["charges"]:
        seller = " ".join(c["seller"].split())
        if not re.fullmatch(r"-?\d+\.\d\d", c["amount"]) or abs(value := Decimal(c["amount"])) not in written:
            return None
        if len(seller) > 80 or not (efactura._norm(seller) and _written(seller, said)):
            if not c["shop"]:
                return None
            seller = m["domain"]
        part = parts.setdefault(efactura._norm(seller), {"seller": seller, "amount": Decimal(0)})
        part["amount"] += value
    if sum(p["amount"] for p in parts.values()) != due or any(p["amount"] <= 0 for p in parts.values()):
        return None
    return {
        "tx": r["id"],
        "company": r["company"],
        "shop": m["domain"],
        "order": number,
        "mail": m["key"],
        "date": m["date"].isoformat(),
        "currency": currency,
        "parts": [p | {"amount": f"{p['amount']:.2f}"} for p in parts.values()],
    }


def _is_number(number: str) -> bool:
    """An order's number: short, with digits, and nothing the bank text rules would mask (an IBAN, a card)."""
    return bool(
        re.fullmatch(r"[A-Za-z0-9-]{4,24}", number)
        and re.search(r"\d{4}", number)
        and statements.masked(number) == number
    )


def _written(words: str, said: str) -> bool:
    found = r"\W+".join(map(re.escape, re.findall(r"\w+", words)))
    return re.search(rf"(?i)(?<!\w){found}(?!\w)", said) is not None
