"""Which document explains which card debit (fiscalm.receipt_match): the money must agree, the names must not disagree,
and a name that says nothing leaves only what fits nobody else. Synthetic data."""

from __future__ import annotations

import time
from datetime import date, timedelta
from decimal import Decimal

import pytest

from fiscalm import receipt_match
from fiscalm.bank.statements import DOMESTIC, Tx

DAY = date(2026, 10, 15)


def _debit(amount: str, who: str = "", *, days: int = 0, orig: str = "", currency: str = "RON", card: str = "") -> Tx:
    original = {"orig_amount": Decimal(orig), "orig_currency": currency} if orig else {}
    day = DAY + timedelta(days=days)
    return Tx(day, "POS", "", "debit", Decimal(amount), "RON", "", counterparty=who, card_last4=card, **original)


def _doc(
    amount: str, vendor: str = "", *, currency: str = "RON", card: str | None = None, sha: str = "r", **kw
) -> dict:
    return (
        {"sha": sha, "doc_date": DAY.isoformat(), "currency": currency, "amount": amount, "vendor": vendor}
        | {"card_last4": card}
        | kw
    )


RATE = _debit("50.00", "ALTUL", orig="10.00", currency="EUR")  # the statements show 5 lei for an euro
USAGE = _debit("99.00", "NORIEXEMPLU", days=60, orig="20.00", currency="EUR")


@pytest.mark.parametrize(
    "debits, doc, how",
    [
        ([_debit("30.00", "SHOPX")], _doc("30.00", "Magazin"), "exact"),  # alone of its amount
        ([_debit("30.00", "SHOPX", days=12)], _doc("30.00"), "exact"),
        ([_debit("30.00", "SHOPX", days=13)], _doc("30.00"), None),
        ([_debit("30.00", days=-13)], _doc("30.00"), None),
        ([_debit("30.00", "SHOPX"), _debit("30.00", "SHOPY")], _doc("30.00", "Magazin"), None),  # either could be it
        ([_debit("30.00", "MAGAZIN 7", days=2), _debit("30.00", "SHOPY")], _doc("30.00", "Magazin"), "exact"),
        ([_debit("30.00", "MAGAZIN", card="1111")], _doc("30.00", "Magazin", card="2222"), None),  # another card's
        (
            [_debit("30.00", "MAGAZIN")],
            _doc("90.00", "Magazin", card_amount="30.00"),
            "exact",
        ),  # vouchers paid the rest
        ([_debit("33.00", "MAGAZIN")], _doc("30.00", "Magazin"), "vendor"),  # a tip: a person says
        ([_debit("60.00", "MAGAZIN")], _doc("30.00", "Magazin"), None),
        ([_debit("100.50", "NORIEXEMPLU"), RATE], _doc("20.00", "Noriexemplu", currency="EUR"), "exact"),  # at the rate
        ([_debit("120.00", "NORIEXEMPLU"), RATE], _doc("20.00", "Noriexemplu", currency="EUR"), None),
        ([_debit("100.50", "SHOPX"), RATE], _doc("20.00", "Noriexemplu", currency="EUR"), None),  # nothing names it
        ([USAGE, _debit("5.00", days=-1)], _doc("20.00", "Noriexemplu", currency="EUR"), "exact"),  # billed late
        ([USAGE, _debit("5.00")], _doc("20.00", "Altcineva", currency="EUR"), None),
    ],
)
def test_a_document_explains_the_debit_its_money_and_name_fit(debits, doc, how):
    found = receipt_match.match_receipts(debits, [doc])
    assert {i: h for i, (h, _) in found.items()} == ({0: how} if how else {})


@pytest.mark.parametrize(
    "debits, docs, found",
    [
        (["100.50"], ["20.00", "20.50"], {0: "vendor"}),  # within the rate's margin of both
        (["100.50", "100.90"], ["20.00"], {0: "vendor"}),  # one document for two debits
        (["100.50", "100.90"], ["20.00", "20.00"], {0: "exact", 1: "exact"}),  # the same price twice
        (["100.50", "120.00"], ["20.00", "24.00"], {0: "exact", 1: "exact"}),
    ],
)
def test_a_sum_at_the_rate_explains_only_when_no_other_document_could_be_it(debits, docs, found):
    paid = [_debit(amount, "NORIEXEMPLU", days=n) for n, amount in enumerate(debits)]
    kept = [_doc(amount, "Noriexemplu", currency="EUR", sha=str(n)) for n, amount in enumerate(docs)]
    got = receipt_match.match_receipts([*paid, RATE], kept)
    assert {i: how for i, (how, _) in got.items()} == found


def test_what_the_installation_learned_of_two_names_counts_as_the_bank_writing_them():
    debits, doc = [_debit("30.00", "SHOPX"), _debit("30.00", "SHOPY")], _doc("30.00", "Firma Mare SRL")
    same = receipt_match.match_receipts(debits, [doc], lambda t, vendor: t.counterparty == "SHOPY" or None)
    assert [(i, how) for i, (how, _) in same.items()] == [(1, "exact")]
    assert receipt_match.match_receipts(debits[:1], [doc], lambda t, vendor: False) == {}  # another business
    asked = receipt_match.unnamed([*debits, _debit("30.00", "FIRMA MARE")], [doc], receipt_match.rates(debits))
    assert [t.counterparty for t, _ in asked] == ["SHOPX", "SHOPY"]


def test_a_years_receipts_are_matched_without_comparing_every_pair():
    debits = [_debit(f"{n % 700}.{n % 90 + 10}", f"MAGAZIN {n % 40}", days=n % 365) for n in range(3000)]
    docs = [
        _doc(f"{n % 700}.{n % 90 + 10}", f"Magazin {n % 40}", sha=str(n)) | {"doc_date": debits[n].date.isoformat()}
        for n in range(3000)
    ]
    start = time.process_time()
    assert len(receipt_match.match_receipts(debits, docs)) == 3000
    assert time.process_time() - start < 20


@pytest.mark.parametrize(
    "vendor, amount, found",
    [("Tipar Exemplu PFA", "840.00", True), ("Tipar Exemplu PFA", "839.00", False), ("Alt Nume SRL", "840.00", False)],
)
def test_a_transfer_to_a_romanian_account_takes_only_the_exact_document_of_its_supplier(vendor, amount, found):
    t = _debit("840.00", "TIPAR EXEMPLU PFA")
    t.card_last4, t.category = "", DOMESTIC
    assert bool(receipt_match.match_receipts([t], [_doc(amount, vendor)])) == found
