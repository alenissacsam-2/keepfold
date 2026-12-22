"""NEXT.md item 1: the recall usage log and `keepfold eval recall`."""

import json

import pytest
from conftest import FakeEmbed, events
from test_semantic import ids, idx, root  # noqa: F401  (test_semantic's seeded vault)
from typer.testing import CliRunner

from keepfold import logwriter, recall_log, semantic
from keepfold.cli import app
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def logged(root):  # noqa: F811
    logwriter.flush()
    return [json.loads(x) for x in (root / recall_log.FILE).read_text("utf-8").splitlines()]


def test_recall_and_context_are_logged_and_reads_link_to_them(root, monkeypatch):  # noqa: F811
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    c = Keepfold(Vault(root))
    got = ids(c.keepfold_recall("vehicle")["hits"])
    c.keepfold_context(topic="automobile")
    c.keepfold_read("pasta")  # returned by the recall only
    c.keepfold_read("engines")  # returned by both: the latest recall
    c.keepfold_recall("I like cars.", check=True)  # a check is not logged
    rows = logged(root)
    assert [r.get("tool") for r in rows] == ["keepfold_recall", "keepfold_context", None, None]
    assert rows[0]["query"] == "vehicle" and rows[0]["ids"] == got and rows[0]["ts"]
    assert "pasta" in got and "pasta" not in rows[1]["ids"]
    assert rows[2] == {"ts": rows[2]["ts"], "opened": rows[0]["rid"], "id": "pasta"}
    assert rows[3]["opened"] == rows[1]["rid"] and rows[3]["id"] == "engines"
    assert events(root) == []  # never in the event log (but the server's retrieval events)

    c._recalls = [(t - recall_log.WINDOW_S - 1, rid, i) for t, rid, i in c._recalls]
    c.keepfold_read("gearbox")  # too late: no row
    assert len(logged(root)) == 4

    monkeypatch.setattr(recall_log, "CAP", 3)
    c.keepfold_recall("motor")
    assert [r.get("query") for r in logged(root)] == [None, None, "motor"]


def test_eval_set_and_metrics(idx):  # noqa: F811
    rows = [
        {"rid": "a", "query": "vehicle", "ids": ["engines"]},
        {"rid": "b", "query": "nothing opened", "ids": ["pasta"]},
        {"rid": "c", "query": "opened elsewhere", "ids": ["pasta"]},
        {"opened": "a", "id": "engines"},
        {"opened": "a", "id": "gearbox"},
        {"opened": "c", "id": "engines"},
    ]
    assert recall_log.eval_set(rows) == [("vehicle", {"engines", "gearbox"})]
    m = recall_log.evaluate(idx, [("vehicle", {"pasta"})], FakeEmbed(), k=3)
    assert m["current"] == (1.0, pytest.approx(1 / 3))
    assert set(m) == set(recall_log.VARIANTS) and m["rrf"][0] == 1.0
    assert recall_log.evaluate(idx, [], None)["current"] == (0.0, 0.0)


def test_eval_cli_prints_each_variant(root, monkeypatch):  # noqa: F811
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    c = Keepfold(Vault(root))
    c.keepfold_recall("vehicle")
    c.keepfold_read("engines")
    run = CliRunner().invoke
    out = run(app, ["eval", "recall", "--vault", str(root), "--k", "3"])
    assert out.exit_code == 0, out.output
    assert "queries: 1 (too few to trust" in out.output
    assert "prime slices: 0; pages read within 10 min after one: 0, 0 not in" in out.output
    out = run(app, ["eval", "recall", "--vault", str(root)])
    rows = {ln.split()[0]: ln.split()[1:] for ln in out.output.splitlines()[2:]}
    assert rows["current"] == ["1.000", "1.000"]
    assert rows["no-downrank"] == ["1.000", "1.000"]  # no chat pages: same as current


def test_an_old_rerank_config_and_eval_history_still_work(idx, root, home):  # noqa: F811
    """The reranker is gone (0.9.0, no gain by benchmark). A config that still says `rerank:`
    is read without a doctor warning and kept on write; old eval rows of its variants load."""
    from keepfold import doctor, eval_history, taint

    base = semantic.recall(idx, "vehicle", None)
    cfg = home / ".keepfold/config.yaml"
    cfg.parent.mkdir(exist_ok=True)
    for on in ("true", "false"):
        cfg.write_text(f"vault: x\nrerank: {on}\n", "utf-8")
        assert semantic.search(idx, "vehicle")[0] == base  # no model here: keyword + graph
        assert doctor.check_exclude()[0] == "PASS" and taint.unknown_keys() == []
    taint.write_config({"vault": "y"})
    assert taint.config() == {"vault": "y", "rerank": False}  # the user's key stays
    old = {
        "date": "2026-11-30",
        "git_sha": "old",
        "index": "i",
        "metric": "recall@8",
        "variant": "rrf+rerank",
        "value": 0.9,
        "n": 12,
        "baseline_value": 0.9,
    }
    (root / eval_history.FILE).parent.mkdir(exist_ok=True)
    (root / eval_history.FILE).write_text(json.dumps(old) + "\n", "utf-8")
    run = [{**old, "git_sha": "new", "variant": "current"}]
    assert eval_history.read(Vault(root)) == [old]
    assert eval_history.before([old], run) == {}  # a removed variant pairs with nothing
    assert "current" in eval_history.text(run, {})
