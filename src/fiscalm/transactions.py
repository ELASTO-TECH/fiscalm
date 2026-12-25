"""Tranzacții: every statement transaction of a company, newest first, with what explains it (docs/openapi.json,
"Tranzacții"; docs/information-architecture.md section 4).

Read only. It shows what the engine already decided and decides nothing itself: a debit is a payment when
Ledger.paid_proofs proves it paid an invoice or a payment row, a credit is a collection when an issued invoice or a
settlement report holds it, a card debit is a receipt when a bon settled its invoice or receipt_match.match_receipts finds the
receipt by its exact amount; what none of them explains, an invoice from before the firm's start may
(fiscalm.history_matches). The user's own explanation (fiscalm.links) comes before all of them. A transaction without
one is "de explicat"; what the engine would propose for it (the invoices an ambiguous debit fits, a settlement waiting
for a person, a receipt found by the shop's name) is shown as a proposal and never counts as an explanation, and so is
the partner its text points to (links.suggest).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Callable
from datetime import date, timedelta
from operator import eq

from fiscalm import history_matches, links, merchants, purchases, receipt_header, receipt_match, recon, refunds
from fiscalm.bank import statements
from fiscalm.companies import Company
from fiscalm.efactura import inbox as efactura
from fiscalm.invoicing import issued
from fiscalm.ledger import Ledger

# The reasons a difference can be named by (links.FITS), for the sheet: money in or out, less or more than the documents.
REASONS = {d: {"less": list(links.FITS[(d, -1)]), "more": list(links.FITS[(d, 1)])} for d in ("credit", "debit")}
MONTHS = 13  # this month and the twelve before it
DETAILS_MAX = 140  # a statement's free text, shortened: it is data from the bank, shown as text


def cutoff(today: date) -> str:
    """The first day Tranzacții lists (and Acasă reads its sums from): the first of the month MONTHS - 1 months back."""
    back = today.year * 12 + today.month - MONTHS  # the first month shown, counted back from this one
    return f"{back // 12:04d}-{back % 12 + 1:02d}-01"


def _text(value: str | None) -> str | None:
    """The bank's text as shown: whitespace folded, every IBAN and card number reduced to its last four, shortened."""
    return statements.masked(" ".join((value or "").split()))[:DETAILS_MAX] or None


def view(
    L: Ledger,
    company: Company,
    today: date,
    *,
    settlements: list[dict],
    ambiguous: list[dict],
    live: bool = False,
    partners: dict[str, str | None] | None = None,
) -> dict:
    """`rows`: the company's statement transactions of the last MONTHS months, newest first; `to_explain`: how many
    have no explanation. The lines are Ledger.account_lines (the ones Acasă sums): a twin whose other copy is on record
    is left out, a twin without one is a real payment and stays, to explain. `settlements` and `ambiguous` are the state's own lists
    (settlements.snapshot, api.ambiguous), so a proposal is exactly what Sarcini shows. `can_link`: the user may
    explain the row on its sheet now (live; not a twin, not explained by the engine, not a Decontare's credit waiting
    for a person); `awaiting`: the user's note on a debit still to explain whose invoice has not arrived; `order`: the online order
    it paid, while none of its invoices arrived (purchases.notes); `partner`: the user's explanation's partner, else the one the bank's text points to."""
    owners = L.card_owners()
    co = company.key
    found = [r for r in L.account_lines(co, cutoff(today)) if r["tx"] is not None]
    if not found:
        kept = links.remembered(L.memories(co))
        return {"rows": [], "to_explain": 0, "reasons": REASONS, "remembered": kept, "double_debits": []}

    paid, payments, received = _debit_proofs(L, co)
    collected, settled, waiting = _credit_proofs(L, co, settlements)
    verified_waiting = set(waiting)
    choose = {a["tx"]: [c["id"] for c in a["candidates"]] for a in ambiguous}
    mine = links.explanations(L, co)
    mine |= {m["other"]: m for m in list(mine.values()) if m["other"]}  # a transfer explains its other end too

    rows, txs = _transaction_rows(found, owners, co)
    _settlement_proposals(settlements, txs, waiting)
    receipt_of = _receipt_matches(L, co, rows, txs, found, mine, choose, owners, cutoff(today))

    for i, row in enumerate(rows):
        key, what = row["id"], row.pop("_what")
        if what.startswith("twin "):  # a payment of its own whose reservation settles nothing: to explain
            continue
        if key in mine:
            row["explanation"], row["partner"], row["can_link"] = (
                _mine(mine[key], key, row["direction"]),
                mine[key]["partner"],
                True,
            )
            continue
        if row["direction"] == "debit":
            _explain_debit(row, i, what, received, paid, payments, choose, receipt_of)
        else:
            _explain_credit(row, settled, collected, waiting)
        row["can_link"] = not row["explanation"] and key not in verified_waiting and what != CONFLICT
    awaited, orders = L.awaited(co), purchases.notes(L)
    for row in rows:
        row["awaiting"] = None if row["explanation"] else awaited.get(row["id"])
        row["order"] = None if row["explanation"] else orders.get(row["id"])
    kept = _remembered_proposals(L, co, rows, txs, partners, company.own_ibans)
    _explain_by_history(L, co, rows, txs, cutoff(today))
    _explain_refunds(rows, txs, company.own_ibans)
    return {
        "rows": rows,
        "to_explain": sum(1 for r in rows if not r["explanation"]),
        "reasons": REASONS,
        "remembered": links.remembered(kept),
        "double_debits": double_debits(rows, txs),
    }


CONFLICT = (
    "bank reference conflict"  # settled_tx.what of a reference the bank sent with two sums: held, settles nothing
)
RRN = re.compile(r"\bRRN\b\s*:?\s*(\d{9,12})\b")  # the card network's reference of one purchase, as the bank writes it


def double_debits(rows: list[dict], txs: dict[str, statements.Tx]) -> list[dict]:
    """Debits of one account that are the same line twice: the same RRN and amount, the same kind of line (its title)
    and the same original amount stated or not. The bank may have taken the money of one purchase twice. A bank also
    posts ONE purchase as two different lines of that RRN (a POS line that states the original amount, then a card
    entry line for the rest): those are one purchase, never a double. A credit of that account, RRN and amount (its
    refund) takes one repeated line away, once. Listed while two or more remain and one of them is still to explain, for a person to
    check with the bank; it explains and settles nothing. The account is the whole IBAN and the RRN is read from the
    bank's whole text, never from what a row shows of them."""
    groups: dict[tuple, dict[str, list[dict]]] = defaultdict(lambda: {"debit": [], "credit": []})
    for row in reversed(rows):  # oldest first: the rows come newest first
        t = txs[row["id"]]
        found = RRN.search(t.description or "")
        if found and t.iban:
            groups[(t.iban, t.currency, t.amount, found.group(1))][row["direction"]].append(row)
    out = []
    for (iban, currency, amount, rrn), lines in groups.items():
        kinds: dict[tuple, list[dict]] = defaultdict(list)
        for r in lines["debit"]:
            t = txs[r["id"]]
            kinds[(" ".join(t.title.split()).upper(), t.orig_amount, t.orig_currency)].append(r)
        refunds = len(lines["credit"])  # each refund takes one repeated line away, once
        for kind, same in kinds.items():  # each kind on its own: an explained pair never hides an unexplained one
            debits = sorted(same, key=lambda r: r["date"])
            back = min(refunds, len(debits) - 1)
            refunds -= back
            if len(debits) - back < 2 or all(r["explanation"] for r in debits):
                continue
            out.append(
                {
                    "id": hashlib.sha256(f"{iban}|{rrn}|{amount}|{kind}".encode()).hexdigest()[:12],
                    "rrn": rrn,
                    "amount": f"{amount:.2f}",
                    "currency": currency,
                    "date": debits[-1]["date"],
                    "who": next((r["counterparty"] for r in debits if r["counterparty"]), ""),
                    "count": len(debits),
                    "latest": debits[-1]["id"],
                }
            )
    return sorted(out, key=lambda d: (d["date"], d["id"]), reverse=True)


def _debit_proofs(L: Ledger, co: str) -> tuple[dict, dict, dict]:
    # Debits: what paid_proofs proves each one paid (an invoice, a payment row, or both: an invoice sent to the bank file).
    paid: dict[str, dict] = defaultdict(lambda: {"invoices": [], "payments": []})
    for what, key in L.paid_proofs(co).items():
        kind, _, ident = what.partition(" ")
        paid[key]["invoices" if kind == "efactura" else "payments"].append(ident)
    payments = {p["item_id"]: p for p in L.payments(company=co)} if any(v["payments"] for v in paid.values()) else {}
    received = {r["message_id"]: r for r in L.efactura_rows(company=co)}
    return paid, payments, received


def _credit_proofs(L: Ledger, co: str, settlements: list[dict]) -> tuple[dict, dict, dict]:
    # Credits: the issued invoices a statement credit collected, and the settlement report it is the payout of.
    collected: dict[str, list[str]] = defaultdict(list)
    for r in L.issued_rows(company=co):
        if r["status"] == "collected" and r["collected_tx"]:
            collected[r["collected_tx"]].append(r["message_id"])
    settled = {r["tx_key"]: r for r in settlements if r["status"] == "collected" and r["tx_key"]}
    waiting = {r["credit"]["id"]: r["id"] for r in settlements if r["status"] == "pending" and r.get("credit")}
    return collected, settled, waiting


def _transaction_rows(found: list[dict], owners: dict, co: str) -> tuple[list[dict], dict[str, statements.Tx]]:
    rows, txs = [], {}
    for r in found:
        t = statements.Tx.from_dict(json.loads(r["tx"]))
        txs[r["tx_key"]] = t
        rows.append(
            {
                "id": r["tx_key"],
                "company": co,
                "date": r["day"],
                "direction": r["direction"],
                "amount": f"{t.amount:.2f}",
                "currency": t.currency,
                "account": (r["iban"] or "")[-4:] or None,
                "source": "bank" if r["source"] == "ob" else "statement",
                "counterparty": _text(t.counterparty),
                "details": _text(t.description or t.title),
                "card": t.card_last4 or None,
                "card_owner": owners.get((co, t.card_last4)),
                "orig": {"amount": f"{t.orig_amount:.2f}", "currency": t.orig_currency}
                if t.orig_amount is not None and t.orig_currency and t.orig_currency != t.currency
                else None,
                "explanation": None,
                "proposal": None,
                # what the bank's own codes or words say the line is (statements.pays_nothing): a fee or interest
                "bank_says": t.category if t.category in (statements.BANK_FEE, statements.INTEREST) else None,
                "awaiting": None,
                "order": None,
                "partner": None,
                "can_link": False,
                "_what": r["what"] or "",
            }
        )

    return rows, txs


def _settlement_proposals(settlements: list[dict], txs: dict[str, statements.Tx], waiting: dict) -> None:
    # A report with a wrong total is still a proposal on its unique payer credit, never an explanation.
    proposed: dict[str, list[str]] = defaultdict(list)
    for report in settlements:
        if report["status"] != "pending" or report.get("credit"):
            continue
        candidates = [
            key
            for key, tx in txs.items()
            if tx.direction == "credit"
            and tx.currency == report["currency"]
            and 0 <= (tx.date - date.fromisoformat(report["date"])).days <= 14
            and issued.same_firm(report["payer"]["name"], tx.counterparty)
        ]
        if len(candidates) == 1:
            proposed[candidates[0]].append(report["id"])
    waiting.update({key: ids[0] for key, ids in proposed.items() if len(ids) == 1 and key not in waiting})


def _wallet_receipts(
    left: dict[str, int], txs: dict[str, statements.Tx], receipts: list[dict], receipt_of: dict, since: str
) -> dict[int, str]:
    """The receipts paid with a phone (receipt_match.wallet_matches), by row. `left`: every debit listed that no more than a
    receipt explains, by key, those with a proposal or somebody else's card too: each may be the receipt's. One whose
    days reach before the first day listed (`since`) may belong to a debit nobody sees here."""
    given = {sha for how, sha in receipt_of.values() if how != "vendor"}
    seen = (date.fromisoformat(since) + timedelta(days=receipt_match.MATCH_DAYS)).isoformat()
    pairs = receipt_match.wallet_matches({key: txs[key] for key in left}, receipts)
    return {left[key]: r["sha"] for key, r in pairs.items() if r["sha"] not in given and r["doc_date"] >= seen}


def _receipt_matches(
    L: Ledger,
    co: str,
    rows: list[dict],
    txs: dict[str, statements.Tx],
    found: list[dict],
    mine: dict,
    choose: dict,
    owners: dict,
    since: str,
) -> dict[int, tuple[str, str]]:
    # Debits a receipt or an invoice on file proves (receipt_match.match_receipts), among those that need one and the
    # transfers to a Romanian account that fit no open e-Factura. What agrees surely explains the debit; what only a
    # person can judge is a proposal, and so is any match of an upload whose date and amount a person typed: nothing
    # read says how it was paid, and a match by the amount cannot be taken back.
    receipts, typed = recon._receipts(L, co), L.typed_uploads(co)
    recon.classify(L, co, [txs[r["id"]] for r in rows])
    need: list[tuple[int, statements.Tx]] = []
    # in the order the lines were recorded, which is the statement's: of two debits as close to a receipt the first
    # gets it. A twin still listed settles nothing and is matched with nothing.
    for i in sorted(range(len(rows)), key=lambda i: found[i]["n"]):
        row, t = rows[i], txs[rows[i]["id"]]
        if (
            row["_what"].startswith("twin ")
            or row["id"] in mine
            or (t.card_last4 and owners.get((co, t.card_last4)) != co)
        ):
            continue
        by_bank = t.category == statements.DOMESTIC and not t.card_last4 and row["id"] not in choose
        if row["direction"] == "debit" and (t.category == statements.NEEDS_INVOICE or by_bank):
            need.append((i, t))
    said, rate = merchants.known(L, co), receipt_match.rates(txs.values())
    pairs = receipt_match.match_receipts([t for _, t in need], receipts, said, rate)
    receipt_of = {need[n][0]: ("typed" if d["sha"] in typed else how, d["sha"]) for n, (how, d) in pairs.items()}
    left = {
        row["id"]: i
        for i, row in enumerate(rows)
        if row["direction"] == "debit" and not row["_what"] and row["id"] not in mine
    }
    needed = {i for i, _ in need}
    for i, sha in _wallet_receipts(left, txs, receipts, receipt_of, since).items():
        if i in needed:
            receipt_of = {n: m for n, m in receipt_of.items() if m[1] != sha}  # until now only proposed, by name
            receipt_of[i] = ("typed" if sha in typed else "exact", sha)
    return receipt_of


def _explain_debit(
    row: dict, i: int, what: str, received: dict, paid: dict, payments: dict, choose: dict, receipt_of: dict
) -> None:
    key = row["id"]
    proof = paid.get(key)
    mid = what.removeprefix("card of bon, efactura ") if what.startswith("card of bon, efactura ") else None
    bon = (received[mid]["paid_tx"] or "") if mid in received else ""
    if mid in received and received[mid]["status"] == "paid" and bon.startswith("bon:") and len(bon) > 4:
        # this company's invoice, still proved at the till by its bon (Ledger.settle_bon_card's condition)
        row["explanation"] = {"kind": "receipt", "invoices": [mid], "document": bon.removeprefix("bon:")}
    elif proof:
        row["explanation"] = {
            "kind": "payment",
            "invoices": sorted(set(proof["invoices"])),
            "payments": [links.named_payment(payments[p]) for p in proof["payments"] if p in payments],
        }
    elif i in receipt_of and receipt_of[i][0] == "exact":
        row["explanation"] = {"kind": "receipt", "invoices": [], "document": receipt_of[i][1]}
    elif key in choose:
        row["proposal"] = {"kind": "invoices", "invoices": choose[key]}
    elif i in receipt_of:
        row["proposal"] = {"kind": "receipt", "document": receipt_of[i][1]}


def _explain_credit(row: dict, settled: dict, collected: dict, waiting: dict) -> None:
    key = row["id"]
    if key in settled:
        row["explanation"] = {
            "kind": "collection",
            "issued": settled[key]["links"]["issued"],
            "settlement": settled[key]["id"],
        }
    elif collected.get(key):
        row["explanation"] = {"kind": "collection", "issued": sorted(collected[key]), "settlement": None}
    elif key in waiting:
        row["proposal"] = {"kind": "settlement", "settlement": waiting[key]}


def _explain_by_history(L: Ledger, co: str, rows: list[dict], txs: dict[str, statements.Tx], first: str) -> None:
    """The rows left whose old invoice is known; a person may still explain them otherwise (can_link). What a person
    said (a saved rule, Aștept factura), the bank says or the engine proposes comes first; the AI's guess doesn't. The
    free lines before `first`, the first day listed, may be the ones that paid an invoice too."""
    left = {r["id"]: r for r in rows if not r["explanation"]}
    since = (date.fromisoformat(first) - timedelta(days=history_matches.APART)).isoformat()
    before = {
        r["tx_key"]: statements.Tx.from_dict(json.loads(r["tx"]))
        for r in L.account_lines(co, since)
        if r["day"] < first and r["tx"] and (r["what"] in (None, "", CONFLICT) or r["what"].startswith("twin "))
    }
    free = {key for key, r in left.items() if _undecided(r)}
    for key, r in history_matches.explained(L, co, before | {k: txs[k] for k in left}, free).items():
        said = {"kind": "history", "invoice": f"history:{r['xml_sha']}", "number": r["number"]}
        left[key] |= {"explanation": said, "proposal": None}


def _undecided(r: dict) -> bool:
    """Nothing explains the row and nobody but the AI says what it may be."""
    said = r["explanation"] or r["awaiting"] or r["bank_says"]
    return r["can_link"] and not said and (r["proposal"] or {}).get("kind") in (None, "ai")


def _explain_refunds(rows: list[dict], txs: dict[str, statements.Tx], own: frozenset[str]) -> None:
    """The payments whose merchant gave the money back, and the credits that did (refunds.pairs)."""
    free = {r["id"]: r for r in rows if _undecided(r)}
    for debit, credits in refunds.pairs({key: txs[key] for key in free}, own):
        for key, others in [(debit, credits), *((c, [debit]) for c in credits)]:
            free[key] |= {"explanation": {"kind": "refund", "transactions": others}, "proposal": None}


def _mine(m: dict, key: str, direction: str) -> dict:
    """The user's explanation (links.explanations) as Tranzacții names it, by its kind; `link` carries the decision."""
    if m["kind"] == "label":
        return {"kind": "label", "label": m["reason"], "note": m["note"], "link": m}
    if m["kind"] == "advance":
        return {"kind": "advance", "who": m["note"], "link": m}
    if m["kind"] == "receipt":
        return {"kind": "receipt", "invoices": [], "document": m["other"], "link": m}
    if m["kind"] == "transfer":
        return {"kind": "transfer", "other": m["other"] if m["tx"] == key else m["tx"], "link": m}
    ids = [p["id"] for p in m["parts"]]
    return (
        {"kind": "payment", "invoices": ids, "payments": m["payments"], "link": m}
        if direction == "debit"
        else {"kind": "collection", "issued": ids, "settlement": None, "link": m}
    )


def _remembered_proposals(
    L: Ledger, co: str, rows: list[dict], txs: dict[str, statements.Tx], partners: dict | None, own: frozenset[str]
) -> list[dict]:
    loose = [r for r in rows if not r["explanation"]]
    kept, kept_ai = L.memories(co), L.ai_proposals(co)
    for r in rows:
        r["remember"] = links.shown_keys(efactura.line_keys(txs[r["id"]], own)) if r["can_link"] else {}
    loose_txs = [txs[r["id"]] for r in loose]
    guessed = {r["id"]: p for r in loose if r["can_link"] and (p := kept_ai.get(r["id"]))}
    on_file = invoice_on_file(L, co) if any(p["number"] for p in guessed.values()) else None
    for r, partner, kept_as in zip(
        loose, links.suggest(L, co, loose_txs, partners or {}), links.proposals(co, loose_txs, kept, L), strict=True
    ):
        r["proposal"] = r["proposal"] or kept_as or _guessed(guessed.get(r["id"]), r, on_file)
        said = r["proposal"]["as"] if r["proposal"] and r["proposal"]["kind"] in ("remembered", "ai") else {}
        r["partner"] = (said.get("partner") if said.get("kind") == "documents" else None) or partner
    return kept


def _guessed(p: dict | None, row: dict, on_file: Callable[[str, dict], bool] | None) -> dict | None:
    """The AI integration's checked proposal (ai_explain), shaped like a remembered one, with the invoices it names; or
    the document it says is missing, unless the person already waits for one (Aștept factura) or that invoice came."""
    if not p or p["kind"] == "none":
        return None
    said = {k: p[k] for k in ("kind", "partner", "reason", "note")}
    if p["kind"] == "missing":
        if row["awaiting"] or (p["number"] and on_file and on_file(p["number"], row)):
            return None
        said = {"kind": "missing", "document": p["reason"], "number": p["number"], "note": p["note"]}
    return {"kind": "ai", "as": said, "invoices": p["invoices"]}


def invoice_on_file(L: Ledger, co: str) -> Callable[[str, dict], bool]:
    """Whether the firm has the invoice whose `number` a transaction's row writes: for a debit a received one (tracked,
    in history or an upload read as its own), for a credit an issued one; never a credit note. It is that one by its
    whole number with a series, unless the row shows another supplier or client the firm knows; or by its digits, in no
    other series, when the row shows its own. A row shows the known name it has the most words of."""
    invoice = lambda r: (r["doc_type"] or "invoice") == "invoice"  # noqa: E731
    known = [("debit", r["number"], r["supplier_name"]) for r in L.efactura_rows(company=co) if invoice(r)]
    known += [("credit", r["number"], r["client_name"]) for r in L.issued_rows(company=co) if invoice(r)]
    old = "SELECT direction, doc_type, number, party_name FROM history WHERE company=?"
    known += [
        ("credit" if r["direction"] == "issued" else "debit", r["number"], r["party_name"])
        for r in L.db.execute(old, (co,))
        if invoice(r)
    ]
    read = (
        "SELECT h.header FROM documents d JOIN receipt_headers h USING(sha) WHERE d.company=? AND h.header IS NOT NULL"
    )
    uploads = [json.loads(r["header"]) for r in L.db.execute(read, (co,))]
    known += [
        ("debit", h["number"], h["seller_name"])
        for h in uploads
        if h["doc_type"] == "invoice" and receipt_header.bought_by(h, co)
    ]
    invoices, names = defaultdict(set), defaultdict(set)
    for way, number, name in known:
        names[way].add(name or "")
        for written in {issued._ref(number), efactura.number_of(number)} - {""}:
            invoices[way, written].add((_series(number), name or ""))

    def on_file(number: str, row: dict) -> bool:
        way, whole, series = row["direction"], issued._ref(number), _series(number)
        said = set(issued._norm(f"{row['counterparty']} {row['details']}").split())
        words = [said & set(efactura.name_words(name)) for name in names[way]]
        shown = {n for n, mine in zip(names[way], words, strict=True) if mine and not any(mine < w for w in words)}
        same = invoices.get((way, whole), set())
        if any(name in shown for _, name in same):
            return True
        if same and series:
            return not shown
        alike = invoices.get((way, efactura.number_of(number)), set())
        return any(name in shown and all(map(eq, reversed(s), reversed(series))) for s, name in alike)

    return on_file


def _series(number: str | None) -> tuple[str, ...]:
    """The words of letters in an invoice's number, without those written around it ("Seria AA nr. 7150": "AA")."""
    around = {"SERIA", "SERIE", "NR", "NO", "FACT", "FACTURA", "INV", "INVOICE"}
    return tuple(w for w in re.findall("[A-Z]+", issued._norm(number or "")) if w not in around)
