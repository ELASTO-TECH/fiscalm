"""e-Factura: synthetic UBL only (fake CUIs and IBANs from synthetic ledger fixtures)."""

import io
import json
import sys
import threading
import zipfile
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import anaf_fake
import pytest
from firms import iban as synthetic_iban
from payment_cases import download_batch
from synthetic_world import ubl_lines, ubl_totals

from fiscalm import companies, history, invoice_lines, links, recon
from fiscalm.api import actions, lists, state as api, tasks
from fiscalm.bank import coverage, statements
from fiscalm.efactura import client as anaf, credits, inbox as efactura
from fiscalm.ledger import Ledger, LinkRefused
from fiscalm.payments import engine as pay
from fiscalm.payments.orders import PaymentFileError

NORD_CUI = "11111111"


SUPPLIER_IBAN = synthetic_iban("RO00INGB0000999900001111")
OTHER_IBAN = synthetic_iban("RO00BTRL0000999900002222")


def ubl(
    number="RMBU 2222602",
    total="250.00",
    due="2026-11-05",
    iban=SUPPLIER_IBAN,
    buyer=NORD_CUI,
    supplier="CENTRUL MEDICAL EXEMPLU SRL",
    supplier_cui="RO99999999",
    root="Invoice",
    currency="RON",
    issue="2026-10-20",
    extra_pm="",
) -> bytes:
    ns = f"urn:oasis:names:specification:ubl:schema:xsd:{root}-2"
    pm = (
        (
            f"<cac:PaymentMeans><cbc:PaymentMeansCode>30</cbc:PaymentMeansCode><cac:PayeeFinancialAccount>"
            f"<cbc:ID>{iban}</cbc:ID></cac:PayeeFinancialAccount></cac:PaymentMeans>"
        )
        if iban
        else ""
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<{root} xmlns="{ns}" xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
 <cbc:ID>{number}</cbc:ID><cbc:IssueDate>{issue}</cbc:IssueDate>{f"<cbc:DueDate>{due}</cbc:DueDate>" if due else ""}
 <cbc:DocumentCurrencyCode>{currency}</cbc:DocumentCurrencyCode>
 <cac:AccountingSupplierParty><cac:Party><cac:PartyTaxScheme><cbc:CompanyID>{supplier_cui}</cbc:CompanyID>
  </cac:PartyTaxScheme><cac:PartyLegalEntity><cbc:RegistrationName>{supplier}</cbc:RegistrationName>
  </cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>
 <cac:AccountingCustomerParty><cac:Party><cac:PartyLegalEntity><cbc:RegistrationName>Atelier Nord SRL
  </cbc:RegistrationName><cbc:CompanyID>{buyer}</cbc:CompanyID></cac:PartyLegalEntity></cac:Party>
 </cac:AccountingCustomerParty>{pm}{extra_pm}
 <cac:LegalMonetaryTotal><cbc:TaxInclusiveAmount currencyID="{currency}">{total}</cbc:TaxInclusiveAmount>
  <cbc:PayableAmount currencyID="{currency}">{total}</cbc:PayableAmount></cac:LegalMonetaryTotal>
</{root}>""".encode()


def anaf_zip(xml: bytes, mid="3001") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{mid}.xml", xml)
        z.writestr(f"semnatura_{mid}.xml", b"<Signature/>")
    return buf.getvalue()


def msg(mid, listed="202610211200"):
    return {"id": mid, "id_solicitare": f"5{mid}", "data_creare": listed, "tip": "FACTURA PRIMITA"}


# ------------------------------------------------------------------ parsing


def test_parse_invoice_fields():
    inv = efactura.parse_ubl(ubl())
    assert (inv.doc_type, inv.number, inv.issue_date, inv.due_date, inv.total, inv.currency) == (
        "invoice",
        "RMBU 2222602",
        "2026-10-20",
        "2026-11-05",
        "250.00",
        "RON",
    )
    assert inv.supplier_cui == "99999999" and inv.buyer_cui == NORD_CUI
    assert inv.supplier_iban == SUPPLIER_IBAN and inv.issues == []


@pytest.mark.parametrize("total", ["1E+99999", "NaN", "Infinity", "9" * 129])
def test_ubl_amount_cannot_expand_without_bound(total):
    with pytest.raises(efactura.UblError):
        efactura.parse_ubl(ubl(total=total))


def test_parse_flags_bad_iban_and_reads_payment_due_date():
    pm = (
        "<cac:PaymentMeans><cbc:PaymentMeansCode>30</cbc:PaymentMeansCode><cbc:PaymentDueDate>2026-12-01"
        "</cbc:PaymentDueDate><cac:PayeeFinancialAccount><cbc:ID>RO00XXXX1</cbc:ID></cac:PayeeFinancialAccount>"
        "</cac:PaymentMeans>"
    )
    inv = efactura.parse_ubl(ubl(due="", iban="", extra_pm=pm))
    assert inv.due_date == "2026-12-01" and inv.ibans == [] and "not a valid IBAN" in inv.issues[0]


def test_parse_messy_payee_accounts_seen_in_real_invoices():
    b = synthetic_iban("RO00BRDE0000999900003333")

    def pm(acct):
        return (
            "<cac:PaymentMeans><cbc:PaymentMeansCode>30</cbc:PaymentMeansCode><cac:PayeeFinancialAccount>"  # noqa: E731
            f"<cbc:ID>{acct}</cbc:ID></cac:PayeeFinancialAccount></cac:PaymentMeans>"
        )

    inv = efactura.parse_ubl(
        ubl(iban="", extra_pm=pm(f"{SUPPLIER_IBAN},{b}") + pm(f"{SUPPLIER_IBAN}LEI") + pm(f"{b}\n "))
    )
    assert inv.ibans == [SUPPLIER_IBAN, b] and inv.issues == []


@pytest.mark.parametrize(
    "evil",
    [
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><Invoice>&e;</Invoice>',
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><Invoice>&b;</Invoice>',
    ],
)
def test_xml_with_dtd_is_refused(evil):
    with pytest.raises(efactura.UblError, match="DTD"):
        efactura.parse_ubl(evil)


def test_non_utf8_and_foreign_roots_refused():
    with pytest.raises(efactura.UblError, match="UTF-8"):
        efactura.parse_ubl('<?xml version="1.0" encoding="UTF-16"?><a/>'.encode("utf-16"))
    with pytest.raises(efactura.UblError, match="not a UBL"):
        efactura.parse_ubl(b"<Order/>")


def test_zip_must_hold_one_invoice_and_no_paths():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../evil.xml", ubl())
        z.writestr("semnatura_1.xml", b"<S/>")
    with pytest.raises(efactura.UblError, match="found 0"):
        efactura.invoice_from_zip(buf.getvalue())
    many = io.BytesIO()
    with zipfile.ZipFile(many, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(3):
            z.writestr(f"{i}.xml", b" " * (9 * 1024 * 1024))  # small compressed, big inflated
    with pytest.raises(efactura.UblError, match="found 3"):
        efactura.invoice_from_zip(many.getvalue())
    bad = bytearray(anaf_zip(ubl()))
    i = bad.index(b"Invoice")
    bad[i : i + 7] = b"Xnvoice"  # stored member corrupted: CRC error on read
    with pytest.raises(efactura.UblError, match="unreadable"):
        efactura.invoice_from_zip(bytes(bad))
    inv, sha = efactura.invoice_from_zip(anaf_zip(ubl()))
    assert inv.number == "RMBU 2222602" and len(sha) == 64


# ------------------------------------------------------------------ sync and ledger


def _connected(**kw):
    L = Ledger()
    try:
        return anaf_fake.connect(L, **kw)
    finally:
        L.close()


def _fake_anaf(monkeypatch, messages, blobs, downloads=None):
    _connected()
    monkeypatch.setattr(anaf, "list_received", lambda cif, s, e, t: messages.get(cif, []))

    def dl(mid, tok):
        if downloads is not None:
            downloads.append(mid)
        return blobs[mid]

    monkeypatch.setattr(anaf, "download", dl)


def test_sync_stores_raw_zip_and_dedupes_on_message_id(ledger, home, sec, monkeypatch):
    downloads = []
    blobs = {
        "3001": anaf_zip(ubl()),
        "3002": anaf_zip(ubl(root="CreditNote", number="CN 1", total="50.00")),
        "3003": anaf_zip(ubl()),
        "3004": b"PK\x03\x04garbage",
    }
    _fake_anaf(monkeypatch, {NORD_CUI: [msg(m) for m in blobs]}, blobs, downloads)
    res = efactura.sync(ledger)
    assert not res["errors"] and len(res["new"]) == 4
    rows = {r["message_id"]: r for r in ledger.efactura_rows()}
    assert rows["3001"]["status"] == "open" and rows["3001"]["supplier_iban"] == SUPPLIER_IBAN
    assert rows["3002"]["status"] == "credit"
    assert rows["3003"]["status"] == "duplicate"  # same invoice re-sent under a new message id
    assert rows["3004"]["parse_error"]
    assert (home / "efactura" / "NORD" / "2026-10" / "3001.zip").read_bytes() == blobs["3001"]
    efactura.sync(ledger)
    assert sorted(downloads) == ["3001", "3002", "3003", "3004"]  # never downloaded twice
    assert [r["message_id"] for r in efactura.unpaid(ledger)] == ["3001"]
    assert [r["message_id"] for r in efactura.unreadable(ledger)] == ["3004"]


def test_sync_is_quiet_before_authorization(ledger, home, sec):
    res = efactura.sync(ledger)
    assert res.get("not_authorized") and not res["errors"] and not ledger.get_meta("efactura_last_error")


def test_accountant_invoices_use_the_supplier_payment_path(ledger, home, sec, monkeypatch):
    blobs = {"3010": anaf_zip(ubl(supplier="ACCOUNTANT SRL", supplier_cui="RO55555555", number="AA 4669"))}
    _fake_anaf(monkeypatch, {NORD_CUI: [msg("3010")]}, blobs)
    efactura.sync(ledger)
    assert ledger.efactura("3010")["status"] == "open"
    assert len(efactura.unpaid(ledger)) == 1


# ------------------------------------------------------------------ matching


def _tx(amount, d, counterparty="", iban="", desc="", currency="RON", orig=None):
    t = statements.Tx(
        date=d,
        title="Plata OP",
        description=desc or f"Plata;{counterparty};{iban};REF: R{amount}",
        direction="debit",
        amount=Decimal(amount),
        currency=currency,
        iban="RO24BTRLRONCRT0000000001",
        counterparty=counterparty,
        counterparty_iban=iban,
        ref=f"R{amount}",
    )
    if orig:
        t.orig_amount, t.orig_currency = Decimal(orig[0]), orig[1]
    return t


def _stored(ledger, monkeypatch, **invoices):
    blobs = {mid: anaf_zip(x) for mid, x in invoices.items()}
    _fake_anaf(monkeypatch, {NORD_CUI: [msg(m) for m in blobs]}, blobs)
    efactura.sync(ledger)


def test_transfer_to_supplier_iban_marks_paid_once(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(), "3002": ubl(number="RMBU 2222603", issue="2026-10-21")})
    st = statements.Statement(
        "NORD",
        None,
        None,
        [
            statements.Account(
                "x",
                "RON",
                [
                    _tx(
                        "250.00",
                        date(2026, 10, 30),
                        "CENTRUL MEDICAL",
                        SUPPLIER_IBAN,
                        desc="plata factura RMBU 2222603",
                    )
                ],
            )
        ],
    )
    assert efactura.match_statement(ledger, st) == ["3002"]  # the transfer names this invoice
    assert efactura.match_statement(ledger, st) == []  # the same debit never pays a second invoice
    assert ledger.efactura("3001")["status"] == "open"


def test_contradictory_iban_never_matches_even_with_a_name_word(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl()})
    t = _tx("250.00", date(2026, 10, 30), "MEDICAL OTHER SRL", OTHER_IBAN, desc="MEDICAL EXEMPLU plata")
    st = _debit_st(t)
    assert efactura.match_statement(ledger, st) == []
    exact = _tx("250.00", date(2026, 10, 30), "S.C. CENTRUL MEDICAL EXEMPLU S.R.L.", OTHER_IBAN, desc="plata")
    st.accounts[0].txs.append(exact)  # another account, but the transfer names exactly this firm
    assert efactura.match_statement(ledger, st) == ["3001"]


def test_ambiguous_or_named_elsewhere_debits_settle_nothing(ledger, home, sec, monkeypatch):
    _stored(
        ledger,
        monkeypatch,
        **{
            "3001": ubl(),
            "3002": ubl(number="RMBU 2222603", issue="2026-10-21"),
            "3003": ubl(number="RMBU 2222604", issue="2026-10-22"),
        },
    )
    ledger.mark_efactura_paid("3003", "Owner", None)
    plain = _tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata servicii")
    closed = _tx("250.00", date(2026, 10, 31), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata RMBU 2222604")
    st = _debit_st(plain, closed)
    assert efactura.match_statement(ledger, st) == []  # two open invoices fit; the other names a paid one
    assert {r["status"] for r in efactura.unpaid(ledger)} == {"open"} and len(efactura.unpaid(ledger)) == 2


def _debit_st(*txs):
    return statements.Statement("NORD", None, None, [statements.Account("x", "RON", list(txs))])


@pytest.mark.parametrize(
    "method, covered, days, asked",
    [
        ("card", True, 8, True),  # said the firm's card; the bank's whole record shows no such debit
        ("bank", True, 8, True),
        ("cash", True, 8, False),  # no debit is expected
        ("own", True, 8, False),
        ("card", False, 8, False),  # a statement of those days is still to come
        ("card", True, 3, False),  # the debit may still be booked
    ],
)
def test_a_mark_that_says_the_firms_account_or_card_is_asked_about_once_the_bank_record_shows_no_debit(
    ledger, home, sec, monkeypatch, method, covered, days, asked
):
    _stored(ledger, monkeypatch, **{"3001": ubl()})  # issued 2026-10-20
    assert ledger.mark_efactura_paid(
        "3001", "user: already paid (page)", how=(method, "Ana" if method == "own" else "")
    )
    when, asked_for = datetime.now() + timedelta(days=days), []
    monkeypatch.setattr(
        coverage,
        "covered",
        lambda L, co, iban, first, last, trusted_only: asked_for.append((first, last, trusted_only)) or covered,
    )
    state = api.state(ledger, "NORD", when)
    (row,) = [r for r in state["invoices"] if r["id"] == "3001"]
    assert row["unproved"] is asked and row["status"] == "marked"  # asked about, never changed
    assert ("NORDunp3001" in [key for key, _, _ in tasks.references(state)]) is asked
    # from the first day a debit may fit the invoice (five days before it) to a week past the mark
    window = (date(2026, 10, 15), date.today() + timedelta(days=7), True)  # only a record its balances prove
    assert not asked or set(asked_for) == {window}
    rows = efactura.awaiting(ledger, "NORD")
    assert not efactura.unproved(rows, lambda *a: True, lambda: {"3001"}, when.date())  # a debit to clarify names it
    ledger.record_statement(_debit_st(_tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="x")))
    assert not [r for r in api.state(ledger, "NORD", when)["invoices"] if r["unproved"]]  # its debit is on record
    ledger.db.execute("UPDATE efactura SET issue_date='2099-01-01' WHERE message_id='3001'")  # dated after the mark
    assert not efactura.unproved(efactura.awaiting(ledger, "NORD"), lambda *a: True, set, when.date())
    ledger.db.execute("UPDATE efactura SET issue_date='2026-10-20' WHERE message_id='3001'")
    ledger.db.commit()
    paid = _tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata")
    assert efactura.match_statement(ledger, _debit_st(paid)) == ["3001"]  # its debit arrives: nothing left to ask
    assert not efactura.unproved(efactura.awaiting(ledger, "NORD"), lambda *a: True, set, when.date())


def test_user_mark_waits_until_a_matching_debit_confirms_it(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl()})
    assert ledger.mark_efactura_paid("3001", "user: already paid (page)")
    assert [r["message_id"] for r in efactura.awaiting(ledger)] == ["3001"]
    other = _tx("249.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata")  # another amount
    assert efactura.match_statement(ledger, _debit_st(other)) == []
    assert efactura.awaiting(ledger) and ledger.efactura("3001")["paid_tx"] is None
    t = _tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata")
    assert efactura.match_statement(ledger, _debit_st(t)) == ["3001"]
    r = ledger.efactura("3001")
    assert (
        r["status"] == "paid"
        and r["paid_tx"]
        and r["paid_note"].startswith("statement ")
        and not efactura.awaiting(ledger)
    )
    assert efactura.reopen(ledger, "3001") is None  # proved by the statement: no undo


def test_user_mark_never_takes_the_debit_of_an_open_invoice(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(), "3002": ubl(number="RMBU 2222603", issue="2026-10-21")})
    ledger.mark_efactura_paid("3001", "user: already paid (page)")
    plain = _tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata servicii")
    assert efactura.match_statement(ledger, _debit_st(plain)) == []  # fits both: settles neither
    assert ledger.efactura("3002")["status"] == "open" and efactura.awaiting(ledger)
    named = _tx("250.00", date(2026, 10, 31), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata RMBU 2222603")
    assert efactura.match_statement(ledger, _debit_st(named)) == ["3002"]  # the one it names
    assert [r["message_id"] for r in efactura.awaiting(ledger)] == ["3001"]
    # with 3002 paid by its named debit, the plain one fits the user's mark alone: it confirms it
    assert efactura.match_statement(ledger, _debit_st(plain, named)) == ["3001"]


def test_a_mail_proof_is_confirmed_by_its_later_debit_once(ledger, home, sec, monkeypatch):
    import threading

    from fiscalm.ledger import Ledger

    _stored(ledger, monkeypatch, **{"3001": ubl(), "3002": ubl(number="RMBU 2222603", issue="2026-10-21")})
    efactura.judged(ledger, "3001", ["imap:proof"])
    assert efactura.confirm_by_mail(ledger, "3001", "imap:proof", "mail: plata confirmata")
    plain = _tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata servicii")
    assert efactura.match_statement(ledger, _debit_st(plain)) == []  # fits the proved one and the open one
    assert ledger.efactura("3001")["paid_tx"] == "ef-proof:imap:proof" and ledger.ambiguous("NORD")
    assert ledger.mark_efactura_skipped("3002", "nu e de plata")
    assert not ledger.mark_efactura_paid("3001", "statement", "0" * 20)  # a debit on no record never replaces a mail
    credit, other = (_tx("250.00", date(2026, 10, d), "X", SUPPLIER_IBAN, desc="d") for d in (28, 29))
    credit.direction = "credit"  # this firm's credit, another firm's debit: neither pays this invoice
    ledger.record_statement(_debit_st(credit))
    ledger.record_statement(statements.Statement("STUDIO9", None, None, [statements.Account("x", "RON", [other])]))
    for t in (credit, other):
        assert not ledger.mark_efactura_paid("3001", "statement", statements.tx_key(t))
    twins = [plain, _tx("250.00", date(2026, 10, 31), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata 2")]
    ledger.record_statement(_debit_st(*twins))
    gate, won = threading.Barrier(2), []

    def caller(t):  # two connections, each sure its debit is the invoice's
        L = Ledger()
        gate.wait()
        won.append(L.mark_efactura_paid("3001", f"statement {t.date}", statements.tx_key(t), to_iban=SUPPLIER_IBAN))
        L.close()

    threads = [threading.Thread(target=caller, args=(t,)) for t in twins]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(won) == [False, True]
    paid_tx = ledger.efactura("3001")["paid_tx"]
    assert paid_tx in {statements.tx_key(t) for t in twins}
    assert {"ef-proof:imap:proof", paid_tx} <= ledger.used_txs()  # the mail still proves nothing else
    assert ledger.paid_proofs("NORD")["efactura 3001"] == paid_tx
    assert efactura.match_statement(ledger, _debit_st(*twins)) == [] and ledger.efactura("3001")["paid_tx"] == paid_tx
    assert not efactura.confirm_by_mail(ledger, "3002", "imap:proof", "mail: plata confirmata")


def test_a_reopen_during_matching_never_hides_a_rival(ledger, home, sec, monkeypatch):
    """The matcher read open invoices, another connection reopened marked B, then the matcher read marked ones: B was in
    neither and the debit settled mail-proved A alone. It reads every candidate under the write lock now."""
    import threading

    from fiscalm.ledger import Ledger

    _stored(ledger, monkeypatch, **{"3001": ubl(), "3002": ubl(number="RMBU 2222603", issue="2026-10-21")})
    efactura.judged(ledger, "3001", ["imap:proof"])
    assert efactura.confirm_by_mail(ledger, "3001", "imap:proof", "mail: plata confirmata")
    assert ledger.mark_efactura_paid("3002", "user: already paid (page)")

    def reopen():
        L = Ledger()
        efactura.reopen(L, "3002")
        L.close()

    other = threading.Thread(target=reopen)
    marked = efactura._marked

    def reopen_then_read(L, company=None, **kw):  # between rivals' read of the open rows and of the marked ones
        if sys._getframe(1).f_code.co_name == "_open_invoices" and not other.ident:
            other.start()
            other.join(timeout=1)  # blocked by the matcher's lock: it stops waiting and the matcher goes on
        return marked(L, company, **kw)

    monkeypatch.setattr(efactura, "_marked", reopen_then_read)
    t = _tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata servicii")
    assert efactura.match_statement(ledger, _debit_st(t)) == []
    other.join()
    assert ledger.efactura("3002")["status"] == "open" and statements.tx_key(t) not in ledger.used_txs()


@pytest.mark.parametrize("case", ["credited", "withdrawn", "unreadable twin", "payment paid by a debit"])
def test_a_mail_proved_invoice_takes_its_debit_like_an_open_one(ledger, home, sec, monkeypatch, case):
    credit = ubl(number="COR 2", total="-50.00").replace(
        b"<cbc:DocumentCurrencyCode>",
        b"<cbc:Note>Storno factura seria TEST nr. 0001 din data 20/10/2026</cbc:Note><cbc:DocumentCurrencyCode>",
    )
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1"), **({"3002": credit} if case == "credited" else {})})
    if case in ("withdrawn", "payment paid by a debit"):  # its payment-file row stays, skipped
        item_id = efactura.approve(ledger, "3001", origin="person")["item_id"]
        assert efactura.withdraw(ledger, "3001", "user: already paid (page)") is None
    if case == "unreadable twin":  # a mail proved an invoice fiscalm can't read: no amount, never a rival
        ledger.db.execute(
            "INSERT INTO efactura(message_id,company,raw_path,status,created_at,parse_error,paid_tx) "
            "VALUES('3009','NORD','x.zip','paid','2026-10-20','synthetic','ef-proof:imap:other')"
        )
        ledger.db.execute("INSERT INTO settled_tx VALUES('ef-proof:imap:other','efactura 3009','2026-10-21')")
        ledger.db.commit()
        efactura.judged(ledger, "3009", ["imap:other"])  # a proof as valid as any: only unreadable
    proved = "3001"
    if case == "credited":  # 3001's rest (200, netted once) is a rival of a mail-proved 200 invoice, marked or not
        _stored(ledger, monkeypatch, **{"3003": ubl(number="TEST 3", total="200.00")})
        proved = "3003"
    efactura.judged(ledger, proved, ["imap:proof"])
    assert efactura.confirm_by_mail(ledger, proved, "imap:proof", "mail: plata confirmata")
    if case == "credited":
        t = _tx("200.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata servicii")
        assert efactura.rivals(ledger, "NORD")(t) == {("partial", "3001"), ("efactura", "3003")}
        assert ledger.mark_efactura_paid("3001", "user: platita")
        assert efactura.rivals(ledger, "NORD")(t) == {("partial", "3001"), ("efactura", "3003")}
        assert efactura.match_statement(ledger, _debit_st(t)) == [] and statements.tx_key(t) not in ledger.used_txs()
        return
    t = _tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata servicii")
    if case == "payment paid by a debit":  # a debit proved its payment row meanwhile: no second debit for the invoice
        first = _tx("250.00", date(2026, 10, 29), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata 1")
        ledger.record_statement(_debit_st(first))
        assert ledger.mark_paid(item_id, "statement", statements.tx_key(first))
        assert efactura.match_statement(ledger, _debit_st(t)) == [] and statements.tx_key(t) not in ledger.used_txs()
        return
    assert efactura.match_statement(ledger, _debit_st(t)) == ["3001"]
    assert ledger.efactura("3001")["paid_tx"] == statements.tx_key(t)


def test_withdrawn_invoice_is_confirmed_by_its_debit(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl()})
    item_id = efactura.approve(ledger, "3001", origin="person")["item_id"]
    assert efactura.withdraw(ledger, "3001", "user: already paid (page)") is None
    assert ledger.payment(item_id)["status"] == "skipped" and efactura.awaiting(ledger)
    t = _tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata")
    assert efactura.match_statement(ledger, _debit_st(t)) == ["3001"] and not efactura.awaiting(ledger)


def test_debit_fitting_a_user_mark_and_an_approved_invoice_settles_neither(ledger, home, sec, monkeypatch):
    # The invoice matcher once deferred to the payments path, which then paid the approved one

    _stored(ledger, monkeypatch, **{"2999": ubl(number="RMBU 0", issue="2026-09-01")})
    assert ledger.mark_efactura_paid(
        "2999", "statement: supplier account", "supplier-account-proof", to_iban=SUPPLIER_IBAN
    )
    _stored(ledger, monkeypatch, **{"3001": ubl(), "3002": ubl(number="RMBU 2222603", issue="2026-10-21")})
    ledger.mark_efactura_paid("3001", "user: already paid (page)")
    item_id = efactura.approve(ledger, "3002", origin="person")["item_id"]
    st = _debit_st(_tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata servicii"))
    for _ in range(2):  # every sync matches the statement again, in this order
        assert recon.auto_mark_paid(ledger, st) == [] and efactura.match_statement(ledger, st) == []
    assert ledger.payment(item_id)["status"] == "pending" and efactura.awaiting(ledger)
    st.accounts[0].txs.append(
        _tx("250.00", date(2026, 10, 31), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata RMBU 2222603")
    )
    assert recon.auto_mark_paid(ledger, st) == [item_id]  # the named one pays its invoice
    # the plain one stays unproved: a debit to an approved invoice's IBAN and amount is the payments path's
    assert efactura.match_statement(ledger, st) == [] and efactura.awaiting(ledger)


def test_withdrawn_mark_and_an_open_twin_share_no_debit_and_replays_settle_nothing(ledger, home, sec, monkeypatch):

    _stored(ledger, monkeypatch, **{"3001": ubl(), "3002": ubl(number="RMBU 2222603", issue="2026-10-21")})
    efactura.approve(ledger, "3001", origin="person")
    assert efactura.withdraw(ledger, "3001", "user: already paid (page)") is None
    plain = _tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata servicii")
    st = _debit_st(plain)
    assert recon.auto_mark_paid(ledger, st) == [] and efactura.match_statement(ledger, st) == []
    assert ledger.efactura("3002")["status"] == "open" and efactura.awaiting(ledger)
    st.accounts[0].txs.append(
        _tx("250.00", date(2026, 10, 31), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata RMBU 2222602")
    )
    assert efactura.match_statement(ledger, st) == [
        "3001",
        "3002",
    ]  # named confirms the mark, the plain one fits 3002 alone
    for _ in range(2):
        assert recon.auto_mark_paid(ledger, st) == [] and efactura.match_statement(ledger, st) == []
    assert len(ledger.used_txs()) == 2


def test_one_debit_settles_one_thing_even_when_the_key_is_reused(ledger, home, sec, monkeypatch):
    # A reserved tx key once still updated another row; INSERT OR IGNORE kept only the first
    from fiscalm.ledger import Ledger

    _stored(ledger, monkeypatch, **{"2999": ubl(number="RMBU 0", issue="2026-09-01")})
    assert ledger.mark_efactura_paid(
        "2999", "statement: supplier account", "supplier-account-proof", to_iban=SUPPLIER_IBAN
    )
    _stored(
        ledger,
        monkeypatch,
        **{
            "3001": ubl(),
            "3002": ubl(number="RMBU 2222603", issue="2026-10-21"),
            "3003": ubl(number="RMBU 2222604", issue="2026-10-22"),
        },
    )
    item_id = efactura.approve(ledger, "3003", origin="person")["item_id"]
    assert ledger.mark_efactura_paid("3001", "statement x", "k1")
    assert not ledger.mark_efactura_paid("3002", "statement x", "k1") and ledger.efactura("3002")["status"] == "open"
    assert not ledger.mark_paid(item_id, "statement x", "k1") and ledger.payment(item_id)["status"] == "pending"
    assert ledger.mark_paid(item_id, "statement y", "k2")
    assert not ledger.mark_efactura_paid("3002", "statement y", "k2") and ledger.efactura("3002")["status"] == "open"
    assert not ledger.mark_efactura_paid("3001", "statement z", "k3")  # already paid: k3 stays free
    assert "k3" not in ledger.used_txs() and ledger.mark_efactura_paid("3002", "statement z", "k3")
    # two callers with their own connection, both sure the key is still free
    _stored(ledger, monkeypatch, **{"3004": ubl(number="RMBU 2222605"), "3005": ubl(number="RMBU 2222606")})
    gate, won = threading.Barrier(2), []

    def caller(mid):
        L = Ledger()
        gate.wait()
        won.append(L.mark_efactura_paid(mid, "statement w", "k4"))
        L.close()

    threads = [threading.Thread(target=caller, args=(m,)) for m in ("3004", "3005")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(won) == [False, True]
    assert sorted(ledger.efactura(m)["status"] for m in ("3004", "3005")) == ["open", "paid"]


def test_cli_mark_paid_without_a_mail_waits_for_confirmation(ledger, home, sec, monkeypatch):
    from fiscalm import cli

    _stored(ledger, monkeypatch, **{"3001": ubl()})
    assert cli.main(["efactura", "mark-paid", "3001", "--note", "platit din aplicatie"]) == 0
    assert ledger.efactura("3001")["paid_note"] == "user: platit din aplicatie" and efactura.awaiting(ledger)


def test_debit_of_an_approved_invoice_is_left_to_the_payments_path(ledger, home, sec, monkeypatch):

    _stored(ledger, monkeypatch, **{"3001": ubl(), "3002": ubl(number="RMBU 2222603", issue="2026-10-21")})
    item_id = efactura.approve(ledger, "3001", origin="person")["item_id"]
    t = _tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata RMBU 2222602")
    st = _debit_st(t)
    for _ in range(2):  # the statement is matched again on every sync
        assert recon.auto_mark_paid(ledger, st) in ([item_id], [])
        assert efactura.match_statement(ledger, st) == []
    assert ledger.payment(item_id)["status"] == "paid" and ledger.efactura("3002")["status"] == "open"


def test_debit_that_paid_an_invoice_never_pays_an_approved_one(ledger, home, sec, monkeypatch):

    _stored(ledger, monkeypatch, **{"3001": ubl(), "3002": ubl(number="RMBU 2222603", issue="2026-10-21")})
    t = _tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata RMBU 2222602")
    st = _debit_st(t)
    assert efactura.match_statement(ledger, st) == ["3001"]
    item_id = efactura.approve(ledger, "3002", origin="person")["item_id"]
    assert recon.auto_mark_paid(ledger, st) == [] and ledger.payment(item_id)["status"] == "pending"


def test_two_approved_twins_are_not_paid_by_one_debit_even_on_reprocessing(ledger, home, sec, monkeypatch):

    _stored(ledger, monkeypatch, **{"2999": ubl(number="RMBU 0", issue="2026-09-01")})
    assert ledger.mark_efactura_paid(
        "2999", "statement: supplier account", "supplier-account-proof", to_iban=SUPPLIER_IBAN
    )
    _stored(ledger, monkeypatch, **{"3001": ubl(), "3002": ubl(number="RMBU 2222603", issue="2026-10-21")})
    ids = [efactura.approve(ledger, m, origin="person")["item_id"] for m in ("3001", "3002")]
    t = _tx("250.00", date(2026, 10, 30), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata servicii")
    st = _debit_st(t)
    assert recon.auto_mark_paid(ledger, st) == [] and recon.auto_mark_paid(ledger, st) == []  # ambiguous
    named = _tx("250.00", date(2026, 10, 31), "CENTRUL MEDICAL", SUPPLIER_IBAN, desc="plata RMBU 2222603")
    st.accounts[0].txs.append(named)
    # The named debit pays its invoice; then the plain one fits a single invoice and pays it.
    assert sorted(recon.auto_mark_paid(ledger, st)) == sorted(ids)
    assert recon.auto_mark_paid(ledger, st) == []
    assert ledger.payment(ids[1])["paid_note"].startswith("statement 2026-10-31")


D = date(2026, 10, 20)  # the invoices' date


@pytest.mark.parametrize(
    "totals, day, desc, settled, waits",
    [
        (["56.27"], D, "Plata la POS EPOS MID 600000000001RON SHOPX7K2", True, False),
        (["11.22"], date(2026, 11, 4), "Plata clienti speciali CONTRACT VDF123456", True, False),
        (["99.90"], date(2026, 10, 16), "Plata la POS non-BT CENTRUL MEDICAL LODZ", True, False),  # name, before
        (["11.22", "11.22"], D, "Plata clienti speciali CONTRACT VDF123456", False, True),
        (["11.22", "11.22"], D, "Plata clienti speciali CONTRACT VDF100", True, False),  # names its invoice
        (["11.22", "11.22"], D, "Plata la POS TID:100 MID 200 REF: 100 SHOPX7K2", False, True),  # the bank's fields
        (["11.22", "11.22"], D, "Plata la POS TID : 100 MAGAZIN", False, True),
        (["56.27"], date(2026, 10, 14), "Plata la POS EPOS SHOPX7K2", False, False),  # long before the invoice
        (["17.42"], D, "Retragere numerar ATM BT CLUJ", False, False),  # cash, not a payment
        (["11.22"], D, "Plata BUGETUL DE STAT", False, False),  # a tax: never
    ],
)
def test_a_debit_without_an_iban_settles_the_one_invoice_of_its_exact_amount(
    ledger, home, sec, monkeypatch, totals, day, desc, settled, waits
):
    _stored(ledger, monkeypatch, **{f"300{i}": ubl(total=x, number=f"X{i}00") for i, x in enumerate(totals, 1)})
    t = _tx(totals[0], day, desc=desc)
    assert efactura.match_statement(ledger, _debit_st(t)) == (["3001"] if settled else [])
    assert [(a["tx_key"], len(json.loads(a["candidates"]))) for a in ledger.ambiguous("NORD")] == (
        [(efactura.tx_key(t), 2)] if waits else []
    )


@pytest.mark.parametrize(
    "numbers, paid, desc, settled, waits",
    [
        ({"3001": "12345", "3002": "67890"}, [], "Order 9123456", [], True),  # part of a longer code: names nothing
        ({"3001": "X12345678", "3002": "X87654321"}, [], "POS TID: 1 GAMMA ROM 12345678 valoare", [], True),  # card
        ({"3001": "BILL-12", "3002": "N55555"}, ["3001"], "Plata factura BILL-12", [], False),  # names a paid one
        ({"3001": "INV-2026-0042", "3002": "ALT-2026-0042"}, ["3001"], "Plata factura INV-2026-0042", [], False),
        ({"3001": "INV-2026-0042", "3002": "ALT-2026-0042"}, [], "Plata factura ALT 2026 0042", ["3002"], False),
    ],
)
def test_a_debit_settles_only_the_invoice_its_whole_reference_names(
    ledger, home, sec, monkeypatch, numbers, paid, desc, settled, waits
):
    _stored(ledger, monkeypatch, **{m: ubl(total="11.22", number=n) for m, n in numbers.items()})
    for m in paid:
        ledger.db.execute("UPDATE efactura SET status='paid' WHERE message_id=?", (m,))
    ledger.db.commit()
    t = _tx("11.22", D, desc=desc)
    assert efactura.match_statement(ledger, _debit_st(t)) == settled
    assert len(ledger.ambiguous("NORD")) == int(waits)


def test_a_pick_between_invoices_of_the_same_amount_teaches_no_name(ledger, home, sec, monkeypatch):
    # Even the supplier names, invoice numbers and dates coincide. Two distinct firms issued these invoices.
    firms = {"3001": "9000004", "3002": "9000012"}
    _stored(ledger, monkeypatch, **{mid: ubl(total="11.22", supplier_cui=f"RO{cui}") for mid, cui in firms.items()})
    card = _tx("11.22", D, "PAYPROC*XYZ", desc="Plata la POS PAYPROC*XYZ")  # a processor, not the supplier
    assert efactura.match_statement(ledger, _debit_st(card)) == []
    [shown] = api.ambiguous(ledger, "NORD")
    assert {c["id"]: c["supplier_cui"] for c in shown["candidates"]} == firms
    assert efactura.resolve_debit(ledger, "NORD", efactura.tx_key(card), "3001") == ("efactura", "3001")
    assert ledger.memories("NORD") == []


def test_a_cash_withdrawal_by_its_bank_code_settles_nothing(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(total="17.42")})
    t = _tx("17.42", D)
    t.category = statements.iso_category("PMNT", "CWDL")
    assert efactura.match_statement(ledger, _debit_st(t)) == [] and not ledger.ambiguous("NORD")


@pytest.mark.parametrize("desc", ["Plata BUGETUL DE STAT", "AVANS TREZORERIE"])
def test_a_tax_or_an_advance_is_never_a_suppliers_payment_even_by_choice(ledger, home, sec, monkeypatch, desc):
    _stored(ledger, monkeypatch, **{"3001": ubl(total="17.42"), "3002": ubl(total="17.42", number="X2")})
    t = _tx("17.42", D, desc=desc)
    assert efactura.match_statement(ledger, _debit_st(t)) == [] and not ledger.ambiguous("NORD")
    ledger.set_ambiguous(efactura.tx_key(t), "NORD", t.to_dict(), [["efactura", "3001"], ["efactura", "3002"]])
    with pytest.raises(efactura.ResolveError):
        efactura.resolve_debit(ledger, "NORD", efactura.tx_key(t), "3001")


def test_a_payment_row_of_the_same_amount_keeps_a_debit_without_an_iban_from_settling(ledger, home, sec, monkeypatch):
    eur = ubl(number="E1", currency="EUR")
    _stored(ledger, monkeypatch, **{"3001": ubl(), "3002": ubl(number="RMBU 2222603"), "3003": eur})
    item_id = efactura.approve(ledger, "3001", origin="person")["item_id"]
    t = _tx("250.00", date(2026, 10, 30), desc="Plata clienti speciali CONTRACT VDF123456")
    euros = _tx("250.00", date(2026, 10, 30), desc="Plata clienti speciali CONTRACT VDF7", currency="EUR")
    assert efactura.match_statement(ledger, _debit_st(t, euros)) == ["3003"]  # a payment file pays lei only
    assert recon.auto_mark_paid(ledger, _debit_st(t)) == []
    assert ledger.payment(item_id)["status"] == "pending" and len(ledger.ambiguous("NORD")) == 1


def test_the_users_pick_remembers_the_debits_name_for_the_supplier(ledger, home, sec, monkeypatch):
    _stored(
        ledger,
        monkeypatch,
        **{
            "3001": ubl(supplier="ZEP ELECTRONIC COMPONENTS SRL", total="99.90"),
            "3002": ubl(supplier="ZEP ELECTRONIC COMPONENTS SRL", total="99.90", number="Z2"),
        },
    )
    card = _tx("99.90", date(2026, 10, 18), "ZEP ELECTRONIC LODZ", desc="Plata la POS non-BT ZEP ELECTRONIC LODZ")
    assert efactura.match_statement(ledger, _debit_st(card)) == []  # two invoices fit: the user picks
    (home / "state").mkdir(exist_ok=True)
    (home / "state" / "LIVE").touch()
    assert efactura.resolve_debit(ledger, "NORD", efactura.tx_key(card), "3001") == ("efactura", "3001")
    assert [m["key_kind"] for m in ledger.memories("NORD")] == ["name"]  # the answer is remembered
    abroad = _tx("12.00", date(2026, 10, 25), counterparty="ZEP ELECTRONIC LODZ", desc="Plata la POS non-BT ZEP")
    recon.classify(ledger, "NORD", [abroad])
    assert abroad.category == statements.DOMESTIC  # Factura vine prin e-Factura: no receipt is asked for


def test_only_a_card_debit_near_a_bon_paid_invoice_is_its_card_payment(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(supplier="ALPHA ELECTRONIC SRL", total="99.90")})
    ledger.db.execute("UPDATE efactura SET status='paid', paid_tx='bon:sha-bon' WHERE message_id='3001'")
    ledger.db.commit()
    far = _tx("99.90", date(2026, 11, 20), desc="Plata la POS BETA")  # the bon may have been paid in cash
    direct = _tx("99.90", date(2026, 10, 20), desc="Plata clienti speciali VDF5")  # a direct debit, not a card
    near = _tx("99.90", date(2026, 10, 21), desc="Plata la POS BETA")
    efactura.match_statement(ledger, _debit_st(far, direct, near))
    assert [efactura.tx_key(t) in ledger.used_txs() for t in (far, direct, near)] == [False, False, True]


@pytest.mark.parametrize(
    "invoices,debit,offered",
    [
        ({"3001": "11.22"}, _tx("11.22", date(2026, 10, 21), "ALT SRL", OTHER_IBAN, desc="Plata VDF123"), ["3001"]),
        (
            {"3001": "11.22", "3002": "11.22"},
            _tx("11.22", date(2026, 10, 21), "ALT SRL", OTHER_IBAN, desc="Plata VDF123"),
            ["3001", "3002"],
        ),
        ({"3001": "11.22"}, _tx("11.22", date(2026, 12, 20), "ALT SRL", OTHER_IBAN, desc="Plata VDF123"), []),
    ],
)
def test_a_transfer_to_an_account_no_invoice_lists_waits_for_a_person(
    ledger, home, sec, monkeypatch, invoices, debit, offered
):
    """A transfer to another account fits no invoice: the invoices of exactly its amount, up to AMOUNT_DAYS before it,
    are offered as a Plată de lămurit, and the person's pick settles the one chosen."""
    _stored(ledger, monkeypatch, **{m: ubl(total=v, number=f"N{m}", issue="2026-10-20") for m, v in invoices.items()})
    assert efactura.match_statement(ledger, _debit_st(debit)) == [] and debit_key(debit) not in ledger.used_txs()
    recorded = ledger.ambiguous("NORD")
    assert [sorted(c[1] for c in json.loads(a["candidates"])) for a in recorded] == ([offered] if offered else [])
    if offered:
        assert efactura.resolve_debit(ledger, "NORD", debit_key(debit), offered[0]) == ("efactura", offered[0])
        assert ledger.efactura(offered[0])["paid_tx"] == debit_key(debit) and not ledger.ambiguous("NORD")


debit_key = efactura.tx_key


@pytest.mark.parametrize(
    "number, written, payee, marked, settled",
    [
        ("TRX700100200", "TRX700100200", "CENTRUL", False, True),  # its whole number and a word of its name
        ("TRX700100200", "TRX700100200", "CENTRUL", True, True),  # a person's mark takes the debit as its proof
        ("TRX700100200", "TRX-700100200", "CENTRUL", False, True),
        ("TRX700100200", "9TRX700100200", "CENTRUL", False, False),  # part of a longer code: a person confirms
        ("TRX700100200", "TRX700100201", "CENTRUL", False, False),  # another number
        ("TRX700100200", "TRX700100200", "ALT SRL", False, False),  # the number alone, paid to someone else
        ("TRX700100200", "TRX700100200", "CENTRUL ALTCEVA SRL", False, False),  # another firm sharing a word
        ("TRX700100200", "TRX700100200", "MEDICAL", False, False),  # a word of the name, not its beginning
        ("20261021", "Contract din 2026-10-21", "CENTRUL", False, False),  # a date that reads as a number
        ("20261021", "20261021", "CENTRUL", False, False),  # digits alone never name it for an unlisted account
    ],
)
def test_a_transfer_naming_its_invoice_whole_settles_it_whatever_account_it_went_to(
    ledger, home, sec, monkeypatch, number, written, payee, marked, settled
):
    """The bank shortens the payee's name and a supplier may collect through an account its invoice doesn't list: a
    word of its name, the invoice's whole number and exact amount on the transfer are its proof. Its twin by amount
    stays open."""
    numbers = {"3001": number, "3002": "TRX700100299"}
    invoices = {m: ubl(total="75.81", number=n, issue="2026-10-20", iban="") for m, n in numbers.items()}
    _stored(ledger, monkeypatch, **invoices)
    if marked:
        assert ledger.mark_efactura_paid("3001", "user: already paid (page)")
    text = (
        f"Plata clienti speciali - canal electronic 100200300;{written};001;{payee};{OTHER_IBAN};BTRLRO22; REF: M26E1"
    )
    debit = _tx("75.81", date(2026, 10, 25), payee, OTHER_IBAN, desc=text)
    assert efactura.match_statement(ledger, _debit_st(debit)) == (["3001"] if settled else [])
    assert (ledger.efactura("3001")["paid_tx"] == debit_key(debit)) is settled
    assert ledger.efactura("3002")["status"] == "open" and bool(ledger.ambiguous("NORD")) is not settled
    assert not ledger.db.execute("SELECT 1 FROM supplier_ibans WHERE iban=?", (OTHER_IBAN,)).fetchone()  # teaches none


def test_an_amount_alone_never_overrides_a_named_invoice_nor_teaches_a_name(ledger, home, sec, monkeypatch):
    """Review: a debit naming another (paid) invoice, or moving money between the firm's own accounts, settles and is
    offered nothing; a pick made on the amount alone remembers no name or account for the supplier; bank text shown
    masked."""
    numbers = {"3001": "N3001", "3002": "N3002", "3003": "INV-2026-0042", "3004": "123-456"}
    _stored(ledger, monkeypatch, **{m: ubl(total="11.22", number=n, issue="2026-10-20") for m, n in numbers.items()})
    ledger.db.execute("UPDATE efactura SET status='paid' WHERE message_id IN ('3002', '3003', '3004')")
    ledger.db.commit()
    named = _tx("11.22", date(2026, 10, 21), desc="Plata factura N3002 VDF123")
    dashed = _tx("11.22", date(2026, 10, 21), desc="Plata factura INV-2026-0042")
    digits = _tx("11.22", date(2026, 10, 21), desc="Plata factura 123-456")
    # between the firm's own accounts, naming an open invoice whole and the supplier: still nobody's payment
    own = _tx("11.22", date(2026, 10, 21), "CENTRUL", companies.get("NORD").ibans["EUR"], desc="Transfer intern N3001")
    paid = "Plata PAYPROC*XYZ RO49AAAA1B31007593840000"
    other = _tx("11.22", date(2026, 10, 22), "PAYPROC*XYZ", OTHER_IBAN, desc=paid)
    assert efactura.match_statement(ledger, _debit_st(named, dashed, digits, own, other)) == []
    assert [a["tx_key"] for a in ledger.ambiguous("NORD")] == [debit_key(other)]
    (shown,) = api.ambiguous(ledger, "NORD")
    assert "RO49AAAA1B31007593840000" not in shown["description"]
    assert efactura.resolve_debit(ledger, "NORD", debit_key(other), "3001") == ("efactura", "3001")
    assert ledger.memories("NORD") == []
    # a date in a debit's text is never read as an invoice number (the matchers' rule is digits as written)
    assert efactura._named({"20261021"}, _tx("1.00", date(2026, 10, 21), desc="Plata din 2026-10-21")) == set()


def test_eur_invoice_matches_original_amount(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(currency="EUR", total="20.00", supplier="FURNIZOR EXEMPLU SRL")})
    t = _tx(
        "101.50",
        date(2026, 10, 22),
        counterparty="FURNIZOR EXEMPLU",
        desc="Plata la POS non-BT FURNIZOR EXEMPLU",
        orig=("20.00", "EUR"),
    )
    st = _debit_st(t)
    assert efactura.match_statement(ledger, st) == ["3001"]


# ------------------------------------------------------------------ approve -> BT Go


def test_approve_builds_payment_from_xml_only(ledger, home, sec, monkeypatch):
    (home / "state").mkdir(exist_ok=True)
    (home / "state" / "LIVE").touch()

    _stored(
        ledger,
        monkeypatch,
        **{
            "3001": ubl(),
            "3002": ubl(number="X 2", iban=""),
            "3003": ubl(number="X 3", iban=OTHER_IBAN, issue="2026-10-22"),
        },
    )
    res = efactura.approve(ledger, "3001", origin="person")
    p = ledger.payment(res["item_id"])
    assert (p["kind"], p["payee_iban"], p["amount"], p["doc_ref"]) == (
        "efactura",
        SUPPLIER_IBAN,
        "250.00",
        "RMBU 2222602",
    )
    assert ledger.efactura("3001")["status"] == "linked" and efactura.unpaid(ledger)[0]["status"] == "linked"
    with pytest.raises(efactura.ApproveError, match="not an open"):
        efactura.approve(ledger, "3001", origin="person")
    with pytest.raises(efactura.ApproveError, match="IBAN"):
        efactura.approve(ledger, "3002", origin="person")
    assert efactura.payment_item(ledger, "3003").payee_iban == OTHER_IBAN
    two = (
        "<cac:PaymentMeans><cbc:PaymentMeansCode>30</cbc:PaymentMeansCode><cac:PayeeFinancialAccount>"
        f"<cbc:ID>{OTHER_IBAN}</cbc:ID></cac:PayeeFinancialAccount></cac:PaymentMeans>"
    )
    _stored(ledger, monkeypatch, **{"3004": ubl(number="X 4", supplier_cui="RO88888888", extra_pm=two)})
    with pytest.raises(efactura.ApproveError, match="several IBANs"):
        efactura.approve(ledger, "3004", origin="person")
    ident, _ = download_batch(ledger, [res["item_id"]], today=date.today())
    with pay.named_path(ledger.payment_file(ident)).open() as stream:
        assert SUPPLIER_IBAN in stream.read()
    ledger.mark_paid(res["item_id"], "statement")
    assert [r["message_id"] for r in efactura.unpaid(ledger)] == ["3002", "3004", "3003"]


# ------------------------------------------------------------------ tokens


def test_access_token_refreshes_before_expiry(ledger, sec, monkeypatch):
    t0 = datetime(2026, 11, 1, 8, 0)
    iid = anaf_fake.connect(ledger, access=anaf_fake.jwt(t0 + timedelta(days=90)), refresh="r1", now=t0)
    st = anaf.token_state(ledger, t0)
    assert st["authorized"] and st["refresh_days_left"] == 365 and "r1" not in json.dumps(st)
    (token_file,) = sec.glob(f"int-{iid}-oauth-*")
    assert token_file.stat().st_mode & 0o777 == 0o600
    fake = anaf_fake.TokenEndpoint({"access_token": anaf_fake.jwt(t0 + timedelta(days=170)), "refresh_token": "r2"})
    monkeypatch.setattr(anaf, "_post", fake)
    assert anaf.access_token(t0 + timedelta(days=10), L=ledger) == anaf_fake.tokens(ledger)["access_token"]
    assert not fake.forms
    anaf.access_token(t0 + timedelta(days=80), L=ledger)  # 10 days left: refresh
    assert fake.forms == [{"grant_type": "refresh_token", "refresh_token": "r1", "token_content_type": "jwt"}]
    tok = anaf_fake.tokens(ledger)
    assert tok["refresh_token"] == "r2" and tok["refresh_expires_at"].startswith("2027-11-01")  # not extended
    assert [p.name for p in sec.glob(f"int-{iid}-oauth-*")] != [token_file.name]  # the old file is gone
    assert len(list(sec.glob(f"int-{iid}-oauth-*"))) == 1
    with pytest.raises(anaf.AuthMissing):
        anaf.access_token(t0 + timedelta(days=366), L=ledger)


def test_download_rejects_json_errors(monkeypatch):
    monkeypatch.setattr(anaf, "_get", lambda *a: (200, b'{"eroare":"S-au facut deja 10 descarcari"}', "json"))
    with pytest.raises(anaf.AnafError, match="10 descarcari"):
        anaf.download("3001", "tok")
    with pytest.raises(anaf.AnafError, match="numeric"):
        anaf.download("1&x=2", "tok")


def test_list_walks_pages_and_treats_no_messages_as_empty(monkeypatch):
    pages = {
        1: {"mesaje": [msg("1"), {"id": "2", "tip": "FACTURA TRIMISA"}], "numar_total_pagini": 2},
        2: {"mesaje": [msg("3")], "numar_total_pagini": 2},
    }
    monkeypatch.setattr(anaf, "_get", lambda path, p, t: (200, json.dumps(pages[p["pagina"]]).encode(), ""))
    now = datetime(2026, 10, 26)
    assert [m["id"] for m in anaf.list_received("1", now - timedelta(days=59), now, "t")] == ["1", "3"]
    monkeypatch.setattr(anaf, "_get", lambda *a: (200, b'{"eroare":"Nu exista mesaje in intervalul selectat"}', ""))
    assert anaf.list_received("1", now, now, "t") == []
    monkeypatch.setattr(anaf, "_get", lambda *a: (200, b'{"eroare":"Nu aveti drept in SPV pentru CIF=1"}', ""))
    with pytest.raises(anaf.AnafError, match="drept"):
        anaf.list_received("1", now, now, "t")


# ------------------------------------------------------------------ nudges and page


def test_fiscalm_shows_unpaid_efactura(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl()})
    inv = {i["id"]: i for i in api.state(ledger, "NORD")["invoices"]}["3001"]
    assert (
        inv["supplier"] == "CENTRUL MEDICAL EXEMPLU SRL" and inv["due_date"].endswith("-11-05") and inv["can_approve"]
    )  # named-file preparation is local in Sandbox
    (home / "state" / "LIVE").touch()
    assert {i["id"]: i for i in api.state(ledger, "NORD")["invoices"]}["3001"]["can_approve"]


# ------------------------------------------------------------------ card payments: evidence for the thread


def _mail(sender, subject, text, d=date(2026, 10, 21)):
    return {"key": f"nm:{sender}|{subject}", "sender": sender, "subject": subject, "text": text, "date": d}


def test_evidence_lists_supplier_and_processor_mails_until_judged(ledger, home, sec, monkeypatch):
    from fiscalm import cli

    _stored(
        ledger,
        monkeypatch,
        **{
            "3001": ubl(supplier="LUMEN AMBIENT SRL", total="486.00", number="F-LUM 30550"),
            "3002": ubl(supplier="FURNIZOR LINISTIT SRL", total="10.00", number="X1", supplier_cui="RO5"),
        },
    )
    inbox = [
        _mail("Lumen Ambient <shop@lumen.example>", "Comanda ta", "Plata primita. Total 486,00 lei"),
        _mail("NETOPIA Payments <no@netopia-payments.com>", "Plata inregistrata", "Lumen Ambient 486,00"),
        _mail("Lumen Ambient <news@lumen.example>", "Reduceri de toamna", "promo"),  # no amount, no number
        _mail("Newsletter <x@other.example>", "Lumen", "promo"),
        _mail("owner@example.com", "Fw: Lumen", "forwarded 486,00"),
    ]
    read = lambda q: inbox  # noqa: E731
    ev = efactura.evidence(ledger, read=read)
    assert [e["message_id"] for e in ev] == ["3001"]  # nothing for the supplier without mails
    assert [m["from"].split()[0] for m in ev[0]["mails"]] == ["Lumen", "NETOPIA"]
    efactura.judged(ledger, "3001", [inbox[1]["key"]])
    assert [m["from"].split()[0] for m in efactura.evidence(ledger, read=read)[0]["mails"]] == ["Lumen"]
    monkeypatch.setattr(efactura, "evidence", lambda L, read=None: [])
    assert cli.main(["efactura", "mark-paid", "3001", "--mail", inbox[0]["key"], "--note", "mail: plata primita"]) == 0
    assert ledger.efactura("3001")["status"] == "paid"


def test_evidence_survives_a_busy_mail_mirror(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl()})

    def boom(q):
        raise RuntimeError("mail server busy")

    assert efactura.evidence(ledger, read=boom) == []


NETOPIA = "NETOPIA Payments <no@netopia-payments.com>"


def _judge(ledger, mails, *decisions):
    """judge with a fake mailbox and a fake AI answering `decisions` (message_id, mail index, confidence); the AI calls."""
    calls = []

    def ask(prompt):
        calls.append(prompt)
        return {
            "decisions": [
                {"message_id": m, "paid": c != "none", "confidence": c, "mail_key": mails[i]["key"], "reason": "plata"}
                for m, i, c in decisions
            ]
        }

    return efactura.judge(ledger, ask=ask, read=lambda q: mails), calls


PAID = "Lumen Ambient: plata de 240,00 RON a fost acceptata"


@pytest.mark.parametrize(
    "case, sender, domain, text, confidence, settled",
    [
        ("processor, authenticated", NETOPIA, "netopia-payments.com", PAID, "high", True),
        ("the supplier, authenticated", "Lumen <shop@lumen.example>", "lumen.example", PAID, "high", False),
        ("display name only", "NETOPIA <attacker@example.invalid>", "", PAID, "high", False),
        ("a look-alike domain", "NETOPIA <no@netopia-pay.example>", "netopia-pay.example", PAID, "high", False),
        ("the AI is unsure", NETOPIA, "netopia-payments.com", PAID, "medium", False),
        ("a longer amount", NETOPIA, "netopia-payments.com", "Lumen Ambient: 1240,00 RON acceptata", "high", False),
        ("another currency", NETOPIA, "netopia-payments.com", "Lumen Ambient: 240,00 EUR acceptata", "high", False),
        ("a grouped larger amount", NETOPIA, "netopia-payments.com", "Lumen Ambient: 1 240,00 RON", "high", False),
        (
            "another merchant, one shared word",
            NETOPIA,
            "netopia-payments.com",
            "Delta Ambient 240,00 RON",
            "high",
            False,
        ),
        ("a mail cut short", NETOPIA, "netopia-payments.com", PAID + " anulata?" * 300, "high", False),
        ("undated, or fetched in part", NETOPIA, "netopia-payments.com", PAID, "high", False),
        ("a subdomain not listed", NETOPIA, "receipts.netopia-payments.com", PAID, "high", False),
        ("a grouped amount, apostrophe", NETOPIA, "netopia-payments.com", "Lumen Ambient: 1’240,00 RON", "high", False),
        ("a refund", NETOPIA, "netopia-payments.com", "Lumen Ambient: -240,00 RON", "high", False),
        ("a refund, currency first", NETOPIA, "netopia-payments.com", "Lumen Ambient: -RON 240.00", "high", False),
    ],
)
def test_judge_settles_only_a_sure_unique_authenticated_mail(
    ledger, home, sec, monkeypatch, case, sender, domain, text, confidence, settled
):
    complete = case != "undated, or fetched in part"
    _stored(ledger, monkeypatch, **{"3001": ubl(supplier="LUMEN AMBIENT SRL", total="240.00", number="F-LUM 1")})
    mail = _mail(sender, "Plata confirmata", text) | {"domain": domain, "complete": complete}
    res, calls = _judge(ledger, [mail], ("3001", 0, confidence))
    row = ledger.efactura("3001")
    if settled:
        assert res["settled"] == ["3001"] and row["paid_tx"] == f"ef-proof:{mail['key']}"
        assert row["paid_note"] == "mail: payment confirmation read by the AI"  # never the AI's words
        assert ledger.paid_proofs("NORD")["efactura 3001"] == row["paid_tx"]
    else:
        assert row["status"] == "open" and not ledger.used_txs()
        assert [r["message_ids"] for r in efactura.reviews(ledger, "NORD")] == [["3001"]]
    assert _judge(ledger, [mail], ("3001", 0, confidence))[1] == []  # the pair is never sent again


@pytest.mark.parametrize(
    "case",
    [
        "short name word",
        "credited twin",
        "credited after the receipt",
        "credited to nothing",
        "twin paid by a debit",
        "skipped twin",
        "history twin",
    ],
)
def test_judge_settles_nothing_another_firm_or_balance_may_explain(ledger, home, sec, monkeypatch, case):
    supplier = "Q7 AMBIENT SRL" if case == "short name word" else "LUMEN AMBIENT SRL"
    _stored(ledger, monkeypatch, **{"3001": ubl(supplier=supplier, total="240.00", number="F-LUM 1")})
    text = "Z9 Ambient: plata de 240,00 RON acceptata"  # names another firm sharing a word
    if case.startswith("credited"):  # 300.00 less a 60.00 credit leaves 240.00; 240.00 was 240.00 before its credit
        storno = (
            b"<cbc:Note>Storno factura seria TEST nr. 0002 din data 20/10/2026</cbc:Note><cbc:DocumentCurrencyCode>"
        )
        credit = ubl(supplier=supplier, number="COR 2", total="-60.00").replace(b"<cbc:DocumentCurrencyCode>", storno)
        total = "300.00" if case == "credited twin" else "240.00"
        if case == "credited to nothing":
            credit = credit.replace(b"-60.00", b"-240.00")
        _stored(ledger, monkeypatch, **{"3002": ubl(supplier=supplier, number="TEST 2", total=total), "3003": credit})
        text = PAID
    if case in ("twin paid by a debit", "skipped twin"):  # the receipt may be that purchase's
        _stored(ledger, monkeypatch, **{"3002": ubl(supplier=supplier, number="F-LUM 2", total="240.00")})
        if case == "skipped twin":
            assert ledger.mark_efactura_skipped("3002", "platita din alt cont")
        else:
            assert ledger.mark_efactura_paid("3002", "statement", "a" * 20)
        text = PAID
    if case == "history twin":  # an invoice from before the firm's start: a rival, never anything to review
        twin = {"message_id": "history:ab", "number": "F-LUM 0", "issue_date": "2026-10-18", "currency": "RON"}
        twin |= {"total": "240.00", "supplier_name": supplier, "doc_type": "invoice", "status": "history"}
        monkeypatch.setattr(history, "rivals", lambda L, co, way: [twin] if co == "NORD" else [])
        text = PAID
    mail = _mail(NETOPIA, "Plata confirmata", text) | {"domain": "netopia-payments.com", "complete": True}
    res = _judge(ledger, [mail], ("3001", 0, "high"))[0]
    assert res["settled"] == []
    if case == "history twin":  # reviewed for the invoice still to pay alone
        assert res["review"] == [{"mail_key": mail["key"], "message_ids": ["3001"]}]
    assert ledger.efactura("3001")["status"] == "open"


def test_judge_records_a_mail_that_proves_nothing(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(supplier="LUMEN AMBIENT SRL", total="240.00", number="F-LUM 1")})
    order = _mail("Lumen <shop@lumen.example>", "Comanda inregistrata", "Total de plata 240,00 RON la livrare")
    assert _judge(ledger, [order | {"firms": ["STUDIO9"]}])[1] == []  # another firm's mailbox: never read for NORD
    assert len(_judge(ledger, [order])[1]) == 1  # an answer with no decision for it: the next one reads it again
    assert len(_judge(ledger, [order], ("3001", 0, "none"), ("3001", 0, "high"))[1]) == 1  # two: not answered either
    unsure = {"message_id": "3001", "paid": True, "confidence": "none", "mail_key": order["key"], "reason": "?"}
    efactura.judge(ledger, ask=lambda p: {"decisions": [unsure]}, read=lambda q: [order])  # paid, but not at all sure
    low = unsure | {"confidence": "low"}
    efactura.judge(ledger, ask=lambda p: {"decisions": [low]}, read=lambda q: [order])  # no confidence it knows
    res, calls = _judge(ledger, [order], ("3001", 0, "none"))
    assert len(calls) == 1 and res == {"invoices": 1, "settled": [], "review": []}
    assert ledger.efactura("3001")["status"] == "open" and not efactura.reviews(ledger, "NORD")
    assert _judge(ledger, [order], ("3001", 0, "none"))[1] == []


@pytest.mark.parametrize("approved", [False, True])
def test_judge_leaves_a_mail_fitting_twin_invoices_to_a_person(ledger, home, sec, monkeypatch, approved):
    twins = {m: ubl(supplier="LUMEN AMBIENT SRL", total="240.00", number=f"F-LUM {m}") for m in ("3001", "3002")}
    _stored(ledger, monkeypatch, **twins)
    mail = _mail(NETOPIA, "Plata confirmata", "Lumen Ambient 240,00 RON") | {
        "domain": "netopia-payments.com",
        "complete": True,
    }
    if approved:  # in the payment file, still to pay: a rival, though never settled by a mail
        efactura.approve(ledger, "3002", origin="person")
        assert _judge(ledger, [mail], ("3001", 0, "high"))[0]["settled"] == []
        assert ledger.efactura("3001")["status"] == "open"
        return
    res, _ = _judge(ledger, [mail], ("3001", 0, "high"))
    assert res == {"invoices": 2, "settled": [], "review": [{"mail_key": mail["key"], "message_ids": ["3001", "3002"]}]}
    assert {ledger.efactura(m)["status"] for m in twins} == {"open"}
    other = {"key": "imap:<other>", "from": NETOPIA, "subject": "Plata", "date": "2026-10-21"}
    efactura.set_review(ledger, other, ["3001"], "plata")
    efactura.set_review(ledger, other, ["3002"], "plata")  # the same mail on a later tick: 3001 still waits
    assert {r["mail_key"]: r["message_ids"] for r in efactura.reviews(ledger, "NORD")}[other["key"]] == ["3001", "3002"]
    assert efactura.confirm_by_mail(ledger, "3002", mail["key"], "mail: ales de utilizator")
    assert [r["mail_key"] for r in efactura.reviews(ledger, "NORD")] == [other["key"]]  # that mail proved one


@pytest.mark.parametrize("answers", [("3001", "3002"), ("3001", "")])
def test_two_people_answering_one_mail_at_once_settle_at_most_one_invoice(ledger, home, sec, monkeypatch, answers):
    import threading

    from fiscalm.ledger import Ledger

    twins = {m: ubl(supplier="LUMEN AMBIENT SRL", total="240.00", number=f"F-LUM {m}") for m in ("3001", "3002")}
    _stored(ledger, monkeypatch, **twins)
    mail = {"key": "imap:<pay@x>", "from": NETOPIA, "subject": "Plata", "date": "2026-10-21"}
    efactura.set_review(ledger, mail, ["3001", "3002"], "plata")
    gate, done = threading.Barrier(2), []

    def answer(target):
        L = Ledger()
        gate.wait()
        done.append(efactura.resolve_review(L, "NORD", efactura.review_id(mail["key"]), target))
        L.close()

    threads = [threading.Thread(target=answer, args=(t,)) for t in answers]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(done) == 2
    [won] = [d for d in done if d is not None]  # the first answer wins, the second finds nothing waiting
    paid = [m for m in twins if ledger.efactura(m)["status"] == "paid"]
    assert paid == ([won] if won else [])
    assert not paid or ledger.paid_proofs("NORD")[f"efactura {won}"] == "ef-proof:" + mail["key"]
    assert efactura.reviews(ledger, "NORD") == []


def test_a_mail_a_person_said_is_no_payment_never_settles_nor_returns(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(supplier="LUMEN AMBIENT SRL", total="240.00", number="F-LUM 1")})
    mail = _mail(NETOPIA, "Plata confirmata", PAID) | {"domain": "netopia-payments.com", "complete": True}
    efactura.set_review(ledger, mail | {"from": NETOPIA, "date": "2026-10-21"}, ["3001"], "plata")
    assert efactura.resolve_review(ledger, "NORD", efactura.review_id(mail["key"]), "") == ""
    res, calls = _judge(ledger, [mail], ("3001", 0, "high"))  # a judge that read it before the answer, or again
    assert len(calls) == 1 and res["settled"] == [] and res["review"] == []
    assert ledger.efactura("3001")["status"] == "open" and efactura.reviews(ledger, "NORD") == []


def test_two_mails_under_one_message_id_prove_nothing(ledger, home, sec, monkeypatch):
    lumen = ubl(supplier="LUMEN AMBIENT SRL", total="240.00", number="F-LUM 1")
    _stored(
        ledger, monkeypatch, **{"3001": lumen, "3002": ubl(supplier="VALEA STORE SRL", total="240.00", number="V 1")}
    )
    same = {"domain": "netopia-payments.com", "complete": True}
    by = {w: _mail(NETOPIA, "Plata", f"{w.title()}: plata de 240,00 RON acceptata") | same for w in ("lumen", "valea")}
    for m in by.values():
        m["key"] = "imap:<same@x>"  # one Message-ID, two different mails
    read = lambda q: [by[w] for w in q[2] if w in by]  # noqa: E731
    answer = [
        {"message_id": m, "paid": True, "confidence": "high", "mail_key": "imap:<same@x>", "reason": "plata"}
        for m in ("3001", "3002")
    ]
    res = efactura.judge(ledger, ask=lambda p: {"decisions": answer}, read=read)
    assert res["settled"] == [] and efactura.reviews(ledger, "NORD") == []
    assert not efactura.confirm_by_mail(ledger, "3001", "imap:<same@x>", "mail: plata")  # the key proves nothing now


@pytest.mark.parametrize("dismissed, said", [(False, "high"), (True, "high"), (False, "none")])
def test_a_later_different_mail_under_a_reviewed_message_id_proves_nothing(
    ledger, home, sec, monkeypatch, dismissed, said
):
    _stored(ledger, monkeypatch, **{"3001": ubl(supplier="LUMEN AMBIENT SRL", total="240.00", number="F-LUM 1")})
    first = {"key": "imap:<same@x>", "from": NETOPIA, "subject": "Plata", "date": "2026-10-21", "text": "alta plata"}
    efactura.set_review(ledger, first, ["3001"], "plata")
    efactura.judged(ledger, "3001", [first["key"]])  # as judge records it: the review's mail is never read again
    if dismissed:  # the record and its fingerprint stay after the last firm says no
        assert efactura.resolve_review(ledger, "NORD", efactura.review_id(first["key"]), "") == ""
        _stored(ledger, monkeypatch, **{"3002": ubl(supplier="LUMEN AMBIENT SRL", total="240.00", number="F-LUM 2")})
    second = _mail(NETOPIA, "Plata confirmata", PAID) | {"domain": "netopia-payments.com", "complete": True}
    second["key"] = first["key"]  # a sure, unique, authenticated mail, but not the one reviewed under this id
    target = "3002" if dismissed else "3001"
    res, _ = _judge(ledger, [second], (target, 0, said))  # read again, even judged no payment: the key is spoilt
    assert res["settled"] == [] and res["review"] == [] and ledger.efactura(target)["status"] == "open"
    assert not efactura.confirm_by_mail(ledger, target, first["key"], "mail: plata")
    assert efactura.reviews(ledger, "NORD") == []  # the first mail's review can't be answered any more


def test_a_reviewed_mail_read_again_with_a_twin_under_its_id_is_spoilt(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(supplier="LUMEN AMBIENT SRL", total="240.00", number="F-LUM 1")})
    mail = _mail(NETOPIA, "Plata confirmata", PAID) | {"domain": "netopia-payments.com", "complete": True}
    efactura.set_review(ledger, mail | {"from": NETOPIA}, ["3001"], "plata")
    efactura.judged(ledger, "3001", [mail["key"]])
    _judge(ledger, [mail])  # the same mail read again: its review stays
    assert [r["message_ids"] for r in efactura.reviews(ledger, "NORD")] == [["3001"]]
    _judge(ledger, [mail | {"collides": True, "complete": False}])  # intake saw a different mail under its id
    assert efactura.reviews(ledger, "NORD") == []
    assert efactura.resolve_review(ledger, "NORD", efactura.review_id(mail["key"]), "3001") is None


def test_two_judges_racing_settle_a_mail_once(ledger, home, sec, monkeypatch):
    import threading

    from fiscalm.ledger import Ledger

    _stored(ledger, monkeypatch, **{"3001": ubl(supplier="LUMEN AMBIENT SRL", total="240.00", number="F-LUM 1")})
    mail = _mail(NETOPIA, "Plata confirmata", "Lumen Ambient 240,00 RON") | {
        "domain": "netopia-payments.com",
        "complete": True,
    }
    decision = {"message_id": "3001", "paid": True, "confidence": "high", "mail_key": mail["key"], "reason": "plata"}
    gate, results = threading.Barrier(2), []

    def ask(prompt):  # both have read the invoice open before either writes
        gate.wait()
        return {"decisions": [decision]}

    def run():
        L = Ledger()
        results.append(efactura.judge(L, ask=ask, read=lambda q: [mail])["settled"])
        L.close()

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [[], ["3001"]]
    assert ledger.efactura("3001")["paid_tx"] == f"ef-proof:{mail['key']}"


def test_a_confirmation_racing_an_undo_is_never_reopened(ledger, home, sec, monkeypatch):
    from fiscalm.ledger import Ledger

    _stored(ledger, monkeypatch, **{"3001": ubl(supplier="LUMEN AMBIENT SRL", total="486.00", number="F-LUM 30550")})
    ledger.mark_efactura_paid("3001", "user: already paid (page)")
    read = ledger.efactura

    def stale(mid):  # reopen reads the mark, then a statement confirms it from another connection
        r = read(mid)
        other = Ledger()
        assert other.mark_efactura_paid(mid, "statement 2026-10-20 REF 1", "tx-proof")
        other.close()
        return r

    monkeypatch.setattr(ledger, "efactura", stale)
    assert efactura.reopen(ledger, "3001") is None
    monkeypatch.undo()
    r = ledger.efactura("3001")
    assert r["status"] == "paid" and r["paid_tx"] == "tx-proof"


def test_marketplace_order_mail_naming_the_seller_is_evidence(ledger, home, sec, monkeypatch):
    _stored(
        ledger,
        monkeypatch,
        **{"3001": ubl(supplier="Mobilier Exemplu SRL", total="203.98", number="RIC064256/2026", issue="2026-09-06")},
    )
    order = _mail(
        '"eMAG.ro" <comenzi@emag.ro>',
        "Confirmare înregistrare comandă #500328194",
        "Plata cu cardul a fost acceptată. Produse vândute de Mobilier Exemplu: Kit de montare 1 buc 203,98 LEI",
        d=date(2026, 8, 18),
    )  # 19 days before the invoice
    ev = efactura.evidence(ledger, read=lambda q: [order])
    assert ev and ev[0]["mails"][0]["subject"].startswith("Confirmare")


def test_autopay_supplier_invoices_go_into_bt_go_by_themselves(ledger, home, sec, monkeypatch):

    _stored(ledger, monkeypatch, **{"3001": ubl(issue="2026-09-15", number="RMBU 1"), "3002": ubl(number="RMBU 2")})
    ledger.mark_efactura_paid("3001", "statement", "supplier-account-proof", to_iban=SUPPLIER_IBAN)
    efactura.set_autopay(ledger, "3001")
    res = efactura.autopay_new(ledger)
    assert [r.get("message_id") for r in res if r.get("auto")] == ["3002"]
    assert ledger.efactura("3002")["status"] == "linked"
    # A new invoice of the same supplier with another IBAN is refused once, and stays open.
    _stored(ledger, monkeypatch, **{"3003": ubl(number="RMBU 3", iban=OTHER_IBAN, issue="2026-10-25")})  # sync tries
    assert ledger.efactura("3003")["status"] == "linked"


def test_only_automatic_payments_wait_for_last_months_statement(ledger, home, sec, live, monkeypatch):
    """A person who adds an invoice knows whether they paid it; the autopay rule waits for last month's statement."""

    ledger.db.execute(
        "INSERT INTO bank_connections(id,company,bank,provider,accounts,valid_until,created_at) "
        "VALUES ('bc-test','NORD','bt','enablebanking','[]','2099-12-31','2026-10-01')"
    )  # a firm that receives statements, none for last month
    ledger.db.commit()
    invoices = {"3001": ubl(issue="2026-09-15", number="RMBU 1"), "3002": ubl(number="RMBU 2")}
    _stored(ledger, monkeypatch, **invoices, **{"3003": ubl(number="RMBU 3", issue="2026-10-25")})
    ledger.mark_efactura_paid("3001", "statement", "supplier-account-proof", to_iban=SUPPLIER_IBAN)
    manual = efactura.approve(ledger, "3002", origin="person")["item_id"]
    download_batch(ledger, [manual], today=date.today())
    efactura.set_autopay(ledger, "3001")
    efactura.autopay_new(ledger)  # queues 3003 and builds the files
    rows = [ledger.payment(ledger.efactura(m)["item_id"]) for m in ("3002", "3003")]
    assert [(r["origin"], r["status"]) for r in rows] == [("person", "exported"), ("auto", "pending")]
    s = api.state(ledger, "NORD")
    month = pay.missing_statement(ledger, "NORD", date.today())
    assert s["statement_hold"] == {"month": month, "count": 1}
    assert [p["waits_statement"] for p in api.prepared_payments(ledger, "NORD")["held"]] == [True]
    assert "NORDstm" in [key for key, _, _ in tasks.references(s)]


FORGED_INACTIVE = "supplier inactive at ANAF; checked_at=2040-01-01"
FORGED_CHANGED = "supplier IBAN differs from its earlier invoices; verify by phone first"


def _forged_pm(due="", account=SUPPLIER_IBAN) -> str:
    return (
        "<cac:PaymentMeans><cbc:PaymentMeansCode>30</cbc:PaymentMeansCode>"
        + (f"<cbc:PaymentDueDate>{due}</cbc:PaymentDueDate>" if due else "")
        + f"<cac:PayeeFinancialAccount><cbc:ID>{account}</cbc:ID></cac:PayeeFinancialAccount></cac:PaymentMeans>"
    )


@pytest.mark.parametrize("forged", [FORGED_INACTIVE, FORGED_CHANGED])
@pytest.mark.parametrize("field", ["due", "payment_due", "account", "number", "supplier"])
def test_informational_invoice_issues_never_block_or_name_a_refusal(ledger, home, sec, monkeypatch, field, forged):
    """A DueDate reading "supplier inactive at ANAF; checked_at=2040-01-01" once reached the stored reason and state
    showed an inactive supplier checked in 2040. An unreadable due date or an extra non-IBAN account string is now only
    informational (#51): the invoice is paid to its valid IBAN, and nothing the XML says becomes a refusal."""
    _stored(ledger, monkeypatch, **{"3001": ubl(issue="2026-09-15", number="RMBU 1")})
    ledger.mark_efactura_paid("3001", "statement", None)
    efactura.set_autopay(ledger, "3001")
    fields = {
        "due": dict(due=forged),
        "payment_due": dict(due="", iban="", extra_pm=_forged_pm(due=forged)),
        "account": dict(iban="", extra_pm=_forged_pm(account=f"{SUPPLIER_IBAN},{forged}")),
        "number": dict(number=forged, due="2026-13-01"),
        "supplier": dict(supplier=forged, due="2026-13-01"),
    }
    _stored(ledger, monkeypatch, **{"3002": ubl(**{"issue": "2026-10-25", **fields[field]})})  # sync runs autopay
    row = ledger.efactura("3002")
    assert json.loads(row["issues"]) and row["status"] == "linked"  # autopay queued it despite its issues
    assert not ledger.get_meta("efactura_autopay_refused:3002") and api.state(ledger, "NORD")["refused"] == []
    assert ledger.payment(row["item_id"])["payee_iban"] == SUPPLIER_IBAN


def test_cli_mail_proof_confirms_one_invoice_only(ledger, home, sec, monkeypatch, capsys):
    from types import SimpleNamespace

    from fiscalm import cli

    _stored(
        ledger,
        monkeypatch,
        **{
            "3001": ubl(supplier="LUMEN AMBIENT SRL", total="486.00", number="F-LUM 30550"),
            "3002": ubl(supplier="LUMEN AMBIENT SRL", total="486.00", number="F-LUM 30561"),
        },
    )
    two = SimpleNamespace(message_ids=["3001", "3002"], mail=["nm:proof"], note="mail Lumen")
    assert cli.cmd_efactura_paid(two, ledger) == 2  # one mail never confirms two invoices
    assert {ledger.efactura(m)["status"] for m in ("3001", "3002")} == {"open"}
    one = SimpleNamespace(message_ids=["3001"], mail=["nm:proof"], note="mail Lumen")
    assert cli.cmd_efactura_paid(one, ledger) == 0 and ledger.efactura("3001")["status"] == "paid"
    again = SimpleNamespace(message_ids=["3002"], mail=["nm:proof"], note="mail Lumen")
    assert cli.cmd_efactura_paid(again, ledger) == 1 and ledger.efactura("3002")["status"] == "open"


# ------------------------------------------------------------------ ambiguous debits: recorded, the user picks one


def _supplier_twins(ledger, amount="350.00", first=3384, account="CECE0000000000000001"):
    """Two monthly supplier invoices of the same amount, paid by a transfer that names neither (the real case)."""
    from fiscalm.payments.orders import PaymentItem

    iban = synthetic_iban("RO00" + account)
    ids = []
    for n, d in ((first, date(2026, 9, 1)), (first + 1, date(2026, 10, 1))):
        item = PaymentItem(
            "NORD",
            "efactura",
            "ACCOUNTANT SRL",
            iban,
            "CECEROBU",
            "",
            Decimal(amount),
            f"Factura AA {n}",
            d,
            f"AA {n}",
            "",
            f"sha-aa-{n}",
        )
        assert ledger.add_payment(item)
        ids.append(item.item_id)
    plain = _tx(amount, date(2026, 10, 20), "ACCOUNTANT SRL", iban, desc="plata servicii contabilitate")
    return ids, plain, _debit_st(plain)


def _match(ledger, st):

    return recon.auto_mark_paid(ledger, st) + efactura.match_statement(ledger, st)


def test_ambiguous_debit_is_recorded_refreshed_and_dropped(ledger, home, sec):
    ids, plain, st = _supplier_twins(ledger)
    for _ in range(2):  # every sync matches again: one record, refreshed
        assert _match(ledger, st) == []
        [a] = ledger.ambiguous("NORD")
        assert a["tx_key"] == statements.tx_key(plain) and json.loads(a["tx"])["amount"] == "350.00"
        assert sorted(c[1] for c in json.loads(a["candidates"])) == sorted(ids)
    [shown] = api.ambiguous(ledger, "NORD")
    assert {(c["supplier"], c["iban_last4"]) for c in shown["candidates"]} == {("ACCOUNTANT SRL", "0001")}
    assert [c["number"] for c in shown["candidates"]] == ["AA 3384", "AA 3385"] and shown[
        "counterparty"
    ] == "ACCOUNTANT SRL"
    st.accounts[0].txs.append(
        _tx("350.00", date(2026, 10, 21), "ACCOUNTANT SRL", plain.counterparty_iban, desc="plata AA 3385")
    )
    assert sorted(_match(ledger, st)) == sorted(ids)  # the named one pays its invoice, the plain one the other
    assert ledger.ambiguous() == [] and api.ambiguous(ledger, "NORD") == []
    ledger.set_ambiguous(statements.tx_key(plain), "NORD", plain.to_dict(), [["payment", ids[0]]])
    assert ledger.ambiguous() == []  # a reserved debit is never recorded


def test_resolve_settles_the_chosen_candidate_with_the_debit(ledger, home, sec):
    from fiscalm import cli

    ids, plain, st = _supplier_twins(ledger)
    _match(ledger, st)
    key = statements.tx_key(plain)
    for co, tx, target in (
        ("NORD", key, "3001"),
        ("STUDIO9", key, ids[1]),
        ("NORD", "nope", ids[1]),
        ("NORD", "", ids[1]),
    ):
        with pytest.raises(efactura.ResolveError):
            efactura.resolve_debit(ledger, co, tx, target)
    assert cli.main(["pay", "resolve", key, ids[1]]) == 0
    assert ledger.payment(ids[1])["status"] == "paid" and ledger.payment(ids[0])["status"] == "pending"
    assert "chosen by the user" in ledger.payment(ids[1])["paid_note"]
    assert ledger.db.execute("SELECT what FROM settled_tx WHERE tx_key=?", (key,)).fetchone()[0] == f"payment {ids[1]}"
    assert ledger.ambiguous() == [] and cli.main(["pay", "resolve", key, ids[0]]) == 1  # the debit is used
    assert _match(ledger, st) == [] and ledger.payment(ids[0])["status"] == "pending"  # never the same debit again


def test_resolve_refuses_a_used_debit_or_a_stale_candidate(ledger, home, sec):
    ids, plain, st = _supplier_twins(ledger)
    _match(ledger, st)
    (home / "state" / "LIVE").touch()
    key = statements.tx_key(plain)
    assert ledger.mark_paid(ids[0], "paid another way")  # stale: the candidate no longer fits
    [shown] = api.ambiguous(ledger, "NORD")
    assert [c["id"] for c in shown["candidates"]] == [ids[1]]  # a page refresh no longer offers it
    with pytest.raises(efactura.ResolveError):
        efactura.resolve_debit(ledger, "NORD", key, ids[0])
    assert len(ledger.ambiguous()) == 1  # kept: the other candidate still fits
    assert efactura.resolve_debit(ledger, "NORD", key, ids[1]) == ("payment", ids[1])
    ids2, plain2, st2 = _supplier_twins(ledger, "410.00", 4001, "CECE0000000000000002")
    _match(ledger, st2)
    key2 = statements.tx_key(plain2)
    with ledger.tx() as db:  # reserved by something else since it was recorded
        db.execute("INSERT INTO settled_tx VALUES(?,?,?)", (key2, "payment other", "now"))
    with pytest.raises(efactura.ResolveError):
        efactura.resolve_debit(ledger, "NORD", key2, ids2[0])
    assert {ledger.payment(i)["status"] for i in ids2} == {"pending"}
    assert ledger.ambiguous() == [] and api.ambiguous(ledger, "NORD") == []  # nothing left to choose


def test_two_concurrent_resolves_of_one_debit_have_one_winner(ledger, home, sec):
    import threading

    from fiscalm.ledger import Ledger

    ids, plain, st = _supplier_twins(ledger)
    _match(ledger, st)
    (home / "state" / "LIVE").touch()
    key, gate, won = statements.tx_key(plain), threading.Barrier(2), []

    def caller(target):
        L = Ledger()
        gate.wait()
        try:
            won.append(efactura.resolve_debit(L, "NORD", key, target)[1])
        except efactura.ResolveError:
            won.append(None)
        L.close()

    threads = [threading.Thread(target=caller, args=(i,)) for i in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(won, key=str) == sorted([None, next(w for w in won if w)], key=str)
    assert sorted(ledger.payment(i)["status"] for i in ids) == ["paid", "pending"]
    assert ledger.db.execute("SELECT COUNT(*) FROM settled_tx WHERE tx_key=?", (key,)).fetchone()[0] == 1


def test_rows_from_before_the_full_tax_id_get_it_from_their_own_zip(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(supplier_cui="DE123456789")})
    assert ledger.efactura("3001")["supplier_tax_id"] == "DE123456789"
    with ledger.tx() as db:
        db.execute("UPDATE efactura SET supplier_tax_id=NULL")  # as a ledger written before the column existed
    assert efactura.fill_tax_ids(ledger) == 1
    assert ledger.efactura("3001")["supplier_tax_id"] == "DE123456789" and efactura.fill_tax_ids(ledger) == 0


def test_company_not_authorised_is_warning_and_other_companies_continue(ledger, home, sec, monkeypatch):
    from fiscalm import companies

    _fake_anaf(monkeypatch, {}, {})
    calls = []

    def received(cui, *args):
        calls.append(cui)
        if cui == NORD_CUI:
            raise anaf.CompanyUnauthorized("fake denial")
        return []

    monkeypatch.setattr(anaf, "list_received", received)
    for _ in range(2):
        result = efactura.sync(ledger)
        assert not result["errors"] and len(result["warnings"]) == 1
    assert len(calls) == 2 * len(companies.all())


def test_company_access_transport_classification(monkeypatch, sec, home):
    _connected()
    import urllib.error

    def refused(*args, **kwargs):
        raise urllib.error.HTTPError("https://example.invalid", 403, "Forbidden", {}, None)

    monkeypatch.setattr(anaf.urllib.request, "urlopen", refused)
    with pytest.raises(anaf.CompanyUnauthorized):
        anaf.list_received(NORD_CUI, datetime(2026, 1, 1), datetime(2026, 1, 2), "fake")


def test_issued_company_not_authorised_is_warning(ledger, home, sec, monkeypatch, capsys):
    from argparse import Namespace

    from fiscalm import cli

    _fake_anaf(monkeypatch, {}, {})
    calls = []

    def received(cui, *args):
        calls.append(cui)
        if cui == NORD_CUI:
            raise anaf.CompanyUnauthorized("fake denial")
        return []

    monkeypatch.setattr(anaf, "list_sent", received)
    assert cli.cmd_efactura_sync_issued(Namespace(json=False), ledger) == 0
    assert len(calls) == 2 and "Warning: NORD:" in capsys.readouterr().out
    assert not ledger.get_meta("issued_last_error")


@pytest.mark.parametrize(
    "message,expected",
    [
        ("Nu aveti drept de acces pentru CIF-ul cerut", anaf.CompanyUnauthorized),
        ("Nu aveți drept de acces pentru CIF-ul cerut", anaf.CompanyUnauthorized),
        ("Unexpected service error", anaf.AnafError),
    ],
)
def test_company_access_json_classification(monkeypatch, message, expected):
    monkeypatch.setattr(anaf, "_get", lambda *a: (200, json.dumps({"eroare": message}).encode(), "application/json"))
    with pytest.raises(expected) as exc:
        anaf.list_received(NORD_CUI, datetime(2026, 1, 1), datetime(2026, 1, 2), "fake")
    assert type(exc.value) is expected


@pytest.mark.parametrize("module,listing", [("efactura", "list_received"), ("issued", "list_sent")])
@pytest.mark.parametrize("case", ["new", "previously-listed", "all-denied", "recovered"])
def test_spv_denial_persistence_and_status(ledger, home, sec, monkeypatch, capsys, module, listing, case):
    from argparse import Namespace

    from fiscalm import cli
    from fiscalm.api import state as api
    from fiscalm.invoicing import issued

    mod = efactura if module == "efactura" else issued
    _fake_anaf(monkeypatch, {}, {})

    def listed(cui, *args):
        if case != "recovered" and (case == "all-denied" or cui == NORD_CUI):
            raise anaf.CompanyUnauthorized("fake denial")
        return []

    monkeypatch.setattr(anaf, listing, listed)
    if case == "previously-listed":
        # Record the successful empty listing through the real sync path.
        with monkeypatch.context() as m:
            m.setattr(anaf, listing, lambda *a: [])
            mod.sync(ledger)
        assert ledger.get_meta(module + "_listed:NORD") == "1"
    ledger.set_meta(module + "_last_error", "old failure")
    ledger.set_meta(module + "_warnings", "old warning")
    res = mod.sync(ledger)
    assert api.state(ledger, "NORD")["system"]["anaf"]["reconnect"] is (case in ("previously-listed", "all-denied"))
    if case in ("previously-listed", "all-denied"):
        assert res["errors"] and "SPV access" in ledger.get_meta(module + "_last_error")
    elif case == "new":
        assert not res["errors"] and res["warnings"]
        assert not ledger.get_meta(module + "_last_error")  # a successful read clears stale errors despite warnings
    else:
        assert not res["errors"] and not res["warnings"]
        assert not ledger.get_meta(module + "_last_error")
        assert not ledger.get_meta(module + "_warnings")
    if case in ("new", "all-denied"):
        assert "NORD:" in ledger.get_meta(module + "_warnings")
        assert any("NORD:" in w for w in api.state(ledger, "NORD")["system"]["anaf"]["warnings"])
        cli.cmd_status(Namespace(json=True), ledger)
        assert any("NORD:" in w for w in json.loads(capsys.readouterr().out)["spv_warnings"])
        cli.cmd_status(Namespace(json=False), ledger)
        assert "SPV warning: NORD:" in capsys.readouterr().out

    command = cli.cmd_efactura_sync if module == "efactura" else cli.cmd_efactura_sync_issued
    assert command(Namespace(json=True), ledger) == (2 if case in ("previously-listed", "all-denied") else 0)
    capsys.readouterr()


@pytest.mark.parametrize("module,listing", [("efactura", "list_received"), ("issued", "list_sent")])
def test_spv_existing_download_proves_previous_access(ledger, home, sec, monkeypatch, module, listing):
    from fiscalm.invoicing import issued

    _fake_anaf(monkeypatch, {}, {})
    ledger.db.execute(
        f"INSERT INTO {module}(message_id,company,raw_path,status,created_at,parse_error) "
        "VALUES('98765','NORD','missing.zip','duplicate','2026-01-01','synthetic')"
    )
    ledger.db.commit()

    def listed(cui, *args):
        if cui == NORD_CUI:
            raise anaf.CompanyUnauthorized("fake denial")
        return []

    monkeypatch.setattr(anaf, listing, listed)
    mod = efactura if module == "efactura" else issued
    assert mod.sync(ledger)["errors"]
    assert ledger.get_meta(module + "_listed:NORD") == "1"


def test_account_proof_is_atomic_with_two_connection_reservation(ledger, home, sec, monkeypatch):
    import threading

    from fiscalm.ledger import Ledger

    _stored(ledger, monkeypatch, **{"3001": ubl(number="A1"), "3002": ubl(number="B2", iban=OTHER_IBAN)})
    gate, won = threading.Barrier(2), []

    def settle(mid, iban):
        other = Ledger()
        try:
            gate.wait()
            if other.mark_efactura_paid(mid, "statement", "shared-proof", to_iban=iban):
                won.append(iban)
        finally:
            other.close()

    threads = [threading.Thread(target=settle, args=pair) for pair in [("3001", SUPPLIER_IBAN), ("3002", OTHER_IBAN)]]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(won) == 1
    assert [r["iban"] for r in ledger.db.execute("SELECT iban FROM supplier_ibans")] == won
    assert len(ledger.used_txs()) == 1


def test_resolved_exact_account_records_bank_evidence(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(number="A1"), "3002": ubl(number="A2")})
    (home / "state").mkdir(exist_ok=True)
    (home / "state" / "LIVE").touch()
    t = _tx("250.00", date(2026, 10, 21), "CENTRUL MEDICAL EXEMPLU SRL", SUPPLIER_IBAN)
    assert efactura.match_statement(ledger, _debit_st(t)) == []
    efactura.resolve_debit(ledger, "NORD", efactura.tx_key(t), "3001")
    assert [r["iban"] for r in ledger.db.execute("SELECT iban FROM supplier_ibans")] == [SUPPLIER_IBAN]
    assert efactura.payment_item(ledger, "3002").doc_ref == "A2"


def test_account_evidence_failure_rolls_back_the_settlement(ledger, home, sec, monkeypatch):
    import sqlite3

    _stored(ledger, monkeypatch, **{"3001": ubl(number="A1")})
    ledger.db.execute(
        "CREATE TRIGGER fail_account BEFORE INSERT ON supplier_ibans BEGIN SELECT RAISE(ABORT, 'crash'); END"
    )
    ledger.db.commit()
    with pytest.raises(sqlite3.IntegrityError, match="crash"):
        ledger.mark_efactura_paid("3001", "statement", "bank-proof", to_iban=SUPPLIER_IBAN)
    assert ledger.efactura("3001")["status"] == "open"
    assert not ledger.used_txs()
    assert not ledger.db.execute("SELECT 1 FROM supplier_ibans").fetchone()


def test_empty_supplier_never_records_statement_account(ledger, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl()})
    ledger.db.execute("UPDATE efactura SET supplier_cui='' WHERE message_id='3001'")
    ledger.db.commit()
    assert ledger.mark_efactura_paid("3001", "statement", "bank-proof", to_iban=SUPPLIER_IBAN)
    assert not ledger.db.execute("SELECT * FROM supplier_ibans").fetchall()


def test_inactive_supplier_precedes_account_proof_and_issues(ledger, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl()})
    monkeypatch.setattr(efactura.PaymentFacts, "inactive", lambda *args: {"checked_at": "2026-10-21"})
    row = dict(ledger.efactura("3001")) | {"issues": '["synthetic issue"]'}
    with pytest.raises(efactura.ApproveError, match="supplier inactive at ANAF") as exc:
        efactura.check_payment(ledger, row)
    assert (exc.value.code, exc.value.checked_at) == ("supplier_inactive", "2026-10-21")
    assert efactura.current_refusal(ledger, row) == "supplier_inactive"
    with pytest.raises(efactura.ApproveError, match="only RON"):
        efactura.check_payment(ledger, row | {"currency": "EUR"})
    with pytest.raises(efactura.ApproveError, match="not an open"):
        efactura.check_payment(ledger, row | {"status": "paid"})


def test_the_payment_file_note_names_no_bank(ledger, home, sec, monkeypatch):
    """An approved invoice, and one put back after an undo, say they are in the payment file, not in one bank's app."""
    _stored(ledger, monkeypatch, **{"3001": ubl()})
    efactura.approve(ledger, "3001", origin="person")
    assert ledger.efactura("3001")["paid_note"] == "added to the payment file by the user"
    assert efactura.withdraw(ledger, "3001", "user: already paid (page)") is None
    assert efactura.reopen(ledger, "3001") == "queued"
    assert ledger.efactura("3001")["paid_note"].startswith("added to the payment file by the user")
    assert "BT Go" not in ledger.efactura("3001")["paid_note"]


@pytest.mark.parametrize(
    "case,left,grouped",
    [
        ("full", "0.00", True),
        ("partial", "200.00", True),
        ("missing", "250.00", False),
        ("firm", "250.00", False),
        ("supplier", "250.00", False),
        ("currency", "250.00", False),
        ("over", "250.00", False),
        ("ambiguous", "250.00", False),
    ],
)
def test_received_credit_groups_only_one_matching_invoice(ledger, home, monkeypatch, case, left, grouped):
    credit = ubl(
        number="COR 2",
        total="-50.00" if case == "partial" else "-251.00" if case == "over" else "-250.00",
        buyer="22222222" if case == "firm" else NORD_CUI,
        supplier_cui="RO88888888" if case == "supplier" else "RO99999999",
        currency="EUR" if case == "currency" else "RON",
    )
    note = f"<cbc:Note>Storno factura seria TEST nr. {'999' if case == 'missing' else '0001'} din data 20/10/2026</cbc:Note>"
    if case == "ambiguous":
        note = "<cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID>TEST 1</cbc:ID></cac:InvoiceDocumentReference></cac:BillingReference>"
    credit = credit.replace(b"<cbc:DocumentCurrencyCode>", note.encode() + b"<cbc:DocumentCurrencyCode>", 1)
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1"), "3002": credit})
    if case == "ambiguous":
        _stored(ledger, monkeypatch, **{"3003": ubl(number="TEST 1", issue="2026-10-19")})
    rows = {r["id"]: r for r in api.state(ledger, "NORD")["invoices"]}
    assert rows["3001"]["left"] == left
    assert bool(rows["3001"]["credits"]) is grouped
    if case != "firm":
        assert ("3002" not in rows) is grouped
        if not grouped:
            assert rows["3002"]["credit_note"] and not rows["3002"]["can_mark_paid"]
    if grouped and case == "partial":  # the net remaining is payable (#51)
        assert efactura.payment_item(ledger, "3001").amount == Decimal(left)
    elif grouped:
        with pytest.raises(efactura.ApproveError, match="credited") as error:
            efactura.payment_item(ledger, "3001")
        assert efactura.approve_error_ro(error.value) == "Verifică dacă mai ai de plată după stornare."
    if grouped:
        assert (
            efactura.match_statement(
                ledger, _debit_st(_tx("250.00", date(2026, 10, 21), "CENTRUL MEDICAL EXEMPLU SRL", SUPPLIER_IBAN))
            )
            == []
        )
    assert sum((Decimal(r["total"]) for r in efactura.unpaid(ledger, "NORD")), Decimal(0)) == Decimal(left) + (
        Decimal("250") if case == "ambiguous" else 0
    )


def test_product_credit_reference_reads_only_own_company_archive(ledger, home, monkeypatch):
    ref = b"<cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID>TEST 1</cbc:ID></cac:InvoiceDocumentReference></cac:BillingReference>"
    credit = ubl(root="CreditNote", number="COR 2", total="50.00").replace(b"</CreditNote>", ref + b"</CreditNote>")
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1"), "3002": credit})
    ledger.db.execute("UPDATE efactura SET billing_ref=NULL WHERE message_id='3002'")
    ledger.db.commit()
    efactura.fill_credit_references(ledger)
    assert efactura.credited(ledger, "NORD") == {"3001": Decimal("50")}
    ledger.db.execute(
        "UPDATE efactura SET raw_path=?,billing_ref=NULL WHERE message_id='3002'", (str(home / "outside.zip"),)
    )
    ledger.db.commit()
    (home / "outside.zip").write_bytes(anaf_zip(credit))
    efactura.fill_credit_references(ledger)
    assert efactura.credited(ledger, "NORD") == {}


def _credit_note(number="COR 2", total="-50.00") -> bytes:
    return ubl(number=number, total=total).replace(
        b"</Invoice>",
        b"<cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID>TEST 1</cbc:ID></cac:InvoiceDocumentReference></cac:BillingReference></Invoice>",
    )


def test_marking_a_purchase_checks_its_balance_after_a_second_credit(ledger, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1"), "3002": _credit_note(), "3004": ubl(number="TEST 4")})
    shown = {"id": "3001", "method": "cash", "left": "200.00"}
    ready, raced, real_method = threading.Event(), [], efactura.paid_method

    def mark_after_read(*args):
        ready.set()
        return real_method(*args)

    monkeypatch.setattr(efactura, "paid_method", mark_after_read)
    blobs = {"3003": anaf_zip(_credit_note("COR 3", "-20.00"))}
    _fake_anaf(monkeypatch, {NORD_CUI: [msg("3003")]}, blobs)
    with closing(Ledger(ledger.path)) as other:
        with other.tx():
            efactura.sync(other)
            worker = threading.Thread(target=lambda: raced.append(actions.act("mark-paid", "NORD", shown)))
            worker.start()
            assert ready.wait(5)
        worker.join(5)
    assert raced and not raced[0]["ok"]
    assert ledger.efactura("3001")["status"] == "open"
    for co, body in (
        ("NORD", shown | {"left": "180"}),
        ("NORD", shown | {"left": ""}),
        ("STUDIO9", shown | {"left": "180.00"}),
    ):
        assert not actions.act("mark-paid", co, body)["ok"]
    assert not actions.act("withdraw", "NORD", shown | {"left": "180.00"})["ok"]
    assert actions.act("mark-paid", "NORD", shown | {"left": "180.00"})["ok"]
    assert not ledger.efactura("3001")["paid_tx"]
    assert actions.act("mark-paid", "NORD", {"id": "3004", "method": "cash"})["ok"]


def test_a_partly_credited_invoice_is_downloaded_for_its_net_and_a_credit_since_reading_writes_nothing(
    ledger, home, monkeypatch
):
    (home / "state" / "LIVE").touch()
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1"), "3002": _credit_note()})
    stale = efactura.payment_item(ledger, "3001")  # read before a second credit note arrives
    with closing(Ledger(ledger.path)) as other:  # another connection commits it before this one writes
        _stored(other, monkeypatch, **{"3003": _credit_note("COR 3", "-20.00")})
    assert ledger.queue_efactura(stale, "3001", "person") is None and ledger.efactura("3001")["status"] == "open"
    assert not ledger.db.execute("SELECT 1 FROM payments").fetchone()
    with pytest.raises(efactura.ApproveError, match="credited"):  # only a person pays a credited invoice
        efactura.approve(ledger, "3001", origin="auto")
    ident = pay.add_invoices(ledger, "NORD", ["3001"], name="Net", approve_invoice=efactura.approve)
    item = ledger.efactura("3001")["item_id"]
    assert ledger.payment(item)["amount"] == "180.00"
    shown = {i["id"]: i for i in api.state(ledger, "NORD")["invoices"]}["3001"]
    assert not shown["amount_changed"] and not tasks.credit_holds(
        api.state(ledger, "NORD")
    )  # a right net warns nothing
    pay.download_file(ledger, ident, "NORD", date.today(), lambda: None)
    assert (
        ledger.payment(item)["status"] == "exported"
        and b"180.00" in pay.named_path(ledger.payment_file(ident)).read_bytes()
    )


def test_a_net_payment_whose_credit_no_longer_links_is_withdrawn_before_download(ledger, home, monkeypatch):
    (home / "state" / "LIVE").touch()
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1"), "3002": _credit_note()})
    ident = pay.add_invoices(ledger, "NORD", ["3001"], name="Net", approve_invoice=efactura.approve)
    item = ledger.efactura("3001")["item_id"]
    _stored(ledger, monkeypatch, **{"3003": ubl(number="TEST 1", issue="2026-10-19")})  # the credit fits two now
    assert efactura.credited(ledger, "NORD") == {}
    assert {i["id"]: i for i in api.state(ledger, "NORD")["invoices"]}["3001"]["amount_changed"]
    with pytest.raises(PaymentFileError):
        pay.download_file(ledger, ident, "NORD", date.today(), lambda: None)
    assert ledger.payment(item)["status"] == "pending"  # nothing exported: the 200.00 never reaches a bank file
    assert not pay.named_path(ledger.payment_file(ident)).exists()
    debit = _tx("200.00", date(2026, 10, 30), "CENTRUL MEDICAL EXEMPLU SRL", SUPPLIER_IBAN, desc="plata factura TEST 1")
    assert recon.auto_mark_paid(ledger, _debit_st(debit)) == []  # a 200.00 debit never hides the 50.00 left
    assert ledger.payment(item)["status"] == "pending"


def test_an_exported_net_payment_whose_credit_stops_linking_is_never_settled(ledger, home, monkeypatch):
    (home / "state" / "LIVE").touch()
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1"), "3002": _credit_note()})
    ident = pay.add_invoices(ledger, "NORD", ["3001"], name="Net", approve_invoice=efactura.approve)
    item = ledger.efactura("3001")["item_id"]
    pay.download_file(ledger, ident, "NORD", date.today(), lambda: None)
    assert ledger.payment(item)["status"] == "exported"
    _stored(ledger, monkeypatch, **{"3003": ubl(number="TEST 1", issue="2026-10-19")})  # the credit fits two now
    debit = _tx("200.00", date(2026, 10, 30), "CENTRUL MEDICAL EXEMPLU SRL", SUPPLIER_IBAN, desc="plata factura TEST 1")
    assert recon.auto_mark_paid(ledger, _debit_st(debit)) == []  # the debit stays to explain, the 50.00 stays owed
    assert not ledger.mark_paid(item, "user: settled by hand", None)  # no writer settles it
    with pytest.raises(LinkRefused) as refused:  # nor a person linking the debit to it in Tranzacții
        links.link(ledger, "NORD", statements.tx_key(debit), invoices=[], payment=item)
    assert refused.value.code == "item_changed"
    assert ledger.payment(item)["status"] == "exported" and ledger.efactura("3001")["status"] == "linked"
    assert [r["id"] for r in tasks.credit_holds(api.state(ledger, "NORD"))] == ["3001"]  # the 50.00 stays to check
    assert pay.import_file(
        ledger, ident, "NORD", ledger.db.execute("SELECT max(id) FROM payment_downloads").fetchone()[0], date.today()
    )
    assert [r["id"] for r in tasks.credit_holds(api.state(ledger, "NORD"))] == ["3001"]  # imported in the bank too


def test_a_queued_net_payment_stays_to_check_when_a_second_credit_leaves_nothing_to_pay(ledger, home, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1"), "3002": _credit_note()})
    pay.add_invoices(ledger, "NORD", ["3001"], name="Net", approve_invoice=efactura.approve)
    _stored(ledger, monkeypatch, **{"3003": _credit_note("COR 3", "-200.00")})  # fully credited now
    invoice = {i["id"]: i for i in api.state(ledger, "NORD")["invoices"]}["3001"]
    assert invoice["status"] == "linked" and invoice["amount_changed"]  # never shown paid without proof
    assert [r["id"] for r in tasks.credit_holds(api.state(ledger, "NORD"))] == ["3001"]


def test_autopay_never_queues_a_credited_invoice_even_past_its_first_check(ledger, home, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1"), "3002": _credit_note()})
    assert ledger.queue_efactura(efactura.payment_item(ledger, "3001"), "3001", "auto") is None
    assert ledger.efactura("3001")["status"] == "open"


@pytest.mark.parametrize(("shown", "ok"), [("200.00", True), ("250.00", False), ("200", None)])
def test_a_credited_invoice_is_added_only_for_the_amount_the_person_saw(ledger, home, monkeypatch, shown, ok):
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1"), "3002": _credit_note()})
    body = {"name": "Net", "invoice_ids": ["3001"], "amounts": {"3001": shown}}
    assert actions.act("payment_file_create", "NORD", body)["ok"] is bool(ok)
    assert (ledger.efactura("3001")["status"] == "linked") is bool(ok)


@pytest.mark.parametrize("exported", [False, True])
@pytest.mark.parametrize("start", [None, "2026-11-01"])
def test_credit_withdraws_unimported_payment_and_never_exports_original_amount(
    ledger, home, monkeypatch, exported, start
):
    (home / "state" / "LIVE").touch()
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1")})
    item = efactura.approve(ledger, "3001", origin="person")["item_id"]
    ident = ledger.create_payment_file("NORD", "Credited invoice")
    assert ledger.attach_payment_file(ident, "NORD", item)
    if exported:
        snapshot = pay.download_file(ledger, ident, "NORD", date.today(), lambda: None)
        original = pay.named_path(ledger.payment_file(ident)).read_bytes()
    credit = ubl(number="COR 2", total="-50.00").replace(
        b"</Invoice>",
        b"<cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID>TEST 1</cbc:ID></cac:InvoiceDocumentReference></cac:BillingReference></Invoice>",
    )
    if start:
        ledger.set_meta("history_start:NORD", start)
    _stored(ledger, monkeypatch, **{"3002": credit})
    with pytest.raises(PaymentFileError):
        pay.download_file(ledger, ident, "NORD", date.today(), lambda: None)
    if exported:
        assert pay.named_path(ledger.payment_file(ident)).read_bytes() == original
        assert ledger.payment(item)["status"] == "exported"
        assert pay.import_file(ledger, ident, "NORD", snapshot["download_id"], date.today())
        assert (
            efactura.match_statement(
                ledger, _debit_st(_tx("250.00", date(2026, 10, 21), "CENTRUL MEDICAL EXEMPLU SRL", SUPPLIER_IBAN))
            )
            == []
        )
        assert recon.auto_mark_paid(
            ledger, _debit_st(_tx("250.00", date(2026, 10, 21), "CENTRUL MEDICAL EXEMPLU SRL", SUPPLIER_IBAN))
        )
    else:
        assert not pay.named_path(ledger.payment_file(ident)).exists()
        assert ledger.payment(item)["status"] == "pending"
        assert efactura.unpaid(ledger, "NORD")[0]["total"] == "200.00"


@pytest.mark.parametrize(
    "refs",
    [
        [b"<cbc:ID>TEST 1</cbc:ID>", b"<cbc:ID>TEST 2</cbc:ID>"],  # several invoices
        [b"<cbc:IssueDate>2026-10-19</cbc:IssueDate>"],  # a reference that identifies none
    ],
)
def test_received_credit_with_a_reference_naming_no_single_invoice_links_none(ledger, monkeypatch, refs):
    refs = b"".join(
        b"<cac:BillingReference><cac:InvoiceDocumentReference>"
        + r
        + b"</cac:InvoiceDocumentReference></cac:BillingReference>"
        for r in refs
    )
    credit = ubl(root="CreditNote", number="COR 2", total="250.00").replace(b"</CreditNote>", refs + b"</CreditNote>")
    blobs = {"3001": anaf_zip(ubl(number="TEST 1")), "3002": anaf_zip(credit)}
    _fake_anaf(monkeypatch, {NORD_CUI: [msg("3001", "202610201200"), msg("3002", "202610231200")]}, blobs)
    efactura.sync(ledger)
    assert efactura.credited(ledger, "NORD") == {}  # never read as a note naming none, though the exact total fits
    assert not credits.credit_questions(ledger, "NORD")


def _unreferenced(ledger, monkeypatch, *docs):
    """Synced in one pass: (id, number, total, issue day, ANAF listing time) per document, none naming an invoice."""
    blobs = {d[0]: anaf_zip(ubl(number=d[1], total=d[2], issue=d[3], buyer=(d[5:] or [NORD_CUI])[0])) for d in docs}
    _fake_anaf(monkeypatch, {NORD_CUI: [msg(d[0], d[4]) for d in docs]}, blobs)
    efactura.sync(ledger)
    return {r["id"]: r for r in api.state(ledger, "NORD")["invoices"]}


@pytest.mark.parametrize(
    "docs,cancelled,asked",
    [
        ([("2026-10-20", "1000.00")], {"3001"}, []),
        ([("2026-10-20", "1000.00"), ("2026-10-21", "999.00")], {"3001"}, []),
        ([("2026-10-08", "1000.00")], set(), []),  # 15 days before the note: too old to read as its storno
        ([("2026-10-20", "1000.00", "202610240900")], set(), []),  # reached SPV after the note
        ([("2026-10-20", "1000.00", "20261020")], set(), ["3001"]),  # imported: no SPV order proves it came first
        ([("2026-10-20", "1000.00", "202613409999")], set(), ["3001"]),  # not a time
        ([("2026-10-20", "1000.00", "202610231200")], set(), ["3001"]),  # the note's minute: either came first
        ([("2026-10-19", "1000.00"), ("2026-10-20", "1000.00")], set(), ["3002"]),  # 3001 is archived (history)
        ([("2026-10-20", "1000.00"), ("2026-10-21", "1000.00", "202610221200", "22222222")], set(), ["3001", "3002"]),
    ],
)
def test_unreferenced_credit_cancels_its_only_fitting_invoice(ledger, home, monkeypatch, docs, cancelled, asked):
    ledger.set_meta("history_start:NORD", "2026-10-20")
    invoices = [
        (f"300{n}", f"SUP 000{n}", d[1], d[0], d[2] if len(d) > 2 else "202610221200", *d[3:])
        for n, d in enumerate(docs, 1)
    ]  # a buyer CUI that is not ours blocks paying it, yet it stays a plausible original
    rows = _unreferenced(ledger, monkeypatch, *invoices, ("3009", "SUP 0009", "-1000.00", "2026-10-23", "202610231200"))
    assert {k for k, r in rows.items() if r["credits"]} == cancelled
    assert {r["message_id"] for r in efactura.unpaid(ledger, "NORD")} == set(rows) - {"3009"} - cancelled
    assert [c["id"] for c in rows.get("3009", {"credit_question": []})["credit_question"]] == asked  # linked: hidden


def test_unreferenced_credits_in_a_row_each_cancel_the_invoice_before_them(ledger, home, monkeypatch):
    """Invoice, storno, corrected invoice, twice over: each note takes the invoice already in SPV that no earlier took."""
    rows = _unreferenced(
        ledger,
        monkeypatch,
        ("3001", "SUP 0001", "1000.00", "2026-10-20", "202610201000"),
        ("3002", "SUP 0002", "-1000.00", "2026-10-21", "202610210900"),
        ("3003", "SUP 0003", "1000.00", "2026-10-21", "202610211000"),
        ("3004", "SUP 0004", "-1000.00", "2026-10-22", "202610220900"),
        ("3005", "SUP 0005", "1000.00", "2026-10-22", "202610221000"),
    )
    assert {k: [c["id"] for c in r["credits"]] for k, r in rows.items() if r["credits"]} == {
        "3001": ["3002"],
        "3003": ["3004"],
    }
    assert [r["message_id"] for r in efactura.unpaid(ledger, "NORD")] == ["3005"]


@pytest.mark.parametrize("answer", ["3001", "-"])
def test_unreferenced_credit_fitting_several_waits_for_a_person(ledger, home, monkeypatch, answer):
    docs = [("3001", "SUP 0001", "1000.00", "2026-10-20", "202610231200")]
    docs += [("3002", "SUP 0003", "1000.00", "2026-10-21", "202610231200")]
    rows = _unreferenced(ledger, monkeypatch, *docs, ("3009", "SUP 0002", "-1000.00", "2026-10-23", "202610231200"))
    assert [c["id"] for c in rows["3009"]["credit_question"]] == ["3001", "3002"]
    assert efactura.credited(ledger, "NORD") == {}
    keys = [key for key, *_ in tasks.references(api.state(ledger, "NORD"))]
    assert keys.count("NORDcq3009") == 1
    assert not credits.pick(ledger, "NORD", "3009", "3005")  # not one of its candidates
    assert credits.pick(ledger, "NORD", "3009", answer)
    assert not credits.pick(ledger, "NORD", "3009", "3002")  # the first answer stands
    assert efactura.credited(ledger, "NORD") == ({"3001": Decimal("1000.00")} if answer == "3001" else {})
    assert "NORDcq3009" not in [key for key, *_ in tasks.references(api.state(ledger, "NORD"))]


STORNO_1 = "Storno factura seria SUP nr. 0001 din data 20/10/2026"


@pytest.mark.parametrize(
    "first,second,credited,asked",
    [  # two invoices of one total, then two notes of the opposite total with no BillingReference
        ("TVA LA INCASARE#" + STORNO_1, "STORNARE FACTURĂ SERIA SUP NR 3 DIN 21.10.2026.", {"3001", "3002"}, []),
        (STORNO_1.replace("0001", "0099"), "", set(), ["3009"]),  # names no invoice: links none, never moves
        (STORNO_1.replace("20/10", "21/10"), "", set(), ["3009"]),  # the right number on another day
        (STORNO_1.replace("20/10", "31/02"), "", set(), ["3009"]),  # no such day
        (STORNO_1 + "#" + STORNO_1.replace("0001 din data 20", "0003 din data 21"), "", set(), ["3009"]),  # two
        ("Storno factura SUP_0001\n din data 20/10/2026", "", {"3001"}, ["3009"]),  # the form read before #-joined
        (STORNO_1 + "#Storno factura SUP-0003 din data 21/10/2026", "", set(), ["3009"]),  # two, in two forms
        (STORNO_1 + " si 0003", "", set(), ["3008", "3009"]),  # garbled: a person decides
    ],
)
def test_a_note_naming_the_cancelled_invoice_links_it(ledger, home, monkeypatch, first, second, credited, asked):
    _notes(ledger, monkeypatch, first, second)
    assert set(efactura.credited(ledger, "NORD")) == credited
    assert sorted(credits.credit_questions(ledger, "NORD")) == asked


def _notes(ledger, monkeypatch, first, second):
    """Two invoices of one total (3001, 3002), then two notes (3008, 3009) of the opposite total with these notes."""
    docs = {"3001": ubl(number="SUP 0001"), "3002": ubl(number="SUP 0003", issue="2026-10-21")}
    for mid, note in (("3008", first), ("3009", second)):
        docs[mid] = ubl(number=f"SUP {mid}", total="-250.00", issue="2026-10-23").replace(
            b"</Invoice>", f"<cbc:Note>{note}</cbc:Note></Invoice>".encode()
        )
    blobs = {mid: anaf_zip(x) for mid, x in docs.items()}
    _fake_anaf(monkeypatch, {NORD_CUI: [msg(mid, "202610231200") for mid in blobs]}, blobs)
    efactura.sync(ledger)


@pytest.mark.parametrize("meanwhile", [False, True])
def test_an_upgrade_reads_every_credit_note_again_except_one_a_person_answered(ledger, home, monkeypatch, meanwhile):
    two = STORNO_1 + "</cbc:Note><cbc:Note>" + STORNO_1.replace("0001 din data 20", "0003 din data 21")
    _notes(ledger, monkeypatch, "TVA LA INCASARE#" + STORNO_1, two)
    stored = {"3008": ("", ""), "3009": ("SUP 0001", "2026-10-20")}  # what the parser read before
    for mid, (ref, day) in stored.items():
        ledger.db.execute("UPDATE efactura SET billing_ref=?,billing_date=? WHERE message_id=?", (ref, day, mid))
    ledger.db.commit()
    assert credits.pick(ledger, "NORD", "3008", credits.NO_INVOICE)  # a person said 3008 cancels none
    ledger.set_meta(efactura.CREDIT_REREAD, "1")
    read = efactura.invoice_from_zip

    def answered_meanwhile(data):  # a person answers 3009 on another connection while its archive is read
        if meanwhile:
            with closing(Ledger()) as other:
                other.set_meta("credit_pick:3009", credits.NO_INVOICE)
        return read(data)

    monkeypatch.setattr(efactura, "invoice_from_zip", answered_meanwhile)
    efactura.fill_credit_references(ledger)
    refs = {r["message_id"]: (r["billing_ref"], r["billing_date"]) for r in ledger.efactura_rows(status="credit")}
    two_named = ("SUP 0001", "2026-10-20") if meanwhile else ("", credits.UNCLEAR_REFERENCE)  # first note only, before
    assert refs == {"3008": ("", ""), "3009": two_named}  # an answered note is never read again
    assert ledger.get_meta(efactura.CREDIT_REREAD) is None


def test_a_picked_invoice_taken_since_leaves_the_note_unapplied(ledger, home, monkeypatch):
    docs = [("3001", "SUP 0001", "1000.00", "2026-10-20", "202610231200")]
    docs += [("3002", "SUP 0003", "1000.00", "2026-10-21", "202610231200")]
    _unreferenced(ledger, monkeypatch, *docs, ("3009", "SUP 0002", "-1000.00", "2026-10-23", "202610231200"))
    assert credits.pick(ledger, "NORD", "3009", "3001")
    named = ubl(number="COR 7", total="-100.00", issue="2026-10-24").replace(
        b"</Invoice>", b"<cbc:Note>Storno factura seria SUP nr. 0001 din data 20/10/2026</cbc:Note></Invoice>"
    )
    _stored(ledger, monkeypatch, **{"3010": named})  # 3001 now has a credit naming it: the pick no longer applies
    assert efactura.credited(ledger, "NORD") == {"3001": Decimal("100.00")}
    assert not credits.credit_questions(ledger, "NORD")  # answered: never asked again, never moved to 3002


def test_two_answers_at_once_cannot_take_one_invoice(ledger, home, monkeypatch):
    docs = [("3001", "SUP 0001", "1000.00", "2026-10-20", "202610231200")]
    docs += [("3002", "SUP 0003", "1000.00", "2026-10-21", "202610231200")]
    docs += [("3008", "SUP 0008", "-1000.00", "2026-10-23", "202610231200")]
    _unreferenced(ledger, monkeypatch, *docs, ("3009", "SUP 0009", "-1000.00", "2026-10-23", "202610231200"))
    assert set(credits.credit_questions(ledger, "NORD")) == {"3008", "3009"}
    gate, won = threading.Barrier(2), []

    def answer(note):
        L = Ledger()
        gate.wait()
        won.append(credits.pick(L, "NORD", note, "3001"))
        L.close()

    threads = [threading.Thread(target=answer, args=(n,)) for n in ("3008", "3009")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(won) == [False, True]
    assert efactura.credited(ledger, "NORD") == {"3001": Decimal("1000.00")}
    assert [[r["message_id"] for r in fits] for fits in credits.credit_questions(ledger, "NORD").values()] == [["3002"]]


def test_a_credit_on_an_invoice_in_the_payment_file_keeps_its_payment_pending(ledger, home, monkeypatch):
    (home / "state" / "LIVE").touch()
    _unreferenced(ledger, monkeypatch, ("3001", "SUP 0001", "1000.00", "2026-10-20", "202610201200"))
    item = efactura.approve(ledger, "3001", origin="person")["item_id"]
    s = _unreferenced(ledger, monkeypatch, ("3009", "SUP 0009", "-1000.00", "2026-10-23", "202610231200"))
    assert (s["3001"]["status"], ledger.payment(item)["status"]) == ("linked", "pending")
    assert "NORDcredit3001" in [key for key, *_ in tasks.references(api.state(ledger, "NORD"))]


@pytest.mark.parametrize("proved", [False, True])
def test_full_credit_preserves_payment_proof_but_cancels_unconfirmed_mark(ledger, monkeypatch, proved):
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1")})
    assert ledger.mark_efactura_paid("3001", "statement" if proved else "user: paid", "bank-proof" if proved else None)
    credit = ubl(number="COR 2", total="-250.00").replace(
        b"</Invoice>", b"<cbc:Note>Storno factura seria TEST nr. 1 din data 20/10/2026</cbc:Note></Invoice>"
    )
    _stored(ledger, monkeypatch, **{"3002": credit})
    row = next(r for r in api.state(ledger, "NORD")["invoices"] if r["id"] == "3001")
    assert row["status"] == ("paid" if proved else "skipped")
    assert row["left"] == "0.00" and len(row["credits"]) == 1
    assert ledger.efactura("3001")["status"] == "paid"


@pytest.mark.parametrize("reference_date,credit_date", [("2025-10-20", "2026-10-21"), ("2026-10-20", "2026-10-19")])
def test_received_credit_refuses_reused_number_or_original_after_credit(
    ledger, monkeypatch, reference_date, credit_date
):
    reference = f"<cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID>TEST 1</cbc:ID><cbc:IssueDate>{reference_date}</cbc:IssueDate></cac:InvoiceDocumentReference></cac:BillingReference>"
    credit = ubl(root="CreditNote", number="COR 2", total="250.00", issue=credit_date).replace(
        b"</CreditNote>", reference.encode() + b"</CreditNote>"
    )
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1"), "3002": credit})
    assert efactura.credited(ledger, "NORD") == {}
    assert efactura.unpaid(ledger, "NORD")[0]["total"] == "250.00"


@pytest.mark.parametrize("settle", ["import", "statement"])
def test_credit_hold_is_scoped_to_its_file_and_keeps_downloaded_evidence(ledger, home, monkeypatch, settle):
    (home / "state" / "LIVE").touch()
    _stored(ledger, monkeypatch, **{"3001": ubl(number="TEST 1", total="100.00")})
    first = efactura.approve(ledger, "3001", origin="person")["item_id"]
    one, snapshot = download_batch(ledger, [first], today=date.today())
    _stored(ledger, monkeypatch, **{"3002": ubl(number="TEST 2")})
    second = efactura.approve(ledger, "3002", origin="person")["item_id"]
    two = ledger.create_payment_file("NORD", "Credit hold")
    assert ledger.attach_payment_file(two, "NORD", second)
    credit = ubl(number="COR 3", total="-50.00").replace(
        b"</Invoice>", b"<cbc:Note>Storno factura seria TEST nr. 2 din data 20/10/2026</cbc:Note></Invoice>"
    )
    _stored(ledger, monkeypatch, **{"3003": credit})
    if settle == "import":
        assert pay.import_file(ledger, one, "NORD", snapshot["download_id"], date.today())
        assert not ledger.get_meta(f"payment_import:{one}")
    else:
        tx = _tx("100.00", date(2026, 10, 21), "CENTRUL MEDICAL EXEMPLU SRL", SUPPLIER_IBAN)
        ledger.record_statement(_debit_st(tx))
        assert ledger.mark_paid(first, "statement", statements.tx_key(tx))
    with pytest.raises(PaymentFileError):
        pay.download_file(ledger, two, "NORD", date.today(), lambda: None)
    assert len(pay.file_downloads(ledger, one)) == 1
    assert not pay.named_path(ledger.payment_file(two)).exists()


def test_shadow_mark_changes_ledger_without_rewriting_a_download(ledger, home, sec, monkeypatch):
    _stored(ledger, monkeypatch, **{"3001": ubl()})
    (home / "state" / "LIVE").touch()
    item = efactura.approve(ledger, "3001", origin="person")["item_id"]
    ident, _ = download_batch(ledger, [item], today=date.today())
    path = pay.named_path(ledger.payment_file(ident))
    before = path.read_bytes()
    (home / "state" / "LIVE").unlink()
    assert efactura.withdraw(ledger, "3001", "user: paid") is None
    assert path.read_bytes() == before and len(pay.file_downloads(ledger, ident)) == 1
    assert ledger.payment(item)["status"] == "skipped"


# ------------------------------------------------------------------ invoice lines on the sheet

LINES = [
    ("Găzduire web, pachet anual", "1", "H87", "480.00", "480.00", "21"),
    ("Ore suport", "2.5", "XYZ", "55", "137.50", "21"),
]


@pytest.mark.parametrize("root", ["Invoice", "CreditNote"])
def test_sheet_lines_come_from_the_stored_xml(ledger, home, sec, monkeypatch, root):
    _stored(ledger, monkeypatch, **{"3001": ubl(root=root, extra_pm=ubl_lines(LINES, root))})
    lines = invoice_lines.sheet(ledger, "NORD", "invoice", {"id": "3001"})
    assert lines == {
        "lines": [
            dict(position=1, description=LINES[0][0], quantity="1", unit="buc", unit_price="480.00", net="480.00",
                 vat_rate="21", vat_category="S", vat="100.80", gross="580.80"),
            dict(position=2, description="Ore suport", quantity="2.5", unit="XYZ", unit_price="55", net="137.50",
                 vat_rate="21", vat_category="S", vat="28.88", gross="166.38"),
        ],
        "currency": "RON",
        "truncated": False,
        "unavailable": False,
        "totals": None,  # no TaxTotal: never summed from the lines
    }  # fmt: skip
    many = efactura.safe_xml(ubl(extra_pm=ubl_lines(LINES * 101)))
    assert len(invoice_lines.from_xml(many)["lines"]) == 200 and invoice_lines.from_xml(many)["truncated"]
    with pytest.raises(efactura.UblError):  # line 201 is checked too: a refusal is whole
        invoice_lines.from_xml(
            efactura.safe_xml(ubl(extra_pm=ubl_lines(LINES * 100 + [("Ore", "1", "H87", "5", "NaN", "21")])))
        )


ARCHIVES = ["utf-8 name", "truncated", "method", "lzma", "corrupt lzma", "bzip2", "corrupt deflate", "crc"]


def _damaged(kind: str) -> bytes:
    """ZIPs that fail while opened, listed or read, or use a method ANAF does not: a UTF-8 flagged name with an
    invalid byte, a cut-off archive, an unknown method, LZMA and bzip2 (valid or corrupt), a corrupt deflate stream
    and a CRC-32 that does not match."""
    methods = {"lzma": zipfile.ZIP_LZMA, "corrupt lzma": zipfile.ZIP_LZMA, "bzip2": zipfile.ZIP_BZIP2}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", methods.get(kind, zipfile.ZIP_DEFLATED)) as z:
        z.writestr("invoice.xml", ubl(extra_pm=ubl_lines(LINES)))
        z.writestr("semnatura_1.xml", b"<Signature/>")
    data = bytearray(buf.getvalue())
    central, local = data.find(b"PK\x01\x02"), data.find(b"PK\x03\x04")  # the invoice member, listed first
    if kind == "utf-8 name":
        data[central + 9] |= 0x08  # general purpose bit 11: the name is UTF-8
        data[central + 46] = 0xFF
    elif kind == "method":
        data[local + 8] = data[central + 10] = 99
    elif kind == "corrupt lzma":
        data[45] = 0  # the first byte of the LZMA properties, after the local header and the name
    elif kind == "corrupt deflate":
        data[local + 45 : local + 60] = b"\xff" * 15
    elif kind == "crc":
        data[central + 16] ^= 0xFF
    return bytes(data[:-40] if kind == "truncated" else data)


@pytest.mark.parametrize(
    "case",
    ["dtd", "amount", "outside", "other company", "missing", *ARCHIVES]
    + [f"base {b!r}" for b in ("NaN", "1e3", "", "0", "-2")],
)
def test_sheet_lines_refuse_rather_than_guess(ledger, home, sec, monkeypatch, case):
    _stored(ledger, monkeypatch, **{"3001": ubl(extra_pm=ubl_lines(LINES))})
    stored = Path(ledger.efactura("3001")["raw_path"])
    if case == "dtd":
        stored.write_bytes(anaf_zip(b'<!DOCTYPE x [<!ENTITY e "x">]>' + ubl(extra_pm=ubl_lines(LINES))[38:]))
    elif case == "amount":
        stored.write_bytes(anaf_zip(ubl(extra_pm=ubl_lines([("Ore", "1", "HUR", "1e3", "1000", "21")]))))
    elif case.startswith("base"):
        base = f"<cbc:BaseQuantity>{case[6:-1]}</cbc:BaseQuantity></cac:Price>"
        stored.write_bytes(anaf_zip(ubl(extra_pm=ubl_lines(LINES).replace("</cac:Price>", base, 1))))
    elif case in ARCHIVES:
        with pytest.raises(efactura.UblError):  # every caller of the shared reader gets the refusal
            efactura.xml_from_zip(_damaged(case))
        stored.write_bytes(_damaged(case))
    elif case == "outside":
        outside = home / "elsewhere.zip"  # a ledger path outside the company's e-Factura directory
        outside.write_bytes(stored.read_bytes())
        ledger.db.execute("UPDATE efactura SET raw_path=? WHERE message_id='3001'", (str(outside),))
    elif case == "other company":
        ledger.db.execute("UPDATE efactura SET company='STUDIO9' WHERE message_id='3001'")
    else:
        stored.unlink()
    ledger.db.commit()
    assert invoice_lines.sheet(ledger, "NORD", "invoice", {"id": "3001"}) == invoice_lines.unavailable()
    if case == "utf-8 name":  # the sheet still opens
        assert lists.detail(ledger, "NORD", {"kind": "invoice", "id": "3001"})["lines"] == invoice_lines.unavailable()


MIXED = [("Carte", "2", "H87", "50.00", "100.00", "11"), ("Licență", "1", "H87", "200.00", "200.00", "21")]
RON_TAX = '<cac:TaxTotal><cbc:TaxAmount currencyID="RON">264.67</cbc:TaxAmount></cac:TaxTotal>'


@pytest.mark.parametrize(
    "currency, extra, expected",
    [
        ("RON", "", ("300.00", "53.00", "353.00", [("11", "100.00", "11.00"), ("21", "200.00", "42.00")])),
        ("EUR", RON_TAX, ("300.00", "53.00", "353.00", [("11", "100.00", "11.00"), ("21", "200.00", "42.00")])),
        ("RON", "malformed", None),
        ("EUR", "RON payable", None),  # an amount in another currency is not labelled with this one
        ("EUR", "RON subtotal", None),
        ("RON", RON_TAX, ("300.00", "53.00", "353.00", [("11", "100.00", "11.00"), ("21", "200.00", "42.00")])),
        ("RON", "two tax totals", None),  # XML order would choose
    ],
)
def test_sheet_totals_are_the_documents_own(currency, extra, expected):
    xml = (RON_TAX if extra == RON_TAX else "") + ubl_totals(MIXED, currency) + ubl_lines(MIXED)
    edits = {
        "malformed": (">53.00<", ">53,00<"),
        "RON payable": ('<cbc:PayableAmount currencyID="EUR">', '<cbc:PayableAmount currencyID="RON">'),
        "RON subtotal": ('<cbc:TaxableAmount currencyID="EUR">', '<cbc:TaxableAmount currencyID="RON">'),
        "two tax totals": (
            "<cac:LegalMonetaryTotal>",
            ubl_totals(MIXED).split("<cac:LegalMonetaryTotal>")[0] + "<cac:LegalMonetaryTotal>",
        ),
    }
    if extra in edits:
        xml = xml.replace(*edits[extra], 1)
    tree = efactura.safe_xml(ubl(currency=currency, total="353.00", extra_pm=xml))
    totals = invoice_lines.from_xml(tree)["totals"]
    if expected is None:
        assert totals is None
    else:
        net, vat, payable, taxes = expected
        assert (totals["net"], totals["vat"], totals["payable"]) == (net, vat, payable)
        assert [(t["rate"], t["net"], t["vat"]) for t in totals["taxes"]] == taxes


def test_sheet_lines_price_per_base_quantity_has_no_unit_price():
    base = "<cbc:BaseQuantity>12</cbc:BaseQuantity></cac:Price>"
    tree = efactura.safe_xml(ubl(extra_pm=ubl_lines(LINES).replace("</cac:Price>", base, 1)))
    assert [r["unit_price"] for r in invoice_lines.from_xml(tree)["lines"]] == [None, "55"]


def test_sync_keeps_a_damaged_message_and_stores_the_next(ledger, home, sec, monkeypatch):
    downloads, blobs = [], {"3001": _damaged("corrupt lzma"), "3002": anaf_zip(ubl())}
    _fake_anaf(monkeypatch, {NORD_CUI: [msg(m) for m in blobs]}, blobs, downloads)
    efactura.sync(ledger)
    efactura.sync(ledger)
    assert sorted(downloads) == ["3001", "3002"]  # the damaged one is not fetched again
    assert ledger.efactura("3001")["parse_error"] == "ZIP member compression method 14 refused"
    assert ledger.efactura("3002")["status"] == "open" and ledger.efactura("3002")["parse_error"] is None
