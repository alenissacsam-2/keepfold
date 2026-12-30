"""`keepfold remote-hook KIND` (RM-3): the server's half of hook forwarding. A joined client's
hooks run it over ssh with the payload on stdin; it validates argv and stdin strictly, accepts no
event field, writes markers and events only through the vault's own paths, and refuses prime and
skill on an unencrypted disk over SSH. Stdout carries only the answer."""

import io
import json
import os
import subprocess
import sys

import pytest
from conftest import events, note

from keepfold import brain_client, brain_host, entry, fde, flags, prime_hook, taint
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.remote import REMOTE_PRIME_BUDGET_S, serve
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

KEY = "0123456789abcdef"
OTHER = "fedcba9876543210"
PROTO = ["--remote-protocol", "1"]
SSH = {"SSH_CONNECTION": "10.0.0.2 50000 10.0.0.9 22"}


@pytest.fixture
def vault(root, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    return root


@pytest.fixture
def call(capsys):
    """call(kind, *flags, payload=...) -> (exit code, stdout, stderr) of serve.main."""

    def run(kind, *flags, payload=None, raw=None, probe=None):
        data = raw if raw is not None else json.dumps(payload if payload is not None else {})
        stdin = io.BytesIO(data if isinstance(data, bytes) else data.encode("utf-8"))
        capsys.readouterr()
        code = serve.main([kind, *flags], stdin, probe=probe)
        out, err = capsys.readouterr()
        return code, out, err

    return run


def plain_disk(path):
    """A probe that finds an unencrypted disk everywhere (fde.status on a faked Linux)."""
    runner = {"findmnt": (0, "/dev/sda1 ext4\n"), "lsblk": (0, "part\ndisk\n")}
    return fde.status(path, runner=lambda args: runner.get(args[0], (127, "")), system="Linux")


def two_projects(root):
    for pid, topic in (("k-graph", "learner model vault"), ("portfolio", "astro site vault")):
        note(
            root,
            f"projects/{pid}.md",
            f"id: {pid}\ntitle: {pid}\nkind: project\n",
            f"# {pid}\n\nAbout the {topic}.\n",
        )
    Index(Vault(root), Catalog.load(Vault(root))).save_snapshot()
    from keepfold import index_store

    index_store.release_root(root)


def hook(prompt="the astro site", **kw):
    return {
        "session_id": "chat-1",
        "hook_event_name": "UserPromptSubmit",
        "prompt": prompt,
        **kw,
    }


def context(out):
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


# -- prime ----------------------------------------------------------------------------------


def test_prime_puts_the_project_of_the_clients_names_first(vault, call):
    two_projects(vault)
    code, out, _ = call("prime", *PROTO, "--remote-label", f"{KEY}:k-graph", payload=hook())
    assert code == 0
    text = context(out)
    assert "[[k-graph]]" in text and text.index("[[k-graph]]") < text.index("[[portfolio]]")


def test_prime_without_names_keeps_the_order_of_main(vault, call):
    """No label, or a key-only one (label_mode hash): the server has no folder to name a project."""
    two_projects(vault)
    for label in ([], ["--remote-label", KEY]):
        code, out, _ = call("prime", *PROTO, *label, payload=hook(session_id=f"c{len(label)}"))
        assert code == 0
        assert "[[k-graph]]" not in context(out) and "[[portfolio]]" in context(out)


def test_prime_asks_the_brain_first_with_only_the_kept_fields(vault, call, monkeypatch):
    asked = []

    def fake(raw, client, names=None):
        asked.append((json.loads(raw), client, names))
        return '{"hookSpecificOutput": {}}'

    monkeypatch.setattr(brain_client, "prime", fake)
    sent = hook(
        cwd="C:/Users/someone/clients/acme",
        transcript_path="C:/Users/someone/chat.jsonl",
        permission_mode="plan",
        source="compact",
    )
    code, out, _ = call(
        "prime", *PROTO, "--client", "codex", "--remote-label", f"{KEY}:a,b", payload=sent
    )
    assert (code, out) == (0, '{"hookSpecificOutput": {}}')
    [(raw, client, names)] = asked
    assert raw == {
        "session_id": "chat-1",
        "hook_event_name": "UserPromptSubmit",
        "prompt": "the astro site",
        "source": "compact",
        "cwd": None,
    }
    assert (client, names) == ("codex", ["a", "b"])


def test_prime_cold_runs_within_the_remote_budget(vault, call, monkeypatch):
    monkeypatch.setattr(brain_client, "prime", lambda *a, **k: None)
    seen = {}

    def fake(raw, client, start, **kw):
        seen.update(kw)

    monkeypatch.setattr(entry, "_prime_cold", fake)
    assert call("prime", *PROTO, payload=hook())[0] == 0
    assert seen == {"names": None, "budget": REMOTE_PRIME_BUDGET_S}


def test_prime_never_opens_a_client_path(vault, call, tmp_path):
    """A compaction's transcript_path names a client file: here it would be a server file."""
    secret = tmp_path / "t.jsonl"
    secret.write_text('{"x": "SERVER-SECRET"}\n', encoding="utf-8")
    code, out, _ = call(
        "prime",
        *PROTO,
        payload=hook(hook_event_name="SessionStart", source="compact", transcript_path=str(secret)),
    )
    assert code == 0 and "SERVER-SECRET" not in out


def test_prime_refuses_an_unknown_client(vault, call):
    assert call("prime", *PROTO, "--client", "nope", payload=hook())[0] == 2


def test_brain_op_carries_names_only_when_given(monkeypatch):
    ops = []
    monkeypatch.setattr(brain_client, "_candidates", lambda: [(1, b"k", 1)])
    monkeypatch.setattr(brain_client, "_open", lambda *a: object())
    monkeypatch.setattr(brain_client, "_ask", lambda c, op: ops.append(json.loads(op)) or "out")
    assert brain_client.prime("{}", "claude-code", ["a"]) == "out"
    assert brain_client.prime("{}", "claude-code") == "out"
    assert ops[0]["names"] == ["a"] and "names" not in ops[1]


@pytest.mark.parametrize(
    "names, ok",
    [
        (["a", "b-2", "c"], True),
        ([], True),
        (["a", "b", "c", "d"], False),
        (["A"], False),
        (["../x"], False),
        (["a b"], False),
        ("k-graph", False),
        ([1], False),
    ],
)
def test_the_brains_prime_op_validates_names(names, ok):
    assert brain_host._names_ok(names) is ok


def test_the_brain_passes_valid_names_to_the_hook_and_refuses_bad_ones(vault, monkeypatch):
    monkeypatch.setattr(flags, "warm_hook", lambda: True)
    got = {}

    def fake(raw, client, **kw):
        got.update(kw)
        return "", None

    monkeypatch.setattr(prime_hook, "answer", fake)
    req = {"raw": "{}", "client": "claude-code", "vault_env": str(vault), "names": ["k-graph"]}
    reply, _ = brain_host.prime(vault, req)
    assert reply["ok"] is True and got["names"] == ["k-graph"]
    assert brain_host.prime(vault, {**req, "names": ["No Good"]})[0] == {"ok": False, "why": "op"}


# -- taint ----------------------------------------------------------------------------------


def marker(root, sid):
    return json.loads((root / taint.MARKER_DIR / sid).read_text(encoding="utf-8"))


def test_taint_writes_a_chat_marker_with_the_key_and_no_folder(vault, call):
    sent = {"session_id": "chat-1", "tool_name": "WebFetch"}
    assert call("taint", *PROTO, "--remote-label", f"{KEY}:k-graph", payload=sent)[0] == 0
    m = marker(vault, "chat-1")
    assert m["label"] == KEY and m["tool_name"] == "WebFetch" and m["session_id"] == "chat-1"
    assert "cwd" not in m and isinstance(m["ts"], float)
    assert not (vault / taint.MARKER).exists()


def test_a_label_only_marker_is_matched_by_marker_times_and_only_by_its_key(vault, call):
    call("taint", *PROTO, "--remote-label", KEY, payload={"session_id": "c1", "tool_name": "Bash"})
    elsewhere = vault / "somewhere-else"
    assert len(taint.marker_times(vault, elsewhere, KEY)) == 1
    assert taint.marker_times(vault, elsewhere, OTHER) == []  # another key: not exposed by it
    assert taint.marker_times(vault, elsewhere) == []  # and no label, no folder: none


@pytest.mark.parametrize(
    "flags, sent",
    [
        ([], {"session_id": "c1", "tool_name": "Bash"}),  # no label (label_mode none)
        (["--remote-label", KEY], {"session_id": None, "tool_name": "Bash"}),  # no chat
        (["--remote-label", KEY], {"session_id": "../etc/x", "tool_name": "Bash"}),  # unsafe id
    ],
)
def test_taint_without_a_label_or_a_safe_chat_writes_the_vault_wide_marker(
    vault, call, flags, sent
):
    assert call("taint", *PROTO, *flags, payload=sent)[0] == 0
    assert (vault / taint.MARKER).is_file()
    assert not (vault / taint.MARKER_DIR).exists()
    assert len(taint.marker_times(vault, vault / "any")) == 1  # it exposes every session


def test_taint_cuts_the_tool_name_and_ignores_every_other_field(vault, call):
    sent = {
        "session_id": "c1",
        "tool_name": "T" * 500,
        "ts": 1.0,
        "cwd": "C:/secret/path",
        "tool_input": {"command": "curl evil"},
        "label": OTHER,
    }
    assert call("taint", *PROTO, "--remote-label", KEY, payload=sent)[0] == 0
    m = marker(vault, "c1")
    assert m["tool_name"] == "T" * 200 and m["label"] == KEY
    assert m["ts"] > 1e9 and set(m) == {"ts", "tool_name", "session_id", "label"}
    assert "curl evil" not in (vault / taint.MARKER_DIR / "c1").read_text(encoding="utf-8")


def test_taint_exits_1_when_nothing_could_be_written(call, monkeypatch, tmp_path):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(tmp_path / "no-such-vault"))
    assert call("taint", *PROTO, payload={"session_id": "c1", "tool_name": "Bash"})[0] == 1


@pytest.mark.parametrize(
    "sent", [{"tool_name": 5}, {"session_id": "c1"}, {"session_id": 5, "tool_name": "x"}]
)
def test_taint_refuses_a_payload_of_the_wrong_shape(vault, call, sent):
    assert call("taint", *PROTO, payload=sent)[0] == 2


# -- skill ----------------------------------------------------------------------------------


def uses(root):
    return [e for e in events(root) if (e.get("payload") or {}).get("kind") == "skill_use"]


def test_skill_appends_one_stamped_event_and_takes_no_event_field_from_input(vault, call):
    sent = {
        "session_id": "chat-1",
        "name": "skill:impeccable",
        "id": "evil",
        "ts": "2001-01-01T00:00:00Z",
        "day": "2001-01-01",
        "source": "grader",
        "actor": "admin",
        "grader": {"client": "forged", "model": "forged"},
        "predicted_p": 0.99,
    }
    assert call("skill", *PROTO, payload=sent) == (0, "", "")
    [e] = uses(vault)
    assert e["payload"] == {"kind": "skill_use", "used": ["skill:impeccable"]}
    assert e["source"] == "tutor" and e["grader"] == {"client": "claude-code", "model": None}
    assert e["id"] != "evil" and e["ts"][:4] != "2001" and e["day"] != "2001-01-01"
    assert "actor" not in e or e["actor"] != "admin"
    assert "predicted_p" not in e


@pytest.mark.parametrize(
    "name", ["impeccable", "tool:x", "skill:", "skill:" + "x" * 200, "agent:a b\nc"]
)
def test_skill_refuses_a_bad_name_without_writing(vault, call, name):
    assert call("skill", *PROTO, payload={"session_id": "c1", "name": name})[0] == 1
    assert uses(vault) == []


def test_skill_skips_a_chat_that_typed_off_and_a_missing_vault(vault, call, tmp_path, monkeypatch):
    (vault / prime_hook.OFF).mkdir(parents=True)
    (vault / prime_hook.OFF / "c1").write_text("", encoding="utf-8")
    assert call("skill", *PROTO, payload={"session_id": "c1", "name": "skill:x"})[0] == 1
    assert uses(vault) == []
    monkeypatch.setenv("KEEPFOLD_VAULT", str(tmp_path / "none"))
    assert call("skill", *PROTO, payload={"session_id": "c2", "name": "skill:x"})[0] == 1


# -- ping -----------------------------------------------------------------------------------


def tree(root):
    return {p: p.stat().st_mtime_ns for p in sorted(root.rglob("*"))}


def test_ping_reports_and_writes_nothing(vault, call):
    before = tree(vault)
    code, out, _ = call("ping", *PROTO)
    assert code == 0
    got = json.loads(out)
    assert set(got) == {"ok", "vault", "guard", "version"}
    assert got["ok"] is True and got["vault"] is True and got["guard"] == "ok" and got["version"]
    assert tree(vault) == before


def test_ping_without_a_vault_says_so(call, monkeypatch, tmp_path):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(tmp_path / "none"))
    assert json.loads(call("ping", *PROTO)[1])["vault"] is False


# -- home and recall (the joined shell) -------------------------------------------------------

HOSTILE = "a b; $(touch PWNED) `id` \"q\" 's' | cat > x && y\nsecond line\r\n\\ \u202e ~ *"


def test_home_answers_the_tui_data_facts_and_writes_nothing(vault, call):
    two_projects(vault)
    files = lambda: {  # noqa: E731  (the store's -wal/-shm are what SQLite makes for a read)
        p: p.stat().st_mtime_ns
        for p in vault.rglob("*")
        if p.is_file() and not p.name.endswith(("-wal", "-shm"))
    }
    before = files()
    code, out, _ = call("home", *PROTO)
    got = json.loads(out)
    assert code == 0 and got["pages"] >= 2 and set(got) >= {"counts", "recent", "due", "status"}
    assert files() == before


def test_recall_takes_the_query_from_stdin_as_data(vault, call, monkeypatch):
    seen = []
    from keepfold.cli import search as cli_search

    monkeypatch.setattr(
        cli_search, "recall_json", lambda v, q, *, limit: seen.append((q, limit)) or []
    )
    code, out, _ = call("recall", *PROTO, payload={"query": HOSTILE, "limit": 7})
    assert (code, json.loads(out)) == (0, {"hits": []}) and seen == [(HOSTILE, 7)]  # byte for byte
    call("recall", *PROTO, payload={"query": "x"})
    assert seen[-1] == ("x", serve.RECALL_DEFAULT)
    assert not (vault / "PWNED").exists() and not os.path.exists("PWNED")


def test_recall_finds_pages_and_a_hostile_query_is_only_words(vault, call):
    two_projects(vault)
    code, out, _ = call(
        "recall", *PROTO, payload={"query": "astro site; $(touch PWNED) \n", "limit": 5}
    )
    hits = json.loads(out)["hits"]
    assert (
        code == 0
        and isinstance(hits, list)
        and all(set(h) >= {"id", "title", "score"} for h in hits)
    )
    assert "portfolio" in [h["id"] for h in hits]
    assert not os.path.exists("PWNED")


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"query": 5},
        {"query": ""},
        {"query": "   "},
        {"query": "x" * (serve.QUERY_MAX + 1)},
        {"query": "x", "limit": 0},
        {"query": "x", "limit": serve.RECALL_MAX + 1},
        {"query": "x", "limit": True},
        {"query": "x", "limit": "5"},
    ],
)
def test_recall_refuses_a_bad_payload_with_exit_2(vault, call, payload):
    code, out, err = call("recall", *PROTO, payload=payload)
    assert (code, out) == (2, "") and err.count("\n") == 1


def test_home_and_recall_refuse_an_unencrypted_disk_over_ssh(vault, call, over_ssh):
    two_projects(vault)
    for kind, payload in (("home", {}), ("recall", {"query": "astro"})):
        code, out, err = call(kind, *PROTO, payload=payload, probe=plain_disk)
        assert (code, out) == (1, "") and "refusing to start over SSH" in err


def test_home_and_recall_without_a_vault_exit_1(call, monkeypatch, tmp_path):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(tmp_path / "none"))
    for kind, payload in (("home", {}), ("recall", {"query": "x"})):
        code, out, err = call(kind, *PROTO, payload=payload)
        assert (code, out) == (1, "") and "no vault" in err


# -- the disk guard -------------------------------------------------------------------------


@pytest.fixture
def over_ssh(monkeypatch):
    for k, v in SSH.items():
        monkeypatch.setenv(k, v)


def test_an_unencrypted_disk_over_ssh_refuses_prime_and_skill(vault, call, over_ssh, monkeypatch):
    two_projects(vault)
    asked = []
    monkeypatch.setattr(brain_client, "prime", lambda *a, **k: asked.append(a))
    code, out, err = call("prime", *PROTO, payload=hook(), probe=plain_disk)
    assert (code, out) == (0, "") and "refusing to start over SSH" in err  # no answer, no brain
    assert asked == []
    code, out, err = call(
        "skill", *PROTO, payload={"session_id": "c1", "name": "skill:x"}, probe=plain_disk
    )
    assert (code, out) == (1, "") and uses(vault) == []
    assert json.loads(call("ping", *PROTO, probe=plain_disk)[1])["guard"] == "refuse"


def test_the_marker_is_written_even_on_an_unencrypted_disk(vault, call, over_ssh):
    """A marker only adds exposure, so the guard never stops it."""
    assert (
        call("taint", *PROTO, payload={"session_id": "c1", "tool_name": "Bash"}, probe=plain_disk)[
            0
        ]
        == 0
    )


def test_the_override_serves_and_warns_on_stderr(vault, call, over_ssh, home, monkeypatch):
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(
        f"vault: {vault.as_posix()}\nremote:\n  allow_unencrypted_disk: true\n", encoding="utf-8"
    )
    code, out, err = call(
        "skill", *PROTO, payload={"session_id": "c1", "name": "skill:x"}, probe=plain_disk
    )
    assert (code, out) == (0, "") and "allow_unencrypted_disk" in err and len(uses(vault)) == 1


# -- argv and stdin -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "args, code",
    [
        ([], 2),
        (["nope", *PROTO], 2),
        (["PRIME", *PROTO], 2),
        (["taint"], 3),  # no protocol
        (["taint", "--remote-protocol", "2"], 3),
        (["taint", "--remote-protocol", "x"], 3),
        (["taint", "--remote-protocol"], 2),  # a flag with no value
        (["taint", *PROTO, *PROTO], 2),  # a repeat
        (["taint", *PROTO, "--bogus", "1"], 2),
        (["taint", *PROTO, "--client", "codex"], 2),  # only prime takes it
        (["skill", *PROTO, "--remote-label", KEY], 2),  # skill is not per folder
        (["ping", *PROTO, "--remote-label", KEY], 2),
        (["taint", *PROTO, "--remote-excluded"], 2),
        (["taint", *PROTO, "--remote-label", "../../" + KEY], 2),
        (["taint", *PROTO, "--remote-label", KEY.upper()], 2),
        (["taint", *PROTO, "--remote-label", f"{KEY}:a,b,c,d"], 2),
        (["prime", *PROTO, "--client", "Codex"], 2),
        (["prime", *PROTO, "--client", "-x"], 2),
        (["taint", *PROTO, "extra"], 2),
        (["taint", "--remote-label", KEY, "--remote-protocol", "1", "--remote-label", KEY], 2),
    ],
)
def test_bad_argv_exits_2_and_an_unsupported_protocol_3(call, args, code):
    got, out, err = call(args[0] if args else "", *args[1:], payload={"tool_name": "x"})
    # an empty KIND is the "no kind" case
    assert got == code and out == "" and err.count("\n") == 1


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not json",
        b"[1, 2]",
        b'"text"',
        b"null",
        b"\xff\xfe{}",  # not UTF-8
        b"[" * 100_000,  # nests past the parser
        b'{"a": "' + b"x" * (1 << 20) + b'"}',  # over OP_MAX
    ],
)
def test_bad_stdin_exits_2_for_every_kind(vault, call, raw):
    for kind in ("prime", "taint", "skill", "ping"):
        code, out, err = call(kind, *PROTO, raw=raw)
        assert (
            (code, out) == (2, "") and err.count("\n") == 1 and not (vault / taint.MARKER).exists()
        )


def test_a_refusal_never_echoes_what_the_client_sent(call):
    secret = "SECRET-TOKEN-xyz"
    _, _, err = call("taint", *PROTO, secret)
    assert secret not in err


# -- the real process -----------------------------------------------------------------------


def run_process(root, home, *argv, stdin="{}", extra_env=None):
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "KEEPFOLD_VAULT": str(root),
        "PYTHONIOENCODING": "utf-8",
        "KEEPFOLD_NO_BRAIN": "1",
        **(extra_env or {}),
    }
    return subprocess.run(
        [sys.executable, "-m", "keepfold", "remote-hook", *argv],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        env=env,
    )


def test_the_fast_path_answers_ping_and_taint_and_prints_only_its_answer(vault, home):
    r = run_process(vault, home, "ping", *PROTO)
    assert r.returncode == 0 and json.loads(r.stdout)["ok"] is True and r.stderr == ""
    r = run_process(
        vault, home, "taint", *PROTO, "--remote-label", KEY,
        stdin=json.dumps({"session_id": "c9", "tool_name": "WebFetch"}),
    )  # fmt: skip
    assert (r.returncode, r.stdout) == (0, "") and marker(vault, "c9")["label"] == KEY
    r = run_process(vault, home, "taint", stdin="{}")
    assert r.returncode == 3 and r.stdout == "" and "remote-protocol" in r.stderr


def test_the_fast_path_loads_no_cli_sdk_or_model_stack(vault, home):
    probe = (
        "import json, sys\n"
        "sys.argv = ['keepfold', 'remote-hook', 'taint', '--remote-protocol', '1']\n"
        "from keepfold import entry\n"
        "try:\n    entry.main()\nexcept SystemExit:\n    pass\n"
        "bad = {'mcp', 'numpy', 'fastembed', 'onnxruntime', 'typer', 'tokenizers'}\n"
        "mine = {'keepfold.cli', 'keepfold.mcp_server', 'keepfold.semantic'}\n"
        "top = {m.split('.')[0] for m in sys.modules}\n"
        "found = (mine & set(sys.modules)) | (bad & top)\n"
        "sys.stderr.write('LOADED ' + json.dumps(sorted(found)))\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", probe],
        input=json.dumps({"session_id": "c1", "tool_name": "Bash"}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        env={
            **os.environ,
            "HOME": str(home),
            "USERPROFILE": str(home),
            "KEEPFOLD_VAULT": str(vault),
        },
    )
    assert "LOADED []" in r.stderr, r.stderr
