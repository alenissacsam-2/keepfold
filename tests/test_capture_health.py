"""Status's Capture health row (HEALTH): counts only, each folded from its own source (the night
ledger, change events, X-ray rows, the hook ring), never any note or chat text, and never able
to break the board when a source is missing or broken."""

import time

import pytest
from test_app import fakes as fakes
from test_safety_net import chat

from keepfold import prime_hook, xray
from keepfold.app import status
from keepfold.events import EventLog
from keepfold.night import extract, health
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
CANARY = "Zanzibarquux"


def change(root, **c):
    EventLog(Vault(root)).append(
        session="cli", kind="change", source="tutor", fields={"payload": {"change": c}}
    )


@pytest.fixture
def seeded(root):
    chat(root, "chat-2026-11-20-a", "I moved to Pune last month.")
    chat(root, "chat-2026-11-21-b", "I play the guitar every evening.")
    extract.run(Vault(root))
    chat(root, "chat-2026-11-22-c", f"{CANARY} is my secret.")  # not read yet: the backlog
    change(root, id="preferences", kind="me", tier="agent", claim="c-aaaaa")
    change(root, id="preferences", kind="me", tier="agent", claim="c-bbbbb")
    change(root, id="preferences", kind="me", op="retire", claim="c-ccccc")
    v = Vault(root)
    xray.record(
        v, "keepfold_prime", "claude-code", {"preferences": ["^c-aaaaa", "^c-bbbbb"]}, {}, 10
    )
    xray.record(v, "keepfold_prime", "claude-code", {"preferences": ["^c-aaaaa", "page-x"]}, {}, 10)
    for c in ("warm", "warm", "cold", "lost"):
        # wait=5: the X-ray rows above flush on the log writer's thread under the vault lock, and
        # ring_add skips a row when the lock is busy past its 0.2 s (a slow Windows CI lost three)
        prime_hook.ring_add(root, {"c": c, "ms": 5}, wait=5)
    return root


def test_each_count_on_a_seeded_vault(seeded):
    r = status.capture_row(seeded)
    assert r["id"] == "capture" and r["state"] == "ok" and r["action"] is None
    parts = r["value"].split("; ")  # 2 guesses from the night's own read, 2 seeded above
    assert parts[:3] == ["2 chats read", "4 lines learned", "2 lines served this week"]
    assert "1 line retired" in parts and "1 chat waiting" in parts
    assert parts[-1] == "prompt hook 2 warm, 1 cold, 1 lost"
    assert "last chat archive" not in r["value"]


def test_the_archiver_shows_only_when_over_an_hour_old(seeded, monkeypatch):
    def view(t):
        return lambda root: {"passes": [{"name": "chat_import", "last_ok": t}]}

    monkeypatch.setattr(health, "view", view(time.time() - 600))
    assert "last chat archive" not in status.capture_row(seeded)["value"]
    monkeypatch.setattr(health, "view", view(time.time() - 5 * 3600))
    r = status.capture_row(seeded)
    assert "last chat archive 5 h ago" in r["value"] and r["state"] == "warn"


def test_a_canary_line_never_shows(seeded):
    r = status.capture_row(seeded)
    assert CANARY not in str(r) and "Pune" not in str(r) and "guitar" not in str(r)


def test_broken_sources_leave_their_part_out_not_the_board(seeded):
    (seeded / ".keepfold" / "night.sqlite").write_bytes(b"not a database")
    (seeded / ".keepfold" / "xray.jsonl").write_text("{broken\nnot json\n", encoding="utf-8")
    (seeded / ".keepfold" / "hook-ring.json").write_text("[1, 2", encoding="utf-8")
    r = status.capture_row(seeded)
    assert "lines learned" in r["value"] and "prompt hook" not in r["value"]
    assert any(x["id"] == "capture" for x in status.rows(seeded))


def test_a_bare_vault_has_no_row(root):
    assert status.capture_row(root) is None
    assert not any(x["id"] == "capture" for x in status.rows(root))
