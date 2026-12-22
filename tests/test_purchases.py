"""An online order one card debit paid (fiscalm.purchases): the shop's mail, read by the AI integration, says who sold
what; the engine settles each seller's own invoice only when everything adds up, and asks nobody. Synthetic data."""

from __future__ import annotations

import json
import threading
from datetime import date, timedelta

import pytest
from synthetic_world import _ef, store_lines
from test_links import TODAY, _record, _rows, _tx

from fiscalm import links, purchases
from fiscalm.ai import AIError
from fiscalm.api import state as api
from fiscalm.ledger import USER, Ledger

SHOP, ORDER = "piata-exemplu.ro", "712345678"
DAY = TODAY - timedelta(days=3)  # test_links._tx's day
MAIL = {
    "key": "imap:order@piata-exemplu.ro",
    "sender": f"Piata <comenzi@{SHOP}>",
    "subject": f"Confirmare comandă #{ORDER}",
    "date": DAY,
    "text": "Plata cu cardul a fost acceptată. Produse vândute de Atelier Unu 2 buc 1.200,50 LEI Produse vândute de "
    "depozitul-doi 1 buc 30,00 LEI Cost livrare 12,99 LEI Servicii 1,01 Lei Total: 1.244,50 Lei Produse vândute și "
    "livrate de Casa Trei 1 buc 55,50 LEI Total: 55,50 Lei Piata Exemplu Retail SA",
    "domain": SHOP,
    "firms": "all",
    "complete": True,
}
CHARGES = [
    ("Atelier Unu", "1.200,50"),
    ("depozitul-doi", "30.00"),
    ("Piata Exemplu Retail SA", "12,99 LEI"),
    ("Piata Exemplu Retail SA", "1.01"),
    ("Casa Trei", "55.50"),
]


def _bill(L, mid: str, total: str, *, supplier: str, **kw) -> None:
    _ef(L, mid, "NORD", supplier, f"100{mid}", f"FE-{mid}", DAY + timedelta(days=1), None, total, **kw)


def _debit(L, n: int = 1, amount: str = "1300.00", **kw) -> str:
    return _record(L, "NORD", _tx(n, "debit", amount, counterparty=f"PayU*{SHOP} Bucuresti", **kw))[0]


def _answer(tx: str, charges=CHARGES, *, order: str = ORDER, mail: str = MAIL["key"]) -> dict:
    return {
        "tx": tx,
        "mail": mail,
        "order": order,
        "charges": [{"seller": s, "amount": a} for s, a in charges],
    }


def _settle(L, *answers, mails=(MAIL,), today: date = TODAY, ask=None) -> dict:
    def answer(system, prompt, schema):
        _settle.prompts.append(json.loads(prompt))
        return {"orders": list(answers)}

    rows = api.state(L, "NORD")["transactions"]["rows"]
    return purchases.settle(L, "NORD", rows, today, ask or answer, lambda shop, start, end: list(mails))


@pytest.fixture(autouse=True)
def _no_prompts():
    _settle.prompts = []


def _names(L, home, mid: str, text: str = f"Comanda {ORDER}") -> None:
    """Invoice `mid` says `text` in its XML."""
    store_lines(L, home, "efactura", mid, "NORD", [(text, "1", "H87", "10.00", "10.00", "0")])


def _status(L, *mids: str) -> list[tuple]:
    return [(L.efactura(m)["status"], L.efactura(m)["paid_tx"]) for m in mids]


def test_an_order_settles_every_sellers_invoice_and_one_arriving_later_joins_it(ledger, live, home):
    key = _debit(ledger)
    marked = {"status": "paid", "paid_note": f"{USER} already paid", "paid_at": "2026-10-25T10:00:00"}
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU COM SRL", **marked)
    _bill(
        ledger, "2", "29.99", supplier="Alt Nume SRL"
    )  # sold under a shop name; its XML names the order, one cent off
    _names(ledger, home, "2")
    _bill(ledger, "3", "14.00", supplier="Piata Exemplu Retail SA")
    assert _settle(ledger, _answer(key)) == {"sent": 1, "settled": 1}
    assert [p["tx"] for p in _settle.prompts[0]["payments"]] == [key]
    assert _status(ledger, "1", "2", "3") == [("paid", key)] * 3
    link = _rows(ledger)[key]["explanation"]["link"]
    assert (link["rule"], link["partner"], link["difference"], link["by"]) == ("order", None, "55.51", "")
    assert ORDER in link["note"] and "Casa Trei (55,50 lei)" in link["note"]
    # nothing new: neither the AI nor the ledger is touched again
    assert _settle(ledger, today=TODAY + timedelta(days=1)) == {"sent": 0, "settled": 0}
    _bill(ledger, "4", "55.50", supplier="Casa Trei SRL")
    assert _settle(ledger, today=TODAY + timedelta(days=2)) == {"sent": 0, "settled": 1}
    assert _status(ledger, "1", "2", "3", "4") == [("paid", key)] * 4
    done = _rows(ledger)[key]["explanation"]["link"]
    assert done["difference"] == "0.01" and "Casa Trei" not in done["note"]
    # a person's undo puts back what each invoice was, and no rule explains the debit again
    links.unlink(ledger, "NORD", key, done["id"])
    assert [ledger.efactura(m)["status"] for m in "1234"] == ["paid", "open", "open", "open"]
    assert ledger.efactura("1")["paid_tx"] is None
    assert _settle(ledger, today=TODAY + timedelta(days=3)) == {"sent": 0, "settled": 0}


@pytest.mark.parametrize(
    "change",
    [
        {"charges": CHARGES[:-1]},  # doesn't add up
        {"charges": [*CHARGES[:-1], ("Casa Trei", "55.00"), ("Casa Trei", "0.50")]},  # amounts the mail doesn't have
        {"charges": [*CHARGES[:1], ("depozitul-doi", "30.00"), ("Casa Trei", "69.50")]},
        {"charges": [("Atelier Unu", "1200.50"), *[("Casa Trei", "1.01")] * 2, ("Casa Trei", "97.48")]},  # used twice
        {"charges": [*CHARGES[:-1], ("Alt Magazin", "55.50")]},  # a seller the mail doesn't name
        {"charges": [*CHARGES[:-1], ("Casa Trei", "55,5")]},
        {"charges": [*CHARGES, ("Casa Trei", "30.00"), ("Casa Trei", "-30.00")]},  # 30.00 is there once
        {"order": "799999999"},
        {"order": "comanda"},
        {"mail": "imap:other"},
    ],
    ids=str,
)
def test_an_answer_the_mail_does_not_bear_out_settles_nothing(ledger, live, change):
    key = _debit(ledger)
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU SRL")
    assert _settle(ledger, _answer(key, **change)) == {"sent": 1, "settled": 0}
    assert _status(ledger, "1") == [("open", None)] and _rows(ledger)[key]["explanation"] is None
    assert (
        _settle(ledger, _answer(key), today=TODAY + timedelta(days=1))["sent"] == 0
    )  # the same mail is not asked twice


@pytest.mark.parametrize(
    "change",
    [
        {"domain": "piata-exemplu.ro.example"},
        {"domain": ""},  # not authenticated by the mailbox's provider
        {"complete": False},
        {"collides": True},
        {"firms": ["STUDIO9"]},
        {"text": f"Comanda #{ORDER} 12,00 lei"},  # nothing that adds up to the debit
        {"text": MAIL["text"] + " x" * purchases.MAIL_MAX},
    ],
    ids=lambda c: next(iter(c)),
)
def test_only_the_shops_own_whole_mail_reaches_the_ai(ledger, live, change):
    key = _debit(ledger)
    assert _settle(ledger, _answer(key), mails=[MAIL | change]) == {"sent": 0, "settled": 0} and not _settle.prompts
    late = [MAIL | {"key": "imap:late"}]  # the right mail came later
    got = _settle(ledger, _answer(key, mail="imap:late"), mails=late, today=TODAY + timedelta(days=1))
    assert got["sent"] == 1 and ledger.get_meta("order:" + key)


def test_no_usable_answer_is_asked_again_and_a_debit_without_a_shop_never(ledger, live):
    key = _debit(ledger)
    _record(ledger, "NORD", _tx(2, "debit", "1300.00", counterparty="Magazin fara site"))

    def fail(*_):
        raise AIError("synthetic")

    assert _settle(ledger, ask=fail) == {"sent": 1, "settled": 0}
    assert _settle(ledger, _answer(key))["sent"] == 1 and len(_settle.prompts[0]["payments"]) == 1


def test_two_equal_payments_to_one_shop_are_left_alone(ledger, live):
    _debit(ledger), _debit(ledger, 2, day=DAY - timedelta(days=1))
    assert _settle(ledger) == {"sent": 0, "settled": 0}


@pytest.mark.parametrize(
    "case", ["two invoices", "a cent off", "another firm's name", "too old", "paid", "another order"]
)
def test_an_invoice_that_is_not_surely_the_sellers_is_named_as_missing(ledger, live, home, case):
    key = _debit(ledger)
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU SRL")
    supplier = "Casa Patru SRL" if case == "another firm's name" else "Casa Trei SRL"
    paid = {"status": "paid", "paid_note": "statement x", "paid_tx": "f" * 20} if case == "paid" else {}
    _bill(ledger, "2", "55.49" if case == "a cent off" else "55.50", supplier=supplier, **paid)
    if case == "two invoices":
        _bill(ledger, "3", "55.50", supplier="Casa Trei SRL")
    if case == "too old":
        ledger.db.execute("UPDATE efactura SET issue_date=? WHERE message_id='2'", ((DAY - timedelta(9)).isoformat(),))
    if case == "another order":  # an earlier order of the firm still waits for the same part
        other = _debit(ledger, 5, "55.50", day=DAY - timedelta(days=20))
        order = {"tx": other, "company": "NORD", "shop": SHOP, "order": "711111111", "date": DAY.isoformat()}
        order |= {"currency": "RON", "parts": [{"seller": "Casa Trei", "amount": "55.50"}]}
        ledger.set_meta("order:" + other, json.dumps(order))
    before = _status(ledger, "2")
    assert _settle(ledger, _answer(key))["settled"] == 1
    assert _status(ledger, "1", "2") == [("paid", key), *before]
    assert "Casa Trei (55,50 lei)" in _rows(ledger)[key]["explanation"]["link"]["note"]
    if case == "another order":  # the invoice says which of the two it is
        _names(ledger, home, "2")
        assert _settle(ledger, today=TODAY + timedelta(days=1))["settled"] == 1
        assert _status(ledger, "2") == [("paid", key)]


def test_one_order_takes_one_debit(ledger, live):
    first, second = _debit(ledger), _debit(ledger, 2, day=DAY - timedelta(days=30))
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU SRL")
    assert _settle(ledger, _answer(first), _answer(second))["settled"] == 1
    assert len(ledger.meta_values("order:")) == 1


def test_a_mail_proof_gives_way_to_the_debit_and_comes_back_with_an_undo(ledger, live):
    key = _debit(ledger)
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU SRL")
    ledger.set_meta("ef-judged:1:imap:paid", "2026-10-25")
    assert ledger.mark_efactura_paid("1", "mail: confirmed", tx="ef-proof:imap:paid")
    assert _settle(ledger, _answer(key))["settled"] == 1 and _status(ledger, "1") == [("paid", key)]
    links.unlink(ledger, "NORD", key, _rows(ledger)[key]["explanation"]["link"]["id"])
    assert _status(ledger, "1") == [("paid", "ef-proof:imap:paid")]


def test_two_connections_settle_one_order_once(ledger, live, monkeypatch):
    key = _debit(ledger)
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU SRL")
    assert _settle(ledger, _answer(key), mails=[]) == {"sent": 0, "settled": 0}
    rows = api.state(ledger, "NORD")["transactions"]["rows"]
    order = purchases._checked(_answer(key), MAIL, SHOP, next(r for r in rows if r["id"] == key))
    ledger.set_meta("order:" + key, json.dumps(order))
    gate, got, link_tx = threading.Barrier(2), [], Ledger.link_tx

    def together(self, *args):  # both have matched the invoice before either writes
        gate.wait(timeout=10)
        return link_tx(self, *args)

    monkeypatch.setattr(Ledger, "link_tx", together)

    def run() -> None:
        L = Ledger(timeout=10)
        try:
            got.append(purchases.settle(L, "NORD", rows, TODAY)["settled"])
        finally:
            L.close()

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(got) == [0, 1] and _status(ledger, "1") == [("paid", key)]
    assert ledger.db.execute("SELECT count(*) FROM tx_link_items").fetchone()[0] == 1


@pytest.mark.parametrize(
    "text, shop",
    [
        ("PayU*Piata-Exemplu.ro Bucuresti", "piata-exemplu.ro"),
        ("PayU*PIATA. ro/marketplace Banca", "piata.ro"),
        ("help.curse.example.com", "example.com"),
        ("S.C. FIRMA S.R.L. str. Lalelelor", ""),
        ("unu.ro doi.ro", ""),
        (None, ""),
    ],
)
def test_the_shops_site_is_read_from_the_banks_text(text, shop):
    assert purchases.site(text) == shop
