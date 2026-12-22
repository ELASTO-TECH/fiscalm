"""Wise statements: one PDF per balance, read with the balance after each line, uploaded alone, together or as the
ZIP Wise gives. Synthetic data only."""

import dataclasses
import io
import sqlite3
import zipfile
from contextlib import closing
from datetime import date
from decimal import Decimal

import pytest
from firms import iban, set_firm
from pdf_fake import _pages, bt_statement, wise_page

from fiscalm import companies, migrations, receipt_match, recon
from fiscalm.bank import catalogue as banks, intake, statements, upload as su, wise
from fiscalm.ledger import Ledger
from fiscalm.pdftext import pdf_text
from fiscalm.settlements import engine as settlements

WISE = iban("BE00905000000001")
BE_SHOWN = " ".join(WISE[i : i + 4] for i in range(0, 16, 4))
HOLDER = "ATELIER NORD S.R.L."
OCT = ("1 October 2026", "31 October 2026")
CARD = (
    "5 October 2026",
    "Card transaction of 12.34 EUR issued by Example Cloud Subscr DUBLIN",
    Decimal("-12.34"),
    "Card ending in 1234 | JANE EXAMPLE | Transaction: CARD-1000000002",
)
SENT = (
    "9 October 2026",
    "Sent money to EXAMPLE PARTNER LTD",
    Decimal("-50.00"),
    "Transaction: TRANSFER-1000000003 | Reference: Invoice EX-17",
)
CASHBACK = ("3 October 2026", "Cashback", Decimal("2.15"), "Transaction: BALANCE_CASHBACK-00000005-aaaa-4bbb-8ccc-0005")


@pytest.fixture
def nord(ledger):
    """NORD with a Wise account (its EUR IBAN) beside its BT ones."""
    co = companies.get("NORD")
    set_firm("NORD", dataclasses.replace(co, accounts=(*co.accounts, companies.Account(WISE, "EUR", "wise"))))
    return ledger


def page(currency="EUR", moves=(CASHBACK, CARD, SENT), *, own_iban=True, jar=None, period=OCT, holder=HOLDER):
    return wise_page(
        holder, period, currency, Decimal("100.00"), list(moves), iban=BE_SHOWN if own_iban else None, jar=jar
    )


def pdf(tmp_path, *pages, name="w.pdf") -> bytes:
    return _pages(tmp_path / name, list(pages)).read_bytes()


def test_a_balance_with_its_iban_reads_each_line_with_its_card_payee_and_reference(nord, tmp_path):
    st = wise.parse_text(pdf_text(pdf(tmp_path, page())), "NORD")
    (a,) = st.accounts
    assert (a.iban, a.currency, a.closing, a.trustworthy, a.balanced) == (WISE, "EUR", Decimal("39.81"), True, True)
    assert (st.period_start, st.period_end, st.month) == (date(2026, 10, 1), date(2026, 10, 31), "2026-10")
    cashback, card, sent = sorted(st.txs, key=lambda t: t.ref)  # BALANCE_..., CARD-..., TRANSFER-...
    assert (card.direction, card.amount, card.card_last4, card.counterparty) == (
        "debit",
        Decimal("12.34"),
        "1234",
        "Example Cloud Subscr DUBLIN",
    )
    assert (card.orig_amount, card.orig_currency, card.date, card.ref) == (
        Decimal("12.34"),
        "EUR",
        date(2026, 10, 5),
        "CARD-1000000002",
    )
    assert statements.classify_tx(card) == statements.NEEDS_INVOICE  # a foreign card payment needs its invoice
    assert (sent.counterparty, "Invoice EX-17" in sent.description) == ("EXAMPLE PARTNER LTD", True)
    assert (cashback.direction, cashback.amount) == ("credit", Decimal("2.15"))
    receipt = {"sha": "r", "currency": "EUR", "amount": "12.34", "doc_date": "2026-10-04", "vendor": "Example Cloud"}
    assert receipt_match.match_receipts(st.txs, [receipt | {"card_last4": "1234"}])  # the same matching as BT's lines


def test_balances_without_account_details_are_kept_under_the_firms_wise_account(nord, tmp_path):
    text = pdf_text(pdf(tmp_path, page(own_iban=False, currency="USD", moves=()), page(own_iban=False, jar="Jar")))
    usd, jar = wise.parse_text(text, "NORD").accounts
    assert (usd.iban, usd.currency, usd.txs, usd.closing) == (WISE + "USD", "USD", [], Decimal("100.00"))
    assert jar.iban.startswith(WISE + "J") and jar.iban.endswith("EUR") and len(jar.iban) == len(WISE) + 16
    assert companies.account_tail(jar.iban) == jar.iban[16:21]  # never read as the EUR balance's
    nord_co = companies.get("NORD")
    assert nord_co.account(usd.iban) == companies.Account(WISE + "USD", "USD", "wise")
    assert nord_co.account(iban("RO00BTRL0000000000000001") + "USD") is None  # a BT account holds no balances
    assert companies.account_tail(usd.iban) == WISE[-4:]


def test_a_balance_keeps_its_account_after_the_wise_account_is_replaced(nord, tmp_path):
    """October's USD balance read again after a new Wise account opened in November is the same account: its lines
    keep their keys, so a debit that paid one item never pays another."""
    text = pdf_text(pdf(tmp_path, page(own_iban=False, currency="USD", moves=(SENT,))))
    before = wise.parse_text(text, "NORD").txs
    co = companies.get("NORD")
    old = dataclasses.replace(co.accounts[-1], retired="2026-10-31")
    new = companies.Account(iban("BE00905000000002"), "EUR", "wise", opened="2026-11")
    set_firm("NORD", dataclasses.replace(co, accounts=(*co.accounts[:-1], old, new)))
    assert [statements.tx_key(t) for t in wise.parse_text(text, "NORD").txs] == [statements.tx_key(t) for t in before]
    set_firm("NORD", dataclasses.replace(co, accounts=(*co.accounts[:-1], old, dataclasses.replace(new, opened=""))))
    with pytest.raises(statements.StatementError, match="one for the month"):  # two accounts that month: whose?
        wise.parse_text(text, "NORD")


def test_wise_own_moves_pay_and_collect_nothing(nord, tmp_path):
    """Cashback, a conversion, a jar move, a transfer to the firm itself (any line that isn't a card payment or a
    transfer with someone else) never settles an invoice or collects one."""
    moves = (
        CASHBACK,
        ("6 October 2026", "Moved money to Jar", Decimal("-12.34"), "Transaction: BALANCE-1000000004"),
        ("7 October 2026", "Sent money to ATELIER NORD S.R.L.", Decimal("-5.00"), "Transaction: TRANSFER-1000000005"),
        SENT,
    )
    st = wise.parse_text(pdf_text(pdf(tmp_path, page(moves=moves))), "NORD")
    assert [statements.pays_nothing(t) for t in sorted(st.txs, key=lambda t: t.date)] == [True, True, True, False]


def test_a_stored_wise_statement_is_settlement_evidence(nord, tmp_path):
    """Settlement reports read every stored statement of their months: a Wise PDF among them, as stored."""
    su.accept(nord, "NORD", "", pdf(tmp_path, page()), "application/pdf")
    evidence = settlements.bank_evidence(nord, "NORD", months={"2026-10"})
    assert [t.amount for t in evidence.txs] == [Decimal("2.15")]  # the month's credits
    (doc,) = nord.documents(kind="statement")  # replaced by a BT PDF naming the firm: not what was recorded
    bt_statement(doc["path"], companies.get("NORD").cui, ("01/10/2026", "31/10/2026"), [], password=None)
    with pytest.raises(settlements.SettlementError, match="statement_unavailable"):
        settlements.bank_evidence(nord, "NORD", months={"2026-10"})


@pytest.mark.parametrize(
    "change,error",
    [
        ({"holder": "ALTA FIRMA S.R.L."}, "holder is not the selected company"),
        ({"holder": "GRUP ATELIER NORD S.R.L."}, "holder is not the selected company"),  # a name holding the firm's
        ({"holder": "ATELIER NORD S.A."}, "holder is not the selected company"),  # another legal form
        ({"period": ("1 October 2026", "15 October 2026")}, "full calendar month"),
        ({"period": ("1 October 2026", "30 November 2026")}, "several months"),
        ({"jar": "Jar"}, "IBAN missing"),  # a jar never prints an IBAN: one that does isn't a jar
    ],
)
def test_a_statement_of_another_holder_or_not_one_whole_month_is_refused(nord, tmp_path, change, error):
    with pytest.raises(statements.StatementError, match=error):
        wise.parse_text(pdf_text(pdf(tmp_path, page(**change))), "NORD")


@pytest.mark.parametrize(
    "edit",
    [
        lambda t: t.replace("39.81 EUR", "39.80 EUR"),  # the closing balance isn't the newest line's
        lambda t: t.replace("102.15\n", "102.16\n"),  # a balance that doesn't follow from the line before
        lambda t: t.replace("  5 October 2026 | Card", "  5 October 2026 Card"),  # a line without its details
        lambda t: t.replace("  Description", "  Descriere"),  # no column header: its lines can't be placed
        lambda t: t.replace("1/1", "1/2"),  # a page left out
        lambda t: t.replace("EUR on 31 October", "EUR on 30 October"),  # a closing balance of another day
        lambda t: t.replace("  9 October 2026 |", "  9 November 2026 |"),  # a line outside the period
        lambda t: t.replace(" " * 19 + "-50.00", "-50.00" + " " * 19),  # an outgoing amount under Incoming
        lambda t: t.replace(BE_SHOWN, "BE71 9050 0000 0009"),  # an IBAN that isn't the firm's
    ],
)
def test_lines_that_dont_give_the_balances_or_cant_be_placed_refuse_the_statement(nord, tmp_path, edit):
    text = pdf_text(pdf(tmp_path, page()))
    assert edit(text) != text
    with pytest.raises(statements.StatementError):
        st = wise.parse_text(edit(text), "NORD")
        assert st.txs, "a statement read without its lines"


def test_a_balance_without_the_firms_wise_account_is_refused(ledger, tmp_path):
    with pytest.raises(statements.StatementError, match="Wise account"):
        wise.parse_text(pdf_text(pdf(tmp_path, page(own_iban=False, currency="USD"))), "NORD")


def test_a_file_merging_balances_of_different_months_is_refused(nord, tmp_path):
    nov = ("1 November 2026", "30 November 2026")
    text = pdf_text(pdf(tmp_path, page(moves=()), page(own_iban=False, currency="USD", moves=(), period=nov)))
    with pytest.raises(statements.StatementError, match="several months"):
        wise.parse_text(text, "NORD")


def zipped(tmp_path, *pages) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for n, p in enumerate(pages):
            z.writestr(f"statement_{n}_{n}.pdf", pdf(tmp_path, p, name=f"{n}.pdf"))
        z.writestr("__MACOSX/._statement_0.pdf", b"not a pdf")
    return out.getvalue()


def test_a_months_zip_imports_each_balance_and_learns_those_without_an_iban(nord, tmp_path):
    data = zipped(
        tmp_path, page(), page(own_iban=False, currency="USD", moves=()), page(own_iban=False, jar="Jar", moves=())
    )
    r = su.accept(nord, "NORD", "", data, "application/zip")
    assert (r["status"], r["month"]) == ("added", "2026-10")
    docs = nord.documents(kind="statement")
    assert len(docs) == 3 and all(d["path"].endswith(".pdf") for d in docs)
    learned = [a for a in companies.get("NORD").accounts if companies.balance_parts(a.iban)]
    assert sorted((a.currency, a.bank, a.opened) for a in learned) == [
        ("EUR", "wise", "2026-10"),
        ("USD", "wise", "2026-10"),
    ]
    rows = nord.db.execute("SELECT DISTINCT iban FROM statement_txs WHERE company='NORD'").fetchall()
    assert [r[0] for r in rows] == [WISE]  # only the EUR balance moved
    assert su.accept(nord, "NORD", "wise", data, "application/zip")["status"] == "duplicate"
    # a stored one is read again as it was imported, as a neighbouring month's evidence too
    for doc in docs:
        stored = intake._read_evidence(nord, doc, "NORD")
        assert intake.statement_ibans(stored) == sorted(intake.json.loads(doc["accounts"]))


def test_next_month_owes_every_learned_balance(nord, tmp_path):
    su.accept(
        nord, "NORD", "", zipped(tmp_path, page(), page(own_iban=False, currency="USD", moves=())), "application/zip"
    )
    nov = ("1 November 2026", "30 November 2026")
    moves = [("2 November 2026", "Cashback", Decimal("1.00"), "Transaction: BALANCE_CASHBACK-1")]
    r = su.accept(
        nord,
        "NORD",
        "wise",
        pdf(tmp_path, wise_page(HOLDER, nov, "EUR", Decimal("39.81"), moves, iban=WISE)),
        "application/pdf",
    )
    # BT's statement is owed too: the month is complete only with every bank's
    assert r["missing"] == ["EUR 0001", "RON 0001", f"USD {WISE[-4:]}"] and f"USD ••••{WISE[-4:]}" in r["message"]


def test_a_zip_is_stored_whole_or_not_at_all(nord, tmp_path):
    """A ZIP whose second balance overlaps a stored statement stores none of them: nothing settled, nothing to retry."""
    su.accept(nord, "NORD", "", pdf(tmp_path, page(own_iban=False, currency="USD", moves=())), "application/pdf")
    usd_again = page(own_iban=False, currency="USD", moves=(SENT,))  # another USD October: an overlap
    with pytest.raises(su.Refused):
        su.accept(nord, "NORD", "", zipped(tmp_path, page(), usd_again), "application/zip")
    assert len(nord.documents(kind="statement")) == 1
    assert not nord.db.execute("SELECT 1 FROM statement_txs WHERE iban=?", (WISE,)).fetchone()


@pytest.mark.parametrize("after", [False, True])
def test_a_zip_refused_while_storing_records_nothing(nord, tmp_path, monkeypatch, after):
    """Storage failing at its second balance, before or after its file is in place: no document, no line, no file
    and no journal of the ZIP remain."""
    replace, calls = intake.os.replace, []

    def failing(*a, **kw):
        calls.append(a)
        if len(calls) == 2 and not after:
            raise OSError("no space")
        replace(*a, **kw)
        if len(calls) == 2:
            raise OSError("fsync failed")

    monkeypatch.setattr(intake.os, "replace", failing)
    with pytest.raises(su.Refused):
        su.accept(nord, "NORD", "", zipped(tmp_path, page(), page(own_iban=False, currency="USD")), "application/zip")
    assert not nord.documents(kind="statement") and not nord.db.execute("SELECT 1 FROM statement_txs").fetchone()
    assert not list((tmp_path / "NORD").rglob("*.pdf")) and not list((tmp_path / "NORD").rglob(".statement-*"))
    assert not nord.db.execute("SELECT 1 FROM meta WHERE key LIKE 'statement_import:%' AND value!=''").fetchone()


def test_a_zip_of_two_months_is_refused(nord, tmp_path):
    nov = ("1 November 2026", "30 November 2026")
    with pytest.raises(su.Refused):
        su.accept(nord, "NORD", "", zipped(tmp_path, page(), page(moves=(), period=nov)), "application/zip")
    assert not nord.documents(kind="statement")


@pytest.mark.parametrize(
    "data,ctype,message",
    [
        ("bt", "application/zip", su.MIXED),
        ("empty", "application/zip", su.NOT_A_STATEMENT),
        ("other", "application/pdf", su.WRONG_COMPANY),
        ("usd-no-account", "application/pdf", "contul Wise"),
    ],
)
def test_a_wise_upload_that_isnt_this_firms_is_refused_before_anything_is_stored(nord, tmp_path, data, ctype, message):
    from test_statement_accounts import bt_files

    if data == "bt":
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("a.pdf", pdf(tmp_path, page()))
            z.writestr("b.pdf", bt_files(tmp_path)[0].read_bytes())
        body = out.getvalue()
    elif data == "empty":
        body = zipped(tmp_path)
    elif data == "other":
        body = pdf(tmp_path, page(holder="ALTA FIRMA S.R.L."))
    else:
        set_firm("NORD", dataclasses.replace(companies.get("NORD"), accounts=companies.get("NORD").accounts[:2]))
        body = pdf(tmp_path, page(own_iban=False, currency="USD"))
    with pytest.raises(su.Refused) as e:
        su.accept(nord, "NORD", "", body, ctype)
    assert message in e.value.message and not nord.documents(kind="statement")


def test_the_operator_cli_imports_a_wise_pdf_and_mail_never_does(nord, tmp_path):
    path = tmp_path / "statement.pdf"
    path.write_bytes(pdf(tmp_path, page()))
    assert recon.ingest_file(nord, path)["status"] == "refused"
    assert recon.ingest_files(nord, [path])[0]["status"] == "added"


def test_wise_is_found_from_its_belgian_iban_and_an_older_account_gets_it_on_upgrade(tmp_path, monkeypatch):
    assert banks.for_iban(WISE).id == "wise" and banks.for_iban(iban("BE00967000000001")).id == "wise"
    assert banks.for_iban(iban("BE00539000000001")) is None and not banks.BY_ID["wise"].statement_password
    path = tmp_path / "previous.db"
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "SCHEMA_VERSION", migrations.MIGRATIONS.index(migrations.wise_accounts))
        Ledger(path).close()
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO firms(key,name,legal_name,cui,palette) VALUES('EX','Ex','Ex SRL','1','amber')")
        for n, (account, bank) in enumerate(
            ((WISE, ""), (iban("BE00539000000001"), ""), ("RO00XXXX0000000000000001", ""))
        ):
            db.execute(
                "INSERT INTO firm_accounts(company,position,iban,currency,bank,pays,retired) VALUES('EX',?,?,'EUR',?,0,'')",
                (n, account, bank),
            )
    with closing(Ledger(path)) as L:
        assert [r[0] for r in L.db.execute("SELECT bank FROM firm_accounts ORDER BY position")] == ["wise", "", ""]
