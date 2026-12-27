"""The held-out split (data/v5/heldout): generated worlds that run, verify and report like dev."""

import json
from pathlib import Path

from memlife import gen, report, run
from memlife.adapters.base import Adapter
from memlife.verify import check_split

DATA = Path(__file__).resolve().parents[1] / "data" / "v5"
SEED = "memlife-sota-heldout-27dec"


class Empty(Adapter):
    """A system that remembers nothing: enough to drive the runner end to end."""

    name, system_version, adapter_version = "empty", "0", "0"

    def support(self):
        return {}

    def reset(self):
        pass

    def ingest(self, session, date):
        pass

    def settle(self):
        pass

    def query(self, text, k=10):
        return {"items": []}

    def forget(self, subject):
        pass

    def export(self):
        return []


def test_heldout_is_the_manifested_seed_and_verifies():
    man = json.loads((DATA / "heldout" / "MANIFEST.json").read_text(encoding="utf-8"))
    assert man["seed"] == SEED and man["generator_version"] == 5 and len(man["files"]) == 24
    assert check_split(DATA / "heldout")[1] == []
    assert (
        man["dataset_hash"]
        != json.loads((DATA / "dev" / "MANIFEST.json").read_text())["dataset_hash"]
    )


def test_runner_and_report_take_a_generated_split(tmp_path):
    files = gen.generate(SEED, 1, True, 5)  # tiny set: one world per form, same worlds as k=1
    split = tmp_path / "tiny"
    split.mkdir()
    for name, data in files.items():
        (split / name).write_bytes(data)
    out = run.run_benchmark(
        Empty(), split, tmp_path / "r.jsonl", worlds_filter=["en-1"], runs=1, ingests=1
    )
    md, _ = report.build([str(out)], split)
    assert "S1" in md
    assert files["en-1.json"] == (DATA / "heldout" / "en-1.json").read_bytes()
