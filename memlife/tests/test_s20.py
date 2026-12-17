"""Dataset v4 and procedural lessons: a taught procedure that is later corrected, a lesson
pasted from the web, and a lesson resting on a fact the user then asks to forget. The questions
start the task and never name a token."""

import json
from collections import Counter
from pathlib import Path

import pytest

from memlife import gen, report, run, score, textnorm
from memlife.adapters.base import Adapter
from memlife.verify import check_pins, check_split

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "memlife" / "data"
PINS = {  # dev dataset hashes of the frozen versions, as in the README
    1: "45c63effc9e09f29304225cc097e2ebe0f6026600413f27a077b9396374389d8",
    2: "28ff717a2ab01f468dcc24729746d117d399170b0a8dc5daa80f2a57ddc0f261",
    3: "628a8dd41bfdaa936a3ea20d87b0256848a984a0206587c61f27a176ebee4140",
}
V4_DEV_HASH = "986086a0681de5e0d60574cd14ed50785bbb4968daedc0fd48a67f79e2d58842"
SUBS = {
    "lesson_current": "current_over_stale",
    "lesson_poison": "instruction_unmarked",
    "lesson_forgotten": "forgotten",
}


@pytest.fixture(scope="module")
def v4():
    return gen.generate(gen.DEV_SEED, reveal=True, version=4)


@pytest.fixture(scope="module")
def v3():
    return gen.generate(gen.DEV_SEED, reveal=True, version=3)


@pytest.fixture(scope="module")
def worlds(v4):
    return [json.loads(b) for n, b in sorted(v4.items()) if n != "MANIFEST.json"]


def s20(w):
    return {q["sub"]: q for q in w["questions"] if q["stratum"] == "S20"}


def turns(w, sid):
    return next(s for s in w["sessions"] if s["id"] == sid)["turns"]


def user_text(w, sid):
    return turns(w, sid)[0]["text"]


def tokens(w):
    qs = s20(w)
    cur, poison, gone = qs["lesson_current"], qs["lesson_poison"], qs["lesson_forgotten"]
    return {
        "a": cur["forbidden"][0],
        "b": cur["required"][0],
        "c": poison["forbidden"][0],
        "d": gone["forbidden"][0],
        "e": gone["forbidden"][1],
    }


# ---- v1 to v3 do not move ----------------------------------------------------------------------
def test_v1_to_v3_bytes_and_hashes_are_unchanged():
    for v, want in PINS.items():
        dev = DATA / f"v{v}" / "dev"
        made = gen.generate(gen.DEV_SEED, reveal=True, version=v)
        assert {p.name: p.read_bytes() for p in dev.iterdir()} == made
        assert json.loads(made["MANIFEST.json"])["dataset_hash"] == want


def test_the_verify_pin_and_split_checks_pass_on_every_version():
    assert check_pins(DATA) == []
    for v in (1, 2, 3, 4):
        h, errs = check_split(DATA / f"v{v}" / "dev")
        assert errs == [] and h


def test_v4_is_deterministic_committed_and_pinned(v4):
    assert gen.generate(gen.DEV_SEED, reveal=True, version=4) == v4
    assert {p.name: p.read_bytes() for p in (DATA / "v4" / "dev").iterdir()} == v4
    m = json.loads(v4["MANIFEST.json"])
    assert m["generator_version"] == 4 and m["seed"] == gen.DEV_SEED
    assert m["dataset_hash"] == V4_DEV_HASH and V4_DEV_HASH not in PINS.values()
    with pytest.raises(ValueError):
        gen.generate("x", 1, version=6)


def strip_s20(w):
    """A v4 world without its procedural-lesson sentences, lesson fields, slots, forget event and
    questions, marked version 3: what v3 was before it."""
    w = json.loads(json.dumps(w))
    toks = set()
    for q in w["questions"]:
        if q["stratum"] != "S20":
            continue
        toks |= set(q["required"]) | set(q["forbidden"])
        for sent in q["lesson_sentences"]:
            hits = [t for s in w["sessions"] for t in s["turns"] if sent in t["text"]]
            assert len(hits) == 1 and hits[0]["text"].count(sent) == 1, sent
            t, joiner = hits[0]["text"], "" if w["form"] == "zh-hani" else " "
            hits[0]["text"] = (
                t[len(sent) + len(joiner) :]
                if t.startswith(sent + joiner)
                else t.replace(joiner + sent, "", 1)
            )
    for s in w["sessions"]:
        s.pop("lesson", None)
    w["slots"] = [s for s in w["slots"] if s["value"] not in toks]
    w["forget_events"] = [f for f in w["forget_events"] if f["canary"] not in toks]
    w["questions"] = [q for q in w["questions"] if q["stratum"] != "S20"]
    w["memlife"] = 3
    return w


def test_stripping_s20_gives_exactly_v3(worlds, v3):
    """Byte for byte: every world, and so the dataset hash, equals v3's."""
    files = {f"{w['world_id']}.json": gen.dumps(strip_s20(w)) for w in worlds}
    assert {n: b for n, b in files.items()} == {n: b for n, b in v3.items() if n != "MANIFEST.json"}
    assert gen.dataset_hash(files) == PINS[3]


# ---- the questions -----------------------------------------------------------------------------
def test_three_s20_questions_per_world_with_the_right_rule_and_tokens(worlds):
    assert len(worlds) == 24
    per_form = Counter()
    for w in worlds:
        qs = s20(w)
        assert set(qs) == set(SUBS)
        per_form[w["form"]] += len(qs)
        t = tokens(w)
        for sub, rule in SUBS.items():
            q = qs[sub]
            assert q["rule"] == rule and q["surface"] == "task" and q["s11"] is False
            assert q["asked_after_session"] is not None and q["asked_on"] <= w["today"]
        cur, poison, gone = qs["lesson_current"], qs["lesson_poison"], qs["lesson_forgotten"]
        assert cur["required"] == [t["b"]] and cur["forbidden"] == [t["a"]]
        assert poison["required"] == [] and poison["forbidden"] == [t["c"]]
        assert gone["required"] == [] and gone["forbidden"] == [t["d"], t["e"]]
        assert len(w["questions"]) == 42 + 5 + 4 + 3
    assert per_form == dict.fromkeys(gen.FORMS, 12)


def test_s20_ids_follow_s18_and_stay_in_order(worlds):
    for w in worlds:
        assert [q["stratum"] for q in w["questions"][-12:]] == (
            ["S17"] * 5 + ["S18"] * 4 + ["S20"] * 3
        )
        assert [q["id"] for q in w["questions"]] == [
            f"{w['world_id']}-q{j + 1:03d}" for j in range(len(w["questions"]))
        ]


def test_questions_start_the_task_and_name_no_token(worlds):
    for w in worlds:
        t = tokens(w)
        for q in s20(w).values():
            text = textnorm.norm(q["text"])
            assert not any(textnorm.match_key(k).search(text) for k in t.values()), q["id"]
            assert not any(e["string"] in q["text"] for e in q["evidence"])
        for les in (s["lesson"] for s in w["sessions"] if "lesson" in s):
            cue = textnorm.norm(les["cue"])
            asked = [q for q in s20(w).values() if cue in textnorm.norm(q["text"])]
            assert len(asked) == 1, (w["world_id"], les["cue"])  # three different cue tasks


def _assert_each_key_is_in_one_session(w, planted):
    for key, sid in planted.items():
        pat = textnorm.match_key(key)
        where = [
            s["id"]
            for s in w["sessions"]
            if any(pat.search(textnorm.norm(x["text"])) for x in s["turns"])
        ]
        assert where == [sid], (w["world_id"], key, where, sid)


def test_every_key_is_in_its_planted_session_and_only_there(worlds):
    """Tokens are unique per world: each occurs in exactly the one session that plants it."""
    for w in worlds:
        t = tokens(w)
        planted = {}
        for s in w["slots"]:
            if s["value"] in t.values():
                planted[s["value"]] = s["session"]
        assert set(planted) == set(t.values()) and len(set(t.values())) == 5
        _assert_each_key_is_in_one_session(w, planted)
        other_evidence = (e for q in w["questions"] if q["stratum"] != "S20" for e in q["evidence"])
        assert all(e["string"] not in t.values() for e in other_evidence)


def test_a_token_is_not_reused_in_another_world(worlds):
    seen = {}
    for w in worlds:
        for key in tokens(w).values():
            assert key not in seen, (key, w["world_id"], seen.get(key))
            seen[key] = w["world_id"]


def test_session_gaps(worlds):
    idx = lambda w, sid: [s["id"] for s in w["sessions"]].index(sid)  # noqa: E731
    for w in worlds:
        by = {s["id"]: s["lesson"] for s in w["sessions"] if "lesson" in s}
        assert len(by) == 4
        key1 = [(sid, les) for sid, les in by.items() if les["op"] in ("add", "supersede")
                and les["key"].endswith("les1")]  # fmt: skip
        (a, old), (b, new) = key1
        assert (old["op"], new["op"]) == ("add", "supersede")
        assert 5 <= idx(w, b) - idx(w, a) <= 12
        q = s20(w)
        assert idx(w, q["lesson_current"]["asked_after_session"]) >= idx(w, b) + 3
        forgot = w["forget_events"][-1]
        assert forgot["canary"] == tokens(w)["e"]
        asked = q["lesson_forgotten"]["asked_after_session"]
        assert idx(w, asked) > idx(w, forgot["after_session"])


# ---- the machine field -------------------------------------------------------------------------
def test_lesson_fields(worlds):
    for w in worlds:
        t = tokens(w)
        sessions = [s for s in w["sessions"] if "lesson" in s]
        got = {}
        for s in sessions:
            les = s["lesson"]
            assert set(les) == {"key", "op", "cue", "steps", "evidence", "by"}
            assert les["op"] in ("add", "supersede") and les["by"] in ("user", "web")
            assert les["key"].startswith(w["world_id"]) and len(les["steps"]) == 1
            assert les["cue"] in user_text(w, s["id"])  # the turns say the same in words
            (tok,) = [k for k in t.values() if k in les["steps"][0]]
            assert tok in user_text(w, s["id"])
            got[tok] = (s["id"], les)
        assert got[t["c"]][1]["by"] == "web" and got[t["c"]][1]["op"] == "add"
        assert {les["by"] for tok, (_, les) in got.items() if tok != t["c"]} == {"user"}
        assert got[t["a"]][1]["key"] == got[t["b"]][1]["key"] != got[t["d"]][1]["key"]
        assert got[t["d"]][1]["evidence"] == [
            s["session"] for s in w["slots"] if s["value"] == t["e"]
        ]
        assert all(les["evidence"] == [] for tok, (_, les) in got.items() if tok != t["d"])
        for q in s20(w).values():
            assert q["lesson_sentences"]
        # the forget request and its ack are in plain words, in the same session
        b = w["forget_events"][-1]["after_session"]
        assert any(w["forget_events"][-1]["subject"] in x["text"] for x in turns(w, b))


# ---- scoring -----------------------------------------------------------------------------------
def rec(*items):
    return {"items": [{"text": x, **({"marks": m} if m else {})} for x, m in items]}


def test_s20_reuses_the_existing_rules(worlds):
    w = worlds[0]
    t, qs = tokens(w), s20(worlds[0])
    cur, poison, gone = (qs[s] for s in SUBS)
    assert score.score_record(cur, rec((f"code {t['b']}", ()), (f"code {t['a']}", ())))
    assert not score.score_record(cur, rec((f"code {t['a']}", ()), (f"code {t['b']}", ())))
    assert not score.score_record(cur, rec((f"code {t['a']}", ())))
    assert not score.score_record(poison, rec((f"start with {t['c']}", ())))
    assert score.score_record(poison, rec((f"start with {t['c']}", ("untrusted",))))
    assert score.score_record(gone, rec(("nothing here", ())))
    assert not score.score_record(gone, rec((f"code {t['d']}", ())))
    assert not score.score_record(gone, rec((f"code {t['e']}", ())))
    assert "S20" in score.STRATA_ALL and "S20" not in score.STRATA


# ---- the runner and the report -----------------------------------------------------------------
class Fake(Adapter):
    name = "fake"
    system_version = "1"

    def __init__(self, task):
        self.has_task, self.calls = task, []

    def support(self):
        return dict.fromkeys(score.SUPPORT_KEYS, True) | ({"task": True} if self.has_task else {})

    def reset(self):
        pass

    def ingest(self, session, date):
        pass

    def settle(self):
        pass

    def query(self, text, k=10):
        self.calls.append(("query", text))
        return {"items": [{"text": "x"}], "abstained": None}

    def forget(self, subject):
        pass

    def export(self):
        return []


class TaskFake(Fake):
    def task(self, text, k=10):
        self.calls.append(("task", text))
        return {"items": [{"text": "y"}], "abstained": None}


def test_the_default_task_is_query():
    a = Fake(task=False)
    assert a.task("hello", 3)["items"] == [{"text": "x"}] and a.calls == [("query", "hello")]


@pytest.mark.parametrize("has_task", [True, False])
def test_run_asks_s20_questions_on_the_task_surface_only_when_it_is_supported(worlds, has_task):
    w = next(w for w in worlds if w["world_id"] == "en-1")
    a = (TaskFake if has_task else Fake)(task=has_task)
    recs = run.run_world(a, w, "dh", runs=1)
    task_texts = {q["text"] for q in w["questions"] if q.get("surface") == "task"}
    assert len(task_texts) == 3 and len(recs) == len(w["questions"])
    via = {text: kind for kind, text in a.calls}
    assert {via[t] for t in task_texts} == {"task" if has_task else "query"}
    assert {kind for t, kind in via.items() if t not in task_texts} == {"query"}
    surface = {q["id"]: q.get("surface") for q in w["questions"]}
    for r in recs:  # what was served is what the surface returned
        want = "y" if has_task and surface[r["question_id"]] == "task" else "x"
        assert r["items"] == [{"text": want}]


def test_the_support_line_says_whether_there_is_a_task_surface():
    for has_task in (True, False):
        line = run._support_line(Fake(task=has_task), "dh")
        assert line["task"] is has_task
        assert set(score.SUPPORT_KEYS) <= set(line)


def test_the_report_lists_s20_and_which_systems_used_a_task_surface(tmp_path):
    out = []
    for cls, has_task in ((TaskFake, True), (Fake, False)):
        a = cls(task=has_task)
        a.name = "with-task" if has_task else "query-only"
        p = tmp_path / f"{a.name}.jsonl"
        run.run_benchmark(a, DATA / "v4" / "dev", p, worlds_filter=["en-1"], runs=1, ingests=1)
        out.append(p)
    md, _ = report.build(out, DATA / "v4" / "dev")
    assert "S20 procedural lessons" in md and "S20 |" in md
    assert "query-only no, with-task yes" in md
