"""Two documents of one supplier invoice are one expense: a card-paid supplier sends its invoice and, later, the
receipt of the same invoice (same invoice number, same total), by mail or uploaded or added by hand, in either order.

A document joins another (documents.same_as) only when both belong to the same firm, have the exact same total and
currency, print the same whole labelled invoice number (INVOICE_NUMBER, exactly one on each; a person's correction of
the number wins), name the same supplier (`supplier`: identity.firm_name, a legal form only one of them prints aside),
and exactly one of them is the invoice, the others its receipts. A shared amount or date alone proves nothing.

The invoice stands for the expense and the receipt joins it as proof of payment, unless the receipt already counts
(Ledger.document_counted: sent or frozen in a pack for the accountant, matched or linked to a payment or an e-Factura
invoice): then the invoice joins it. Anything in doubt stays on its own: two documents that stand, two invoices, two
legal forms in the group (documents joined earlier count too), a receipt paid partly with vouchers (its card part is
what a debit matches, documents.card_amount). Ledger.join_document re-checks what was read in its write, and a later
change of a document's firm, supplier, total or date undoes its joins (migration trigger), as does a person's
correction. A joined document leaves every list and pack (Ledger.documents) and shows as another file of the one it
joined (api.state); a joined receipt's payment date and card serve its invoice's bank match, and a receipt paid in
cash keeps its invoice off debits too (recon._receipts). A receipt that proves an e-Factura invoice paid leaves the
join (receipt_invoice, Ledger.link_bon).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from fiscalm.identity import firm_name
from fiscalm.ledger import INVOICE_READING, Ledger, finance_home, invoice_copy
from fiscalm.mail import invoices
from fiscalm.storage import read_file

# "Invoice number X", "Invoice no. X", "Factura nr. X", "Nr. factură X", "Rechnungsnummer X": the invoice's own number,
# never a receipt's, an order's or a customer's number printed beside it; what follows the label on its line.
INVOICE_NUMBER = re.compile(
    r"\b(?:(?:invoice|factur[aăi]|rechnung|facture|fattura)[ \t]*(?:number|no\.?|nr\.?|num[aă]r(?:ul)?|nummer|"
    r"n[°ºo]\.?|num[ée]ro|#)|nr\.?[ \t]*factur[aă]|rechnungsnummer)[ \t]*[:#.]?[ \t]*([^\n]*)",
    re.I,
)
# A number read whole: one token, then the line's end or a word without digits. A longer token, one going on with
# another sign ("SE-2026:100") or another group of digits ("AB12 0007") is never read in part.
WHOLE_NUMBER = re.compile(r"([A-Z0-9][A-Z0-9/._-]{2,30})[.,;]?(?:[ \t]*\Z|[ \t]+(?![^ \t]*\d))", re.I)
LEGAL_FORMS = {"inc", "llc", "ltd", "limited", "pbc", "plc", "corp", "gmbh", "ag", "bv", "sa", "sas", "sarl", "srl"}
FILE_MAX = 20 * 1024 * 1024


def invoice_number(text: str) -> str:
    """The one invoice number the text labels as such; "" for none, for two different ones, or beside one it can't read
    whole."""
    found = set()
    for m in INVOICE_NUMBER.finditer(text):
        whole = WHOLE_NUMBER.match(m.group(1))
        if whole and re.search(r"\d", whole.group(1)):
            found.add(whole.group(1).strip("._-/").upper())
        elif re.match(r"[^ \t]*\d", m.group(1)):
            return ""  # a labelled number it can't read whole: any number it did read proves nothing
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
    kept = L.get_meta(INVOICE_READING + d["sha"])
    if kept:
        return json.loads(kept) | _corrected(d)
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
    L.set_meta(INVOICE_READING + d["sha"], json.dumps(found))
    return found | _corrected(d)


def _corrected(d: dict) -> dict:
    """The number a person's last correction gave (`corrections`, read with the document), which wins over the PDF's."""
    history = json.loads(d["corrections"] or "[]")
    number = history[-1]["value"].get("number", "") if history else ""
    return {"number": number.upper()} if number else {}


def _keep(L: Ledger, docs: list[dict]) -> str | None:
    """The one document of the group that stands for the expense, or None in doubt: two legal forms, not exactly one
    invoice, two documents that stand (joined to, counted), or a receipt with a card part."""
    forms = {supplier(d["vendor"])[1] for d in docs} - {""}
    invoice = [d["sha"] for d in docs if reading(L, d).get("type") == "invoice"]
    parents = {d["same_as"] for d in docs if d["same_as"]}
    stand = {d["sha"] for d in docs if not d["same_as"] and L.document_counted(d["sha"])}
    keep = parents | stand or set(invoice)
    if len(forms) > 1 or len(invoice) != 1 or len(keep) != 1 or any(d["card_amount"] for d in docs):
        return None
    return keep.pop()


def _join_group(L: Ledger, docs: list[dict]) -> int:
    """Join the documents of one firm, supplier, total and invoice number, those joined already included; the number
    joined now."""
    sha = _keep(L, docs)
    stays = next((d for d in docs if d["sha"] == sha), None)
    return sum(L.join_document(d, stays) for d in docs if stays and d["sha"] != sha and not d["same_as"])


def join(L: Ledger, company: str) -> int:
    """Join the firm's documents of the same supplier invoice; returns how many joined another. Only documents of one
    supplier and total, one of them neither sent nor joined yet (only such a one may join), are ever read."""
    by_total = defaultdict(list)
    for d in L.documents(company=company, kind="receipt", joined=True):
        if invoice_copy(d):
            continue  # an e-Factura invoice's own copy stays out of every pack: a receipt joined to it would vanish
        row = dict(d) | {"corrections": L.get_meta("document-corrections:" + d["sha"])}  # re-checked when joining
        with contextlib.suppress(InvalidOperation, TypeError):
            by_total[(supplier(d["vendor"])[0], Decimal(d["amount"]), d["currency"])].append(row)
    joined = 0
    for (name, _, _), docs in by_total.items():
        if not name or all(d["sent_at"] or d["same_as"] for d in docs) or len(docs) < 2:
            continue
        by_number = defaultdict(list)
        for d in docs:
            number = reading(L, d).get("number")
            if number:
                by_number[number].append(d)
        joined += sum(_join_group(L, group) for group in by_number.values() if len(group) > 1)
    return joined
