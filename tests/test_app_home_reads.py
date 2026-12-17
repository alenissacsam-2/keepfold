"""G4: the live home's `reads`, the pages an AI app pulled in the last 90 s (xray.recent_reads),
for the brain to pulse. Never in the exported dashboard, never a muted or a locked private id."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import FakeEmbed, note

from keepfold import home as home_mod
from keepfold import semantic, xray
from keepfold.app import server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
NOW = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
SECRET = "secret-garage"


@pytest.fixture
def vault_app(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    note(
        root,
        "notes/secret-garage.md",
        "title: Secret garage\nprivate: true\n",
        "# Secret garage\n\nStash.",
    )
    note(root, "notes/engines.md", "title: Engines\n", "# Engines\n\nCar motor basics.")
    (root / ".keepfold").mkdir(exist_ok=True)
    return server.App(root)


def _ring(root, *rows):
    """Ring rows by hand: (seconds ago, client, ids) each, oldest first."""
    lines = [
        json.dumps(
            {
                "ts": (NOW - timedelta(seconds=ago)).strftime(xray.TS),
                "tool": "keepfold_find",
                "client": client,
                "served": {"hits": ids},
                "trimmed": {},
                "chars": 1,
            }
        )
        for ago, client, ids in rows
    ]
    (root / ".keepfold").mkdir(exist_ok=True)
    (root / xray.RING).write_text("\n".join(lines) + "\n", "utf-8")


def test_old_rows_drop_and_a_duplicate_keeps_its_newest(root):
    _ring(
        root,
        (200, "cursor", ["notes/old"]),
        (60, "cursor", ["notes/a"]),
        (10, "claude-ai", ["notes/a", "notes/b"]),
    )
    got = xray.recent_reads(Vault(root), NOW)
    assert [(r["id"], r["app"]) for r in got] == [
        ("notes/a", "Claude Desktop"),
        ("notes/b", "Claude Desktop"),
    ]


def test_cap_and_mute(root):
    note(root, "notes/muted.md", "title: Muted\n", "# Muted\n\nx")
    _ring(root, (5, "cursor", [f"notes/p{i}" for i in range(60)] + ["muted"]))
    xray.set_flag(Vault(root), "mute", "muted", True)
    got = xray.recent_reads(Vault(root), NOW)
    assert len(got) == 50 and "muted" not in {r["id"] for r in got}


def test_a_private_id_never_rides_a_locked_home_and_the_export_has_no_reads(vault_app, root):
    now = datetime.now(UTC)
    ids = [SECRET, "engines"]
    lines = json.dumps(
        {"ts": now.strftime(xray.TS), "tool": "keepfold_read", "client": "cursor",
         "served": {"page": ids}, "trimmed": {}, "chars": 1}
    )  # fmt: skip
    (root / xray.RING).write_text(lines + "\n", "utf-8")
    pub = vault_app.home({})
    assert [r["id"] for r in pub["reads"]] == ["engines"]
    assert all(SECRET not in json.dumps(p) for p in pub["pages"])
    assert [r["id"] for r in vault_app.home_version()["reads"]] == ["engines"]  # the 3 s poll
    vault_app.private_until = 1e18
    assert SECRET not in {r["id"] for r in vault_app.home({"private": ["1"]})["reads"]}
    assert "reads" not in home_mod.blob(Vault(root), vault_app._home())
