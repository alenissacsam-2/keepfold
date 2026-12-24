"""scripts/gen_vault.py (T3): the rich synthetic vault is deterministic, private-data free,
in the planned mix, and every page and event reads back through keepfold's own readers."""

import hashlib
import importlib.util
from pathlib import Path

import pytest

from keepfold.events import EventLog
from keepfold.vault import Vault

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "gen_vault.py"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "bench"
N = 300


@pytest.fixture(scope="module")
def gen():
    spec = importlib.util.spec_from_file_location("gen_vault", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def hashes(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture(scope="module")
def built(gen, tmp_path_factory):
    root = tmp_path_factory.mktemp("gen") / "v"
    return root, gen.generate(root, N, seed=1)


def test_one_seed_gives_identical_bytes(gen, built, tmp_path):
    root, _ = built
    gen.generate(tmp_path / "again", N, seed=1)
    a = hashes(root)
    assert a and a == hashes(tmp_path / "again")
    gen.generate(tmp_path / "other", N, seed=2)
    assert a != hashes(tmp_path / "other")  # the seed matters


def test_no_runtime_state_is_left(built):
    assert not (built[0] / ".keepfold").exists()
    assert not list(built[0].rglob("*.tmp"))


def test_output_holds_nothing_of_the_owners_config(gen, tmp_path):
    marker = "zz-owner-vault-marker-7f3a91"
    home = Path.home()  # conftest points HOME at a temp folder
    (home / ".keepfold").mkdir(parents=True, exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(
        f"vault: {home / marker}\nname: {marker}\n", encoding="utf-8"
    )
    root = tmp_path / "v"
    gen.generate(root, N, seed=1)
    for p in root.rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            assert marker.encode() not in data and str(home).encode() not in data, p


def test_the_mix_holds(built):
    root, r = built
    n = r["counts"]
    assert sum(n.values()) == N

    def files(d):
        return len(list((root / d).glob("*.md")))

    tol = 0.02 * N
    assert abs(files("notes") - 0.60 * N) <= tol
    assert abs(files("resources") + files("archive/chats") - 0.28 * N) <= tol
    assert abs(files("archive/chats") - 0.12 * N) <= tol
    assert abs(files("concepts") + files("domains") - 0.06 * N) <= tol
    assert abs(files("mistakes") - 0.04 * N) <= tol
    assert abs(files("people") + files("journal") - 0.02 * N) <= tol
    assert 2 <= files("domains") <= 40
    assert abs(r["events"] - 2 * N) <= 2


def test_every_page_and_event_reads_back(built):
    root, r = built
    v = Vault(root)
    notes = list(v.iter_notes())
    assert len(notes) == N
    assert all(n.id and n.path.stem == n.id for n in notes)
    evs = list(EventLog(v).iter_events())
    assert len(evs) == r["events"]
    assert {e["kind"] for e in evs} == {"ask", "grade", "log"}
    assert all(e["day"] >= "2024-12-09" for e in evs)


def test_the_graph_has_hubs(built):
    root, _ = built
    deg: dict[str, int] = {}
    for p in (root / "concepts").glob("*.md"):
        for line in p.read_text("utf-8").splitlines():
            if line.startswith("requires:"):
                for t in line.split("[[")[1:]:
                    deg[t.split("]]")[0]] = deg.get(t.split("]]")[0], 0) + 1
    assert deg and max(deg.values()) >= 1.5 * (sum(deg.values()) / len(deg))


def test_it_refuses_a_folder_that_holds_a_vault(gen, tmp_path):
    (tmp_path / ".keepfold").mkdir()
    (tmp_path / ".keepfold" / "keep.txt").write_text("x")
    with pytest.raises(ValueError):
        gen.generate(tmp_path, 10)
    assert (tmp_path / ".keepfold" / "keep.txt").exists()


def test_page_text_is_what_create_note_writes(gen, tmp_path):
    v = Vault(tmp_path / "v")
    fields = {
        "title": "Abc def",
        "kind": "note",
        "date": "2025-01-02",
        "related": ["[[x-1]]", "[[y-2]]"],
        "aliases": [],
    }
    path = v.create_note("note", "abc-1", fields, "# Abc def\n\nbody words\n")
    assert path.read_text("utf-8") == gen.page_text("abc-1", fields, "# Abc def\n\nbody words")


@pytest.mark.slow
def test_a_planted_corpus_is_there_and_deterministic(gen, tmp_path):
    a = gen.generate(tmp_path / "a", 100, seed=1, plant=FIXTURE)
    gen.generate(tmp_path / "b", 100, seed=1, plant=FIXTURE)
    assert a["planted"] == 1018 and hashes(tmp_path / "a") == hashes(tmp_path / "b")
    assert len(list(Vault(tmp_path / "a").iter_notes())) == 100 + 1018


def test_the_rooms_layout_holds_the_same_pages_in_room_folders(gen, built, tmp_path):
    """`--layout rooms`: the same ids and bytes per page, under the room folders (a rooms-1
    stamp is the one file in `.keepfold/`), every page read back by the vault's own readers."""
    legacy, _ = built
    root = tmp_path / "rooms"
    gen.generate(root, N, seed=1, layout="rooms")
    assert not any((root / d).exists() for d in ("concepts", "notes", "people", "archive"))
    assert (root / "4-knowledge" / "concepts").is_dir() and (root / "8-episodes" / "chats").is_dir()
    assert [p.name for p in (root / ".keepfold").iterdir()] == ["format.json"]
    v, was = Vault(root), Vault(legacy)
    for kind in Vault.ROOM_DIRS:
        assert sorted(n.id for n in v.iter_notes(kind)) == sorted(
            n.id for n in was.iter_notes(kind)
        )
    rel = lambda r: {p.name: p.read_bytes() for p in r.rglob("*.md")}  # noqa: E731
    assert rel(root) == rel(legacy)
