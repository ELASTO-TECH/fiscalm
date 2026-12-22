"""A receipt that exists only as a merchant's mail, a ride's or a meal's, filed as a document like any other: the mail's
own text on A4 pages, with the amount its debit was charged, linked to that debit (links.mailed_receipt). purchases
decides which mail is whose receipt. Mails are untrusted: nothing in one chooses an action, a URL or a file."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from email.utils import parseaddr

from fiscalm import links, order_mail
from fiscalm.invoicing.canvas import BODY, INK, Canvas, printable
from fiscalm.ledger import Ledger, LinkRefused
from fiscalm.mail import invoices

SOURCE = "mail:receipt:"  # documents.source, then the mail's key: one mail is one receipt


def taken(L: Ledger) -> set[str]:
    """The mails already used by any of the firms: filed as a receipt, or read as the order of a debit (purchases)."""
    rows = L.db.execute("SELECT source FROM documents WHERE source LIKE ?", (SOURCE + "%",))
    filed = {r["source"].removeprefix(SOURCE) for r in rows}
    return filed | {json.loads(v)["mail"] for v in L.meta_values("order:")}


def file(L: Ledger, r: dict, m: dict, paid: tuple[Decimal, str]) -> bool:
    """Keep the mail as the receipt of a debit (transactions.view row) of the amount `paid`, and explain the debit by it.
    False when its text can't be printed whole, when it carries a file (mail.invoices reads those), when it is filed
    already or when the debit was explained meanwhile."""
    said = order_mail.text(m)
    if m["attached"] or sum(map(str.isalpha, printable(said))) != sum(map(str.isalpha, said)):
        return False
    data = _pdf(m)
    sha, company, day = hashlib.sha256(data).hexdigest(), r["company"], m["date"].isoformat()
    # the file first, named by its digest, so writing it again is harmless
    path = invoices._store((company, "documents", "mail"), sha, "pdf", data)
    vendor = order_mail.merchant(r["counterparty"] or r["details"]).capitalize()
    try:
        with L.tx(immediate=True) as db:
            if m["key"] in taken(L) or not L.add_document(
                sha,
                company,
                day[:7],
                "receipt",
                str(path),
                vendor=vendor,
                doc_date=day,
                amount=f"{paid[0]:.2f}",
                currency=paid[1],
                source=SOURCE + m["key"],
            ):
                return False
            db.execute(
                "INSERT INTO mail_documents(sha,account,message_id,address,sender,subject,received) VALUES(?,?,?,?,?,?,?)",
                (sha, m["account"], m["key"], parseaddr(m["sender"])[1], m["sender"], m["subject"], day),
            )
            L.set_meta("document-type:" + sha, "receipt")
            links.mailed_receipt(L, company, r["id"], sha, paid)
    except LinkRefused:  # nothing is filed for a debit that is not its
        return False
    return True


def _pdf(m: dict) -> bytes:
    """The mail's text on A4 pages, the same bytes for the same mail. Characters the font lacks are left out."""
    c, y = Canvas(), 790.0

    def write(said: str, size: float, weight: str = "Regular", fill: str = BODY) -> None:
        nonlocal y
        for row in c.wrap(printable(said), 505, size, weight):
            if y < 50:
                c.pages.append([])
                y = 790.0
            c.text(row, 45, y, size, weight, fill)
            y -= size * 1.5

    write(m["subject"], 13, "SemiBold", INK)
    write(f"De la: {m['sender']}", 9)
    write(f"Data: {m['date']:%d.%m.%Y}", 9)
    write(f"Mesaj: {m['key'].removeprefix('imap:')}", 9)
    y -= 12
    for line in m["lines"].splitlines():
        write(line, 9)
    return c.save()
