"""Who is who on the statement: a merchant and a supplier that are one business under two names (ai_merchants), a card
known by what it bought (cards), money a merchant returned (refunds), a tax paid to the budget. Nobody is asked.
Synthetic data."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from decimal import Decimal

import pytest
import synthetic_world as scenario
from pdf_fake import text_pdf
from test_links import NORD_RON, TODAY, _apply, _bill, _link, _record, _rows, _tx

from fiscalm import ai_merchants, cards, links, merchants
from fiscalm.api import state as api, transaction_rows
from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura
from fiscalm.ledger import finance_home

BUDGET = "RO00TREZ0000000000000001"


def _paid(n: int, amount: str, who: str, *, card: str = "4321", **kw) -> statements.Tx:
    return _tx(n, "debit", amount, counterparty=who, card_last4=card, **kw)


def _receipt(L, sha: str, vendor: str, amount: str, currency: str = "RON", *, days: int = 3) -> None:
    day = (TODAY - timedelta(days=days)).isoformat()
    kw = {"vendor": vendor, "doc_date": day, "amount": amount, "currency": currency}
    assert L.add_document(sha * 64, "NORD", day[:7], "receipt", f"/nonexistent/{sha}.pdf", **kw)


def _learn(L, answer) -> tuple[dict, list]:
    """One run of the pass; `answer(pair)`: what the AI says of each pair shown, or a list of answers."""
    asked = []

    def ask(system, prompt, schema):
        asked.extend(json.loads(prompt)["pairs"])
        return {"answers": [{"id": p["id"], "same": answer(p)} for p in asked]}

    return ai_merchants.learn(L, "NORD", api.state(L, "NORD")["transactions"]["rows"], ask), asked


def test_a_merchant_and_its_supplier_are_asked_about_once_and_the_answer_only_counts_as_a_name(ledger, live):
    shop, twin, other = _record(
        ledger,
        "NORD",
        _paid(1, "75.00", "LUMINA AI 123"),
        _paid(2, "75.00", "MAGAZIN"),
        _paid(3, "31.00", "ALTCEVA SHOP"),
    )
    assert ledger.assign_card("NORD", shop, "NORD")
    _receipt(ledger, "a", "Nova Exemplu Pte Ltd", "75.00")
    _receipt(ledger, "b", "Terra SRL", "31.00")
    before = _rows(ledger)
    assert before[shop]["explanation"] is None  # two equal debits, and no name says which
    assert before[other]["explanation"]["document"] == "b" * 64  # alone of its amount
    said = {"LUMINA AI 123": "same", "MAGAZIN": "unsure", "ALTCEVA SHOP": "different"}
    got, asked = _learn(ledger, lambda p: said[p["merchant"]])
    assert got == {"sent": 1, "asked": 3, "same": 1}
    assert {(p["merchant"], p["supplier"]) for p in asked} == {
        ("LUMINA AI 123", "Nova Exemplu Pte Ltd"),
        ("MAGAZIN", "Nova Exemplu Pte Ltd"),
        ("ALTCEVA SHOP", "Terra SRL"),
    }
    rows = _rows(ledger)
    assert rows[shop]["explanation"]["document"] == "a" * 64 and rows[twin]["explanation"] is None
    assert rows[other]["explanation"] is None  # another business: the amount alone was a coincidence
    assert _learn(ledger, lambda p: "same")[0] == {"sent": 0, "asked": 0, "same": 0}


def test_an_invoice_is_paid_by_a_merchant_known_to_be_its_supplier_never_by_another_business(ledger, live):
    first, second = _paid(4, "80.00", "BRAND UNU"), _paid(5, "90.00", "BRAND DOI")
    key, _ = _record(ledger, "NORD", first, second)
    assert ledger.assign_card("NORD", key, "NORD")
    _bill(ledger, "1", "80.00", supplier="Societate Mare SRL")
    _bill(ledger, "2", "90.00", supplier="Societate Mica SRL", cui="1002")
    assert _learn(ledger, lambda p: "same" if p["merchant"] == "BRAND UNU" else "different")[0]["asked"] == 2
    account = statements.Account(NORD_RON, "RON", [first, second])
    assert efactura.match_statement(ledger, statements.Statement("NORD", None, None, [account])) == ["1"]
    assert [ledger.efactura(m)["status"] for m in "12"] == ["paid", "open"]


def test_suppliers_differing_only_by_digits_do_not_share_a_cached_merchant_identity(ledger, live):
    tx = _paid(6, "85.00", "BRAND UNU", card="", counterparty_iban="RO00BANK0000000000000099")
    _record(ledger, "NORD", tx)
    _bill(ledger, "1", "85.00", supplier="X1 Labs SRL", cui="1011")
    _bill(ledger, "2", "85.00", supplier="X2 Labs SRL", cui="1012")
    merchants.keep(
        ledger,
        "NORD",
        {
            merchants.pair(tx, "X1 Labs SRL"): "same",
            merchants.pair(tx, "東京123"): "same",
            merchants.pair(tx, "バ123"): "same",
            merchants.pair(tx, "Alpha 1234567890123456"): "same",
        },
    )
    # A legacy pre-digit-key entry cannot match a distinct supplier after upgrade
    ledger.set_meta("merchants:NORD", json.dumps({"BRAND UNU|X LABS SRL": "same"}))
    check = merchants.known(ledger, "NORD")
    assert check(tx, "X1 Labs SRL") is True and check(tx, "X2 Labs SRL") is None and check(tx, "X Labs SRL") is None
    assert check(tx, "東京123") is True and check(tx, "大阪123") is None
    assert check(tx, "バ123") is True and check(tx, "パ123") is None
    assert check(tx, "Alpha 3456") is None and check(tx, "Alpha 1234567890123456") is None
    # With only X1 known, a debit for a rival amount does not treat X2 as a full-name match
    _bill(ledger, "3", "95.00", supplier="X2 Labs SRL", cui="1012")
    _bill(ledger, "4", "95.00", supplier="Alt Furnizor SRL", cui="1013")
    tx2 = _paid(7, "95.00", "BRAND UNU", card="", counterparty_iban="RO00BANK0000000000000099")
    account = statements.Account(NORD_RON, "RON", [tx2])
    assert efactura.match_statement(ledger, statements.Statement("NORD", None, None, [account])) == []
    assert [ledger.efactura(m)["status"] for m in ("3", "4")] == ["open", "open"]


@pytest.mark.parametrize("bought, owner", [(3, "NORD"), (2, None)])
def test_a_card_is_the_firms_once_three_of_its_debits_paid_the_firms_own_invoices(ledger, live, bought, owner):
    lines = [_paid(n, f"{n}1.00", f"FURNIZOR {'ABC'[n - 1] * 5}", card="7777", day=TODAY) for n in (1, 2, 3)]
    _record(ledger, "NORD", *lines)
    for n in range(1, bought + 1):
        _bill(ledger, str(n), f"{n}1.00", supplier=f"Furnizor {'ABC'[n - 1] * 5} SRL", cui=f"100{n}")
        ledger.db.execute("UPDATE efactura SET issue_date=? WHERE message_id=?", (TODAY.isoformat(), str(n)))
    assert cards.assign(ledger) == ({"7777": owner} if owner else {})
    assert ledger.card_owner("NORD", "7777") == owner


@pytest.mark.parametrize("amounts", [("31.00",), ("31.00", "31.00")])  # one debit it surely fits, or two it may
def test_a_card_that_may_have_paid_another_firms_invoice_is_nobodys(ledger, live, amounts):
    who = {"card": "7777", "day": TODAY}
    lines = [_paid(n, f"{n}1.00", f"FURNIZOR {'ABC'[n - 1] * 5}", **who) for n in (1, 2)]
    lines += [_paid(5 + n, amount, "TERRA MAGAZIN", **who) for n, amount in enumerate(amounts)]
    lines += [_paid(9, "41.00", "FURNIZOR DDDDD", **who)]
    _record(ledger, "NORD", *lines)
    for mid, co, supplier, total in (
        ("1", "NORD", "Furnizor AAAAA SRL", "11.00"),
        ("2", "NORD", "Furnizor BBBBB SRL", "21.00"),
        ("4", "NORD", "Furnizor DDDDD SRL", "41.00"),
        ("5", "STUDIO9", "Terra Magazin SRL", "31.00"),
    ):
        scenario._ef(ledger, mid, co, supplier, f"100{mid}", f"FE-{mid}", TODAY, None, total)
    assert cards.assign(ledger) == {} and ledger.card_owner("NORD", "7777") is None


def test_the_pass_reads_only_the_firms_stored_file_and_shows_no_account(ledger, live, tmp_path):
    keys = _record(ledger, "NORD", _paid(1, "75.00", "LUMINA AI"), _paid(2, "31.00", "ALTCEVA SHOP"))
    assert ledger.assign_card("NORD", keys[0], "NORD")
    own = finance_home() / "NORD" / "2026-10"
    own.mkdir(parents=True, exist_ok=True)
    day = (TODAY - timedelta(days=3)).isoformat()
    for folder, words, amount in ((own, "Factura Nova", "75.00"), (tmp_path, "In afara", "31.00")):
        data = text_pdf([words])
        (folder / f"{amount}.pdf").write_bytes(data)
        kw = {"vendor": f"Nova {NORD_RON}", "doc_date": day, "amount": amount, "currency": "RON"}
        sha = hashlib.sha256(data).hexdigest()
        assert ledger.add_document(sha, "NORD", day[:7], "receipt", str(folder / f"{amount}.pdf"), **kw)
    _, asked = _learn(ledger, lambda p: "unsure")
    assert {p["merchant"]: p["document"] for p in asked} == {"LUMINA AI": "Factura Nova", "ALTCEVA SHOP": ""}
    assert NORD_RON not in json.dumps(asked)


def test_money_the_merchant_returned_whole_needs_no_document(ledger, live):
    who = {"counterparty": "Magazin.example", "card_last4": "4321"}
    paid, part1, part2, kept, less = _record(
        ledger,
        "NORD",
        _tx(1, "debit", "50.00", day=TODAY - timedelta(days=9), **who),
        _tx(2, "credit", "30.00", **who),
        _tx(3, "credit", "20.00", **who),
        _tx(4, "debit", "70.00", day=TODAY - timedelta(days=9), **(who | {"counterparty": "Altul.example"})),
        _tx(5, "credit", "69.00", **(who | {"counterparty": "Altul.example"})),
    )
    assert ledger.assign_card("NORD", paid, "NORD")
    rows = _rows(ledger)
    assert rows[paid]["explanation"] == {"kind": "refund", "transactions": sorted([part1, part2])}
    assert [rows[k]["explanation"] for k in (part1, part2)] == [{"kind": "refund", "transactions": [paid]}] * 2
    assert rows[kept]["explanation"] is None and rows[less]["explanation"] is None  # only a part came back
    assert rows[paid]["can_link"] and not ledger.used_txs()  # written nowhere, and a person may say otherwise
    _link(ledger, paid, kind="label", reason="personal")
    assert _rows(ledger)[part1]["explanation"] is None


def test_a_tax_paid_to_the_budgets_account_explains_itself(ledger, live):
    budget, school = _record(
        ledger,
        "NORD",
        _tx(1, "debit", "340.00", counterparty="BUGETUL DE STAT", counterparty_iban=BUDGET),
        _tx(2, "debit", "55.00", counterparty="Scoala Exemplu", counterparty_iban=BUDGET),
    )
    assert _apply(ledger) == [budget]
    said = _rows(ledger)[budget]["explanation"]
    assert (said["label"], said["note"], said["link"]["rule"]) == ("other", links.TAXES, "bank")
    assert transaction_rows._no_document("other", said["note"]) == links.TAXES  # the row says it, not "altceva"
    assert _rows(ledger)[school]["explanation"] is None and Decimal(said["link"]["difference"]) == 0
