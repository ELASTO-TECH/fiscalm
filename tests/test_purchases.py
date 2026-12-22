"""An online order one card debit paid (fiscalm.purchases): the shop's mail, read by the AI integration, says who sold
what; the engine settles each seller's own invoice only when everything adds up, and asks nobody. Synthetic data."""

from __future__ import annotations

import json
import re
import threading
from datetime import date, timedelta

import pytest
from synthetic_world import _ef, _iban, store_lines
from test_links import TODAY, _link, _record, _rows, _tx

from fiscalm import links, order_mail, purchases
from fiscalm.ai import AIError, Unavailable
from fiscalm.api import state as api
from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura
from fiscalm.ledger import USER, Ledger, LinkRefused
from fiscalm.mail.imap import ReadError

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
    "complete": True,
}
CHARGES = [
    ("Atelier Unu", "1.200,50"),
    ("depozitul-doi", "30.00"),
    ("Piata Exemplu Retail SA", "12,99 LEI"),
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
        "order": order,
        "charges": [{"seller": s, "amount": a, "shop": s == OWNER} for s, a in charges],
    }


def _settle(L, *answers, mails=None, today: date = TODAY, ask=None, firm: str = "NORD") -> dict:
    """One run for the firm; `mails` (None: as in the last run) is what the mailbox holds, an error one it can't read."""
    _settle.mails = _settle.mails if mails is None else mails

    def answer(system, prompt, schema):
        _settle.prompts.append(json.loads(prompt))
        return {"orders": list(answers)}

    def read(shop, start, end, whole):
        if isinstance(_settle.mails, Exception) and whole:
            raise _settle.mails
        return [] if isinstance(_settle.mails, Exception) else [m for m in _settle.mails if start <= m["date"] <= end]

    rows = api.state(L, firm)["transactions"]["rows"]
    return purchases.settle(L, firm, rows, today, ask or answer, read)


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
        {"charges": [*CHARGES[:1], ("depozitul-doi", "30.00"), ("Casa Trei", "69.50")]},
        {"charges": [("Atelier Unu", "1200.50"), *[("Casa Trei", "1.01")] * 2, ("Casa Trei", "97.48")]},
        {"charges": [*CHARGES[:-1], ("Alt Magazin", "55.50")]},  # a seller the mail doesn't name
        {"charges": [*CHARGES[:-1], ("Casa Trei", "55,5")]},
        {"charges": [("depozitul-doi", "1200.50"), ("Atelier Unu", "30.00"), *CHARGES[2:]]},  # each other's amounts
        {"charges": [(OWNER, "1200.50"), *CHARGES[1:4], ("Atelier Unu", "55.50")]},  # nor with one said to be the shop
        {"order": "799999999"},
        {"order": "88001234"},  # a product's code
        {"order": "comanda"},
        {"order": IBAN},  # an account the mail shows is no order number
        {"mail": "imap:other"},
        {"charges": [("Atelier Unu", "1200.50"), ("Atelier Unu", "55.50"), *CHARGES[1:4]]},  # a seller left out
        {"charges": [*CHARGES[:3], ("Casa Trei", "1.01"), CHARGES[4]]},  # a fee of a seller it isn't written with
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
        {"lines": f"Comanda #{ORDER} 12,00 lei"},  # nothing that adds up to the debit
        {"lines": MAIL["lines"] + " x" * order_mail.MAIL_MAX},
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


@pytest.mark.parametrize("case", ["both answered", "only one answered"])
def test_a_debit_two_orders_could_have_is_left_alone(ledger, live, case):
    key = _debit(ledger)
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU SRL")
    other = MAIL | {"key": "imap:other", "subject": "Confirmare comandă #799999999"}
    other |= {"lines": MAIL["lines"] + " Total comandă: 1.300,00 Lei"}
    answers = [_answer(key), _answer(key, order="799999999", mail="imap:other")]
    got = _settle(ledger, *answers[: 2 if case == "both answered" else 1], mails=[MAIL, other])
    assert got == {"sent": 1, "settled": 0} and _status(ledger, "1") == [("open", None)]


@pytest.mark.parametrize(
    "lines, charges, amount",
    [
        ("Atelier Unu\n60,00 lei\nCasa Doi\n40,00 lei\nTotal: 100,00 lei", [("Atelier Unu", "100.00")], "100.00"),
        # the total says 120: the delivery is no discount, nor is 80 what the card paid
        ("Produs 100,00 lei\nLivrare 20,00 lei\nTotal: 120,00 lei", [(OWNER, "100"), (OWNER, "-20.00")], "80.00"),
        ("Vândut de Atelier Unu\n90,00 lei\nVândut de Casa Doi\n30,00 lei", [("Atelier Unu", "90.00")], "90.00"),
        ("Vândut de Atelier Unu\n90,00 lei\nTotal: 95,00 lei", [("Atelier Unu", "90.00")], "90.00"),
        ("Produs 40,00 lei\nVândut de Atelier Unu\nTransport 60,00 lei\nTotal: 100,00 lei", [(OWNER, "100")], "100.00"),
        # the seller delivers what it sells: the delivery is not the shop's
        (
            "Vândut și livrat de Atelier Unu\n100,00 lei\nCost livrare 20,00 lei\nTotal: 120,00 lei",
            [("Atelier Unu", "100"), (OWNER, "20")],
            "120.00",
        ),
        (
            "Vândut de Atelier Unu\n100,00 lei\nCost livrare\nFacturat de Atelier Unu\n20,00 lei\nTotal: 120,00 lei",
            [("Atelier Unu", "100"), (OWNER, "20")],
            "120.00",
        ),
    ],
)
def test_a_mail_whose_own_totals_say_otherwise_describes_no_order(ledger, live, lines, charges, amount):
    key = _debit(ledger, amount=amount)
    charges = [(s, f"{a}.00" if "." not in a else a) for s, a in charges]
    _settle(ledger, _answer(key, charges), mails=[MAIL | {"lines": f"{OWNER}\n{lines}"}])
    assert not ledger.get_meta("order:" + key)


def test_another_order_written_only_by_its_charges_is_a_rival(ledger, live):
    key = _debit(ledger, amount="120.00")
    mail = _mail(("Atelier Unu", "90,00"), ("Casa Trei", "30,00"), total="120,00")
    other = {"key": "imap:other", "subject": "Comandă #799999999", "lines": "Produs 80,00 lei\nProdus 40,00 lei"}
    answer = _answer(key, [("Atelier Unu", "90.00"), ("Casa Trei", "30.00")])
    _settle(ledger, answer, mails=[mail, MAIL | other])
    assert not ledger.get_meta("order:" + key)
    half = MAIL | other | {"complete": False, "lines": "Total"}  # what it charged could not be read
    _settle(ledger, answer, mails=[mail | {"key": "imap:new"}, mail, half], today=TODAY + timedelta(days=1))
    assert not ledger.get_meta("order:" + key)
    _settle(ledger, answer, mails=[mail | {"key": "imap:again"}, mail], today=TODAY + timedelta(days=2))
    assert ledger.get_meta("order:" + key)


def test_no_order_is_read_while_another_mail_could_still_come(ledger, live):
    key = _debit(ledger)
    assert _settle(ledger, _answer(key), today=DAY + timedelta(days=order_mail.AFTER)) == {"sent": 0, "settled": 0}
    assert _settle(ledger, _answer(key), today=DAY + timedelta(days=order_mail.AFTER + 1))["sent"] == 1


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


@pytest.mark.parametrize("firm, days", [("NORD", 1), ("NORD", order_mail.BEFORE + order_mail.AFTER), ("STUDIO9", 0)])
def test_two_equal_payments_to_one_shop_are_left_alone(ledger, live, firm, days):
    key = _debit(ledger)
    assert _settle(ledger, _answer(key)) == {"sent": 1, "settled": 0}  # its order is known, no invoice yet
    twin = _debit(ledger, 2, firm=firm, day=DAY - timedelta(days=days))
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU SRL")
    for co in {"NORD", firm}:
        assert _settle(ledger, _answer(twin), today=TODAY + timedelta(days=1), firm=co) == {"sent": 0, "settled": 0}
    assert _status(ledger, "1") == [("open", None)]


OTHER = MAIL | {"key": "imap:other", "subject": "Confirmare comandă #799999999"}


@pytest.mark.parametrize(
    "mails, kept",
    [
        ([MAIL, OTHER], False),  # it was in a mailbox that could not be read
        ([MAIL, MAIL | {"key": "imap:gone", "subject": f"Comanda #{ORDER} a fost anulată", "lines": "-"}], False),
        ([MAIL | {"collides": True}], False),
        (ReadError("synthetic"), True),
        ([MAIL] * purchases.NEWEST, True),  # one that matters may be missing
    ],
    ids=["another order", "a cancellation", "two mails under one id", "unreadable", "too many"],
)
def test_the_mails_are_read_again_before_the_first_invoice_is_paid(ledger, live, mails, kept):
    key = _debit(ledger)
    assert _settle(ledger, _answer(key)) == {"sent": 1, "settled": 0}
    _bill(ledger, "1", "1200.50", supplier="ATELIER UNU SRL")
    assert _settle(ledger, mails=mails, today=TODAY + timedelta(days=1))["settled"] == 0
    assert _status(ledger, "1") == [("open", None)] and bool(ledger.get_meta("order:" + key)) is kept
    if kept:  # nothing was decided; a mail filed away since is no doubt
        assert _settle(ledger, mails=[], today=TODAY + timedelta(days=1))["settled"] == 1


def test_a_cancelled_order_is_not_read(ledger, live):
    key = _debit(ledger)
    gone = {"key": "imap:gone", "subject": "Ți-am returnat banii", "lines": f"Comanda {ORDER} a fost anulată."}
    _settle(ledger, _answer(key), mails=[MAIL, MAIL | gone])
    assert not ledger.get_meta("order:" + key)
    said = {"key": "imap:said", "lines": MAIL["lines"] + "\nComanda a fost anulată, cardul nu a fost debitat."}
    _settle(ledger, _answer(key, mail="imap:said"), mails=[MAIL | said], today=TODAY + timedelta(days=1))
    assert not ledger.get_meta("order:" + key)
    how = {"key": "imap:how", "lines": MAIL["lines"] + "\nComanda poate fi anulată din cont."}
    _settle(ledger, _answer(key, mail="imap:how"), mails=[MAIL | how], today=TODAY + timedelta(days=2))
    assert ledger.get_meta("order:" + key)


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
        return {"orders": [_answer(key)]}

    _settle(ledger, ask=ask)
    assert _status(ledger, "1") == [("paid", key)] and not ledger.get_meta("order:" + key)


@pytest.mark.parametrize(
    "lines, seller, said",
    [
        (
            f"Produs 90,00 lei\nTotal: 90,00 lei\nLivrat de Curier Rapid SRL\n{OWNER}, Str. Exemplu 1",
            "Curier Rapid SRL",
            SHOP,
        ),
        (f"Produs 90,00 lei\nTotal: 90,00 lei\n{OWNER}, Str. Exemplu 1", OWNER, OWNER),
        (
            "Vândut de Magazin\n90,00 lei\nTotal: 90,00 lei\nCurier Rapid SRL\nRetail Central SA, Str. 1",
            "Magazin",
            "Magazin",
        ),
    ],
)
def test_only_a_firm_the_mail_shows_to_be_the_shop_is_it(lines, seller, said):
    """Else the shop's part goes by its site: only an invoice that names the order can be it."""
    r = {"id": "k", "company": "NORD", "date": DAY.isoformat(), "amount": "90.00", "currency": "RON"}
    answer = {"order": ORDER, "charges": [{"seller": seller, "amount": "90.00", "shop": seller != "Magazin"}]}
    assert order_mail.order(answer, MAIL | {"lines": lines}, SHOP, r)["parts"] == [{"seller": said, "amount": "90.00"}]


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
        return {"orders": [_answer(key)]}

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
    order = order_mail.order(_answer(key), MAIL, SHOP, next(r for r in rows if r["id"] == key))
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
        ("shop-a.gazduire-exemplu.com", "shop-a.gazduire-exemplu.com"),  # a tenant's host, never its neighbours'
        ("www.Piata.ro", "piata.ro"),
        ("S.C. FIRMA S.R.L. str. Lalelelor", ""),
        ("unu.ro doi.ro", ""),
        (None, ""),
    ],
)
def test_the_shops_site_is_read_from_the_banks_text(text, shop):
    assert order_mail.site(text) == shop
