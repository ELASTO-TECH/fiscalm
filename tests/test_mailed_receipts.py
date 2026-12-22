"""Receipts merchants send as a mail's text (fiscalm.mailed_receipts): kept and linked to the card debit they are of,
only when the mail, the amounts and the days leave one answer. Synthetic data."""

from __future__ import annotations

import json
import threading
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from synthetic_world import _ef
from test_links import TODAY, _record, _rows, _tx

from fiscalm import links, mailed_receipts, order_mail, recon
from fiscalm.ai import AIError, Unavailable
from fiscalm.api import state as api
from fiscalm.ledger import Ledger, LinkRefused
from fiscalm.pdftext import pdf_text

DAY = TODAY - timedelta(days=4)  # the debits' day; their mails come two days before


def _mail(n: int = 1, total: str = "24.50", day: date = DAY - timedelta(days=2), **kw) -> dict:
    return {
        "key": f"imap:<ride{n}@curse.example>",
        "sender": "Curse Bonuri <bonuri@curse.example>",
        "subject": "Cursa ta 🚕 de luni",
        "date": day,
        "lines": f"Mulțumim pentru cursă\nTotal\nRON {total}\nTarif\nRON {total}\nCard ••••4321\nCursa {n}",
        "domain": "curse.example",
        "firms": "all",
        "digest": f"digest-{n}",
        "attached": False,
        "complete": True,
    } | kw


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
        totals = {m["key"]: str(order_mail._totals(order_mail.text(m), "RON")[0]) for m in mails}
        plain = [{"mail": m["mail"], "kind": "receipt", "total": totals[m["mail"]]} for m in shown]
        return {"mails": [a | (said or {}).get(a["mail"], {}) for a in plain]}

    def read(word, start, end):
        _settle.searched.append(word)
        return [m for m in mails if start <= m["date"] <= end]

    return mailed_receipts.settle(L, co, api.state(L, co)["transactions"]["rows"], today, ask or answer, read)


@pytest.fixture(autouse=True)
def _nothing_asked():
    _settle.asked, _settle.searched = [], []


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
        {"date": DAY - timedelta(days=order_mail.BEFORE + 1)},
        {"date": DAY + timedelta(days=order_mail.AFTER + 1)},
        {"lines": "Total RON 24.50\nClient: Studio 9 SRL"},  # another of the firms
    ],
)
def test_a_mail_that_is_not_surely_the_debits_receipt_is_left(ledger, live, change):
    key = _debit(ledger)
    assert _settle(ledger, _mail(**change), today=DAY + timedelta(days=mailed_receipts.WAIT))["linked"] == 0
    assert _linked(ledger, key) == [None] and not ledger.documents(kind="receipt")


@pytest.mark.parametrize("said", [{"kind": "other"}, {"total": "49.00"}, {"total": "mult"}, {"mail": "x"}])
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


def test_another_firms_equal_payment_counts_too(ledger, live):
    mine, theirs = _debit(ledger), _debit(ledger, 2, co="STUDIO9", card_last4="9876", iban="RO24BTRLRONCRT0000000009")
    assert _settle(ledger, _mail())["linked"] == 0
    assert _settle(ledger, _mail(), _mail(2), today=TODAY + timedelta(days=1))["linked"] == 1
    assert _linked(ledger, mine) == ["1"]
    assert _settle(ledger, _mail(), _mail(2), today=TODAY + timedelta(days=1), co="STUDIO9") == {"sent": 0, "linked": 1}
    assert ledger.document(api.state(ledger, "STUDIO9")["transactions"]["rows"][0]["explanation"]["document"])
    assert {r["id"] for r in api.state(ledger, "STUDIO9")["transactions"]["rows"]} == {theirs}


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
    assert _settle(ledger, _mail(domain="mail.curse.com"), today=TODAY + timedelta(days=1))["linked"] == 1
    assert _linked(ledger, key) == ["1"]


def test_a_payment_in_another_currency_is_matched_on_what_the_merchant_charged(ledger, live):
    key = _debit(ledger, amount="110.00", orig_amount=Decimal("24.50"), orig_currency="USD")
    mail = _mail(lines="Total $24.50\nCursa 1")
    assert _settle(ledger, mail, ask=lambda *_: _receipt(mail, "24.50"))["linked"] == 1
    e = _rows(ledger)[key]["explanation"]
    assert (ledger.document(e["document"])["amount"], ledger.document(e["document"])["currency"]) == ("24.50", "USD")


def test_a_ride_that_cost_more_than_first_authorized_takes_the_receipt_of_what_was_booked(ledger, live):
    key = _debit(ledger, orig_amount=Decimal("22.95"), orig_currency="RON")
    assert _settle(ledger, _mail())["linked"] == 1
    assert ledger.document(_rows(ledger)[key]["explanation"]["document"])["amount"] == "24.50"


def _receipt(mail: dict, total: str) -> dict:
    return {"mails": [{"mail": mail["key"], "kind": "receipt", "total": total}]}


def test_two_connections_link_one_mail_once(ledger, live, monkeypatch):
    keys = [_debit(ledger, n, day=DAY - timedelta(days=n)) for n in (0, 1)]
    monkeypatch.setattr(
        mailed_receipts, "pairs", lambda debits, mails: [(k, mails[0]) for k in PICK[threading.get_ident()]]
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
