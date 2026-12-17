"""The memo of `prime.assemble.core`. Its output equals the unmemoised fold's, and a change another
process makes (an event, a me/ page edit) shows in the next call."""

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest

from keepfold import claims, harvest, logwriter, loop_eval, prime, xray
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
CLIENT = loop_eval.CLIENT


def _vault(tmp_path, grown=False) -> Vault:
    return loop_eval._build_prime_vault(
        tmp_path / f"v{int(grown)}", loop_eval.load("prime.json"), grown
    )


def _core(v, prompt, **kw):
    xr: dict = {}
    parts, left = prime.core(
        v, prompt, list(EventLog(v).iter_events()), datetime.now(UTC), xr=xr, **kw
    )
    return parts, left, xr


def _ring(v, served_ids, days_ago=1):
    """X-ray ring rows from an earlier day serving `served_ids` (what review.use counts)."""
    ts = (datetime.now(UTC) - timedelta(days=days_ago)).strftime(xray.TS)
    row = {
        "ts": ts,
        "tool": "prime-hook",
        "client": CLIENT,
        "served": {"preferences": served_ids},
        "trimmed": {},
        "chars": 1,
    }
    path = v.root / xray.RING
    logwriter.flush()  # queued rows first: this read-then-write is not under the writer's lock
    old = path.read_text("utf-8") if path.is_file() else ""
    v.write_text(path, old + json.dumps(row) + "\n")


@pytest.mark.parametrize("grown", [False, True])
def test_memo_on_and_off_are_byte_identical(tmp_path, monkeypatch, grown):
    v = _vault(tmp_path, grown)
    ids = sorted({xray.claim(r["id"]) for r in claims.rows(v)})
    calls = [
        {"client": CLIENT},
        {"client": None},
        {"client": "codex-mcp-client"},
        {"client": CLIENT, "withheld": {"teaching-contract", "profile"}},
    ]
    for n, prompt in enumerate(dict.fromkeys(loop_eval.PRIME_PROMPTS)):
        if n % 3 == 0:  # the ring grows between primes, as each prime adds a row
            _ring(v, ids[n % len(ids) :: 7])
        for kw in calls:
            monkeypatch.setattr(prime, "MEMO", True)
            on = _core(v, prompt, **kw)
            again = _core(v, prompt, **kw)  # a memo hit
            monkeypatch.setattr(prime, "MEMO", False)
            off = _core(v, prompt, **kw)
            assert on == again == off, (prompt, kw)
    assert str(v.root) in prime._MEMO


def test_memo_is_kept_only_for_the_logs_own_view(tmp_path):
    v = _vault(tmp_path)
    evs = list(EventLog(v).iter_events())
    assert prime.view_sig(evs, str(v.root / "events")) is not None
    prime._MEMO.pop(str(v.root), None)
    made = [{**evs[0], "id": "x"}, *evs[1:]] if evs else [{"id": "x"}]
    assert prime.view_sig(made, str(v.root / "events")) is None
    prime.core(v, "hi", made, datetime.now(UTC))
    assert str(v.root) not in prime._MEMO  # a list that is not the log is folded afresh


CHILD = """
import sys
from pathlib import Path
from keepfold import claims
from keepfold.events import EventLog
from keepfold.vault import Vault
v = Vault(Path(sys.argv[1]))
if sys.argv[2] == "event":
    cid = next(r["id"] for r in claims.rows(v) if r["text"].startswith(sys.argv[3]))
    EventLog(v).append(session="cli", kind="change", source="external", fields={"payload": {
        "change": {"id": "preferences", "kind": "me", "tier": "agent", "claim": cid}}})
else:
    p = v.root / "me" / "preferences.md"
    new = "".join(f"- {x}\\n" for x in sys.argv[3:])
    text = p.read_text("utf-8").replace("## Communication\\n", "## Communication\\n" + new, 1)
    v.write_text(p, text)
"""


def _child(v, what, *text):
    subprocess.run([sys.executable, "-c", CHILD, str(v.root), what, *text], check=True, timeout=120)


def test_another_process_appending_an_event_shows_next_call(tmp_path):
    v = _vault(tmp_path)
    prompt, line = "short answers with bullet points", "Short answers with bullet points"
    before = "\n\n".join(_core(v, prompt, client=CLIENT)[0])
    assert line in before and f"{line} (ask)" not in before
    assert before == "\n\n".join(_core(v, prompt, client=CLIENT)[0])
    assert str(v.root) in prime._MEMO  # warm
    _child(v, "event", line)  # process B: an agent tier for the line
    after = "\n\n".join(_core(v, prompt, client=CLIENT)[0])
    assert f"{line} (ask)" in after


def test_another_process_editing_preferences_shows_next_call(tmp_path):
    v = _vault(tmp_path)
    prompt, line = "zebra stripes", "Zebra stripes on every diagram"
    link = "Zebra notes at https://example.com/zebra"  # Held until Keep (a folded `held`)
    assert line not in "\n\n".join(_core(v, prompt, client=CLIENT)[0])
    _core(v, prompt, client=CLIENT)
    assert str(v.root) in prime._MEMO
    _child(v, "page", line, link)  # process B: two new lines on me/preferences.md
    after = "\n\n".join(_core(v, prompt, client=CLIENT)[0])
    assert line in after and "example.com" not in after


def test_harvest_quiet_memo_sees_a_new_harvested_event(tmp_path, monkeypatch):
    v = _vault(tmp_path)
    log = EventLog(v)

    def harvested(chat):
        log.append(
            session="cli",
            kind="log",
            source="external",
            fields={"payload": {"kind": "harvested", "outcome": "harvested", "chats": [chat]}},
        )

    harvested("chat-a")
    first = harvest.quiet(log.iter_events())
    assert first == harvest.quiet(log.iter_events()) == {"chat-a": harvest.QUIET_WEIGHT}
    first["chat-z"] = 1.0  # a caller's change never reaches the memo
    harvested("chat-b")
    got = harvest.quiet(log.iter_events())
    monkeypatch.setattr(prime, "MEMO", False)
    assert (
        got
        == harvest.quiet(log.iter_events())
        == dict.fromkeys(("chat-a", "chat-b"), harvest.QUIET_WEIGHT)
    )
