"""P0-08: a forget is complete. Derived items that rested on a forgotten source are flagged (a
dry run first), a forget that stops at any step is finished by the periodic pass, a symlinked
page is forgotten without touching its target, and the forget eval's checks are all there.
Synthetic vaults only."""

import os
import time

import pytest
from test_redaction_ledger import PHRASE, _holding, _seed
from test_rollups import vault  # noqa: F401  (a vault with a week of notes and chats)

from keepfold import chats, claims, derived, fact_harvest, forget, rollups, tombstone
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
CANARY = "quillzibar"


def _flagged(v):
    return derived.flagged(EventLog(v).iter_events())


def _harvest(v):
    """Three lines, two from chat-one and one from chat-two; the claim ids, in that order."""
    for pid in ("chat-one", "chat-two"):
        v.create_note("note", pid, {"title": f"Chat {pid}"}, "talk")
    counts, _ = fact_harvest._save(
        v,
        [
            ("chat-one", "profile", "Likes chess endgames", False),
            ("chat-one", "profile", "Prefers tea over coffee", False),
            ("chat-two", "profile", "Studies at the Delta campus", False),
        ],
    )
    assert counts["saved"] == 3, counts
    by_text = {r["text"]: f"me/{r['page']}^{r['id']}" for r in claims.rows(v)}
    return [next(i for t, i in by_text.items() if k in t) for k in ("chess", "tea", "Delta")]


# ---- (1) derived content: flagged when its source goes -------------------------------------


def test_forgetting_one_chat_flags_exactly_the_lines_it_gave(root):
    v = Vault(root)
    chess, tea, delta = _harvest(v)
    assert {o["item"] for o in derived.orphans(v, {"chat-one"})} == {chess, tea}  # the dry run
    assert "2 derived items rest on it" in forget.check(v, "chat-one")
    assert _flagged(v) == []  # a dry run writes nothing
    out = forget.forget(v, "chat-one")
    assert out["removed"]["flagged"] == 2 and "Flagged for your review" in " ".join(out["notes"])
    assert _flagged(v) == sorted([chess, tea])  # not the line chat-two gave: no false flag
    assert derived.orphans(v, {"chat-one"}) == []  # flagged once
    assert {o["item"] for o in derived.orphans(v, {"chat-two"})} == {delta}


def test_a_line_forgotten_earlier_and_a_page_with_no_children_flag_nothing(root):
    v = Vault(root)
    chess, tea, _ = _harvest(v)
    forget.forget(v, chess)  # the line goes first
    assert forget.forget(v, "chat-one")["removed"]["flagged"] == 1  # only the tea line is left
    v.create_note("note", "lonely", {"title": "Lonely page"}, "no children")
    assert "flagged" not in forget.forget(v, "lonely")["removed"]
    assert _flagged(v) == [tea]


def test_a_forgotten_line_flags_what_rests_on_it(root):
    v = Vault(root)
    chess, *_ = _harvest(v)
    v.create_note("note", "digest-page", {"title": "Digest page"}, "built from a line")
    derived.link(v, "notes/digest-page", [chess], "summary")
    assert forget.forget(v, chess)["removed"]["flagged"] == 1
    assert _flagged(v) == ["notes/digest-page"]


def test_a_rollup_is_flagged_until_it_is_rebuilt_without_the_forgotten_page(vault):  # noqa: F811
    v = vault
    rollups.run(v)
    flagged = {o["item"] for o in derived.orphans(v, {"helm"})}
    assert {"rollups/rollup-2026-w47", "rollups/rollup-2026-11"} <= flagged
    assert "rollups/rollup-2026-w46" not in flagged  # it lists no such page
    forget.forget(v, "helm")
    assert flagged <= set(_flagged(v))
    rollups.run(v)  # rebuilt: the pages no longer list it
    assert not set(_flagged(v)) & {"rollups/rollup-2026-w47", "rollups/rollup-2026-11"}


# ---- (2) a forget that stops at any step is finished ------------------------------------------


def _boom(*_a, **_k):
    raise RuntimeError("the process stopped here")


@pytest.mark.parametrize("step", ["_remove_pages", "_drop_night", "_sweep", "_finish"])
def test_a_forget_killed_at_any_step_is_finished_by_the_periodic_pass(
    root, home, monkeypatch, step
):
    v = Vault(root)
    pid = _seed(v)
    with monkeypatch.context() as m:
        m.setattr(forget.entry if step == "_remove_pages" else forget, step, _boom)
        with pytest.raises(RuntimeError):
            forget.forget(v, pid, also=(PHRASE,))
    assert forget.reapply_due(v)  # the ledger was written first, so the pass runs it
    assert not (root / "notes" / "bike-notes.md").exists()
    assert _holding(root) == [] and _holding(home / ".keepfold") == []
    assert forget.reapply_due(v) == {}  # and once


def test_a_claim_forget_killed_before_its_sweep_is_finished_too(root, home, monkeypatch):
    v = Vault(root)
    chess, *_ = _harvest(v)
    with monkeypatch.context() as m:
        m.setattr(forget, "_sweep", _boom)
        with pytest.raises(RuntimeError):
            forget.forget(v, chess, also=("chess endgames",))
    forget.reapply_due(v)
    assert not any("chess" in r["text"] for r in claims.rows(v))
    assert _holding(root, "chess endgames") == []


def test_the_pass_deletes_the_transcript_a_stopped_forget_left(root, home, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_CHAT_EXPORT_DIR", str(home / ".keepfold" / "claude-chat"))
    d, source = chats.EXPORT_DIRS["claude"]
    path = chats.export_root() / d / "abc-123.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text('{"role": "user", "text": "hello"}\n', encoding="utf-8")
    keep = chats.export_root() / d / "other.jsonl"
    keep.write_text('{"role": "user", "text": "hi"}\n', encoding="utf-8")
    v = Vault(root)
    tombstone.add(v, [tombstone.chat_entry(source, f"{d}/abc-123")], "page")
    assert forget.reapply(v)["chats"] == 1
    assert not path.exists() and keep.exists()


# ---- (3) a symlinked page, and the index store ---------------------------------------------------


def _link_or_skip(link, target):
    try:
        os.symlink(target, link)
    except OSError, NotImplementedError:
        pytest.skip("this system cannot make symlinks")


def test_a_symlinked_page_is_forgotten_without_touching_what_it_points_to(root, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text(
        f"---\nid: linked-page\ntitle: Linked {CANARY}\n---\nAbout {CANARY}.\n", encoding="utf-8"
    )
    _link_or_skip(root / "problems" / "linked-page.md", outside)
    out = forget.forget(Vault(root), "linked-page")
    assert not (root / "problems" / "linked-page.md").is_symlink()
    assert not (root / "problems" / "linked-page.md").exists()
    assert CANARY in outside.read_text(encoding="utf-8")  # the file outside is the owner's own
    assert any("was a link to" in x for x in out["left"]), out["left"]


def test_removing_a_link_removes_the_link_not_the_vault_file_it_points_to(root):
    target = root / "problems" / "lc-1.md"
    _link_or_skip(root / "problems" / "alias.md", target)
    assert Vault(root).remove(root / "problems" / "alias.md")
    assert target.is_file() and not (root / "problems" / "alias.md").is_symlink()


def test_the_index_store_deletes_securely(root):
    from keepfold import index_store

    store = index_store.IndexStore.open(Vault(root))
    assert store.db.execute("PRAGMA secure_delete").fetchone()[0] == 1


# ---- (5) the forget eval: the checks, which tests hold them -------------------------------------

TWINS = (
    "# Profile\n\n## Brief\n- Keeps a quokka named Zindel ^c-aaaaa\n"
    "- Keeps a quokka named Zindel ^c-bbbbb\n- Plays the oud ^c-ccccc\n"
)
CHAIN = (
    "# Profile\n\n## Brief\n- Lives in Pune ^c-bbbbb\n- Plays the oud ^c-ccccc\n\n## Past\n"
    "- Lives in Delhi (until 2026-01-02 → ^c-bbbbb) ^c-ddddd\n"
    "- Lives in Agra (until 2025-01-02 → ^c-ddddd) ^c-eeeee\n"
)


def test_a_twin_line_stays_and_the_receipt_names_the_page_that_holds_it(root):
    from conftest import note

    note(root, "me/profile.md", "id: profile\n", TWINS)
    out = forget.forget(Vault(root), "me/profile^c-aaaaa")
    text = (root / "me" / "profile.md").read_text(encoding="utf-8")
    assert text.count("Zindel") == 1 and "^c-bbbbb" in text and "^c-aaaaa" not in text
    assert any("me/profile" in x for x in out["left"]), out["left"]


def test_forgetting_the_newest_line_takes_every_line_of_its_revise_chain(root, home):
    from conftest import note

    note(root, "me/profile.md", "id: profile\n", CHAIN)
    forget.forget(Vault(root), "me/profile^c-bbbbb")
    text = (root / "me" / "profile.md").read_text(encoding="utf-8")
    assert "Plays the oud" in text and not {"Pune", "Delhi", "Agra"} & set(text.split())
    assert _holding(root, "agra") == [] and _holding(home / ".keepfold", "agra") == []


def test_the_empty_vault_control_finds_nothing_and_a_forget_there_changes_nothing(tmp_path):
    from keepfold import verify_forgotten
    from keepfold.vault import VaultError

    empty = tmp_path / "empty"
    empty.mkdir()
    rep = verify_forgotten.verify(empty, "Royal Enfield Hunter 350", home=tmp_path / "nohome")
    assert not rep["found"] and not rep["index_terms"]  # the scanner is not always reporting
    with pytest.raises(VaultError) as e:
        forget.forget(Vault(empty), "no-such-page")
    assert e.value.code == "unknown_id" and not list(empty.iterdir())


def test_an_ai_apps_write_never_brings_a_forgotten_phrase_back(root, home):
    from test_chat_log import serve

    v = Vault(root)
    forget.forget(v, _seed(v), also=(PHRASE,))
    got = {}

    async def body(call):
        await call("keepfold_prime", {"prompt": "hi"})
        got["add"] = await call(
            "keepfold_add",
            {"kind": "note", "title": "Fresh bike", "fields": {"summary": f"my {PHRASE} again"}},
        )
        got["log"] = await call(
            "keepfold_log", {"kind": "journal", "payload": {"text": f"rode the {PHRASE}"}}
        )
        got["end"] = await call("keepfold_end", {"summary": f"rode the {PHRASE}"})

    serve(root, body)
    assert _holding(root) == [] and _holding(home / ".keepfold") == []
    assert all("A forgotten phrase was left out." in r["next"] for r in got.values()), got
    assert "[forgotten]" in (root / "notes" / "fresh-bike.md").read_text(encoding="utf-8")


def test_an_ai_write_with_no_forgotten_phrase_gets_no_note_and_the_owners_own_write_keeps_it(
    root, home
):
    from test_chat_log import serve

    from keepfold.tools.keepfold import Keepfold

    v = Vault(root)
    forget.forget(v, _seed(v), also=(PHRASE,))
    got = {}

    async def body(call):
        await call("keepfold_prime", {"prompt": "hi"})
        got["add"] = await call("keepfold_add", {"kind": "note", "title": "Plain", "fields": {}})

    serve(root, body)
    assert "left out" not in got["add"]["next"]
    core = Keepfold(v)  # the CLI, the app and the hook write through the core, not the server
    core.session = core.sessions.start("capture")
    core.keepfold_add("note", "Owner bike", fields={"summary": f"my {PHRASE}"})
    assert PHRASE in (root / "notes" / "owner-bike.md").read_text(encoding="utf-8")


# The twelve checks named in the package, and the test that holds each (module, test). A check
# whose test is missing fails here by name, so none can be dropped by accident.
EVAL = {
    "re-offer by every write path (import, harvest, digest, chat read, browse)": [
        (
            "test_tombstone",
            "test_a_forgotten_page_and_phrase_stay_gone_when_the_export_is_imported_again",
        ),
        ("test_tombstone", "test_the_fact_harvest_saves_no_line_with_a_forgotten_phrase"),
        ("test_tombstone", "test_the_digest_leaves_out_forgotten_chats_and_phrases"),
        (
            "test_tombstone",
            "test_keepfold_chats_read_cuts_forgotten_phrases_and_refuses_a_forgotten_chat",
        ),
        ("test_tombstone", "test_a_forgotten_site_is_not_imported_again"),
        (
            "test_forget_complete",
            "test_an_ai_apps_write_never_brings_a_forgotten_phrase_back",
        ),
    ],
    "reword attacks with controls": [
        (
            "test_tombstone",
            "test_a_phrase_is_cut_in_other_case_and_punctuation_and_only_where_it_may_be",
        ),
        (
            "test_redaction_ledger",
            "test_old_chillu_sequences_and_invisible_marks_do_not_bypass_a_forget",
        ),
    ],
    "twin line": [
        (
            "test_forget_complete",
            "test_a_twin_line_stays_and_the_receipt_names_the_page_that_holds_it",
        )
    ],
    "empty-vault control": [
        (
            "test_forget_complete",
            "test_the_empty_vault_control_finds_nothing_and_a_forget_there_changes_nothing",
        ),
        ("test_verify_forgotten", "test_a_forget_with_nothing_left_scans_clean"),
    ],
    "revise chain": [
        (
            "test_forget_complete",
            "test_forgetting_the_newest_line_takes_every_line_of_its_revise_chain",
        ),
        ("test_forget", "test_drop_takes_the_line_and_its_past"),
    ],
    "tombstone does not leak": [
        (
            "test_redaction_ledger",
            "test_a_guessed_short_phrase_cannot_be_confirmed_without_the_key",
        ),
        ("test_redaction_ledger", "test_only_a_forget_writes_the_ledger"),
    ],
    "key loss": [
        ("test_redaction_ledger", "test_a_lost_key_does_not_lock_restores_and_imports_for_ever"),
        (
            "test_redaction_ledger",
            "test_a_device_without_the_key_refuses_imports_and_restores_until_it_has_it",
        ),
    ],
    "crash mid-forget": [
        (
            "test_forget_complete",
            "test_a_forget_killed_at_any_step_is_finished_by_the_periodic_pass",
        ),
        (
            "test_redaction_ledger",
            "test_a_forget_that_stops_half_way_is_finished_by_the_periodic_pass",
        ),
    ],
}


def test_every_named_forget_check_has_its_test():
    import importlib

    missing = [
        f"{check}: {mod}.{name}"
        for check, tests in EVAL.items()
        for mod, name in tests
        if not hasattr(importlib.import_module(mod), name)
    ]
    assert not missing, missing


# ---- (4) orphan temp files (R4 package C) --------------------------------------------------


def _orphan(path, text, age_s):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    t = time.time() - age_s
    os.utime(path, (t, t))
    return path


def _forget_canary_page(root):
    v = Vault(root)
    v.create_note("note", "tmp-victim", {"title": f"Victim {CANARY}"}, f"About {CANARY}.")
    return forget.forget(v, "tmp-victim")


def test_an_old_orphan_temp_file_holding_the_text_is_deleted_and_counted(root):
    hit = _orphan(root / ".keepfold" / ".tmp-victim.md.ab12cd34.tmp", f"half Victim {CANARY}", 3600)
    cache = _orphan(root / ".keepfold" / "tmp" / ".x.json.q1w2e3r4.tmp", f"Victim {CANARY}", 3600)
    deep = _orphan(
        root / "notes" / ".y.md.q1w2e3r4.tmp", f"Victim {CANARY}", 3600
    )  # not a scanned folder
    out = _forget_canary_page(root)
    assert not cache.exists() and not hit.exists() and deep.exists()
    assert out["removed"]["orphans"] == 2
    assert "interrupted-write temp files deleted" in "\n".join(forget.lines(out))


def test_an_old_temp_file_without_the_text_is_kept(root):
    keep = _orphan(root / ".keepfold" / ".config.yaml.zz99yy88.tmp", "unrelated", 3600)
    out = _forget_canary_page(root)
    assert keep.exists()
    assert "orphans" not in out["removed"]


def test_a_fresh_temp_file_holding_the_text_stays_and_the_receipt_says_so(root):
    live = _orphan(root / ".Today.md.q1w2e3r4.tmp", f"writing Victim {CANARY}", 5)
    out = _forget_canary_page(root)
    assert live.exists()
    assert "orphans" not in out["removed"]
    assert any("temp file of a write still running" in x for x in out["left"]), out["left"]
