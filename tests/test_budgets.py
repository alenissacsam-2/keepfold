"""Budget guard rails (v6 CONSENSUS item 2, r1-systems P5): the hook entry points stay light
and closing a session on a mid-size vault stays well inside the 30 s SessionEnd hook."""

import json
import os
import subprocess
import sys
import time

import pytest
from conftest import git

from keepfold import session as session_mod
from keepfold import vault as vault_mod
from keepfold.vault import Vault

# Runs `keepfold <argv1>` as the console script does and reports, even past prime-hook's
# os._exit, every top-level third-party module and every keepfold module it imported.
PROBE = """
import json, os, sys
real_exit = os._exit
def report():
    third = sorted({m.split('.')[0] for m in sys.modules} - set(sys.stdlib_module_names))
    mine = sorted(m for m in sys.modules if m.startswith('keepfold'))
    sys.stderr.write('\\nIMPORTS ' + json.dumps({'third': third, 'keepfold': mine}) + '\\n')
os._exit = lambda c: (report(), real_exit(c))
sys.argv = ['keepfold', sys.argv[1]]
from keepfold import entry
entry.main()
report()
"""
# Heavy imports that would cost seconds on every prompt or tool call. Today both paths also
# import ruamel (taint.config reads the pointer with it; r1-systems P2) and the prime path
# imports fsrs; those are allowed here until P2 lands.
HEAVY = {"mcp", "numpy", "fastembed", "onnxruntime", "typer", "tokenizers"}
HEAVY_KEEPFOLD = {
    "keepfold.mcp_server",
    "keepfold.tools.keepfold",
    "keepfold.semantic",
    "keepfold.cli",
}
# `keepfold remote-hook` runs the same report with its argv after `-c`, and Path.home on the
# folder KEEPFOLD_TEST_HOME names (never the owner's ~/.keepfold)
REMOTE_PROBE = PROBE.replace(
    "sys.argv = ['keepfold', sys.argv[1]]",
    "from pathlib import Path\n"
    "Path.home = classmethod(lambda cls: Path(os.environ['KEEPFOLD_TEST_HOME']))\n"
    "sys.argv = ['keepfold', *sys.argv[1:]]",
)
# what a remote client's Skill or Agent hook must not load: its answer has to land inside the
# client's 3 s cap on a slow server, and the review package, the index and the CLI cost seconds
# (skill_use's playbook check read the tag from review: events holds it now)
REMOTE_SKILL_HEAVY = (
    "keepfold.review",
    "keepfold.index",
    "keepfold.prime",
    "keepfold.cli",
    "keepfold.app",
    "keepfold.semantic",
    "keepfold.mcp_server",
)


# `keepfold mcp` as the console script runs it, stopped where serve() would start stdio: what it
# imported and whether the index build is running yet.
MCP_PROBE = """
import json, sys, threading
from keepfold import catalog, mcp_server
def serve(vault, role, excluded, **kw):
    mcp_server.build_server(vault, role, excluded, **kw)
    third = sorted({m.split('.')[0] for m in sys.modules} - set(sys.stdlib_module_names))
    mine = sorted(m for m in sys.modules if m.startswith('keepfold'))
    indexing = any(t.name == 'keepfold-index' for t in threading.enumerate())
    sys.stderr.write('IMPORTS ' + json.dumps({'third': third, 'keepfold': mine,
                                              'indexing': indexing,
                                              'catalog': bool(catalog._LOADED)}) + '\\n')
mcp_server.serve = serve
sys.argv = ['keepfold', 'mcp', '--vault', sys.argv[1]]
from keepfold import entry
entry.main()
"""


@pytest.fixture
def root(root_committed):
    return root_committed


def test_mcp_start_import_budget(root):
    """0.9.0 speed gate (PLAN-0.9): AI apps wait on `keepfold mcp`'s `initialize` reply. Up
    to it the server skips the CLI (typer and every command's modules), loads no model stack
    and no date rules, has not started the index build, whose Python work would share the
    GIL with the reply (Keepfold.start_index), and has not parsed catalog.yaml (ruamel's
    round trip took ~0.6 s at ~500 entries; Keepfold.catalog)."""
    assert (root / "catalog.yaml").is_file()  # so a parse would show
    r = subprocess.run(
        [sys.executable, "-c", MCP_PROBE, str(root)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    line = next((x for x in r.stderr.splitlines() if x.startswith("IMPORTS ")), None)
    assert line, r.stderr
    got = json.loads(line.removeprefix("IMPORTS "))
    assert "mcp" in got["third"] and "keepfold.mcp_server" in got["keepfold"]  # the path ran
    assert not {"numpy", "fastembed", "onnxruntime", "tokenizers", "typer"} & set(got["third"])
    assert not {"keepfold.cli", "keepfold.app", "keepfold.semantic", "keepfold.dates"} & set(
        got["keepfold"]
    ), got["keepfold"]
    assert got["indexing"] is False
    assert got["catalog"] is False


@pytest.mark.parametrize(
    "cmd, payload",
    [
        (
            "prime-hook",
            {
                "session_id": "c1",
                "hook_event_name": "UserPromptSubmit",
                "prompt": "How do two pointers work?",
            },
        ),
        ("taint", {"session_id": "c1", "tool_name": "WebFetch"}),
    ],
)
def test_hook_import_budget(root, cmd, payload):
    r = subprocess.run(
        [sys.executable, "-c", PROBE, cmd],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        env={**os.environ, "KEEPFOLD_VAULT": str(root)},
    )
    line = next(x for x in r.stderr.splitlines() if x.startswith("IMPORTS "))
    got = json.loads(line.removeprefix("IMPORTS "))
    # the path really ran: prime loaded its module, taint reached the vault write
    assert {"prime-hook": "keepfold.prime_hook", "taint": "keepfold.vault"}[cmd] in got["keepfold"]
    assert not HEAVY & set(got["third"]), got["third"]
    assert not HEAVY_KEEPFOLD & set(got["keepfold"]), got["keepfold"]


def test_remote_skill_import_budget(root, tmp_path):
    """`keepfold remote-hook skill` (a joined client's Skill or Agent call, run over ssh) loads
    no review package, index, CLI, prime or MCP SDK, and no numpy or model stack; it writes its
    skill_use event and exits 0. ruamel stays: taint.config reads config.yaml with it."""
    payload = {"session_id": "c1", "name": "skill:impeccable"}
    r = subprocess.run(
        [sys.executable, "-c", REMOTE_PROBE, "remote-hook", "skill", "--remote-protocol", "1"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        env={
            **os.environ,
            "KEEPFOLD_VAULT": str(root),
            "KEEPFOLD_TEST_HOME": str(tmp_path / "remote-home"),
        },
    )
    line = next(x for x in r.stderr.splitlines() if x.startswith("IMPORTS "))
    got = json.loads(line.removeprefix("IMPORTS "))
    assert r.returncode == 0, r.stderr  # the event was written
    assert "keepfold.skill_hook" in got["keepfold"] and "keepfold.events" in got["keepfold"]
    assert not HEAVY & set(got["third"]), got["third"]
    heavy = [
        m
        for m in got["keepfold"]
        if any(m == h or m.startswith(h + ".") for h in REMOTE_SKILL_HEAVY)
    ]
    assert not heavy, heavy


def test_a_tagged_prompt_saves_without_the_sdk(root):
    """QA 22 Nov: a //tag took the hook from ~0.9 s to ~4 s; the mcp SDK import (~1.6 s) and
    an unused index build were most of it. mcp_server comes in, the SDK does not."""
    payload = {
        "session_id": "c1",
        "hook_event_name": "UserPromptSubmit",
        "prompt": "Explain heaps\n//pref: Replies in British English",
    }
    r = subprocess.run(
        [sys.executable, "-c", PROBE, "prime-hook"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        env={**os.environ, "KEEPFOLD_VAULT": str(root)},
    )
    line = next(x for x in r.stderr.splitlines() if x.startswith("IMPORTS "))
    got = json.loads(line.removeprefix("IMPORTS "))
    assert "keepfold.tools.keepfold" in got["keepfold"] and "Keepfold saved" in r.stdout
    assert not HEAVY & set(got["third"]), got["third"]
    assert "keepfold.semantic" not in got["keepfold"]


# No slow marker in this repo, so the vault stays small enough for a ~10 s test. Since close
# stopped rebuilding the dashboard and index.md (v6 item 5) it takes ~1.4 s here and at 5,000
# pages alike (mostly git), down from ~4 s here and 25-29 s at 5,000.
PAGES = 500


def page(i: int) -> str:
    body = f"Page {i} text about topic t{i % 40}, linking [[r-{(i + 7) % PAGES}]].\n" * 25
    return (
        f'---\ntitle: "Page {i}"\ntags: ["t{i % 40}"]\nrelated: ["[[r-{i + 1}]]"]\n---\n'
        f"# Page {i}\n\n{body}"
    )


@pytest.mark.slow  # about 10 s here
@pytest.mark.perf  # a 5 s timing bound: it fails when other work loads every core
def test_close_budget(root, monkeypatch):
    (root / "resources").mkdir()
    for i in range(PAGES):
        (root / "resources" / f"r-{i}.md").write_text(page(i), encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "pages")
    mgr = session_mod.SessionManager(Vault(root))
    mgr.start("learn")
    mgr.note("logged")  # a learning log, so the close is the full (not the quiet) pipeline
    # Windows' virus scan holds the first open of each new file (~6 ms each, half the time
    # here); read each once so the bound times Keepfold, not the scanner. Real pages are old.
    for p in root.rglob("*.md"):
        p.read_bytes()
    monkeypatch.setattr(vault_mod, "_PARSED", {})  # a cold parse, as in the SessionEnd sweep
    scanned = []  # v6 T7: the commit-time secret scan reads only the files being committed
    real_pattern = session_mod.secret_pattern
    monkeypatch.setattr(
        session_mod, "secret_pattern", lambda text: scanned.append(text) or real_pattern(text)
    )
    t0 = time.perf_counter()
    out = mgr.close(summary="budget")
    took = time.perf_counter() - t0
    assert out["commit"], out
    assert 0 < len(scanned) < 20, len(scanned)  # the close's own few files, not the 500 pages
    assert took < 5, f"closing one session took {took:.1f} s on {PAGES} pages"
