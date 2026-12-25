"""A document's header, read by the install's AI (ai_extract) and checked before anything uses it: an uploaded receipt's,
or a document of a mail or of Drive whose amount its printed text didn't give.

An upload (Bondrop, Cheltuieli, an install-wide link) arrives as bytes only. The scheduler reads it with the AI within
seconds (scheduler.UPLOADS), or at the next tick, and keeps the answer in `receipt_headers`, so a file is read once: a
request that brought no answer (an outage, a refusal), or one with fields that failed their rule (`rejected`), is made
again on later ticks, at most TRIES times. A reading fills the document's date, amount, currency, shop and card only
when it is complete, plausible and contradicts nothing, is a receipt or an invoice, and names as buyer the upload's own
firm or no buyer at all (a till receipt rarely names one). Anything else leaves the document as it was: unread, out of
the accountant's pack (pack.held_upload), unmatched. A HEIC photo is never read: no provider takes it, and fiscalm has
no decoder; a person gives its date and amount (docs.correct) or names its card payment (links.receipt) instead.

A document that wasn't uploaded is read only when the bank account shows debits it may be about, and takes only its
amount and currency from the reading: the rules that stored it know its date and firm.

The reading is a proposal (AGENTS.md rule 5). It never settles anything: a filled receipt only lets the existing
matchers find its card debit (receipt_match.match_receipts) and lets the pack carry it.
"""

from __future__ import annotations

import dataclasses
import fcntl
import hashlib
import json
import re
from datetime import date, timedelta
from decimal import Decimal

from fiscalm import ai, ai_extract, companies, integrations, receipt_match
from fiscalm.api import receipts
from fiscalm.identity import tax_token
from fiscalm.ledger import REREAD, Ledger, finance_home
from fiscalm.mail import invoices
from fiscalm.pdftext import first_page_png
from fiscalm.storage import read_file

BATCH = 3  # readings per tick: each is one AI request
NEW_BATCH = 40  # first readings when new uploads ask for theirs (scheduler.UPLOADS); the rest wait for the ticks
TRIES = 3  # requests per upload that brought no answer its rules accept before it stays unread
IMAGES = {"jpg": "image/jpeg", "png": "image/png"}
# what a second reading must say again before it replaces the first (repeats), beside the names of the two parties
FACTS = ("doc_type", "buyer", "seller", "buyer_tax_id", "seller_tax_id", "number", "issue_date", "total", "currency")
FACTS += ("card_last4", "payment", "card_amount", "card_said", "voucher_said")
KINDS = ("receipt", "invoice")  # a pro forma, a credit note or anything else never stands for an expense
OLDEST = timedelta(days=366)  # a receipt dated further back than this before its upload is a misreading
# a stored document that isn't an upload, without an amount, dated near a debit of its firm in the last year
UNPRICED = """d.source NOT LIKE 'upload:%' AND d.amount IS NULL AND d.efactura_id IS NULL AND EXISTS (SELECT 1 FROM
statement_txs t WHERE t.company=d.company AND t.direction='debit'
AND t.day >= date('now', '-1 year') AND t.day BETWEEN date(d.doc_date, '-10 days') AND date(d.doc_date, '+90 days'))"""
UNAVAILABLE = "receipt_reader_unavailable"  # meta: the last tick found the AI integration unable to answer


def stored_file(L: Ledger, sha: str) -> tuple[str, bytes] | None:
    """The document's bytes, read inside its own firm's storage (an upload's: receipts.storage_root) and checked against
    its id."""
    row = L.db.execute("SELECT company, path, source FROM documents WHERE sha=?", (sha,)).fetchone()
    if not row:
        return None
    uploaded = (row["source"] or "").startswith("upload:")
    root = receipts.storage_root(row["company"]) if uploaded else finance_home().resolve() / row["company"]
    raw = read_file(row["path"], [root], receipts.FILE_MAX)
    return raw if raw and hashlib.sha256(raw[1]).hexdigest() == sha else None


def content(data: bytes) -> tuple[str, tuple[str, bytes] | None]:
    """What the AI is shown: a PDF's text, else its first page as a picture (a scan); a JPEG or PNG photo as is. The
    bytes say what the file is (receipts.sniff), never its stored name."""
    try:
        kind = receipts.sniff(data)
    except receipts.Refused:
        return "", None
    if kind == "pdf":
        text = invoices.pdf_text(data) or ""
        page = None if text.strip() else first_page_png(data, dpi=150)
        return text, ("image/png", page) if page else None
    return "", (IMAGES[kind], data) if kind in IMAGES else None


def read(L: Ledger, data: bytes) -> dict | None:
    """One checked reading: {} when there is nothing to read, None when the request brought no answer. Raises
    ai.Unavailable when no request was made (the AI went unavailable): that costs the upload no try."""
    text, image = content(data)
    if not text.strip() and image is None:
        return {}
    firms = list(companies.all(L))
    unavailable: list[ai.Unavailable] = []

    def ask(system: str, prompt: str, schema: dict, picture: tuple[str, bytes] | None) -> dict:
        try:
            return ai.ask_json(L, system, prompt, schema, image=picture)
        except ai.Unavailable as e:  # extract swallows every failure: keep this one apart
            unavailable.append(e)
            raise

    x = ai_extract.extract(L, firms, text=text, image=image, ask=ask)
    if unavailable:
        raise unavailable[0]
    if not x:
        return None
    return dataclasses.asdict(x) | {"printed": printed(L, data, text) if text.strip() else {}}


def _labelled_buyer(L: Ledger, text: str) -> str:
    """The firm key of the buyer block the text labels (invoices.pdf_party), "?" for a buyer that is none of the firms,
    "" for no labelled buyer."""
    firms = companies.all(L)
    name, tax_id = invoices.pdf_party(text, "buyer")
    if name or tax_id:
        found = [k for k, co in firms.items() if (tax_token(tax_id) == co.cui if tax_id else co.named_in(name))]
        return found[0] if len(found) == 1 else "?"
    lines = [line for line in text.splitlines() if line.strip()]
    for n, line in enumerate(lines):  # a buyer label followed by a name, without a tax id: on its line, or the next
        label = invoices.BUYER.search(line)
        rest = line[label.end() :] if label else ""
        if label and not re.search(r"\w", rest) and n + 1 < len(lines):
            rest = lines[n + 1]
        if re.search(r"[^\W\d_]{3}|\d{6}", rest):  # a name, or a tax id
            found = [k for k, co in firms.items() if co.named_in(rest) or co.tax_id_match(rest)]
            return found[0] if len(found) == 1 else "?"
    return ""


def printed(L: Ledger, data: bytes, text: str) -> dict:
    """What a PDF's own text says, by the mail rules (invoices.read_pdf): the firms it names with their roles, the
    firms it disputes, why it is never an expense (a pro forma, a credit note), its totals, and its labelled buyer."""
    rules = invoices.read_pdf(data, allow_ro_supplier=True)
    named = rules.firms
    # whatever the title says: a pro forma, a credit note, or a refund printing a negative total
    never = (
        invoices.PROFORMA.search(text)
        or invoices.CREDIT.search(text)
        or any(Decimal(total) < 0 for total, _ in invoices.totals(text))
    )
    return {
        "roles": rules.roles,
        "disputed": invoices.disputed(text, named) if named else [],
        "refused": "not-expense" if never or rules.refused in ("proforma", "credit-note") else "",
        "totals": rules.totals,
        "buyer": _labelled_buyer(L, text),
        "card": rules.card_last4,
        "date": rules.date,
        "negative": _negative_amounts(text),
    }


def _negative_amounts(text: str) -> list[str]:
    """Amounts the text prints with a minus sign, wherever they stand: a refund's total may be the AI's reading."""
    found = set()
    for m in ai_extract.AMOUNT.finditer(text):
        before = text[: m.start()].rstrip(" ")
        if before[-1:] in ("-", "\u2212") and not re.search(r"\w\Z", before[:-1]):
            found.add(f"{ai_extract.money(m.group(1), m.group(2)):.2f}")
    return sorted(found)


def reliable(header: dict) -> bool:
    """The AI's own confidence gates nothing: it doubts clear receipts over fields no rule needs. Only the engine's checks
    decide, and settling stays with the strict rules downstream (receipt_invoice, recon)."""
    return not header.get("rejected") and header.get("doc_type") in KINDS and not disagrees(header)


def contradicted(header: dict, company: str) -> bool:
    """The document's own text says `company` is not its buyer: it labels the firm the seller, labels another firm
    the buyer, or names the firm only on a delivery address or with labels that disagree (invoices.disputed)."""
    printed = header.get("printed") or {}
    roles = printed.get("roles") or {}
    other_buyer = printed.get("buyer", "") not in ("", company)
    return (
        company in (printed.get("disputed") or [])
        or roles.get(company) == "seller"
        or any(k != company and r == "buyer" for k, r in roles.items())
        or other_buyer
    )


def disagrees(header: dict) -> bool:
    """The PDF's text refuses what the reading proposes: a pro forma or a credit note, or totals that don't include the
    reading's total in its currency (a subtotal, another currency)."""
    printed = header.get("printed") or {}
    totals = [tuple(t) for t in printed.get("totals") or []]
    card, day = printed.get("card"), printed.get("date")
    return (
        bool(printed.get("refused"))
        or bool(totals)
        and (header["total"], header["currency"]) not in totals
        or bool(card)
        and header["card_last4"] not in ("", card)  # the AI read another card than the one printed
        or bool(day)
        and header["issue_date"] != day  # a due date or another date than the printed issue date
        or header["total"] in printed.get("negative", [])  # the total the text prints is a refund's
    )


def bought_by(header: dict, company: str) -> bool:
    """A reliable reading of a purchase of `company`: not billed to another firm or to a buyer that is none of the firms,
    not the firm's own sale, and its text doesn't say that another firm bought it."""
    another = header["buyer"] != company and (header["buyer"] or header["buyer_tax_id"] or header["buyer_name"])
    return reliable(header) and not another and header["seller"] != company and not contradicted(header, company)


def fields(header: dict, company: str, uploaded: str) -> dict | None:
    """The document fields a reading may fill for `company`, or None when it must not fill any."""
    if not bought_by(header, company):
        return None
    day, amount, currency = header["issue_date"], header["total"], _currency(header)
    upload_day = date.fromisoformat(uploaded[:10])
    if not (day and amount and currency) or not upload_day - OLDEST <= date.fromisoformat(day) <= upload_day:
        return None
    return {
        "vendor": " ".join(header["seller_name"].split())[:80] or None,
        "doc_date": day,
        "amount": amount,
        "currency": currency,
        "card_last4": _card(header) or None,
        "card_amount": header.get("card_amount") or None,
    }


def price(header: dict, company: str) -> tuple[str, str, str] | None:
    """The amount, currency and day ("" when its text doesn't print the same one) of a document that came by mail or
    from Drive, whose firm and supplier are known: an invoice's or a receipt's printed total that its text doesn't
    dispute, not the firm's own sale nor bought by another of the installation's firms, nor paid in cash or with
    vouchers: no bank debit is about that one. A doubt about any other field changes nothing here."""
    mine = header["buyer"] in ("", company) and header["seller"] != company and not contradicted(header, company)
    read = header["doc_type"] in KINDS and not {"total", "currency"} & set(header["rejected"]) and not disagrees(header)
    # an invoice often lists every way it may be paid
    off = ("cash", "voucher") if header["doc_type"] == "invoice" else ("cash", "voucher", "mixed")
    read = read and not {header.get("payment"), header.get("payment_said")} & set(off)
    currency = _currency(header)
    day = header["issue_date"] if header["issue_date"] == (header.get("printed") or {}).get("date") else ""
    return (header["total"], currency, day) if mine and read and header["total"] and currency else None


def _card(header: dict) -> str:
    return header["card_last4"] or (header.get("printed") or {}).get("card") or ""


def _currency(header: dict) -> str:
    """The reading's currency. A receipt that prints none is RON (a Romanian bon fiscal is in lei by law and seldom
    prints it) when its seller has a Romanian tax id. Any other document without one stays without: a foreign receipt
    or an invoice may be in any currency, and a photo has no printed total to check a guess against; a person gives
    it (docs.correct)."""
    if header["currency"] or header["doc_type"] != "receipt":
        return header["currency"]
    romanian = re.fullmatch(r"(?:RO)?[0-9]{2,10}", re.sub(r"[\s.-]", "", header["seller_tax_id"].upper()))
    return "RON" if romanian else ""


def apply(L: Ledger, sha: str) -> bool:
    """Fill the document from its stored reading, for the firm that holds it now. Install-wide uploads wait."""
    row = L.db.execute(
        "SELECT d.company, d.doc_date, h.header, u.uploaded_at FROM documents d JOIN receipt_headers h USING(sha) "
        "LEFT JOIN receipt_uploads u USING(sha) WHERE d.sha=? AND h.header IS NOT NULL",
        (sha,),
    ).fetchone()
    if not row or row["company"] == "ALL":
        return False
    if not row["uploaded_at"]:
        paid = price(json.loads(row["header"]), row["company"])
        return bool(paid) and L.fill_amount(sha, row["company"], *paid)
    found = fields(json.loads(row["header"]), row["company"], row["uploaded_at"])
    return bool(found) and (
        L.fill_upload(sha, row["company"], found) or L.split_linked_upload(sha, row["company"], found)
    )


def proposed_buyer(L: Ledger, sha: str) -> str:
    """The firm any stored reading names as buyer, reliable or not; "" for none."""
    row = L.db.execute("SELECT header FROM receipt_headers WHERE sha=? AND header IS NOT NULL", (sha,)).fetchone()
    return json.loads(row["header"]).get("buyer", "") if row else ""


def buyer(L: Ledger, sha: str) -> str | None:
    """The firm a reliable stored reading the AI was confident of names as buyer, by the engine's own CUI or name match;
    None otherwise: a doubtful reading never moves an upload to a firm."""
    row = L.db.execute("SELECT header FROM receipt_headers WHERE sha=? AND header IS NOT NULL", (sha,)).fetchone()
    header = json.loads(row["header"]) if row else {}
    found = header["buyer"] if reliable(header) and header.get("confident") else ""
    return found if found and not contradicted(header, found) else None


def unfilled(L: Ledger, company: str) -> dict[str, dict]:
    """What is known of the firm's uploads that have no amount yet, by sha: the day each was uploaded and what its
    stored reading says it is, for a person to recognise it by; None before it is read. Its card only when it is one of
    the firm's: a phone's own number says nothing (receipt_match.wallet_matches)."""
    out, cards = {}, L.cards_shown(company)
    for row in L.db.execute(
        "SELECT d.sha, u.uploaded_at, h.header FROM documents d JOIN receipt_uploads u USING(sha) "
        "LEFT JOIN receipt_headers h USING(sha) WHERE d.company=? AND d.kind='receipt' AND d.amount IS NULL",
        (company,),
    ):
        x = json.loads(row["header"]) if row["header"] else None
        read = x and {
            "vendor": " ".join(x["seller_name"].split())[:80],
            "date": x["issue_date"] or None,
            "amount": x["total"] or None,
            "currency": _currency(x) or None,
            "payment": x.get("payment") or None,
            "card_amount": x.get("card_amount") or None,
            "voucher_amount": x.get("voucher_said") or None,
            "card": card if (card := _card(x)) in cards else None,
        }
        out[row["sha"]] = {"uploaded": row["uploaded_at"][:10], "read": read}
    return out


def may_pay(upload: dict | None, day: date, paid: Decimal, currency: str, card: str | None) -> bool:
    """An upload with no data of its own (unfilled) may be the bon of a debit of `paid` on `day`: it was uploaded once
    the purchase was made, and nothing read of it says otherwise. That is another day (receipt_match.MATCH_DAYS), currency or
    card of the firm, cash or vouchers, and another amount than the part a card paid, or than the total; a larger total
    paid in several ways may be, at a till and so not after the debit, unless vouchers paid too much of it."""
    near = timedelta(days=receipt_match.MATCH_DAYS)
    if not upload or date.fromisoformat(upload["uploaded"]) < day - near:
        return False
    read = upload["read"]
    if not read:
        return True
    bought = date.fromisoformat(read["date"]) if read["date"] else None
    if (
        (bought and abs(bought - day) > near)
        or read["currency"] not in (None, currency)
        or read["payment"] in ("cash", "voucher")
        or (read["card"] and card and read["card"] != card)
    ):
        return False
    if read["card_amount"]:
        return Decimal(read["card_amount"]) == paid
    if read["payment"] == "mixed":
        rest = Decimal(read["amount"] or 0) - Decimal(read["voucher_amount"] or 0)
        late = bought and bought > day
        return not read["amount"] or (rest >= paid and Decimal(read["amount"]) > paid and not late)
    return not read["amount"] or Decimal(read["amount"]) == paid


def repeats(old: dict, new: dict) -> bool:
    """A second reading replaces the first, whole, only when it says again every fact the first one accepted and fills
    what was refused or missing: never a mix of the two. A party the first one named must be the same again: the same
    firm of ours or none, and the same name, word for word, when no tax id says who it is. Where a tender amount was
    refused, how it was paid was in doubt too: the card's part, which must add up (ai_extract), answers both."""
    tender = {"card_amount", "voucher_amount"} & set(old["rejected"])
    if tender and not (new["card_amount"] and "voucher_said" in old):
        return False
    facts = [k for k in FACTS if old.get(k) and k not in old["rejected"] and not (tender and k == "payment")]
    if any(new[k] != old[k] for k in facts):
        return False
    for party in ("buyer", "seller"):
        name, tax_id = f"{party}_name", f"{party}_tax_id"
        if (old[party] or old[name] or old[tax_id]) and new[party] != old[party]:
            return False
        if old[name] and not old[tax_id] and ai_extract.words(new[name]) != ai_extract.words(old[name]):
            return False
    return True


def unread_reason(L: Ledger) -> str | None:
    """Why uploads still to read wait because of the configuration: "no_ai" without an AI integration,
    "ai_unavailable" when the last tick found this same integration unable to answer (a CLI missing or logged out);
    None when they are read. An upload already read, or out of tries, is not waiting for the configuration (done)."""
    inst = integrations.default(L, "ai")
    if inst is None:
        return "no_ai"
    return "ai_unavailable" if L.get_meta(UNAVAILABLE) == inst.id else None


def done(L: Ledger) -> set[str]:
    """Uploads the tick reads no more: a reading its rules accept is stored, or every try was used."""
    rows = L.db.execute(f"SELECT sha FROM receipt_headers h WHERE NOT {REREAD} OR tries>=?", (TRIES,))
    return {r["sha"] for r in rows}


def _note_ready(L: Ledger, checked: str, ready: bool) -> None:
    """Remember which integration the last check found unable to answer ("" when it answered)."""
    value = "" if ready else checked
    if (L.get_meta(UNAVAILABLE) or "") != value:
        L.set_meta(UNAVAILABLE, value)


def extract_pending(L: Ledger, new: bool = False) -> None:
    """Bounded scheduled work, by one process at a time: another one running now is reading the same uploads, and two
    answers about one file could each be judged without the other (repeats). A process that dies gives the lock up.
    `new`: right after an upload, which waits for the other process, then reads what it left."""
    with (L.path.parent / "receipt-reader.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (0 if new else fcntl.LOCK_NB))
        except BlockingIOError:
            return
        _extract_pending(L, new)


def _extract_pending(L: Ledger, new: bool) -> None:
    """First every stored reading a stopped tick left unapplied (no request), a linked bon's card part too; then, with
    an AI integration, the oldest unread uploads, then the newest other documents without an amount (UNPRICED), BATCH at
    a time; with `new`, only uploads never asked about: an outage never uses up every try at once."""
    for row in L.db.execute(
        "SELECT sha FROM documents d JOIN receipt_headers h USING(sha) WHERE d.company!='ALL' AND (d.amount IS NULL "
        "OR d.card_amount IS NULL AND json_extract(h.header, '$.card_amount')!='' "
        "AND EXISTS (SELECT 1 FROM tx_link_items WHERE item='receipt '||d.sha)) "
        "AND json_extract(h.header, '$.doc_type') IN ('receipt', 'invoice')"
    ).fetchall():
        apply(L, row["sha"])
    inst = integrations.default(L, "ai")
    if inst is None:
        return
    ready = ai_extract.ready(L)
    _note_ready(L, inst.id, ready)
    if not ready:
        return
    rows = L.db.execute(
        "SELECT d.sha, COALESCE(h.tries, 0) AS tries FROM documents d LEFT JOIN receipt_uploads u USING(sha) "
        "LEFT JOIN receipt_headers h USING(sha) WHERE (h.sha IS NULL OR h.tries<? AND NOT ? AND "
        f"(h.header IS NULL OR u.sha IS NOT NULL AND {REREAD})) "
        "AND d.kind='receipt' AND (u.sha IS NOT NULL AND d.source LIKE 'upload:%' AND (d.amount IS NULL OR "
        "d.card_amount IS NULL AND EXISTS (SELECT 1 FROM tx_link_items WHERE item='receipt '||d.sha)) "
        f"OR NOT ? AND {UNPRICED}) ORDER BY u.uploaded_at IS NULL, u.uploaded_at, d.doc_date DESC LIMIT ?",
        (TRIES, new, new, NEW_BATCH if new else BATCH),
    ).fetchall()
    for row in rows:
        sha, tries = row["sha"], row["tries"] + 1
        if not L.claim_reading(sha, row["tries"]):
            continue
        old = L.db.execute("SELECT header FROM receipt_headers WHERE sha=?", (sha,)).fetchone()["header"]
        raw = stored_file(L, sha)
        try:
            header = read(L, raw[1]) if raw else None
        except ai.Unavailable:  # it went unavailable mid-tick: no request was made, so no try is used
            L.release_reading(sha, tries)
            _note_ready(L, inst.id, False)
            return
        # nothing to read (a file gone, a type no reader takes) is no answer either: tried again, then left to a person
        if header and old and not repeats(json.loads(old), header):
            continue
        if header and L.save_receipt_header(sha, json.dumps(header, ensure_ascii=False), tries):
            apply(L, sha)
