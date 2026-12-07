"""A supplier invoice and its receipt are one expense (fiscalm.same_invoice), whichever arrives first and however.
Synthetic data only: the firm is NORD (Atelier Nord SRL, CUI 11111111), the supplier an invented cloud service."""

import hashlib
import json
from contextlib import closing
from datetime import date

import pytest
from pdf_fake import text_pdf
from synthetic_world import _ef
from test_mail_invoices import message, source_inbox  # noqa: F401  (its mail account, autouse)
from test_receipt_upload import reading

from fiscalm import docs, expenses, pack, receipt_header, recon, same_invoice
from fiscalm.api import receipts as intake, state as api, uploads as upload_links
from fiscalm.ledger import Ledger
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


def arrive(ledger, monkeypatch, home, how, data, *, vendor="Example Cloud", n=0, day="2026-10-28", payment="card"):
    """One document stored the way `how` stores it: added by hand (CLI), filed from a mail, or uploaded and read."""
    sha = hashlib.sha256(data).hexdigest()
    if how == "manual":
        path = home / f"doc{n}.pdf"
        path.write_bytes(data)
        out = docs.add_receipt(ledger, "NORD", path, vendor=vendor, doc_date=day, amount="180.00", currency="EUR")
        assert out["status"] == "added"
    elif how == "mail":
        assert mi.handle(ledger, message(("pdf", data), mid=f"m{n}", name=f'"{vendor}"')) == "filed:1"
    else:
        fields = {"buyer_name": "Atelier Nord SRL", "buyer_tax_id": "RO11111111", "seller_name": vendor}
        fields |= {"seller_tax_id": "", "number": "", "issue_date": day, "total": "180.00", "currency": "EUR"}
        reading(ledger, monkeypatch, card_last4="", payment=payment, **fields)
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
    "how, other, vendor",
    [
        ("mail", pdf("Invoice", "AB12CD34-0008", "Amount due 180.00 EUR"), "Example Cloud"),  # next month's invoice
        ("mail", RECEIPT, "Other Cloud"),  # the same number from another supplier
        ("mail", RECEIPT, "Example Cloud SA"),  # another legal form than the invoice's
        ("mail", pdf("Receipt", "AB12CD34-0007", "Invoice number AB12CD34-0009"), "Example Cloud"),  # two numbers
        ("mail", pdf("Invoice", "AB12CD34-0007", "Thank you"), "Example Cloud"),  # two invoices: no receipt
        ("manual", pdf("Invoice", "AB12CD34-0008"), "Example Cloud SRL"),  # a file of the same name, other bytes
    ],
)
def test_a_shared_amount_alone_joins_nothing(ledger, monkeypatch, home, how, other, vendor):
    arrive(ledger, monkeypatch, home, "manual", INVOICE, vendor="Example Cloud SRL")
    arrive(ledger, monkeypatch, home, how, other, vendor=vendor)
    assert same_invoice.join(ledger, "NORD") == 0
    assert len({d["path"] for d in pack.pending_docs(ledger, "NORD", "2026-10")}) == 2


def test_a_receipt_never_joins_an_invoice_marked_as_the_copy_of_an_efactura_invoice(ledger, monkeypatch, home):
    """The copy is never packed (the accountant has the invoice from SPV): its receipt, arriving later, stands alone."""
    invoice = arrive(ledger, monkeypatch, home, "upload", INVOICE)
    _ef(
        ledger,
        "901",
        "NORD",
        "Example Cloud Inc",
        "RO22222222",
        "AB12CD34-0007",
        date(2026, 10, 28),
        None,
        "180.00",
        "EUR",
    )
    assert ledger.mark_invoice_copy(invoice, "NORD", "901")
    receipt = arrive(ledger, monkeypatch, home, "manual", RECEIPT, n=1)
    assert same_invoice.join(ledger, "NORD") == 0 and ledger.document(receipt)["same_as"] is None
    assert [d["sha"] for d in pack.pending_docs(ledger, "NORD", "2026-11")] == [receipt]


def test_a_receipt_frozen_for_the_accountant_stands(ledger, monkeypatch, home):
    receipt = arrive(ledger, monkeypatch, home, "mail", RECEIPT)
    ledger.set_meta("pack_shas:NORD:2026-10", json.dumps([receipt]))
    ledger.set_pack("NORD", "2026-10", "prepared", str(home / "pack.zip"))
    invoice = arrive(ledger, monkeypatch, home, "manual", INVOICE)
    assert same_invoice.join(ledger, "NORD") == 1 and ledger.document(invoice)["same_as"] == receipt


def read(ledger, sha):
    """A document as same_invoice.join reads it, with the corrections it saw."""
    return dict(ledger.document(sha)) | {"corrections": ledger.get_meta("document-corrections:" + sha)}


CHANGES = ["invoice total", "receipt number", "supplier before", "number before", "receipt moved", "e-Factura proof"]


@pytest.mark.parametrize("change", CHANGES)
def test_a_later_change_undoes_or_refuses_the_join(ledger, monkeypatch, home, change):
    invoice = arrive(ledger, monkeypatch, home, "manual", INVOICE)
    receipt = arrive(ledger, monkeypatch, home, "mail", RECEIPT, n=1)
    if change.endswith("before"):  # another connection changes the receipt between reading and joining
        doc, keep = read(ledger, receipt), read(ledger, invoice)
        with closing(Ledger(ledger.path)) as other:
            if change == "number before":
                other.correct_document("NORD", receipt, "180.00", "EUR", "", "ZZ-1", "user:synthetic")
            with other.tx() as db:
                db.execute("UPDATE documents SET vendor='Other Cloud' WHERE sha=? AND ?", (receipt, change[0] == "s"))
        assert not ledger.join_document(doc, keep)
    else:
        assert same_invoice.join(ledger, "NORD") == 1
    if change == "receipt moved":  # any writer moving it to another firm (a takeover) undoes the join
        for co in ("STUDIO9", "NORD"):
            with ledger.tx() as db:
                db.execute("UPDATE documents SET company=? WHERE sha=?", (co, receipt))
    elif change == "e-Factura proof":  # the receipt proves the supplier's e-Factura: it is that invoice's now
        _ef(ledger, "701", "NORD", "Example Cloud", "", "AB12CD34-0007", date(2026, 10, 28), None, "180.00", "EUR")
        assert ledger.attach_receipt(receipt, "NORD", "701")
    elif not change.endswith("before"):
        sha, amount, number = (invoice, "250.00", "") if change == "invoice total" else (receipt, "180.00", "ZZ-1")
        ledger.correct_document("NORD", sha, amount, "EUR", "", number, "user:synthetic")
        assert same_invoice.join(ledger, "NORD") == 0
    assert ledger.document(receipt)["same_as"] is None and len(pack.pending_docs(ledger, "NORD", "2026-10")) == 2


def test_a_later_document_never_brings_a_second_supplier_into_a_join(ledger, monkeypatch, home):
    arrive(ledger, monkeypatch, home, "manual", INVOICE)
    arrive(ledger, monkeypatch, home, "mail", RECEIPT, vendor="Example Cloud SA")
    assert same_invoice.join(ledger, "NORD") == 1
    other = arrive(
        ledger, monkeypatch, home, "manual", pdf("Receipt", "AB12CD34-0007"), vendor="Example Cloud SRL", n=2
    )
    assert same_invoice.join(ledger, "NORD") == 0 and ledger.document(other)["same_as"] is None


@pytest.mark.parametrize("paid", ["card", "cash", "sent"])
def test_the_bank_match_sees_the_payment_of_a_joined_receipt(ledger, monkeypatch, home, paid):
    data = pdf("Receipt", "AB12CD34-0007", "Paid in CASH") if paid == "cash" else RECEIPT
    receipt = arrive(ledger, monkeypatch, home, "mail" if paid == "card" else "upload", data, payment=paid)
    if paid == "sent":  # the receipt stands, the invoice joins it: the receipt keeps its own payment date
        ledger.mark_documents_sent([receipt], "2026-11-01")
    invoice = arrive(ledger, monkeypatch, home, "manual", INVOICE, day="2026-10-01")
    assert same_invoice.join(ledger, "NORD") == 1
    stands = {"card": [invoice], "cash": [], "sent": [receipt]}[paid]  # paid in cash: no debit to explain
    assert [(r["sha"], r["doc_date"]) for r in recon._receipts(ledger, "NORD")] == [(s, "2026-10-28") for s in stands]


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
        ("Invoice number " + "A1" * 16, ""),  # longer than a number is read: never a part of it
        ("Invoice number SE-2026:100", ""),  # going on with another sign
        ("Invoice number AB12 0007\nInvoice number AB12 0008", ""),  # or with another group of digits
        ("Invoice number X-1\nInvoice number X-2 0007", ""),  # one it can't read whole makes the other doubtful
        ("Please quote the invoice number when paying\nInvoice number X-1", "X-1"),
        ("Invoice number AB12-0007   Date paid 2026-10-28", "AB12-0007"),  # a label beside it on the line
    ],
)
def test_only_the_labelled_invoice_number_counts(text, number):
    assert same_invoice.invoice_number(text) == number


def test_a_supplier_is_its_name_and_its_legal_form_apart():
    assert same_invoice.supplier("Example Cloud, Inc.") == ("example-cloud", "inc")
    assert same_invoice.supplier("Example Cloud Services") == ("example-cloud-services", "")


def test_doc_add_never_points_a_document_at_another_files_bytes(ledger, home):
    src = home / "invoice.pdf"
    src.write_bytes(INVOICE)
    folder = home / "NORD" / "2026-10" / "facturi"
    folder.mkdir(parents=True)
    digest = hashlib.sha256(INVOICE).hexdigest()
    for name in ("2026-10-28_Example-Cloud_invoice.pdf", f"2026-10-28_Example-Cloud_invoice_{digest}.pdf"):
        (folder / name).write_bytes(RECEIPT)  # other bytes already under both names it could take
    with pytest.raises(docs.DocRefused):
        docs.add_receipt(ledger, "NORD", src, vendor="Example Cloud", doc_date="2026-10-28", amount="180.00")
    assert ledger.document(digest) is None
