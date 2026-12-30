"""The shell when this computer has joined a hub: Home facts from the hub, Search on Enter, the
Brain line. A fake transport stands in for ssh. The search tests send the query through the real
token rule (`SshTransport.argv`), the real forced-command gate (`remote.gate.check`) and the real
hub handler (`remote.serve.main`), and show that a query of spaces, quotes, `;`, `$()`, backticks
and newlines reaches `recall` as the exact string and never as an ssh token or a shell word."""

from __future__ import annotations

import io
import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from remote_cfg import make_cfg

from keepfold.cli import search as cli_search
from keepfold.remote import config as remote_config
from keepfold.remote import gate, serve, transport
from keepfold.tui import boot, hubcall, jobs
from keepfold.tui.boot import Ctx, Outcome
from keepfold.tui.pages import search
from keepfold.tui.state import Shell

NOW = datetime(2026, 12, 30, 9, 41).timestamp()
HOSTILE = (
    "a b; $(touch PWNED) `id` \"q\" 's' | cat > x && y\nsecond line\r\n\\ ~ * \u202e \x1b[31mred"
)
FACTS = {
    "counts": {"note": 40, "concept": 2},
    "pages": 42,
    "changed_since_yesterday": 3,
    "recent": [{"id": "n1", "kind": "note", "title": "Hub side page", "mtime_ns": 1}],
    "due": 5,
    "due_titles": ["Due on the hub"],
    "status": {
        "brain": {"running": True, "pid": 9},
        "index": {"state": "ready", "pages": 42},
        "ai_apps": True,
    },
}
PROBE = {"server": {"version": "0.21.9"}, "error": None, "ms": 41}
DOWN = transport.RunResult(255, b"", ["ssh: connect to host hub: Connection refused"])


def ok(payload) -> transport.RunResult:
    return transport.RunResult(0, json.dumps(payload).encode(), [])


class FakeLink:
    """`transport.run` with no ssh: answers from a list, keeps every call."""

    def __init__(self, *replies: transport.RunResult) -> None:
        self.replies, self.calls = list(replies), []

    def __call__(self, cfg, tokens, stdin_bytes, cap_s):
        self.calls.append((list(tokens), stdin_bytes, cap_s))
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


@pytest.fixture
def hub_cfg(monkeypatch):
    cfg = make_cfg(host="hub.example", keepfold_path="keepfold")
    monkeypatch.setattr(remote_config, "load", lambda: cfg)
    monkeypatch.setattr(Shell, "_hub_config", lambda self: cfg)
    return cfg


def link(monkeypatch, *replies) -> FakeLink:
    fake = FakeLink(*replies)
    monkeypatch.setattr(transport, "run", fake)
    return fake


def screen_text(frame) -> str:
    return "\n".join("".join(cell[0] for cell in row).rstrip() for row in frame.cells)


def make_shell(*, home=None, hub=PROBE) -> Shell:
    ctx = Ctx(joined=True)
    ctx.hub, ctx.home = dict(hub), home
    shell = Shell(ctx, spawner=jobs.Spawner(threaded=False))
    shell.page = "home"
    return shell


# ---------- Home ----------


def test_home_facts_come_from_the_hub_in_one_call(hub_cfg, monkeypatch):
    fake = link(monkeypatch, ok(FACTS))
    ctx = Ctx(joined=True)
    ctx.hub = dict(PROBE)
    out = boot.step_hub_home(ctx)
    assert out == Outcome(boot.OK, "42") and ctx.home == FACTS
    ((tokens, stdin, cap),) = fake.calls
    assert tokens[:3] == ["keepfold", "remote-hook", "home"] and json.loads(stdin) == {}
    assert cap == hubcall.HOME_CAP_S and ctx.hub["home_problem"] == ""


def test_home_draws_the_hubs_numbers(hub_cfg):
    shell = make_shell(home=FACTS)
    text = screen_text(shell.canvas(120, 34, NOW))
    assert "42" in text and "Due on the hub" in text and "Hub side page" in text


def test_an_unreachable_hub_skips_the_call_and_never_hangs(monkeypatch):
    monkeypatch.setattr(transport, "run", lambda *a: pytest.fail("the hub is down"))
    ctx = Ctx(joined=True)
    ctx.hub = {"server": {}, "error": {"class": "network", "line": "x"}, "ms": 5}
    assert boot.step_hub_home(ctx) == Outcome(boot.SKIPPED, "hub_down") and ctx.home is None
    assert boot.step_hub_home(Ctx(joined=True)) == Outcome(boot.SKIPPED, "hub_down")


def test_a_hub_that_dies_after_the_probe_is_a_warning_with_empty_facts(hub_cfg, monkeypatch):
    link(monkeypatch, DOWN)
    ctx = Ctx(joined=True)
    ctx.hub = dict(PROBE)
    assert boot.step_hub_home(ctx) == Outcome(boot.WARN, "network") and ctx.home is None
    shell = make_shell(hub=ctx.hub)
    text = screen_text(shell.canvas(120, 34, NOW))
    assert "no facts sent" in text  # no crash with no facts; the dashes stand


def test_an_old_hub_says_to_update_it(hub_cfg, monkeypatch):
    for code in (2, 126):  # remote-hook's unknown KIND; the gate's "not allowed"
        link(monkeypatch, transport.RunResult(code, b"", ["refused: a hook kind"]))
        assert hubcall.home(hub_cfg) == hubcall.Reply(None, hubcall.OLD_HUB)
    ctx = Ctx(joined=True)
    ctx.hub = dict(PROBE)
    assert boot.step_hub_home(ctx) == Outcome(boot.WARN, "old_hub")
    shell = make_shell(hub=ctx.hub)
    assert "update the hub" in screen_text(shell.canvas(120, 34, NOW))


@pytest.mark.parametrize(
    "answer",
    [b"", b"not json", b"[1]", b"\xff", json.dumps({"pages": "x", "recent": 5}).encode()],
)
def test_a_bad_hub_answer_never_raises(hub_cfg, monkeypatch, answer):
    link(monkeypatch, transport.RunResult(0, answer, []))
    got = hubcall.home(hub_cfg)
    assert got.problem in ("bad_reply", "noise") or got.data["recent"] == []  # a problem, no raise


def test_the_hub_cannot_put_an_escape_on_the_screen(hub_cfg, monkeypatch):
    evil = {
        **FACTS,
        "recent": [{"id": "e", "kind": "note", "title": "t\x1b[2Jx\u202e", "mtime_ns": 1}],
    }
    evil["due_titles"] = ["\x9b31m due"]
    link(monkeypatch, ok(evil))
    got = hubcall.home(hub_cfg).data
    blob = json.dumps(got, ensure_ascii=False)
    assert not any(bad in blob for bad in ("\x1b", "\u202e", "\x9b"))


# ---------- Search ----------


def type_and_enter(shell: Shell, text: str) -> None:
    shell.set_text(text, NOW)
    shell.handle("ENTER", NOW)
    shell.spawner.pump()


def test_enter_asks_the_hub_and_draws_its_matches(hub_cfg, monkeypatch):
    hits = [
        {"score": 0.91, "match": "meaning", "id": "notes/a", "title": "Alpha page", "via": None},
        {"score": 0.5, "match": "keyword", "id": "notes/b", "title": "Beta page", "via": "notes/a"},
    ]
    fake = link(monkeypatch, ok({"hits": hits}))
    shell = make_shell()
    shell.goto("search", NOW)
    type_and_enter(shell, "alpha and beta")
    text = screen_text(shell.canvas(120, 34, NOW))
    assert "Alpha page" in text and "Beta page" in text and "via notes/a" in text
    assert "2 matches" in text and "on the hub" in text
    ((tokens, stdin, _),) = fake.calls
    assert tokens[:3] == ["keepfold", "remote-hook", "recall"]
    assert json.loads(stdin) == {"query": "alpha and beta", "limit": 20}


def test_an_empty_box_does_not_call_the_hub(hub_cfg, monkeypatch):
    fake = link(monkeypatch, ok({"hits": []}))
    shell = make_shell()
    shell.goto("search", NOW)
    type_and_enter(shell, "   ")
    assert fake.calls == []


def test_search_problems_are_said_not_raised(hub_cfg, monkeypatch):
    shell = make_shell()
    shell.goto("search", NOW)
    link(monkeypatch, DOWN)
    type_and_enter(shell, "x")
    assert "did not work (network)" in screen_text(shell.canvas(120, 34, NOW))
    link(monkeypatch, transport.RunResult(126, b"", ["refused"]))
    type_and_enter(shell, "y")
    assert "Update keepfold on the hub" in screen_text(shell.canvas(120, 34, NOW))
    link(monkeypatch, ok({"hits": []}))
    type_and_enter(shell, "z")
    assert "No matches" in screen_text(shell.canvas(120, 34, NOW))


def test_only_the_latest_hub_answer_counts(hub_cfg, monkeypatch):
    link(
        monkeypatch,
        ok({"hits": [{"score": 1, "match": "m", "id": "old", "title": "Old", "via": None}]}),
    )
    shell = make_shell()
    shell.goto("search", NOW)
    shell.set_text("first", NOW)
    shell.handle("ENTER", NOW)  # not pumped: its answer is still out
    link(
        monkeypatch,
        ok({"hits": [{"score": 1, "match": "m", "id": "new", "title": "New", "via": None}]}),
    )
    shell.set_text("second", NOW)
    shell.handle("ENTER", NOW)
    shell.spawner.pump()
    text = screen_text(shell.canvas(120, 34, NOW))
    assert "New" in text and "Old" not in text


def end_to_end(monkeypatch, capsys):
    """`transport.run` that is the whole path to the hub without ssh: the client's token rule,
    the forced-command gate, and `serve.main` reading stdin. Records what each stage saw."""
    seen = SimpleNamespace(tokens=None, gated=None, query=None, limit=None)

    def fake_run(cfg, tokens, stdin_bytes, cap_s):
        transport.SshTransport(cfg).argv(tokens)  # raises ValueError on a token the rule refuses
        seen.tokens = list(tokens)
        seen.gated = gate.check(list(tokens))  # what sshd's forced command would run
        monkeypatch.setattr(
            cli_search,
            "recall_json",
            lambda v, q, *, limit: (
                setattr(seen, "query", q),
                setattr(seen, "limit", limit),
                [{"score": 0.5, "match": "keyword", "id": "p", "title": "P", "via": None}],
            )[2],
        )
        monkeypatch.setattr(serve, "_served_root", lambda probe: __import__("pathlib").Path("."))
        capsys.readouterr()
        code = serve.main(seen.gated[1:], io.BytesIO(stdin_bytes))
        out, err = capsys.readouterr()
        return transport.RunResult(code, out.encode(), [err] if err else [])

    monkeypatch.setattr(transport, "run", fake_run)
    return seen


@pytest.mark.parametrize(
    "query",
    [
        HOSTILE,
        "two words",
        'it\'s a "quote"',
        "a;b",
        "$(id)",
        "`id`",
        "line one\nline two",
        "a && b || c",
        "--vault /etc",  # reads like a flag: still only words
        "../../etc/passwd",
        "\u00e9\u4e2d\U0001f600",
    ],
)
def test_a_query_reaches_recall_as_the_exact_string_and_never_as_a_token(
    hub_cfg, monkeypatch, capsys, query
):
    seen = end_to_end(monkeypatch, capsys)
    got = hubcall.recall(hub_cfg, query)
    assert got.problem == "" and [h["id"] for h in got.data] == ["p"]
    assert seen.query == query and seen.limit == hubcall.LIMIT
    # the ssh tokens (and so the gate's argv) carry the program, the hook and its protocol flags
    # only: no part of the query is in them
    assert seen.tokens == ["keepfold", "remote-hook", "recall", "--remote-protocol", "1"]
    assert seen.gated == ["remote-hook", "recall", "--remote-protocol", "1"]


def test_the_token_rule_still_refuses_a_query_as_a_token(hub_cfg):
    """The way out was stdin, not a looser rule: spaces and shell characters stay refused."""
    for token in ("two words", "a;b", "$(id)", "`id`", "it's", 'say "x"', "a\nb", "a|b", "a&b"):
        with pytest.raises(ValueError):
            transport.SshTransport(hub_cfg).argv(["keepfold", "remote-hook", "recall", token])
    assert not transport.TOKEN_RE.fullmatch(" ")


def test_the_hub_answer_is_data_too(hub_cfg, monkeypatch):
    evil = [
        {"score": float("nan"), "match": "\x1b[1m", "id": "a\x1b[2Jb", "title": "T\u202e", "via": 5}
    ]
    link(monkeypatch, transport.RunResult(0, json.dumps({"hits": evil}).encode(), []))
    (hit,) = hubcall.recall(hub_cfg, "x").data
    blob = json.dumps(hit, ensure_ascii=False)
    assert not any(bad in blob for bad in ("\x1b", "\u202e")) and hit["score"] is None
    assert hubcall.clean_hits({"not": "hits"}) is None and hubcall.clean_hits([1]) is None


def test_search_hub_find_reads_the_hub_config_off_the_draw_thread(monkeypatch):
    monkeypatch.setattr(remote_config, "load", lambda: None)
    assert search.find_on_hub("x").problem == "not_joined"


# ---------- Brain ----------


def test_brain_says_the_map_is_on_the_hub_and_reads_no_blob(monkeypatch):
    from keepfold.tui import data

    monkeypatch.setattr(data, "_blob", lambda root: pytest.fail("no local blob when joined"))
    monkeypatch.setattr(transport, "run", lambda *a: pytest.fail("the blob is not sent over ssh"))
    shell = make_shell()
    shell.goto("brain", NOW)
    shell.spawner.pump()
    for size in ((150, 40), (120, 34), (80, 24)):
        text = screen_text(shell.canvas(*size, NOW))
        assert "Your topic map is on the hub: keepfold app there" in text


def test_study_stays_off_when_joined():
    shell = make_shell()
    shell.goto("today", NOW)
    assert "Study on the hub: keepfold app there" in screen_text(shell.canvas(120, 34, NOW))


def test_a_query_longer_than_the_hub_takes_is_cut_not_reported_as_an_old_hub(
    hub_cfg, monkeypatch, capsys
):
    from keepfold.remote.serve import QUERY_MAX

    seen = end_to_end(monkeypatch, capsys)
    got = hubcall.recall(hub_cfg, "w" * (QUERY_MAX + 500))
    assert got.problem == "" and seen.query == "w" * QUERY_MAX


# ---------- the hub config is read once, off the draw loop ----------


def test_the_first_frame_reads_no_remote_json(monkeypatch):
    monkeypatch.setattr(remote_config, "load", lambda: pytest.fail("remote.json read in draw"))
    screen_text(make_shell().canvas(120, 34, NOW))


@pytest.mark.parametrize("content", [None, "", '{"version": 1, "host"', "[]", "\ufeff{}", "\x00"])
def test_a_missing_or_bad_remote_json_gives_a_frame_and_no_host(content, tmp_path):
    from keepfold.remote import remote_json_path

    path = remote_json_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if content is not None:
        path.write_text(content, encoding="utf-8")
    ctx = Ctx(joined=True)
    assert boot.step_hub(ctx).state == boot.FAIL and ctx.hub_cfg is None
    shell = Shell(ctx, spawner=jobs.Spawner(threaded=False))
    assert shell.host == "" and "KEEPFOLD" in screen_text(shell.canvas(120, 34, NOW))


def test_the_hub_step_keeps_the_config_it_read_for_the_shell(hub_cfg, monkeypatch):
    monkeypatch.setattr(Shell, "_hub_config", Shell.__dict__["_hub_config"])  # the real one
    monkeypatch.setattr(boot_status(), "probe", lambda cfg, cap: ({}, None, 3))
    ctx = Ctx(joined=True)
    assert boot.step_hub(ctx).state == boot.OK
    assert Shell(ctx).host == "hub.example"


def boot_status():
    from keepfold.remote import status

    return status
