"""What a card debit paid, as its merchant's mails say (fiscalm.purchases), read by the AI integration: an online order,
whose sellers' invoices the engine settles when everything adds up, or a receipt that is only a mail, filed as a
document. Nobody is asked. Synthetic data."""

from __future__ import annotations

import json
import re
import threading
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from synthetic_world import _ef, _iban, store_lines
from test_links import TODAY, _link, _record, _rows, _tx

from fiscalm import ai_explain, cli, links, mailed_receipts, order_mail, purchases
from fiscalm.ai import AIError, Unavailable
from fiscalm.api import state as api
from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura
from fiscalm.ledger import USER, Ledger, LinkRefused

SHOP, ORDER, OWNER = "piata-exemplu.ro", "712345678", "Piata Exemplu Retail SA"
DAY = TODAY - timedelta(days=3)  # test_links._tx's day
IBAN = _iban("BTRL0000000000000001")
MAIL = {
    "key": "imap:order@piata-exemplu.ro",
    "sender": f"Piata <comenzi@{SHOP}>",
    "subject": f"Confirmare comandă #{ORDER}",
    "date": DAY,
    "lines": "Plata cu cardul a fost acceptată.\nProduse vândute de\nAtelier Unu\n2 buc\n1.200,50 LEI\nProduse vândute "
    "de\ndepozitul-doi\n1 buc\n30,00 LEI\nCost livrare\n12,99 LEI\nServicii\n1,01 Lei\nTotal:\n1.244,50 Lei\nProduse "
    "vândute și livrate de\nCasa Trei\n1 buc\nCod produs: 88001234\n55,50 LEI\nTotal: 55,50 Lei\n"
    f"Piata Exemplu Retail SA\n{IBAN}",
    "domain": SHOP,
    "firms": "all",
    "account": "7",
    "attached": False,
    "cut": False,
}
CHARGES = [
    ("Atelier Unu", "1200.50"),
    ("depozitul-doi", "30.00"),
    ("Piata Exemplu Retail SA", "12.99"),
    ("Piata Exemplu Retail SA", "1.01"),
    ("Casa Trei", "55.50"),
]


def _mail(*sold: tuple[str, str], total: str, extra: str = "", **kw) -> dict:
    """The shop's mail of an order of these (seller, amount) products, then `extra` and its total."""
    lines = "".join(f"Vândut de: {seller}\n1 buc\n{amount} lei\n" for seller, amount in sold)
    return MAIL | {"lines": f"{lines}{extra}\nTotal: {total} lei"} | kw


def _bill(L, mid: str, total: str, *, supplier: str, cui: str = "", **kw) -> None:
    _ef(L, mid, "NORD", supplier, cui or f"100{mid}", f"FE-{mid}", DAY + timedelta(days=1), None, total, **kw)


def _debit(L, n: int = 1, amount: str = "1300.00", *, firm: str = "NORD", **kw) -> str:
    card = {"card_last4": "1234"} | kw
    key = _record(L, firm, _tx(n, "debit", amount, counterparty=f"PayU*{SHOP} Bucuresti", **card))[0]
    if card["card_last4"] and not L.card_owner(firm, card["card_last4"]):
        L.assign_card(firm, key, firm)
    return key


def _answer(tx: str, charges=CHARGES, *, order: str = ORDER, mail: str = MAIL["key"]) -> dict:
    return {
        "tx": tx,
        "mail": mail,
        "kind": "order",
        "order": order,
        "charges": [{"seller": s, "amount": a, "shop": s == OWNER} for s, a in charges],
    }


def _settle(L, *answers, mails=None, today: date = TODAY, ask=None, firm: str = "NORD") -> dict:
    """One run for the firm; `mails` (None: as in the last run) is what the mailbox holds."""
    _settle.mails = _settle.mails if mails is None else mails

    def answer(system, prompt, schema):
        _settle.prompts.append(json.loads(prompt))
        return {"answers": list(answers)}

    def read(word, start, end):
        return [m for m in _settle.mails if word in m["sender"].lower() and start <= m["date"] <= end]

    rows = api.state(L, firm)["transactions"]["rows"]
    got = purchases.settle(L, firm, rows, today, ask or answer, read)
    return {k: n for k, n in got.items() if k != "asked" and (n or k != "filed")}


@pytest.fixture(autouse=True)
def _one_mail():
    _settle.prompts, _settle.mails = [], [MAIL]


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
    assert IBAN not in str(_settle.prompts) and IBAN[-4:] in str(_settle.prompts)  # masked before it leaves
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
        {"charges": [*CHARGES[:1], ("depozitul-doi", "30.00"), ("Casa Trei", "69.50")]},  # an amount it doesn't write
        {"charges": [*CHARGES[:-1], ("Alt Magazin", "55.50")]},  # a seller the mail doesn't name
        {"charges": [*CHARGES[:-1], ("Casa Trei", "55,5")]},
        {"charges": [*CHARGES, ("Casa Trei", "-30.00"), ("depozitul-doi", "30.00")][:-1]},
        {"order": "799999999"},
        {"order": "comanda"},
        {"order": IBAN},  # an account the mail shows is no order number
        {"mail": "imap:other"},
        {"kind": "receipt"},  # the mail writes no amount that is the whole debit
    ],
    ids=str,
)
def test_an_answer_the_mail_does_not_bear_out_settles_nothing(ledger, live, change):
    key = _debit(ledger)
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU SRL")
    kind = {"kind": change.pop("kind", "order")}
    assert _settle(ledger, _answer(key, **change) | kind) == {"sent": 1, "settled": 0}
    assert _status(ledger, "1") == [("open", None)] and _rows(ledger)[key]["explanation"] is None
    assert (
        _settle(ledger, _answer(key), today=TODAY + timedelta(days=1))["sent"] == 0
    )  # the same mail is not asked twice


@pytest.mark.parametrize(
    "change",
    [
        {"domain": "piata-exemplu.ro.example"},
        {"domain": ""},  # not authenticated by the mailbox's provider
        {"cut": True},
        {"collides": True},
        {"firms": ["STUDIO9"]},
        {"lines": f"Comanda #{ORDER} 12,00 lei"},  # nothing that adds up to the debit
        {"lines": MAIL["lines"] + " x" * purchases.MAIL_MAX},
        {"lines": re.sub("(?i)lei", "EUR", MAIL["lines"])},  # charged in another currency
        {"lines": re.sub(r"(\d[\d.]*,\d\d)", r"-\1", MAIL["lines"])},  # money given back
        {"lines": MAIL["lines"] + " Facturat către Studio 9 SRL"},  # another firm's order, in a shared mailbox
        {"date": DAY - timedelta(days=11)},
        {"date": DAY + timedelta(days=3)},
    ],
    ids=lambda c: " ".join(map(str, *c.items()))[:40],
)
def test_only_the_shops_own_whole_mail_reaches_the_ai(ledger, live, change):
    key = _debit(ledger)
    assert _settle(ledger, _answer(key), mails=[MAIL | change]) == {"sent": 0, "settled": 0} and not _settle.prompts
    late = [MAIL | {"key": "imap:late"}]  # the right mail came later
    got = _settle(ledger, _answer(key, mail="imap:late"), mails=late, today=TODAY + timedelta(days=1))
    assert got["sent"] == 1 and ledger.get_meta("order:" + key)


def test_a_failed_request_is_made_again_the_next_day_and_only_for_card_debits_at_a_shop(ledger, live):
    key = _debit(ledger)
    _record(ledger, "NORD", _tx(2, "debit", "1300.00", counterparty="Magazin fara site"))
    _debit(ledger, 3, "1299.00", card_last4="", counterparty_iban=IBAN)  # a transfer

    def fail(error):
        def ask(*_):
            raise error("synthetic")

        return ask

    assert _settle(ledger, ask=fail(Unavailable)) == {"sent": 0, "settled": 0}  # nothing was asked: no look is spent
    assert _settle(ledger, ask=fail(AIError)) == {"sent": 1, "settled": 0}
    assert _settle(ledger, _answer(key))["sent"] == 0  # once a day, whatever the answer
    assert _settle(ledger, _answer(key), today=TODAY + timedelta(days=1))["sent"] == 1
    assert [p["tx"] for p in _settle.prompts[0]["payments"]] == [key]


def test_an_answer_that_is_not_one_mail_for_one_debit_is_dropped(ledger, live):
    key, other = _debit(ledger), _debit(ledger, 2)
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU SRL")
    second = MAIL | {"key": "imap:other", "subject": "Confirmare comandă #799999999"}
    twice = [_answer(key), _answer(key, order="799999999", mail="imap:other")]
    assert _settle(ledger, *twice, mails=[MAIL, second]) == {"sent": 1, "settled": 0}
    shared = [_answer(key), _answer(other)]
    more = [MAIL, second, MAIL | {"key": "imap:new"}]
    assert _settle(ledger, *shared, mails=more, today=TODAY + timedelta(days=1)) == {"sent": 1, "settled": 0}
    assert _status(ledger, "1") == [("open", None)] and not ledger.meta_values("order:")


@pytest.mark.parametrize("seller, said", [(OWNER, OWNER), ("Alta Firma SA", SHOP)])
def test_the_shop_goes_by_its_site_when_its_mail_does_not_write_its_name(seller, said):
    r = {"id": "k", "company": "NORD"}
    mail = MAIL | {"lines": f"Produs 100,00 lei\nReducere -10,00 lei\nTotal: 90,00 lei\n{OWNER}"}
    charges = [{"seller": seller, "amount": a, "shop": True} for a in ("100.00", "-10.00")]
    got = order_mail.order({"order": ORDER, "charges": charges}, mail, r, Decimal("90.00"), "RON")
    assert got["parts"] == [{"seller": said, "amount": "90.00"}]


def test_no_order_is_read_while_another_mail_could_still_come(ledger, live):
    key = _debit(ledger)
    assert _settle(ledger, _answer(key), today=DAY + timedelta(days=purchases.AFTER)) == {"sent": 0, "settled": 0}
    assert _settle(ledger, _answer(key), today=DAY + timedelta(days=purchases.AFTER + 1))["sent"] == 1


def test_an_orders_debit_pays_no_other_invoice(ledger, live):
    """Its invoices are missing: an unrelated one of the debit's whole amount is not what it paid."""
    key = _debit(ledger, amount="120.00")
    mail = _mail(("Atelier Unu", "90,00"), ("Casa Trei", "30,00"), total="120,00")
    before = Ledger(timeout=10).used_txs()
    assert _settle(ledger, _answer(key, [("Atelier Unu", "90.00"), ("Casa Trei", "30.00")]), mails=[mail])["sent"] == 1
    _bill(ledger, "1", "120.00", supplier="Alta Firma SRL")
    tx = statements.Tx.from_dict(json.loads(ledger.db.execute("SELECT tx FROM statement_txs").fetchone()[0]))
    st = statements.Statement("NORD", None, None, [statements.Account("x", "RON", [tx])])
    assert efactura.match_statement(ledger, st) == [] and _status(ledger, "1") == [("open", None)]
    assert key not in before and not ledger.mark_efactura_paid(
        "1", "statement", key
    )  # decided before the order was read
    _bill(ledger, "2", "90.00", supplier="Atelier Unu SRL")
    assert _settle(ledger, today=TODAY + timedelta(days=1))["settled"] == 1
    assert _status(ledger, "1", "2") == [("open", None), ("paid", key)]


def test_two_orders_that_need_the_same_invoice_leave_it(ledger, live, home):
    keys = [_debit(ledger, 1, "100.00"), _debit(ledger, 2, "110.00")]
    mails = [
        _mail(("Atelier Unu", total), total=total, key=f"imap:{n}", subject=f"Comandă #70000000{n}")
        for n, total in enumerate(("100,00", "110,00"))
    ]
    for mid, total in (("1", "60.00"), ("2", "40.00"), ("3", "50.00")):
        _bill(ledger, mid, total, supplier="ATELIER UNU SRL", cui="1001")
    _names(ledger, home, "3", "Livrare la Cod postal 700000001")  # the digits alone say nothing
    answers = [
        _answer(key, [("Atelier Unu", a)], order=f"70000000{n}", mail=f"imap:{n}")
        for n, (key, a) in enumerate(zip(keys, ("100.00", "110.00"), strict=True))
    ]
    assert _settle(ledger, *answers, mails=mails) == {"sent": 1, "settled": 0}
    assert len(ledger.meta_values("order:")) == 2 and _status(ledger, *"123") == [("open", None)] * 3
    for mid in "13":
        _names(ledger, home, mid, "Comanda 700000001")
    assert _settle(ledger, today=TODAY + timedelta(days=1))["settled"] == 1
    assert _status(ledger, *"123") == [("paid", keys[1]), ("open", None), ("paid", keys[1])]


def test_a_shop_name_two_suppliers_have_needs_the_order_number(ledger, live, home):
    key = _debit(ledger)
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU SRL")
    _bill(ledger, "2", "7.00", supplier="ATELIER UNU SA")
    assert _settle(ledger, _answer(key))["settled"] == 0
    _names(ledger, home, "1")
    assert _settle(ledger, today=TODAY + timedelta(days=1))["settled"] == 1


@pytest.mark.parametrize(
    "references, says",
    [
        ([(True, ORDER)], "order"),
        ([(False, f"RO00#Comanda Piata-Exemplu nr. {ORDER} | card")], "order"),
        ([(True, f"Piata #{ORDER}")], "order"),
        ([(False, f"Taxa operationala {ORDER}")], ""),  # the digits alone say nothing
        ([(False, f"Cod postal {ORDER}")], ""),
        ([(True, "799999999")], "other"),
        ([(False, "Comanda 799999999")], "other"),
        ([(False, "Comanda 799999999"), (False, f"Comanda {ORDER}")], "order"),
        ([(False, "Comanda 79999999")], "other"),  # another number, however long
        ([(True, "80017")], "other"),
        ([(False, "Comanda AB-123")], "other"),
        ([(True, "AB-12")], "other"),
        ([(False, "Comanda de 1200,50 lei"), (False, "RO12X799999999"), (False, "Comanda din 2026")], ""),
        ([], ""),
    ],
)
def test_what_an_invoice_says_of_the_order(references, says):
    assert purchases._names(references, ORDER, SHOP) == says


def test_an_invoice_that_only_holds_the_orders_digits_is_not_its(ledger, live, home):
    key = _debit(ledger, amount="90.00")
    _bill(ledger, "1", "90.00", supplier="Alta Firma SRL")
    _names(ledger, home, "1", f"Cod poștal {ORDER}")
    _bill(ledger, "2", "90.00", supplier="Atelier Unu SRL")
    _names(ledger, home, "2", "Comanda 799999999")  # the right seller's, for another order
    _settle(ledger, _answer(key, [("Atelier Unu", "90.00")]), mails=[_mail(("Atelier Unu", "90,00"), total="90,00")])
    assert ledger.get_meta("order:" + key) and _status(ledger, "1", "2") == [("open", None)] * 2


def test_no_rule_takes_an_orders_debit_but_a_person_may(ledger, live):
    key = _debit(ledger)
    _settle(ledger, _answer(key))
    label = {"kind": "label", "reason": "other", "note": "abonament"}
    first, later = (_debit(ledger, n, "15.00", day=DAY - timedelta(days=n)) for n in (2, 3))
    _link(ledger, first, remember="name", **label)
    assert links.apply_rules(ledger, "NORD", list(_rows(ledger).values())) == [later]  # the shop's rule, not on `key`
    with pytest.raises(LinkRefused):
        ledger.link_tx("NORD", key, "", dict, lambda _: None, None, "ai")
    assert _rows(ledger)[key]["explanation"] is None
    _link(ledger, key, **label)
    assert _rows(ledger)[key]["explanation"]


def test_a_debit_spent_while_the_ai_answers_gets_no_order(ledger, live):
    key = _debit(ledger)
    _bill(ledger, "1", "1300.00", supplier="Alta Firma SRL")

    def ask(*_):
        assert Ledger(timeout=10).mark_efactura_paid("1", "statement", key)
        return {"answers": [_answer(key)]}

    _settle(ledger, ask=ask)
    assert _status(ledger, "1") == [("paid", key)] and not ledger.get_meta("order:" + key)


def test_one_receipt_stands_for_one_missing_invoice(ledger, live, monkeypatch):
    order = {"shop": SHOP, "currency": "RON", "date": DAY.isoformat()}
    parts = [{"seller": s, "amount": "50.00"} for s in ("Atelier Unu", "Casa Trei")]
    bon = {"vendor": SHOP, "doc_date": DAY.isoformat(), "amount": "50.00", "currency": "RON"}
    for papers, filed in (([bon], []), ([bon, bon], parts)):
        monkeypatch.setattr(purchases.recon, "_receipts", lambda *_, papers=papers: papers)
        assert purchases._on_file(ledger, "NORD", order | {"tx": "k"}, parts) == filed
    ledger.set_meta("order:other", json.dumps(order | {"tx": "other", "company": "NORD", "parts": parts[1:]}))
    monkeypatch.setattr(purchases.recon, "_receipts", lambda *_: [bon])  # one for two orders: nobody's
    assert purchases._on_file(ledger, "NORD", order | {"tx": "k"}, parts[:1]) == []


def test_an_order_another_connection_read_meanwhile_is_kept(ledger, live):
    key = _debit(ledger)

    def ask(*_):
        with Ledger(timeout=10).tx() as db:  # the other scheduler run answers first
            db.execute("INSERT INTO meta(key,value) VALUES(?,?)", ("order:" + key, json.dumps(first)))
        return {"answers": [_answer(key)]}

    first = {"tx": key, "company": "NORD", "shop": SHOP, "order": "700000001", "date": DAY.isoformat()}
    first |= {"currency": "RON", "parts": [{"seller": "Casa Trei", "amount": "1300.00"}]}
    _settle(ledger, ask=ask)
    assert purchases._order(ledger, key)["order"] == "700000001"


def test_an_order_with_no_invoice_yet_says_what_is_missing(ledger, live):
    key = _debit(ledger, amount="1230.50")
    mail = _mail(("Atelier Unu", "1.200,50"), ("depozitul-doi", "30,00"), total="1.230,50")
    _settle(ledger, _answer(key, [("Atelier Unu", "1200.50"), ("depozitul-doi", "30.00")]), mails=[mail])
    assert _rows(ledger)[key]["order"] == (
        f"Comanda {ORDER} de la {SHOP}. Facturi lipsă: Atelier Unu (1200,50 lei), depozitul-doi (30,00 lei)."
    )
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU SRL")
    assert _settle(ledger, today=TODAY + timedelta(days=1))["settled"] == 1
    assert _rows(ledger)[key]["order"] is None


def test_a_part_of_two_cents_is_still_waited_for(ledger, live):
    mail = _mail(("Atelier Unu", "99,98"), ("Casa Trei", "0,02"), total="100,00")
    key = _debit(ledger, amount="100.00")
    _bill(ledger, "1", "99.98", supplier="Atelier Unu SRL")
    assert _settle(ledger, _answer(key, [("Atelier Unu", "99.98"), ("Casa Trei", "0.02")]), mails=[mail])["settled"]
    _bill(ledger, "2", "0.02", supplier="Casa Trei SRL")
    assert _settle(ledger, today=TODAY + timedelta(days=1))["settled"] == 1
    assert _status(ledger, "1", "2") == [("paid", key)] * 2


@pytest.mark.parametrize(
    "seller, supplier, same",
    [
        ("Atelier Unu", "ATELIER UNU COM SRL", True),  # a shop name: the start of the firm's
        ("Atelier Unu FBE", "Atelier Unu S.R.L.", True),
        ("S.C. Atelier Unu S.R.L.", "ATELIER UNU SRL", True),
        ("Atelier Unu SRL", "ATELIER UNU S.A.", False),  # another legal entity
        ("Atelier Unu SRL", "Atelier Unu", True),
        ("Atelier Unu SRL", "Atelier Unu Construct SRL", False),  # a whole legal name is another firm's
        ("Atelier Unu Construct", "Atelier Unu SRL", False),
        ("Unu", "Unu Atelier SRL", False),  # too short to name a firm
    ],
)
def test_a_seller_is_the_invoices_supplier(seller, supplier, same):
    assert purchases._same_seller(seller, supplier) is same


def test_a_short_order_number_in_an_invoice_names_no_order(ledger, live, home):
    mail = _mail(("Atelier Unu", "100,00"), total="100,00", subject="Comanda #2026")
    key = _debit(ledger, amount="100.00")
    _bill(ledger, "1", "100.00", supplier="Alta Firma SRL")
    _names(ledger, home, "1", "Comanda 2026")
    _settle(ledger, _answer(key, [("Atelier Unu", "100.00")], order="2026"), mails=[mail])
    assert ledger.get_meta("order:" + key) and _status(ledger, "1") == [("open", None)]


def test_a_part_one_invoice_or_two_could_be_is_nobodys(ledger, live, home):
    key = _debit(ledger, amount="1200.50")
    for mid, total in (("1", "1200.50"), ("2", "1000.50"), ("3", "200.00")):
        _bill(ledger, mid, total, supplier="ATELIER UNU SRL")
    mail = _mail(("Atelier Unu", "1.200,50"), total="1.200,50")
    assert _settle(ledger, _answer(key, CHARGES[:1]), mails=[mail])["settled"] == 0 and ledger.get_meta("order:" + key)
    _names(ledger, home, "1")  # the invoice itself says whose it is
    assert _settle(ledger, today=TODAY + timedelta(days=1))["settled"] == 1
    assert _status(ledger, "1", "2", "3") == [("paid", key), ("open", None), ("open", None)]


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
        other = _debit(ledger, 5, "111.00", day=DAY - timedelta(days=20))
        order = {"tx": other, "company": "NORD", "shop": SHOP, "order": "711111111", "mail": "imap:earlier"}
        sellers = ("Casa Trei", "Atelier Patru")  # the other seller's equal part is settled, this one's is not
        order |= {"date": DAY.isoformat(), "currency": "RON"}
        order |= {"parts": [{"seller": s, "amount": "55.50"} for s in sellers]}
        ledger.set_meta("order:" + other, json.dumps(order))
        _bill(ledger, "4", "55.50", supplier="Atelier Patru SRL")
    before = _status(ledger, "2")
    assert _settle(ledger, _answer(key))["settled"] == (2 if case == "another order" else 1)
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
    order = order_mail.order(_answer(key), MAIL, {"id": key, "company": "NORD"}, Decimal("1300.00"), "RON")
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
        ("CURSE. EU/B/1234 Tallinn", "curse.eu"),
        ("FIRMA. EU Tallinn", ""),  # without a path after it, not surely an address
        ("shop-a.gazduire-exemplu.com", "shop-a.gazduire-exemplu.com"),  # a tenant's host, never its neighbours'
        ("www.Piata.ro", "piata.ro"),
        ("S.C. FIRMA S.R.L. str. Lalelelor", ""),
        ("unu.ro doi.ro", ""),
        (None, ""),
    ],
)
def test_the_shops_site_is_read_from_the_banks_text(text, shop):
    assert order_mail.site(text) == shop


# ------------------------------------------------------------------ receipts that are only a mail

RIDE = {
    "key": "imap:ride@curse.example",
    "sender": "Curse <bonuri@curse.com>",
    "subject": "Bonul cursei tale",
    "date": DAY - timedelta(days=1),
    "lines": "Mulțumim pentru cursă\nTotal 23,35 lei\nTarif 22,95 lei\nAșteptare 0,40 lei",
    "domain": "curse.com",
    "firms": "all",
    "account": "7",
    "attached": False,
    "cut": False,
}


def _ride(L, n: int = 1, amount: str = "23.35", *, said: str = "CURSE *PENDING.CURSE.COM", **kw) -> str:
    key = _record(L, "NORD", _tx(n, "debit", amount, counterparty=said, card_last4="1234", **kw))[0]
    if not L.card_owner("NORD", "1234"):
        L.assign_card("NORD", key, "NORD")
    return key


def _receipt(tx: str, mail: str = RIDE["key"]) -> dict:
    return {"tx": tx, "mail": mail, "kind": "receipt", "order": "", "charges": []}


def test_a_mailed_receipt_is_filed_once_and_explains_its_debit(ledger, live):
    key = _ride(ledger)
    assert _settle(ledger, _receipt(key), mails=[RIDE]) == {"sent": 1, "filed": 1, "settled": 0}
    found = _rows(ledger)[key]["explanation"]
    doc = ledger.document(found["document"])
    assert (found["kind"], doc["vendor"], doc["amount"], doc["doc_date"]) == (
        "receipt",
        "Curse",
        "23.35",
        RIDE["date"].isoformat(),
    )
    pdf = Path(doc["path"]).read_bytes()
    assert pdf.startswith(b"%PDF") and pdf == mailed_receipts._pdf(RIDE)
    other = _ride(ledger, 2)  # an equal ride whose mail isn't there: this one is taken
    assert _settle(ledger, _receipt(other), today=TODAY + timedelta(days=1)) == {"sent": 0, "settled": 0}


def test_equal_rides_take_a_receipt_each(ledger, live):
    keys = [_ride(ledger, n, day=DAY - timedelta(days=n)) for n in range(purchases.FEW + 1)]
    mails = [RIDE | {"key": f"imap:{n}", "date": DAY - timedelta(days=n + 1)} for n in range(len(keys))]
    ad = RIDE | {"key": "imap:ad", "lines": "Total 900,00 lei"}  # with so many debits only what writes one is shown
    answers = [_receipt(key, f"imap:{n}") for n, key in enumerate(keys)]
    assert _settle(ledger, *answers, mails=[*mails, ad])["filed"] == len(keys)
    assert "imap:ad" not in {m["key"] for m in _settle.prompts[0]["mails"]}
    assert all(_rows(ledger)[key]["explanation"]["kind"] == "receipt" for key in keys)


@pytest.mark.parametrize(
    "change",
    [
        {"lines": "Total 23,40 lei"},  # not to the cent
        {"lines": "Total 23,35 EUR"},
        {"attached": True},  # its file is mail intake's to read
        {"lines": RIDE["lines"] + "\n出租车"},  # a copy would lose words
        {"domain": "vecin.curse.com"},
        {"domain": "curse.net"},
        {"domain": ""},
    ],
    ids=lambda c: " ".join(map(str, *c.items()))[:30],
)
def test_a_mail_that_is_no_copy_of_the_debits_receipt_is_not_filed(ledger, live, change):
    key = _ride(ledger, said="UNU.CURSE.COM")
    assert _settle(ledger, _receipt(key), mails=[RIDE | change]).get("filed") is None
    assert _rows(ledger)[key]["explanation"] is None and not mailed_receipts.taken(ledger)


@pytest.mark.parametrize(
    "domain, established, own",
    [
        ("curse.com", True, True),
        ("pending.curse.com", True, True),
        ("mail.curse.com", True, False),  # sibling subdomain of PENDING.CURSE.COM
        ("curse.com", False, False),  # no card debit of the firm established this domain
        ("curse-unrelated.com", True, False),  # lookalike domain sharing the merchant prefix
        ("curse.net", True, False),  # different TLD from the established site
        ("bonuri.curseapp.co.uk", True, False),  # prefix-only domain, not the established one
        ("curse.unrelated.example", True, False),  # a subdomain anybody can make
        ("unrelated.example", True, False),  # the merchant is only the name shown
        ("curse", True, False),
    ],
)
def test_without_a_site_in_the_banks_text_the_mail_is_from_the_merchants_domain(ledger, live, domain, established, own):
    if established:
        _ride(ledger, 2, "10.00", said="PENDING.CURSE.COM")
    else:
        _record(ledger, "NORD", _tx(2, "credit", "0.01", counterparty="PENDING.CURSE.COM"))
    key = _ride(ledger, said="CURSE *TRIP Amsterdam")
    _settle(ledger, _receipt(key), mails=[RIDE | {"sender": f"Curse <curse@{domain}>", "domain": domain}])
    assert bool(_rows(ledger)[key]["explanation"]) is own and len(mailed_receipts.taken(ledger)) == own


@pytest.mark.parametrize(
    "established_said, debit_said, domain, own",
    [
        ("PENDING.CURSE.CO.UK", "CURSE *TRIP London", "curse.co.uk", True),
        ("PENDING.CURSE.CO.UK", "CURSE *TRIP London", "vecin.curse.co.uk", False),  # sibling under .co.uk
        ("ALICE.GITHUB.IO", "GITHUB *ORDER", "bob.github.io", False),  # shared-host peer tenant
        ("ALICE.GITHUB.IO", "GITHUB *ORDER", "github.io", False),  # shared hosting suffix
        ("DOCS.EXEMPLU.IO", "DOCS.EXEMPLU.IO", "tenant.docs.exemplu.io", False),  # subdomain of explicit host
        ("ALTUL.RO", "CURSE. EU/B/1234 Tallinn", "curse.eu", True),  # an address the bank broke in two
        ("ALTUL.RO", "CURSE. EU/B/1234 Tallinn", "curse-unrelated.eu", False),
    ],
)
def test_two_part_tlds_and_shared_hosts_follow_exact_domain_ownership(
    ledger, live, established_said, debit_said, domain, own
):
    _ride(ledger, 2, "10.00", said=established_said)
    key = _ride(ledger, said=debit_said)
    word = order_mail.merchant(debit_said)
    _settle(ledger, _receipt(key), mails=[RIDE | {"sender": f"{word} <m@{domain}>", "domain": domain}])
    assert bool(_rows(ledger)[key]["explanation"]) is own and len(mailed_receipts.taken(ledger)) == own


@pytest.mark.parametrize(
    "body, seller",
    [
        ("Contact Casa Trei for help\nProdus: 10,00 lei", "Casa Trei"),
        ("Contact Casa Trei SRL for help\nCopyright Magazin\nProdus: 10,00 lei", "Casa Trei SRL"),
    ],
)
def test_shop_charge_does_not_adopt_a_casual_third_party_name_from_the_mail(body, seller):
    mail = MAIL | {"domain": "magazin.ro", "lines": f"Comanda #{ORDER}\n{body}"}
    got = order_mail.order(
        {"order": ORDER, "charges": [{"seller": seller, "amount": "10.00", "shop": True}]},
        mail,
        {"id": "k", "company": "NORD"},
        Decimal("10.00"),
        "RON",
    )
    assert got is not None and got["parts"] == [{"seller": "magazin.ro", "amount": "10.00"}]


@pytest.mark.parametrize(
    "lines, due, charges, accepted",
    [
        # Reused single written amount across two sellers (Codex reproduction)
        (
            "Vândut de: Atelier Unu\n10,00 lei\nVândut de: Casa Trei\n20,00 lei\nTotal: 30,00 lei",
            "20.00",
            [("Atelier Unu", "10.00", False), ("Casa Trei", "10.00", False)],
            False,
        ),
        # Swapped sellers across sections
        (
            "Vândut de: Atelier Unu\n10,00 lei\nVândut de: Casa Trei\n20,00 lei\nTotal: 30,00 lei",
            "30.00",
            [("Atelier Unu", "20.00", False), ("Casa Trei", "10.00", False)],
            False,
        ),
        # Positive written amount flipped into a negative discount
        (
            "Vândut de: Atelier Unu\n30,00 lei\n10,00 lei\nTotal: 20,00 lei",
            "20.00",
            [("Atelier Unu", "30.00", False), ("Atelier Unu", "-10.00", False)],
            False,
        ),
        # Amount from another seller's section attributed when that seller is omitted
        (
            "Vândut de: Casa Trei\n20,00 lei\nVândut de: Atelier Unu\n10,00 lei\nTotal: 30,00 lei",
            "10.00",
            [("Casa Trei", "10.00", False)],
            False,
        ),
        # Single third-party seller claiming shop=True cannot steal another seller's amount
        (
            "Vândut de: Atelier Unu\n10,00 lei\nVândut de: Casa Trei\n20,00 lei\nTotal: 30,00 lei",
            "10.00",
            [("Casa Trei", "10.00", True)],
            False,
        ),
        # Order total cannot be claimed as a seller's charge
        (
            "Vândut de: Atelier Unu\n10,00 lei\nVândut de: Casa Trei\n20,00 lei\nTotal: 30,00 lei",
            "30.00",
            [("Casa Trei", "30.00", False)],
            False,
        ),
        # Repeated footer mention of a seller does not claim amounts outside its header section
        (
            "Vândut de: Atelier Unu\n10,00 lei\nVândut de: Casa Trei\n20,00 lei\nAtelier Unu\n50,00 lei",
            "50.00",
            [("Atelier Unu", "50.00", False)],
            False,
        ),
        # Equal amounts genuinely written under each seller pass
        (
            "Vândut de: Atelier Unu\n10,00 lei\nVândut de: Casa Trei\n10,00 lei\nTotal: 20,00 lei",
            "20.00",
            [("Atelier Unu", "10.00", False), ("Casa Trei", "10.00", False)],
            True,
        ),
    ],
)
def test_each_order_charge_needs_its_own_signed_amount_under_its_seller(lines, due, charges, accepted):
    mail = MAIL | {"lines": f"Comanda #{ORDER}\n{lines}"}
    got = order_mail.order(
        {"order": ORDER, "charges": [{"seller": s, "amount": a, "shop": shop} for s, a, shop in charges]},
        mail,
        {"id": "k", "company": "NORD"},
        Decimal(due),
        "RON",
    )
    assert bool(got) is accepted
    # Two distinct sellers cannot both bypass seller-section checks by claiming shop=True
    if len({s for s, _, _ in charges}) > 1 and not accepted:
        both_shop = [{"seller": s, "amount": a, "shop": True} for s, a, _ in charges]
        assert (
            order_mail.order(
                {"order": ORDER, "charges": both_shop}, mail, {"id": "k", "company": "NORD"}, Decimal(due), "RON"
            )
            is None
        )


@pytest.mark.parametrize("first, then", [(_answer, _receipt), (_receipt, _answer)])
def test_a_mail_proves_one_debit_as_an_order_or_as_a_receipt(ledger, live, first, then):
    mail, one = _mail(("Atelier Unu", "100,00"), total="100,00"), [("Atelier Unu", "100.00")]
    keys = [_debit(ledger, n, "100.00", day=DAY - timedelta(days=n)) for n in range(2)]
    says = {_answer: lambda tx: _answer(tx, one), _receipt: lambda tx: _receipt(tx, mail["key"])}

    def ask(*_):  # another connection uses the mail while the AI answers
        _settle(ledger, says[first](keys[0]))
        return {"answers": [says[then](keys[1])]}

    _settle(ledger, mails=[mail], ask=ask)
    _settle(ledger, says[then](keys[1]), today=TODAY + timedelta(days=1))
    rows = _rows(ledger)
    assert [bool(rows[key]["explanation"] or rows[key]["order"]) for key in keys] == [True, False]
    assert mailed_receipts.taken(ledger) == {mail["key"]}


def test_a_receipt_is_of_what_the_merchant_charged(ledger, live):
    key = _ride(ledger, 1, "99.80", orig_amount=Decimal("20.00"), orig_currency="EUR")
    assert _settle(ledger, _receipt(key), mails=[RIDE | {"lines": "Total 20,00 EUR"}])["filed"] == 1
    assert (
        _settle.prompts[0]["payments"][0] | {"amount": "20.00", "currency": "EUR"} == _settle.prompts[0]["payments"][0]
    )
    assert _rows(ledger)[key]["explanation"]["kind"] == "receipt"


def test_a_receipt_explains_the_debit_it_was_read_for_and_no_equal_one(ledger, live):
    other, key = _ride(ledger, 1, said="ALTUL.COM"), _ride(ledger, 2)
    assert _settle(ledger, _receipt(key), mails=[RIDE])["filed"] == 1
    rows = _rows(ledger)
    link = rows[key]["explanation"]["link"]
    assert link["rule"] == "ai" and rows[other]["explanation"] is None
    links.unlink(ledger, "NORD", key, link["id"])  # a person's undo: nor does the equal debit get it then
    rows = _rows(ledger)
    assert rows[key]["explanation"] is None and rows[other]["explanation"] is None
    # a debit explained while the AI answered gets no receipt, and none is left behind for another debit
    third = _ride(ledger, 3)

    def ask(*_):
        links.link(ledger, "NORD", third, kind="label", reason="personal")
        return {"answers": [_receipt(third, "imap:late")]}

    assert _settle(ledger, mails=[RIDE | {"key": "imap:late"}], ask=ask) == {"sent": 1, "settled": 0}
    assert mailed_receipts.taken(ledger) == {RIDE["key"]}


def test_an_order_charged_in_another_currency_pays_its_invoices(ledger, live):
    key = _debit(ledger, amount="99.80", orig_amount=Decimal("20.00"), orig_currency="EUR")
    _bill(ledger, "1", "20.00", supplier="Atelier Unu SRL", currency="EUR")
    mail = MAIL | {"lines": "Vândut de: Atelier Unu\n1 buc\n20,00 EUR\nTotal: 20,00 EUR"}
    assert _settle(ledger, _answer(key, [("Atelier Unu", "20.00")]), mails=[mail]) == {"sent": 1, "settled": 1}
    link = _rows(ledger)[key]["explanation"]["link"]
    assert (_status(ledger, "1"), link["difference"], link["currency"]) == ([("paid", key)], "0.00", "EUR")


@pytest.mark.parametrize(
    "said, word",
    [
        ("CURSE *TRIP Amsterdam", "curse"),
        ("PENDING.CURSE.COM", "curse"),
        ("PayU*Piata-Exemplu.ro", "piata-exemplu"),
        ("PayU*eMAG.ro Bucuresti", "emag"),  # a payment processor too, and here the shop
        ("NTP*lumen", "lumen"),
        ("PayU", ""),
        ("OMV 1234", ""),
        (None, ""),
    ],
)
def test_the_merchants_word_in_a_bank_text(said, word):
    assert order_mail.merchant(said) == word


def test_a_run_asks_about_one_merchant_after_another_and_stops_at_an_outage(ledger, live, monkeypatch, capsys):
    left = [{"sent": 1, "asked": 2, "filed": 2}, {"sent": 1, "asked": 1, "settled": 1}, {"sent": 1, "asked": 0}]
    asks = []

    def settle(L, company, rows, today, ask):
        asks.append((company, ask is not None))
        return left.pop(0) if company == "NORD" and left else {"sent": 0, "asked": 0}

    monkeypatch.setattr(purchases, "settle", settle)
    monkeypatch.setattr(ai_explain, "enabled", lambda L: True)
    assert cli.main(["tx-mails"]) == 0
    assert json.loads(capsys.readouterr().out)["NORD"] == {"sent": 3, "asked": 3, "filed": 2, "settled": 1}
    monkeypatch.setattr(ai_explain, "ASKING", 0)  # out of time: the orders already read are still matched
    asks.clear()
    assert cli.main(["tx-mails"]) == 0 and not any(asked for _, asked in asks) and len(asks) == 2
