import argparse
import contextlib
import hashlib
import io
import json
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path

import pytest
from synthetic_world import _ef
from test_api import _req, quiet, server as server, world as world  # noqa: F401
from test_efactura import NORD_CUI, SUPPLIER_IBAN, _fake_anaf, _stored, anaf_zip, msg, ubl

from fiscalm import (
    ai,
    ai_extract,
    backup,
    cli,
    companies,
    docs,
    integrations,
    links,
    pack,
    receipt_header,
    receipt_invoice,
    receipt_match,
    recon,
    transactions,
)
from fiscalm.api import (
    actions,
    lists,
    receipts as intake,
    state as api,
    tasks,
    transaction_choices,
    upload_assignment,
    uploads as upload_links,
    v1 as api_v1,
)
from fiscalm.bank import statements
from fiscalm.efactura import inbox as efactura
from fiscalm.ledger import Ledger, LinkRefused, finance_home, invoice_copy
from fiscalm.mail import invoices

JPEG = b"\xff\xd8\xffexample"
PNG = b"\x89PNG\r\n\x1a\nexample"


def multipart(files):
    body = b""
    for name, data in files:
        body += (
            b'--test-boundary\r\nContent-Disposition: form-data; name="files"; filename="'
            + name.encode()
            + b'"\r\nContent-Type: text/plain\r\n\r\n'
            + data
            + b"\r\n"
        )
    return body + b"--test-boundary--\r\n"


def post(server, path, files, **headers):
    return _req(
        server,
        "POST",
        path if "?" in path else path + "/api/files",
        multipart(files),
        {
            "Content-Type": "multipart/form-data; boundary=test-boundary",
            "Origin": getattr(server, "origin", "https://books.example"),
            **headers,
        },
    )


def test_http_intake_and_isolation(ledger, server, home, world):
    (home / "state" / "LIVE").unlink()
    made = upload_links.create(ledger, "NORD", "Phone")
    path = made["path"]
    assert _req(server, "GET", path)[0] == 200
    code, _, raw = _req(server, "GET", path + "/api/info")
    assert code == 200 and json.loads(raw) == {"company": "NORD", "label": "Phone"}
    code, _, raw = post(server, path, [("../../escape.pdf", JPEG), ("photo.jpg", PNG)])
    assert code == 200 and json.loads(raw)["ok"]
    assert (home / "state/uploads.request").exists()  # the scheduler reads them now, not at the next tick
    sha = hashlib.sha256(JPEG).hexdigest()
    row = ledger.document(sha)
    assert row["kind"] == "receipt" and json.loads(row["issues"]) == ["to-check"]
    assert str(home / "NORD" / "documents" / "inbox") in row["path"]
    assert row["path"].endswith(sha + ".jpg")
    assert api.read_doc(ledger, "NORD", sha)[1] == JPEG
    assert api.read_doc(ledger, "STUDIO9", sha) is None
    state = api.state(ledger, "NORD")
    assert len(state["inbox"]) == 2 and state["inbox"][0]["link_label"] == "Phone"
    assert {"kind": "to_check", "id": sha} in state["upload_tasks"]
    assert not api.state(ledger, "STUDIO9")["inbox"]
    assert all(d["sha"] != sha for d in pack.pending_docs(ledger, "NORD", "9999-12"))
    assert post(server, path, [("duplicate.jpg", JPEG)])[0] == 200
    assert upload_links.list_links(ledger, "NORD")[0]["uploads"] == 3
    for rest in ("/api/state", "/api/upload-links", "/docfile?co=NORD&sha=" + sha, "/api/files/" + sha):
        assert _req(server, "GET", path + rest)[0] == 404
    upload_links.revoke(ledger, made["id"], "NORD")
    assert post(server, path, [("x.jpg", JPEG)])[0] == 404


def test_http_refusals(ledger, server, monkeypatch):
    path = upload_links.create(ledger, "NORD", "Phone")["path"]
    for bad in ("/u/bad", path[:-1] + "x"):
        assert _req(server, "GET", bad)[0] == 404
        assert post(server, bad, [("x", JPEG)])[0] == 404
    for origin in ("", "null", "https://evil.example"):
        assert post(server, path, [("x", JPEG)], Origin=origin)[0] == 403
    assert post(server, path, [("x", JPEG)], **{"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert post(server, path, [("valid.jpg", b"not an image")])[0] == 415
    assert post(server, path, [("x", JPEG)] * 11)[0] == 413
    assert (
        _req(
            server,
            "POST",
            path + "/api/files",
            b"",
            {
                "Host": "books.example",
                "X-Forwarded-Proto": "https",
                "Origin": getattr(server, "origin", "https://books.example"),
                "Content-Length": str(intake.REQUEST_MAX + 1),
            },
        )[0]
        == 413
    )
    monkeypatch.setattr(intake, "FILE_MAX", 4)
    assert post(server, path, [("x", JPEG)])[0] == 413
    assert not upload_links.list_links(ledger, "NORD")[0]["uploads"]


def test_quota_and_race(ledger):
    made = upload_links.create(ledger, "NORD", "Limited", max_files=1)
    token = made["path"][3:]

    def attempt(data):
        L = Ledger()
        try:
            try:
                intake.accept(L, token, [("jpg", data)])
                return 200
            except intake.Refused as e:
                return e.status
        finally:
            L.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, (JPEG, PNG)))
    assert sorted(results) == [200, 404]
    assert not upload_links.verify(ledger, token)
    assert upload_links.list_links(ledger, "NORD")[0]["uploads"] == 1


def test_batch_atomic_quota_rate_and_symlink(ledger, home):
    made = upload_links.create(ledger, "NORD", "Phone", max_files=1)
    with pytest.raises(intake.Refused) as e:
        intake.accept(ledger, made["path"][3:], [("jpg", JPEG), ("png", PNG)])
    assert e.value.status == 409 and not ledger.document(hashlib.sha256(JPEG).hexdigest())
    (home / "NORD").symlink_to(home / "STUDIO9", target_is_directory=True)
    (home / "STUDIO9").mkdir()
    with pytest.raises(intake.Refused):
        intake.accept(ledger, made["path"][3:], [("jpg", JPEG)])
    assert not list((home / "STUDIO9").iterdir())
    (home / "NORD").unlink()
    token = upload_links.create(ledger, "NORD", "Rate")["path"][3:]
    for n in range(60):
        intake.accept(ledger, token, [("jpg", JPEG + str(n).encode())])
    with pytest.raises(intake.Refused) as e:
        intake.accept(ledger, token, [("png", PNG)])
    assert e.value.status == 429


@pytest.mark.parametrize(
    "data,ext",
    [
        (JPEG, "jpg"),
        (PNG, "png"),
        (b"%PDF-1.7\nPK\x03\x04" + b"zip-bomb-ish bytes", "pdf"),
        (b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic", "heic"),
    ],
)
def test_sniff_only(ledger, data, ext):
    assert intake.sniff(data) == ext
    token = upload_links.create(ledger, "NORD", "Bytes")["path"][3:]
    body = multipart([("lie.exe", data)])
    with intake.multipart("multipart/form-data; boundary=test-boundary", io.BytesIO(body), len(body), "NORD") as files:
        assert files[0][0] == ext and files[0][1].read() == data
        intake.accept(ledger, token, files)


def test_malformed_multipart(ledger):
    for body in (b"", b"--test-boundary\r\n", multipart([("x", JPEG)])[:-20]):
        with (
            pytest.raises(intake.Refused),
            intake.multipart("multipart/form-data; boundary=test-boundary", io.BytesIO(body), len(body), "NORD"),
        ):
            pytest.fail("accepted malformed multipart")


def test_pending_not_archived_or_packaged(ledger, monkeypatch):
    from fiscalm import archive

    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    intake.accept(ledger, token, [("jpg", JPEG)])

    def forbidden(*args):
        pytest.fail("unreviewed receipt reached archive")

    monkeypatch.setattr(archive, "target", forbidden)
    assert archive.archive_all(ledger) == []
    assert pack.pending_docs(ledger, "NORD", "9999-12") == []


def test_final_and_nested_symlinks_refused(ledger, home):
    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    day = upload_links.timestamp()[:10]
    root = home / "NORD" / "documents" / "inbox"
    root.mkdir(parents=True)
    outside = home / "outside"
    outside.mkdir()
    (root / day).symlink_to(outside, target_is_directory=True)
    with pytest.raises(intake.Refused):
        intake.accept(ledger, token, [("jpg", JPEG)])
    (root / day).unlink()
    (root / day).mkdir()
    sha = hashlib.sha256(JPEG).hexdigest()
    (root / day / (sha + ".jpg")).symlink_to(outside / "target")
    with pytest.raises(intake.Refused):
        intake.accept(ledger, token, [("jpg", JPEG)])
    assert not list(outside.iterdir())


def test_global_duplicate_does_not_disclose_or_reassign(ledger, home):
    sha = hashlib.sha256(JPEG).hexdigest()
    ledger.add_document(sha, "STUDIO9", "2026-10", "receipt", str(home / "other.jpg"))
    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    assert intake.accept(ledger, token, [("jpg", JPEG)]) == [{"sha": sha}]
    assert ledger.document(sha)["company"] == "STUDIO9"
    assert not intake.inbox(ledger, "NORD")
    assert upload_links.list_links(ledger, "NORD")[0]["uploads"] == 1


def test_duplicate_race(ledger):
    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]

    def attempt(_):
        L = Ledger()
        try:
            return intake.accept(L, token, [("jpg", JPEG)])
        finally:
            L.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert len(list(pool.map(attempt, range(2)))) == 2
    assert upload_links.list_links(ledger, "NORD")[0]["uploads"] == 2
    assert len(intake.inbox(ledger, "NORD")) == 1


def test_expired_and_exhausted_http_use_auth_delay(ledger, server, monkeypatch):
    from fiscalm.api import web

    delays = []
    monkeypatch.setattr(web.time, "sleep", delays.append)
    path = upload_links.create(ledger, "NORD", "Expired")["path"]
    with ledger.tx() as db:
        db.execute("UPDATE upload_links SET expires_at='2000-01-01'")
    assert _req(server, "GET", path + "/api/info")[0] == 404
    path = upload_links.create(ledger, "NORD", "Exhausted", max_files=1)["path"]
    assert post(server, path, [("x", JPEG)])[0] == 200
    assert _req(server, "GET", path)[0] == 404
    assert post(server, path, [("x", PNG)])[0] == 404
    assert delays == [0.5, 0.5, 0.5]


def test_app_management_in_shadow(ledger, server):
    body = json.dumps({"co": "NORD", "label": "Phone", "expires_in_days": 7, "max_files": 3}).encode()
    code, _, raw = _req(server, "POST", "/web/api/upload-link-create", body, {"Content-Type": "application/json"})
    made = json.loads(raw)
    assert code == 200 and made["ok"]
    assert upload_links.verify(ledger, made["done"]["path"][3:])
    body = json.dumps({"co": "NORD", "id": made["done"]["id"]}).encode()
    code, _, raw = _req(server, "POST", "/web/api/upload-link-revoke", body, {"Content-Type": "application/json"})
    assert code == 200 and json.loads(raw)["done"]["revoked"]


def member_post(server, query, files, user="member", **headers):
    cookie = "__Host-session=" + {"member": "b", "readonly": "c"}.get(user, "d") * 64
    code, _, raw = post(server, "/web/api/document-upload?" + query, files, Cookie=cookie, **headers)
    return code, json.loads(raw) if raw.startswith(b"{") else None


def test_member_upload_is_stored_like_a_link_upload_in_shadow(ledger, server, home):
    assert not (home / "state" / "LIVE").exists()  # Sandbox
    code, body = member_post(server, "co=NORD", [("../../escape.pdf", JPEG), ("photo.jpg", PNG)])
    jpeg, png = hashlib.sha256(JPEG).hexdigest(), hashlib.sha256(PNG).hexdigest()
    assert code == 200 and body == {
        "ok": True,
        "files": [{"sha": jpeg, "duplicate": False}, {"sha": png, "duplicate": False}],
    }
    row = ledger.document(jpeg)
    assert (row["kind"], row["company"], row["source"]) == ("receipt", "NORD", "upload:user:u_member")
    assert row["path"] == str(
        home.resolve() / "NORD" / "documents" / "inbox" / row["created_at"][:10] / (jpeg + ".jpg")
    )
    assert api.read_doc(ledger, "NORD", jpeg)[1] == JPEG and api.read_doc(ledger, "STUDIO9", jpeg) is None
    state = api.state(ledger, "NORD")
    assert {u["sha"] for u in state["inbox"]} == {jpeg, png} and {"kind": "to_check", "id": jpeg} in state[
        "upload_tasks"
    ]
    assert all(d["sha"] != jpeg for d in pack.pending_docs(ledger, "NORD", "9999-12"))
    assert member_post(server, "co=NORD", [("again.jpg", JPEG)])[1]["files"] == [{"sha": jpeg, "duplicate": True}]
    attempts = ledger.db.execute("SELECT link_id,company,files FROM upload_attempts WHERE files>0").fetchall()
    assert [tuple(a) for a in attempts] == [("user:u_member", "NORD", 2), ("user:u_member", "NORD", 1)]
    assert not ledger.db.execute("SELECT 1 FROM upload_results").fetchone()


@pytest.mark.parametrize("limit", ["LINK_HOUR_BYTES", "HOUR_BYTES"])
def test_member_upload_shares_the_upload_budgets(ledger, server, monkeypatch, limit):
    assert member_post(server, "co=NORD", [("a.jpg", JPEG)])[0] == 200
    charged = ledger.db.execute("SELECT SUM(bytes) FROM upload_attempts WHERE link_id='user:u_member'").fetchone()[0]
    monkeypatch.setattr(intake, limit, charged + 50)  # the first request's bytes stay charged
    assert member_post(server, "co=NORD", [("b.png", PNG)])[0] == 429
    assert not ledger.document(hashlib.sha256(PNG).hexdigest())


@pytest.mark.parametrize(
    "query, files, user, headers, status",
    [
        ("co=NORD", [("x.jpg", JPEG)], "readonly", {}, 403),
        ("co=NORD", [("x.jpg", JPEG)], "nobody", {}, 401),
        ("co=NORD", [("x.jpg", JPEG)], "member", {"Origin": "https://evil.example"}, 403),
        ("co=NORD", [("x.jpg", JPEG)], "member", {"Sec-Fetch-Site": "cross-site"}, 403),
        ("co=NORD", [("x.jpg", JPEG)], "member", {"Content-Type": "application/json"}, 415),
        ("co=ELSEWHERE", [("x.jpg", JPEG)], "member", {}, 400),
        ("co=NORD&path=../STUDIO9", [("x.jpg", JPEG)], "member", {}, 400),
        (
            "co=NORD",
            [("x.xml", b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x>&e;</x>')],
            "member",
            {},
            415,
        ),
        ("co=NORD", [("x.jpg", JPEG)] * 11, "member", {}, 413),
    ],
)
def test_member_upload_refusals_store_nothing(ledger, server, home, query, files, user, headers, status):
    assert member_post(server, query, files, user, **headers)[0] == status
    assert not ledger.db.execute("SELECT 1 FROM documents").fetchone()
    assert not list(home.glob("*/documents/inbox/*/*"))


def test_member_upload_refuses_a_symlinked_inbox(ledger, server, home):
    root = home / "NORD" / "documents" / "inbox"
    root.mkdir(parents=True)
    outside = home / "outside"
    outside.mkdir()
    (root / upload_links.timestamp()[:10]).symlink_to(outside, target_is_directory=True)
    assert member_post(server, "co=NORD", [("x.jpg", JPEG)])[0] == 409
    assert not list(outside.iterdir()) and not ledger.db.execute("SELECT 1 FROM documents").fetchone()


def test_framing_and_real_file_limit(ledger, server):
    path = upload_links.create(ledger, "NORD", "Phone")["path"]
    assert post(server, path, [("x", JPEG + b"x" * intake.FILE_MAX)])[0] == 413
    assert post(server, path, [], **{"Transfer-Encoding": "chunked"})[0] == 400
    assert post(server, path, [], **{"Content-Length": "-1"})[0] == 400
    assert post(server, path, [], **{"Content-Type": "text/plain"})[0] == 415
    assert post(server, path, [("x", b"PK\x03\x04%PDF-1.7")])[0] == 415
    assert not upload_links.list_links(ledger, "NORD")[0]["uploads"]


@pytest.mark.parametrize(
    "payload",
    [
        b"x\n" * (15 * 1024 * 1024),
        multipart([("x", JPEG)])[: -len(b"--test-boundary--\r\n")] * 100000 + b"--test-boundary--\r\n",
    ],
)
def test_amplification_bounded(ledger, payload):
    import time
    import tracemalloc

    body = payload if payload.startswith(b"--") else multipart([("x", payload)])
    stream = io.BytesIO(body)
    tracemalloc.start()
    start = time.monotonic()
    try:
        with (
            pytest.raises(intake.Refused) as error,
            intake.multipart("multipart/form-data; boundary=test-boundary", stream, len(body), "NORD"),
        ):
            pytest.fail("accepted amplification input")
        assert error.value.status in (413, 415)
        assert time.monotonic() - start < 3
        assert tracemalloc.get_traced_memory()[1] < 2 * 1024 * 1024
        assert stream.tell() < 1024 * 1024
    finally:
        tracemalloc.stop()


def test_slow_trickle_total_deadline(ledger, monkeypatch):
    import time

    monkeypatch.setattr(intake, "DEADLINE", 0.06)

    class Trickle:
        def read1(self, n):
            time.sleep(0.015)
            return b"-"

    start = time.monotonic()
    with (
        pytest.raises(intake.Refused) as error,
        intake.multipart("multipart/form-data; boundary=test-boundary", Trickle(), 1000, "NORD"),
    ):
        pytest.fail("accepted trickle")
    assert error.value.status == 408
    assert time.monotonic() - start < 0.3


def test_busy_and_refused_requests_count(ledger, server, monkeypatch):
    import threading

    monkeypatch.setattr(intake, "ADMISSION", threading.BoundedSemaphore(1))
    path = upload_links.create(ledger, "NORD", "Phone")["path"]
    with intake.ADMISSION:
        code, headers, _ = post(server, path, [("x", JPEG)])
        assert code == 503 and headers["retry-after"] == "5"
    for _ in range(59):
        assert post(server, path, [("x", b"bad")])[0] == 415
    assert post(server, path, [("x", JPEG)])[0] == 429


def test_proxy_origin_host(ledger, server):
    path = upload_links.create(ledger, "NORD", "Phone")["path"]
    assert (
        post(
            server,
            path,
            [("x", JPEG)],
            Host="receipts.example",
            Origin="https://receipts.example",
            **{"X-Forwarded-Host": "evil.example"},
        )[0]
        == 404
    )
    assert post(server, path, [("x", JPEG)], Origin="https://receipts.example")[0] == 403
    assert post(server, path, [("x", JPEG)], **{"X-Forwarded-Host": "books.example"})[0] == 200


def test_revoke_during_scanning_and_no_orphans(ledger, server, home, monkeypatch):
    original = intake.accept
    path = upload_links.create(ledger, "NORD", "Phone")["path"]

    def revoked(L, token, files, **kw):
        other = Ledger()
        try:
            upload_links.revoke(other, token.split(".")[0], "NORD")
        finally:
            other.close()
        return original(L, token, files, **kw)

    monkeypatch.setattr(intake, "accept", revoked)
    assert post(server, path, [("x", JPEG)])[0] == 404
    assert not list((home / "NORD").rglob("*.jpg"))
    assert not list((home / "NORD").rglob(".upload-*"))


def test_disk_writes_outside_transaction_and_failed_batch_cleanup(ledger, home, monkeypatch):
    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    original = intake.shutil.copyfileobj
    calls = []

    def copy(*args):
        assert not ledger.db.in_transaction
        calls.append(1)
        if len(calls) == 2:
            raise OSError("disk full")
        return original(*args)

    monkeypatch.setattr(intake.shutil, "copyfileobj", copy)
    with pytest.raises(intake.Refused):
        intake.accept(ledger, token, [("jpg", JPEG), ("png", PNG)])
    assert not ledger.documents()
    assert not [p for p in (home / "NORD").rglob("*") if p.is_file()]


@pytest.mark.parametrize("limit", ["HOUR_BYTES", "DAY_BYTES"])
def test_company_bytes_and_free_space(ledger, home, monkeypatch, limit):
    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    other = upload_links.create(ledger, "NORD", "Other")["path"][3:]
    monkeypatch.setattr(intake, limit, len(JPEG))
    intake.accept(ledger, token, [("jpg", JPEG)])
    with pytest.raises(intake.Refused) as error:
        intake.accept(ledger, other, [("jpg", JPEG)])
    assert error.value.status == 429
    monkeypatch.setattr(intake, "MIN_FREE", 2**63)
    with pytest.raises(intake.Refused) as error, intake.directory("NORD", "2026-01-01"):
        pass
    assert error.value.status == 507


def test_duplicate_quota_and_record(ledger):
    token = upload_links.create(ledger, "NORD", "Phone", max_files=2)["path"][3:]
    intake.accept(ledger, token, [("jpg", JPEG)])
    with pytest.raises(intake.Refused):
        intake.accept(ledger, token, [("jpg", JPEG), ("jpg", JPEG)])
    intake.accept(ledger, token, [("jpg", JPEG)])
    assert [r[0] for r in ledger.db.execute("SELECT duplicate FROM upload_results")] == [0, 1]
    assert not upload_links.verify(ledger, token)


def test_heif_excludes_avif():
    for brand in (b"avif", b"mif1", b"msf1", b"hevc"):
        with pytest.raises(intake.Refused):
            intake.sniff(b"\x00\x00\x00\x18ftyp" + brand + b"\x00" * 4 + b"mif1avif")


@pytest.mark.parametrize("co", ["NORD", "STUDIO9"])
@pytest.mark.parametrize("source", ["mail:synthetic", "manual"])
def test_trusted_ingest_takes_over(ledger, co, source):
    sha = hashlib.sha256(JPEG).hexdigest()
    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    intake.accept(ledger, token, [("jpg", JPEG)])
    oldpath = ledger.document(sha)["path"]
    assert ledger.add_document(
        sha, co, "2026-01", "receipt", oldpath, source=source, vendor="Invented vendor", amount="12.34", issues=[]
    )
    row = ledger.document(sha)
    assert row["company"] == co and row["source"] == source and row["amount"] == "12.34"
    assert row["path"] == oldpath and __import__("pathlib").Path(oldpath).read_bytes() == JPEG
    assert ledger.get_meta("upload-takeover:" + sha)
    assert not intake.inbox(ledger, "NORD")


def test_unreviewed_signal_survives_issue_edit(ledger, monkeypatch):
    from fiscalm import archive

    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    intake.accept(ledger, token, [("jpg", JPEG)])
    with ledger.tx() as db:
        db.execute("UPDATE documents SET issues='[]'")
    assert not pack.pending_docs(ledger, "NORD", "9999-12")
    monkeypatch.setattr(archive, "target", lambda *args: pytest.fail("archived unreviewed"))
    assert archive.archive_all(ledger) == []


@pytest.mark.parametrize("co", ["NORD", "STUDIO9"])
@pytest.mark.parametrize("source", ["manual", "mail:synthetic"])
def test_docs_entrypoint_takes_over(ledger, home, monkeypatch, co, source):
    from fiscalm import docs

    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    intake.accept(ledger, token, [("jpg", JPEG)])
    src = home / "trusted.jpg"
    src.write_bytes(JPEG)
    monkeypatch.setattr(docs, "inspect", lambda path: docs.Evidence(str(path), mentions=[co]))
    result = docs.add_receipt(ledger, co, src, month="2026-01", source=source, vendor="Example")
    assert result["status"] == "added"
    assert ledger.document(hashlib.sha256(JPEG).hexdigest())["source"] == source


def test_trusted_cross_company_file_remains_readable(ledger):
    sha = hashlib.sha256(JPEG).hexdigest()
    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    intake.accept(ledger, token, [("jpg", JPEG)])
    ledger.add_document(sha, "STUDIO9", "2026-01", "receipt", "unused", source="manual")
    assert api.read_doc(ledger, "STUDIO9", sha)[1] == JPEG
    assert api.read_doc(ledger, "NORD", sha) is None


def test_revoked_after_file_write_rolls_back(ledger, home, monkeypatch):
    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    original = intake.shutil.copyfileobj

    def copy(*args):
        original(*args)
        other = Ledger()
        try:
            upload_links.revoke(other, token.split(".")[0], "NORD")
        finally:
            other.close()

    monkeypatch.setattr(intake.shutil, "copyfileobj", copy)
    with pytest.raises(intake.Refused) as error:
        intake.accept(ledger, token, [("jpg", JPEG)])
    assert error.value.status == 404
    assert not ledger.documents()
    assert not [p for p in (home / "NORD").rglob("*") if p.is_file()]


def test_body_deadline_includes_storage(ledger, home, monkeypatch):
    import time

    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    original = intake.shutil.copyfileobj

    def copy(*args):
        original(*args)
        time.sleep(0.03)

    monkeypatch.setattr(intake.shutil, "copyfileobj", copy)
    with pytest.raises(intake.Refused) as error:
        intake.accept(ledger, token, [("jpg", JPEG)], deadline=time.monotonic() + 0.02)
    assert error.value.status == 408
    assert not ledger.documents()
    assert not [p for p in (home / "NORD").rglob("*") if p.is_file()]


def test_duplicate_has_same_disk_work_and_preflight(ledger, monkeypatch):
    token = upload_links.create(ledger, "NORD", "Phone", max_files=3)["path"][3:]
    calls = []
    original = intake.shutil.copyfileobj

    def copy(*args):
        calls.append(1)
        return original(*args)

    monkeypatch.setattr(intake.shutil, "copyfileobj", copy)
    for _ in range(2):
        intake.accept(ledger, token, [("jpg", JPEG)])
    assert len(calls) == 2
    with pytest.raises(intake.Refused):
        intake.accept(ledger, token, [("jpg", JPEG), ("jpg", JPEG)])
    assert len(calls) == 2


def test_short_bodies_do_not_exhaust_company(ledger, server):
    import http.client
    import socket

    path = upload_links.create(ledger, "NORD", "Leaked")["path"]
    other = upload_links.create(ledger, "NORD", "Other")["path"]
    for mib in (40, 40, 20):
        conn = http.client.HTTPConnection("127.0.0.1", int(server), timeout=3)
        conn.request(
            "POST",
            path + "/api/files",
            b"x",
            {
                "Host": "books.example",
                "X-Forwarded-Proto": "https",
                "Origin": getattr(server, "origin", "https://books.example"),
                "Content-Length": str(mib * 1024 * 1024),
                "Content-Type": "multipart/form-data; boundary=test-boundary",
            },
        )
        conn.sock.shutdown(socket.SHUT_WR)
        response = conn.getresponse()
        assert response.status == 400
        response.read()
        conn.close()
    assert ledger.db.execute("SELECT SUM(bytes) FROM upload_attempts").fetchone()[0] == 3
    assert post(server, other, [("x", JPEG)])[0] == 200


def test_link_byte_limit_precedes_company(ledger, monkeypatch):
    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    monkeypatch.setattr(intake, "LINK_HOUR_BYTES", 10)
    reservation = intake.reserve_bytes(ledger, token, 10)
    with pytest.raises(intake.Refused) as error:
        intake.reserve_bytes(ledger, token, 1)
    assert error.value.status == 429
    intake.settle_bytes(ledger, reservation, 1)
    assert intake.reserve_bytes(ledger, token, 9)


def test_admission_released_before_response(ledger, server, monkeypatch):
    import threading

    from fiscalm.api.web import Handler

    # A single slot makes the ordering assertion independent of configured capacity.
    monkeypatch.setattr(intake, "ADMISSION", threading.BoundedSemaphore(1))
    path = upload_links.create(ledger, "NORD", "Phone")["path"]
    original = Handler._json
    checked = []

    def respond(self, status, body):
        if self.path.startswith(path) and not checked:
            checked.append(True)
            assert intake.ADMISSION.acquire(blocking=False), "response started while slot still held"
            intake.ADMISSION.release()
            assert post(server, path, [("next", JPEG)])[0] == 200
        return original(self, status, body)

    monkeypatch.setattr(Handler, "_json", respond)
    assert post(server, path, [("bad", b"bad")])[0] == 415
    assert checked


def test_deadline_scales_and_is_capped():
    assert intake.body_deadline(0) == 30
    assert intake.body_deadline(256 * 1024) == 31
    assert intake.body_deadline(intake.REQUEST_MAX) == intake.MAX_DEADLINE
    assert intake.body_deadline(2**40) == intake.MAX_DEADLINE


def test_temp_sweep_stays_inside_inbox(ledger, home):
    import os

    with intake.directory("NORD", "2026-01-01"):
        pass
    root = home / "NORD" / "documents" / "inbox"
    day = root / "2026-01-01"
    outside = home / ".upload-outside"
    outside.write_bytes(b"keep")
    for name in (".upload-old", ".upload-new", "complete.jpg"):
        (day / name).write_bytes(b"keep")
    (day / ".upload-symlink").symlink_to(outside)
    (root / "escape").symlink_to(home, target_is_directory=True)
    for file in (day / ".upload-old", day / "complete.jpg", outside):
        os.utime(file, (1, 1))
    assert intake.sweep_temps() == 1
    assert not (day / ".upload-old").exists()
    assert (day / ".upload-new").exists() and (day / ".upload-symlink").is_symlink()
    assert (day / "complete.jpg").exists() and outside.exists()


def test_uploads_excluded_from_news_and_unsent(ledger, home):
    from datetime import datetime, timedelta

    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    intake.accept(ledger, token, [("jpg", JPEG)])
    assert not api._news(ledger, "NORD", datetime.now() - timedelta(days=1), [])
    month = upload_links.timestamp()[:7]
    ledger.add_document(
        "a" * 64,
        "NORD",
        month,
        "statement",
        str(home / "statement.pdf"),
        accounts=["RO24BTRLRONCRT0000000001", "RO71BTRLEURCRT0000000001"],
    )
    assert [d["sha"] for d in pack.pending_docs(ledger, "NORD", month)] == ["a" * 64]  # the statement, not the upload


def test_shared_socket_timeout_only_limits_reads(ledger, server, monkeypatch):
    import socket
    import time

    from fiscalm.api.web import Handler

    monkeypatch.setattr(Handler, "timeout", 0.04)
    with socket.create_connection(("127.0.0.1", int(server)), timeout=2) as sock:
        sock.sendall(b"GET / HTTP/1.1\r\nHost:")
        assert sock.recv(1) == b""
    original = Handler._json

    def slow(self, *args):
        time.sleep(0.08)  # model a long ANAF/AI call after the body has been read
        return original(self, *args)

    monkeypatch.setattr(Handler, "_json", slow)
    path = upload_links.create(ledger, "NORD", "Phone")["path"]
    assert _req(server, "GET", path + "/api/info")[0] == 200


def test_pdf_preview_child_has_address_space_limit(monkeypatch):
    import subprocess
    import sys
    from pathlib import Path

    from fiscalm import pdftext

    run = subprocess.run
    monkeypatch.setattr(pdftext.shutil, "which", lambda tool: "/fake/pdftoppm")

    def preview(args, **kwargs):
        result = run(
            [sys.executable, "-c", "import resource; print(resource.getrlimit(resource.RLIMIT_AS)[0])"], **kwargs
        )
        assert int(result.stdout) == 512 * 1024 * 1024
        Path(args[-1] + ".png").write_bytes(PNG)
        return result

    monkeypatch.setattr(pdftext.subprocess, "run", preview)
    assert pdftext.first_page_png(b"%PDF-test") == PNG


def test_one_occupied_slot_allows_another_link(ledger, server):
    path = upload_links.create(ledger, "NORD", "Other")["path"]
    with intake.ADMISSION:
        assert post(server, path, [("x", JPEG)])[0] == 200


def test_selfhost_upload_listener_and_csp(ledger, tmp_path, monkeypatch):
    import http.client
    import threading

    from fiscalm.api import web

    (tmp_path / "index.html").write_text("<script>bootstrap()</script>")
    monkeypatch.setattr(web, "APP_OUT", tmp_path)
    monkeypatch.setenv("FISCALM_PUBLIC_URL", "https://books.example")
    monkeypatch.setenv("FISCALM_TRUST_PROXY", "1")
    monkeypatch.setenv("FISCALM_HOST", "127.0.0.1")
    monkeypatch.setenv("FISCALM_PORT", "0")
    swept = []
    monkeypatch.setattr(intake, "sweep_temps", lambda: swept.append(True))
    path = upload_links.create(ledger, "NORD", "Phone")["path"]

    original_server = web.Server

    def listener(address, handler):
        srv = original_server(address, handler)
        run = srv.serve_forever

        def exercise():
            thread = threading.Thread(target=run, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            try:
                port = srv.server_address[1]
                assert swept == [True]
                assert _req(port, "GET", "/healthz")[0] == 200
                assert post(port, path, [("photo.jpg", JPEG)])[0] == 200
                # A rebuilt export gets hashes for the newly served bytes.
                (tmp_path / "index.html").write_text("<script>changed()</script>")
                for route, expected in (
                    ("/", web.script_hashes((tmp_path / "index.html").read_bytes())),
                    (path, "default-src 'none'; frame-ancestors 'none'"),
                ):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    conn.request("GET", route, headers={"Host": "books.example"})
                    response = conn.getresponse()
                    assert response.status == 200
                    policies = response.headers.get_all("Content-Security-Policy")
                    assert len(policies) == 1
                    assert expected in policies[0]
                    if route == path:
                        assert "script-src" not in policies[0]
                    assert response.headers["Referrer-Policy"] == "no-referrer"
                    assert response.headers["X-Frame-Options"] == "DENY"
                    response.read()
                    conn.close()
            finally:
                srv.shutdown()
                thread.join()
                srv.server_close()

        srv.serve_forever = exercise
        return srv

    monkeypatch.setattr(web, "Server", listener)
    web.serve()


def test_upload_trusted_proxy_origin(ledger, server, monkeypatch):
    path = upload_links.create(ledger, "NORD", "Phone")["path"]
    headers = {
        "Origin": "https://books.example",
        "X-Forwarded-Host": "books.example",
        "X-Forwarded-Proto": "https",
    }
    assert post(server, path, [("photo.jpg", JPEG)], **(headers | {"X-Forwarded-Proto": None}))[0] == 403
    assert post(server, path, [("photo.jpg", JPEG)], **headers)[0] == 200
    for overrides in (
        {"X-Forwarded-Proto": "http"},
        {"Origin": "https://other.example"},
        {"Origin": "https://receipts.example/path"},
        {"Origin": "https://receipts.example?q=1"},
        {"Origin": "https://receipts.example#fragment"},
        {"Origin": ""},
        {"Origin": "null"},
        {"Origin": "http://["},
        {"Sec-Fetch-Site": "cross-site"},
    ):
        assert post(server, path, [("photo.jpg", JPEG)], **(headers | overrides))[0] == 403


def card_debit(ledger, co="NORD", n=1, direction="debit"):
    t = statements.Tx(
        date(2026, 10, 6), "POS", f"Plata {n}", direction, Decimal("86.40"), "RON", "", ref=f"P{n}", card_last4="1234"
    )
    ledger.record_statement(statements.Statement(co, None, None, [statements.Account("x", "RON", [t])]))
    key = statements.tx_key(t)
    assert ledger.card_owner(co, "1234") or ledger.assign_card(co, key, co)
    return key


def explanation(ledger, key):
    view = transactions.view(ledger, companies.get("NORD"), date(2026, 10, 27), settlements=[], ambiguous=[], live=True)
    return next(r for r in view["rows"] if r["id"] == key)["explanation"]


def test_a_bon_uploaded_from_a_card_payment_explains_it_once(ledger, server, home, monkeypatch):
    key, sha, seen = card_debit(ledger), hashlib.sha256(JPEG).hexdigest(), []
    name = links.receipt

    def receipt(*args):  # a reader another upload asked for, on a connection of its own: it would fill the bon itself
        with contextlib.closing(Ledger(readonly=True)) as L:
            seen.append(L.document(sha))
        return name(*args)

    monkeypatch.setattr(links, "receipt", receipt)
    code, body = member_post(server, "co=NORD&tx=" + key, [("photo.jpg", JPEG)])
    assert code == 200 and body == {"ok": True, "files": [{"sha": sha, "duplicate": False}]}
    assert seen == [None] and (home / "state/uploads.request").exists()  # read only once it is linked
    doc = ledger.document(sha)
    assert (doc["month"], doc["doc_date"], doc["amount"], doc["currency"], doc["card_last4"]) == (
        "2026-10",
        "2026-10-06",
        "86.40",
        "RON",
        "1234",
    )
    said = explanation(ledger, key)
    assert said["kind"] == "receipt" and said["document"] == sha
    assert [d["held"] for d in api.state(ledger, "NORD")["documents"]] == [False]
    assert [d["sha"] for d in pack.pending_docs(ledger, "NORD", "2026-10")] == [sha]
    # trusted ingestion of the same bytes never takes over a linked bon: no second match, no undo over its data
    (home / "trusted.jpg").write_bytes(JPEG)
    monkeypatch.setattr(docs, "inspect", lambda path: docs.Evidence(str(path), mentions=["STUDIO9"]))
    took = docs.add_receipt(ledger, "STUDIO9", home / "trusted.jpg", month="2026-11", source="manual", amount="90.00")
    assert (took["status"], took["company"], took["month"]) == ("duplicate", "NORD", "2026-10")
    kept = ledger.document(sha)
    assert (kept["amount"], kept["company"], kept["source"]) == ("86.40", "NORD", "upload:user:u_member")
    assert recon._receipts(ledger, "NORD") == [] and not ledger.get_meta("upload-takeover:" + sha)
    # one debit, one bon: a second one is refused before anything is stored
    assert member_post(server, "co=NORD&tx=" + key, [("other.png", PNG)])[0] == 409
    assert not ledger.document(hashlib.sha256(PNG).hexdigest())
    monkeypatch.setattr(links, "receipt_allowed", lambda *a: None)  # or explained while the file was on its way: kept
    assert member_post(server, "co=NORD&tx=" + key, [("other.png", PNG)])[0] == 409
    assert ledger.document(hashlib.sha256(PNG).hexdigest())["amount"] is None
    # an undo gives the bon back as it came: no data of its own, out of the pack again
    links.unlink(ledger, "NORD", key, said["link"]["id"])
    assert ledger.document(sha)["amount"] is None and pack.pending_docs(ledger, "NORD", "2026-10") == []


def test_a_bon_named_for_its_card_debit_keeps_the_part_vouchers_paid(ledger, server, monkeypatch):
    key = card_debit(ledger)  # 86.40 by card: the bon takes it, then its reading shows vouchers paid 50.00 more
    assert member_post(server, "co=NORD&tx=" + key, [("photo.jpg", JPEG)])[0] == 200
    sha = hashlib.sha256(JPEG).hexdigest()
    with ledger.tx() as db:
        db.execute("UPDATE receipt_uploads SET uploaded_at='2026-10-07T09:00:00' WHERE sha=?", (sha,))
    reading(ledger, monkeypatch, payment="mixed", total="136.40", card_amount="86.40", voucher_amount="50.00")
    with monkeypatch.context() as stopped:  # the tick stops after saving the reading: the next one applies it
        stopped.setattr(receipt_header, "apply", lambda L, sha: False)
        receipt_header.extract_pending(ledger)
    receipt_header.extract_pending(ledger)
    doc = ledger.document(sha)
    assert (doc["amount"], doc["card_amount"]) == ("136.40", "86.40")  # the whole expense goes in the pack
    (shown,) = api.state(ledger, "NORD")["documents"]
    assert (shown["amount"], shown["card_amount"], shown["voucher_amount"]) == ("136.40", "86.40", "50.00")
    said = explanation(ledger, key)
    assert said["document"] == sha
    with ledger.tx() as db:  # closed before documents.card_amount existed: undo still gives the bon back
        prior = json.loads(db.execute("SELECT prior FROM tx_link_items WHERE tx_key=?", (key,)).fetchone()[0])
        prior.pop("card_amount")
        db.execute("UPDATE tx_link_items SET prior=? WHERE tx_key=?", (json.dumps(prior), key))
    links.unlink(ledger, "NORD", key, said["link"]["id"])
    assert ledger.document(sha)["amount"] is None


@pytest.mark.parametrize("case", ["other firm", "credit", "two files", "bon of another debit"])
def test_a_bon_for_a_debit_it_cannot_explain_is_refused(ledger, server, case):
    first = card_debit(ledger)
    assert member_post(server, "co=NORD&tx=" + first, [("photo.jpg", JPEG)])[0] == 200
    key, files = {
        "other firm": (lambda: card_debit(ledger, "STUDIO9", 2), [("x.png", PNG)]),
        "credit": (lambda: card_debit(ledger, n=3, direction="credit"), [("x.png", PNG)]),
        "two files": (lambda: card_debit(ledger, n=4), [("x.png", PNG), ("y.png", PNG + b"2")]),
        "bon of another debit": (lambda: card_debit(ledger, n=5), [("again.jpg", JPEG)]),
    }[case]
    code, _ = member_post(server, "co=NORD&tx=" + key(), files)
    assert code == (400 if case == "two files" else 409)
    assert not ledger.document(hashlib.sha256(PNG).hexdigest())
    assert ledger.linked_receipts("NORD") == {hashlib.sha256(JPEG).hexdigest()}  # the first bon is not moved
    assert explanation(ledger, first)["document"] == hashlib.sha256(JPEG).hexdigest()


def test_a_bon_already_uploaded_is_named_for_its_card_payment(ledger):
    key = card_debit(ledger)
    (stored,) = intake.accept_member(ledger, intake.member("NORD", "u_member"), [("jpg", JPEG)])

    def offered(co="NORD"):
        full = api.state(ledger, co)
        return [
            d["id"]
            for d in transaction_choices.project(full, {"id": key, "collection": "receipts"})["pages"]["receipts"][
                "data"
            ]
        ]

    (foreign,) = intake.accept_member(ledger, intake.member("STUDIO9", "u_member"), [("png", PNG)])
    assert offered() == [stored["sha"]]  # never another firm's file
    assert not actions.act("tx-receipt", "NORD", {"tx": key, "id": foreign["sha"]})["ok"]
    body = {"tx": key, "id": stored["sha"]}
    assert not actions.act("tx-receipt", "STUDIO9", body)["ok"]  # another firm's debit
    assert actions.act("tx-receipt", "NORD", body)["ok"]
    assert explanation(ledger, key)["document"] == stored["sha"] and offered() == []
    assert not actions.act("tx-receipt", "NORD", body)["ok"]  # one debit, one bon


@pytest.mark.parametrize(
    "day, fields, offered",
    [
        ("2026-10-07", None, True),  # not read yet: it may be any purchase made before it
        ("2026-09-20", None, False),  # uploaded before this purchase could have been made
        ("2026-10-07", {}, True),
        ("2026-10-07", {"total": "471.00"}, False),  # another purchase
        ("2026-10-07", {"total": "106.40", "payment": "mixed"}, True),  # vouchers may have paid the rest
        ("2026-10-07", {"total": "56.40", "payment": "mixed"}, False),
        ("2026-10-08", {"total": "106.40", "payment": "mixed", "issue_date": "2026-10-07"}, False),  # after the debit
        ("2026-10-07", {"payment": "cash", "card_last4": ""}, False),  # the same amount, but no card paid it
        ("2026-10-07", {"payment": "voucher", "card_last4": ""}, False),
        ("2026-10-07", {"payment": "mixed"}, False),  # nor all of it
        ("2026-10-07", {"total": "90.00", "card_amount": "40.00", "voucher_amount": "50.00"}, False),
        ("2026-10-07", {"total": "106.40", "card_amount": "86.40", "voucher_amount": "20.00"}, True),
        (
            "2026-10-07",
            {"total": "106.40", "card_amount": "86,40", "voucher_amount": "50.00"},
            False,
        ),  # card part refused
        ("2026-10-07", {"total": "126.40", "card_amount": "86,40", "voucher_amount": "20.00"}, True),
        (
            "2026-10-07",
            {"total": "106.40", "card_amount": "86.40", "voucher_amount": "20.00", "currency": "EUR"},
            False,
        ),
        ("2026-10-07", {"currency": "EUR"}, False),
        ("2026-12-07", {"issue_date": "2026-12-06"}, False),
        ("2026-10-07", {"card_last4": "4321"}, False),  # paid with another card of the firm
        ("2026-10-07", {"card_last4": "9876"}, True),  # a card nobody knows: a phone's own number
    ],
)
def test_only_an_upload_that_can_be_a_debits_bon_is_offered_for_it(ledger, monkeypatch, day, fields, offered):
    key = card_debit(ledger)
    other_card(ledger, "4321", "NORD")
    if fields is not None:  # read, but billed to a firm that is none of ours: it fills nothing on its own
        reading(ledger, monkeypatch, **({"buyer_name": "Alt Client SRL"} | fields))
    sha = uploaded(ledger, day=day)
    receipt_header.extract_pending(ledger)
    pages = transaction_choices.project(api.state(ledger, "NORD"), {"id": key, "collection": "receipts"})["pages"]
    assert [d["id"] for d in pages["receipts"]["data"]] == ([sha] if offered else [])
    if not offered:  # nor linked by hand from a page opened before it was read
        assert "alt fel de plată" in actions.act("tx-receipt", "NORD", {"tx": key, "id": sha})["message"]
    if fields == {}:  # named by what was read, its own fields still empty
        d = pages["receipts"]["data"][0]
        read = {"vendor": "Benzinaria Exemplu", "date": "2026-10-06", "amount": "86.40", "currency": "RON"}
        read |= {"payment": "card", "card_amount": None, "voucher_amount": None, "card": "1234"}
        assert d["upload"] == {"uploaded": day, "read": read} and d["amount"] is None


def test_a_debit_with_no_original_amount_takes_no_bon(ledger):
    t = statements.Tx(
        date(2026, 10, 6),
        "POS",
        "Plata",
        "debit",
        Decimal("42.00"),
        "RON",
        "",
        ref="Z",
        card_last4="1234",
        orig_amount=Decimal("0.00"),
        orig_currency="EUR",
    )
    ledger.record_statement(statements.Statement("NORD", None, None, [statements.Account("x", "RON", [t])]))
    key = statements.tx_key(t)
    ledger.card_owner("NORD", "1234") or ledger.assign_card("NORD", key, "NORD")
    (stored,) = intake.accept_member(ledger, intake.member("NORD", "u_member"), [("jpg", JPEG)])
    assert not actions.act("tx-receipt", "NORD", {"tx": key, "id": stored["sha"]})["ok"]
    assert ledger.document(stored["sha"])["amount"] is None and not ledger.linked_receipts("NORD")


def test_two_connections_naming_one_bon_for_two_debits_have_one_winner(ledger):
    keys = [card_debit(ledger, n=n) for n in (1, 2)]
    (stored,) = intake.accept_member(ledger, intake.member("NORD", "u_member"), [("jpg", JPEG)])

    def attempt(key):
        L = Ledger()
        try:
            return links.receipt(L, "NORD", key, stored["sha"])["tx"]
        except LinkRefused:
            return None
        finally:
            L.close()

    with ThreadPoolExecutor(2) as pool:
        won = [k for k in pool.map(attempt, keys) if k]
    assert len(won) == 1 and ledger.linked_receipts("NORD") == {stored["sha"]}


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Buyer: Atelier Nord SRL\nCUI: 11111111", "NORD"),
        ("Buyer: CUI RO11111111", "NORD"),
        ("Client: Atelier Nord", "NORD"),
        ("Buyer: Atelier Nord SRL\nBuyer: Studio 9 SRL", None),
        ("Bon fiscal\nTOTAL 10.00 RON", None),
        ("", None),
        ("Seller: Atelier Nord SRL", None),
    ],
)
def test_all_firms_assignment(ledger, home, monkeypatch, text, expected):
    token = upload_links.create(ledger, "ALL", "Phone")["path"][3:]
    pdf = b"%PDF-example"
    sha = intake.accept(ledger, token, [("pdf", pdf)])[0]["sha"]
    monkeypatch.setattr(invoices, "pdf_text", lambda data: text)
    upload_assignment.process_pending(ledger)
    doc = ledger.document(sha)
    assert doc["company"] == (expected or "ALL")
    if expected:
        assert "/NORD/documents/inbox/" in doc["path"]
        assert not upload_assignment.questions(ledger)
        assert api.read_doc(ledger, "NORD", sha)[1] == pdf
    else:
        question = upload_assignment.questions(ledger)[0]
        assert question["key"] == sha
        assert set(question["companies"]) == {"NORD", "STUDIO9"}
        assert upload_assignment.pending_file(ledger, sha)[1] == pdf
        opened = lists.detail(ledger, "ALL", {"kind": "mail", "id": sha})["state"]
        assert opened["co"] == "NORD" and opened["to_check"][0]["key"] == sha
        result = actions.act("upload-assign", "NORD", {"key": sha, "who": "STUDIO9"})
        assert result["ok"]
        with pytest.raises(api_v1.Error) as gone:
            lists.detail(ledger, "ALL", {"kind": "mail", "id": sha})
        assert gone.value.status == 404
        assert ledger.document(sha)["company"] == "STUDIO9"
        assert api.read_doc(ledger, "STUDIO9", sha)[1] == pdf
        assert not upload_assignment.assign(ledger, sha, "NORD")
        assert not upload_assignment.pending_file(ledger, sha)


def test_staged_upload_path_confinement(ledger, home):

    token = upload_links.create(ledger, "ALL", "Phone")["path"][3:]
    sha = intake.accept(ledger, token, [("jpg", JPEG)])[0]["sha"]
    original = ledger.document(sha)["path"]
    outside = home / "outside.jpg"
    outside.write_bytes(JPEG)
    with ledger.tx() as db:
        db.execute("UPDATE documents SET path=? WHERE sha=?", (str(outside), sha))
    assert not upload_assignment.pending_file(ledger, sha)
    assert not upload_assignment.assign(ledger, sha, "NORD")
    with ledger.tx() as db:
        db.execute("UPDATE documents SET path=? WHERE sha=?", (original, sha))
    target = home / "NORD" / "documents"
    target.parent.mkdir(exist_ok=True)
    target.symlink_to(home / "ALL" / "documents", target_is_directory=True)
    with pytest.raises(intake.Refused):
        upload_assignment.assign(ledger, sha, "NORD")


def test_assignment_race(ledger):

    token = upload_links.create(ledger, "ALL", "Phone")["path"][3:]
    sha = intake.accept(ledger, token, [("jpg", JPEG)])[0]["sha"]

    def assign(co):
        with closing(Ledger()) as other:
            return upload_assignment.assign(other, sha, co)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(assign, ["NORD", "STUDIO9"]))
    assert sorted(results) == [False, True]


def test_staged_upload_in_backup(ledger, home):

    token = upload_links.create(ledger, "ALL", "Phone")["path"][3:]
    sha = intake.accept(ledger, token, [("jpg", JPEG)])[0]["sha"]
    archive = backup.create(home.parent / (home.name + "-backup.zip"))
    with zipfile.ZipFile(archive) as stored:
        matches = [n for n in stored.namelist() if n.endswith(sha + ".jpg")]
        assert len(matches) == 1 and matches[0].startswith("inbox/uploads/")
        assert stored.read(matches[0]) == JPEG


def test_shared_upload_disk_refusal_waits(ledger, monkeypatch):
    token = upload_links.create(ledger, "ALL", "Phone")["path"][3:]
    sha = intake.accept(ledger, token, [("jpg", JPEG)])[0]["sha"]
    monkeypatch.setattr(upload_assignment, "owner", lambda *args: "NORD")

    def refuse(*args):
        raise intake.Refused(507)

    monkeypatch.setattr(upload_assignment, "assign", refuse)
    upload_assignment.process_pending(ledger)
    assert (ledger.document(sha)["company"], ledger.document(sha)["issues"]) == ("ALL", '["to-check"]')  # retried


def reading(ledger, monkeypatch, fail=False, **fields):
    """The install's AI reads every upload as this receipt (ai_extract.SCHEMA); returns the pictures it was sent."""
    if not integrations.default(ledger, "ai"):
        integrations.add(
            ledger, "ai", "Local", {"provider": "openai", "base_url": "http://127.0.0.1:1/v1", "model": "t"}
        )
    answer = {
        "doc_type": "receipt",
        "buyer_name": "",
        "buyer_tax_id": "",
        "seller_name": "Benzinaria  Exemplu",
        "seller_tax_id": "RO22222222",
        "number": "0042",
        "issue_date": "2026-10-06",
        "total": "86.40",
        "currency": "RON",
        "card_last4": "1234",
        "payment": "card",
        "card_amount": "",
        "voucher_amount": "",
        "confidence": "high",
    } | fields
    sent = []

    def ask(L, system, prompt, schema, **kw):
        sent.append(kw["image"])
        if fail:
            raise ai.AIError("no answer")
        return answer

    monkeypatch.setattr(ai, "ask_json", ask)
    return sent


def uploaded(ledger, company="NORD", data=JPEG, day="2026-10-07"):
    token = upload_links.create(ledger, company, "Phone")["path"][3:]
    sha = intake.accept(ledger, token, [("jpg", data)])[0]["sha"]
    with ledger.tx() as db:  # uploaded the next day: the receipt's own date is what the pack and matchers use
        db.execute("UPDATE receipt_uploads SET uploaded_at=? WHERE sha=?", (day + "T09:00:00", sha))
    return sha


@pytest.mark.parametrize(
    "paid, fields",
    [
        ("card", {}),
        ("cash", {"card_last4": "", "payment": "cash"}),
        ("card", {"currency": ""}),  # a bon fiscal prints no currency: lei
        ("card", {"confidence": "low"}),  # the AI's doubt gates nothing
    ],
)
def test_a_read_upload_is_filled_matched_and_packed(ledger, monkeypatch, paid, fields):
    sent = reading(ledger, monkeypatch, **fields)
    sha = uploaded(ledger)
    assert pack.held_upload(ledger.document(sha), set())
    receipt_header.extract_pending(ledger)
    receipt_header.extract_pending(ledger)  # read once: a second tick asks nothing
    assert sent == [("image/jpeg", JPEG)]
    doc = ledger.document(sha)
    assert (doc["vendor"], doc["doc_date"], doc["month"]) == (
        "Benzinaria Exemplu",
        "2026-10-06",
        "2026-10",
    )
    assert (doc["amount"], doc["currency"], doc["card_last4"]) == (
        ("86.40", "RON", "1234") if paid == "card" else ("86.40", "RON", None)
    )
    assert [d["sha"] for d in pack.pending_docs(ledger, "NORD", "2026-10")] == [sha]
    said = explanation(ledger, card_debit(ledger)) or {}  # a debit of the same day and amount
    assert (said.get("kind") == "receipt" and said.get("document") == sha) is (paid == "card")  # cash explains no debit


@pytest.mark.parametrize(
    "fields",
    [
        {"currency": "", "seller_tax_id": "DE123456789"},  # a foreign seller's receipt without a currency
        {"currency": "", "doc_type": "invoice"},  # an invoice may be in any currency: a person gives it
        {"currency": "", "doc_type": "invoice", "buyer_tax_id": "RO11111111"},  # one that names us too
        {"currency": "", "seller_tax_id": ""},  # nothing says it is a Romanian receipt
        {"currency": "", "seller_tax_id": "B12345678"},  # a foreign id whose digits look like a CUI
        {"currency": "", "seller_tax_id": "1234567890123"},  # too long for a CUI
        {"buyer_tax_id": "RO33333333"},  # billed to the other firm
        {"buyer_tax_id": "RO44444444"},  # billed to a company that is none of the firms
        {"issue_date": "2026-10-08"},  # after its upload
        {"issue_date": "2025-09-30"},  # more than a year before it
        {"total": ""},
        {"currency": "XYZ"},
        {"doc_type": "proforma"},
        {"buyer_name": "Alt Client SRL"},  # a named buyer that is none of the firms
        {"seller_tax_id": "RO11111111"},  # the firm's own sale
        {"fail": True},  # no answer: asked again, TRIES times in all
    ],
)
def test_a_doubtful_reading_fills_nothing_and_is_asked_again_only_when_refused(ledger, monkeypatch, fields):
    sent = reading(ledger, monkeypatch, **fields)
    sha = uploaded(ledger)
    for _ in range(receipt_header.TRIES + 1):
        receipt_header.extract_pending(ledger)
    doc = ledger.document(sha)
    header = json.loads(
        ledger.db.execute("SELECT header FROM receipt_headers WHERE sha=?", (sha,)).fetchone()[0] or "null"
    )
    assert len(sent) == (1 if header and not header["rejected"] else receipt_header.TRIES)
    assert doc["amount"] is None and doc["doc_date"] is None
    assert pack.pending_docs(ledger, "NORD", "2026-11") == [] and recon._receipts(ledger, "NORD") == []


@pytest.mark.parametrize(
    "provider, cli, reason",
    [
        (None, [""], "no_ai"),
        ("claude-cli", ["not_logged_in"], "ai_unavailable"),
        ("claude-cli", ["ready", "not_logged_in"], "ai_unavailable"),  # logged out between the tick's checks
        ("claude-cli", ["ready", "not_logged_in", "ready", "not_logged_in"], "ai_unavailable"),  # flapping
    ],
)
def test_an_ai_that_cannot_answer_reads_nothing_and_says_why(ledger, monkeypatch, provider, cli, reason):
    for request in ("_cli", "_codex", "_anthropic", "_openai"):
        monkeypatch.setattr(ai, request, lambda *a, **kw: pytest.fail("unavailable AI called"))
    states = iter(cli)
    monkeypatch.setattr(ai, "cli_status", lambda kind: next(states, cli[-1]))
    if provider:
        integrations.add(ledger, "ai", "Personal", {"provider": provider})
    sha, refused = uploaded(ledger), uploaded(ledger, data=JPEG + b"refused")
    ledger.claim_reading(refused, 0)  # read and refused earlier: no configuration reads it again
    ledger.save_receipt_header(refused, "{}", 1)
    for _ in range(receipt_header.TRIES + 1):
        receipt_header.extract_pending(ledger)  # no try used: the upload is read once the configuration can
    assert not ledger.db.execute("SELECT 1 FROM receipt_headers WHERE sha=?", (sha,)).fetchone()
    unread = {d["id"]: d["unread"] for d in api._documents(ledger, "NORD")}
    assert (unread[sha], unread[refused]) == (reason, "unreadable")
    if provider:  # logged in again: the next tick reads it, and the reason goes
        sent = reading(ledger, monkeypatch)
        monkeypatch.setattr(ai, "cli_status", lambda kind: "ready")
        receipt_header.extract_pending(ledger)
        assert len(sent) == 1 and ledger.document(sha)["amount"] == "86.40"
        assert receipt_header.unread_reason(ledger) is None


@pytest.mark.parametrize(
    "fields, expected",
    [
        ({"buyer_tax_id": "RO11111111"}, "NORD"),
        ({"buyer_tax_id": "RO33333333"}, "STUDIO9"),
        ({"buyer_tax_id": ""}, "ALL"),
        ({"buyer_tax_id": "RO11111111", "confidence": "low"}, "ALL"),  # a doubtful reading never moves an upload
        ({"buyer_tax_id": "RO11111111", "buyer_name": "Alt Client SRL"}, "ALL"),  # id and name disagree
    ],
)
def test_an_install_wide_upload_goes_to_the_firm_its_reading_names(ledger, monkeypatch, fields, expected):
    reading(ledger, monkeypatch, **fields)
    sha = uploaded(ledger, "ALL")
    upload_assignment.process_pending(ledger)  # an upload waits for its reading before a person is asked
    assert ledger.document(sha)["issues"] == '["to-check"]' and upload_assignment.questions(ledger) == []
    receipt_header.extract_pending(ledger)
    upload_assignment.process_pending(ledger)
    doc = ledger.document(sha)
    assert doc["company"] == expected
    assert doc["amount"] == ("86.40" if expected != "ALL" else None)
    assert [q["key"] for q in upload_assignment.questions(ledger)] == ([sha] if expected == "ALL" else [])


def test_an_upload_is_read_by_its_bytes_and_no_reading_is_never_final(ledger, monkeypatch):
    sent = reading(ledger, monkeypatch)
    sha, gone = uploaded(ledger), uploaded(ledger, data=JPEG + b"gone")
    stored = Path(ledger.document(sha)["path"])
    bare = stored.rename(stored.with_suffix(""))  # stored without an extension, as an upload once was
    Path(ledger.document(gone)["path"]).unlink()
    with ledger.tx() as db:
        db.execute("UPDATE documents SET path=? WHERE sha=?", (str(bare), sha))
    receipt_header.extract_pending(ledger)
    doc = ledger.document(sha)
    assert sent == [("image/jpeg", JPEG)] and (doc["amount"], doc["issues"]) == ("86.40", "[]")  # nothing left to check
    assert pack.member_name(doc, companies.get("NORD", L=ledger), set(), JPEG).endswith("_86.40RON.jpg")
    kept = ledger.db.execute("SELECT header, tries FROM receipt_headers WHERE sha=?", (gone,)).fetchone()
    assert tuple(kept) == (None, 1)  # a file nobody could show the AI is tried again, not kept as read
    with pytest.raises(intake.Refused):  # and a file whose type was never read is not stored at all
        intake.accept(ledger, upload_links.create(ledger, "NORD", "Phone")["path"][3:], [("", JPEG + b"untyped")])


def test_an_upload_nothing_reads_is_counted_raised_and_completed_by_a_person(ledger, monkeypatch):
    monkeypatch.setattr(upload_links, "timestamp", lambda: "2026-12-15T09:00:00+00:00")  # files an upload by month
    monkeypatch.setattr(api, "clock", lambda: datetime(2026, 12, 15))
    sha = uploaded(ledger)  # no AI integration: nothing will read it
    state = api.state(ledger, "NORD")
    (shown,) = state["documents"]
    assert (shown["held"], shown["unread"], shown["can_correct"]) == (True, "no_ai", True)
    assert pack.held(ledger, "NORD", "2026-12") == 1 and pack.pending_docs(ledger, "NORD", "2026-12") == []
    assert next(r["held"] for r in state["reports"] if r["month"] == shown["month"]) == 1
    assert "NORDdoc" + sha in [key for key, _, _ in tasks.references(state)]
    with pytest.raises(ValueError):  # an upload has no day of its own: the person gives it
        docs.correct(ledger, "NORD", sha, "86.40", "RON", "", "", "user synthetic")
    gone = uploaded(ledger, data=JPEG + b"gone")
    Path(ledger.document(gone)["path"]).write_bytes(b"other bytes")  # not its own bytes: nothing to send
    with pytest.raises(ValueError):
        docs.correct(ledger, "NORD", gone, "86.40", "RON", "2026-10-06", "", "user synthetic")
    Path(ledger.document(gone)["path"]).unlink()  # its file gone: still held, and no task a person could complete
    assert pack.held(ledger, "NORD", "2026-12") == 2
    assert "NORDdoc" + gone not in [key for key, _, _ in tasks.references(api.state(ledger, "NORD"))]
    debit = card_debit(ledger)  # a card payment of the day and amount about to be typed
    docs.correct(ledger, "NORD", sha, "86.40", "RON", "2026-10-06", "", "user synthetic")
    state = api.state(ledger, "NORD")
    assert pack.held(ledger, "NORD", "2026-12") == 1 and ledger.document(sha)["issues"] == "[]"
    assert [d["sha"] for d in pack.pending_docs(ledger, "NORD", "2026-10")] == [sha]
    assert "NORDdoc" + sha not in [key for key, _, _ in tasks.references(state)]
    view = transactions.view(ledger, companies.get("NORD"), date(2026, 10, 27), settlements=[], ambiguous=[], live=True)
    row = next(r for r in view["rows"] if r["id"] == debit)  # typed data proposes, it never explains
    assert row["explanation"] is None and row["proposal"] == {"kind": "receipt", "document": sha}


@pytest.mark.parametrize("column, value", [("card_amount", "36.40"), ("efactura_id", "3001")])
def test_a_read_upload_tied_to_its_card_part_or_an_invoice_is_not_retyped(ledger, monkeypatch, column, value):
    reading(ledger, monkeypatch)
    sha = uploaded(ledger)
    receipt_header.extract_pending(ledger)
    with ledger.tx() as db:  # vouchers paid the rest, or the reading found its e-Factura invoice
        db.execute(f"UPDATE documents SET {column}=? WHERE sha=?", (value, sha))
    assert not next(d for d in api.state(ledger, "NORD")["documents"] if d["id"] == sha)["can_correct"]
    with pytest.raises(ValueError):
        docs.correct(ledger, "NORD", sha, "30.00", "RON", "", "", "user synthetic")
    assert ledger.document(sha)["amount"] == "86.40"


@pytest.mark.parametrize(
    "fields, copy",
    [
        ({}, True),  # the invoice itself, photographed
        ({"currency": ""}, True),  # its currency unread: still that invoice, nothing for a person to complete
        ({"number": "SER AT 1311"}, True),  # the paper prints the series the e-Factura leaves out
        ({"number": "2026-AT-1311"}, False),  # a year or a branch before it is another number, not a series
        ({"number": "SER\uff12 AT 1311"}, False),  # a series with a digit in it, whatever sign writes it
        ({"number": "SER AT 1311", "invoice": "AT-1311\uff12"}, False),  # nor is a digit of the e-Factura's dropped
        ({"number": "AT-1312"}, False),  # another number
        ({"number": "A-T1311"}, False),  # the same signs grouped otherwise: another number
        ({"tax_id": ""}, False),  # the invoice was kept without its whole tax id: never guessed from digits
        ({"joined": True}, False),  # its receipt joined it (same_invoice): marking it would hide the receipt too
        ({"total": "87.40"}, False),
        ({"doc_type": "receipt"}, False),  # a receipt of that purchase is proof of payment, not the invoice again
        ({"seller_tax_id": "DE22222222"}, False),  # a foreign id with the same digits is another supplier
        ({"buyer_name": "Alt Client SRL"}, False),  # billed to someone who is none of the firms
        ({"imported": True}, False),  # an invoice a history import brought: nobody knows the accountant has it
    ],
)
def test_an_uploaded_copy_of_an_efactura_invoice_is_never_packed_nor_explains_a_debit(
    ledger, monkeypatch, fields, copy
):
    number = fields.pop("invoice", "AT-1311")
    _ef(ledger, "901", "NORD", "Benzinaria Exemplu SRL", "RO22222222", number, date(2026, 10, 6), None, "86.40")
    assert ledger.mark_efactura_paid("901", "statement: synthetic", "synthetic-debit")  # paid: no receipt may take it
    whole = fields.pop("tax_id", "RO22222222")
    ledger.db.execute("UPDATE efactura SET supplier_tax_id=? WHERE message_id='901'", (whole,))
    if fields.pop("imported", False):
        ledger.db.execute("UPDATE efactura SET upload_id='history-import' WHERE message_id='901'")
    ledger.db.commit()
    reading(ledger, monkeypatch, **({"doc_type": "invoice", "number": "AT 1311"} | fields))
    joined = fields.pop("joined", False)
    sha = uploaded(ledger)
    receipt_header.extract_pending(ledger)
    if joined:
        ledger.add_document("bon", "NORD", "2026-10", "receipt", ledger.document(sha)["path"])
        ledger.db.execute("UPDATE documents SET same_as=? WHERE sha='bon'", (sha,))
        ledger.db.commit()
    receipt_invoice.associate(ledger, date(2026, 10, 27))
    shown = next(d for d in api.state(ledger, "NORD")["documents"] if d["id"] == sha)
    # the copy points at its invoice, but is never its receipt (the expense pairing keeps the invoice's own bon)
    assert (shown["copy_of"], shown["invoice"]) == ("901" if copy else None, None)
    unreadable = not fields.get("currency", "RON") or "buyer_name" in fields  # such a reading fills nothing
    assert shown["held"] is (unreadable and not copy)
    packed = [d["sha"] for d in pack.pending_docs(ledger, "NORD", "2026-12")]
    assert (sha in packed, sha in [d["sha"] for d in recon._receipts(ledger, "NORD")]) == (
        (not copy and not unreadable,) * 2
    )
    assert ledger.efactura("901")["paid_tx"] == "synthetic-debit"  # marking a copy pays and reserves nothing
    if copy:
        receipt_header.apply(ledger, sha)  # a reading that fills it later keeps the mark
        assert invoice_copy(ledger.document(sha)) == "901"
        with pytest.raises(LinkRefused):  # nobody's bon: no debit is explained with it by hand either
            links.receipt(ledger, "NORD", card_debit(ledger), sha, "user synthetic")
        docs.correct(ledger, "NORD", sha, "86.40", "RON", "2026-10-06", "", "user synthetic")  # a person's data rules
        receipt_invoice.associate(ledger, date(2026, 10, 27))
        assert ledger.document(sha)["issues"] == "[]" and sha in [
            d["sha"] for d in pack.pending_docs(ledger, "NORD", "2026-12")
        ]


def test_a_stored_reading_left_unfilled_fills_on_the_next_tick_without_asking(ledger, monkeypatch):
    sha = uploaded(ledger)
    header = {"doc_type": "receipt", "confident": False, "currency": "", "rejected": [], "printed": {}}
    header |= {"buyer": "", "seller": "", "buyer_name": "", "buyer_tax_id": "", "seller_name": "Benzinaria Exemplu"}
    header |= {"seller_tax_id": "RO22222222", "issue_date": "2026-10-06", "total": "86.40", "card_last4": "1234"}
    ledger.claim_reading(sha, 0)
    ledger.save_receipt_header(sha, json.dumps(header), 1)  # read by an earlier version, which filled nothing
    monkeypatch.setattr(ai, "ask_json", lambda *a, **kw: pytest.fail("a stored reading is not asked again"))
    receipt_header.extract_pending(ledger)
    assert (ledger.document(sha)["amount"], ledger.document(sha)["currency"]) == ("86.40", "RON")


def test_a_reading_with_a_refused_field_is_made_again_and_kept_when_it_passes(ledger, monkeypatch):
    split = {"payment": "mixed", "voucher_amount": "50.00", "total": "90.00"}
    reading(ledger, monkeypatch, card_amount="40,00", **split)  # not as asked: the field is refused
    sha = uploaded(ledger)
    receipt_header.extract_pending(ledger)
    shown = next(d for d in api.state(ledger, "NORD")["documents"] if d["id"] == sha)
    assert (shown["amount"], shown["unread"]) == (None, None)  # still being read: nothing for a person to do yet
    reading(ledger, monkeypatch, fail=True)
    receipt_header.extract_pending(ledger)  # no answer takes nothing away from the reading there is
    assert receipt_header.unfilled(ledger, "NORD")[sha]["read"]["amount"] == "90.00"
    sent = reading(ledger, monkeypatch, card_amount="40.00", **split)
    receipt_header.extract_pending(ledger)
    receipt_header.extract_pending(ledger)
    doc = ledger.document(sha)
    assert (doc["amount"], doc["card_amount"], len(sent)) == ("90.00", "40.00", 1)


SPLIT = {"total": "90.00", "card_amount": "40,00", "voucher_amount": "50.00"}  # the card part not as asked: refused


@pytest.mark.parametrize(
    "first, again",
    [
        ({"payment": "cash"}, {"payment": "card"}),
        ({"payment": "cash"}, {"payment": ""}),  # a fact left out now is taken back too
        ({}, {"total": "68.40"}),
        ({}, {"card_last4": "4321"}),
        ({"buyer_name": "Alt Client SRL"}, {"buyer_name": ""}),
        ({"buyer_name": "Alt Client SRL"}, {"buyer_name": "", "buyer_tax_id": "RO11111111"}),  # never half of each
        ({"seller_tax_id": ""}, {"seller_name": "Alt Magazin SRL", "seller_tax_id": "RO7001"}),  # another shop
        (SPLIT, {"card_amount": "", "voucher_amount": ""}),  # vouchers paid a part: not all of it by card
        (SPLIT, {"card_amount": "70.00", "voucher_amount": "20.00"}),  # adds up, but it isn't what was read
    ],
)
def test_a_second_reading_that_takes_back_a_fact_replaces_nothing(ledger, monkeypatch, first, again):
    first = first if first is SPLIT else first | {"issue_date": "06.10"}  # not as asked: refused, the rest accepted
    reading(ledger, monkeypatch, **first)
    sha = uploaded(ledger)
    receipt_header.extract_pending(ledger)
    kept = ledger.db.execute("SELECT header FROM receipt_headers WHERE sha=?", (sha,)).fetchone()[0]
    reading(ledger, monkeypatch, **(first | {"issue_date": "2026-10-06"} | again))
    receipt_header.extract_pending(ledger)
    after = ledger.db.execute("SELECT header, tries FROM receipt_headers WHERE sha=?", (sha,)).fetchone()
    assert tuple(after) == (kept, 2) and ledger.document(sha)["amount"] is None


@pytest.mark.parametrize("read", [receipt_header.extract_pending, lambda L: cli.cmd_doc_read(None, L)])
def test_only_one_process_reads_at_a_time(ledger, monkeypatch, read):
    sent = reading(ledger, monkeypatch, buyer_name="Alt Client SRL", payment="cash", issue_date="06.10")
    sha = uploaded(ledger)
    ask = ai.ask_json

    def meanwhile(*a, **kw):  # another tick runs while this request waits: its answer would hide this one's facts
        other = Ledger(ledger.path)
        try:
            receipt_header.extract_pending(other)
        finally:
            other.close()
        return ask(*a, **kw)

    monkeypatch.setattr(ai, "ask_json", meanwhile)
    read(ledger)
    row = ledger.db.execute("SELECT header, tries FROM receipt_headers WHERE sha=?", (sha,)).fetchone()
    assert (len(sent), row["tries"], json.loads(row["header"])["payment"]) == (1, 1, "cash")
    for _ in range(receipt_header.TRIES + 1):
        receipt_header.extract_pending(ledger)
    assert len(sent) == receipt_header.TRIES


def test_two_connections_reading_one_upload_fill_it_once(ledger, monkeypatch):
    sha = uploaded(ledger)
    found = {"vendor": "Shop", "doc_date": "2026-10-06", "amount": "86.40", "currency": "RON"}
    found |= {"card_last4": None, "card_amount": None}

    def attempt(_):
        L = Ledger(ledger.path)
        try:
            asked = L.claim_reading(sha, 0)  # counted before the request: the other worker makes none
            return asked and L.save_receipt_header(sha, "{}", 1), L.fill_upload(sha, "NORD", found)
        finally:
            L.close()

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, range(2)))
    assert sorted(r[0] for r in results) == [False, True] and sorted(r[1] for r in results) == [False, True]
    assert not ledger.fill_upload(sha, "STUDIO9", found)


@pytest.mark.parametrize("company", ["ALL", "STUDIO9"])
@pytest.mark.parametrize(
    "printed",
    [
        "Buyer: Atelier Nord SRL\nCUI: 11111111",  # another firm is the buyer
        "Seller: Studio 9 SRL\nCUI: 33333333",  # the read buyer is the seller
        "Ship to: Studio 9 SRL\nCUI: 33333333",  # the read buyer is only a delivery address
    ],
)
def test_a_reading_the_pdf_contradicts_fills_and_assigns_nothing(ledger, monkeypatch, printed, company):
    reading(ledger, monkeypatch)
    monkeypatch.setattr(invoices, "pdf_text", lambda data: printed)
    said = ai_extract.Extraction(
        "receipt", "STUDIO9", "", "", "RO33333333", "", "", "", "2026-10-06", "86.40", "RON", "", True
    )
    monkeypatch.setattr(ai_extract, "extract", lambda *a, **kw: said)  # the AI swapped the parties
    token = upload_links.create(ledger, company, "Phone")["path"][3:]
    sha = intake.accept(ledger, token, [("pdf", b"%PDF-example")])[0]["sha"]
    with ledger.tx() as db:
        db.execute("UPDATE receipt_uploads SET uploaded_at='2026-10-07T09:00:00' WHERE sha=?", (sha,))
    receipt_header.extract_pending(ledger)
    upload_assignment.process_pending(ledger)
    doc = ledger.document(sha)
    assert (doc["company"], doc["amount"]) == (company, None)
    assert doc["issues"] == ('["buyer-unclear"]' if company == "ALL" else '["to-check"]')


def test_an_upload_a_person_was_asked_about_is_assigned_once_read(ledger, monkeypatch):
    sha = uploaded(ledger, "ALL")
    upload_assignment.process_pending(ledger)  # no AI yet: a photo names no buyer, a person is asked
    assert ledger.document(sha)["issues"] == '["buyer-unclear"]'
    reading(ledger, monkeypatch, buyer_tax_id="RO11111111")
    receipt_header.extract_pending(ledger)
    upload_assignment.process_pending(ledger)
    assert (ledger.document(sha)["company"], ledger.document(sha)["amount"]) == ("NORD", "86.40")


def test_a_stored_reading_fills_its_upload_after_a_stopped_tick_without_asking_again(ledger, monkeypatch):
    sent = reading(ledger, monkeypatch)
    sha = uploaded(ledger)
    monkeypatch.setattr(receipt_header, "apply", lambda L, sha: False)  # the tick stops after saving the reading
    receipt_header.extract_pending(ledger)
    monkeypatch.undo()
    monkeypatch.setattr(ai, "ask_json", lambda *a, **kw: pytest.fail("asked again"))
    receipt_header.extract_pending(ledger)
    assert len(sent) == 1 and ledger.document(sha)["amount"] == "86.40"


def test_a_new_upload_is_read_and_matched_at_once_and_retried_only_by_the_ticks(ledger, monkeypatch):
    key, sent = card_debit(ledger), reading(ledger, monkeypatch, fail=True)
    sha = uploaded(ledger)
    for _ in range(2):  # an outage: other uploads meanwhile don't use up this one's tries
        assert cli.cmd_doc_read(None, ledger) == 0
    assert len(sent) == 1
    reading(ledger, monkeypatch)
    receipt_header.extract_pending(ledger)
    assert explanation(ledger, key)["document"] == sha
    photos = [uploaded(ledger, data=JPEG + bytes([n])) for n in range(receipt_header.BATCH + 1)]
    cli.cmd_doc_read(None, ledger)
    assert all(ledger.document(photo)["amount"] for photo in photos)  # every new one, not a tick's few
    reading(ledger, monkeypatch, buyer_tax_id="RO11111111")
    shared = [uploaded(ledger, "ALL", JPEG + b"all" + bytes([n])) for n in range(receipt_header.BATCH + 1)]
    cli.cmd_doc_read(None, ledger)
    assert {ledger.document(photo)["company"] for photo in shared} == {"NORD"}  # and assigned in the same run


def test_a_scanned_pdf_is_read_from_its_first_page(ledger, monkeypatch):
    sent = reading(ledger, monkeypatch)
    monkeypatch.setattr(invoices, "pdf_text", lambda data: "")
    monkeypatch.setattr(receipt_header, "first_page_png", lambda data, dpi: b"page")
    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    sha = intake.accept(ledger, token, [("pdf", b"%PDF-scan")])[0]["sha"]
    receipt_header.extract_pending(ledger)
    assert sent == [("image/png", b"page")] and ledger.document(sha)["amount"] == "86.40"


@pytest.mark.parametrize(
    "said, text, kept",
    [
        ("card", "TOTAL 86.40\nNUMERAR 86.40", "cash"),  # the text decides
        ("", "CARD ****1234", "card"),
        ("card", "CARD 50.00\nNUMERAR 36.40", "mixed"),  # both printed: part card, part cash
        ("card", "TOTAL 86.40", ""),  # printed nowhere
        ("card", "CARD ****1234 DECLINED", ""),  # a refused payment proves nothing
        ("cash", "", "cash"),  # a photo: no text to check against
        ("mixed", "", "mixed"),
        ("card", "TOTAL LEI 90.00\nTICHETE VALORICE 50.00\nCARD 40.00\nVISA", "mixed"),  # part paid with vouchers
        ("card", "BONURI VALORICE 90.00", "voucher"),
        ("voucher", "", "voucher"),
    ],
)
def test_how_a_receipt_was_paid_stands_in_its_text(said, text, kept):
    raw = {k: "" for k in ai_extract.SCHEMA["properties"]} | {"doc_type": "receipt", "payment": said}
    assert ai_extract.check(raw, {}, text).payment == kept


@pytest.mark.parametrize(
    "card, vouchers, text, kept",
    [
        ("40.00", "50.00", "TOTAL 90.00\nCARD 40.00\nVOUCHER 50.00", ("mixed", "40.00")),
        ("50.00", "40.00", "TOTAL 90.00\nCARD 40.00\nVOUCHER 50.00", ("mixed", "")),  # amounts of the other tender
        ("30.00", "60.00", "TOTAL 90.00\nCARD 30.00\nNUMERAR 0.00\nVOUCHER 60.00", ("mixed", "")),  # a third way
        ("40.00", "", "", ("mixed", "")),  # a photo with a card part below the total: never card alone
        ("50.00", "40.00", "TOTAL 90.00\nCARD 40.00   VOUCHER 50.00", ("mixed", "")),  # swapped on one line
    ],
)
def test_a_card_part_stands_on_its_tender(card, vouchers, text, kept):
    raw = {k: "" for k in ai_extract.SCHEMA["properties"]} | {
        "doc_type": "receipt",
        "payment": "card",
        "total": "90.00",
    }
    found = ai_extract.check(raw | {"card_amount": card, "voucher_amount": vouchers}, {}, text)
    assert (found.payment, found.card_amount) == kept


@pytest.mark.parametrize(
    "said, card, vouchers, kept",
    [
        ("card", "40,00", "50,00", ("card", ("card_amount", "voucher_amount"))),  # malformed: the reading is refused
        ("", "", "90.00", ("voucher", ())),  # vouchers for the whole total, whatever the label: off the debits
    ],
)
def test_a_tender_amount_is_checked_like_any_field(said, card, vouchers, kept):
    raw = {k: "" for k in ai_extract.SCHEMA["properties"]} | {"doc_type": "receipt", "payment": said, "total": "90.00"}
    found = ai_extract.check(raw | {"card_amount": card, "voucher_amount": vouchers}, {})
    assert (found.payment, found.rejected) == kept


def other_card(ledger, card, co):
    """A statement of `co` shows this card too."""
    t = statements.Tx(date(2026, 9, 1), "POS", "Alta plata", "debit", Decimal("5.00"), "RON", "", ref=card)
    t.card_last4 = card
    ledger.record_statement(statements.Statement(co, None, None, [statements.Account("x", "RON", [t])]))


@pytest.mark.parametrize("shown_by, explained", [("NORD", False), ("STUDIO9", True), (None, True)])
def test_a_receipt_of_another_card_explains_no_debit(ledger, monkeypatch, shown_by, explained):
    """A phone or a watch pays under a number of its own, which the receipt prints and no statement of the firm shows."""
    reading(ledger, monkeypatch, card_last4="9876")
    sha = uploaded(ledger)
    receipt_header.extract_pending(ledger)
    if shown_by:  # another firm's statement says nothing of this one's cards
        other_card(ledger, "9876", shown_by)
    assert ledger.document(sha)["card_last4"] == "9876"
    assert ((explanation(ledger, card_debit(ledger)) or {}).get("document") == sha) is explained


def pos_debit(ledger, day, who="", amount="86.40"):
    t = statements.Tx(date.fromisoformat(day), "POS", "Plata", "debit", Decimal(amount), "RON", "", ref=day + who)
    t.card_last4, t.counterparty = "1234", who
    ledger.record_statement(statements.Statement("NORD", None, None, [statements.Account("x", "RON", [t])]))
    ledger.assign_card("NORD", statements.tx_key(t), "NORD")
    return statements.tx_key(t)


def filled(ledger, n, day, vendor="Magazin Unu", amount="86.40", card="9876"):
    sha = uploaded(ledger, data=JPEG + bytes([n]), day=day)
    said = {"vendor": vendor, "doc_date": day, "amount": amount, "currency": "RON"}
    assert ledger.fill_upload(sha, "NORD", said | {"card_last4": card, "card_amount": None})
    return sha


@pytest.mark.parametrize(
    "receipts, debits, explained",
    [
        (["2026-10-29"], ["2026-10-30"], True),
        (["2026-10-29", "2026-10-30"], ["2026-10-30"], False),  # two receipts for one debit
        (["2026-10-29"], ["2026-10-30", "2026-11-02"], False),  # two debits for one receipt, a month apart
        (["2026-10-29"], ["2026-11-20"], False),  # too late
        (["2025-10-14"], ["2025-10-15"], True),
        (["2025-10-03"], ["2025-09-29", "2025-10-04"], False),  # one of them is from before the first day listed
        (["2025-10-14", "2025-10-09"], ["2025-10-12"], False),  # the second may be of a debit from before that day
    ],
)
def test_a_phone_s_receipt_explains_only_the_one_debit_that_fits_it_alone(ledger, receipts, debits, explained):
    keys = [pos_debit(ledger, day) for day in debits]
    shas = [filled(ledger, n, day) for n, day in enumerate(receipts)]
    assert (explanation(ledger, keys[-1]) or {}).get("document") == (shas[0] if explained else None)


def test_a_debit_with_only_a_proposal_is_a_rival_for_a_phone_s_receipt(ledger):
    named, other = pos_debit(ledger, "2026-10-06", "FARMACIA DOI"), pos_debit(ledger, "2026-10-07", "MAGAZIN UNU")
    filled(ledger, 1, "2026-10-06", "Farmacia Doi", "9.00", "1234")  # proposed for the first by its shop alone
    filled(ledger, 2, "2026-10-06")  # fits both: the shop's name in the bank's text decides nothing
    assert explanation(ledger, named) is None and explanation(ledger, other) is None


def test_a_receipt_that_fits_two_debits_leaves_neither_to_a_phone_s_receipt(ledger):
    first, second = pos_debit(ledger, "2026-10-06"), pos_debit(ledger, "2026-10-07")
    filled(ledger, 1, "2026-10-06", card=None)  # names no card: it fits both, the matcher gives it to the first
    phone = filled(ledger, 2, "2026-10-06")
    assert phone not in [(explanation(ledger, key) or {}).get("document") for key in (first, second)]


@pytest.mark.parametrize("confidence", ["high", "low"])
def test_a_trusted_import_of_an_upload_read_as_cash_is_matched_again(ledger, monkeypatch, home, confidence):
    reading(ledger, monkeypatch, payment="cash", card_last4="", confidence=confidence)
    sha = uploaded(ledger)
    receipt_header.extract_pending(ledger)
    (home / "mailed.jpg").write_bytes(JPEG)
    monkeypatch.setattr(docs, "inspect", lambda path: docs.Evidence(str(path), mentions=["NORD"]))
    took = docs.add_receipt(
        ledger, "NORD", home / "mailed.jpg", source="mail", doc_date="2026-10-06", amount="86.40", currency="RON"
    )
    assert took["status"] != "duplicate" and [d["sha"] for d in recon._receipts(ledger, "NORD")] == [sha]


@pytest.mark.parametrize(
    "text, total, currency, filled",
    [
        ("Bon fiscal\nTOTAL 86.40 RON", "86.40", "RON", True),
        ("Bon fiscal\nSUBTOTAL 80.00 RON\nTOTAL 95.20 RON", "80.00", "EUR", False),  # a subtotal, another currency
        ("FACTURA PROFORMA\nTOTAL 86.40 RON", "86.40", "RON", False),
        ("FACTURA\nCumpărător: Alt Client SRL\nCUI: 44444444\nTOTAL 86.40 RON", "86.40", "RON", False),
        ("FACTURA\nBuyer: Outside Example Ltd\nTOTAL 86.40 RON", "86.40", "RON", False),  # a buyer without a tax id
        ("FACTURA\nBuyer:\nOutside Example Ltd\nTOTAL 86.40 RON", "86.40", "RON", False),  # its name a line below
        ("RETURN\nTOTAL -86.40 RON", "86.40", "RON", False),  # a refund, whatever its title
        ("RETURN\nTOTAL\n-86.40 RON", "86.40", "RON", False),  # its amount a line below
        ("Bon fiscal\nCIF CLIENT: 44444444\nTOTAL 86.40 RON", "86.40", "RON", False),  # an outside buyer's tax id
        ("CREDIT NOTE\nTOTAL 86.40 RON", "86.40", "RON", False),  # no invoice title, still a credit note
        ("FACTURA\nIssue date: 2026-09-30\nDue date: 2026-10-06\nTOTAL 86.40 RON", "86.40", "RON", False),
        ("Bon fiscal\nCARD ****9876\nTOTAL 86.40 RON", "86.40", "RON", True),  # the printed card is kept
    ],
)
def test_a_pdf_fills_only_what_its_own_text_agrees_with(ledger, monkeypatch, text, total, currency, filled):
    reading(ledger, monkeypatch)
    monkeypatch.setattr(invoices, "pdf_text", lambda data: text)
    said = ai_extract.Extraction("receipt", "", "", "", "", "", "", "", "2026-10-06", total, currency, "", True)
    monkeypatch.setattr(ai_extract, "extract", lambda *a, **kw: said)
    token = upload_links.create(ledger, "NORD", "Phone")["path"][3:]
    sha = intake.accept(ledger, token, [("pdf", b"%PDF-example")])[0]["sha"]
    with ledger.tx() as db:
        db.execute("UPDATE receipt_uploads SET uploaded_at='2026-10-07T09:00:00' WHERE sha=?", (sha,))
    receipt_header.extract_pending(ledger)
    assert ledger.document(sha)["amount"] == (total if filled else None)
    assert ledger.document(sha)["card_last4"] == ("9876" if filled and "9876" in text else None)


def read_receipt(ledger, monkeypatch, data=JPEG, day="2026-10-07", **fields):
    reading(ledger, monkeypatch, **({"seller_tax_id": "RO7001"} | fields))
    sha = uploaded(ledger, data=data, day=day)
    receipt_header.extract_pending(ledger)
    return sha


def shop_invoice(
    ledger, mid="701", co="NORD", issue="2026-10-08", total="86.40", cui="RO7001", legacy=False, prepaid="", **kw
):
    """An invoice stored as sync stores it: its ZIP, the tax id's digits and the full id; `legacy`: the digits only.
    `prepaid`: paid before the invoice, its total then `total` + `prepaid`."""
    issues = kw.pop("issues", "[]")
    _ef(ledger, mid, co, "Benzinaria Exemplu SRL", cui, f"BE {mid}", date.fromisoformat(issue), None, total, **kw)
    xml = ubl(number=f"BE {mid}", total=total, supplier_cui=cui, issue=issue)
    if prepaid:
        inclusive = '<cbc:TaxInclusiveAmount currencyID="RON">{}</cbc:TaxInclusiveAmount>'
        xml = xml.replace(
            inclusive.format(total).encode(),
            (
                inclusive.format(f"{Decimal(total) + Decimal(prepaid):.2f}")
                + f'<cbc:PrepaidAmount currencyID="RON">{prepaid}</cbc:PrepaidAmount>'
            ).encode(),
        )
    path = finance_home() / "efactura" / co / f"{mid}.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(anaf_zip(xml, mid))
    ledger.db.execute(
        "UPDATE efactura SET issues=?, supplier_cui=?, supplier_tax_id=?, raw_path=? WHERE message_id=?",
        (issues, re.sub(r"\D", "", cui), None if legacy else cui, str(path), mid),
    )
    ledger.db.commit()


@pytest.mark.parametrize(
    "fields, paid",
    [
        ({"payment": "card"}, True),
        ({"payment": "cash"}, True),
        ({"payment": "cash", "confidence": "low"}, False),  # a doubtful reading fills the receipt, proves no payment
        ({"payment": ""}, False),
        ({"payment": "mixed"}, False),  # e.g. part card, part vouchers: the card debit is less than the invoice
        ({"payment": "voucher"}, False),
        ({"payment": "card", "doc_type": "invoice"}, False),  # an uploaded invoice never proves its own payment
    ],
)
def test_a_read_receipt_finds_the_one_invoice_of_its_purchase(ledger, monkeypatch, fields, paid):
    sha = read_receipt(ledger, monkeypatch, **fields)
    shop_invoice(ledger)
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 1
    invoice = ledger.efactura("701")
    assert ledger.document(sha)["efactura_id"] == "701"
    assert (invoice["status"], invoice["paid_tx"]) == (("paid", f"bon:{sha}") if paid else ("open", None))
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 0
    # a bon's purchase is matched once: a card one waits for its debit (settle_bon_card), a cash one for none, and
    # neither is offered to the amount matcher again
    seeking = [r["message_id"] for r in efactura.bon_paid(ledger, "NORD")]
    assert seeking == (["701"] if paid and fields["payment"] == "card" else [])
    assert [d["sha"] for d in recon._receipts(ledger, "NORD")] == (
        [] if paid or fields["payment"] in ("cash", "mixed", "voucher") else [sha]
    )


@pytest.mark.parametrize(
    "card, vouchers, split",
    [
        ("36.40", "50.00", True),  # card and vouchers add up to the total: its card debit is the card part
        ("36.40", "40.00", False),  # they don't: nothing is matched on a guess
        ("", "50.00", False),
    ],
)
def test_a_receipt_paid_partly_with_vouchers_is_matched_on_its_card_part(ledger, monkeypatch, card, vouchers, split):
    # the AI says "card", but a receipt with vouchers is never till proof of its invoice (receipt_invoice)
    sha = read_receipt(ledger, monkeypatch, payment="card", card_amount=card, voucher_amount=vouchers)
    doc = ledger.document(sha)
    assert (doc["amount"], doc["card_amount"]) == ("86.40", card if split else None)
    debit = statements.Tx(date(2026, 10, 6), "POS", "", "debit", Decimal("36.40"), "RON", "", card_last4="1234")
    assert bool(receipt_match.match_receipts([debit], recon._receipts(ledger, "NORD"))) == split
    shop_invoice(ledger)
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 1
    assert ledger.efactura("701")["status"] == "open"


@pytest.mark.parametrize(
    "invoices",
    [
        [{"total": "86.41"}],
        [{"cui": "RO7002"}],  # another shop
        [{"issue": "2026-10-05"}],  # before the purchase
        [{"issue": "2026-10-14"}],  # more than a week after it
        [{"co": "STUDIO9"}],
        [{"cui": "DE7001"}],  # a foreign VAT id with the same digits is another supplier
        [{"issues": '["buyer CUI 99 is not NORD"]'}],  # an invoice with recorded issues
        [{}, {"mid": "702"}],  # two invoices fit: neither is chosen
        [{"status": "paid", "paid_note": "user: paid"}, {"mid": "702"}],  # a rival marked paid still counts
        [{"legacy": True}],  # a row kept with its tax id's digits only never proves the supplier
        [{"legacy": True, "cui": "DE7001"}, {"mid": "702"}],  # and it may be this purchase: a rival
        [{"total": "0.00"}, {"mid": "702"}],  # the purchase's own invoice, its payable zeroed by the till payment
    ],
)
def test_a_receipt_that_fits_no_single_invoice_decides_nothing(ledger, monkeypatch, invoices):
    sha = read_receipt(ledger, monkeypatch)
    for kw in invoices:
        shop_invoice(ledger, **kw)
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 0
    assert ledger.document(sha)["efactura_id"] is None
    assert all(r["paid_tx"] is None for r in ledger.efactura_rows())


@pytest.mark.parametrize(
    "mine, others, paid",
    [
        ({"prepaid": "86.40"}, [], False),  # a deposit at the till: the rest of the invoice is still due
        ({}, [{"mid": "702", "total": "0.00", "currency": "EUR"}], True),  # zero due in another currency: no rival
    ],
)
def test_a_receipt_proves_its_invoice_paid_only_for_the_whole_total(ledger, monkeypatch, mine, others, paid):
    sha = read_receipt(ledger, monkeypatch)
    for kw in [mine, *others]:
        shop_invoice(ledger, **kw)
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 1 and ledger.document(sha)["efactura_id"] == "701"
    assert ledger.efactura("701")["status"] == ("paid" if paid else "open")


def test_an_invoice_two_receipts_fit_is_left_alone(ledger, monkeypatch):
    read_receipt(ledger, monkeypatch)
    read_receipt(ledger, monkeypatch, data=JPEG + b"2")
    shop_invoice(ledger)
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 0
    assert ledger.efactura("701")["status"] == "open"


def test_two_connections_associating_one_purchase_have_one_winner(ledger, monkeypatch):
    sha = read_receipt(ledger, monkeypatch)
    shop_invoice(ledger)

    def attempt(_):
        L = Ledger(ledger.path)
        try:
            return receipt_invoice.associate(L, date(2026, 10, 20))
        finally:
            L.close()

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attempt, range(2))) == [0, 1]
    assert ledger.efactura("701")["paid_tx"] == f"bon:{sha}"


@pytest.mark.parametrize("fields", [{"total": ""}, {"fail": True}])
def test_a_receipt_a_person_named_for_its_debit_finds_no_invoice(ledger, monkeypatch, fields):
    sha = read_receipt(ledger, monkeypatch, **fields)
    links.receipt(ledger, "NORD", card_debit(ledger), sha)  # it takes the debit's amount and day
    shop_invoice(ledger)
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 0 and ledger.efactura("701")["status"] == "open"


def test_a_refused_pair_leaves_the_next_one_decided(ledger, monkeypatch):
    first = read_receipt(ledger, monkeypatch)
    second = read_receipt(ledger, monkeypatch, data=JPEG + b"2", total="12.00")
    shop_invoice(ledger)
    shop_invoice(ledger, mid="702", total="12.00")
    with ledger.tx() as db:  # the first receipt's proof is already used
        db.execute("INSERT INTO settled_tx VALUES(?, 'efactura 999', '2026-10-09')", (f"bon:{first}",))
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 1
    assert (ledger.efactura("701")["status"], ledger.efactura("702")["paid_tx"]) == ("open", f"bon:{second}")


def test_a_trusted_import_never_moves_a_receipt_that_proved_an_invoice(ledger, monkeypatch, home):
    sha = read_receipt(ledger, monkeypatch)
    shop_invoice(ledger)
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 1
    (home / "again.jpg").write_bytes(JPEG)
    monkeypatch.setattr(docs, "inspect", lambda path: docs.Evidence(str(path), mentions=["STUDIO9"]))
    docs.add_receipt(ledger, "STUDIO9", home / "again.jpg", month="2026-10", source="manual", amount="86.40")
    assert (ledger.document(sha)["company"], ledger.document(sha)["efactura_id"]) == ("NORD", "701")


@pytest.mark.parametrize("supplier", ["RO99999999", "DE99999999"])  # the same digits abroad are another supplier
def test_a_purchase_paid_at_the_till_never_reaches_the_autopay_rule(ledger, home, sec, monkeypatch, supplier):
    _stored(ledger, monkeypatch, **{"3001": ubl(issue="2026-09-15", number="RMBU 1", total="100.00")})
    ledger.mark_efactura_paid("3001", "statement", "supplier-account-proof", to_iban=SUPPLIER_IBAN)
    efactura.set_autopay(ledger, "3001")
    paid = {"seller_tax_id": "RO99999999", "issue_date": "2026-10-15", "total": "250.00", "card_last4": ""}
    sha = read_receipt(ledger, monkeypatch, day="2026-10-16", **paid)
    blobs = {"3002": anaf_zip(ubl(number="RMBU 2", supplier_cui=supplier))}  # issued 2026-10-20, 250.00
    _fake_anaf(monkeypatch, {NORD_CUI: [msg(m) for m in blobs]}, blobs)
    october = partial(efactura.sync, now_dt=datetime(2026, 10, 21))  # a receipt looks for its invoice for 90 days
    monkeypatch.setattr(efactura, "sync", october)
    cli.cmd_efactura_sync(argparse.Namespace(json=True), ledger)
    paid_at_till = (ledger.efactura("3002")["status"], ledger.efactura("3002")["paid_tx"]) == ("paid", f"bon:{sha}")
    assert paid_at_till is (supplier == "RO99999999")


def test_a_history_invoice_of_the_same_purchase_is_a_rival(ledger, monkeypatch):
    sha = read_receipt(ledger, monkeypatch)
    shop_invoice(ledger)
    ledger.db.execute(
        "INSERT INTO history(company,xml_sha,direction,doc_type,number,issue_date,currency,total,party_cui,"
        "party_tax_id,raw_path,imported_at) VALUES('NORD','h1','received','invoice','BE 700','2026-10-07','RON',"
        "'86.40','7001','RO7001','/synthetic.xml','2026-10-08')"
    )
    ledger.db.commit()
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 0 and ledger.document(sha)["efactura_id"] is None


def test_a_bon_never_takes_a_debit_of_another_card(ledger, monkeypatch):
    read_receipt(ledger, monkeypatch, card_last4="9999")
    shop_invoice(ledger)
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 1
    assert not ledger.settle_bon_card("701", card_debit(ledger))  # the debit is card 1234


def test_a_reading_not_yet_applied_stops_nothing(ledger, monkeypatch):
    reading(ledger, monkeypatch, seller_tax_id="RO7001")
    sha = uploaded(ledger)
    monkeypatch.setattr(receipt_header, "apply", lambda L, sha: False)  # saved, the tick stopped before filling it
    receipt_header.extract_pending(ledger)
    shop_invoice(ledger)
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 0 and ledger.document(sha)["doc_date"] is None


def test_a_bon_s_card_debit_is_its_own_when_the_invoice_comes_a_week_later(ledger, monkeypatch):
    read_receipt(ledger, monkeypatch)  # a card purchase on 6 Oct
    shop_invoice(ledger, issue="2026-10-13")  # its invoice, seven days later
    assert receipt_invoice.associate(ledger, date(2026, 10, 20)) == 1
    shop_invoice(ledger, mid="702", cui="RO7002", issue="2026-10-06")  # another shop's open invoice, same amount
    t = statements.Tx(
        date(2026, 10, 6), "POS", "Plata 1", "debit", Decimal("86.40"), "RON", "", ref="P1", card_last4="1234"
    )
    assert card_debit(ledger) == statements.tx_key(t)  # the purchase's card debit, recorded, its card the firm's
    # the bon's purchase or 702's: it settles neither
    efactura.match_statement(ledger, statements.Statement("NORD", None, None, [statements.Account("x", "RON", [t])]))
    assert ledger.efactura("702")["status"] == "open"


@pytest.mark.parametrize(
    "fields, priced",
    [
        ({}, True),
        ({"seller_name": "", "issue_date": "06.10"}, True),  # only the money matters: the rest is known
        ({"buyer_name": "Studio 9", "buyer_tax_id": "RO33333333"}, False),
        ({"currency": "", "doc_type": "invoice"}, False),
        ({"total": "86,4x"}, False),
        ({"payment": "cash"}, False),  # no debit is about it
        ({"payment": "mixed"}, False),
    ],
)
def test_a_mails_document_without_an_amount_is_read_once_and_takes_only_its_money(ledger, monkeypatch, fields, priced):
    path = finance_home() / "NORD" / "2026-10" / "facturi" / "scan.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(JPEG)
    sha, day = hashlib.sha256(JPEG).hexdigest(), (date.today() - timedelta(days=9)).isoformat()
    ledger.add_document(sha, "NORD", day[:7], "receipt", str(path), vendor="Furnizor Mail", doc_date=day, source="mail")
    sent = reading(ledger, monkeypatch, **fields)
    receipt_header.extract_pending(ledger)
    assert not sent  # no debit near its day: nothing needs it
    paid = statements.Tx(date.today(), "POS", "", "debit", Decimal("86.40"), "RON", "x1", counterparty="FURNIZOR MAIL")
    ledger.record_statement(statements.Statement("NORD", None, None, [statements.Account("1", "RON", [paid])]))
    receipt_header.extract_pending(ledger)
    receipt_header.extract_pending(ledger)
    doc = ledger.document(sha)
    assert (len(sent), doc["vendor"], doc["doc_date"]) == (1, "Furnizor Mail", day)
    assert (doc["amount"], doc["currency"]) == (("86.40", "RON") if priced else (None, None))


@pytest.mark.parametrize(
    "value, text, found",
    [
        ("7431.00", "Total 7 431 lei", True),
        ("7431.00", "Total 7431,00", True),
        ("118.20", "Total 118,200 RON", True),
        ("118.20", "Total 118,205 RON", False),
        ("31.00", "Total 7 431 lei; TVA 31%", False),
        ("652.00", "Total 1.652", False),
    ],
)
def test_a_total_counts_only_as_the_text_writes_it(value, text, found):
    assert ai_extract.prints(Decimal(value), text) == found
