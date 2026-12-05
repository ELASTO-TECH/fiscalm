"""A supplier invoice and its receipt are one expense (fiscalm.same_invoice), whichever arrives first and however.
Synthetic data only: the firm is NORD (Atelier Nord SRL, CUI 11111111), the supplier an invented cloud service."""

import hashlib

import pytest
from pdf_fake import text_pdf
from test_mail_invoices import message, source_inbox  # noqa: F401  (its mail account, autouse)
from test_receipt_upload import reading

from fiscalm import docs, expenses, pack, receipt_header, same_invoice
from fiscalm.api import receipts as intake, state as api, uploads as upload_links
from fiscalm.mail import invoices as mi

BUYER = "Bill to: Atelier Nord SRL, VAT RO11111111"


def pdf(title, number, *lines):
    return text_pdf(
        [
            title,
            "Example Cloud, Inc.",
            f"Invoice number {number}",
            *lines,
            "Date 2026-10-28",
            BUYER,
            "Total 180.00 EUR",
        ]
    )


INVOICE = pdf("Invoice", "AB12CD34-0007", "Amount due 180.00 EUR")
RECEIPT = pdf("Receipt", "AB12CD34-0007", "Receipt number 2400-1111-2222", "Amount paid 180.00 EUR")


def arrive(ledger, monkeypatch, home, how, data, *, vendor="Example Cloud", n=0):
    """One document stored the way `how` stores it: added by hand (CLI), filed from a mail, or uploaded and read."""
    sha = hashlib.sha256(data).hexdigest()
    if how == "manual":
        path = home / f"doc{n}.pdf"
        path.write_bytes(data)
        out = docs.add_receipt(
            ledger, "NORD", path, vendor=vendor, doc_date="2026-10-28", amount="180.00", currency="EUR"
        )
        assert out["status"] == "added"
    elif how == "mail":
        assert mi.handle(ledger, message(("pdf", data), mid=f"m{n}", name=f'"{vendor}"')) == "filed:1"
    else:
        fields = {"buyer_name": "Atelier Nord SRL", "buyer_tax_id": "RO11111111", "seller_name": vendor}
        fields |= {"seller_tax_id": "", "number": "", "issue_date": "2026-10-28", "total": "180.00", "currency": "EUR"}
        reading(ledger, monkeypatch, card_last4="", **fields)
        token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
        assert intake.accept(ledger, token, [("pdf", data)])[0]["sha"] == sha
        receipt_header.extract_pending(ledger)
        assert ledger.document(sha)["amount"] == "180.00"
    return sha


@pytest.mark.parametrize(
    "first, second",
    [
        (("manual", INVOICE), ("mail", RECEIPT)),  # the invoice saved by hand, its receipt mailed later
        (("mail", RECEIPT), ("manual", INVOICE)),
        (("upload", RECEIPT), ("mail", INVOICE)),
        (("mail", INVOICE), ("upload", RECEIPT)),
    ],
)
def test_a_receipt_joins_its_invoice_in_either_order(ledger, monkeypatch, home, first, second):
    names = ("Example Cloud", "Example Cloud, Inc.")  # one supplier, written two ways
    shas = [
        arrive(ledger, monkeypatch, home, how, data, vendor=names[i], n=i)
        for i, (how, data) in enumerate((first, second))
    ]
    invoice, receipt = shas if first[1] is INVOICE else shas[::-1]
    assert same_invoice.join(ledger, "NORD") == 1
    assert same_invoice.join(ledger, "NORD") == 0  # once
    assert ledger.document(receipt)["same_as"] == invoice
    assert [d["sha"] for d in pack.pending_docs(ledger, "NORD", "2026-10")] == [invoice]
    s = api.state(ledger, "NORD")
    (row,) = s["documents"]
    assert (row["id"], [f["id"] for f in row["files"]]) == (invoice, [invoice, receipt])
    assert [e["document"] for e in s["expenses"] if e["document"]] == [invoice]


@pytest.mark.parametrize(
    "other, vendor",
    [
        (pdf("Invoice", "AB12CD34-0008", "Amount due 180.00 EUR"), "Example Cloud"),  # next month's invoice
        (RECEIPT, "Other Cloud"),  # the same number from another supplier
        (pdf("Receipt", "AB12CD34-0007", "Invoice number AB12CD34-0009"), "Example Cloud"),  # two numbers: doubt
    ],
)
def test_a_shared_amount_alone_joins_nothing(ledger, monkeypatch, home, other, vendor):
    arrive(ledger, monkeypatch, home, "manual", INVOICE)
    arrive(ledger, monkeypatch, home, "mail", other, vendor=vendor)
    assert same_invoice.join(ledger, "NORD") == 0
    assert len(pack.pending_docs(ledger, "NORD", "2026-10")) == 2


@pytest.mark.parametrize("sent", [["receipt"], ["receipt", "invoice"]])
def test_a_document_already_sent_stands_and_two_never_join(ledger, monkeypatch, home, sent):
    shas = {"receipt": arrive(ledger, monkeypatch, home, "mail", RECEIPT)}
    ledger.mark_documents_sent([shas["receipt"]], "2026-11-01")
    shas["invoice"] = arrive(ledger, monkeypatch, home, "manual", INVOICE)
    if "invoice" in sent:
        ledger.mark_documents_sent([shas["invoice"]], "2026-11-02")
    assert same_invoice.join(ledger, "NORD") == (0 if len(sent) == 2 else 1)
    assert ledger.document(shas["invoice"])["same_as"] == (None if len(sent) == 2 else shas["receipt"])
    assert expenses.derive("NORD", [], api.state(ledger, "NORD")["documents"]) and len(
        api.state(ledger, "NORD")["documents"]
    ) == (2 if len(sent) == 2 else 1)


@pytest.mark.parametrize(
    "text, number",
    [
        ("Receipt\nInvoice number AB12-0007\nReceipt number 2400-1111", "AB12-0007"),
        ("Factura nr. 123/2026\nNr. comanda 555", "123/2026"),
        ("Invoice no: X-1\nInvoice number X-2", ""),
        ("Order number 5555\nCustomer number 777", ""),
    ],
)
def test_only_the_labelled_invoice_number_counts(text, number):
    assert same_invoice.invoice_number(text) == number


def test_same_supplier_ignores_one_trailing_legal_form():
    assert same_invoice.same_supplier("Example Cloud", "Example Cloud, Inc.")
    assert not same_invoice.same_supplier("Example Cloud", "Example Cloud Services")
    assert not same_invoice.same_supplier("", "")
