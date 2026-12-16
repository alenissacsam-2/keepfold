"""D15 §1.3 and §5: `keepfold export notes DEST`, the vault as a folder other tools read. A
canary in every kind of private page never reaches DEST; guesses get (ask), the user's own lines
don't; levels.csv matches replay; DEST must be new or empty and outside the vault; every
--plain-links link resolves; --include-private needs a real terminal and the OS check."""

import csv
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from keepfold import export_notes, planner
from keepfold.app import hello
from keepfold.cli import app, exchange
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")
CANARY = "CANARY-7Q4ZX"
NOW = datetime(2026, 11, 20, 9, tzinfo=UTC)
PREFS = """# Preferences

## Communication
- Short answers please (confirmed 2026-11-01) ^c-aaaaa
- Uses emoji a lot ^c-bbbbb
- Likes long essays ^c-ccccc
- Typed by hand ^c-ddddd
"""
SECRET_AREA = """      - id: "dsa.secret"
        title: "Secret area"
        concepts:
          - id: "hidden-topic"
            title: "Hidden topic"
            aliases: []
            requires: []
"""


def _page(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _setup(root):
    _page(root, "me/preferences.md", PREFS)
    _page(root, "notes/diary.md", f"---\nprivate: true\n---\n# Diary\n{CANARY} page\n")
    _page(root, "notes/diary-DESKTOPA.md", f"# Diary\n{CANARY} conflict copy\n")
    _page(
        root,
        "notes/open.md",
        "---\ntitle: Open note\n---\nSee [[two-pointers]], "
        "[[arrays-basics|basics]], [[diary]] and [[no-such-page]].\n",
    )
    with (root / "catalog.yaml").open("a", encoding="utf-8") as f:
        f.write(SECRET_AREA)
    _page(
        root,
        "areas/dsa.secret.md",
        '---\nid: "dsa.secret"\ntitle: "Secret area"\n'
        'domain: "dsa"\nprivate: true\n---\n# Secret area\n',
    )
    _page(
        root,
        "concepts/hidden-topic.md",
        '---\nid: "hidden-topic"\ntitle: "Hidden topic"\n'
        f'parent: "[[dsa.secret]]"\ndomain: "dsa"\n---\n# Hidden topic\n{CANARY} subject\n',
    )
    _page(root, "browse/private/site.md", f"# Site\n{CANARY} private browsing\n")
    _page(
        root,
        "archive/chats/chat-one.md",
        f"---\ntitle: A chat\nprivate: true\n---\n{CANARY} chat\n",
    )
    _page(root, "people/alice.md", f"---\ntitle: Alice\n---\n{CANARY} person\n")
    _page(root, "people/alice.jpg", CANARY)
    _page(root, "notes/broken.md", "---\ntitle: [unclosed\n---\nbody\n")
    log = EventLog(Vault(root))
    log.append(
        session="cli",
        kind="change",
        source="tutor",
        fields={"payload": {"note": "claims_baseline", "claims": {}}},
    )
    for cid, tier in (("aaaaa", "confirmed"), ("bbbbb", "agent"), ("ccccc", "exposed")):
        log.append(
            session="cli",
            kind="change",
            source="tutor",
            fields={
                "payload": {
                    "change": {
                        "tool": "keepfold_patch",
                        "id": "preferences",
                        "claim": f"c-{cid}",
                        "tier": tier,
                    }
                }
            },
        )
    log.append(
        session="cli",
        kind="log",
        source="tutor",
        fields={
            "object": "concept:hidden-topic",
            "payload": {"kind": "taught", "text": f"{CANARY} event"},
        },
    )
    log.append(
        session="cli",
        kind="log",
        source="tutor",
        fields={
            "object": "concept:two-pointers",
            "payload": {"kind": "taught", "text": "public event"},
        },
    )


def _export(root, dest, **kw):
    v = Vault(root)
    return export_notes.export(v, dest, list(EventLog(v).iter_events()), NOW, **kw)


def _all_bytes(d: Path) -> bytes:
    return b"".join(p.read_bytes() for p in d.rglob("*") if p.is_file())


def test_canary_never_reaches_dest(root, tmp_path):
    _setup(root)
    dest = tmp_path / "out"
    got = _export(root, dest)
    assert CANARY.encode() not in _all_bytes(dest)
    for gone in (
        "notes/diary.md",
        "concepts/hidden-topic.md",
        "areas/dsa.secret.md",
        "browse/private/site.md",
        "archive/chats/chat-one.md",
        "people/alice.md",
        "people/alice.jpg",
        "notes/diary-DESKTOPA.md",
        "concepts/secret-diary.md",
        "notes/broken.md",
    ):
        assert not (dest / gone).exists(), gone
    for kept in (
        "notes/open.md",
        "concepts/two-pointers.md",
        "me/profile.md",
        "levels.csv",
        "claims.jsonl",
        "README.txt",
    ):
        assert (dest / kept).is_file(), kept
    assert not (dest / ".keepfold").exists() and not (dest / ".git").exists()
    assert got["copies"] == 1 and got["unreadable"] == 1 and got["events_left_out"] >= 1
    assert got["private"] >= 7
    assert b"public event" in _all_bytes(dest / "events")
    readme = (dest / "README.txt").read_text("utf-8")
    assert f"Private pages were left out: {got['private']}" in readme and "(ask)" in readme


def test_guesses_get_ask_and_own_lines_do_not(root, tmp_path):
    _setup(root)
    dest = tmp_path / "out"
    got = _export(root, dest)
    prefs = (dest / "me/preferences.md").read_text("utf-8")
    assert "- Uses emoji a lot (ask) ^c-bbbbb" in prefs
    assert "- Likes long essays (ask) ^c-ccccc" in prefs
    assert "- Short answers please (confirmed 2026-11-01) ^c-aaaaa" in prefs
    assert "- Typed by hand ^c-ddddd" in prefs
    assert prefs.count("(ask)") == 2 == got["asks"]
    assert (root / "me/preferences.md").read_text("utf-8") == PREFS  # the vault is untouched
    rows = {
        r["id"]: r for r in map(json.loads, (dest / "claims.jsonl").read_text("utf-8").splitlines())
    }
    assert {k: rows[k]["status"] for k in ("c-aaaaa", "c-bbbbb", "c-ccccc", "c-ddddd")} == {
        "c-aaaaa": "confirmed",
        "c-bbbbb": "guess",
        "c-ccccc": "guess",
        "c-ddddd": "yours",
    }
    assert rows["c-aaaaa"]["text"] == "Short answers please"
    assert set(rows["c-aaaaa"]) == {"page", "id", "text", "status", "since", "until"}


def test_levels_csv_matches_replay(root, tmp_path):
    _setup(root)
    dest = tmp_path / "out"
    _export(root, dest)
    v = Vault(root)
    states, _ = planner.current_states(v, "2026-11-20")
    with (dest / "levels.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert [r["concept"] for r in rows] == ["arrays-basics", "two-pointers"]  # no private one
    for r in rows:
        st = states.get(r["concept"])
        assert r["status"] == (st.state if st else "not_started")
        assert r["next_review"] == ((st.next_due or "") if st else "")


def test_dest_refused_inside_the_vault_or_not_empty(root, tmp_path):
    v = Vault(root)
    for bad in (root, root / "sub"):
        with pytest.raises(VaultError, match="inside|into the vault"):
            export_notes.export(v, bad, [], NOW)
    full = tmp_path / "full"
    full.mkdir()
    (full / "x.txt").write_text("keep me")
    with pytest.raises(VaultError, match="not empty"):
        export_notes.export(v, full, [], NOW)
    assert (full / "x.txt").read_text() == "keep me"
    empty = tmp_path / "empty"
    empty.mkdir()
    assert export_notes.export(v, empty, [], NOW)["pages"] > 0


def test_plain_links_resolve(root, tmp_path):
    _setup(root)
    dest = tmp_path / "out"
    _export(root, dest, plain_links=True)
    links = []
    for p in dest.rglob("*.md"):
        text = p.read_text("utf-8")
        assert "[[" not in text, p
        links += [(p, m[1]) for m in re.finditer(r"\]\(([^)]+\.md)\)", text)]
    assert links
    for p, target in links:
        assert (p.parent / target).resolve().is_file(), (p, target)
    note = (dest / "notes/open.md").read_text("utf-8")
    assert "[Two pointers](../concepts/two-pointers.md)" in note
    assert "[basics](../concepts/arrays-basics.md)" in note
    assert "diary and no-such-page." in note  # not exported: the label alone
    concept = (dest / "concepts/two-pointers.md").read_text("utf-8")
    assert 'parent: "[Arrays](../areas/dsa.arrays.md)"' in concept


def test_include_private_keeps_them(root, tmp_path):
    _setup(root)
    dest = tmp_path / "out"
    got = _export(root, dest, include_private=True)
    for kept in (
        "notes/diary.md",
        "concepts/hidden-topic.md",
        "browse/private/site.md",
        "people/alice.md",
        "archive/chats/chat-one.md",
    ):
        assert (dest / kept).is_file(), kept
    assert got["private"] == 0 and got["events_left_out"] == 0
    assert not (dest / "notes/diary-DESKTOPA.md").exists()


def test_cli_include_private_needs_a_terminal_and_the_check(root, tmp_path, monkeypatch):
    _setup(root)
    run = CliRunner()
    args = ["export", "notes", "--vault", str(root), "--include-private"]
    r = run.invoke(app, [*args, str(tmp_path / "a")])  # CliRunner: no terminal
    assert r.exit_code == 1 and "real terminal" in r.output
    assert not (tmp_path / "a").exists()
    monkeypatch.setattr(exchange, "is_terminal", lambda: True)
    monkeypatch.setattr(hello, "verify", lambda *a, **k: (False, "Cancelled."))
    r = run.invoke(app, [*args, str(tmp_path / "b")])
    assert r.exit_code == 1 and "Cancelled." in r.output
    assert not (tmp_path / "b").exists()
    monkeypatch.setattr(hello, "verify", lambda *a, **k: (True, None))
    r = run.invoke(app, [*args, str(tmp_path / "c")])
    assert r.exit_code == 0, r.output
    assert CANARY.encode() in _all_bytes(tmp_path / "c")


def test_cli_default_export(root, tmp_path):
    _setup(root)
    r = CliRunner().invoke(app, ["export", "notes", "--vault", str(root), str(tmp_path / "o")])
    assert r.exit_code == 0, r.output
    assert "left out as private" in r.output
    assert CANARY.encode() not in _all_bytes(tmp_path / "o")
    r = CliRunner().invoke(app, ["export", "notes", "--vault", str(root), str(tmp_path / "o")])
    assert r.exit_code != 0 and "not empty" in r.output


def test_unreadable_page_is_counted(root, tmp_path, monkeypatch):
    real = Path.read_bytes

    def flaky(self):
        if self.name == "two-pointers.md" and "out" not in self.parts:
            raise OSError(362, "The cloud file provider is not running")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", flaky)
    got = _export(root, tmp_path / "out")
    assert got["unreadable"] >= 1
    assert not (tmp_path / "out/concepts/two-pointers.md").exists()
    assert os.path.isfile(tmp_path / "out/concepts/arrays-basics.md")


def test_ai_answers_never_join_a_user_turn():
    body = (
        "# t\n\nTimeline: · Source: Claude · Date: 2026-03-05 · My turns only · AI answers\n\n"
        "### 2026-03-05 10:00\n**Me:** When is my visa interview?\nit is soon\n\n"
        "### 2026-03-05 10:05\n**Me:** And my exam?\n\n"
        "### AI answers\n\n**AI:** Your visa interview is on 2 October.\n"
    )
    turns = export_notes._chat_turns(body)
    assert [t.role for t in turns] == ["user", "user"]
    assert [t.text for t in turns] == ["When is my visa interview?\nit is soon", "And my exam?"]
    assert "October" not in "".join(t.text for t in turns)
