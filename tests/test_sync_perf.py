"""O4 timing: ten changed pages on a 6,000-page vault travel from one device to the other in
under five seconds a round. Perf marker: skipped under -n, run with `pytest -m perf`."""

import importlib.util
import time
from pathlib import Path

import pytest
from sync_world import edit, pages, pair

HERE = Path(__file__).resolve().parent
LIMIT_S = 5.0


def _gen():
    spec = importlib.util.spec_from_file_location("gen_vault", HERE.parent / "scripts/gen_vault.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.perf
def test_ten_changes_on_a_6k_page_vault_sync_in_under_five_seconds(tmp_path):
    src = tmp_path / "src"
    _gen().generate(src, 6000, seed=3)
    w = pair(tmp_path / "world", src)
    notes = sorted(p.stem for p in (w.paths["a"] / "notes").glob("*.md"))[:10]
    assert len(notes) == 10
    with w.on("a"):
        for page_id in notes:
            edit(w.vault("a"), "note", page_id, lambda t: t + "\nA sentence added on the laptop.\n")
    t0 = time.perf_counter()
    sent = w.sync("a")
    t1 = time.perf_counter()
    got = w.sync("b")
    t2 = time.perf_counter()
    print(f"send round {t1 - t0:.2f} s, apply round {t2 - t1:.2f} s")
    assert sent.sent == 1 and got.pages == 10 and not got.problems
    assert t1 - t0 < LIMIT_S and t2 - t1 < LIMIT_S
    assert {k: v for k, v in pages(w.paths["a"]).items() if "keepfold" not in k} == {
        k: v for k, v in pages(w.paths["b"]).items() if "keepfold" not in k
    }


@pytest.mark.perf
def test_the_snapshot_of_a_6k_page_vault_is_under_50_mb(tmp_path):
    src = tmp_path / "src"
    _gen().generate(src, 6000, seed=3)
    w = pair(tmp_path / "world", src)
    sizes = [p.stat().st_size for p in w.relay.rglob("snapshot.age")]
    assert len(sizes) == 1
    print(f"snapshot {sizes[0] / 2**20:.1f} MB")
    assert sizes[0] < 50 << 20
