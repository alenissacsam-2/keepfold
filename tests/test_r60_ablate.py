"""scripts/r60_ablate.py: constants resolve by name, a typo fails, the output is relabelled."""

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "r60_ablate.py"


def _mod():
    spec = importlib.util.spec_from_file_location("r60_ablate", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_resolve_finds_semantic_then_graph_and_refuses_a_typo():
    from keepfold import graph, semantic

    m = _mod()
    assert m.resolve("ENTITY_W") == (semantic, "ENTITY_W")
    assert m.resolve("DF_CAP") == (graph, "DF_CAP")
    assert m.resolve("graph.CASELESS_WORDS") == (graph, "CASELESS_WORDS")
    with pytest.raises(SystemExit):
        m.resolve("ENTITY_WW")
    with pytest.raises(SystemExit):
        m.resolve("nomod.DF_CAP")


def test_literal_parses_python_values_and_keeps_other_text():
    m = _mod()
    assert m.literal("1.0") == 1.0 and m.literal("True") is True
    assert m.literal('"reserved"') == "reserved" and m.literal("reserved") == "reserved"


def test_relabel_rewrites_every_system(tmp_path):
    p = tmp_path / "r.jsonl"
    p.write_text('{"system": "keepfold", "x": "é"}\n{"system": "keepfold", "x": 2}\n', "utf-8")
    assert _mod().relabel(p, "w1") == 2
    rows = [json.loads(x) for x in p.read_text("utf-8").splitlines()]
    assert {r["system"] for r in rows} == {"keepfold-w1"} and rows[0]["x"] == "é"
