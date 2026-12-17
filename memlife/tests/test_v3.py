"""Dataset v3: v2 with hand-written code-mixed text in hi-roman and ml-roman. Same draws, same
slot values, same question ids; only surface text of the two roman forms differs."""

import json
import re
import string
import unicodedata
from pathlib import Path

import pytest

from memlife import gen, textnorm
from memlife.templates import hi, hi_roman, load, ml, ml_roman

# the v2-world checks that need only `worlds`, run here on the v3 worlds (fixture below)
from memlife.tests.test_gen import (  # noqa: F401
    test_as_of_value_was_valid_then,
    test_events_and_timeline,
    test_every_key_is_in_a_session,
    test_forbidden_are_stale_slots,
    test_forms_and_scripts,
    test_native_numerals_appear,
)
from memlife.tests.test_s17 import (
    KINDS as KINDS17,
)
from memlife.tests.test_s17 import (
    POOLS as POOLS17,
)
from memlife.tests.test_s18 import (  # noqa: F401
    S18_POOLS,
    test_every_s18_question_uses_hop,
    test_question_never_contains_the_bridge,
    test_s18_counts,
    test_s18_gap_between_facts_and_timing,
    test_s18_ids_follow_s17,
    test_s18_keys_are_only_where_planted,
)

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "memlife" / "data"
V3_DEV_HASH = "628a8dd41bfdaa936a3ea20d87b0256848a984a0206587c61f27a176ebee4140"
ROMAN = {"hi-roman": (hi, hi_roman), "ml-roman": (ml, ml_roman)}
TEXT_KEYS = ("T", "LABELS", "FILL_U", "FILL_A", "ACK", "EVENTS")
FMT = string.Formatter()

# Function words a constraint and its question may share (hand-written Roman text).
STOP = set(
    "main mera mere meri mujhe mujhse hai hain hoon se ke ki ka ko mein me pe par tak nahi liye "
    "ek koi ho bhi to ab aur waise ye wo kya "
    "njan ente enikku enne aanu oru ippo vare undu ennu aayi thanne".split()
)


@pytest.fixture(scope="module")
def v2():
    return gen.generate(gen.DEV_SEED, reveal=True, version=2)


@pytest.fixture(scope="module")
def v3():
    return gen.generate(gen.DEV_SEED, reveal=True, version=3)


@pytest.fixture(scope="module")
def files(v3):  # test_gen's tests ask for `files`
    return v3


@pytest.fixture(scope="module")
def worlds(v3):
    return [json.loads(b) for n, b in sorted(v3.items()) if n != "MANIFEST.json"]


# ---- the files ---------------------------------------------------------------------------------
def test_v1_and_v2_bytes_are_frozen():
    for v in (1, 2):
        dev = DATA / f"v{v}" / "dev"
        assert {p.name: p.read_bytes() for p in dev.iterdir()} == gen.generate(
            gen.DEV_SEED, reveal=True, version=v
        )


def test_v3_dev_is_current_deterministic_and_pinned(v3):
    assert {p.name: p.read_bytes() for p in (DATA / "v3" / "dev").iterdir()} == v3
    assert gen.generate(gen.DEV_SEED, reveal=True, version=3) == v3
    m = json.loads(v3["MANIFEST.json"])
    assert m["generator_version"] == 3 and m["seed"] == gen.DEV_SEED
    assert m["dataset_hash"] == V3_DEV_HASH
    with pytest.raises(ValueError):
        gen.generate("x", 1, version=6)


# ---- the templates -----------------------------------------------------------------------------
def holes(s):
    return sorted(f for _, f, _, _ in FMT.parse(s) if f is not None)


@pytest.mark.parametrize("form", ROMAN)
def test_roman_text_has_the_shape_of_the_original(form):
    old, new = ROMAN[form][0].DATA, ROMAN[form][1].DATA
    assert set(new) == set(TEXT_KEYS)
    assert set(new["T"]) == set(old["T"]) and set(new["LABELS"]) == set(old["LABELS"])
    for k, v in old["T"].items():
        assert len(new["T"][k]) == len(v), k  # same length, so the rng makes the same calls
        for i, (a, b) in enumerate(zip(v, new["T"][k], strict=True)):
            assert holes(a) == holes(b), (k, i)
    for k in ("FILL_U", "FILL_A", "ACK", "EVENTS"):
        assert len(new[k]) == len(old[k]), k
    assert old["FILL_N"] <= len(new["FILL_U"]) and old["FILL_N"] <= len(new["FILL_A"])


@pytest.mark.parametrize("form", ROMAN)
def test_lang_uses_the_hand_written_text_only_from_v3(form):
    new = ROMAN[form][1].DATA
    v3 = load(form, 3)
    assert new["T"] == v3.T and v3.labels == new["LABELS"] and v3.fill_u == new["FILL_U"]
    assert new["T"] != load(form).T and load(form, 2).T == load(form).T  # v1 and v2: translit
    for other in (load(form), v3):  # pools, months, weekdays, ranges and fill count unchanged
        assert other.pools == load(form).pools and other.months == load(form).months
        assert other.weekdays == load(form).weekdays and other.fill_n == load(form).fill_n
    for f in gen.FORMS:  # the forms that are not roman load the same text in v3 as in v1
        assert f in ROMAN or load(f, 3).T == load(f).T


@pytest.mark.parametrize("form", ROMAN)
def test_text_is_plain_ascii_without_digits_or_dates(form):
    new = ROMAN[form][1].DATA
    texts = [*(s for v in new["T"].values() for s in v), *new["LABELS"].values(), *new["EVENTS"],
             *new["FILL_U"], *new["FILL_A"], *new["ACK"]]  # fmt: skip
    for s in texts:
        assert s == unicodedata.normalize("NFC", s) and s.isascii(), s
        assert not re.search(r"\d", re.sub(r"\{\w+\}", "", s)), s
    filler = textnorm.norm("\n".join([*new["FILL_U"], *new["FILL_A"], *new["ACK"]]))
    assert not re.search(r"\d", filler)


# ---- v3 against v2 ---------------------------------------------------------------------------
def leaves(x, path=()):
    if isinstance(x, dict):
        for k in sorted(x):
            yield from leaves(x[k], (*path, k))
    elif isinstance(x, list):
        for i, y in enumerate(x):
            yield from leaves(y, (*path, i))
    else:
        yield path, x


def is_text_path(p):
    return (
        (p[0] == "sessions" and p[-1] == "text")
        or (p[0] in ("forget_events", "slots") and p[-1] == "subject")  # an event label
        or (p[0] == "questions" and p[2] in ("text", "constraint_sentence", "hop_sentences"))
        or (p[0] in ("slots", "questions") and p[-1] == "surface")  # a relative date's surface
    )


def _strip_surface(evidence):
    return [{f: v for f, v in x.items() if f != "surface"} for x in evidence]


def _count_changed_text_leaves(name, la, lb):
    """How many leaves differ between v2 and v3; each must sit on a text path."""
    changed = 0
    for (p, x), (_, y) in zip(la, lb, strict=True):
        if x != y:
            assert is_text_path(p), (name, p, x, y)
            changed += 1
    return changed


def _assert_questions_keep_their_keys(a, b):
    """Ids, answers and dates stay; only a relative date's evidence surface sentence may differ."""
    assert [q["id"] for q in a["questions"]] == [q["id"] for q in b["questions"]]
    for qa, qb in zip(a["questions"], b["questions"], strict=True):
        for k in ("required", "forbidden", "asked_on", "asked_after_session"):
            assert qa[k] == qb[k], (qa["id"], k)
        assert _strip_surface(qa["evidence"]) == _strip_surface(qb["evidence"])


def test_v3_equals_v2_except_roman_surface_text(v2, v3):
    assert set(v2) == set(v3)
    changed = 0
    for name in sorted(v2):
        if name == "MANIFEST.json":
            continue
        a, b = json.loads(v2[name]), json.loads(v3[name])
        roman = a["form"] in ROMAN
        assert a["memlife"] == 2 and b["memlife"] == 3
        la, lb = list(leaves({**a, "memlife": 0})), list(leaves({**b, "memlife": 0}))
        assert [p for p, _ in la] == [p for p, _ in lb], name  # same structure and lengths
        if not roman:
            assert la == lb, name  # en, hi-deva, ml-mlym, zh-hani: byte-equal but the version
            continue
        changed += _count_changed_text_leaves(name, la, lb)
        _assert_questions_keep_their_keys(a, b)
    assert changed > 1000


def _assert_changed_surfaces_are_session_sentences(a, b):
    for qa, qb in zip(a["questions"], b["questions"], strict=True):
        for ea, eb in zip(qa["evidence"], qb["evidence"], strict=True):
            if ea["surface"] == eb["surface"]:
                continue
            assert ea["kind"] in ("next_wd", "last_wd", "tomorrow", "yesterday")
            for w, e in ((a, ea), (b, eb)):
                s = next(s for s in w["sessions"] if s["id"] == e["session"])
                assert e["surface"] in s["turns"][0]["text"]


def test_evidence_surfaces_that_differ_are_whole_sentences_in_the_session(v2, v3):
    for name in sorted(v3):
        if name == "MANIFEST.json" or not name.startswith(("hi-roman", "ml-roman")):
            continue
        _assert_changed_surfaces_are_session_sentences(json.loads(v2[name]), json.loads(v3[name]))


# ---- cue-trigger and multi-hop on the hand-written text ------------------------------------
def tokens(text):
    out = set()
    for w in re.split(r"[\s\-]+", textnorm.norm(text)):
        w = "".join(c for c in w if unicodedata.category(c)[0] not in "PS")
        if w and w not in STOP and not w.isdigit():
            out.add(w)
    return out


def test_no_question_shares_a_content_word_with_its_constraint(worlds):
    n = 0
    for w in (w for w in worlds if w["form"] in ROMAN):
        for q in w["questions"]:
            if q["stratum"] != "S17":
                continue
            cue = tokens(q["text"])
            held = tokens(q["constraint_sentence"]) | tokens(q["required"][0])
            assert cue and not cue & held, (q["id"], cue & held)
            n += 1
    assert n == 40


@pytest.mark.parametrize("form", ROMAN)
def test_no_template_pair_shares_a_content_word(form):
    """Every possible question against every possible constraint and value of its kind."""
    L = load(form, 3)
    for kind in KINDS17:
        held = set()
        for t in L.T[f"c_{kind}"]:
            held |= tokens(re.sub(r"\{[vd]\}", " ", t))
        for v in L.pools.get(POOLS17.get(kind, ""), []):
            held |= tokens(v)
        for t in L.T[f"q_{kind}"]:
            cue = tokens(t)
            assert cue and not cue & held, (form, kind, t, cue & held)


@pytest.mark.parametrize("form", ROMAN)
def test_no_question_template_contains_any_bridge_or_value(form):
    L = load(form, 3)
    for kind, (bridge_pool, value_pool) in gen.KINDS18.items():
        for t in L.T[f"hop_{kind}_q"]:
            text = textnorm.norm(t)
            for key in (*L.pools[bridge_pool], *L.pools[value_pool]):
                assert not textnorm.match_key(key).search(text), (form, kind, t, key)


@pytest.mark.parametrize("form", ROMAN)
def test_no_pool_value_hides_in_a_template_label_or_filler(form):
    """A key may only be found where it is planted: no multi-hop value occurs in any v1 or
    cue-trigger text, and no pool word that the questions key on occurs in any filler, label or
    template."""
    L = load(form, 3)
    s18 = [v for p in S18_POOLS for v in L.pools[p]]
    others = [s for k, v in L.T.items() if not k.startswith("hop_") for s in v]
    others += [*L.labels.values(), *L.fill_u, *L.fill_a, *L.ack, *L.events]
    others += [v for k, vs in L.pools.items() if k not in S18_POOLS for v in vs]
    hay = textnorm.norm("\n".join(others))
    for v in s18:
        assert not textnorm.match_key(v).search(hay), (form, v)
    filler = textnorm.norm("\n".join([*L.fill_u, *L.fill_a, *L.ack, *L.events, *L.labels.values()]))
    for pool, vs in L.pools.items():
        for v in vs:
            if pool in ("diets", "allergies", "aids", "snacks", "pets", "words", "shouts"):
                assert not textnorm.match_key(v).search(filler), (form, pool, v)
