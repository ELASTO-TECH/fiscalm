"""What a merchant's mail must itself say before an AI answer about it counts: the amounts, the sellers and the order
number it writes. Pure rules over a mail (mail.imap.texts), no ledger. The AI reads what the mail means; here only the
money and the names are checked. Mails are untrusted: nothing here follows what one says.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from decimal import Decimal

from fiscalm import companies
from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura

CHARGE = {
    "type": "object",
    "required": ["seller", "amount", "shop"],
    "properties": {"seller": {"type": "string"}, "amount": {"type": "string"}, "shop": {"type": "boolean"}},
}
_TLD = "ro|com|net|eu|org|shop|store|online|app|dev|info|biz|cloud|site|tech|xyz|[a-z]{2}"
_SECOND_LEVEL = {"co", "com", "org", "net", "gov", "edu"}
_SITE = re.compile(
    rf"(?<![\w.-])(?:www\.)?((?:[a-z0-9-]+\.)*[a-z0-9-]{{3,}}\.(?:(?:co|com|org|net)\.[a-z]{{2}}|{_TLD}))(?!\.?[\w-])"
)
# multi-tenant hosting suffixes: a debit to one tenant never establishes the suffix or another tenant
_SHARED_HOSTS = {
    "github.io",
    "pages.dev",
    "netlify.app",
    "vercel.app",
    "herokuapp.com",
    "appspot.com",
    "web.app",
    "firebaseapp.com",
    "blogspot.com",
    "wordpress.com",
    "wixsite.com",
    "myshopify.com",
    "squarespace.com",
    "amazonaws.com",
    "azurewebsites.net",
    "cloudfront.net",
    "googleapis.com",
    "workers.dev",
}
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
    r"|v[aâă]nz[aă]tor|seller)\b\s*:?"
)
_TOTAL = re.compile(r"(?i)(?:^|\n)[^\n\d]{0,30}\b(?:sub)?total(?:\s+[a-zA-ZăâîșțĂÂÎȘȚ]+){0,3}\s*[:\-–]?\s*$")
_FEE = re.compile(
    r"(?i)\b(?:livrare\w*|transport\w*|curier\w*|delivery|shipping|cost\w*|procesare\w*|servicii\w*"
    r"|tax[aăe]\w*|fees?|handling|reducere\w*|voucher\w*|discount\w*)\b[^0-9\n]{0,40}\n?\s*$"
)
_OPERATOR_PREFIX = re.compile(
    r"(?i)^(?:(?:©|copyright)\s*(?:\d{4}(?:\s*[-–]\s*\d{4})?\s*)?|s\.?c\.?\s+|operator\s*:\s*)?$"
)
_OPERATOR_CTX = re.compile(
    r"(?i)\b(?:c\.?u\.?i\.?|c\.?i\.?f\.?|j\d{2}/\d+|ro\s*\d{2}[a-z]{4}|ro\s*\d{6,10}"
    r"|cod\s+fiscal|reg\w*\s+com|vat|str\.?|bd\.?|bulevard\w*|sos\.?|șos\.?|bucure[sș]ti|ilfov)\b"
)


def site(text: str | None) -> str:
    """The shop's host a line's merchant text names, whole ('PayU*eMAG.ro Bucuresti' -> 'emag.ro'), else ""."""
    # the bank may break an address after its dot: "PIATA. ro/...", "CURSE. EU/..."
    whole = re.sub(r"\.\s+(?=ro\b|(?:com|net|org|eu)/)", ".", (text or "").lower().replace("*", " "))
    named = _SITE.findall(whole)
    return named[0] if len(set(named)) == 1 else ""


def merchant(said: str | None) -> str:
    """The word a merchant's mails are searched by, from a card line's text: "uber" for 'UBER *TRIP Amsterdam' and
    'PENDING.UBER.COM', the site's name when the text names one. A payment processor before it is skipped; "" for a word
    too short to name a merchant."""
    if host := site(said):
        root = _root(host)
        return root[0] if root else host.split(".")[-2]
    words = re.findall(r"[a-z0-9]+", (said or "").lower())
    return next((w for w in words if len(w) >= 4 and not w.isdigit() and w not in _PAYERS), "")


def _root(domain: str) -> list[str]:
    """Registered domain labels ('bonuri.curse.co.uk' -> ['curse', 'co', 'uk'], 'curse.com' -> ['curse', 'com'])."""
    parts = domain.lower().strip(".").split(".")
    if len(parts) < 2 or any(not p for p in parts):
        return []
    two_part_tld = len(parts[-1]) == 2 and parts[-2] in _SECOND_LEVEL
    need = 3 if two_part_tld else 2
    return parts[-need:] if len(parts) >= need else []


def _same_site(own: list[str], host: str) -> bool:
    """`own` is `host` or `host`'s own parent domain (never a subdomain/tenant, sibling, or shared host)."""
    host_root = _root(host)
    if not host_root:
        return False
    named = host.split(".")
    if len(own) > len(named) or len(own) < len(host_root):
        return False
    if ".".join(own[-2:]) in _SHARED_HOSTS and own != named:
        return False
    return named[-len(own) :] == own


def sent_by(m: dict, said: str | None, known: Collection[str] = ()) -> bool:
    """The mail's domain is authenticated and established for the merchant: the site the bank's text names or the
    domain that site is under ("pending.exemplu.com" and "exemplu.com"), never a subdomain/tenant, sibling, or
    lookalike; without a site in the debit's own text, only a domain the firm's card debits already establish."""
    own = m["domain"].lower().strip(".").split(".")
    own_root = _root(m["domain"])
    if not own_root:
        return False
    if host := site(said):
        return _same_site(own, host)
    if ".".join(own_root) in _SHARED_HOSTS:
        return False
    word = merchant(said)
    if not word or own_root[0] != word:
        return False
    return any(_same_site(own, host) for host in known)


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


def _is_shop_identity(seller: str, hits: list[tuple[int, int]], said: str, domain: str) -> bool:
    """A `shop=True` seller name may replace the shop's domain only when it names the shop's own domain brand or is a
    legal company name starting an operator/legal line (never a casual third-party mention beside an unrelated footer)."""
    if not hits:
        return False
    if _shop_matches(seller, domain, domain):
        return True
    if not (set(companies.name_words(seller)) & companies.LEGAL_SUFFIXES):
        return False
    for s, e in hits:
        ls = said.rfind("\n", 0, s) + 1
        le = said.find("\n", e)
        before, after = said[ls:s].strip(), said[e : len(said) if le == -1 else le]
        if _OPERATOR_PREFIX.fullmatch(before) and (
            _OPERATOR_CTX.search(after) or re.search(r"©|copyright", before, re.I)
        ):
            return True
    return False


def order(answer: dict, m: dict, r: dict, due: Decimal, currency: str) -> dict | None:
    """The answer as an order the mail describes, or None: the mail writes its number, every seller and every signed
    charge amount (excluding totals/subtotals, each written amount used at most once, and attributed to its seller's
    section), and the charges are the debit to the cent."""
    said, number, parts = text(m), answer["order"].strip().lstrip("#"), {}
    written = amounts(said, currency)
    if not _is_number(number) or not _written(number, said):
        return None
    checked: list[tuple[str, str, Decimal, bool]] = []
    for c in answer["charges"]:
        seller = " ".join(c["seller"].split())
        if not re.fullmatch(r"-?\d+\.\d\d", c["amount"]):
            return None
        value, norm = Decimal(c["amount"]), efactura._norm(seller)
        hits = _spans(seller, said) if len(seller) <= 80 and norm else []
        if c["shop"]:
            if not _is_shop_identity(seller, hits, said, m["domain"]):
                seller, norm = m["domain"], efactura._norm(m["domain"])
        elif not hits:
            return None
        checked.append((seller, norm, value, bool(c["shop"])))
        part = parts.setdefault(norm, {"seller": seller, "amount": Decimal(0)})
        part["amount"] += value
    shop_norms = {norm for _, norm, _, is_shop in checked if is_shop}
    non_shop_norms = {norm for _, norm, _, is_shop in checked if not is_shop}
    if len(shop_norms) > 1 or shop_norms & non_shop_norms:
        return None
    if not checked or not _charges_match(said, checked, written, m["domain"]):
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


def _sections(said: str) -> list[tuple[int, int, str]]:
    """Every seller-header section parsed from the mail: (header_start, name_end, seller_line)."""
    out = []
    for mt in _SELLER_HEADER.finditer(said):
        tail = said[mt.end() :].lstrip(" \t\r\n")
        line = tail.split("\n", 1)[0].strip()
        name_end = mt.end() + (len(said[mt.end() :]) - len(tail)) + len(line)
        out.append((mt.start(), name_end, line))
    return out


def _section_at(sections: list[tuple[int, int, str]], pos: int) -> tuple[int, int, str] | None:
    """The seller section that immediately precedes `pos`, or None."""
    found = None
    for sec in sections:
        if sec[1] <= pos:
            found = sec
        else:
            break
    return found


def _is_total(said: str, pos: int) -> bool:
    return bool(_TOTAL.search(said[max(0, pos - 60) : pos]))


def _is_fee(said: str, pos: int) -> bool:
    return bool(_FEE.search(said[max(0, pos - 60) : pos]))


def _shop_matches(header_line: str, seller: str, domain: str) -> bool:
    """The seller header names the shop itself (its legal name or its domain's brand word)."""
    word = merchant(domain)
    return bool(_spans(seller, header_line)) or bool(word and _spans(word, header_line))


def _charges_match(
    said: str,
    charges: list[tuple[str, str, Decimal, bool]],
    written: list[tuple[int, int, Decimal]],
    domain: str,
) -> bool:
    """Each charge matches a distinct non-total written signed amount owned by its seller."""
    sections = _sections(said)
    # A third-party seller named in a seller header cannot masquerade as shop=True
    for seller, _, _, is_shop in charges:
        if is_shop and any(_spans(seller, line) and not _shop_matches(line, domain, domain) for _, _, line in sections):
            return False
    charge_ams = [(s, e, v) for s, e, v in written if not _is_total(said, s)]
    eligible: list[list[int]] = []
    for seller, _, value, is_shop in charges:
        opts = [
            i
            for i, (s, _, v) in enumerate(charge_ams)
            if v == value and _owns_amount(said, sections, charge_ams, i, seller, value, is_shop, domain)
        ]
        if not opts:
            return False
        eligible.append(opts)
    return _distinct_match(eligible)


def _owns_amount(
    said: str,
    sections: list[tuple[int, int, str]],
    ams: list[tuple[int, int, Decimal]],
    idx: int,
    seller: str,
    value: Decimal,
    is_shop: bool,
    domain: str,
) -> bool:
    pos = ams[idx][0]
    sec = _section_at(sections, pos)
    if is_shop:
        if sec is None or _shop_matches(sec[2], seller, domain):
            return True
        return value < 0 or _is_fee(said, pos)
    if sections:
        return sec is not None and bool(_spans(seller, sec[2]))
    prev_end = ams[idx - 1][1] if idx > 0 else 0
    window = said[max(prev_end, pos - 80) : pos]
    return "\n\n" not in window and bool(_spans(seller, window))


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
