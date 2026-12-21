"""Wise statement PDFs: one balance per statement, read as pdftotext lays it out.

Wise prints one PDF per balance (a currency, or a named jar) and period, newest line first, each line with the balance
after it; only the closing balance is printed. A section is read only when every line's balance follows from the one
before, its sign is its column's and the newest equals the closing balance, to the cent, with every page there:
otherwise nothing is imported. Several statements of one month in one file (one per page, as a person merges them)
are read as one statement of several accounts.

A balance with its own IBAN (the main EUR one) is that account, which must be the firm's. A balance without account
details of its own is kept under the one Wise IBAN the firm held that month (`companies.balance_parts`). Wise prints
no tax id, so the holder's name must be the firm's. Only card payments and transfers to or from someone are payments;
any other line (cashback, a conversion, a jar) pays and collects nothing (`statements.OWN_FUNDS`).
"""

from __future__ import annotations

import calendar
import hashlib
import re
from datetime import date
from decimal import Decimal

from fiscalm import companies
from fiscalm.bank import catalogue as banks, statements
from fiscalm.bank.statements import Account, PartialMonth, Statement, StatementError, Tx, masked
from fiscalm.pdftext import parse_amount

ISSUER = "Wise Europe SA"
FOOTER = "Wise is the trading name of Wise Europe SA"
MONTHS = {m: i for i, m in enumerate(calendar.month_name) if m}
_DAY = r"(\d{1,2} [A-Z][a-z]+ \d{4})"
_TITLE = re.compile(r"^[ \t]*(?:['’](?P<jar>[^\n]+)['’] )?(?P<cur>[A-Z]{3}) statement[ \t]*$", re.M)
_PERIOD = re.compile(rf"^\s*{_DAY} \[GMT[+-]\d{{2}}:\d{{2}}\] - {_DAY} \[GMT[+-]\d{{2}}:\d{{2}}\]\s*$", re.M)
_AMT = r"-?\d{1,3}(?:,\d{3})*\.\d{2}"
_CLOSING = re.compile(
    rf"^\s*(?:['’][^\n]+['’] )?[A-Z]{{3}} on {_DAY} \[GMT[^\]]*\]\s+(?P<amt>{_AMT}) (?P<cur>[A-Z]{{3}})\s*$"
)
_COLUMNS = re.compile(r"^\s*Description\s+Incoming\s+Outgoing\s+Amount\s*$")
_ROW = re.compile(rf"^\s{{1,4}}(?P<what>\S.*?)\s{{2,}}(?P<amt>{_AMT})\s{{2,}}(?P<bal>{_AMT})\s*$")
_DETAILS = re.compile(rf"^\s*{_DAY} (?P<rest>\|.*?\bTransaction: (?P<id>[A-Z_]+-[0-9A-Za-z-]+)(?:\s*\|.*)?)$")
_PAGE_END = re.compile(r"^ref:\S+\s+(\d+)\s*/\s*(\d+)\s*$")
_FOOTER_LINES = (FOOTER, "registered number", "Need help?")
_CARD = re.compile(rf"^Card transaction of (?P<amt>{_AMT}) (?P<cur>[A-Z]{{3}}) issued by (?P<who>.+)$")
_TRANSFER = re.compile(r"^(?:Sent money to|Received money from) (?P<who>.+)$")


def is_wise_statement(text: str) -> bool:
    """The text of a Wise statement: Wise's name first, a balance's statement title and Wise's legal footer."""
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    return first == ISSUER and FOOTER in text and _TITLE.search(text) is not None


def _day(text: str) -> date:
    d, month, year = text.split()
    if month not in MONTHS:
        raise StatementError("Wise statement: a date that isn't one")
    return date(int(year), MONTHS[month], int(d))


def parse_text(text: str, company: str = "") -> Statement:
    """Every statement in the text (each starts with Wise's name), as one statement of their accounts, all of one
    period. Without a company (the operator's command line), the one firm with a Wise account its holder names."""
    company = company or _holder_firm(text)
    co = companies.get(company)
    sections = [s for s in re.split(rf"(?m)^(?=\s*{re.escape(ISSUER)}\s*$)", text) if s.strip()]
    if not sections or not all(is_wise_statement(s) for s in sections):
        raise StatementError("Unsupported statement: not a Wise statement")
    accounts = [_section(s, co) for s in sections]
    periods = {a.period for a in accounts}
    if len(periods) != 1:  # one file, one month: each account's coverage is the file's period
        raise StatementError("Wise statement of several months; download each month's statement")
    ((first, last),) = periods
    return Statement(company, first, last, accounts)


def _section(text: str, co: companies.Company) -> Account:
    title, period = _TITLE.search(text), _PERIOD.search(text)
    if not title or not period or not _named(text, co):
        raise StatementError("Wise statement: its holder is not the selected company")
    first, last = _day(period.group(1)), _day(period.group(2))
    if (first.year, first.month) != (last.year, last.month):
        raise StatementError("Wise statement of several months; download each month's statement")
    if first.day != 1 or last.day != calendar.monthrange(last.year, last.month)[1]:
        raise PartialMonth("Wise statement", first.replace(day=1))
    currency = title.group("cur")
    iban = _account(text, co, currency, title.group("jar"), (first, last))
    acct = Account(iban=iban, currency=currency, period=(first, last))
    closing, rows = _rows(text, currency, last)
    own = {companies.name_core(n) for n in (co.legal_name, *co.aliases)} - {""}
    acct.txs = [_tx(r, acct, own) for r in rows]
    if any(not first <= t.date <= last for t in acct.txs):
        raise StatementError("Wise statement: a line dated outside its period; download the statement again")
    _prove(acct, closing, [r[3] for r in rows])
    return acct


def _holder_firm(text: str) -> str:
    found = [k for k, co in companies.all().items() if _named(text, co) and _wise_accounts(co)]
    if len(found) != 1:
        raise StatementError("Wise statement: its holder is not the selected company")
    return found[0]


def _named(text: str, co: companies.Company) -> bool:
    """The whole line under `Account Holder`, up to its next column, is the firm's legal name or one of its other
    names, word for word with its legal form (punctuation and case aside): a longer name, or another legal form, is
    another firm."""
    lines = text.splitlines()
    at = next((i for i, ln in enumerate(lines) if ln.strip().startswith("Account Holder")), None)
    if at is None or at + 1 >= len(lines):
        return False
    holder = tuple(companies.name_words(re.split(r"\s{2,}", lines[at + 1].strip())[0]))
    return bool(holder) and holder in {tuple(companies.name_words(n)) for n in (co.legal_name, *co.aliases)}


def _wise_accounts(co: companies.Company) -> list[companies.Account]:
    """The firm's Wise accounts, by their IBAN (not the balances kept under one)."""
    return [
        a for a in co.accounts if banks.for_iban(a.iban) == banks.BY_ID["wise"] and not companies.balance_parts(a.iban)
    ]


def _account(text: str, co: companies.Company, currency: str, jar: str | None, period: tuple[date, date]) -> str:
    """The balance's own IBAN when the statement prints one, which must be one of the firm's Wise accounts; else its
    id under the one Wise account the firm held in the statement's period (Deschiderea și închiderea contului), so a statement reads as the
    same account whatever account replaces it later."""
    lines = text.splitlines()
    for i, ln in enumerate(lines[:-1]):
        if re.search(r"\bIBAN\b", ln) and "Account Holder" in ln:
            col = ln.index("IBAN")
            found = re.match(r"\s*([A-Z]{2}\d{2}(?: ?[A-Z0-9]{1,4}){2,8})(?:\s{2,}|$)", lines[i + 1][col - 2 :])
            if not found or jar:
                raise StatementError("Wise statement: account IBAN missing; download a complete statement")
            iban = companies.normalize_iban(found.group(1))
            if iban not in {a.iban for a in _wise_accounts(co)}:
                raise StatementError("Wise statement: its holder is not the selected company")
            return iban
    held = [a.iban for a in _wise_accounts(co) if a.held_between(*period)]
    if len(held) != 1:
        raise StatementError("Wise statement: add the firm's Wise account (its IBAN) first, one for the month")
    tag = "J" + hashlib.sha256(jar.encode()).hexdigest()[:12].upper() if jar else ""
    return held[0] + tag + currency


def _rows(text: str, currency: str, last: date) -> tuple[Decimal, list[tuple[str, list[str], Decimal, Decimal]]]:
    """The closing balance and each line: (its first line's text and the lines under it, its details, its signed
    amount, the balance after it), newest first. A line fiscalm can't place, or whose sign isn't its column's
    (Incoming, Outgoing), refuses the statement."""
    closing, lines = _table(text, currency, last)
    rows: list[list] = []  # [text lines, details, amount, balance]
    for ln, columns in lines:
        if m := _ROW.match(ln):
            amount = parse_amount(m.group("amt"))
            end = m.end("amt")
            if (amount < 0) != (abs(end - columns[1]) < abs(end - columns[0])) or not amount:
                raise StatementError("Wise statement: a line that can't be read; download the statement again")
            rows.append([[m.group("what").strip()], None, amount, parse_amount(m.group("bal"))])
        elif rows and rows[-1][1] is None and (m := _DETAILS.match(ln)):
            rows[-1][1] = [m.group(1), m.group("rest").strip(" |"), m.group("id")]
        elif rows and rows[-1][1] is None and len(rows[-1][0]) < 3:
            rows[-1][0].append(ln.strip())  # the line's text, wrapped under it
        else:
            raise StatementError("Wise statement: a line that can't be read; download the statement again")
    if any(r[1] is None for r in rows):
        raise StatementError("Wise statement: a line without its details or balance; download the statement again")
    return closing, [(" ".join(b), d, a, bal) for b, d, a, bal in rows]


def _table(text: str, currency: str, last: date) -> tuple[Decimal, list[tuple[str, tuple[int, int]]]]:
    """The closing balance (on the period's last day) and the non-blank lines under each page's column header, up to
    its footer, with that header's Incoming and Outgoing ends. Every page must be there, numbered 1 to its count; a
    line's shape outside a table (a page that prints no column header) refuses the statement."""
    closing, lines, columns, pages = None, [], None, []
    for ln in text.splitlines():
        s = ln.strip()
        if m := _CLOSING.match(ln):
            if m.group("cur") != currency or closing is not None or _day(m.group(1)) != last:
                raise StatementError("Wise statement: its closing balance is not the period's; download it again")
            closing = parse_amount(m.group("amt"))
        elif _COLUMNS.match(ln):
            columns = (ln.index("Incoming") + len("Incoming"), ln.index("Outgoing") + len("Outgoing"))
        elif m := _PAGE_END.match(s):
            pages.append((int(m.group(1)), int(m.group(2))))
            columns = None  # the next page's lines follow its own column header
        elif columns and s and not s.startswith(_FOOTER_LINES):
            lines.append((ln, columns))
        elif not columns and (_ROW.match(ln) or _DETAILS.match(ln)):
            raise StatementError("Wise statement: a line that can't be read; download the statement again")
    count = len(pages)  # the pages read, never a count the file claims
    if closing is None or not count or pages != [(n, count) for n in range(1, count + 1)]:
        raise StatementError("Wise statement: a page or its balance is missing; download the statement again")
    return closing, lines


def _tx(row: tuple[str, list[str], Decimal, Decimal], acct: Account, own: set[str]) -> Tx:
    """A line as a statement line. A transfer with the holder itself (to its own account at another bank) is its own
    money, like any line that isn't a card payment or a transfer with someone else."""
    what, (day, rest, ident), amount, _ = row
    t = Tx(
        date=_day(day),
        title=what,
        description=masked(f"{what}; {rest}"),
        direction="debit" if amount < 0 else "credit",
        amount=abs(amount),
        currency=acct.currency,
        iban=acct.iban,
        ref=ident,
        bank_reference=ident,
    )
    if m := _CARD.match(what):
        t.orig_amount, t.orig_currency = parse_amount(m.group("amt")), m.group("cur")
        t.counterparty = m.group("who").strip()
        card = re.search(r"\bCard ending in (\d{4})\b", rest)
        t.card_last4 = card.group(1) if card else ""
    elif (m := _TRANSFER.match(what)) and companies.name_core(m.group("who")) not in own:
        t.counterparty = m.group("who").strip()
    else:  # cashback, a conversion, a jar: Wise's own money or the holder's, never an invoice's payment
        t.category = statements.OWN_FUNDS
    return t


def _prove(acct: Account, closing: Decimal, balances: list[Decimal]) -> None:
    """Newest first, each line's balance is the older one's plus its amount, and the newest is the closing balance;
    the opening is what the oldest line started from. Anything else refuses the statement."""
    signed = [t.amount if t.direction == "credit" else -t.amount for t in acct.txs]
    chained = all(balances[i] == balances[i + 1] + signed[i] for i in range(len(balances) - 1))
    if (balances and balances[0] != closing) or not chained:
        raise StatementError("Wise statement lines do not add up to its balances")
    acct.total_debit = sum((t.amount for t in acct.txs if t.direction == "debit"), Decimal(0))
    acct.total_credit = sum((t.amount for t in acct.txs if t.direction == "credit"), Decimal(0))
    acct.closing, acct.closing_day, acct.trustworthy = closing, acct.period[1], True
