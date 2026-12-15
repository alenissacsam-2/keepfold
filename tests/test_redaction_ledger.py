"""R17b: a forget survives a restore, another device's sync and a new device. The forget ledger
(`redact` events of keyed fingerprints, keepfold.tombstone) is honoured by every event read,
applied again by restore and by the periodic pass, and needs the user's key, kept outside the
vault, to be read at all."""

import hashlib
import hmac
import json
import os
import shutil
import stat
import sys
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import FIXTURES, FakeEmbed
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from test_tombstone import _ledger_text
from typer.testing import CliRunner

from keepfold import backup, export_notes, forget, importers, semantic, sources, tombstone
from keepfold.catalog import Catalog
from keepfold.cli import app as cli_app
from keepfold.events import EventLog
from keepfold.index import Index
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")
PHRASE = "Royal Enfield Hunter 350"
SID = "s_01JABCDEFGHJKMNPQRSTVWXYZ0"  # device B's session


def _holding(base: Path, needle: str = "enfield") -> list[str]:
    """Files under `base` (but .git) holding `needle`, any case."""
    out = []
    for p in base.rglob("*"):
        if p.is_file() and ".git" not in p.relative_to(base).parts:
            try:
                if needle.encode() in p.read_bytes().lower():
                    out.append(p.relative_to(base).as_posix())
            except FileNotFoundError, PermissionError:
                continue
    return sorted(out)


def _seed(v: Vault) -> str:
    """A page, an event and one of Keepfold's own pages holding PHRASE; the page's id."""
    v.create_note(
        "note",
        "bike-notes",
        {"title": "Bike notes"},
        f"# Bike notes\n\nI commute on my {PHRASE} every day.\n",
    )
    EventLog(v).append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "note_saved", "text": f"rode the {PHRASE} to college"}},
    )
    v.write_text(v.root / "log.md", f"- 2026-12-01 rode the {PHRASE}\n")
    return "bike-notes"


def _device(monkeypatch, home: Path) -> None:
    """Another device of the user's: its own home (and so its own keys), the same vault."""
    home.mkdir(exist_ok=True)
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))


def test_restoring_a_pre_forget_backup_beside_the_vault_keeps_the_canary_out(
    root, tmp_path, monkeypatch
):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    v = Vault(root)
    pid = _seed(v)
    semantic.vectors(Index(v, Catalog.load(v)), FakeEmbed(), 4)  # the page's vectors, stored
    zp = backup.backup(root)  # before the forget
    forget.forget(v, pid, also=(PHRASE,))
    assert _holding(root) == []

    dest = backup.restore(zp, tmp_path / "restored", ledger_from=root)
    assert _holding(dest) == []  # pages, events, caches, vectors.db, the index snapshot
    assert not (dest / "notes" / f"{pid}.md").exists() and (dest / "problems/lc-1.md").exists()
    r = Vault(dest)
    idx = Index(r, Catalog.load(r))
    assert idx.find("Enfield") == []  # FTS
    embed = FakeEmbed()
    semantic.vectors(idx, embed, 4)
    assert not [t for t in embed.texts if "enfield" in t.lower()]  # vectors
    assert "enfield" not in json.dumps(list(EventLog(r).iter_events())).lower()
    assert _ledger_text(dest).count('"kind":"redact"') == _ledger_text(root).count(
        '"kind":"redact"'
    )  # the restored vault keeps the ledger
    assert forget.reapply_due(r) == {}  # applied once, at the restore

    # not vacuous: the backup itself still holds the canary
    with zipfile.ZipFile(zp) as z:
        assert any(b"enfield" in z.read(n).lower() for n in z.namelist())


def test_another_devices_events_with_the_canary_are_redacted_then_swept(
    root, tmp_path, monkeypatch
):
    v = Vault(root)
    forget.forget(v, _seed(v), also=(PHRASE,))
    month = next((root / "events").glob("*/*"))
    cli_log = month / "cli.jsonl"
    for p in month.glob("*.jsonl"):  # files unchanged a while: a read records them clean ...
        os.utime(p, (time.time() - 3600,) * 2)
    list(EventLog(v).iter_events())
    assert str(cli_log) in tombstone.clean(v.root, tombstone.load(v))
    # device B logged these before it saw the forget; the sync brings its session file, a
    # conflict copy of cli.jsonl, and a line in cli.jsonl itself (... so a changed file is
    # looked at again)
    b = {
        "id": "01KZZZZZZZZZZZZZZZZZZZZZZ0",
        "key": "b1",
        "ts": "2026-12-06T10:00:00Z",
        "day": "2026-12-06",
        "session": SID,
        "kind": "log",
        "source": "self",
        "payload": {
            "kind": "note_saved",
            "text": f"B rode the {PHRASE} too",
            f"{PHRASE}": "a key holding it",
        },
        "schema": 1,
    }
    c = {**b, "id": "01KZZZZZZZZZZZZZZZZZZZZZZ1", "key": "b2", "session": "cli"}
    d = {**c, "id": "01KZZZZZZZZZZZZZZZZZZZZZZ2", "key": "b3"}
    (month / f"{SID}.jsonl").write_text(json.dumps(b) + "\n", "utf-8")
    (month / "cli.sync-conflict-20261206-101010-ABCDEFG.jsonl").write_text(
        json.dumps(c) + "\n", "utf-8"
    )
    with open(cli_log, "a", encoding="utf-8") as f:
        f.write(json.dumps(d) + "\n")
    assert _holding(root)  # on disk, as the sync left it ...

    read = json.dumps(list(EventLog(v).iter_events()))
    assert "enfield" not in read.lower() and "B rode the [forgotten] too" in read  # ... never read
    assert "enfield" not in json.dumps(list(EventLog(v).iter_events(session=SID))).lower()
    assert {e["id"] for e in EventLog(v).iter_events()} >= {b["id"], c["id"], d["id"]}

    # what a forget took is not written again either
    EventLog(v).append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "note_saved", "text": f"the {PHRASE} again"}},
    )
    at = f"events/{month.parent.name}/{month.name}/"
    assert _holding(root) == sorted(
        [
            f"{at}{SID}.jsonl",
            f"{at}cli.jsonl",
            f"{at}cli.sync-conflict-20261206-101010-ABCDEFG.jsonl",
        ]
    )

    # the R31 seam: a merge applies the ledger again, and the files go clean
    swept = forget.reapply(v)
    assert swept["events"] == 3 and _holding(root) == []
    assert forget.reapply(v).get("events") is None  # idempotent

    # device B (the user's key carried over) applies a ledger it synced in on its periodic pass
    (month / f"{SID}.jsonl").write_text(json.dumps(b) + "\n", "utf-8")
    keys = tombstone.export_keys()
    _device(monkeypatch, tmp_path / "b-home")
    tombstone.import_keys(keys)
    assert forget.reapply_due(v)["events"] == 1 and _holding(root) == []
    assert forget.reapply_due(v) == {}  # once


def test_a_guessed_short_phrase_cannot_be_confirmed_without_the_key(root):
    v = Vault(root)
    tombstone.add(v, tombstone.phrases({"Farah"}, {"Farah"}))
    raw = _ledger_text(root)
    (fp,) = [f for f in json.loads(raw)["payload"]["fp"] if f.startswith("a1:")]
    d = hashlib.sha256(b"farah").digest()
    # R17's plain hash, or a hash of it, is not there to compare a guess with
    for plain in (d.hex(), hashlib.sha256(d).hexdigest()):
        assert plain[:24] not in raw
    # a guessed key gives another fingerprint; only the user's key gives this one
    assert fp != f"a1:{hmac.new(bytes(32), d, 'sha256').hexdigest()[:24]}"
    assert fp == f"a1:{hmac.new(tombstone.keys()[0], d, 'sha256').hexdigest()[:24]}"
    assert tombstone.load(v).redact("met Farah today") == "met [forgotten] today"

    kf = tombstone.key_file()
    assert kf.is_relative_to(Path.home() / ".keepfold") and not kf.is_relative_to(root)
    assert len(tombstone.keys()[0]) == 32
    if sys.platform == "win32":  # sealed by DPAPI: the raw key is not in the file
        assert tombstone.export_keys() not in kf.read_bytes()
    else:
        assert stat.S_IMODE(kf.stat().st_mode) == 0o600


def test_a_device_without_the_key_refuses_imports_and_restores_until_it_has_it(
    root, tmp_path, monkeypatch
):
    notes = tmp_path / "Notes"
    notes.mkdir()
    (notes / "Therapy plan.md").write_text(
        "# Therapy plan\n\nSessions with Dr Farah Siddiqui every second Tuesday.\n", "utf-8"
    )
    v = Vault(root)
    assert importers.import_notes(v, notes)["new"] == 1
    (plan,) = (root / "resources").glob("*.md")
    forget.forget(v, plan.stem, also=("Farah Siddiqui",))
    zp = backup.backup(root)  # after the forget: the zip holds the ledger, never the key
    a_keys = tombstone.export_keys()

    _device(monkeypatch, tmp_path / "b-home")  # the vault synced, the key not
    with pytest.raises(VaultError) as e:
        importers.import_notes(v, notes)
    assert e.value.code == "key_missing" and "key this device does not have" in str(e.value)
    assert "keepfold retire-key" in str(e.value)  # the way out is named
    warned: list[str] = []  # a restore is not refused: the zip's forgets were swept before it
    assert _holding(backup.restore(zp, tmp_path / "r0", warn=warned), "siddiqui") == []
    assert len(warned) == 1 and "retire-key" in warned[0]
    assert list(EventLog(v).iter_events())  # reads still work
    assert not list((root / "resources").glob("*.md"))

    # a forget here mints this device's own key; the ledger then names both
    forget.forget(v, "lc-1")
    assert len(tombstone.keys()) == 1
    b_keys = tombstone.export_keys()
    tombstone.import_keys(a_keys)
    assert len(tombstone.keys()) == 2
    r = importers.import_notes(v, notes)
    assert r["reasons"].get(sources.FORGOTTEN) == 1 and not list((root / "resources").glob("*.md"))
    assert _holding(backup.restore(zp, tmp_path / "r"), "siddiqui") == []

    _device(monkeypatch, tmp_path / "home")  # device A again: it lacks B's key now
    with pytest.raises(VaultError, match="key this device does not have"):
        tombstone.load(v)
    tombstone.import_keys(b_keys)
    assert tombstone.load(v)
    with pytest.raises(VaultError):
        tombstone.import_keys(b"short")


def test_a_lost_key_does_not_lock_restores_and_imports_for_ever(root, tmp_path, monkeypatch):
    notes = tmp_path / "Notes"
    notes.mkdir()
    (notes / "Therapy plan.md").write_text(
        "# Therapy plan\n\nSessions with Dr Farah Siddiqui every second Tuesday.\n", "utf-8"
    )
    v = Vault(root)
    assert importers.import_notes(v, notes)["new"] == 1
    (plan,) = (root / "resources").glob("*.md")
    forget.forget(v, plan.stem, also=("Farah Siddiqui",))  # device A
    zp = backup.backup(root)
    (a_key,) = tombstone.keys()

    _device(monkeypatch, tmp_path / "b-home")  # device B: fresh home, A's laptop is dead
    warned: list[str] = []
    r = Vault(backup.restore(zp, tmp_path / "restored", warn=warned))
    assert len(warned) == 1 and tombstone.key_id(a_key) in warned[0]
    with pytest.raises(VaultError) as e:  # an import is still refused ...
        importers.import_notes(r, notes)
    assert e.value.code == "key_missing" and tombstone.key_id(a_key) in str(e.value)
    with pytest.raises(VaultError, match="does not need"):  # only a key the ledger names
        tombstone.retire(r, ["0" * 16])
    assert tombstone.retire(r, tombstone.lost(r)) == [tombstone.key_id(a_key)]  # ... until retired
    assert tombstone.lost(r) == [] and len(tombstone.keys()) == 1  # B minted its own key
    assert importers.import_notes(r, notes)["new"] == 1  # the cost: A's phrase came back
    (again,) = (r.root / "resources").glob("*.md")
    forget.forget(r, again.stem, also=("Farah Siddiqui",))  # a forget on B still blocks
    assert importers.import_notes(r, notes)["reasons"].get(sources.FORGOTTEN) == 1
    assert not list((r.root / "resources").glob("*.md"))
    assert tombstone.retire(r, []) == []  # nothing left to retire


def test_a_forget_newer_than_the_zip_under_a_lost_key_still_refuses_the_restore(
    root, tmp_path, monkeypatch
):
    v = Vault(root)
    _seed(v)
    forget.forget(v, "bike-notes", also=(PHRASE,))
    zp = backup.backup(root)
    forget.forget(v, "lc-1")  # after the zip, under device A's key
    a_key = tombstone.key_id(tombstone.keys()[0])

    _device(monkeypatch, tmp_path / "b-home")
    with pytest.raises(VaultError) as e:
        backup.restore(zp, tmp_path / "restored", ledger_from=root)
    assert e.value.code == "key_missing" and a_key in str(e.value) and "retire-key" in str(e.value)
    assert not (tmp_path / "restored").exists() and not list(tmp_path.glob("restored.partial-*"))
    # the zip alone goes ahead; once the key is retired here the newer forget no longer stops it
    assert backup.restore(zp, tmp_path / "plain")
    tombstone.retire(Vault(root), [a_key])
    assert backup.restore(zp, tmp_path / "restored", ledger_from=root)


def test_a_ledger_event_without_a_key_name_locks_nothing_and_a_partial_key_set_still_applies(
    root, tmp_path, monkeypatch
):
    v = Vault(root)
    assert tombstone.of([{"id": "01ABC", "kind": "redact", "payload": {"fp": []}}]).missing == set()
    assert (
        tombstone.of(
            [{"id": "01ABD", "kind": "redact", "payload": {"fp": [], "key": "not a key id"}}]
        ).missing
        == set()
    )
    forget.forget(v, _seed(v), also=(PHRASE,))  # under A's key
    month = next((root / "events").glob("*/*"))
    late = {
        "id": "01KZZZZZZZZZZZZZZZZZZZZZZ1",
        "key": "b2",
        "ts": "2026-12-06T10:00:00Z",
        "day": "2026-12-06",
        "session": "cli",
        "kind": "log",
        "source": "self",
        "payload": {"kind": "note_saved", "text": f"rode the {PHRASE} too"},
        "schema": 1,
    }
    (month / "cli.sync-conflict-20261206-101010-ABCDEFG.jsonl").write_text(  # logged elsewhere
        json.dumps(late) + "\n", "utf-8"
    )
    a_keys = tombstone.export_keys()
    _device(monkeypatch, tmp_path / "b-home")
    forget.forget(v, "lc-1")  # B's own key: the ledger names two keys, B holds one
    assert len(tombstone.lost(v)) == 1
    assert forget.reapply_due(v) == {}  # A's forget waits for its key; nothing runs again ...
    tombstone.import_keys(a_keys)  # ... and the key's arrival applies it
    assert tombstone.lost(v) == [] and forget.reapply_due(v)["events"] >= 1
    assert _holding(root) == []


def test_only_a_forget_writes_the_ledger(root):
    log = EventLog(Vault(root))
    for session, kind in (("cli", "redact"), ("redact", "log")):
        with pytest.raises(VaultError, match="Only a forget writes redact events"):
            log.append(session=session, kind=kind, source="self", fields={"payload": {"fp": []}})


# ---- round 2: ids, mirror, sweeps, reads, damaged entries, scripts ---------------------------


def _raw_event(root, name, text, extra=None, eid="01KZZZZZZZZZZZZZZZZZZZZZZ0"):
    """An event line another device wrote, on disk as a sync leaves it."""
    month = root / "events" / "2026" / "12"
    month.mkdir(parents=True, exist_ok=True)
    ev = {
        "id": eid,
        "key": eid,
        "ts": "2026-12-06T10:00:00Z",
        "day": "2026-12-06",
        "session": "cli",
        "kind": "log",
        "source": "self",
        "payload": {"kind": "note_saved", "text": text, **(extra or {})},
        "schema": 1,
    }
    with open(month / name, "a", encoding="utf-8") as f:
        f.write(json.dumps(ev) + "\n")


def _cli(*args, ok=True) -> str:
    r = CliRunner().invoke(cli_app, [str(a) for a in args], input="y\n")
    assert (r.exit_code == 0) == ok, r.output
    return r.output


def test_a_forgotten_persons_slug_stays_out_of_events_after_a_restore(root, tmp_path):
    v = Vault(root)
    v.create_note(
        "person",
        "alice-smith",
        {"title": "Alice Smith", "summary": "my friend"},
        "# Alice Smith\n\nmet at Pune.\n",
    )
    EventLog(v).append(
        session="cli",
        kind="log",
        source="self",
        fields={
            "payload": {
                "kind": "chat_saved",
                "pages": ["alice-smith"],
                "text": "talked with Alice Smith",
                "who": "alice-smith",
                "see": "[[alice-smith]] and people/alice-smith",
            }
        },
    )
    zp = backup.backup(root)
    forget.forget(v, "people/alice-smith")
    dest = backup.restore(zp, tmp_path / "restored", ledger_from=root)
    assert "alice" not in json.dumps(list(EventLog(Vault(dest)).iter_events())).lower()
    assert _holding(dest, "alice") == []


def test_a_forgotten_page_id_is_redacted_whole_and_in_its_link_forms(root, tmp_path):
    v = Vault(root)  # the id holds no word of the title: only the id entry can take it
    v.create_note("note", "zk-4417", {"title": "Quarterly budget plan"}, "# Plan\n\nnumbers.\n")
    EventLog(v).append(
        session="cli",
        kind="log",
        source="self",
        fields={
            "payload": {
                "kind": "chat_saved",
                "pages": ["zk-4417"],
                "see": "[[zk-4417]], [[notes/zk-4417|plan]], notes/zk-4417.md and note zk-4417",
                "other": "zk-44170 and zk-4417x stay",
            }
        },
    )
    zp = backup.backup(root)
    forget.forget(v, "zk-4417")
    got = json.dumps(
        list(
            EventLog(
                Vault(backup.restore(zp, tmp_path / "restored", ledger_from=root))
            ).iter_events()
        )
    )
    assert "zk-4417" not in got.replace("zk-44170", "").replace("zk-4417x", "")
    assert "zk-44170 and zk-4417x stay" in got  # another id that starts the same is not it


def test_a_slug_of_forgotten_words_and_a_bare_forgotten_word_are_text():
    ps = {"Royal Enfield", "Hunter"}
    t = tombstone.Tombstone(
        {
            f"{p}:{tombstone._mac(KEY, d)}"
            for p, d in tombstone.phrases(ps, ps) | {tombstone.id_entry("lc-9")}
        },
        [KEY],
    )
    for s in ("royal-enfield", "hunter", "lc-9", "Royal Enfield", "royal enfield hunter-350"):
        assert "royal" not in t.redact(s).lower() and "hunter" not in t.redact(s).lower()
        assert t.redact(s) != s
    assert t.redact("hunter350") == "hunter350"
    assert t.scrub({"pages": ["royal-enfield", "lc-9", "other-page"]}) == {
        "pages": [tombstone.MARK, tombstone.MARK, "other-page"]
    }


def test_restoring_an_old_backup_after_the_vault_is_lost_still_forgets(root, tmp_path):
    v = Vault(root)
    pid = _seed(v)
    zp = backup.backup(root)  # before the forget (it stamps the vault, so its id names the record)
    forget.forget(v, pid, also=(PHRASE,))
    shutil.rmtree(root, onexc=lambda f, p, e: (os.chmod(p, stat.S_IWRITE), f(p)))  # lost
    assert not root.exists()

    dest = backup.restore(zp, tmp_path / "restored")  # nothing beside it to read a ledger from
    assert _holding(dest) == [] and not (dest / "notes" / f"{pid}.md").exists()
    kept = list((Path.home() / ".keepfold" / tombstone.MIRROR).glob("*.jsonl"))
    assert len(kept) == 2  # the lost vault's, and the restored vault's own
    assert not [p for p in kept if "enfield" in p.read_text("utf-8").lower()]  # no text in it


def test_a_cli_only_device_sweeps_a_synced_forget_and_an_export_never_holds_it(
    root, tmp_path, monkeypatch
):
    v = Vault(root)
    forget.forget(v, _seed(v), also=(PHRASE,))
    _raw_event(root, f"{SID}.jsonl", f"B rode the {PHRASE} too")
    v.write_text(root / "log.md", f"- 2026-12-02 rode the {PHRASE}\n")  # Keepfold's own page
    assert _holding(root)  # on disk, as the sync left it
    out = tmp_path / "out"
    export_notes.export(v, out, list(EventLog(v).iter_events()), datetime.now(UTC))
    assert _holding(out) == []  # the copy that leaves the vault never holds it

    keys = tombstone.export_keys()
    _device(monkeypatch, tmp_path / "b-home")  # a device that never ran the app's periodic pass
    tombstone.import_keys(keys)
    forget.sweep_synced(v, wait=False).join(60)  # what the MCP server does at its start
    assert _holding(root) == []
    assert forget.sweep_synced(v) == {}  # once


def test_reads_work_on_a_device_without_the_key_and_only_imports_refuse(
    root, tmp_path, monkeypatch
):
    v = Vault(root)
    forget.forget(v, _seed(v), also=(PHRASE,))
    _device(monkeypatch, tmp_path / "b-home")
    assert tombstone.read(v).missing  # no raise
    with pytest.raises(VaultError, match="key this device does not have"):
        tombstone.load(v)
    assert "No new imported chats" in _cli("digest", "--dry-run", "--vault", root)
    kid = tombstone.lost(v)[0]
    assert "Retired key" in _cli("retire-key", kid, "--vault", root)
    _cli("retire-key", "0" * 16, "--vault", root, ok=False)


def test_the_restore_command_prints_the_warning_for_a_lost_key(root, tmp_path, monkeypatch):
    v = Vault(root)
    forget.forget(v, _seed(v), also=(PHRASE,))
    zp = backup.backup(root)
    _device(monkeypatch, tmp_path / "b-home")
    out = _cli("restore", zp, tmp_path / "restored", "--vault", root)
    assert "Warning" in out and "retire-key" in out and "Restored to" in out


def test_a_damaged_ledger_entry_never_crashes_a_read_or_an_append(root):
    v = Vault(root)
    EventLog(v).append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "note_saved", "text": "x"}},
    )
    tombstone.add(v, tombstone.phrases({"Royal Enfield"}, {"Royal Enfield"}))
    ledger = next((root / "events").glob("*/*/redact.jsonl"))
    ev = json.loads(ledger.read_text("utf-8").splitlines()[0])
    ev["id"] = "01KZZZZZZZZZZZZZZZZZZZZZZ9"
    ev["payload"] = {
        "fp": ["a1x:abc", "a1", "x", "o", "a:", "a9:", "a99999:ab", 5, None],
        "key": ev["payload"]["key"],
        "scope": "phrases",
    }
    with open(ledger, "a", encoding="utf-8") as f:
        f.write(json.dumps(ev) + "\n")
    tombstone._LEDGER.clear()
    assert len(list(EventLog(v).iter_events())) >= 2
    EventLog(v).append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "note_saved", "text": "the Royal Enfield again"}},
    )
    assert tombstone.Tombstone(["a1x:abc", "a1", "x", "o", "a", "a:"], [KEY]).redact("hi") == "hi"


def test_old_chillu_sequences_and_invisible_marks_do_not_bypass_a_forget():
    pairs = (
        (0x0D23, 0x0D7A),
        (0x0D28, 0x0D7B),
        (0x0D30, 0x0D7C),
        (0x0D32, 0x0D7D),
        (0x0D33, 0x0D7E),
    )
    for base, atomic in pairs:  # each of the five: "word word" with the atomic letter
        atomic_word = chr(0x0D05) + chr(0x0D35) + chr(atomic)
        old_word = chr(0x0D05) + chr(0x0D35) + chr(base) + chr(0x0D4D) + chr(0x200D)
        t = _tomb({f"{atomic_word} {atomic_word}"}, {f"{atomic_word} {atomic_word}"})
        assert t.redact(f"{old_word} {old_word}") == tombstone.MARK
        assert t.redact(f"{atomic_word} {atomic_word}") == tombstone.MARK
    t = _tomb({"Royal Enfield"}, {"Royal Enfield"})
    for noise in (0x200C, 0x200D, 0x00AD):
        assert t.redact("Roy" + chr(noise) + "al Enfield") == tombstone.MARK
    kept = "Roy" + chr(0x200C) + "al and a" + chr(0x00AD) + "nother"
    assert t.redact(kept) == kept  # matching only: what is stored keeps its own characters


def test_the_clean_record_is_dropped_when_the_matching_logic_changes(root, monkeypatch):
    t = tombstone.Tombstone({"w:abc"}, [KEY])
    tombstone.clean(root, t, {"f.jsonl": [1, 2]})
    assert tombstone.clean(root, t) == {"f.jsonl": [1, 2]}
    monkeypatch.setattr(tombstone, "REDACT_LOGIC", tombstone.REDACT_LOGIC + 1)
    assert tombstone.clean(root, tombstone.Tombstone({"w:abc"}, [KEY])) == {}


def test_a_sweep_never_runs_a_phrase_across_a_newline(root):
    v = Vault(root)
    tombstone.add(v, tombstone.phrases({"Royal Enfield"}, {"Royal Enfield"}))
    text = "---\ntitle: Royal\n---\nEnfield story\n- Royal\n- Enfield\nI rode the Royal Enfield.\n"
    v.write_text(root / "log.md", text)
    forget.reapply(v)
    assert (root / "log.md").read_text("utf-8") == text.replace("Royal Enfield.", "[forgotten].")


def test_a_ledger_event_with_a_bad_day_is_not_copied_in(root, tmp_path):
    v = Vault(root)
    pid = _seed(v)
    zp = backup.backup(root)
    forget.forget(v, pid, also=(PHRASE,))
    (mirror,) = (Path.home() / ".keepfold" / tombstone.MIRROR).glob("*.jsonl")
    good = json.loads(mirror.read_text("utf-8").splitlines()[0])
    with open(mirror, "a", encoding="utf-8") as f:
        f.write(json.dumps({**good, "id": "01KZZZZZZZZZZZZZZZZZZZZZZ9", "day": "../../x/y"}) + "\n")
    dest = backup.restore(zp, tmp_path / "restored")
    assert not [p for p in dest.rglob("redact.jsonl") if p.parent.parent.parent.name != "events"]
    assert not list(tmp_path.glob("x*")) and _holding(dest) == []


def test_a_forget_that_stops_half_way_is_finished_by_the_periodic_pass(root, monkeypatch):
    v = Vault(root)
    pid = _seed(v)

    def stop(vault):
        raise RuntimeError("stopped")

    with monkeypatch.context() as m:
        m.setattr(forget, "_finish", stop)
        with pytest.raises(RuntimeError):
            forget.forget(v, pid, also=(PHRASE,))
    assert forget.reapply_due(v)  # not marked applied, so the pass runs it
    assert forget.reapply_due(v) == {}  # and once


def test_a_live_id_that_holds_forgotten_words_is_never_mangled(root):
    v = Vault(root)
    EventLog(v).append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "note_saved", "text": "x"}},
    )
    ps = {"Farah Siddiqui"}
    tombstone.add(v, tombstone.phrases(ps, ps))
    live = {
        "kind": "chat_saved",
        "pages": ["farah-siddiqui-sessions"],
        "change": {
            "tool": "patch",
            "id": "farah-siddiqui-sessions",
            "kind": "note",
            "op": "add",
            "update_of": {"page": "farah-siddiqui-sessions"},
        },
        "see": "[[farah-siddiqui-sessions]] and notes/farah-siddiqui-sessions.md",
    }
    eid = "01KZZZZZZZZZZZZZZZZZZZZZ10"
    _raw_event(root, "cli.sync-conflict-1.jsonl", "t", live, eid)
    got = next(e["payload"] for e in EventLog(v).iter_events() if e["id"] == eid)
    assert got["pages"] == ["farah-siddiqui-sessions"]  # read
    assert got["change"]["id"] == "farah-siddiqui-sessions"
    assert got["change"]["update_of"]["page"] == "farah-siddiqui-sessions"
    assert got["see"] == live["see"]
    forget.reapply(v)
    disk = (root / "events" / "2026" / "12" / "cli.sync-conflict-1.jsonl").read_text("utf-8")
    assert "farah-siddiqui-sessions" in disk and "[forgotten]-" not in disk  # and on disk
    # a slug that is all forgotten words is still text; a longer id is not
    t = tombstone.Tombstone(
        {
            f"{p}:{tombstone._mac(KEY, d)}"
            for p, d in tombstone.phrases({"Royal Enfield"}, {"Royal Enfield"})
        },
        [KEY],
    )
    assert t.redact("royal-enfield") == tombstone.MARK
    assert t.redact("royal-enfield-mods") == "royal-enfield-mods"
    assert t.redact("see [[royal-enfield-mods]]") == "see [[royal-enfield-mods]]"


def test_an_export_never_holds_a_forgotten_phrase_in_claims_levels_or_text_files(root, tmp_path):
    v = Vault(root)
    v.create_note("note", "bike-notes", {"title": "Bike notes"}, f"# Bike\n\nmy {PHRASE}\n")
    forget.forget(v, "bike-notes", also=(PHRASE,))
    (root / "resources").mkdir(exist_ok=True)
    (root / "resources" / "raw.txt").write_text(f"clip: {PHRASE}\n", "utf-8")
    (root / "resources" / "data.json").write_text(json.dumps({"t": PHRASE}), "utf-8")
    p = root / "me" / "profile.md"
    p.write_text(p.read_text("utf-8") + f"- Rides a {PHRASE} daily ^c-abcde\n", "utf-8")
    v.create_note("concept", "bike-concept", {"title": f"About {PHRASE}"}, "# c\n")
    out = tmp_path / "out"
    export_notes.export(v, out, list(EventLog(v).iter_events()), datetime.now(UTC))
    assert _holding(out) == []
    assert (out / "resources" / "raw.txt").is_file() and (out / "claims.jsonl").is_file()
    # the claim line itself, forgotten by its id, is left out whole
    tombstone.add(v, [tombstone.claim_entry("profile", "c-abcde")], "line")
    export_notes.export(v, tmp_path / "out2", [], datetime.now(UTC))
    assert "c-abcde" not in (tmp_path / "out2" / "claims.jsonl").read_text("utf-8")


def _export_files(v, tmp_path, name):
    (v.root / "resources").mkdir(exist_ok=True)
    for fname, data in (
        (
            "a.json",
            json.dumps({"x": f"I rode the {PHRASE} today", PHRASE: 5, "a": "Royal", "Enfield": 1}),
        ),
        ("b.jsonl", f'{{"t": "{PHRASE}"}}\n{{"keep": "me"}}\n'),
        ("c.csv", f"name,city\nRoyal,Enfield\nbike,{PHRASE}\n"),
        ("d.json", f'{{bad: "{PHRASE}"'),
        ("e.txt", None),
        ("f.csv", None),
    ):
        p = v.root / "resources" / fname
        if data is not None:
            p.write_text(data, "utf-8")
    (v.root / "resources" / "e.txt").write_bytes("caf\xe9 Royal".encode("cp1252"))
    (v.root / "resources" / "f.csv").write_bytes("a,b\n1,2\n".encode("utf-16"))
    return export_notes.export(
        v, tmp_path / name, list(EventLog(v).iter_events()), datetime.now(UTC)
    )


def test_an_export_redacts_json_and_csv_by_their_structure_and_names_what_it_cannot(root, tmp_path):
    import csv as csvmod

    v = Vault(root)
    forget.forget(v, _seed(v), also=(PHRASE,))
    got = _export_files(v, tmp_path, "out")
    res = tmp_path / "out" / "resources"
    assert json.loads((res / "a.json").read_text("utf-8")) == {
        "x": "I rode the [forgotten] today",
        "a": "Royal",
        "Enfield": 1,
    }  # valid, key dropped
    lines = (res / "b.jsonl").read_text("utf-8").splitlines()
    assert json.loads(lines[0]) == {"t": "[forgotten]"} and lines[1] == '{"keep": "me"}'
    rows = list(csvmod.reader((res / "c.csv").open(newline="", encoding="utf-8")))
    assert rows == [["name", "city"], ["Royal", "Enfield"], ["bike", "[forgotten]"]]
    # what cannot be redacted safely is named and not copied
    assert got["text_left_out"] == 3 and sorted(got["left_out_files"]) == [
        "resources/d.json",
        "resources/e.txt",
        "resources/f.csv",
    ]
    assert not [n for n in ("d.json", "e.txt", "f.csv") if (res / n).exists()]
    assert _holding(tmp_path / "out", "enfield hunter") == []  # lone words stay: only the phrase


def test_an_export_copies_undecodable_text_files_raw_when_nothing_was_forgotten(root, tmp_path):
    v = Vault(root)
    got = _export_files(v, tmp_path, "out")
    res = tmp_path / "out" / "resources"
    assert got["text_left_out"] == 0
    assert (res / "e.txt").read_bytes() == "caf\xe9 Royal".encode("cp1252")
    assert (res / "f.csv").read_bytes() == "a,b\n1,2\n".encode("utf-16")
    assert (res / "d.json").is_file()


def test_the_periodic_pass_does_not_mark_a_forget_in_flight_and_a_second_pass_skips(
    root, tmp_path, monkeypatch
):
    v = Vault(root)
    EventLog(v).append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "note_saved", "text": "x"}},
    )
    tombstone.add(v, tombstone.phrases({"Royal Enfield"}, {"Royal Enfield"}))  # a forget's start
    pending = list(tombstone.PENDING[v.root])
    assert pending
    forget.reapply_due(v)  # the periodic pass, meanwhile
    assert not set(pending) & set(forget._applied()[1].get(str(v.root)) or [])
    tombstone.PENDING.clear()

    _raw_event(
        root, "cli.sync-conflict-4.jsonl", f"B rode {PHRASE}", None, "01KZZZZZZZZZZZZZZZZZZZZZ40"
    )
    with Vault(root).job_lock(forget.SWEEP_LOCK, 1, "held"):  # the app and a server together
        assert forget.reapply_due(v) == {}  # the second skips, cleanly
    assert _holding(root)
    assert forget.reapply_due(v)  # and runs once the lock is free
    assert _holding(root) == []


def test_the_synced_sweep_commits_only_what_it_wrote(root, tmp_path, monkeypatch):
    import subprocess

    v = Vault(root)
    v.create_note("note", "bike-notes", {"title": "Bike notes"}, f"# Bike\n\nmy {PHRASE}\n")
    forget.forget(v, "bike-notes", also=(PHRASE,))
    _raw_event(
        root, "cli.sync-conflict-2.jsonl", f"B rode {PHRASE}", None, "01KZZZZZZZZZZZZZZZZZZZZZ20"
    )
    keys = tombstone.export_keys()
    _device(monkeypatch, tmp_path / "b-home")
    tombstone.import_keys(keys)
    server = Vault(root)  # the one a running server holds
    server.create_note("note", "live-session-note", {"title": "Live"}, "# live\n\nby the session\n")
    forget.sweep_synced(server, wait=False).join(120)

    def git(*a):
        return subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True).stdout

    assert "keepfold: forget (synced)" in git("log", "-3", "--format=%s")
    assert "live-session-note" not in git("show", "--name-only", "--format=%s", "HEAD")
    assert "?? notes/" in git("status", "--short")  # the session's own file stays uncommitted


def test_a_sweep_that_loses_the_race_skips_and_a_running_forget_keeps_its_mark(
    root, tmp_path, monkeypatch
):
    v = Vault(root)
    forget.forget(v, _seed(v), also=(PHRASE,))
    _raw_event(
        root, "cli.sync-conflict-3.jsonl", f"B rode {PHRASE}", None, "01KZZZZZZZZZZZZZZZZZZZZZ30"
    )
    keys = tombstone.export_keys()
    _device(monkeypatch, tmp_path / "b-home")
    tombstone.import_keys(keys)
    with Vault(root).job_lock(forget.SWEEP_LOCK, 1, "held"):  # another server is sweeping
        assert forget.sweep_synced(v) == {}
    assert _holding(root)  # nothing was swept by the loser
    tombstone.PENDING[v.root] = ["01FORGETINFLIGHT"]  # a forget of this process, mid sweep
    forget.reapply(v)  # the periodic pass runs meanwhile
    assert tombstone.PENDING[v.root] == ["01FORGETINFLIGHT"]  # still pending: not marked early
    tombstone.PENDING.clear()
    assert forget.sweep_synced(v) and _holding(root) == []


def test_an_unreadable_forget_record_is_left_as_it_is(root, monkeypatch):
    v = Vault(root)
    pid = _seed(v)
    backup.backup(root)  # stamps the vault, so its record has a name
    forget.forget(v, pid, also=(PHRASE,))
    (mirror,) = (Path.home() / ".keepfold" / tombstone.MIRROR).glob("*.jsonl")
    before = mirror.read_text("utf-8")
    monkeypatch.setattr(tombstone.atomic, "read_text", lambda *a, **k: "")  # refused every try
    forget.forget(v, "lc-1")
    assert mirror.read_text("utf-8") == before  # not rewritten from nothing


def test_a_key_made_without_hard_links_is_never_replaced(monkeypatch):
    def no_link(a, b):
        raise OSError("no hard links here")

    monkeypatch.setattr(tombstone.os, "link", no_link)
    first = tombstone._mint()
    assert tombstone.keys() == (first,)
    assert tombstone._mint() == first  # a second first forget at once keeps the one key


# ---- properties -------------------------------------------------------------------------------

WORDS = ["alpha", "Beta", "gamma", "Pune", "350", chr(0x939) + chr(0x92E)]  # the last: Devanagari
word = st.sampled_from(WORDS)
phrase = st.lists(word, min_size=1, max_size=3).map(" ".join)
# no prefix: a text may be a bare word or a slug ("alpha-beta"), which a redaction takes as text
text = st.lists(
    st.tuples(word, st.sampled_from([" ", ", ", "  ", "-", ". ", "\n"])), min_size=1, max_size=12
).map(lambda ws: "".join(w + s for w, s in ws))
KEY = bytes(range(32))
QUICK = [HealthCheck.too_slow, HealthCheck.data_too_large]  # a cold first draw is not a finding
SLOW = settings(
    max_examples=8,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, *QUICK],
)


def _tomb(own, chat) -> tombstone.Tombstone:
    return tombstone.Tombstone(
        {f"{p}:{tombstone._mac(KEY, d)}" for p, d in tombstone.phrases(own, chat)}, [KEY]
    )


def _ws(t: str) -> list[str]:
    return [w for w, _, _ in tombstone.words(t)]


def _loose(t: str, ps) -> set[str]:
    """The words of `t` that no occurrence of a phrase of `ps` covers: what makes an id live."""
    ws, hit = _ws(t), set()
    for p in ps:
        if pw := _ws(p):
            for i in range(len(ws) - len(pw) + 1):
                if ws[i : i + len(pw)] == pw:
                    hit.update(range(i, i + len(pw)))
    return {w for i, w in enumerate(ws) if i not in hit}


def _gone(t: str, ps) -> bool:
    """No phrase of `ps` is left in `t`, word for word."""
    ws = _ws(t)
    return not any(ws[i : i + len(pw)] == pw for p in ps if (pw := _ws(p)) for i in range(len(ws)))


@settings(deadline=None, suppress_health_check=QUICK)
@given(st.sets(phrase, max_size=3), text, st.booleans())
@example({"alpha"}, "alpha-", False)  # id-shaped, but nothing in it outlives the forget
@example({"alpha"}, "alpha-gamma-", False)  # a live id: gamma outlives the forget, so it stays
@example({"alpha", "alpha alpha gamma"}, "alpha-gamma-", False)  # gamma is in no phrase that occurs
def test_redact_is_idempotent_and_leaves_no_forgotten_phrase(ps, t, chat):
    tomb = _tomb(ps, ps if chat else ())
    once = tomb.redact(t, chat)
    assert tomb.redact(once, chat) == once
    live_id = tombstone.ID_RE.fullmatch(t) and _loose(t, ps)
    assert _gone(once, ps) or (live_id and once == t)
    s = tomb.scrub({"a": [t, {"b": t, t: 1}], "concept": t}, chat)
    assert tomb.scrub(s, chat) == s and s["concept"] == t and s["a"][0] == once


def test_an_id_made_only_of_forgotten_words_is_redacted_a_live_id_is_kept():
    tomb = _tomb({"alpha", "royal enfield"}, ())
    assert tomb.redact("alpha-") == "[forgotten]-"
    assert tomb.redact("royal-enfield") == "[forgotten]"
    assert tomb.redact("alpha-sessions") == "alpha-sessions"  # a live page's id


def _vault(tmp_path_factory) -> Vault:
    d = tmp_path_factory.mktemp("v") / "vault"
    shutil.copytree(FIXTURES / "vault_mini", d)
    return Vault(d)


def _log(v: Vault, t: str) -> None:
    EventLog(v).append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "note_saved", "text": t}},
    )


def _texts(v: Vault) -> list:
    return [
        e["payload"]["text"]
        for e in EventLog(v).iter_events()
        if e.get("kind") == "log" and e["payload"].get("kind") == "note_saved"
    ]


def _on_disk(v: Vault) -> list:
    evs = [
        json.loads(ln)
        for p in sorted(v.root.glob("events/*/*/*.jsonl"))
        for ln in p.read_text("utf-8").splitlines()
        if ln.strip()
    ]
    return [
        e["payload"]["text"]
        for e in sorted(evs, key=lambda e: (e["ts"], e["id"]))
        if e.get("kind") == "log" and e["payload"].get("kind") == "note_saved"
    ]


@SLOW
@given(st.lists(text, min_size=1, max_size=4), st.sets(phrase, min_size=1, max_size=2))
def test_the_order_of_forget_and_import_does_not_matter(tmp_path_factory, ts, ps):
    before, after = _vault(tmp_path_factory), _vault(tmp_path_factory)
    for t in ts:
        _log(before, t)
    for v in (before, after):
        tombstone.add(v, tombstone.phrases(ps, ps))
    for t in ts:
        _log(after, t)
    assert _texts(before) == _texts(after)
    assert all(_gone(t, ps) for t in _texts(before))
    forget.reapply(before)  # what the read shows is what the files then hold
    assert _on_disk(before) == _texts(before) == _on_disk(after)


@SLOW
@given(st.lists(text, min_size=1, max_size=3), phrase)
def test_restore_then_replaying_the_ledger_leaves_the_canary_absent(tmp_path_factory, ts, canary):
    v = _vault(tmp_path_factory)
    for t in ts:
        _log(v, f"{t} {canary} {t}")
    zp = backup.backup(v.root)
    tombstone.add(v, tombstone.phrases({canary}, {canary}))
    r = Vault(backup.restore(zp, tmp_path_factory.mktemp("r") / "restored", ledger_from=v.root))
    assert len(_on_disk(r)) == len(ts)
    assert all(_gone(t, {canary}) for t in [*_on_disk(r), *_texts(r)])
