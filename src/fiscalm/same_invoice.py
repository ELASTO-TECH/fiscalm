"""Two documents of one supplier invoice are one expense: a card-paid supplier sends its invoice and, later, the
receipt of the same invoice (same invoice number, same total), by mail or uploaded or added by hand, in either order.

A document joins another (documents.same_as) only when both belong to the same firm, have the exact same total and
currency, print the same whole labelled invoice number (INVOICE_NUMBER, exactly one on each; a person's correction of
the number wins), name the same supplier (`supplier`: identity.firm_name, a legal form only one of them prints aside),
and exactly one of them is the invoice, the others its receipts. A shared amount or date alone proves nothing.

The invoice stands for the expense and the receipt joins it as proof of payment, unless the receipt already counts
(Ledger.document_counted: sent or frozen in a pack for the accountant, matched or linked to a payment or an e-Factura
invoice): then the invoice joins it. Anything in doubt stays on its own: two documents that count, two invoices, a
till receipt of a Romanian seller (its e-Factura invoice may still come, receipt_invoice), a receipt paid partly with
vouchers (its card part is what a debit matches, documents.card_amount). Ledger.join_document re-checks what was read in
its write, and a later change of a document's firm, supplier, total or date undoes its joins (migration trigger).
A joined document leaves every list, match and pack (Ledger.documents) and shows as another file of the one it joined
(api.state).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from fiscalm import receipt_header
from fiscalm.identity import firm_name
from fiscalm.ledger import Ledger, finance_home
from fiscalm.mail import invoices
from fiscalm.storage import read_file

# "Invoice number X", "Invoice no. X", "Factura nr. X", "Nr. factură X", "Rechnungsnummer X": the invoice's own number,
# never a receipt's, an order's or a customer's number printed beside it; a longer token is not read in part.
INVOICE_NUMBER = re.compile(
    r"\b(?:(?:invoice|factur[aăi]|rechnung|facture|fattura)[ \t]*(?:number|no\.?|nr\.?|num[aă]r(?:ul)?|nummer|"
    r"n[°ºo]\.?|num[ée]ro|#)|nr\.?[ \t]*factur[aă]|rechnungsnummer)[ \t]*[:#.]?[ \t]*"
    r"([A-Z0-9][A-Z0-9/._-]{2,30})(?![A-Z0-9/_-])",
    re.I,
)
LEGAL_FORMS = {"inc", "llc", "ltd", "limited", "pbc", "plc", "corp", "gmbh", "ag", "bv", "sa", "sas", "sarl", "srl"}
FILE_MAX = 20 * 1024 * 1024


def invoice_number(text: str) -> str:
    """The one invoice number the text labels as such; "" for none, or for two different ones."""
    found = {m.group(1).strip("._-/").upper() for m in INVOICE_NUMBER.finditer(text)}
    found = {n for n in found if re.search(r"\d", n)}
    return found.pop() if len(found) == 1 else ""


def supplier(name: str | None) -> tuple[str, str]:
    """A supplier's name as one token (identity.firm_name) and its trailing legal form, apart: ("alfa", "inc")."""
    words = firm_name(name).split("-")
    if len(words) > 1 and words[-1] in LEGAL_FORMS:
        return "-".join(words[:-1]), words[-1]
    return "-".join(words), ""


def reading(L: Ledger, d) -> dict:
    """The document's invoice number and type ("invoice" or "receipt"), read once from its stored PDF inside its own
    firm's storage, only when the bytes are the document's own, and kept in meta; {} while it can't be read."""
    kept = L.get_meta("invoice-number:" + d["sha"])
    if kept:
        return json.loads(kept) | _corrected(L, d["sha"])
    raw = read_file(d["path"], [(finance_home() / d["company"]).resolve()], FILE_MAX)
    if raw is None or hashlib.sha256(raw[1]).hexdigest() != d["sha"]:
        return {}
    text = invoices.pdf_text(raw[1]) if raw[1].startswith(b"%PDF-") else ""  # a photo prints no number to read
    if text is None:
        return {}  # pdftotext failed or timed out: read again on a later tick
    found = {
        "number": invoice_number(text),
        "type": invoices.document_type(raw[1], text, accepted=True) if text else "",
    }
    L.set_meta("invoice-number:" + d["sha"], json.dumps(found))
    return found | _corrected(L, d["sha"])


def _corrected(L: Ledger, sha: str) -> dict:
    history = json.loads(L.get_meta("document-corrections:" + sha) or "[]")
    number = history[-1]["value"].get("number", "") if history else ""
    return {"number": number.upper()} if number else {}


def _apart(L: Ledger, d) -> bool:
    """A document that never joins nor is joined: paid partly with vouchers, or a Romanian seller's till receipt."""
    header = receipt_header.stored(L, d["sha"])
    return bool(d["card_amount"]) or bool(header) and receipt_header.romanian_seller(header)


def _join_group(L: Ledger, docs: list) -> int:
    """Join the documents of one firm, supplier, total and invoice number; the number joined."""
    forms = {supplier(d["vendor"])[1] for d in docs} - {""}
    invoice = [d for d in docs if reading(L, d).get("type") == "invoice"]
    stand = [d for d in docs if L.document_counted(d["sha"])]
    if len(forms) > 1 or len(invoice) != 1 or len(stand) > 1 or any(_apart(L, d) for d in docs):
        return 0  # two legal forms, not exactly one invoice, two documents already counted, or a till's proof: doubt
    keep = stand[0] if stand else invoice[0]
    return sum(L.join_document(d, keep) for d in docs if d["sha"] != keep["sha"])


def join(L: Ledger, company: str) -> int:
    """Join the firm's documents of the same supplier invoice; returns how many joined another. Only documents of one
    supplier and total, one of them not sent yet (only such a one may join), are ever read."""
    by_total = defaultdict(list)
    for d in L.documents(company=company, kind="receipt"):
        with contextlib.suppress(InvalidOperation, TypeError):
            by_total[(supplier(d["vendor"])[0], Decimal(d["amount"]), d["currency"])].append(d)
    joined = 0
    for (name, _, _), docs in by_total.items():
        if not name or len(docs) < 2 or all(d["sent_at"] for d in docs):
            continue
        by_number = defaultdict(list)
        for d in docs:
            number = reading(L, d).get("number")
            if number:
                by_number[number].append(d)
        joined += sum(_join_group(L, group) for group in by_number.values() if len(group) > 1)
    return joined
