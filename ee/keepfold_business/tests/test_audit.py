"""G3 on its own (design §5): the audit chain verifies, every kind of tampering is caught with the
line named, a trimmed log still verifies, writers (threads and processes) keep the chain, security
actions are fsynced before `record` returns, and no page id or note text is ever in clear."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime

import pytest
from keepfold_business import audit

PAGE_ID = "concept:acquisition-target-zebra"
NOTE_TEXT = "Merger with Zebra Corp closes in March at 40 million"


def rec(root, action="mcp.write", **kw):
    kw.setdefault("actor", "u-alice")
    kw.setdefault("via", "mcp")
    audit.record(root, action, **kw)


def seg_files(root):
    return sorted((root / "server" / "audit").glob("????-??.jsonl"))


def lines(root):
    return [ln for f in seg_files(root) for ln in f.read_text("utf-8").splitlines()]


def at(monkeypatch, y, m, d=1):
    monkeypatch.setattr(audit, "_now", lambda: datetime(y, m, d, 12, 0, tzinfo=UTC))


@pytest.fixture
def log(team_root):
    """A root with 20 records: reads (flushed) and security actions."""
    for i in range(20):
        if i % 2:
            rec(team_root, "mcp.read", space="hr", ids=[f"page-{i}"])
        else:
            rec(team_root, "grant.add", actor="u-admin", via="web", space="hr", meta={"n": i})
    audit.flush(team_root)
    assert audit.verify(team_root)["ok"]
    return team_root


# ---- the chain -----------------------------


def test_chain_verifies_and_links(team_root):
    for i in range(5):
        rec(team_root, "token.create", meta={"n": i})
    recs = [json.loads(x) for x in lines(team_root)]
    assert [r["seq"] for r in recs] == [0, 1, 2, 3, 4]
    assert recs[0]["prev"] == audit.GENESIS
    assert all(b["prev"] == a["hash"] for a, b in zip(recs, recs[1:], strict=False))
    v = audit.verify(team_root)
    assert v["ok"] and v["records"] == 5 and v["segments"] == 1 and v["error"] is None
    head = json.loads((team_root / "server" / "audit" / "head.json").read_text())
    assert head == {"seq": 4, "hash": recs[-1]["hash"]}


def test_empty_log_verifies(team_root):
    assert audit.verify(team_root)["ok"]


def test_ten_thousand_records_verify(team_root):
    for i in range(10_000):
        rec(team_root, "mcp.read", ids=[f"p{i % 50}"])
    audit.flush(team_root)
    v = audit.verify(team_root)
    assert v["ok"] and v["records"] == 10_000
    # and a one-byte edit in the middle is still found
    f = seg_files(team_root)[0]
    ls = f.read_text("utf-8").splitlines(keepends=True)
    ls[5000] = ls[5000].replace('"u-alice"', '"u-alicf"', 1)
    f.write_text("".join(ls), "utf-8", newline="")
    bad = audit.verify(team_root)
    assert not bad["ok"] and bad["error"]["line"] == 5001


def _edit(root, fn):
    f = seg_files(root)[0]
    ls = f.read_text("utf-8").splitlines(keepends=True)
    fn(ls)
    f.write_text("".join(ls), "utf-8", newline="")


def test_one_byte_edit_is_caught_with_the_line_named(log):
    _edit(log, lambda ls: ls.__setitem__(7, ls[7].replace('"u-alice"', '"u-alicf"', 1)))
    # line 8 holds record 7; the edit no longer matches its own hash
    bad = audit.verify(log)
    assert not bad["ok"]
    assert bad["error"]["line"] == 8 and bad["error"]["seq"] == 7
    assert bad["error"]["segment"].endswith(".jsonl")


def test_a_harmless_looking_edit_is_caught_too(log):
    # whitespace added: the same JSON, but not what record() wrote
    _edit(log, lambda ls: ls.__setitem__(3, ls[3].replace('"action":', '"action": ', 1)))
    bad = audit.verify(log)
    assert not bad["ok"] and bad["error"]["line"] == 4


def test_rewriting_a_record_and_its_hash_is_caught_by_the_next_line(log):
    def forge(ls):
        r = json.loads(ls[9])
        r["actor"] = "u-mallory"
        del r["hash"]
        r["hash"] = hashlib.sha256(audit._canon(r).encode()).hexdigest()
        ls[9] = audit._canon(r) + "\n"

    _edit(log, forge)
    bad = audit.verify(log)
    assert not bad["ok"] and bad["error"]["line"] == 11  # line 11 holds record 10: prev is stale


def test_a_deleted_line_is_caught(log):
    _edit(log, lambda ls: ls.pop(8))
    bad = audit.verify(log)
    assert not bad["ok"] and bad["error"]["line"] == 9 and bad["error"]["seq"] == 9


def test_swapped_lines_are_caught(log):
    def swap(ls):
        ls[4], ls[5] = ls[5], ls[4]

    _edit(log, swap)
    bad = audit.verify(log)
    assert not bad["ok"] and bad["error"]["line"] == 5


def test_a_truncated_tail_is_caught(log):
    _edit(log, lambda ls: ls.__delitem__(slice(-3, None)))
    bad = audit.verify(log)
    assert not bad["ok"] and "cut off" in bad["error"]["why"]
    assert bad["error"]["seq"] == 16


def test_an_inserted_line_is_caught(log):
    forged = json.loads(lines(log)[2])
    forged["actor"] = "u-mallory"
    _edit(log, lambda ls: ls.insert(3, audit._canon(forged) + "\n"))
    assert not audit.verify(log)["ok"]


def test_a_record_moved_to_the_wrong_month_is_caught(log):
    f = seg_files(log)[0]
    f.rename(f.with_name("2020-01.jsonl"))
    assert not audit.verify(log)["ok"]


def test_cli_verify_names_the_line(log, capsys):
    assert audit.cli_audit(["verify", str(log)]) == 0
    _edit(log, lambda ls: ls.pop(8))
    assert audit.cli_audit(["verify", str(log)]) == 1
    assert "line 9" in capsys.readouterr().err


def test_cli_mounted_in_business_app(log):
    from keepfold_business.cli import app
    from typer.testing import CliRunner

    out = CliRunner().invoke(app, ["audit", "verify", str(log)])
    assert out.exit_code == 0 and "OK: 20 records" in out.output
    assert CliRunner().invoke(app, ["audit", "bogus"]).exit_code == 2


# ---- retention -----------------------------


def three_months(root, monkeypatch):
    for m in (10, 11, 12):
        at(monkeypatch, 2026, m)
        for i in range(4):
            rec(root, "token.create", meta={"n": i})


def test_a_trimmed_segment_still_verifies(team_root, monkeypatch):
    three_months(team_root, monkeypatch)
    assert [f.stem for f in seg_files(team_root)] == ["2026-10", "2026-11", "2026-12"]
    assert audit.trim(team_root, "2026-12") == ["2026-10.jsonl", "2026-11.jsonl"]
    assert [f.stem for f in seg_files(team_root)] == ["2026-12"]
    v = audit.verify(team_root)
    assert v["ok"] and v["trimmed"] == 8 and v["records"] == 5  # 4 kept + the retention.trim record
    first = json.loads(lines(team_root)[0])
    assert first["seq"] == 8
    last = audit.rows(team_root, {"action": "retention.trim"}, 0, 5)[0]
    assert last["meta"]["through_seq"] == 7 and last["meta"]["records"] == 8
    rec(team_root, "token.create")  # the chain goes on after a trim
    assert audit.verify(team_root)["ok"]


def test_trim_never_removes_the_newest_segment_and_survives_a_second_trim(team_root, monkeypatch):
    three_months(team_root, monkeypatch)
    assert audit.trim(team_root, "2099-01") == ["2026-10.jsonl", "2026-11.jsonl"]
    assert [f.stem for f in seg_files(team_root)] == ["2026-12"]
    at(monkeypatch, 2027, 1)
    rec(team_root, "token.create")
    assert audit.trim(team_root, "2027-01") == ["2026-12.jsonl"]
    assert audit.verify(team_root)["ok"]


def test_a_forged_trim_is_caught(team_root, monkeypatch):
    three_months(team_root, monkeypatch)
    # an attacker removes the oldest segments and writes a trimmed.json by hand
    old = seg_files(team_root)
    rows = [json.loads(x) for x in old[1].read_text("utf-8").splitlines()]
    entry = {
        "segment": "2026-10.jsonl",
        "first_seq": 0,
        "records": 4,
        "last_seq": 3,
        "last_hash": json.loads(old[0].read_text("utf-8").splitlines()[-1])["hash"],
    }
    assert rows[0]["prev"] == entry["last_hash"]
    old[0].unlink()
    (team_root / "server" / "audit" / "trimmed.json").write_text(json.dumps({"trims": [entry]}))
    bad = audit.verify(team_root)
    assert not bad["ok"] and "does not record" in bad["error"]["why"]


def test_deleting_trimmed_json_or_an_old_segment_without_a_trim_is_caught(team_root, monkeypatch):
    three_months(team_root, monkeypatch)
    seg_files(team_root)[0].unlink()  # no trimmed.json at all
    assert not audit.verify(team_root)["ok"]
    audit.trim(team_root, "2026-12")
    (team_root / "server" / "audit" / "trimmed.json").unlink()
    assert not audit.verify(team_root)["ok"]


def test_tampering_after_a_trim_is_still_caught(team_root, monkeypatch):
    three_months(team_root, monkeypatch)
    audit.trim(team_root, "2026-12")
    _edit(team_root, lambda ls: ls.pop(1))
    assert not audit.verify(team_root)["ok"]


# ---- writers -----------------------------


def test_concurrent_thread_writers_keep_the_chain(team_root):
    def work(n):
        for i in range(12):
            if i % 3:
                rec(team_root, "mcp.read", actor=f"u-{n}", ids=[f"p{i}"])
            else:
                rec(team_root, "token.revoke", actor=f"u-{n}", meta={"i": i})

    ts = [threading.Thread(target=work, args=(n,)) for n in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    v = audit.verify(team_root)
    assert v["ok"] and v["records"] == 72
    seqs = [json.loads(x)["seq"] for x in lines(team_root)]
    assert seqs == list(range(72))


def test_concurrent_processes_keep_the_chain(team_root):
    code = (
        "import sys; from pathlib import Path; from keepfold_business import audit\n"
        "for i in range(15): audit.record(Path(sys.argv[1]), 'kill.on', actor='u-'+sys.argv[2],"
        " via='cli', meta={'i': i})\n"
    )
    procs = [
        subprocess.Popen([sys.executable, "-c", code, str(team_root), str(n)]) for n in range(3)
    ]
    for _ in range(15):  # and this process writes at the same time
        rec(team_root, "kill.off", actor="u-main", via="cli")
    assert [p.wait(60) for p in procs] == [0, 0, 0]
    v = audit.verify(team_root)
    assert v["ok"] and v["records"] == 60


# ---- durability: group commit for reads, fsync for security -----------------------------


@pytest.fixture
def fsyncs(monkeypatch):
    seen = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (seen.append(fd), real(fd))[1])
    return seen


@pytest.mark.parametrize(
    "action",
    [
        "auth.signin",
        "auth.fail",
        "auth.lockout",
        "token.create",
        "token.revoke",
        "kill.on",
        "grant.add",
        "forget.page",
        "license.state",
        "export.space",
        "server.start",
    ],
)
def test_security_actions_are_on_disk_before_record_returns(team_root, fsyncs, action):
    rec(team_root, action)
    assert len(lines(team_root)) == 1  # in the file already, no flush needed
    assert fsyncs, "the segment was not fsynced"
    assert (team_root / "server" / "audit" / "head.json").exists()


def test_reads_wait_for_the_batch_and_security_records_take_them_along(team_root, fsyncs):
    audit.hid(team_root, None, "x")  # makes the key file, which fsyncs
    fsyncs.clear()
    rec(team_root, "mcp.read", ids=["a"])
    rec(team_root, "web.read", ids=["b"])
    assert lines(team_root) == [] and fsyncs == []  # buffered
    rec(team_root, "token.create")  # a security record writes the waiting reads first, in order
    got = [json.loads(x)["action"] for x in lines(team_root)]
    assert got == ["mcp.read", "web.read", "token.create"]
    assert audit.verify(team_root)["ok"]


def test_a_batch_older_than_200ms_is_flushed_by_the_next_read(team_root, monkeypatch):
    rec(team_root, "mcp.read")
    assert lines(team_root) == []
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + audit.BATCH_SECONDS + 1)
    rec(team_root, "mcp.read")
    assert len(lines(team_root)) == 2


def test_the_flush_job_writes_buffered_reads(https_app, team_root, team_cfg):
    routes, jobs = audit.team_parts(team_root, team_cfg)
    assert routes == [] and [(j.name, j.every, j.on_start) for j in jobs] == [
        ("audit.flush", audit.BATCH_SECONDS, False)
    ]
    https_app(routes, jobs)
    rec(team_root, "mcp.read", ids=["a"])
    for _ in range(40):
        if lines(team_root):
            break
        time.sleep(0.05)
    assert [json.loads(x)["action"] for x in lines(team_root)] == ["mcp.read"]


# ---- the closed list and what may be in a record -----------------------------

REQUIRED = {
    "audit.repair",
    "server.start",
    "server.stop",
    "license.state",
    "auth.signin",
    "auth.fail",
    "auth.lockout",
    "token.create",
    "token.revoke",
    "kill.on",
    "kill.off",
    "user.create",
    "user.role",
    "user.disable",
    "space.create",
    "grant.add",
    "grant.remove",
    "mcp.read",
    "mcp.write",
    "queue.propose",
    "queue.approve",
    "queue.reject",
    "forget.page",
    "retention.pass",
    "export.space",
    "export.personal",
    "audit.export",
    "license.install",
    "license.check",
}


def test_closed_action_list(team_root):
    assert REQUIRED <= audit.ACTIONS
    with pytest.raises(ValueError):
        rec(team_root, "mcp.reed")
    with pytest.raises(ValueError):
        rec(team_root, "anything.at.all")
    assert lines(team_root) == []
    for bad in (
        {"actor": "has space"},
        {"actor": ""},
        {"via": "x" * 99},
        {"result": "o\nk"},
        {"space": "../users"},
    ):
        with pytest.raises(ValueError):
            rec(team_root, **bad)


def test_server_start_carries_unencrypted_disk(team_root):
    rec(team_root, "server.start", actor="system", via="cli", meta={"unencrypted_disk": True})
    r = audit.rows(team_root, {"action": "server.start"}, 0, 1)[0]
    assert r["meta"] == {"unencrypted_disk": True} and r["actor"] == "system"


def test_page_ids_are_hashed_and_no_note_text_lands_on_disk(team_root):
    rec(team_root, "mcp.read", space="hr", ids=[PAGE_ID], meta={"hits": 3})
    rec(
        team_root,
        "mcp.write",
        space="hr",
        ids=[PAGE_ID],
        meta={
            "title": NOTE_TEXT,
            "body": "x" * 500,
            "nested": {"t": NOTE_TEXT},
            "tags": [NOTE_TEXT],
        },
    )
    rec(team_root, "queue.propose", space="hr", ids=[PAGE_ID, "me/core"])
    audit.flush(team_root)
    blob = b"".join(
        p.read_bytes() for p in (team_root / "server" / "audit").iterdir() if p.name != "key"
    ).decode("utf-8", "replace")
    for secret in (
        PAGE_ID,
        "acquisition-target",
        "zebra",
        "Zebra",
        NOTE_TEXT,
        "40 million",
        "me/core",
    ):
        assert secret not in blob
    ids = audit.rows(team_root, {}, 0, 10)[0]["ids"]
    assert all(len(i) == 16 and set(i) <= set("0123456789abcdef") for i in ids)
    meta = audit.rows(team_root, {"action": "mcp.write"}, 0, 1)[0]["meta"]
    assert all(str(v).startswith("<redacted") for v in meta.values())


def test_hid_is_a_keyed_hash_of_space_and_page(team_root):
    h = audit.hid(team_root, "hr", PAGE_ID)
    key = (team_root / "server" / "audit" / "key").read_bytes()
    assert len(key) == 32
    assert h == hmac.new(key, f"hr/{PAGE_ID}".encode(), hashlib.sha256).hexdigest()[:16]
    assert h == audit.hid(team_root, "hr", PAGE_ID)
    assert h != audit.hid(team_root, "legal", PAGE_ID) != audit.hid(team_root, None, PAGE_ID)
    if sys.platform != "win32":
        assert ((team_root / "server" / "audit" / "key").stat().st_mode & 0o777) == 0o600


def test_hid_differs_between_installs(team_root, tmp_path):
    other = tmp_path / "other"
    (other / "server").mkdir(parents=True)
    assert audit.hid(team_root, "hr", "x") != audit.hid(other, "hr", "x")


def test_audit_rows_find_a_page_by_its_hid_only(team_root):
    rec(team_root, "mcp.read", space="hr", ids=[PAGE_ID])
    rec(team_root, "mcp.read", space="hr", ids=["other"])
    h = audit.hid(team_root, "hr", PAGE_ID)
    assert len(audit.rows(team_root, {"hid": h}, 0, 10)) == 1


# ---- reading and exporting -----------------------------


def test_rows_filters_order_and_paging(log):
    allr = audit.rows(log, None, 0, 100)
    assert len(allr) == 20 and allr[0]["seq"] == 19  # newest first
    assert len(audit.rows(log, {"action": "mcp.read"}, 0, 100)) == 10
    assert len(audit.rows(log, {"actor": "u-admin"}, 0, 100)) == 10
    assert len(audit.rows(log, {"space": "hr", "action": "grant.add"}, 0, 100)) == 10
    assert audit.rows(log, {"actor": "nobody"}, 0, 100) == []
    page = audit.rows(log, None, 5, 3)
    assert [r["seq"] for r in page] == [14, 13, 12]
    assert len(audit.rows(log, {"action": "mcp."}, 0, 100)) == 10  # a trailing dot is a prefix
    assert audit.rows(log, {"since": "2999-01-01"}, 0, 10) == []


def test_export_window_and_its_own_record(team_root, monkeypatch, tmp_path):
    three_months(team_root, monkeypatch)
    out = tmp_path / "out.jsonl"
    at(monkeypatch, 2027, 1)
    assert audit.export(team_root, out, since="2026-11-01", until="2026-11-30") == 4
    got = [json.loads(x) for x in out.read_text("utf-8").splitlines()]
    assert len(got) == 4 and all(r["ts"].startswith("2026-11") for r in got)
    assert audit.rows(team_root, {"action": "audit.export"}, 0, 5)[0]["meta"] == {"records": 4}
    assert audit.export(team_root, out) == 13  # all 12 + the first export's own record
    assert audit.verify(team_root)["ok"]


def test_cli_list_and_export(log, tmp_path, capsys):
    assert audit.cli_audit(["list", str(log), "--action", "grant.add", "--limit", "2"]) == 0
    assert capsys.readouterr().out.count("grant.add") == 2
    out = tmp_path / "e.jsonl"
    assert audit.cli_audit(["export", str(log), str(out)]) == 0
    assert len(out.read_text("utf-8").splitlines()) == 20
    assert audit.cli_audit(["verify", str(log / "nope")]) == 2
    assert audit.cli_audit([]) == 2


# ---- a crash-torn last line repairs itself -----------------------------------------------------


def _tear(root, tail: bytes):
    """Leave `tail` after the last complete line."""
    with open(seg_files(root)[-1], "ab") as h:
        h.write(tail)


def _repaired(root, nbytes):
    torn = sorted((root / "server" / "audit").glob("torn-*.jsonl"))
    assert len(torn) == 1 and torn[0].stat().st_size == nbytes
    r = audit.rows(root, {"action": "audit.repair"}, 0, 5)
    assert len(r) == 1 and r[0]["meta"] == {"bytes": nbytes, "file": torn[0].name}
    assert r[0]["actor"] == "system"
    if sys.platform != "win32":
        assert (torn[0].stat().st_mode & 0o777) == 0o600
    return torn[0]


@pytest.mark.parametrize("action", ["token.revoke", "mcp.read"])
def test_a_torn_tail_without_a_newline_repairs_itself(log, action):
    complete = lines(log)
    half = complete[-1][:60].encode()  # half a record, no newline
    _tear(log, half)
    assert not audit.verify(log)["ok"]  # verify reports it and does not touch it
    rec(log, action)
    audit.flush(log)
    assert _repaired(log, len(half)).read_bytes() == half
    assert lines(log)[:20] == complete  # every complete line is untouched
    v = audit.verify(log)
    assert v["ok"] and v["records"] == 22  # 20 + the repair + the new record
    rec(log, "token.create")
    assert audit.verify(log)["ok"]


def test_a_torn_tail_that_is_not_json_repairs_itself(log):
    junk = b"\x00\x00garbage {not json\n"
    _tear(log, junk)
    rec(log, "kill.on")
    _repaired(log, len(junk))
    assert audit.verify(log)["ok"]
    assert [r["action"] for r in audit.rows(log, None, 0, 2)] == ["kill.on", "audit.repair"]


def test_a_last_record_cut_short_but_given_a_newline_is_moved_whole(log):
    last = lines(log)[-1].encode()
    f = seg_files(log)[-1]
    with open(f, "r+b") as h:
        h.truncate(f.stat().st_size - 8)
        h.seek(0, os.SEEK_END)
        h.write(b"\n")
    rec(log, "token.create")
    _repaired(log, len(last) - 6)
    v = audit.verify(log)
    assert v["ok"], v
    assert v["records"] == 21  # 19 kept + repair + new


def test_a_file_that_is_only_a_torn_line_repairs_itself(team_root):
    d = team_root / "server" / "audit"
    d.mkdir(parents=True)
    (d / "2026-12.jsonl").write_bytes(b'{"seq":0,"act')
    rec(team_root, "token.create")
    _repaired(team_root, 13)
    v = audit.verify(team_root)
    assert v["ok"] and v["records"] == 2


def test_damage_before_the_last_line_is_not_repaired_and_verify_names_it(log):
    _edit(log, lambda ls: ls.__setitem__(4, "garbage\n"))
    rec(log, "token.create")  # does not raise, and does not "repair" the middle
    assert not list((log / "server" / "audit").glob("torn-*"))
    assert audit.rows(log, {"action": "audit.repair"}, 0, 5) == []
    bad = audit.verify(log)
    assert not bad["ok"] and bad["error"]["line"] == 5


def test_an_intact_tail_is_never_touched(log):
    rec(log, "token.create")
    assert not list((log / "server" / "audit").glob("torn-*"))
    assert audit.verify(log)["records"] == 21
