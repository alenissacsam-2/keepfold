"""B1: a claim line of me/ is written event-first, so a crash never leaves an AI-written line that
reads as typed by the user (keepfold.vault.pending, claims.tiers, events.poll)."""

import contextlib
import json
import os
from datetime import UTC, datetime

import pytest
from conftest import events, pipeline_patch, run

from keepfold import claim_poll, claims, quarantine, vault_format
from keepfold import events as event_log
from keepfold.events import EventLog
from keepfold.tools.keepfold import Keepfold
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")

LINE = {
    "id": "me/profile",
    "op": "append_to_section",
    "target": "Brief",
    "text": "- Is a night owl",
}
USER_TIERS = ("typed", "legacy")  # read as the user's own words


class Crash(BaseException):
    """A process dying: no `except Exception` cleanup runs."""


def baseline(root):
    """Record the claims_baseline, as the first `keepfold claims` does, so a new un-evented line
    reads typed rather than legacy."""
    v = Vault(root)
    claims.tiers(v, EventLog(v).iter_events(), log=EventLog(v))


def tier_of(root, needle="night owl", evs=None):
    v = Vault(root)
    got = claims.tiers(v, EventLog(v).iter_events() if evs is None else evs)
    rows = [r for r in got if needle in r["text"]]
    return rows[0]["tier"] if rows else None


def stale_view(root):
    """The events a reader read before the change event landed: the baseline and nothing after."""
    return [
        e
        for e in EventLog(Vault(root)).iter_events()
        if isinstance(e.get("payload"), dict) and e["payload"].get("note") == "claims_baseline"
    ]


def marker(root):
    return root / ".keepfold" / "txn" / "pending-claim.json"


def profile(root) -> str:
    return (root / "me" / "profile.md").read_text("utf-8")


def recover(root) -> None:
    """The next vault lock: what a crashed write's leftovers meet."""
    with Vault(root).lock():
        pass


def voids(root) -> list[dict]:
    return [e for e in events(root) if e["kind"] == "void"]


def changes_naming(root) -> list[dict]:
    return [e for e in events(root) if e["kind"] == "change" and "pending_sha" in e["payload"]]


@pytest.fixture
def plain(root, monkeypatch):
    """`root` with a baseline recorded, and a way to crash at each point of a claim write."""
    baseline(root)
    return root


def crash_at(monkeypatch, point: str) -> None:
    """Make the next claim write die at `point`: "event" (the change event is not appended),
    "page" (the event is in the log, the page is not written), "marker" (the page is written,
    the marker stays)."""
    real_append, real_write, real_done = EventLog.append, Vault._atomic_write, Vault._claim_done

    def append(self, **kw):
        if point == "event" and kw.get("kind") == "change":
            raise Crash
        return real_append(self, **kw)

    def write(self, path, text, expect=None):
        if point == "page" and path.name == "profile.md":
            raise Crash
        return real_write(self, path, text, expect)

    def done(self):
        if point == "marker":
            raise Crash
        return real_done(self)

    monkeypatch.setattr(EventLog, "append", append)
    monkeypatch.setattr(Vault, "_atomic_write", write)
    monkeypatch.setattr(Vault, "_claim_done", done)


def heal(monkeypatch) -> None:
    monkeypatch.undo()


# ---- the bug: a crash must not turn an AI line into the user's ---------------------------------


def test_the_event_is_in_the_log_before_the_page_has_the_line(plain, monkeypatch):
    """The order is the fix: at the moment the page is replaced the change event is already
    written, fsynced and carries the line's hash."""
    seen = {}
    real = Vault._atomic_write

    def spy(self, path, text, expect=None):
        if path.name == "profile.md":
            seen["events"] = [e for e in events(plain) if e["kind"] == "change"]
            seen["marker"] = json.loads(marker(plain).read_text())
        return real(self, path, text, expect)

    monkeypatch.setattr(Vault, "_atomic_write", spy)
    out = pipeline_patch(plain, **LINE)
    (ev,) = [e for e in seen["events"] if e["payload"].get("pending_sha")]
    assert ev["payload"]["claim_id"] == out["claim"]
    assert ev["payload"]["pending_sha"] == claims.line_sha("Is a night owl")
    assert seen["marker"]["event_id"] == ev["id"] and seen["marker"]["page"].endswith("profile.md")
    assert not marker(plain).exists()  # a clean write leaves no marker
    assert not (plain / ".keepfold" / "txn").exists()
    assert tier_of(plain) in ("agent", "exposed")


@pytest.mark.parametrize("point", ["event", "page", "marker"])
def test_no_crash_point_reads_an_ai_line_as_typed(plain, monkeypatch, point):
    crash_at(monkeypatch, point)
    with pytest.raises(Crash):
        pipeline_patch(plain, **LINE)
    heal(monkeypatch)
    assert tier_of(plain) not in USER_TIERS  # before any recovery
    recover(plain)
    assert tier_of(plain) not in USER_TIERS
    assert not marker(plain).exists()


def test_crash_before_the_page_write_voids_the_event_and_leaves_no_line(plain, monkeypatch):
    crash_at(monkeypatch, "page")
    with pytest.raises(Crash):
        pipeline_patch(plain, **LINE)
    heal(monkeypatch)
    (ev,) = changes_naming(plain)
    assert "night owl" not in profile(plain) and marker(plain).exists()
    recover(plain)
    (void,) = voids(plain)
    assert void["ref"] == ev["id"] and void["payload"]["reason"] == "crashed_write"
    assert not marker(plain).exists()
    assert tier_of(plain) is None
    assert "night owl" not in profile(plain)


def test_crash_after_the_page_write_keeps_the_event(plain, monkeypatch):
    crash_at(monkeypatch, "marker")
    with pytest.raises(Crash):
        pipeline_patch(plain, **LINE)
    heal(monkeypatch)
    assert "night owl" in profile(plain) and marker(plain).exists()
    assert tier_of(plain) in ("agent", "exposed")  # the line is evented before the recovery runs
    recover(plain)
    assert not marker(plain).exists() and voids(plain) == []
    assert tier_of(plain) in ("agent", "exposed")


def test_crash_before_the_event_leaves_nothing_to_void(plain, monkeypatch):
    crash_at(monkeypatch, "event")
    with pytest.raises(Crash):
        pipeline_patch(plain, **LINE)
    heal(monkeypatch)
    assert marker(plain).exists() and changes_naming(plain) == []
    recover(plain)
    assert not marker(plain).exists() and voids(plain) == []
    assert "night owl" not in profile(plain)


def test_an_error_that_is_not_a_crash_settles_at_once(plain, monkeypatch):
    real = Vault._atomic_write

    def refuse(self, path, text, expect=None):
        if path.name == "profile.md":
            raise VaultError("vault_locked", "injected")
        return real(self, path, text, expect)

    monkeypatch.setattr(Vault, "_atomic_write", refuse)
    out = pipeline_patch(plain, **LINE)
    assert out["error"] == "vault_locked"
    (ev,) = changes_naming(plain)
    assert [v["ref"] for v in voids(plain)] == [ev["id"]]
    assert not marker(plain).exists() and "night owl" not in profile(plain)


def test_a_refused_line_writes_no_event_at_all(plain):
    out = pipeline_patch(plain, **{**LINE, "target": "No such section"})
    assert "error" in out
    assert changes_naming(plain) == [] and voids(plain) == [] and not marker(plain).exists()


def test_a_revise_is_evented_first_too(plain, monkeypatch):
    k = Keepfold(Vault(plain))
    first = k._call("keepfold_patch", k.keepfold_patch, LINE)
    old = first["claim"]
    crash_at(monkeypatch, "page")
    with pytest.raises(Crash):
        k._claim_op("profile", "revise", old, "Is a morning lark", True, clicked=True)
    heal(monkeypatch)
    assert "morning lark" not in profile(plain) and "night owl" in profile(plain)
    assert tier_of(plain, "night owl") in ("agent", "exposed")
    recover(plain)
    assert [v["payload"]["reason"] for v in voids(plain)] == ["crashed_write"]
    k._claim_op("profile", "revise", old, "Is a morning lark", True, clicked=True)
    assert tier_of(plain, "morning lark") == "confirmed"
    assert marker(plain).exists() is False


# ---- the predicate: an event counts only while its line is on the page -------------------------


def _line_page(root, text: str) -> None:
    (root / "me" / "profile.md").write_text(f"# Profile\n\n## Brief\n{text}\n", encoding="utf-8")


def _evented(root, cid: str, tier: str, sha: str | None) -> str:
    log = EventLog(Vault(root))
    pl = {
        "note": "patched",
        "change": {"tool": "patch", "id": "profile", "claim": cid, "tier": tier},
    }
    if sha:
        pl |= {"claim_id": cid, "pending_sha": sha}
    return log.append(session="cli", kind="change", source="tutor", fields={"payload": pl})["id"]


def _pend(root, event_id: str) -> None:
    """The vault's marker as a write in flight leaves it."""
    marker(root).parent.mkdir(parents=True, exist_ok=True)
    marker(root).write_text(json.dumps({"event_id": event_id}), encoding="utf-8")


def test_an_update_of_an_existing_id_waits_for_its_new_line_while_the_write_is_pending(root):
    _line_page(root, "- Likes tea ^c-aaaaa")
    _evented(root, "c-aaaaa", "confirmed", None)  # the old line: written with the user's yes
    eid = _evented(root, "c-aaaaa", "agent", claims.line_sha("Likes coffee"))  # event first
    _pend(root, eid)  # the marker names it: the write is in flight
    assert tier_of(root, "Likes") == "confirmed"  # the new line has not landed
    _line_page(root, "- Likes coffee ^c-aaaaa")
    assert tier_of(root, "Likes") == "agent"  # now it has
    marker(root).unlink()
    assert tier_of(root, "Likes") == "agent"  # and the marker going changes nothing


def test_once_the_marker_is_gone_the_event_decides_by_claim_id(root):
    """The line-hash check is only for the pending window: an event whose write finished decides
    whatever its line's text became, so a file edit cannot launder an AI line into typed."""
    baseline(root)
    _line_page(root, "- Likes tea ^c-aaaaa")
    _evented(root, "c-aaaaa", "agent", claims.line_sha("Likes tea"))
    _line_page(root, "- Likes something else ^c-aaaaa")  # edited in the file; no marker
    assert tier_of(root, "Likes") == "agent"


def test_a_voided_pending_event_never_decides(root):
    baseline(root)
    _line_page(root, "- Likes tea ^c-aaaaa")
    _evented(root, "c-aaaaa", "agent", claims.line_sha("Likes tea"))
    (ev,) = [e for e in events(root) if e["kind"] == "change" and e["payload"].get("pending_sha")]
    assert tier_of(root, "Likes") == "agent"
    event_log.void_event(
        EventLog(Vault(root)), session="cli", event_id=ev["id"], reason="x", source="tutor"
    )
    assert tier_of(root, "Likes") == "typed"


def test_a_hand_typed_line_with_no_event_stays_typed(root):
    baseline(root)
    _line_page(root, "- Likes tea ^c-aaaaa")  # typed in an editor, a moment ago
    assert tier_of(root, "Likes") == "typed"
    assert (
        tier_of(root, "Likes", evs=stale_view(root)) == "typed"
    )  # and after the poll found no event


def test_a_hand_edit_of_an_ai_line_keeps_its_ai_tier(plain):
    """As before the pending_sha field: the event names the claim id, so editing the line's text
    in the file does not make it typed (the unsafe-command hold re-checks the edited text)."""
    out = pipeline_patch(plain, **LINE)
    cid = out["claim"]
    assert tier_of(plain) in ("agent", "exposed")
    text = profile(plain)
    (plain / "me" / "profile.md").write_text(
        text.replace("Is a night owl", "IS  a night owl (since 2026-12-01)"), encoding="utf-8"
    )
    assert tier_of(plain, "night owl") in ("agent", "exposed")
    (plain / "me" / "profile.md").write_text(
        text.replace("Is a night owl", "Is a morning night owl"), encoding="utf-8"
    )
    assert cid in profile(plain) and tier_of(plain, "night owl") in ("agent", "exposed")


# ---- the reader: a view older than the page ----------------------------------------------------


def test_a_reader_with_an_old_view_finds_the_event_by_polling(plain):
    """The event is in the log, but the events the caller holds are from before it: the line on
    a page just changed is looked up in the newest event files."""
    pipeline_patch(plain, **LINE)
    assert tier_of(plain, evs=stale_view(plain)) in ("agent", "exposed")


def test_polling_skips_a_page_that_has_not_changed_lately(plain):
    pipeline_patch(plain, **LINE)
    old = (plain / "me" / "profile.md").stat().st_mtime - 3600
    os.utime(plain / "me" / "profile.md", (old, old))
    assert tier_of(plain, evs=stale_view(plain)) == "typed"  # an old page costs no poll


def _event_file(root, month: str, cid: str) -> None:
    folder = root / "events" / month[:4] / month[5:]
    folder.mkdir(parents=True, exist_ok=True)
    ev = {
        "id": "01J0000000000000000000000" + "A",
        "ts": f"{month}-28T12:00:00Z",
        "day": f"{month}-28",
        "session": "cli",
        "kind": "change",
        "source": "tutor",
        "payload": {"claim_id": cid, "pending_sha": "0" * 16},
        "schema": 1,
    }
    (folder / "cli.jsonl").write_text(json.dumps(ev) + "\n", encoding="utf-8")


def test_poll_reads_the_previous_month_near_a_month_edge(tmp_path, monkeypatch):
    monkeypatch.setattr(claim_poll, "_MONTH_MTIME", {})
    _event_file(tmp_path, "2026-11", "c-aaaaa")
    near = datetime(2026, 12, 1, 20, tzinfo=UTC)  # 44 h after the edge: the clock is frozen
    assert [e["payload"]["claim_id"] for e in claim_poll.poll(tmp_path, {"c-aaaaa"}, near)] == [
        "c-aaaaa"
    ]
    assert claim_poll.poll(tmp_path, {"c-bbbbb"}, near) == []  # it names other claims only


def test_poll_leaves_the_previous_month_alone_when_it_is_far_and_quiet(tmp_path, monkeypatch):
    monkeypatch.setattr(claim_poll, "_MONTH_MTIME", {})
    _event_file(tmp_path, "2026-11", "c-aaaaa")
    claim_poll.poll(tmp_path, {"c-aaaaa"}, datetime(2026, 12, 1, 20, tzinfo=UTC))  # first look
    far = datetime(2026, 12, 20, 12, tzinfo=UTC)  # 19 days on, its folder untouched
    assert claim_poll.poll(tmp_path, {"c-aaaaa"}, far) == []
    folder = tmp_path / "events" / "2026" / "11"
    os.utime(folder, ns=(1, 1))  # a file came or went (a sync tool): the folder's mtime moved
    assert len(claim_poll.poll(tmp_path, {"c-aaaaa"}, far)) == 1


def test_poll_reads_the_current_month(tmp_path, monkeypatch):
    monkeypatch.setattr(claim_poll, "_MONTH_MTIME", {})
    _event_file(tmp_path, "2026-12", "c-aaaaa")
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    assert len(claim_poll.poll(tmp_path, ["c-aaaaa"], now)) == 1


# ---- recovery ----------------------------------------------------------------------------------


def test_recovery_twice_does_the_same_as_once(plain, monkeypatch):
    crash_at(monkeypatch, "page")
    with pytest.raises(Crash):
        pipeline_patch(plain, **LINE)
    heal(monkeypatch)
    recover(plain)
    after_once = (events(plain), profile(plain))
    recover(plain)
    recover(plain)
    assert (events(plain), profile(plain)) == after_once
    assert len(voids(plain)) == 1


def test_a_marker_whose_void_was_already_written_is_not_voided_again(plain, monkeypatch):
    crash_at(monkeypatch, "page")
    with pytest.raises(Crash):
        pipeline_patch(plain, **LINE)
    heal(monkeypatch)
    saved = marker(plain).read_text()
    recover(plain)
    marker(plain).parent.mkdir(parents=True, exist_ok=True)
    marker(plain).write_text(saved)  # the crash came after the void, before the marker went
    recover(plain)
    assert len(voids(plain)) == 1 and not marker(plain).exists()


def test_recovery_never_runs_in_safe_mode(plain, monkeypatch):
    crash_at(monkeypatch, "page")
    with pytest.raises(Crash):
        pipeline_patch(plain, **LINE)
    heal(monkeypatch)
    monkeypatch.setattr(vault_format, "SAFE", True)
    with pytest.raises(VaultError) as e:
        recover(plain)
    assert e.value.code == "read_only"
    Vault(plain)._settle_claim(json.loads(marker(plain).read_text()))  # not even by a direct call
    assert marker(plain).exists() and voids(plain) == []
    monkeypatch.setattr(vault_format, "SAFE", False)
    recover(plain)
    assert len(voids(plain)) == 1 and not marker(plain).exists()


def test_an_unreadable_marker_is_dropped(plain):
    marker(plain).parent.mkdir(parents=True)
    marker(plain).write_text("{not json", encoding="utf-8")
    recover(plain)
    assert not marker(plain).exists()


BAD_MARKERS = {
    "page_up": {"page": "../outside.md"},
    "page_abs": {"page": "C:/Windows/win.ini"},
    "page_unix_abs": {"page": "/etc/passwd"},
    "page_backslash_up": {"page": "me\\..\\..\\x.md"},
    "page_not_str": {"page": ["me/profile.md"]},
    "id_not_str": {"claim_id": [["x"]]},
    "sha_not_str": {"pending_sha": [7]},
    "no_event": {"event_id": 3},
}


@pytest.mark.parametrize("bad", BAD_MARKERS)
def test_a_malformed_marker_is_set_aside_not_trusted(plain, bad):
    """The marker comes with a synced vault: a bad one is renamed for doctor, locks go on."""
    good = {"page": "me/profile.md", "event_id": "E1", "claim_id": ["c"], "pending_sha": ["s"]}
    marker(plain).parent.mkdir(parents=True)
    marker(plain).write_text(json.dumps({**good, **BAD_MARKERS[bad]}), encoding="utf-8")
    before = profile(plain)
    recover(plain)
    recover(plain)  # every later lock is as before
    assert not marker(plain).exists() and not voids(plain)[1:]
    kept = list((plain / ".keepfold").glob("pending-claim.json.damaged-*"))
    assert len(kept) == 1 and quarantine.STORE.fullmatch(kept[0].name)
    assert profile(plain) == before and not (plain.parent / "outside.md").exists()
    assert kept[0] in quarantine.found(plain)


def test_poll_skips_a_change_whose_claim_id_is_not_a_string():
    ev = {"kind": "change", "payload": {"claim_id": [["x"], 5, "c1"]}}
    assert claim_poll._names(ev, {"c1"}) and not claim_poll._names(ev, {"c2"})
    assert not claim_poll._names({"kind": "change", "payload": {"claim_id": {"a": 1}}}, {"c1"})


# ---- server-stamped ----------------------------------------------------------------------------


def test_tool_input_cannot_set_claim_id_or_pending_sha(plain):
    forged = {"claim_id": "c-zzzzz", "pending_sha": "f" * 16}

    async def body(call):
        await call("keepfold_patch", {**LINE, **forged})  # an unknown argument: refused or ignored
        await call("keepfold_log", {"kind": "touch", "payload": {"concept": "x", **forged}})

    with contextlib.suppress(AssertionError):  # the SDK may refuse the extra argument
        run(plain, body)
    for ev in events(plain):
        pl = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        if ev["kind"] == "change":
            assert pl.get("claim_id") != "c-zzzzz" and pl.get("pending_sha") != "f" * 16
    # a log event of the same shape decides no tier: only the server's change events do
    _line_page(plain, "- Likes tea ^c-zzzzz")
    assert tier_of(plain, "Likes") == "typed"
