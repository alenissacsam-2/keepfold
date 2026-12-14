"""G15, two-device merge: `sync_resolve.plan` says what to do with each sync conflict copy and
`resolve` does it: the same text (but for Keepfold's own status lines) goes, a clean three-way
merge over the original's committed text is written to the original, a real conflict stays
untouched and is listed, and forgotten text never comes back. No conflict marker is ever written."""

import itertools
import json
import shutil
import subprocess

import pytest
from conftest import FIXTURES, git
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from keepfold import doctor, forget, session, sync_copies, sync_resolve
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")

MARKERS = ("<<<<<<<", "=======", ">>>>>>>")
SYNCTHING = ".sync-conflict-20261124-101010-ABCDEF7"
PHRASE = "Royal Enfield Hunter 350"
_COUNT = itertools.count()


def sections(n: int = 8) -> str:
    return "".join(f"## S{i}\n- item {i}\n\n" for i in range(n))


def commit(root, msg="base"):
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", msg)


def page(root, pid="trip", body=None, **fields) -> Vault:
    """A note page in a committed vault; the Vault."""
    v = Vault(root)
    v.create_note("note", pid, {"title": "Trip", **fields}, sections() if body is None else body)
    commit(root)
    return v


def copy_of(root, rel="notes/trip.md", edit=lambda t: t, suffix=SYNCTHING, committed=True):
    """A conflict copy of `rel` holding `edit(its text)`: the other device's page, which grew
    from the committed text (`committed`) or from the file as it is now; its path."""
    src = root / rel
    shown = subprocess.run(["git", "-C", str(root), "show", f"HEAD:./{rel}"],
                           capture_output=True)
    raw = shown.stdout if committed and shown.returncode == 0 else src.read_bytes()
    dst = src.with_name(src.stem + suffix + src.suffix)
    dst.write_bytes(edit(raw.decode("utf-8")).encode("utf-8"))
    return dst


def edit(root, rel, old, new):
    p = root / rel
    p.write_bytes(p.read_bytes().replace(old.encode(), new.encode()))


def snapshot(root) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and not ({".git", ".keepfold"} & set(p.relative_to(root).parts))}


def no_markers(root) -> bool:
    return not any(m.encode() in b for b in snapshot(root).values() for m in MARKERS)


def heads(root) -> int:
    return int(git(root, "rev-list", "--count", "HEAD"))


def by_action(items) -> dict:
    return {i["copy"].rpartition("/")[2]: i["action"] for i in items}


# ---- same -----------------------------------------------------------------------------------


def test_the_same_text_with_other_status_lines_is_same_and_the_copy_goes(root_committed):
    root = root_committed
    p = root / "concepts" / "two-pointers.md"
    p.write_text(p.read_text("utf-8").replace('id: "two-pointers"\n',
                 'id: "two-pointers"\nkeepfold_status: "learning"\nkeepfold_next: "2026-12-01"\n'),
                 encoding="utf-8", newline="\n")
    cp = copy_of(root, "concepts/two-pointers.md",
                 lambda t: t.replace('keepfold_status: "learning"', 'keepfold_status: "solid"')
                 .replace('keepfold_next: "2026-12-01"\n', ""), committed=False)
    assert [(i["action"], i["copy"]) for i in sync_resolve.plan(Vault(root))] == [
        ("same", "concepts/" + cp.name)]
    before = p.read_bytes()
    out = sync_resolve.resolve(Vault(root))
    assert out["counts"] == {"same": 1, "merge": 0, "conflict": 0, "skip": 0, "private": 0}
    assert not cp.exists() and sync_copies.find(root) == []
    # the original keeps its own text; only a restamp may move its status lines
    assert out["left"] == [] and sync_resolve._strip(p.read_text("utf-8")) == sync_resolve._strip(
        before.decode("utf-8"))


# ---- merge ----------------------------------------------------------------------------------


def test_edits_to_different_sections_merge_into_the_original_in_one_commit(root_committed):
    root = root_committed
    page(root)
    edit(root, "notes/trip.md", "- item 1\n", "- item 1, edited here\n")  # this device
    cp = copy_of(root, edit=lambda t: t.replace("- item 6\n", "- item 6, edited there\n"))
    (plan,) = sync_resolve.plan(Vault(root))
    assert plan == {"copy": "notes/" + cp.name, "original": "notes/trip.md", "action": "merge",
                    "why": plan["why"]} and plan["why"]
    n = heads(root)
    out = sync_resolve.resolve(Vault(root))
    text = (root / "notes/trip.md").read_text("utf-8")
    assert "- item 1, edited here\n" in text and "- item 6, edited there\n" in text
    assert not cp.exists() and no_markers(root)
    assert out["counts"]["merge"] == 1 and out["left"] == []
    assert out["applied"] == [{"copy": "notes/" + cp.name, "original": "notes/trip.md",
                               "action": "merge"}]
    assert heads(root) == n + 1 and out["commit"] == git(root, "rev-parse", "HEAD").strip()
    assert git(root, "log", "-1", "--format=%s").strip() == "keepfold: sync resolve"
    assert "notes/trip.md" in git(root, "show", "--name-only", "--format=", "HEAD")


def test_a_merge_keeps_the_originals_status_lines(root_committed):
    root = root_committed
    p = root / "concepts" / "two-pointers.md"
    edit(root, "concepts/two-pointers.md", 'id: "two-pointers"\n',
         'id: "two-pointers"\nkeepfold_status: "learning"\n')
    edit(root, "concepts/two-pointers.md", "- Move the pointer on the smaller side.\n",
         "- Move the pointer on the smaller side.\n- Sort first.\n")
    copy_of(root, "concepts/two-pointers.md",
            lambda t: t.replace('title: "Two pointers"', 'title: "Two pointers (technique)"')
            .replace('keepfold_status: "learning"\n', ""))
    out = sync_resolve.resolve(Vault(root))
    text = p.read_text("utf-8")
    assert out["counts"]["merge"] == 1, out
    assert 'title: "Two pointers (technique)"' in text and "- Sort first." in text
    assert text.count("keepfold_status:") == 1  # restamped, never lost or doubled


def test_both_devices_adding_one_front_matter_key_is_a_conflict_not_a_broken_page(root_committed):
    root = root_committed
    page(root)
    edit(root, "notes/trip.md", 'id: "trip"\n', 'id: "trip"\nsummary: "here"\n')
    copy_of(root, edit=lambda t: t.replace('title: "Trip"\n', 'title: "Trip"\nsummary: "there"\n'))
    before = snapshot(root)
    (item,) = sync_resolve.plan(Vault(root))
    assert item["action"] == "conflict" and "front matter" in item["why"]
    sync_resolve.resolve(Vault(root))
    assert snapshot(root) == before


# ---- conflict -------------------------------------------------------------------------------


def test_edits_to_the_same_line_are_a_conflict_and_nothing_is_touched(root_committed):
    root = root_committed
    page(root)
    edit(root, "notes/trip.md", "- item 3\n", "- item 3, my way\n")
    copy_of(root, edit=lambda t: t.replace("- item 3\n", "- item 3, your way\n"))
    before, n = snapshot(root), heads(root)
    (item,) = sync_resolve.plan(Vault(root))
    assert item["action"] == "conflict" and "same lines" in item["why"]
    out = sync_resolve.resolve(Vault(root))
    assert snapshot(root) == before and no_markers(root) and heads(root) == n
    assert out["applied"] == [] and out["commit"] is None and out["counts"]["conflict"] == 1
    assert out["left"][0]["action"] == "conflict" and "keep what you want" in out["left"][0]["why"]


def test_with_git_off_only_same_applies_and_the_rest_says_why(root_committed, monkeypatch):
    root = root_committed
    page(root)
    edit(root, "notes/trip.md", "- item 1\n", "- item 1, mine\n")
    differ = copy_of(root, edit=lambda t: t.replace("- item 6\n", "- item 6, theirs\n"))
    same = copy_of(root, suffix=".sync-conflict-20261124-101011-ABCDEF8")
    same.write_bytes((root / "notes/trip.md").read_bytes())
    monkeypatch.setattr(session, "git_choice", lambda config=None: (False, False))
    got = {i["copy"]: i for i in sync_resolve.plan(Vault(root))}
    assert got["notes/" + same.name]["action"] == "same"
    assert got["notes/" + differ.name]["action"] == "conflict"
    assert "git history is off" in got["notes/" + differ.name]["why"]
    sync_resolve.resolve(Vault(root))
    assert not same.exists() and differ.exists() and no_markers(root)
    assert "theirs" not in (root / "notes/trip.md").read_text("utf-8")


def test_a_page_never_committed_has_no_base_so_it_does_not_merge(root_committed):
    root = root_committed
    Vault(root).create_note("note", "fresh", {"title": "Fresh"}, sections())
    copy_of(root, "notes/fresh.md", lambda t: t.replace("- item 6\n", "- item 6, theirs\n"))
    edit(root, "notes/fresh.md", "- item 1\n", "- item 1, mine\n")
    (item,) = sync_resolve.plan(Vault(root))
    assert item["action"] == "conflict" and "no committed version" in item["why"]


# ---- skip -----------------------------------------------------------------------------------


def test_an_event_file_copy_is_skipped(root_committed):
    root = root_committed
    d = root / "events" / "2026" / "11"
    d.mkdir(parents=True)
    (d / "s_01JCDE0000000000000000ABCD.jsonl").write_text('{"a":1}\n')
    cp = d / f"s_01JCDE0000000000000000ABCD{SYNCTHING}.jsonl"
    cp.write_text('{"a":2}\n')
    commit(root)
    (item,) = sync_resolve.plan(Vault(root))
    assert item["action"] == "skip" and "event file" in item["why"]
    out = sync_resolve.resolve(Vault(root))
    assert cp.exists() and out["counts"]["skip"] == 1 and out["applied"] == []


def test_a_page_outside_the_kind_folders_and_a_binary_copy_are_skipped(root_committed):
    root = root_committed
    page(root)
    (root / "Today.md").write_text("a\n")
    (root / f"Today{SYNCTHING}.md").write_text("b\n")
    copy_of(root, "notes/trip.md", lambda t: t, suffix=" (conflicted copy 2026-11-24)")
    bad = root / "notes" / f"trip{SYNCTHING}.md"
    bad.write_bytes(b"\xff\xfe\x00broken")
    got = {i["copy"]: i for i in sync_resolve.plan(Vault(root))}
    assert got[f"Today{SYNCTHING}.md"]["action"] == "skip"
    assert got[f"notes/trip{SYNCTHING}.md"]["action"] == "skip"
    assert "UTF-8" in got[f"notes/trip{SYNCTHING}.md"]["why"]
    assert got["notes/trip (conflicted copy 2026-11-24).md"]["action"] == "same"


def test_a_copy_whose_original_is_gone_is_skipped(root_committed):
    root = root_committed
    page(root)
    cp = copy_of(root)
    (root / "notes/trip.md").unlink()
    (item,) = sync_resolve.plan(Vault(root))
    assert item["action"] == "skip" and "original is gone" in item["why"]
    sync_resolve.resolve(Vault(root))
    assert cp.exists()


# ---- privacy --------------------------------------------------------------------------------


def test_a_private_browse_copy_is_never_read(root_committed, monkeypatch):
    root = root_committed
    d = root / "browse" / "private"
    d.mkdir(parents=True)
    (d / "2026-11-24.md").write_text("visit\n")
    secret = d / f"2026-11-24{SYNCTHING}.md"
    secret.write_text("a private visit\n")
    seen = []
    real = type(secret).read_bytes
    monkeypatch.setattr(type(secret), "read_bytes",
                        lambda self: (seen.append(str(self)), real(self))[1])
    real_open = open

    def spy(file, *a, **k):
        seen.append(str(file))
        return real_open(file, *a, **k)
    monkeypatch.setattr("builtins.open", spy)
    assert sync_resolve.plan(Vault(root)) == []
    out = sync_resolve.resolve(Vault(root), dry_run=True)
    assert out["counts"]["private"] == 0 and out["left"] == []
    assert not [s for s in seen if s.replace("\\", "/").find("browse/private") >= 0]


def test_a_private_pages_copy_is_counted_never_planned_or_merged(root_committed):
    root = root_committed
    page(root, private=True)
    edit(root, "notes/trip.md", "- item 1\n", "- item 1, mine\n")
    cp = copy_of(root, edit=lambda t: t.replace("- item 6\n", "- item 6, theirs\n"))
    assert sync_resolve.plan(Vault(root)) == []
    before = snapshot(root)
    out = sync_resolve.resolve(Vault(root))
    assert out["counts"]["private"] == 1 and out["applied"] == [] and out["left"] == []
    assert cp.exists() and snapshot(root) == before and "trip" not in json.dumps(out)


# ---- forgotten text ------------------------------------------------------------------------


def test_the_copy_of_a_forgotten_page_is_not_merged_back(root_committed):
    root = root_committed
    v = Vault(root)
    v.create_note("note", "bike-notes", {"title": "Bike notes"},
                  sections() + f"I ride a {PHRASE}.\n")
    commit(root)
    cp = copy_of(root, "notes/bike-notes.md", lambda t: t.replace("- item 6\n", "- item 6 b\n"))
    forget.forget(v, "bike-notes")  # this device; the other still has the page
    assert not (root / "notes/bike-notes.md").exists() and cp.exists()
    (item,) = sync_resolve.plan(Vault(root))
    assert item["action"] == "skip" and item["why"] == "holds text you forgot"
    out = sync_resolve.resolve(Vault(root))
    assert cp.exists() and not (root / "notes/bike-notes.md").exists()
    assert "enfield" not in json.dumps(out).lower()


def test_a_copy_holding_a_forgotten_phrase_is_left_alone(root_committed):
    root = root_committed
    v = page(root)
    v.create_note("note", "bike-notes", {"title": "Bike notes"}, f"I ride a {PHRASE}.\n")
    forget.forget(v, "bike-notes", also=(PHRASE,))
    commit(root, "after forget")
    edit(root, "notes/trip.md", "- item 1\n", "- item 1, mine\n")
    cp = copy_of(root, edit=lambda t: t.replace("- item 6\n", f"- item 6, a {PHRASE} ride\n"))
    before = snapshot(root)
    (item,) = sync_resolve.plan(Vault(root))
    assert item["action"] == "skip" and item["why"] == "holds text you forgot"
    out = sync_resolve.resolve(Vault(root))
    assert snapshot(root) == before and cp.exists()
    assert "enfield" not in json.dumps(out).lower() and "enfield" not in json.dumps(
        sync_resolve.plan(Vault(root))).lower()
    assert out["left"][0]["why"] == "holds text you forgot"


# ---- dry run, a busy repo -------------------------------------------------------------------


def test_dry_run_writes_nothing(root_committed):
    root = root_committed
    page(root)
    edit(root, "notes/trip.md", "- item 1\n", "- item 1, mine\n")
    copy_of(root, edit=lambda t: t.replace("- item 6\n", "- item 6, theirs\n"))
    same = copy_of(root, suffix=".sync-conflict-20261124-101011-ABCDEF8")
    same.write_bytes((root / "notes/trip.md").read_bytes())
    before, n, status = snapshot(root), heads(root), git(root, "status", "--porcelain")
    out = sync_resolve.resolve(Vault(root), dry_run=True)
    assert out["dry_run"] is True and out["commit"] is None
    assert out["counts"]["merge"] == 1 and out["counts"]["same"] == 1
    assert snapshot(root) == before and heads(root) == n
    assert git(root, "status", "--porcelain") == status


def test_resolve_refuses_a_repo_in_the_middle_of_an_operation(root_committed):
    root = root_committed
    page(root)
    copy_of(root)
    (root / ".git" / "MERGE_HEAD").write_text(git(root, "rev-parse", "HEAD"))
    before = snapshot(root)
    with pytest.raises(VaultError, match="mid-operation"):
        sync_resolve.resolve(Vault(root))
    assert snapshot(root) == before
    sync_resolve.resolve(Vault(root), dry_run=True)  # a dry run changes nothing, so it may


def test_an_original_edited_by_hand_during_the_apply_is_left_and_listed(root_committed,
                                                                         monkeypatch):
    root = root_committed
    page(root)
    edit(root, "notes/trip.md", "- item 1\n", "- item 1, mine\n")
    copy_of(root, edit=lambda t: t.replace("- item 6\n", "- item 6, theirs\n"))
    real = sync_resolve._plan

    def late(vault, copies=None):
        items = real(vault, copies)
        edit(root, "notes/trip.md", "- item 2\n", "- item 2, typed meanwhile\n")
        return items
    monkeypatch.setattr(sync_resolve, "_plan", late)
    out = sync_resolve.resolve(Vault(root))
    assert out["applied"] == [] and out["left"][0]["action"] == "skip"
    assert "typed meanwhile" in (root / "notes/trip.md").read_text("utf-8")
    assert no_markers(root)


# ---- doctor ---------------------------------------------------------------------------------


def test_doctor_says_how_many_copies_resolve_by_themselves(root_committed):
    root = root_committed
    page(root)
    same = copy_of(root)
    status, _, detail, fix = doctor.check_sync_copies(root)
    assert status == "WARN" and detail.startswith("1 found: notes/" + same.name)
    assert fix.startswith(doctor.SYNC_COPY_FIX) and "`keepfold sync resolve`" in fix
    assert "settles 1 of the 1 automatically" in fix
    edit(root, "notes/trip.md", "- item 3\n", "- item 3, mine\n")
    copy_of(root, edit=lambda t: t.replace("- item 3\n", "- item 3, theirs\n"),
            suffix=".sync-conflict-20261124-101011-ABCDEF8")
    assert "settles 1 of the 2 automatically" in doctor.check_sync_copies(root)[3]
    same.unlink()
    assert "keepfold sync resolve" not in doctor.check_sync_copies(root)[3]  # nothing to settle


# ---- the property ---------------------------------------------------------------------------


@settings(max_examples=25, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(st.lists(st.sampled_from("-AB"), min_size=8, max_size=8))
def test_non_overlapping_edits_on_two_sides_both_survive_and_leave_no_markers(tmp_path, who):
    # a line edited on one side only, and no A line next to a B line (adjacent edits conflict)
    if any({a, b} == {"A", "B"} for a, b in zip(who, who[1:], strict=False)):
        who = ["-" if w == "B" else w for w in who]
    root = tmp_path / f"v{next(_COUNT)}"  # a fresh vault per example
    shutil.copytree(FIXTURES / "vault_mini", root)
    (root / ".gitignore").write_text(".keepfold/*\n")
    git(root, "init", "-q")
    page(root)
    here = {i for i, w in enumerate(who) if w == "A"}
    there = {i for i, w in enumerate(who) if w == "B"}
    for i in here:
        edit(root, "notes/trip.md", f"- item {i}\n", f"- item {i} by A\n")
    cp = copy_of(root, edit=lambda t: _replace_all(t, there, "B"))
    out = sync_resolve.resolve(Vault(root))
    text = (root / "notes/trip.md").read_text("utf-8")
    assert no_markers(root) and not cp.exists() and out["counts"]["conflict"] == 0, (who, out)
    assert all(f"- item {i} by A\n" in text for i in here)
    assert all(f"- item {i} by B\n" in text for i in there)
    assert all(f"- item {i}\n" in text for i in set(range(8)) - here - there)


def _replace_all(text: str, idx, side: str) -> str:
    for i in idx:
        text = text.replace(f"- item {i}\n", f"- item {i} by {side}\n")
    return text
