"""A read receipt finds the e-Factura invoice of the same purchase, when exactly one fits.

A shop that issues an e-Factura for a till purchase sends it a few days after the receipt. A receipt filled from its
own reliable reading (receipt_header) fits an invoice of its own firm when the supplier's tax id is the same, whole
(identity.tax_token: a Romanian CUI by its digits, a foreign VAT id with its country), the total and currency are equal
to the cent and the invoice is dated from the receipt's day to WINDOW days after. Rivals are counted before anything
is chosen: every invoice of the firm whatever its state, every reading of the firm whatever its age. Only a receipt
that fits exactly one invoice, which no other receipt fits, is associated, and only while that invoice is open, clean
and unexplained and the receipt still holds its reading's data (AGENTS.md rule 2: when in doubt, do nothing).

A till receipt (doc_type receipt) that prints how it was paid proves the invoice paid at the till: Ledger.link_bon
reserves `bon:<sha>` like a debit, so the receipt pays that one invoice, ever; a card purchase's debit is then used up
by Ledger.settle_bon_card, a cash one never looks for a debit. Any other receipt is only associated
(Ledger.attach_receipt). Runs in the tick, and in e-Factura sync before the autopay rule, so a purchase already paid
at the till never reaches a payment file.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from fiscalm import companies, history, receipt_header
from fiscalm.efactura import inbox
from fiscalm.identity import tax_token
from fiscalm.ledger import COPY, Ledger

WINDOW = 7  # days an invoice may follow its till receipt
RECENT = 90  # days back a receipt still looks for its invoice


def _fits(found: dict, supplier: str, invoice, *, rival: bool = False) -> bool:
    """The invoice is this receipt's purchase: its verified supplier, the exact total and currency, in the window.
    As a `rival` it only may be: a row kept with its tax id's digits alone, or nothing left to pay (an invoice whose
    payable the payment at the till brought to zero)."""
    try:
        day, issued = date.fromisoformat(found["doc_date"]), date.fromisoformat(invoice["issue_date"] or "")
        payable, paid = Decimal(invoice["total"] or ""), Decimal(found["amount"])
    except (ValueError, InvalidOperation):
        return False
    if not (supplier and day <= issued <= day + timedelta(days=WINDOW)):
        return False
    same_currency = invoice["currency"] == found["currency"]
    if not rival:
        return bool(invoice["supplier_tax_id"]) and _supplier(invoice) == supplier and same_currency and payable == paid
    digits = re.sub(r"\D", "", supplier)
    maybe = _supplier(invoice) == supplier or not invoice["supplier_tax_id"] and _supplier(invoice) == digits
    return maybe and same_currency and payable in (0, paid)


def _supplier(invoice) -> str:
    """The invoice's supplier as identity.tax_token reads it; a row kept before its full tax id has its digits only."""
    if invoice["supplier_tax_id"]:
        return tax_token(invoice["supplier_tax_id"])
    return re.sub(r"\D", "", invoice["supplier_cui"] or "")


def _nothing_prepaid(invoice) -> bool:
    """The invoice's own UBL asks its whole total: nothing prepaid. A deposit at the till leaves the rest payable, and
    a receipt of that deposit is no proof the invoice is paid. An unreadable file proves nothing either."""
    try:
        tree = inbox.stored_tree(invoice["company"], invoice["raw_path"])
    except inbox.UblError:
        return False
    total = tree.find("{*}LegalMonetaryTotal") if tree is not None else None
    if total is None:
        return False
    amounts = {k: (total.findtext("{*}" + k) or "").strip() for k in ("TaxInclusiveAmount", "PayableAmount")}
    prepaid = (total.findtext("{*}PrepaidAmount") or "0").strip()
    try:
        return Decimal(prepaid) == 0 and Decimal(amounts["TaxInclusiveAmount"]) == Decimal(amounts["PayableAmount"])
    except InvalidOperation:
        return False


def _open(invoice) -> bool:
    """An invoice a receipt may still take: open, parsed, without recorded issues (another buyer, a bad account), and
    neither associated with a document nor explained by a transaction."""
    return (
        invoice["status"] == "open"
        and invoice["parse_error"] is None
        and not json.loads(invoice["issues"] or "[]")
        and not invoice["taken"]
    )


def _readings(L: Ledger, company: str) -> list[tuple]:
    """(document, its reading's fields, supplier tax id, receipt pays) for every reliable reading of the firm."""
    out = []
    for row in L.db.execute(
        "SELECT d.*, h.header, u.uploaded_at, EXISTS (SELECT 1 FROM tx_link_items WHERE item='receipt '||d.sha) AS named "
        "FROM documents d JOIN receipt_headers h USING(sha) JOIN receipt_uploads u USING(sha) "
        "WHERE d.company=? AND d.kind='receipt' AND d.source LIKE 'upload:%' AND h.header IS NOT NULL "
        "AND d.issues NOT LIKE ?",  # an invoice's own copy is no receipt of it
        (company, f"%{COPY}%"),
    ):
        header = json.loads(row["header"])
        found = receipt_header.fields(header, company, row["uploaded_at"])
        if found:
            # proof of payment: a till receipt the AI read with confidence, whose AI answer and printed text (when
            # read) agree on card or cash. A doubtful reading still fills the receipt, but proves no payment.
            said = header.get("payment_said", "")
            pays = (
                bool(header.get("confident"))
                and header["doc_type"] == "receipt"
                and header.get("payment") in ("card", "cash")
                and said == header["payment"]
            )
            out.append((row, found, tax_token(header["seller_tax_id"]), pays))
    return out


def pairs(L: Ledger, company: str, today: date) -> list[tuple[str, str, bool]]:
    """(receipt sha, invoice message id, the receipt proves payment) for each receipt and invoice that fit only each
    other, when both may still be changed."""
    invoices = L.db.execute(
        "SELECT e.*, EXISTS (SELECT 1 FROM documents d WHERE d.efactura_id=e.message_id) "
        "OR EXISTS (SELECT 1 FROM tx_link_items WHERE item='efactura '||e.message_id) AS taken "
        "FROM efactura e WHERE company=? AND doc_type='invoice' AND status!='duplicate'",
        (company,),
    ).fetchall()
    invoices += [  # history invoices are rivals too, never taken (history.rows: one sync also brought is not listed)
        {
            "supplier_tax_id": h["party_tax_id"],
            "supplier_cui": h["party_cui"],
            "status": "history",
            "message_id": "history:" + h["xml_sha"],
        }
        | {k: h[k] for k in ("issue_date", "total", "currency")}
        for h in history.rows(L, company, "received")
        if h["doc_type"] == "invoice"
    ]
    readings = _readings(L, company)
    fits = {
        row["sha"]: [i for i in invoices if _fits(found, supplier, i, rival=True)]
        for row, found, supplier, _ in readings
    }
    claims = Counter(i["message_id"] for found in fits.values() for i in found)
    since = (today - timedelta(days=RECENT)).isoformat()
    out = []
    for row, found, supplier, pays in readings:
        mine = fits[row["sha"]]
        filled = all(row[k] == v for k, v in found.items() if k != "vendor")  # still the reading's own data
        free = row["efactura_id"] is None and not row["named"] and found["doc_date"] >= since
        sure = len(mine) == 1 and _fits(found, supplier, mine[0])
        if sure and claims[mine[0]["message_id"]] == 1 and _open(mine[0]) and filled and free:
            out.append((row["sha"], mine[0]["message_id"], pays and _nothing_prepaid(mine[0])))
    return out


def _number(value: str | None) -> tuple[str, ...]:
    """An invoice number as its groups of letters and digits of any script, none dropped: "AT-1311" is "AT 1311", but
    "A1-23" is never "A12-3"."""
    return tuple(re.findall(r"[^\W_]+", (value or "").upper()))


# letters, a separator, then a number of plain signs only: nothing the paper prints is dropped unseen (_number)
SERIES = re.compile(r"[A-Z]+[ .:/-]+([A-Z0-9][A-Z0-9 ./-]*)")


def _after_series(printed: str, number: tuple[str, ...]) -> bool:
    """The paper prints the e-Factura's number after a series of letters: "SER 4410" where the e-Factura says "4410"."""
    m = SERIES.fullmatch(printed.strip().upper())
    return bool(m and number) and _number(m.group(1)) == number


def copies(L: Ledger, company: str) -> list[tuple[str, str]]:
    """(upload sha, invoice message id) for each upload that is one of the firm's e-Factura invoices over again: read
    as an invoice (receipt_header.reliable) whose buyer is this firm or nobody at all and whose text doesn't say
    otherwise (as receipt_header.fields), with the same supplier tax id (whole: an invoice kept without it is never
    matched), number (or that number after a series: _after_series), total and issue date as exactly one invoice of the firm that came from SPV, whatever its state;
    a currency it prints must be the invoice's. The accountant has that invoice from SPV. Never a receipt (a bon, a
    payment confirmation), one a person corrected (their data rules), one another document joined or that joined
    another (same_invoice: its receipt would vanish with it), nor an invoice a history import brought (nobody knows
    the accountant has it)."""
    invoices = L.db.execute(
        "SELECT message_id, number, total, currency, issue_date, supplier_tax_id FROM efactura "
        "WHERE company=? AND doc_type='invoice' AND status!='duplicate' AND COALESCE(upload_id,'')!=? "
        "AND COALESCE(supplier_tax_id,'')!=''",
        (company, history.IMPORTED),
    ).fetchall()
    uploads = L.db.execute(
        "SELECT d.sha, h.header FROM documents d JOIN receipt_headers h USING(sha) WHERE d.company=? "
        "AND d.kind='receipt' AND d.source LIKE 'upload:%' AND d.sent_at IS NULL AND d.efactura_id IS NULL "
        "AND d.issues IN ('[]','[\"to-check\"]') AND json_extract(h.header, '$.doc_type')='invoice' "
        "AND NOT EXISTS (SELECT 1 FROM meta WHERE key='document-corrections:'||d.sha) "
        "AND d.same_as IS NULL AND NOT EXISTS (SELECT 1 FROM documents j WHERE j.same_as=d.sha)",
        (company,),
    ).fetchall()
    out = []
    for row in uploads:
        x = json.loads(row["header"])
        supplier, number = tax_token(x["seller_tax_id"]), _number(x["number"])
        others = x["buyer"] != company and (x["buyer"] or x["buyer_tax_id"] or x["buyer_name"])
        mine = not others and x["seller"] != company and not receipt_header.contradicted(x, company)
        if not (receipt_header.reliable(x) and mine and supplier and number and x["total"]):
            continue
        alike = [
            (i["message_id"], _number(i["number"]))
            for i in invoices
            if tax_token(i["supplier_tax_id"]) == supplier
            and (i["total"], i["issue_date"]) == (x["total"], x["issue_date"])
            and x["currency"] in ("", i["currency"])
        ]
        same = [mid for mid, n in alike if n == number] or [mid for mid, n in alike if _after_series(x["number"], n)]
        if len(same) == 1:
            out.append((row["sha"], same[0]))
    return out


def associate(L: Ledger, today: date) -> int:
    """Associate each firm's receipts with the one invoice each fits; every pair is decided again under the write lock,
    so a receipt or invoice that changed since is left alone. Returns how many were associated. An upload that is an
    invoice's own copy is marked first (copies, Ledger.mark_invoice_copy) and is never its receipt."""
    done = 0
    for company in companies.all(L):
        with L.tx(immediate=True):  # read and marked under one write lock: no rival invoice arrives in between
            for sha, mid in copies(L, company):
                L.mark_invoice_copy(sha, company, mid)
        for sha, mid, _ in pairs(L, company, today):
            with L.tx():
                again = {(s, m): pays for s, m, pays in pairs(L, company, today)}
                if (sha, mid) in again:
                    paid = again[(sha, mid)]
                    note = "plătit la casă, bon citit automat"
                    done += L.link_bon(sha, mid, note) if paid else L.attach_receipt(sha, company, mid)
    return done
