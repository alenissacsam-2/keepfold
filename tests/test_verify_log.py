"""`keepfold verify log`: checkpoints over the event files make an edited or shortened history
show. Tmp vaults and a temp home only; the device keys are the file credential store of a temp
home, as in test_devicekeys."""

import contextlib
import json
import os
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

import pytest
from typer.testing import CliRunner

from keepfold import credstore, forget, logchain
from keepfold import devicekeys as dk
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.night import passes
from keepfold.vault import Vault

N, R = bytes(range(32)), bytes(range(32, 64))  # a fixed challenge nonce and reveal

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
NOON = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)


class Device:
    """A computer with its own key store: a temp home the file credential store reads."""

    def __init__(self, home: Path):
        self.home = home
        home.mkdir(parents=True)

    @contextlib.contextmanager
    def on(self):
        with mock.patch.object(Path, "home", classmethod(lambda cls: self.home)):
            credstore.use(None)
            try:
                yield self
            finally:
                credstore.use(None)


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    return Vault(root)


def add(vault, count, *, start=0, session="cli"):
    """`count` grade events, a minute apart, into the one file of `session` for that month."""
    log = EventLog(vault)
    for i in range(start, start + count):
        log.append(
            session=session,
            kind="grade",
            source="external",
            now=NOON + timedelta(minutes=i),
            fields={"object": "concept:edit-distance", "verdict": "correct", "summary": f"n{i}"},
        )


def event_file(vault, session="cli"):
    (path,) = (vault.root / "events").rglob(f"{session}.jsonl")
    return path


def edit_lines(path, change):
    lines = path.read_bytes().split(b"\n")
    change(lines)
    path.write_bytes(b"\n".join(lines))


def problems(rep, kind=None):
    return [p for f in rep.files for p in f.problems if kind in (None, p.kind)]


def notes(rep):
    return [n for f in rep.files for n in f.notes]


def sidecar_rows(vault):
    text = (vault.root / logchain.SIDECAR).read_text("utf-8")
    return [json.loads(line) for line in text.splitlines()]


def write_sidecar(vault, rows):
    body = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
    (vault.root / logchain.SIDECAR).write_bytes(body.encode())


# ---- a clean log, new lines, and the cost of covering them -------------------------------------


def test_a_clean_vault_verifies_after_a_checkpoint(vault):
    add(vault, 5)
    assert logchain.checkpoint(vault) > 0

    rep = logchain.verify(vault)

    assert rep.ok
    assert all(f.new == 0 for f in rep.files) and sum(f.covered for f in rep.files) >= 5


def test_a_vault_with_no_checkpoint_has_nothing_covered_and_is_not_tampered(vault):
    add(vault, 3)

    rep = logchain.verify(vault)

    assert rep.ok and all(f.covered == 0 for f in rep.files)
    assert next(f for f in rep.files if f.file.endswith("cli.jsonl")).new == 3


def test_lines_added_after_a_checkpoint_are_ok_and_reported_as_not_yet_covered(vault):
    add(vault, 4)
    logchain.checkpoint(vault)
    add(vault, 3, start=4)

    rep = logchain.verify(vault)

    assert rep.ok
    assert next(f for f in rep.files if f.file.endswith("cli.jsonl")).new == 3
    out = CliRunner().invoke(app, ["verify", "log", "--vault", str(vault.root)])
    assert out.exit_code == 0 and "3 new lines not yet covered" in out.output


def test_the_next_checkpoint_hashes_only_the_new_lines(vault, monkeypatch):
    add(vault, 6)
    logchain.checkpoint(vault)
    add(vault, 2, start=6)
    seen = []
    real = logchain._line_hashes
    monkeypatch.setattr(
        logchain, "_line_hashes", lambda lines: seen.append(len(lines)) or real(lines)
    )

    assert logchain.checkpoint(vault) == 1

    assert seen == [2]
    assert logchain.verify(vault).ok and logchain.checkpoint(vault) == 0


def test_a_torn_last_line_is_not_covered_until_it_is_whole(vault):
    add(vault, 2)
    path = event_file(vault)
    path.write_bytes(path.read_bytes() + b'{"id":"half')
    logchain.checkpoint(vault)

    rep = logchain.verify(vault)

    assert rep.ok and next(f for f in rep.files if f.file.endswith("cli.jsonl")).covered == 2


# ---- edits and removals ------------------------------------------------------------------------


def test_one_changed_byte_in_an_old_line_is_tampered_with_its_line_number_and_event_id(vault):
    add(vault, 6)
    logchain.checkpoint(vault)
    path = event_file(vault)
    lines = path.read_bytes().split(b"\n")
    victim = json.loads(lines[3])
    edit_lines(path, lambda ls: ls.__setitem__(3, ls[3].replace(b'"correct"', b'"wrong"')))

    rep = logchain.verify(vault)

    (bad,) = problems(rep, "tampered")
    assert bad.line == 4 and bad.event_id == victim["id"]
    assert not rep.ok
    out = CliRunner().invoke(app, ["verify", "log", "--vault", str(vault.root)])
    assert out.exit_code == 1 and "TAMPERED" in out.output and "line 4" in out.output


def test_a_deleted_line_is_named(vault):
    add(vault, 6)
    logchain.checkpoint(vault)
    edit_lines(event_file(vault), lambda ls: ls.pop(2))

    rep = logchain.verify(vault)

    (bad,) = problems(rep, "deleted")
    assert bad.line == 3 and "5 lines" in bad.text and "covers 6" in bad.text
    assert not rep.ok


def test_lines_cut_from_the_end_and_a_removed_file_are_found(vault):
    add(vault, 4)
    add(vault, 3, session="import")
    logchain.checkpoint(vault)
    edit_lines(event_file(vault), lambda ls: ls.__delitem__(slice(2, 4)))
    event_file(vault, "import").unlink()

    rep = logchain.verify(vault)

    cut = [p for f in rep.files if f.file.endswith("cli.jsonl") for p in f.problems]
    assert [p.kind for p in cut] == ["deleted"] and cut[0].line == 3
    gone = [p for f in rep.files if f.file.endswith("import.jsonl") for p in f.problems]
    assert [p.text for p in gone] == ["the file is gone"]


def test_a_digest_edited_along_with_the_line_still_shows_through_the_chain(vault):
    add(vault, 4)
    logchain.checkpoint(vault)
    path = event_file(vault)
    edit_lines(path, lambda ls: ls.__setitem__(1, ls[1].replace(b"n1", b"n9")))
    rows = sidecar_rows(vault)
    row = next(r for r in rows if r["file"].endswith("cli.jsonl"))
    line = path.read_bytes().split(b"\n")[1]
    at = 2 * logchain.DIG
    row["dig"] = (
        row["dig"][:at]
        + logchain.sha256(line).digest()[: logchain.DIG].hex()
        + row["dig"][2 * at :]
    )
    write_sidecar(vault, rows)

    (bad,) = problems(logchain.verify(vault), "tampered")

    assert bad.line is None and "cannot be told" in bad.text


def test_a_damaged_checkpoint_file_fails_the_check(vault):
    add(vault, 3)
    logchain.checkpoint(vault)
    side = vault.root / logchain.SIDECAR
    side.write_bytes(side.read_bytes() + b"not json\n")

    rep = logchain.verify(vault)

    assert rep.damaged_rows == 1 and not rep.ok
    out = CliRunner().invoke(app, ["verify", "log", "--vault", str(vault.root)])
    assert out.exit_code == 1 and "cannot be read" in out.output


# ---- signatures --------------------------------------------------------------------------------


def test_without_a_device_key_checkpoints_are_unsigned_and_no_key_is_made(vault, tmp_path):
    with Device(tmp_path / "home").on():
        add(vault, 3)
        logchain.checkpoint(vault)
        rep = logchain.verify(vault)
        assert credstore.get(dk.SIGN_NAME) is None and credstore.get(dk.SEAL_NAME) is None

    assert rep.ok and not rep.signing
    assert any(n.startswith("unsigned") for n in notes(rep))
    assert all(r["sig"] is None and r["kid"] is None for r in sidecar_rows(vault))


def test_a_checkpoint_signed_by_an_enrolled_device_verifies(vault, tmp_path):
    with Device(tmp_path / "home").on():
        kid = dk.enrol(vault, "Laptop")["kid"]
        add(vault, 3)
        logchain.checkpoint(vault)
        rep = logchain.verify(vault)

    assert rep.ok and rep.signing and not notes(rep)
    assert {r["kid"] for r in sidecar_rows(vault)} == {kid}


def test_a_forged_signature_is_a_bad_signature(vault, tmp_path):
    with Device(tmp_path / "home").on():
        dk.enrol(vault, "Laptop")
        add(vault, 3)
        logchain.checkpoint(vault)
        rows = sidecar_rows(vault)
        rows[0]["sig"] = "00" * 64
        write_sidecar(vault, rows)

        rep = logchain.verify(vault)

    (bad,) = problems(rep, "bad_signature")
    assert "was not signed by device" in bad.text and not rep.ok


def test_a_record_changed_after_signing_is_a_bad_signature(vault, tmp_path):
    with Device(tmp_path / "home").on():
        dk.enrol(vault, "Laptop")
        add(vault, 3)
        logchain.checkpoint(vault)
        rows = sidecar_rows(vault)
        rows[0]["ts"] = "2020-01-01T00:00:00Z"
        write_sidecar(vault, rows)

        assert problems(logchain.verify(vault), "bad_signature")


def test_a_checkpoint_from_a_device_the_vault_does_not_list_says_unknown_key(vault, tmp_path):
    with Device(tmp_path / "home").on():
        dk.enrol(vault, "Laptop")
        add(vault, 3)
        logchain.checkpoint(vault)
        rows = sidecar_rows(vault)
        rows[0]["kid"] = "0123456789abcdef"
        write_sidecar(vault, rows)

        rep = logchain.verify(vault)

    assert rep.ok and any("does not list" in n for n in notes(rep))


def test_a_checkpoint_from_a_paired_device_is_checked_with_its_public_key(vault, tmp_path):
    a, b = Device(tmp_path / "homeA"), Device(tmp_path / "homeB")
    with a.on():
        ea = dk.enrol(vault, "Laptop")
    with b.on():
        eb = dk.enrol(vault, "Phone")
        code = dk.pairing_code2(eb, ea, N, R)
    with a.on():
        dk.approve(vault, eb, code, N, R)
        add(vault, 3)
        logchain.checkpoint(vault)
    with b.on():
        add(vault, 2, start=3)
        logchain.checkpoint(vault)
    with a.on():
        rep = logchain.verify(vault)
        rows = sidecar_rows(vault)
        assert {r["kid"] for r in rows} == {ea["kid"], eb["kid"]}
        assert rep.ok and not notes(rep)
        rows[-1]["sig"] = "00" * 64
        write_sidecar(vault, rows)
        assert problems(logchain.verify(vault), "bad_signature")


# ---- legitimate rewrites -----------------------------------------------------------------------


def test_a_forget_rewrite_is_a_note_not_tampering(root, tmp_path):
    vault = Vault(root)
    log = EventLog(vault)
    log.append(
        session="cli",
        kind="grade",
        source="external",
        now=NOON,
        fields={
            "object": "concept:edit-distance",
            "verdict": "correct",
            "summary": "Royal Enfield Hunter 350 here",
        },
    )
    add(vault, 3, start=1)
    logchain.checkpoint(vault)
    before = event_file(vault).read_bytes()

    forget.forget(vault, "lc-1", also=("Royal Enfield Hunter 350",))

    assert event_file(vault).read_bytes() != before
    rep = logchain.verify(vault)
    assert rep.ok and any(n.startswith("rewritten by forget on ") for n in notes(rep))
    add(vault, 1, start=9)  # what follows is covered and checked as before
    logchain.checkpoint(vault)
    assert logchain.verify(vault).ok
    out = CliRunner().invoke(app, ["verify", "log", "--vault", str(root)])
    assert out.exit_code == 0 and "rewritten by forget" in out.output


def test_a_rewrite_by_undo_that_trims_or_removes_a_file_is_a_note(vault):
    add(vault, 4)
    add(vault, 2, session="import")
    logchain.checkpoint(vault)
    trimmed, removed = event_file(vault), event_file(vault, "import")
    edit_lines(trimmed, lambda ls: ls.__delitem__(slice(2, 4)))
    removed.unlink()

    assert logchain.rewritten(vault, [trimmed, removed], "undo") == 2

    rep = logchain.verify(vault)
    assert rep.ok and sum(n.startswith("rewritten by undo") for n in notes(rep)) == 2


def test_a_file_that_still_matches_is_not_given_a_rewrite_note(vault):
    add(vault, 3)
    logchain.checkpoint(vault)
    add(vault, 1, start=3)

    assert logchain.rewritten(vault, [event_file(vault)], "undo") == 0
    assert not any(n.startswith("rewritten") for n in notes(logchain.verify(vault)))


def test_a_rewrite_never_explains_away_a_bad_signature(vault, tmp_path):
    with Device(tmp_path / "home").on():
        dk.enrol(vault, "Laptop")
        add(vault, 3)
        logchain.checkpoint(vault)
        rows = sidecar_rows(vault)
        rows[0]["sig"] = "00" * 64
        write_sidecar(vault, rows)

        assert logchain.rewritten(vault, [event_file(vault)], "forget") == 0
        assert problems(logchain.verify(vault), "bad_signature")


def test_the_checkpoint_file_is_not_swept_by_a_forget():
    from keepfold.forget import sweep

    assert "log-checkpoints.jsonl" in sweep.UNSWEPT


# ---- where checkpoints come from ----------------------------------------------------------------


def test_the_command_checks_then_checkpoints_and_exits_one_on_tampering(vault):
    add(vault, 3)
    run = lambda *a: CliRunner().invoke(app, ["verify", "log", *a, "--vault", str(vault.root)])  # noqa: E731

    first = run("--checkpoint", "--json")
    assert first.exit_code == 0 and json.loads(first.output)["checkpoints_written"] >= 1
    edit_lines(event_file(vault), lambda ls: ls.__setitem__(0, ls[0].replace(b"n0", b"n7")))
    out = run("--json")

    assert out.exit_code == 1 and json.loads(out.output)["ok"] is False


def test_the_night_pass_writes_checkpoints(vault):
    add(vault, 3)
    app_ns = type("A", (), {"root": vault.root})()

    out = passes._passes["logchain"](app_ns, time.monotonic() + 5)

    assert out["checkpoints"] >= 1 and logchain.verify(vault).ok
    assert passes._passes["logchain"](app_ns, time.monotonic() + 5) == {"checkpoints": 0}


def test_a_failing_checkpoint_at_session_end_is_swallowed(vault, monkeypatch):
    monkeypatch.setattr(logchain, "checkpoint", mock.Mock(side_effect=OSError("disk")))

    logchain.checkpoint_quietly(vault)


# ---- the append path and the scale -------------------------------------------------------------


def test_an_append_still_costs_one_fsync_and_makes_no_checkpoint_file(vault, monkeypatch):
    add(vault, 1)
    synced = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(fd) or real(fd))

    add(vault, 4, start=1)

    assert len(synced) == 4
    assert not (vault.root / logchain.SIDECAR).exists()


def test_twenty_thousand_events_verify_in_under_two_seconds(vault):
    path = vault.root / "events" / "2026" / "12" / "cli.jsonl"
    path.parent.mkdir(parents=True)
    body = "".join(
        json.dumps({"id": f"{i:026d}", "kind": "log", "summary": f"event {i}"}) + "\n"
        for i in range(20_000)
    )
    path.write_bytes(body.encode())
    logchain.checkpoint(vault)

    start = time.process_time()  # CPU time: a loaded box does not count
    rep = logchain.verify(vault)
    took = time.process_time() - start

    assert rep.ok and next(f for f in rep.files if f.file.endswith("cli.jsonl")).covered == 20_000
    assert took < 2.0, took


def test_a_real_undo_that_removes_a_sessions_events_leaves_a_note_not_tampering(tmp_path):
    from test_cli import _repo, _session, run

    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    _repo(root)
    first = _session(root, datetime(2026, 11, 10, 12, tzinfo=UTC), "correct")
    _session(root, datetime(2026, 11, 11, 12, tzinfo=UTC), "correct")
    vault = Vault(root)
    logchain.checkpoint(vault)
    assert logchain.verify(vault).ok

    run("undo", first, "--vault", root)

    assert not list(root.glob(f"events/**/{first}.jsonl"))
    rep = logchain.verify(vault)
    assert rep.ok and sum(n.startswith("rewritten by undo") for n in notes(rep)) == 1
