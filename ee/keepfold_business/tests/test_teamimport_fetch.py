"""R81 T5: `keepfold business import fetch` (`teamimport_fetch.py`): a Supermemory export saved with
the admin's key, typed at a prompt, through `egress.fetch_raw` only. No network: `fetch_raw` and
`getpass.getpass` are faked."""

from __future__ import annotations

import getpass
import json
import logging
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import kit
import pytest
from keepfold_business import config, egress, teamimport
from keepfold_business import root as rootmod

from keepfold import mem_supermemory

KEY = "sm_SECRETKEY_0123456789"
HOST = "api.supermemory.ai"
DOCS = [
    {"id": f"d{i}", "title": f"Doc {i}", "content": f"Text of document {i}.", "type": "text"}
    for i in range(5)
]
MEMS = [
    {"id": "m1", "memory": "Ann likes tea.", "version": 1, "isLatest": True},
    {"id": "m2", "memory": "Bob runs the build.", "version": 1, "isLatest": True},
]


class Fake:
    """A Supermemory, two documents a page. `boom_on` names a call (1-based) that raises; `status`
    forces one status for every call. Errors and answers carry the key, as a hostile one could."""

    def __init__(self, docs=DOCS, mems=MEMS, per=2):
        self.docs, self.mems, self.per = docs, mems, per
        self.calls: list[dict] = []
        self.boom_on: int | None = None
        self.status = 200

    def __call__(
        self,
        url,
        *,
        hosts,
        method="GET",
        headers=None,
        body=None,
        max_bytes=0,
        zero_egress=True,
        private=None,
    ):
        self.calls.append(
            {
                "url": url,
                "hosts": hosts,
                "method": method,
                "headers": headers,
                "body": body,
                "zero_egress": zero_egress,
                "max_bytes": max_bytes,
            }
        )
        if self.boom_on == len(self.calls):
            raise RuntimeError(f"network down, Authorization: Bearer {KEY}")
        if self.status != 200:
            return self.status, {}, json.dumps({"error": f"bad key {KEY}"}).encode()
        p = urlsplit(url)
        if p.path.endswith("/list/memories"):
            return 200, {}, json.dumps({"memories": self.mems}).encode()
        assert p.path.endswith("/list/documents")
        cur = parse_qs(p.query).get("cursor", [None])[0]
        at = int(cur) if cur else 0
        nxt = str(at + self.per) if at + self.per < len(self.docs) else None
        return (
            200,
            {},
            json.dumps(
                {"documents": self.docs[at : at + self.per], "pagination": {"nextCursor": nxt}}
            ).encode(),
        )


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(egress, "fetch_raw", f)
    monkeypatch.setattr(getpass, "getpass", lambda *a, **k: KEY)
    return f


def _egress(root, on: bool) -> None:
    cfg = config.load(root)
    config.save(root, config.TeamConfig(**{**cfg.__dict__, "zero_egress": on}))


@pytest.fixture
def root(team_root):
    kit.user(kit.store(team_root), "root", "admin")
    _egress(team_root, False)
    return team_root


def run(root, out, *extra, ns="acme") -> int:
    return teamimport.cli_import(
        [
            "fetch",
            "--root",
            str(root),
            "--from",
            "supermemory",
            "--namespace",
            ns,
            "--out",
            str(out),
            *extra,
        ]
    )


def lines(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text("utf-8").splitlines()]


def audit_rows(root) -> list[dict]:
    return [
        r
        for f in sorted((root / "server" / "audit").glob("*.jsonl"))
        for x in f.read_text("utf-8").splitlines()
        if (r := json.loads(x))["action"] == "import.fetch"
    ]


def leaked(root, out, capsys, caplog) -> bool:
    """Is the key in stdout, stderr, the logs, the output folder, the cursor file or anywhere in
    the team root (last-fetch, audit)?"""
    cap = capsys.readouterr()
    blob = cap.out + cap.err + caplog.text
    for base in (root, out, out.with_name(out.name + ".cursor.json")):
        for f in [base] if base.is_file() else base.rglob("*") if base.is_dir() else []:
            if f.is_file():
                blob += f.read_bytes().decode("utf-8", "replace")
    return "SECRETKEY" in blob


def test_a_run_saves_the_export_and_every_call_is_to_the_vendor(root, tmp_path, fake):
    out = tmp_path / "dump"
    assert run(root, out) == 0
    assert [d["id"] for d in lines(out / "documents.jsonl")] == [d["id"] for d in DOCS]
    assert [m["id"] for m in lines(out / "memories.jsonl")] == ["m1", "m2"]
    assert len(fake.calls) == 4  # memories, then three document pages
    for c in fake.calls:
        p = urlsplit(c["url"])
        assert (p.scheme, p.hostname, c["hosts"]) == ("https", HOST, (HOST,))
        assert c["headers"]["Authorization"] == f"Bearer {KEY}" and c["zero_egress"] is False
        assert c["method"] == "POST"  # only the two read-only list routes
        assert p.path in ("/ns/acme/list/memories", "/ns/acme/list/documents")
        assert json.loads(c["body"]) in ({}, {"include": {"content": True}})
    assert "limit=100" in fake.calls[1]["url"] and "cursor=2" in fake.calls[2]["url"]
    assert not (tmp_path / "dump.cursor.json").exists()


def test_the_output_reads_back_through_the_core_reader(root, tmp_path, fake):
    out = tmp_path / "dump"
    assert run(root, out) == 0
    assert len(list(mem_supermemory.read(out))) == len(DOCS) + len(MEMS)


def test_the_namespace_is_quoted_and_an_empty_one_refused(root, tmp_path, fake):
    assert run(root, tmp_path / "a", ns="a b/../c") == 0
    assert urlsplit(fake.calls[0]["url"]).path == "/ns/a%20b%2F..%2Fc/list/memories"
    n = len(fake.calls)
    assert run(root, tmp_path / "b", ns="") == 1 and len(fake.calls) == n


def test_an_interrupted_run_resumes_from_the_cursor_and_has_each_document_once(
    root, tmp_path, fake
):
    out, cur = tmp_path / "dump", tmp_path / "dump.cursor.json"
    fake.boom_on = 3  # memories ok, page 1 ok, page 2 raises
    assert run(root, out) == 1
    assert json.loads(cur.read_text("utf-8")) == {
        "route": "documents",
        "cursor": "2",
        "namespace": "acme",
    }
    assert [d["id"] for d in lines(out / "documents.jsonl")] == ["d0", "d1"]
    fake.boom_on, fake.calls[:] = None, []
    assert run(root, out) == 0
    assert not any(c["url"].endswith("/list/memories") for c in fake.calls)  # not asked again
    assert "cursor=2" in fake.calls[0]["url"]
    assert [d["id"] for d in lines(out / "documents.jsonl")] == [d["id"] for d in DOCS]
    assert len(lines(out / "memories.jsonl")) == 2 and not cur.exists()


def test_a_crash_between_the_lines_and_the_cursor_does_not_double_a_document(root, tmp_path, fake):
    out = tmp_path / "dump"
    assert run(root, out) == 0
    # the lines of the last page are in, a cursor still points at it: a rerun re-reads that page
    (tmp_path / "dump.cursor.json").write_text(
        json.dumps({"route": "documents", "cursor": "2", "namespace": "acme"}), "utf-8"
    )
    assert run(root, out) == 0
    assert [d["id"] for d in lines(out / "documents.jsonl")] == [d["id"] for d in DOCS]


def test_a_finished_export_is_not_overwritten_without_a_cursor(root, tmp_path, fake):
    out = tmp_path / "dump"
    assert run(root, out) == 0
    n = len(fake.calls)
    assert run(root, out) == 1 and len(fake.calls) == n


def test_a_cursor_for_another_namespace_is_refused(root, tmp_path, fake):
    out = tmp_path / "dump"
    fake.boom_on = 3
    assert run(root, out) == 1
    fake.boom_on = None
    n = len(fake.calls)
    assert run(root, out, ns="other") == 1 and len(fake.calls) == n


@pytest.mark.parametrize("how", ["boom", 401, 500, 429])
def test_the_key_never_leaves_the_prompt(root, tmp_path, fake, capsys, caplog, how):
    caplog.set_level(logging.DEBUG)
    out = tmp_path / "dump"
    if how == "boom":
        fake.boom_on = 2
    else:
        fake.status = how
    assert run(root, out) == 1
    word = {"boom": "RuntimeError", 401: "unauthorized", 500: "server_error", 429: "rate_limited"}[
        how
    ]
    assert word in capsys.readouterr().err
    rec = audit_rows(root)
    assert len(rec) == 1 and rec[0]["result"] == "failed"
    assert not leaked(root, out, capsys, caplog)


def test_a_success_leaves_one_counts_only_audit_record_and_a_last_fetch_file(
    root, tmp_path, fake, capsys, caplog
):
    out = tmp_path / "dump"
    assert run(root, out) == 0
    rec = audit_rows(root)
    assert len(rec) == 1 and rec[0]["result"] == "ok"
    assert rec[0]["meta"] == {"memories": 2, "documents": 5, "pages": 4}
    last = json.loads((root / "server" / "imports" / "last-fetch.json").read_text("utf-8"))
    assert (last["tool"], last["host"], last["items"]) == ("supermemory", HOST, 7)
    assert last["date"].startswith("20")
    assert not leaked(root, out, capsys, caplog)
    rows = [r for r in rootmod.doctor_rows(root) if r[1] == "Last import fetch"]
    assert len(rows) == 1 and rows[0][0] == "PASS"
    assert "supermemory" in rows[0][2] and "7" in rows[0][2]


def test_the_doctor_says_none_yet(root):
    rows = [r for r in rootmod.doctor_rows(root) if r[1] == "Last import fetch"]
    assert len(rows) == 1 and "none yet" in rows[0][2]


class TestZeroEgress:
    @pytest.fixture(autouse=True)
    def on(self, root):
        _egress(root, True)

    def test_refused_without_allow_host(self, root, tmp_path, fake, capsys):
        assert run(root, tmp_path / "d") == 1 and not fake.calls
        assert "zero_egress" in capsys.readouterr().err

    @pytest.mark.parametrize(
        "host",
        ["api.supermemory.ai.evil.test", "evil.test", "API.supermemory.ai", "supermemory.ai"],
    )
    def test_refused_with_a_wrong_host(self, root, tmp_path, fake, host):
        assert run(root, tmp_path / "d", "--allow-host", host) == 1 and not fake.calls

    def test_runs_with_the_exact_host(self, root, tmp_path, fake):
        assert run(root, tmp_path / "d", "--allow-host", HOST) == 0
        assert fake.calls and all(c["zero_egress"] is False for c in fake.calls)


@pytest.mark.parametrize("typed", ["  ", "k\r\nX-Evil: 1"])
def test_an_empty_or_header_breaking_key_refuses_before_any_call(
    root, tmp_path, fake, monkeypatch, typed
):
    monkeypatch.setattr(getpass, "getpass", lambda *a, **k: typed)
    assert run(root, tmp_path / "d") == 1 and not fake.calls


def test_the_key_is_never_a_flag_or_an_environment_variable(root, tmp_path, fake, monkeypatch):
    monkeypatch.setenv("SUPERMEMORY_API_KEY", "from-env")
    with pytest.raises(SystemExit):
        run(root, tmp_path / "d", "--key", "x")
    assert run(root, tmp_path / "d") == 0
    assert all(c["headers"]["Authorization"] == f"Bearer {KEY}" for c in fake.calls)


def test_a_non_json_answer_stops_with_a_reason(root, tmp_path, fake, monkeypatch, capsys):
    monkeypatch.setattr(egress, "fetch_raw", lambda *a, **k: (200, {}, b"<html>"))
    assert run(root, tmp_path / "d") == 1 and "bad_answer" in capsys.readouterr().err


def test_a_cursor_that_does_not_move_stops_the_run(root, tmp_path, monkeypatch, capsys):
    def stuck(url, **k):
        if url.split("?")[0].endswith("/list/memories"):
            return 200, {}, b'{"memories": []}'
        return 200, {}, b'{"documents": [{"id": "x"}], "pagination": {"nextCursor": "same"}}'

    monkeypatch.setattr(egress, "fetch_raw", stuck)
    monkeypatch.setattr(getpass, "getpass", lambda *a, **k: KEY)
    assert run(root, tmp_path / "d") == 1 and "bad_answer" in capsys.readouterr().err


@pytest.mark.parametrize(
    "answer",
    [
        b'{"documents": '
        + b"[" * 200_000
        + b"]" * 200_000
        + b"}",  # nested past the parser's depth
        # a cursor quote() cannot send
        rb'{"documents": [], "pagination": {"nextCursor": "\ud800"}}',
    ],
)
def test_a_hostile_answer_stops_with_a_reason_not_a_traceback(
    root, tmp_path, monkeypatch, capsys, answer
):
    def hostile(url, **k):
        if url.split("?")[0].endswith("/list/memories"):
            return 200, {}, b'{"memories": []}'
        return 200, {}, answer

    monkeypatch.setattr(egress, "fetch_raw", hostile)
    monkeypatch.setattr(getpass, "getpass", lambda *a, **k: KEY)
    assert run(root, tmp_path / "d") == 1 and "bad_answer" in capsys.readouterr().err


def test_a_lone_surrogate_in_a_text_is_saved_escaped(root, tmp_path, monkeypatch):
    docs = [{"id": "s1", "content": "half a pair \ud800 here"}]
    monkeypatch.setattr(egress, "fetch_raw", Fake(docs=docs))
    monkeypatch.setattr(getpass, "getpass", lambda *a, **k: KEY)
    assert run(root, tmp_path / "d") == 0
    assert lines(tmp_path / "d" / "documents.jsonl") == docs


def test_a_cursor_file_with_a_list_for_a_route_is_refused(root, tmp_path, fake, capsys):
    (tmp_path / "d.cursor.json").write_text(
        json.dumps({"route": [], "cursor": None, "namespace": "acme"}), "utf-8"
    )
    assert run(root, tmp_path / "d") == 1 and "bad_cursor_file" in capsys.readouterr().err
    assert not fake.calls


def test_a_resume_does_not_double_a_document_with_no_id(root, tmp_path, monkeypatch):
    docs = [{"title": f"No id {i}", "content": f"Text {i}."} for i in range(4)]
    f = Fake(docs=docs)
    monkeypatch.setattr(egress, "fetch_raw", f)
    monkeypatch.setattr(getpass, "getpass", lambda *a, **k: KEY)
    out = tmp_path / "dump"
    assert run(root, out) == 0
    (tmp_path / "dump.cursor.json").write_text(
        json.dumps({"route": "documents", "cursor": "2", "namespace": "acme"}), "utf-8"
    )
    assert run(root, out) == 0
    assert lines(out / "documents.jsonl") == docs
