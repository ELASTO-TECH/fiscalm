"""Two documents of one supplier invoice are one expense: a card-paid supplier sends its invoice and, later, the
receipt of the same invoice (same invoice number, same total), by mail or uploaded or added by hand, in either order.

A document joins another (documents.same_as) only when both belong to the same firm, have the exact same total and
currency, print the same labelled invoice number (INVOICE_NUMBER, exactly one on each) and name the same supplier
(`supplier`: identity.firm_name, one trailing legal form aside). A shared amount or date alone proves nothing, and a
document in doubt (no number, two numbers, two documents already counted) stays on its own.

The invoice stands for the expense and the receipt joins it as proof of payment; a document already sent to the
accountant, matched or linked to a bank payment or to an e-Factura invoice always stands (Ledger.document_counted),
so a joined document never had any of that (Ledger.join_document re-checks it in its write). A joined document leaves every list, match and pack (Ledger.documents) and
shows as another file of the one it joined (api.state).
"""

from __future__ import annotations

import contextlib
import json
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from fiscalm.api import state
from fiscalm.identity import firm_name
from fiscalm.ledger import Ledger
from fiscalm.mail import invoices

# "Invoice number X", "Invoice no. X", "Factura nr. X", "Nr. factură X", "Rechnungsnummer X": the invoice's own number,
# never a receipt's, an order's or a customer's number printed beside it.
INVOICE_NUMBER = re.compile(
    r"\b(?:(?:invoice|factur[aăi]|rechnung|facture|fattura)[ \t]*(?:number|no\.?|nr\.?|num[aă]r(?:ul)?|nummer|"
    r"n[°ºo]\.?|num[ée]ro|#)|nr\.?[ \t]*factur[aă]|rechnungsnummer)[ \t]*[:#.]?[ \t]*([A-Z0-9][A-Z0-9/._-]{2,30})",
    re.I,
)
LEGAL_FORMS = {"inc", "llc", "ltd", "limited", "pbc", "plc", "corp", "gmbh", "ag", "bv", "sa", "sas", "sarl", "srl"}


def invoice_number(text: str) -> str:
    """The one invoice number the text labels as such; "" for none, or for two different ones."""
    found = {m.group(1).strip("._-/").upper() for m in INVOICE_NUMBER.finditer(text)}
    found = {n for n in found if re.search(r"\d", n)}
    return found.pop() if len(found) == 1 else ""


def supplier(name: str | None) -> str:
    """A supplier's name as one token (identity.firm_name) without one trailing legal form: "Alfa" is "Alfa, Inc."."""
    words = firm_name(name).split("-")
    return "-".join(words[:-1] if len(words) > 1 and words[-1] in LEGAL_FORMS else words)


def reading(L: Ledger, co: str, sha: str) -> dict:
    """The document's invoice number and type ("invoice" or "receipt"), read once from its stored PDF (api.state.read_doc,
    checked inside the firm's storage) and kept in meta; {} while the file can't be read."""
    kept = L.get_meta("invoice-number:" + sha)
    if kept:
        return json.loads(kept)
    raw = state.read_doc(L, co, sha)
    if raw is None:
        return {}
    text = (invoices.pdf_text(raw[1]) or "") if raw[1].startswith(b"%PDF-") else ""  # a photo prints no number to read
    found = {
        "number": invoice_number(text),
        "type": invoices.document_type(raw[1], text, accepted=True) if text else "",
    }
    L.set_meta("invoice-number:" + sha, json.dumps(found))
    return found


def _join_group(L: Ledger, company: str, docs: list) -> int:
    """Join the documents of one firm, supplier, total and invoice number; the number joined."""
    stand = [d for d in docs if L.document_counted(d["sha"])]
    if len(stand) > 1:
        return 0  # two documents already counted: doubt
    invoice = [d for d in docs if reading(L, company, d["sha"]).get("type") == "invoice"]
    keep = stand[0] if stand else invoice[0] if len(invoice) == 1 else min(docs, key=lambda d: d["created_at"])
    return sum(L.join_document(d, keep) for d in docs if d["sha"] != keep["sha"])


def join(L: Ledger, company: str) -> int:
    """Join the firm's documents of the same supplier invoice; returns how many joined another. Only documents of one
    supplier and total, one of them not sent yet (only such a one may join), are ever read."""
    by_total = defaultdict(list)
    for d in L.documents(company=company, kind="receipt"):
        with contextlib.suppress(InvalidOperation, TypeError):
            by_total[(supplier(d["vendor"]), Decimal(d["amount"]), d["currency"])].append(d)
    joined = 0
    for (name, _, _), docs in by_total.items():
        if not name or len(docs) < 2 or all(d["sent_at"] for d in docs):
            continue
        by_number = defaultdict(list)
        for d in docs:
            number = reading(L, company, d["sha"]).get("number")
            if number:
                by_number[number].append(d)
        joined += sum(_join_group(L, company, group) for group in by_number.values() if len(group) > 1)
    return joined
