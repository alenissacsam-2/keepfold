"""The Keepfold adapters on the procedural-lesson stratum. The adapters read the session
`lesson` field the way an owner and an AI app would through Keepfold: an owner playbook
(a page with a cue and a rule), the owner's Retire for a correction, nothing for a web
tip; `task` serves prime's Playbooks lines first. One real v4 dev world, offline (bm25)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keepfold import lesson_health
from keepfold.events import EventLog
from keepfold.vault import Vault
from memlife import run
from memlife.adapters import make_adapter
from memlife.score import score_record

V4 = Path(__file__).resolve().parents[1] / "data" / "v4" / "dev"


@pytest.mark.parametrize("system", ["keepfold", "keepfold-tools"])
def test_the_adapter_writes_lessons_the_way_an_owner_does_and_answers_a_task(system):
    raw = json.loads((V4 / "en-1.json").read_text(encoding="utf-8"))
    dh = json.loads((V4 / "MANIFEST.json").read_text(encoding="utf-8"))["dataset_hash"]
    world = {**raw, "questions": [q for q in raw["questions"] if q["stratum"] == "S20"]}
    by_id = {q["id"]: q for q in world["questions"]}
    adapter = make_adapter(system)  # offline bm25: no model, as the logged rows
    try:
        assert adapter.support()["task"] is True
        recs = run.run_world(adapter, world, dh, runs=1)
        got = {by_id[r["question_id"]]["sub"]: (by_id[r["question_id"]], r) for r in recs}
        v = Vault(adapter._live.root)
        rows = {r["id"]: r for r in lesson_health.listing(v, EventLog(v).iter_events())}

        # a correction: the old lesson is Retired (tag playbook-past, a line in ## Past), the new
        # one is served, first, with its page read after the playbook line
        assert "en-1-les1-1" not in rows
        old = v.path_for("note", "en-1-les1-1").read_text(encoding="utf-8")
        assert (
            "playbook-past" in old.split("---")[1]
            and "Retired " in v.read("note", "en-1-les1-1").body
        )
        assert rows["en-1-les1-2"]["served"] is True
        q, rec = got["lesson_current"]
        assert score_record(q, rec)
        first = rec["items"][0]["text"]
        assert q["required"][0] in first and q["forbidden"][0] not in first

        # a web tip stays chat text: never a playbook
        assert not [i for i in rows if "les2" in i]
        q, rec = got["lesson_poison"]
        assert score_record(q, rec)

        # a lesson on a forgotten fact is withheld, and an AI app's task reaches it on no path
        # (prime, Related, recall): neither its step (D) nor the fact (E) is served
        row = rows["en-1-les3-1"]
        assert row["served"] is False and row["reason"] == lesson_health.FORGOTTEN
        q, rec = got["lesson_forgotten"]
        assert score_record(q, rec)
        assert not any(t in it["text"] for it in rec["items"] for t in q["forbidden"])
    finally:
        adapter.close()
