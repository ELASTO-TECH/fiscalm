"""What a merchant's mail must itself say before an AI answer about it counts: the amounts, the sellers and the order
number it writes. Pure rules over a mail (mail.imap.texts), no ledger. The AI reads what the mail means; here only the
money and the names are checked. Mails are untrusted: nothing here follows what one says.
"""

from __future__ import annotations

import re
from collections.abc import Collection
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
_SELLER_HEADER = re.compile(
    r"(?i)\b(?:v[aâă]ndut\w*(?:\s+\S{2}\s+(?:livrat|facturat)\w*)?\s+de"
    r"|sold(?:\s+and\s+(?:shipped|delivered))?\s+by"
    r"|v[aâă]nz[aă]tor|seller)\b"
)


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


_SECOND_LEVEL = {"co", "com", "org", "net", "gov", "edu"}


def _root(domain: str) -> list[str]:
    """Registered domain labels ('bonuri.curse.co.uk' -> ['curse', 'co', 'uk'], 'curse.com' -> ['curse', 'com'])."""
    parts = domain.lower().strip(".").split(".")
    if len(parts) < 2 or any(not p for p in parts):
        return []
    two_part_tld = len(parts[-1]) == 2 and parts[-2] in _SECOND_LEVEL
    need = 3 if two_part_tld else 2
    return parts[-need:] if len(parts) >= need else []


def sent_by(m: dict, said: str | None, known: Collection[str] = ()) -> bool:
    """The mail's domain is authenticated and established for the merchant: the site the bank's text names or the
    domain that site is under ("pending.exemplu.com" and "exemplu.com"), never a sibling subdomain or lookalike;
    without a site in the debit's own text, only a registered domain the firm's statements already establish for that
    merchant word."""
    own = m["domain"].lower().strip(".").split(".")
    own_root = _root(m["domain"])
    if not own_root:
        return False
    if host := site(said):
        named = host.split(".")
        shared = min(len(own), len(named))
        return shared >= len(_root(host)) and own[-shared:] == named[-shared:]
    word = merchant(said)
    if not word or own_root[0] != word:
        return False
    return any(_root(host) == own_root for host in known)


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
    """The answer as an order the mail describes, or None: the mail writes its number, every seller and every signed
    amount (each written charge used at most once, with non-shop charges attributed to their seller), and the charges
    are the debit to the cent. The shop itself goes by its site when the mail doesn't write its name."""
    said, number, parts = text(m), answer["order"].strip().lstrip("#"), {}
    written = amounts(said, currency)
    if not _is_number(number) or not _written(number, said):
        return None
    checked: list[tuple[str, Decimal, bool]] = []
    spans: dict[str, list[tuple[int, int]]] = {}
    for c in answer["charges"]:
        seller = " ".join(c["seller"].split())
        if not re.fullmatch(r"-?\d+\.\d\d", c["amount"]):
            return None
        value = Decimal(c["amount"])
        norm = efactura._norm(seller)
        hits = _spans(seller, said) if len(seller) <= 80 and norm else []
        if not hits:
            if not c["shop"]:
                return None
            seller, norm = m["domain"], efactura._norm(m["domain"])
        elif not c["shop"]:
            spans[norm] = sorted(set(spans.get(norm, ())) | set(hits))
        checked.append((norm, value, bool(c["shop"])))
        part = parts.setdefault(norm, {"seller": seller, "amount": Decimal(0)})
        part["amount"] += value
    shop_norms = {norm for norm, _, is_shop in checked if is_shop}
    if len(shop_norms) > 1 or shop_norms & set(spans):
        return None
    if not checked or not _charges_match(said, checked, written, spans):
        return None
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


def _charges_match(
    said: str,
    charges: list[tuple[str, Decimal, bool]],
    written: list[tuple[int, int, Decimal]],
    spans: dict[str, list[tuple[int, int]]],
) -> bool:
    """Each charge matches a distinct written signed amount; non-shop charges must lie in their own seller's section."""
    all_sellers = [(s, e, norm) for norm, hits in spans.items() for s, e in hits]
    headers = [mt.start() for mt in _SELLER_HEADER.finditer(said)]
    eligible: list[list[int]] = []
    for norm, value, is_shop in charges:
        if is_shop:
            opts = [i for i, (_, _, v) in enumerate(written) if v == value]
        else:
            opts = [
                i
                for i, (start, _, v) in enumerate(written)
                if v == value and _in_section(norm, start, spans[norm], all_sellers, headers)
            ]
        if not opts:
            return False
        eligible.append(opts)
    return _distinct_match(eligible)


def _in_section(
    norm: str,
    pos: int,
    own_spans: list[tuple[int, int]],
    all_sellers: list[tuple[int, int, str]],
    headers: list[int],
) -> bool:
    """`pos` follows a mention of `norm` with no other charge's seller or new seller header in between."""
    for _, end in own_spans:
        if end > pos:
            continue
        if any(end <= s < pos and other != norm for s, _, other in all_sellers):
            continue
        if any(end <= h < pos for h in headers):
            continue
        return True
    return False


def _distinct_match(eligible: list[list[int]]) -> bool:
    """Every charge can claim its own distinct written amount occurrence."""
    taken: dict[int, int] = {}

    def assign(charge: int, seen: set[int]) -> bool:
        for idx in eligible[charge]:
            if idx in seen:
                continue
            seen.add(idx)
            if idx not in taken or assign(taken[idx], seen):
                taken[idx] = charge
                return True
        return False

    return all(assign(i, set()) for i in range(len(eligible)))


def _is_number(number: str) -> bool:
    """An order's number: short, with digits, and nothing the bank text rules would mask (an IBAN, a card)."""
    return bool(
        re.fullmatch(r"[A-Za-z0-9-]{4,24}", number)
        and re.search(r"\d{4}", number)
        and statements.masked(number) == number
    )


def _spans(words: str, said: str) -> list[tuple[int, int]]:
    parts = re.findall(r"\w+", words)
    if not parts:
        return []
    found = r"\W+".join(map(re.escape, parts))
    return [(m.start(), m.end()) for m in re.finditer(rf"(?i)(?<!\w){found}(?!\w)", said)]


def _written(words: str, said: str) -> bool:
    return bool(_spans(words, said))
