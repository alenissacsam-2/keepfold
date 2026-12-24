"""`keepfold_prime`, keepfold_find, keepfold_context, keepfold_recall and keepfold_read answer
byte for byte what they answered before the wiring through foldcache and the View
(tests/prime_golden.py: snapshots taken on the base commit), warm, over appends, page edits, a
client switch and a day change, and with every fold cache off."""

import json
import os

import pytest
from conftest import FakeEmbed
from prime_golden import GOLDEN, NAMES, run

from keepfold import foldcache, semantic

pytestmark = pytest.mark.usefixtures("home", "relayed_yes_counts")


@pytest.mark.parametrize("cache", ["on", "off"])
@pytest.mark.parametrize("name", NAMES)
def test_output_equals_the_golden_snapshot(tmp_path, monkeypatch, name, cache):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    monkeypatch.setenv("KEEPFOLD_FOLDCACHE", "0" if cache == "off" else "1")
    foldcache.clear()
    got = run(name, tmp_path / "vault")
    path = GOLDEN / f"{name}.json"
    if os.environ.get("KEEPFOLD_GOLDEN_UPDATE") == "1" and cache == "on":
        path.parent.mkdir(exist_ok=True)
        path.write_text(
            json.dumps(got, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    want = json.loads(path.read_text("utf-8"))
    assert [s["step"] for s in got] == [s["step"] for s in want]
    for g, w in zip(got, want, strict=True):
        assert g == w, g["step"]


def test_the_snapshots_say_something():
    """A snapshot that holds only errors or empty answers proves nothing."""
    for name in NAMES:
        steps = json.loads((GOLDEN / f"{name}.json").read_text("utf-8"))
        assert steps and not any("error" in s["out"] for s in steps), name
        assert any(
            s["tool"] == "keepfold_prime" and len(s["out"].get("context", "")) > 100 for s in steps
        ), name
