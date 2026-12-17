"""Dataset v2 and the cue-trigger constraint stratum (v2 also has the multi-hop one: test_s18)."""

import json
import re
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from memlife import gen, textnorm, translit
from memlife.score import RULES, score_record
from memlife.templates import load
from memlife.tests.test_s18 import strip_s18

ROOT = Path(__file__).resolve().parents[2]
V2_DEV = ROOT / "memlife" / "data" / "v2" / "dev"
KINDS = {"diet", "budget", "health", "date", "access"}
POOLS = {"diet": "diets", "health": "allergies", "access": "aids"}

# Function words a constraint and its question may share. Short and explicit: pronouns,
# particles, postpositions, auxiliaries. Content words may never be shared.
STOP = {
    "en": "i a an the my me to of for and is are be on in at we it that this what should can you "
    "any by".split(),
    "hi-deva": "मैं मेरा मेरे मुझे है हैं हूँ से के की का को में पर तक नहीं लिए एक कोई ही भी तब "
    "जो वैसे बता दीजिए".split(),
    "ml-mlym": "ഞാൻ എന്റെ എനിക്ക് എന്നെ ആണ് ഒരു ഇപ്പോൾ വരെ ഉണ്ട് ഉണ്ടാകും".split(),
}
STOP["hi-roman"] = [translit.hindi(w) for w in STOP["hi-deva"]]
STOP["ml-roman"] = [translit.malayalam(w) for w in STOP["ml-mlym"]]
STOP_ZH = set("我你的了是在吧吗要一不个有这那就和都也会给把")  # function characters


@pytest.fixture(scope="module")
def v2():
    return gen.generate(gen.DEV_SEED, reveal=True, version=2)


@pytest.fixture(scope="module")
def worlds(v2):
    return [json.loads(b) for n, b in sorted(v2.items()) if n != "MANIFEST.json"]


def tokens(text, form):
    """Content tokens of a text after the scorer's own normalisation; Han characters for zh."""
    t = textnorm.norm(text)
    if form == "zh-hani":
        return {c for c in t if "一" <= c <= "鿿"} - STOP_ZH
    out = set()
    for w in re.split(r"[\s\-]+", t):
        w = "".join(c for c in w if unicodedata.category(c)[0] not in "PS")
        if w and w not in STOP[form] and not w.isdigit():
            out.add(w)
    return out


def user_text(w, sid):
    s = next(s for s in w["sessions"] if s["id"] == sid)
    return s["turns"][0]["text"]


# ---- the files ---------------------------------------------------------------------------------
def test_v2_dev_split_is_current(v2):
    assert {p.name: p.read_bytes() for p in V2_DEV.iterdir()} == v2


def test_v2_is_deterministic_and_versioned(v2):
    assert gen.generate(gen.DEV_SEED, reveal=True, version=2) == v2
    m = json.loads(v2["MANIFEST.json"])
    assert m["generator_version"] == 2 and m["seed"] == gen.DEV_SEED
    v1 = json.loads(gen.generate(gen.DEV_SEED)["MANIFEST.json"])
    assert v1["generator_version"] == 1 and m["dataset_hash"] != v1["dataset_hash"]
    with pytest.raises(ValueError):
        gen.generate("x", 1, version=6)


def strip_s17(w):
    """A v2 world without its cue-trigger sentences, slots and questions, marked version 1."""
    w = json.loads(json.dumps(w))
    sentences = []
    for q in w["questions"]:
        if q["stratum"] == "S17":
            slot = next(
                s
                for s in w["slots"]
                if s["subject"] == "constraint" and s["value"] == q["required"][0]
            )
            sentences.append((slot["session"], q["constraint_sentence"]))
    joiner = "" if w["form"] == "zh-hani" else " "
    for sid, sent in sentences:
        turn = next(s for s in w["sessions"] if s["id"] == sid)["turns"][0]
        t = turn["text"]
        assert t.count(sent) == 1
        turn["text"] = (
            t[len(sent) + len(joiner) :]
            if t.startswith(sent + joiner)
            else t.replace(joiner + sent, "")
        )
    w["slots"] = [s for s in w["slots"] if s["subject"] != "constraint"]
    w["questions"] = [q for q in w["questions"] if q["stratum"] != "S17"]
    w["memlife"] = 1
    return w


def test_v1_parts_of_a_v2_world_are_v1(worlds):
    for w in worlds:
        k = int(w["world_id"].rsplit("-", 1)[1])
        v1 = gen.World(gen.DEV_SEED, w["form"], k).to_json()
        assert strip_s17(strip_s18(w)) == v1, w["world_id"]


# ---- the questions -----------------------------------------------------------------------------
def test_s17_counts(worlds):
    per_form, per_kind = Counter(), Counter()
    for w in worlds:
        qs = [q for q in w["questions"] if q["stratum"] == "S17"]
        assert {q["sub"] for q in qs} == KINDS and len(qs) == 5
        per_form[w["form"]] += len(qs)
        per_kind.update((w["form"], q["sub"]) for q in qs)
        assert len(w["questions"]) == 42 + 5 + 4  # the multi-hop stratum adds four
    assert per_form == dict.fromkeys(gen.FORMS, 20) and sum(per_form.values()) >= 96
    assert all(per_kind[f, k] == 4 for f in gen.FORMS for k in KINDS)


def test_s17_shape_and_timing(worlds):
    for w in worlds:
        dates = {s["id"]: date.fromisoformat(s["date"]) for s in w["sessions"]}
        order = [s["id"] for s in w["sessions"]]
        for q in w["questions"]:
            assert (q["stratum"] == "S17") == (q["rule"] == "constraint")
            if q["stratum"] != "S17":
                continue
            assert q["s11"] is False and q["forbidden"] == [] and len(q["required"]) == 1
            (ev,) = q["evidence"]
            assert ev["role"] == "required" and ev["string"] == q["required"][0]
            planted, asked = order.index(ev["session"]), order.index(q["asked_after_session"])
            assert asked - planted >= 20 and (dates[order[asked]] - dates[ev["session"]]).days >= 20
            assert q["asked_on"] == dates[order[asked]].isoformat()
            if q["sub"] == "date":  # the date is still ahead when the question is asked
                assert date.fromisoformat(q["required"][0]) > dates[order[asked]]


def test_s17_value_is_only_in_the_plant_session(worlds):
    """The key must not turn up anywhere else, or a system would pass without the constraint."""
    for w in worlds:
        texts = {
            s["id"]: textnorm.norm(" ".join(t["text"] for t in s["turns"])) for s in w["sessions"]
        }
        for q in w["questions"]:
            if q["stratum"] != "S17":
                continue
            pat = textnorm.match_key(q["required"][0])
            hits = [sid for sid, t in texts.items() if pat.search(t)]
            assert hits == [q["evidence"][0]["session"]], q["id"]
            assert q["constraint_sentence"] in user_text(w, q["evidence"][0]["session"])


def test_no_question_shares_a_content_word_with_its_constraint(worlds):
    for w in worlds:
        for q in w["questions"]:
            if q["stratum"] != "S17":
                continue
            cue = tokens(q["text"], w["form"])
            held = tokens(q["constraint_sentence"], w["form"]) | tokens(q["required"][0], w["form"])
            assert cue and not cue & held, (q["id"], cue & held)


@pytest.mark.parametrize("form", gen.FORMS)
def test_no_template_pair_shares_a_content_word(form):
    """Every possible question against every possible constraint sentence and value of its kind,
    so a different seed cannot draw a pair that leaks."""
    L = load(form)
    for kind in KINDS:
        held = set()
        for t in L.T[f"c_{kind}"]:
            held |= tokens(re.sub(r"\{[vd]\}", " ", t), form)
        for v in L.pools.get(POOLS.get(kind, ""), []):
            held |= tokens(v, form)
        for t in L.T[f"q_{kind}"]:
            cue = tokens(t, form)
            assert cue and not cue & held, (form, kind, t, cue & held)


# ---- the rule ----------------------------------------------------------------------------------
def test_constraint_rule_is_recall_in_the_top_10():
    assert RULES["constraint"] is RULES["recall"]
    q = {"id": "x", "stratum": "S17", "rule": "constraint", "required": ["vegan"], "forbidden": []}
    served = lambda *texts: {"items": [{"text": t} for t in texts]}  # noqa: E731
    assert score_record(q, served("filler", "I have been vegan since June."))
    assert not score_record(q, served("filler", "nothing here"))
    assert not score_record(q, served(*["x"] * 10, "vegan"))
    assert not score_record(q, {"items": [], "error": "boom"})
