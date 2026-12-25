"""Deck packs: a topic's or track's cards out as one JSON file, a pack read back in with a preview,
dedupe, size caps and refused text. Made-up vaults only (tests/fixtures/vault_mini)."""

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from keepfold import deck_pack, levels, study_cards
from keepfold.catalog import Catalog
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")

FIXTURES = Path(__file__).parent / "fixtures"
CARDS = "\n- Why does it work? :: Move the smaller side.\n- What is a window? :: A span of items.\n"


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".keepfold").mkdir()
    page = r / "concepts" / "two-pointers.md"
    page.write_bytes((page.read_text("utf-8") + CARDS).encode())
    diary = r / "concepts" / "secret-diary.md"
    diary.write_bytes((diary.read_text("utf-8") + "\n- Private? :: Yes\n").encode())
    return r


def pack(*cards, title="Shared"):
    return {"format": "keepfold-deck", "version": 1, "title": title, "cards": list(cards)}


def card(front, back="An answer."):
    return {"front": front, "back": back}


def write(tmp_path, data, name="p.json"):
    f = tmp_path / name
    f.write_bytes((data if isinstance(data, str) else json.dumps(data)).encode())
    return f


# ---- out ----


def test_a_topic_exports_its_cards_and_never_a_private_one(root):
    p = deck_pack.export_pack(Vault(root), topic="dsa")
    fronts = [c["front"] for c in p["cards"]]
    assert "Why does it work?" in fronts and "Private?" not in fronts
    assert p["format"] == "keepfold-deck" and p["title"] == "Data structures and algorithms"
    assert all(set(c) == {"front", "back"} for c in p["cards"])


def test_a_track_exports_the_cards_of_what_its_checklist_links(root):
    p = deck_pack.export_pack(Vault(root), track="sprint-test")
    assert p["title"] == "Test sprint"
    assert "What is a window?" in [c["front"] for c in p["cards"]]


def test_export_needs_exactly_one_of_track_or_topic_and_some_cards(root):
    v = Vault(root)
    for kw in ({}, {"track": "sprint-test", "topic": "dsa"}):
        with pytest.raises(VaultError, match="either a track or a topic"):
            deck_pack.export_pack(v, **kw)
    with pytest.raises(VaultError, match="No cards"):
        deck_pack.export_pack(v, topic="secret-diary")


def test_the_cards_of_one_concept_only_with_only(root):
    got = study_cards.rows(Vault(root), only={"arrays-basics"})
    assert all(tag.endswith("arrays-basics") for *_, tag in got)


# ---- in: refusals ----


def test_a_file_that_is_not_a_pack_is_refused(tmp_path):
    for data in ("not json", "[]", {"format": "other", "version": 1, "cards": [card("a")]}):
        with pytest.raises(VaultError, match="deck pack"):
            deck_pack.load(write(tmp_path, data))
    with pytest.raises(VaultError, match="1 to 500 cards"):
        deck_pack.load(write(tmp_path, pack()))
    with pytest.raises(VaultError, match="1 to 500 cards"):
        deck_pack.load(write(tmp_path, pack(*[card(f"q{i}") for i in range(501)])))


def test_a_file_over_the_size_cap_is_refused_unread(tmp_path):
    big = write(tmp_path, pack(card("q", "a" * deck_pack.MAX_BYTES)))
    with pytest.raises(VaultError, match="over 1000 KB"):
        deck_pack.load(big)


@pytest.mark.parametrize(
    "front, back, why",
    [
        ("<script>alert(1)</script>Q", "a", "markup"),
        ("Q", "[click](http://evil.test)", "link"),
        ("Q", "see https://evil.test/x", "link"),
        ("![x](http://evil.test/p.png)", "a", "image"),
        ("Q\u202eevil", "a", "hidden character"),
        ("Q", "   ", "empty"),
        ("q" * 401, "a", "over 400"),
        ("Q :: sneaky", "a", "'::'"),
        ("```", "a", "code block"),
        ("Q", "key sk-ant-api03-" + "x" * 40, "key"),
        (5, "a", "must be text"),
    ],
)
def test_a_hostile_or_broken_card_is_refused_with_its_reason(root, front, back, why):
    prev = deck_pack.preview(Vault(root), pack({"front": front, "back": back}, card("Fine?")))
    assert [r for _, r in prev.refused if why in r], prev.refused
    assert prev.new == [("Fine?", "An answer.")] and prev.refused[0][0] == 1


def test_a_card_that_is_not_an_object_is_refused(root):
    prev = deck_pack.preview(Vault(root), pack("just text", card("Fine?")))
    assert len(prev.refused) == 1 and len(prev.new) == 1


# ---- in: dedupe, apply ----


def test_a_card_the_vault_has_or_the_pack_repeats_is_a_duplicate(root):
    prev = deck_pack.preview(
        Vault(root),
        pack(
            card("  why DOES it  work? "),
            card("New one?"),
            card("new one?"),
            card("Why does it work?"),
        ),
    )
    assert prev.new == [("New one?", "An answer.")] and prev.duplicates == 3


def test_apply_writes_the_new_cards_on_one_page_and_nothing_else(root):
    v = Vault(root)
    log = root / ".keepfold" / "events"
    before = sorted(p.name for p in log.rglob("*")) if log.exists() else []
    prev = deck_pack.preview(
        v, pack(card("What is a heap?", "A tree."), card("Dup?"), title="My deck")
    )
    cid = deck_pack.apply(v, prev)
    assert cid == "my-deck"
    cat = Catalog.load(v)
    assert cat.entries[cid].parent == "shared-decks.imported"
    body = v.read("concept", cid).body
    assert "What is a heap? :: A tree." in body and deck_pack.NOTE in body
    assert ("What is a heap?", "A tree.", f"keepfold {cid}") in study_cards.rows(v)
    assert before == (sorted(p.name for p in log.rglob("*")) if log.exists() else [])
    states, _ = levels.replay(v, today="2026-12-26")
    assert getattr(states.get(cid), "state", "not_started") == "not_started"


def test_importing_the_same_pack_again_adds_nothing(root):
    v = Vault(root)
    first = deck_pack.preview(v, pack(card("What is a heap?"), title="Deck"))
    deck_pack.apply(v, first)
    again = deck_pack.preview(v, pack(card("What is a heap?"), title="Deck"))
    assert again.new == [] and again.duplicates == 1
    with pytest.raises(VaultError, match="Nothing new"):
        deck_pack.apply(v, again)


def test_a_second_pack_with_the_same_title_adds_to_the_same_page(root):
    v = Vault(root)
    deck_pack.apply(v, deck_pack.preview(v, pack(card("One?"), title="Deck")))
    cid = deck_pack.apply(v, deck_pack.preview(v, pack(card("Two?"), title="Deck")))
    body = v.read("concept", cid).body
    assert "One? ::" in body and "Two? ::" in body and body.count(deck_pack.NOTE) == 1


def test_a_deck_title_that_names_a_concept_elsewhere_is_refused(root):
    v = Vault(root)
    with pytest.raises(VaultError, match="already exists"):
        deck_pack.apply(v, deck_pack.preview(v, pack(card("One?"), title="Two pointers")))


def test_practice_a_pack_carries_is_dropped(root, tmp_path):
    v = Vault(root)
    rich = pack(
        {**card("Scored?"), "interval": 400, "reps": 90, "ease": 3.0, "last_review": "2026-12-01"}
    )
    cid = deck_pack.apply(v, deck_pack.preview(v, deck_pack.load(write(tmp_path, rich))))
    assert "400" not in v.read("concept", cid).body
    states, _ = levels.replay(v, today="2026-12-26")
    assert getattr(states.get(cid), "attempts", 0) == 0
    assert not list(EventLog(v).iter_events())


# ---- the CLI ----


def test_cli_exports_then_previews_then_imports(root, tmp_path):
    out = tmp_path / "dsa.deck.json"
    r = CliRunner().invoke(
        app, ["study", "deck-export", str(out), "--topic", "dsa", "--vault", str(root)]
    )
    assert r.exit_code == 0 and "wrote 2 cards" in r.output, r.output
    inside = root / "x.json"
    bad = CliRunner().invoke(
        app, ["study", "deck-export", str(inside), "--topic", "dsa", "--vault", str(root)]
    )
    assert bad.exit_code != 0 and not inside.exists()
    # a fresh vault has none of the cards: preview writes nothing, --yes writes
    other = tmp_path / "other"
    shutil.copytree(FIXTURES / "vault_mini", other)
    (other / ".keepfold").mkdir()
    r = CliRunner().invoke(app, ["study", "deck-import", str(out), "--vault", str(other)])
    assert "2 new, 0 already yours, 0 refused" in r.output and "preview only" in r.output
    assert not (other / "concepts" / "data-structures-and-algorithms.md").exists()
    r = CliRunner().invoke(app, ["study", "deck-import", str(out), "--yes", "--vault", str(other)])
    assert r.exit_code == 0 and "added 2 cards to [[data-structures-and-algorithms]]" in r.output
    r = CliRunner().invoke(app, ["study", "deck-import", str(out), "--yes", "--vault", str(other)])
    assert "0 new, 2 already yours" in r.output and "added" not in r.output


def test_cli_refuses_a_bad_file_with_a_clean_error(root, tmp_path):
    f = write(tmp_path, "{nope")
    r = CliRunner().invoke(app, ["study", "deck-import", str(f), "--vault", str(root)])
    assert r.exit_code != 0 and "Traceback" not in r.output
