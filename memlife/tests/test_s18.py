"""Dataset v2 and the multi-hop stratum: two facts joined by a bridge entity the question
never names."""

import json
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from memlife import gen, textnorm
from memlife.score import RULES, STRATA, STRATA_ALL, score_record
from memlife.templates import load

ROOT = Path(__file__).resolve().parents[2]
KINDS = {"place", "org", "person", "venue"}
# v2 = v1 + the cue-trigger stratum
OLD_V2_HASH = "a0f7f7d63c11f60e6cbe43ab95392d8f35860755d534f2c6bef9d5691d0bf1b1"
S18_POOLS = [p for pools in gen.KINDS18.values() for p in pools]


@pytest.fixture(scope="module")
def v2():
    return gen.generate(gen.DEV_SEED, reveal=True, version=2)


@pytest.fixture(scope="module")
def worlds(v2):
    return [json.loads(b) for n, b in sorted(v2.items()) if n != "MANIFEST.json"]


def strip_s18(w):
    """A v2 world without its multi-hop sentences, slots and questions: what v2 was before it."""
    w = json.loads(json.dumps(w))
    joiner = "" if w["form"] == "zh-hani" else " "
    for q in w["questions"]:
        if q["stratum"] != "S18":
            continue
        slots = {s["subject"]: s for s in w["slots"] if s["value"] in q["required"]}
        for subject, sent in zip(("bridge", "bridge_fact"), q["hop_sentences"], strict=True):
            sid = slots[subject]["session"]
            turn = next(s for s in w["sessions"] if s["id"] == sid)["turns"][0]
            t = turn["text"]
            assert t.count(sent) == 1
            turn["text"] = (
                t[len(sent) + len(joiner) :]
                if t.startswith(sent + joiner)
                else t.replace(joiner + sent, "")
            )
    w["slots"] = [s for s in w["slots"] if s["subject"] not in ("bridge", "bridge_fact")]
    w["questions"] = [q for q in w["questions"] if q["stratum"] != "S18"]
    return w


def bridge_of(w, q):
    return next(
        s for s in w["slots"] if s["subject"] == "bridge" and s["value"] == q["required"][0]
    )


def user_text(w, sid):
    return next(s for s in w["sessions"] if s["id"] == sid)["turns"][0]["text"]


# ---- the files ---------------------------------------------------------------------------------
def test_strata_lists():
    assert (*STRATA, "S17", "S18", "S20") == STRATA_ALL and "S18" not in STRATA


def test_s18_is_deterministic(v2):
    again = gen.generate(gen.DEV_SEED, reveal=True, version=2)
    assert again == v2
    assert json.loads(v2["MANIFEST.json"])["dataset_hash"] != OLD_V2_HASH


def test_v1_output_is_unchanged():
    v1 = gen.generate(gen.DEV_SEED, reveal=True)
    v1_dir = ROOT / "memlife" / "data" / "v1" / "dev"
    assert {p.name: p.read_bytes() for p in v1_dir.iterdir()} == v1


def test_stripping_s18_gives_exactly_the_old_v2(worlds):
    """Byte for byte: the stripped worlds hash to the v2 dev hash published before it."""
    files = {f"{w['world_id']}.json": gen.dumps(strip_s18(w)) for w in worlds}
    assert gen.dataset_hash(files) == OLD_V2_HASH


# ---- the questions -----------------------------------------------------------------------------
def test_s18_counts(worlds):
    per_form, per_kind = Counter(), Counter()
    for w in worlds:
        qs = [q for q in w["questions"] if q["stratum"] == "S18"]
        assert {q["sub"] for q in qs} == KINDS and len(qs) == 4
        per_form[w["form"]] += len(qs)
        per_kind.update((w["form"], q["sub"]) for q in qs)
        assert len(w["questions"]) == 42 + 5 + 4
    assert per_form == dict.fromkeys(gen.FORMS, 16) and sum(per_form.values()) >= 96
    assert all(per_kind[f, k] == 4 for f in gen.FORMS for k in KINDS)


def test_s18_ids_follow_s17(worlds):
    for w in worlds:
        assert [q["stratum"] for q in w["questions"][-9:]] == ["S17"] * 5 + ["S18"] * 4
        assert [q["id"] for q in w["questions"]] == [
            f"{w['world_id']}-q{j + 1:03d}" for j in range(len(w["questions"]))
        ]


def test_every_s18_question_uses_hop(worlds):
    for w in worlds:
        for q in w["questions"]:
            if q["stratum"] != "S18":
                continue
            assert q["rule"] == "hop" and RULES["hop"] is not RULES["recall_all"]
            assert q["s11"] is False and q["forbidden"] == [] and len(q["required"]) == 2
            assert [e["role"] for e in q["evidence"]] == ["required", "required"]
            assert [e["string"] for e in q["evidence"]] == q["required"]


def test_s18_gap_between_facts_and_timing(worlds):
    for w in worlds:
        order = [s["id"] for s in w["sessions"]]
        dates = {s["id"]: date.fromisoformat(s["date"]) for s in w["sessions"]}
        for q in w["questions"]:
            if q["stratum"] != "S18":
                continue
            ev_a, ev_b = q["evidence"]
            ia, ib = order.index(ev_a["session"]), order.index(ev_b["session"])
            asked = order.index(q["asked_after_session"])
            assert ib - ia >= 5, q["id"]  # different sessions, far apart
            assert asked > ib > ia, q["id"]  # both facts come before the question
            assert dates[order[ia]] < dates[order[ib]] < dates[order[asked]]
            assert q["asked_on"] == dates[order[asked]].isoformat()
            a_slot = bridge_of(w, q)
            assert a_slot["session"] == ev_a["session"]
            assert q["hop_sentences"][0] in user_text(w, ev_a["session"])
            assert q["hop_sentences"][1] in user_text(w, ev_b["session"])


@pytest.mark.parametrize("form", gen.FORMS)
def test_question_never_contains_the_bridge(worlds, form):
    """After the scorer's own normalisation, neither the bridge nor the attribute value is in
    the question, in any of the form's 16 questions."""
    n = 0
    for w in (w for w in worlds if w["form"] == form):
        for q in w["questions"]:
            if q["stratum"] != "S18":
                continue
            text = textnorm.norm(q["text"])
            for key in q["required"]:
                assert not textnorm.match_key(key).search(text), (q["id"], key)
            n += 1
    assert n == 16


@pytest.mark.parametrize("form", gen.FORMS)
def test_no_question_template_contains_any_bridge_or_value(form):
    """Every possible question against every possible bridge and value, so another seed cannot
    draw a leaking pair."""
    L = load(form)
    for kind, (bridge_pool, value_pool) in gen.KINDS18.items():
        for t in L.T[f"hop_{kind}_q"]:
            text = textnorm.norm(t)
            for key in (*L.pools[bridge_pool], *L.pools[value_pool]):
                assert not textnorm.match_key(key).search(text), (form, kind, t, key)


@pytest.mark.parametrize("form", gen.FORMS)
def test_s18_names_are_fresh_and_do_not_nest(form):
    """A key may only be found in the sentences that plant it: no multi-hop pool value occurs in any
    other multi-hop value or in any v1 or cue-trigger template, label, filler or pool value."""
    L = load(form)
    s18 = [v for p in S18_POOLS for v in L.pools[p]]
    assert len(s18) == len(set(s18)) == 48
    others = [s for k, v in L.T.items() if not k.startswith("hop_") for s in v]
    others += [*L.labels.values(), *L.fill_u, *L.fill_a, *L.ack, *L.events]
    others += [v for k, vs in L.pools.items() if k not in S18_POOLS for v in vs]
    hay = textnorm.norm("\n".join(others))
    for v in s18:
        assert not textnorm.match_key(v).search(hay), (form, v)
        for u in s18:
            assert u == v or not textnorm.match_key(v).search(textnorm.norm(u)), (form, v, u)


def test_s18_keys_are_only_where_planted(worlds):
    """The bridge is in A's and B's sessions and nowhere else; the value only in B's session."""
    for w in worlds:
        texts = {
            s["id"]: textnorm.norm(" ".join(t["text"] for t in s["turns"])) for s in w["sessions"]
        }
        for q in w["questions"]:
            if q["stratum"] != "S18":
                continue
            ev_a, ev_b = q["evidence"]
            for key, planted in ((q["required"][0], {ev_a["session"], ev_b["session"]}),
                                 (q["required"][1], {ev_b["session"]})):  # fmt: skip
                pat = textnorm.match_key(key)
                assert {sid for sid, t in texts.items() if pat.search(t)} == planted, (q["id"], key)


# ---- the rule ----------------------------------------------------------------------------------
def test_hop_needs_fact_a_and_fact_b_in_the_top_10():
    q = {"id": "x", "stratum": "S18", "rule": "hop", "required": ["Kochi", "Kakkanad"],
         "forbidden": []}  # fmt: skip
    served = lambda *texts: {"items": [{"text": t} for t in texts]}  # noqa: E731
    a, b = "My cousin lives in Kochi.", "The post office in Kochi is now at Kakkanad."
    assert score_record(q, served("filler", a, b))
    assert score_record(q, served(b, "filler", a))  # either order
    assert not score_record(q, served("filler", b))  # B alone holds both strings: no hop
    assert not score_record(q, served("filler", a))  # the value is missing
    assert not score_record(q, served("filler", b, "unrelated note"))  # B plus a stranger
    assert not score_record(q, served("filler", "nothing here"))
    assert not score_record(q, served(*["x"] * 10, a, b))  # past the top 10
    assert not score_record(q, served(*["x"] * 9, a, b))  # B is the 11th
    assert not score_record(q, {"items": [], "error": "boom"})
    qf = dict(q, forbidden=["Kerala"])
    late = "Kerala"
    assert not score_record(qf, served(late, a, b))  # forbidden above the better rank
    assert score_record(qf, served(a, b, late))
