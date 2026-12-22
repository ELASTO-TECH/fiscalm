"""Receipts merchants send as a mail's text (fiscalm.mailed_receipts): kept and linked to the card debit they are of,
only when the mail, the amounts and the days leave one answer. Synthetic data."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from synthetic_world import _ef
from test_links import TODAY, _record, _rows, _tx

from fiscalm import integrations, links, mailed_receipts, order_mail, purchases, recon
from fiscalm.ai import AIError, Unavailable
from fiscalm.api import state as api
from fiscalm.ledger import Ledger, LinkRefused, finance_home
from fiscalm.mail import imap
from fiscalm.pdftext import pdf_text

DAY = TODAY - timedelta(days=4)  # the debits' day; their mails come two days before


def _mail(n: int = 1, total: str = "24.50", day: date = DAY - timedelta(days=2), **kw) -> dict:
    mail = {
        "key": f"imap:<ride{n}@curse.example>",
        "sender": "Curse Bonuri <bonuri@curse.example>",
        "subject": "Cursa ta 🚕 de luni",
        "date": day,
        "lines": f"Mulțumim pentru cursă\nTotal\nRON {total}\nTarif\nRON {total}\nCard ••••4321\nCursa {n}",
        "domain": "curse.example",
        "firms": "all",
        "account": _mail.account,
        "attached": False,
        "cut": False,
        "complete": True,
    } | kw
    return {"every": mail["lines"]} | mail


def _debit(L, n: int = 1, amount: str = "24.50", *, co: str = "NORD", text: str = "CURSE *TRIP Amsterdam", **kw) -> str:
    fields = {"card_last4": "1234", "day": DAY} | kw
    key = _record(L, co, _tx(n, "debit", amount, counterparty=text, **fields))[0]
    if fields["card_last4"] and not L.card_owner(co, fields["card_last4"]):
        L.assign_card(co, key, co)
    return key


def _settle(L, *mails: dict, today: date = TODAY, said: dict | None = None, ask=None, co: str = "NORD") -> dict:
    """One run; the AI says each mail is a receipt of its own total, or what `said` has for its key."""

    def answer(system, prompt, schema):
        shown = json.loads(prompt)["mails"]
        _settle.asked.append([m["mail"] for m in shown])
        texts = {m["key"]: order_mail.text(m) for m in mails}
        totals = {m["mail"]: str(order_mail._totals(texts[m["mail"]], "RON")[0]) for m in shown}
        plain = [{"mail": m["mail"], "kind": "receipt", "total": totals[m["mail"]], "currency": "RON"} for m in shown]
        return {"mails": [a | (said or {}).get(a["mail"], {}) for a in plain]}

    def read(word, start, end):
        _settle.searched.append(word)
        return [m for m in mails if start <= m["date"] <= end]

    return mailed_receipts.settle(L, co, api.state(L, co)["transactions"]["rows"], today, ask or answer, read)


@pytest.fixture(autouse=True)
def _mailbox(ledger):
    _settle.asked, _settle.searched = [], []
    fields = {
        "host": "imap.example.com",
        "username": "cutie",
        "password": "synthetic",
        "from_address": "a@firma.example",
    }
    _mail.account = integrations.add(ledger, "mail", "Cutie", fields)["id"]


def _linked(L, *keys: str) -> list[str | None]:
    """The subject line of the mail kept for each debit, by the ride's number; None for a debit left alone."""
    out = []
    for key in keys:
        e = _rows(L)[key]["explanation"]
        path = L.document(e["document"])["path"] if e else None
        out.append(pdf_text(path).split("Cursa ")[-1].split()[0] if path else None)
    return out


def test_a_merchants_mailed_receipt_explains_its_debit_and_an_undo_removes_it(ledger, live):
    key = _debit(ledger)
    assert _settle(ledger, _mail()) == {"sent": 1, "linked": 1}
    e = _rows(ledger)[key]["explanation"]
    assert (e["kind"], e["link"]["rule"], e["link"]["by"]) == ("receipt", "mail", "")
    doc = dict(ledger.document(e["document"]))
    assert (doc["company"], doc["amount"], doc["currency"], doc["doc_date"], doc["card_last4"], doc["vendor"]) == (
        "NORD",
        "24.50",
        "RON",
        DAY.isoformat(),
        "1234",
        "Curse",
    )
    text = pdf_text(doc["path"])
    assert "Mulțumim pentru cursă" in text and "bonuri@curse.example" in text and "RON 24.50" in text
    shown = next(d for d in api.state(ledger, "NORD")["documents"] if d["id"] == doc["sha"])
    assert shown["mail"]["sender"].startswith("Curse Bonuri") and not shown["held"]
    # it is that debit's alone: an equal payment elsewhere is not explained by it
    other = _debit(ledger, 2, text="ALT MAGAZIN")
    assert _rows(ledger)[other]["explanation"] is None
    assert doc["sha"] not in {r["sha"] for r in recon._receipts(ledger, "NORD")}
    # nothing is asked or searched again for it
    assert _settle(ledger, _mail(), today=TODAY + timedelta(days=1)) == {"sent": 0, "linked": 0}
    links.unlink(ledger, "NORD", key, e["link"]["id"])
    assert ledger.document(doc["sha"]) is None and _rows(ledger)[key]["explanation"] is None
    assert not Path(doc["path"]).exists()
    assert not ledger.db.execute("SELECT 1 FROM mail_documents").fetchone()
    assert _settle(ledger, _mail(), today=TODAY + timedelta(days=2)) == {"sent": 0, "linked": 0}  # a person said no


@pytest.mark.parametrize(
    "change",
    [
        {"domain": ""},  # nobody vouches for the sender
        {"domain": "curse-bonuri.example"},
        {"domain": "example"},
        {"complete": False},
        {"collides": True},
        {"attached": True},  # its receipt is the file, which mail intake reads
        {"firms": ("STUDIO9",)},
        {"lines": "Total: RON 24.51"},
        {"lines": "Ai economisit RON 24.50"},  # not a total
        {"lines": "Total RON 24.50\n" + "x" * mailed_receipts.TEXT_MAX},
        {"lines": "Total RON 24.50\nTotal cu bacșiș RON 26.50"},  # which of them was charged
        {"lines": "Total RON 24.50\nVisa ••••4321 RON 20.00\nVisa ••••8765 RON 4.50"},  # paid by two cards
        {"lines": "Total RON 24.50\n收据"},  # the copy could not print it
        {"date": DAY - timedelta(days=order_mail.BEFORE + 1)},
        {"date": DAY + timedelta(days=order_mail.AFTER + 1)},
        {"lines": "Total RON 24.50\nClient: Studio 9 SRL"},  # another of the firms
    ],
)
def test_a_mail_that_is_not_surely_the_debits_receipt_is_left(ledger, live, change):
    key = _debit(ledger)
    assert _settle(ledger, _mail(**change), today=DAY + timedelta(days=mailed_receipts.WAIT))["linked"] == 0
    assert _linked(ledger, key) == [None] and not ledger.documents(kind="receipt")


@pytest.mark.parametrize(
    "said", [{"kind": "other"}, {"total": "49.00"}, {"total": "mult"}, {"currency": "EUR"}, {"mail": "x"}]
)
def test_the_ai_must_call_it_a_receipt_of_the_same_total(ledger, live, said):
    key, mail = _debit(ledger), _mail()
    assert _settle(ledger, mail, said={mail["key"]: said}) == {"sent": 1, "linked": 0}
    assert _linked(ledger, key) == [None]


@pytest.mark.parametrize(
    ("debits", "mails", "linked"),
    [
        ([0, 3], [-2, 1], ["1", "2"]),  # each its own, in order
        ([0, 0], [-1, -1], ["1", "2"]),
        ([0, 3], [-2], [None, None]),  # one receipt missing: whose it is, is a guess
        ([0], [-2, -1], [None]),  # one too many: its debit may not be here yet
        ([0, 40], [-2, 38, 39], ["1", None]),  # a doubt elsewhere stays there
        ([0, 12], [-9, 10], ["1", "2"]),
    ],
)
def test_equal_payments_take_their_receipts_only_when_the_counts_agree(ledger, live, debits, mails, linked):
    first = TODAY - timedelta(days=60)
    keys = [_debit(ledger, n, day=first + timedelta(days=d)) for n, d in enumerate(debits)]
    sent = [_mail(n, day=first + timedelta(days=d)) for n, d in enumerate(mails, 1)]
    for run in range(3):  # a month of a merchant at a time
        _settle(ledger, *sent, today=TODAY + timedelta(days=run))
    assert _linked(ledger, *keys) == linked


def test_equal_payments_wait_until_every_receipt_of_theirs_could_have_come(ledger, live):
    old, new = _debit(ledger), _debit(ledger, 2, day=TODAY - timedelta(days=1))
    mails = [_mail(), _mail(2, day=TODAY - timedelta(days=2))]  # the second may be of a ride not in the bank yet
    assert _settle(ledger, *mails)["linked"] == 0
    assert _settle(ledger, *mails, today=TODAY + timedelta(days=2))["linked"] == 2
    assert _linked(ledger, old, new) == ["1", "2"]


def test_another_firms_equal_payment_has_a_receipt_too_and_only_the_card_tells_them_apart(ledger, live):
    mine, theirs = _debit(ledger), _debit(ledger, 2, co="STUDIO9", card_last4="9876", iban="RO24BTRLRONCRT0000000009")
    days = iter(TODAY + timedelta(days=n) for n in range(9))
    assert _settle(ledger, _mail(), today=next(days))["linked"] == 0
    assert _settle(ledger, _mail(), _mail(2), today=next(days))["linked"] == 0  # whose is which
    named = [_mail(n, lines=f"Total RON 24.50\nVisa ••••{card}\nCursa {n}") for n, card in ((3, "9876"), (4, "1234"))]
    assert _settle(ledger, *named, today=next(days))["linked"] == 1 and _linked(ledger, mine) == ["4"]
    assert _settle(ledger, *named, today=next(days), co="STUDIO9") == {"sent": 0, "linked": 1}
    (row,) = api.state(ledger, "STUDIO9")["transactions"]["rows"]
    assert row["id"] == theirs and "Cursa 3" in pdf_text(ledger.document(row["explanation"]["document"])["path"])


@pytest.mark.parametrize(
    ("cards", "linked"),
    [
        (("1234", "1234"), ["1", "2"]),
        (("4321", "4321"), ["1", "2"]),  # a phone's wallet: a number the bank never shows, the same on both
        (("4321", "1234"), ["1", "2"]),
        (("4321", "8765"), [None, None]),  # two numbers no card explains: somebody else's payment may be one
        (("9876", "1234"), [None, None]),  # the first is of another of the firm's cards
    ],
)
def test_the_card_a_receipt_names(ledger, live, cards, linked):
    keys = [_debit(ledger, n, day=DAY - timedelta(days=3 - n)) for n in (1, 2)]
    ledger.assign_card("NORD", _debit(ledger, 3, "99.00", card_last4="9876", text="ALT MAGAZIN"), "NORD")
    mails = [
        _mail(n, lines=f"Total RON 24.50\nVisa ••••{card}\nCursa {n}", day=DAY - timedelta(days=4 - n))
        for n, card in enumerate(cards, 1)
    ]
    _settle(ledger, *mails)
    assert _linked(ledger, *keys) == linked


@pytest.mark.parametrize(
    "change",
    [
        {"attached": True},
        {"complete": False},
        {"complete": False, "cut": True, "lines": "Mulțumim", "every": "Mulțumim"},  # the rest was never read
        {"complete": False, "lines": "Mulțumim", "every": "Mulțumim Tarif 24.50 lei"},  # only its HTML says it
        {"lines": "Ai plătit RON 24.50"},  # not called a total
        {"attached": True, "lines": "Bonul este atașat"},  # the file may say it
        # one id for two mails, whatever the first one says
        {"collides": True, "complete": False, "lines": "Total RON 9.00", "date": DAY - timedelta(days=11)},
        {"firms": ("STUDIO9",)},
        {"lines": "Total RON 24.50\nTotal cu bacșiș RON 26.50"},
        {"domain": "curse.eu"},  # the same word, another merchant perhaps
    ],
)
def test_a_mail_that_could_be_the_receipt_leaves_the_debit_alone(ledger, live, change):
    key = _debit(ledger)
    assert _settle(ledger, _mail(), _mail(2, **change))["linked"] == 0
    assert _linked(ledger, key) == [None]


def test_two_senders_of_one_name_are_two_merchants(ledger, live):
    keys = [_debit(ledger, n) for n in (1, 2)]
    _settle(ledger, _mail(), _mail(2, domain="curse.eu"))
    assert _linked(ledger, *keys) == [None, None]


def test_each_debit_wants_the_site_its_own_bank_text_names(ledger, live):
    keys = [_debit(ledger, 1, text="CRS* PENDING.CURSE.COM Amsterdam"), _debit(ledger, 2, text="CURSE.EU/B Tallinn")]
    mails = [_mail(n, domain=domain) for n, domain in ((1, "curse.eu"), (2, "curse.com"))]
    _settle(ledger, *mails)
    assert _linked(ledger, *keys) == ["2", "1"]


@pytest.mark.parametrize(("error", "looks"), [(imap.ReadError("off"), 0), (imap.Incomplete("cut"), 1)])
def test_a_mailbox_not_read_to_the_end_links_nothing(ledger, live, error, looks):
    key = _debit(ledger)

    def read(*_):
        raise error

    rows = api.state(ledger, "NORD")["transactions"]["rows"]
    assert mailed_receipts.settle(ledger, "NORD", rows, TODAY, lambda *_: 1 / 0, read) == {"sent": 0, "linked": 0}
    assert purchases._looks(ledger, {"id": key}, mailed_receipts.LOOK)["times"] == looks


def test_what_changed_since_the_mails_were_read_is_seen_under_the_lock(ledger, live, monkeypatch):
    """Another equal debit, an invoice, a receipt, an order, the mailbox's firms, the card's owner: whichever comes
    just before the link."""

    def scope(firms):
        integrations.update(ledger, _mail.account, {}, firm_scope=firms)

    stored, pdf = [], mailed_receipts._pdf
    monkeypatch.setattr(mailed_receipts.invoices, "_store", lambda *a: stored.append(a))
    arrivals = [
        lambda n: _debit(ledger, 100 + n, f"{24 + n}.50", day=DAY - timedelta(days=1)),
        lambda n: _ef(ledger, str(n), "NORD", "Flota SRL", "1001", f"F-{n}", DAY, None, f"{24 + n}.50", status="open"),
        lambda n: ledger.add_document(
            f"{n:064x}", "NORD", "2026-10", "receipt", "x", amount=f"{24 + n}.50", currency="RON", doc_date=DAY
        ),
        lambda n: ledger.set_meta("order:" + keys[n], json.dumps({"tx": keys[n]})),
        lambda n: scope(["STUDIO9"]),
        lambda n: (scope("all"), ledger.db.execute("UPDATE card_owners SET owner='STUDIO9'")),
    ]
    keys = [_debit(ledger, n, f"{24 + n}.50") for n in range(len(arrivals))]
    for n, arrive in enumerate(arrivals):
        mail = _mail(n, f"{24 + n}.50")
        rows = [r for r in api.state(ledger, "NORD")["transactions"]["rows"] if r["id"] == keys[n]]

        def late(m, n=n, arrive=arrive):
            arrive(n)
            return pdf(m)

        monkeypatch.setattr(mailed_receipts, "_pdf", late)
        answer = _receipt(mail, f"{24 + n}.50")
        got = mailed_receipts.settle(ledger, "NORD", rows, TODAY, lambda *_, a=answer: a, lambda *_, m=mail: [m])
        assert got == {"sent": 1, "linked": 0}, n
    assert not stored and not ledger.db.execute("SELECT 1 FROM tx_links").fetchone()


@pytest.mark.parametrize("error", [LinkRefused("changed"), sqlite3.OperationalError("disk full")])
def test_a_link_that_fails_leaves_no_file(ledger, live, monkeypatch, error):
    _debit(ledger)
    monkeypatch.setattr(Ledger, "_close_item", lambda *_: (_ for _ in ()).throw(error))
    with contextlib.suppress(sqlite3.OperationalError):
        assert _settle(ledger, _mail())["linked"] == 0
    assert not list((finance_home() / "NORD" / "documents" / "mail").iterdir()) and not ledger.documents(kind="receipt")


def test_the_answer_about_a_mail_stands_for_no_other(ledger, live):
    key, first = _debit(ledger), _mail()
    assert _settle(ledger, first, said={first["key"]: {"kind": "other"}})["linked"] == 0
    changed = _mail(subject="Chitanța cursei")
    assert _settle(ledger, changed, today=TODAY + timedelta(days=1)) == {"sent": 1, "linked": 1}
    assert _linked(ledger, key) == ["1"]


def test_a_debit_an_invoice_could_be_is_left_to_it(ledger, live):
    key = _debit(ledger)
    _ef(ledger, "1", "NORD", "Curse Flota SRL", "1001", "F-1", DAY, None, "24.50", status="open")
    _settle(ledger, _mail())
    e = _rows(ledger)[key]["explanation"]
    assert not e or e["kind"] != "receipt"


def test_a_romanian_sellers_receipt_waits_for_its_e_factura(ledger, live):
    key = _debit(ledger)
    mail = _mail(lines="Total RON 24.50\nFlota Exemplu S.R.L., CUI 1001\nCursa 1")
    assert _settle(ledger, mail) == {"sent": 1, "linked": 0}
    assert _settle(ledger, mail, today=DAY + timedelta(days=mailed_receipts.WAIT)) == {"sent": 0, "linked": 1}
    assert _linked(ledger, key) == ["1"]


def test_only_open_card_debits_at_a_named_merchant_are_looked_for(ledger, live):
    _debit(ledger, 1, card_last4=None)
    _debit(ledger, 2, text="POS 12 Cluj", amount="30.00")
    _debit(ledger, 3, day=TODAY - timedelta(days=1), amount="31.00")  # its mail may still come
    waited = _debit(ledger, 4, amount="32.00")
    links.await_invoice(ledger, "NORD", waited, "Curse", "Ana")
    assert _settle(ledger, _mail()) == {"sent": 0, "linked": 0} and _settle.searched == []


def test_a_failed_request_costs_a_look_and_an_unavailable_ai_none(ledger, live):
    def failing(error):
        def ask(*_):
            raise error

        return ask

    key = _debit(ledger)
    assert _settle(ledger, _mail(), ask=failing(Unavailable("off"))) == {"sent": 0, "linked": 0}
    assert _settle(ledger, _mail(), ask=failing(AIError("bad"))) == {"sent": 1, "linked": 0}
    assert _settle(ledger, _mail()) == {"sent": 0, "linked": 0}  # looked for today
    assert _settle(ledger, _mail(), today=TODAY + timedelta(days=1)) == {"sent": 1, "linked": 1}
    assert _linked(ledger, key) == ["1"]


def test_what_does_not_fit_one_request_is_asked_in_the_next_run(ledger, live, monkeypatch):
    monkeypatch.setattr(mailed_receipts, "MAILS", 1)
    keys = [_debit(ledger, n, f"{20 + n}.00") for n in (1, 2)]
    mails = [_mail(n, f"{20 + n}.00") for n in (1, 2)]
    assert [_settle(ledger, *mails)["linked"] for _ in range(3)] == [0, 2, 0]
    assert _linked(ledger, *keys) == ["1", "2"] and [len(a) for a in _settle.asked] == [1, 1]


def test_a_merchant_whose_mails_did_not_fit_loses_no_look(ledger, live, monkeypatch):
    monkeypatch.setattr(mailed_receipts, "MAILS", 1)
    keys = [_debit(ledger, 1), _debit(ledger, 2, "31.00", text="ZBOR EXEMPLU")]
    mails = [_mail(), _mail(2, "31.00", domain="zbor.example")]

    def failing(*_):
        raise AIError("bad")

    assert _settle(ledger, *mails, ask=failing) == {"sent": 1, "linked": 0}
    assert sorted(purchases._looks(ledger, {"id": k}, mailed_receipts.LOOK)["times"] for k in keys) == [0, 1]


@pytest.mark.parametrize(
    ("said", "word"),
    [
        ("CURSE *TRIP Amsterdam", "curse"),
        ("CRS* PENDING.CURSE.COM Amsterdam", "curse"),
        ("curse.eu/b tallinn", "curse"),
        ("PAYPAL *PIESE EXEMPLU", "piese"),
        ("PayU*piata-exemplu.ro", "piata-exemplu"),
        ("SQ *12345", ""),
        ("1234567 BUC", ""),
        (None, ""),
    ],
)
def test_the_merchants_word_in_a_bank_text(said, word):
    assert mailed_receipts.merchant(said) == word


def test_a_bank_text_with_the_merchants_site_wants_that_very_site(ledger, live):
    key = _debit(ledger, text="CRS* PENDING.CURSE.COM Amsterdam")
    assert _settle(ledger, _mail())["linked"] == 0
    beside = _mail(domain="other.curse.com")  # another site of the same host is another shop
    assert _settle(ledger, beside, today=TODAY + timedelta(days=1))["linked"] == 0
    assert _settle(ledger, _mail(domain="curse.com"), today=TODAY + timedelta(days=2))["linked"] == 1
    assert _linked(ledger, key) == ["1"]


def test_a_payment_in_another_currency_is_matched_on_what_the_merchant_charged(ledger, live):
    key = _debit(ledger, amount="110.00", orig_amount=Decimal("24.50"), orig_currency="USD")
    canadian = _mail(2, lines="Total CA$24.50\nTotal $24.50\nCursa 2")
    assert _settle(ledger, canadian, ask=lambda *_: _receipt(canadian, "24.50", "USD"))["linked"] == 0
    mail, days = _mail(lines="Total $24.50\nCursa 1"), [TODAY + timedelta(days=n) for n in (1, 2)]
    assert _settle(ledger, mail, today=days[0], ask=lambda *_: _receipt(mail, "24.50", "CAD"))["linked"] == 0
    mail["subject"] = "Bon"
    assert _settle(ledger, mail, today=days[1], ask=lambda *_: _receipt(mail, "24.50", "USD"))["linked"] == 1
    e = _rows(ledger)[key]["explanation"]
    assert (ledger.document(e["document"])["amount"], ledger.document(e["document"])["currency"]) == ("24.50", "USD")


def test_a_ride_that_cost_more_than_first_authorized_takes_the_receipt_of_what_was_booked(ledger, live):
    key = _debit(ledger, orig_amount=Decimal("22.95"), orig_currency="RON")
    assert _settle(ledger, _mail())["linked"] == 1
    assert ledger.document(_rows(ledger)[key]["explanation"]["document"])["amount"] == "24.50"


def _receipt(mail: dict, total: str, currency: str = "RON") -> dict:
    return {"mails": [{"mail": mail["key"], "kind": "receipt", "total": total, "currency": currency}]}


def test_two_connections_link_one_mail_once(ledger, live, monkeypatch):
    keys = [_debit(ledger, n, day=DAY - timedelta(days=n)) for n in (0, 1)]
    monkeypatch.setattr(
        mailed_receipts, "pairs", lambda debits, mails, *_: [(k, mails[0]) for k in PICK[threading.get_ident()]]
    )
    PICK, barrier, done = {}, threading.Barrier(2), []

    def run(key):
        PICK[threading.get_ident()] = [key]
        L = Ledger()
        try:
            mail = _mail()
            rows = api.state(L, "NORD")["transactions"]["rows"]
            barrier.wait(5)
            done.append(
                mailed_receipts.settle(L, "NORD", rows, TODAY, lambda *_: _receipt(mail, "24.50"), lambda *_: [mail])
            )
        finally:
            L.close()

    threads = [threading.Thread(target=run, args=(k,)) for k in keys]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    assert sorted(d["linked"] for d in done) == [0, 1]
    assert len(ledger.documents(kind="receipt")) == 1 and sorted(_linked(ledger, *keys), key=str) == ["1", None]


def test_a_copy_the_accountant_has_stays(ledger, live):
    key = _debit(ledger)
    _settle(ledger, _mail())
    e = _rows(ledger)[key]["explanation"]
    ledger.db.execute("UPDATE documents SET sent_at='2026-11-02' WHERE sha=?", (e["document"],))
    with pytest.raises(LinkRefused):
        links.unlink(ledger, "NORD", key, e["link"]["id"])
    assert ledger.document(e["document"]) and Path(ledger.document(e["document"])["path"]).is_file()


def test_a_copy_in_a_prepared_pack_outlives_the_undo(ledger, live):
    key = _debit(ledger)
    _settle(ledger, _mail())
    e = _rows(ledger)[key]["explanation"]
    ledger.set_meta("pack_shas:NORD:2026-10", json.dumps([e["document"]]))
    ledger.set_pack("NORD", "2026-10", "prepared", "x.zip")
    links.unlink(ledger, "NORD", key, e["link"]["id"])
    doc = ledger.document(e["document"])
    assert doc["amount"] is None and Path(doc["path"]).is_file() and _rows(ledger)[key]["explanation"] is None


def test_the_copy_is_removed_only_through_the_firms_own_folder(ledger, live, tmp_path):
    key = _debit(ledger)
    _settle(ledger, _mail())
    e = _rows(ledger)[key]["explanation"]
    folder, outside = Path(ledger.document(e["document"])["path"]).parent, tmp_path / "outside"
    folder.rename(outside)
    folder.symlink_to(outside)
    with pytest.raises(OSError):
        links.unlink(ledger, "NORD", key, e["link"]["id"])
    assert (outside / f"{e['document']}.pdf").is_file()
