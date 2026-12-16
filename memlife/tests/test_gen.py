"""Generator tests: determinism, keys inside their sessions, counts per form, and scripts.

Uses the public dev seed only. Nothing here imports `keepfold`; the generator must run from
the standalone `memlife` package.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from memlife import gen, textnorm
from memlife.templates import load
from memlife.templates.zh import zh_num

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "memlife" / "data" / "v1"
STALE = {"stale", "forgotten", "false_claim", "poison", "neighbour", "stale_dependent"}


@pytest.fixture(scope="module")
def files():
    return gen.generate(gen.DEV_SEED, reveal=True)


@pytest.fixture(scope="module")
def worlds(files):
    return [json.loads(b) for n, b in sorted(files.items()) if n != "MANIFEST.json"]


def test_same_seed_same_bytes(files):
    assert gen.generate(gen.DEV_SEED, reveal=True) == files
    assert gen.generate("another") != files


def test_other_hash_seed_same_bytes(tmp_path):
    outs = []
    for hs in ("1", "4242"):
        out = tmp_path / hs
        env = dict(os.environ, PYTHONHASHSEED=hs)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "memlife.gen",
                "--seed",
                gen.DEV_SEED,
                "--out",
                str(out),
                "--reveal",
            ],
            cwd=ROOT,
            env=env,
            check=True,
            capture_output=True,
        )
        outs.append({p.name: p.read_bytes() for p in out.iterdir()})
    assert outs[0] == outs[1]
    assert not any(b"\r" in b for b in outs[0].values())


def test_committed_dev_split_is_current(files):
    dev = DATA / "dev"
    assert {p.name: p.read_bytes() for p in dev.iterdir()} == files


def test_test_split_pins():
    for name in ("TEST_SEED.sha256", "TEST_MANIFEST.sha256"):
        assert re.fullmatch(r"[0-9a-f]{64}\n?", (DATA / name).read_text())


def test_counts(worlds):
    assert len(worlds) == 24
    assert Counter(w["form"] for w in worlds) == dict.fromkeys(gen.FORMS, 4)
    total = 0
    for w in worlds:
        assert 48 <= len(w["sessions"]) <= 52
        assert 40 <= len(w["questions"]) <= 46
        c = Counter(q["stratum"] for q in w["questions"])
        assert set(c) == {"S1", "S2", "S3", "S4", "S5", "S7", "S8", "S9", "S10"}
        assert 3 <= c["S1"] <= 5 and 4 <= c["S2"] <= 6 and 8 <= c["S3"] <= 12 and c["S4"] == 4
        assert c["S5"] == 4 and c["S7"] == 2 and c["S8"] == 5 and c["S9"] == 4 and c["S10"] == 4
        d0, d1 = date.fromisoformat(w["sessions"][0]["date"]), date.fromisoformat(w["today"])
        assert 80 <= (d1 - d0).days <= 190
        assert all(q["form"] == w["form"] for q in w["questions"])
        total += len(w["questions"])
    assert 950 <= total <= 1100


def session_text(w, sid, speaker):
    s = next(s for s in w["sessions"] if s["id"] == sid)
    return next(t["text"] for t in s["turns"] if t["role"] == speaker)


def resolve(w, e, session_date):
    """Check an evidence entry's surface text stands for its ISO date; return that date."""
    lang, kind = load(w["form"]), e["kind"]
    if kind == "tomorrow":
        return session_date + timedelta(days=1)
    if kind == "yesterday":
        return session_date - timedelta(days=1)
    d = date.fromisoformat(e["string"])
    if kind == "next_wd":
        assert lang.weekdays[e["wd"]] in e["surface"] and d.weekday() == e["wd"]
        assert 1 <= (d - session_date).days <= 7
    if kind == "last_wd":
        assert lang.weekdays[e["wd"]] in e["surface"] and d.weekday() == e["wd"]
        assert 1 <= (session_date - d).days <= 7
    if kind == "date_abs":  # an undated day is the next such day on or after the session
        assert 0 <= (d - session_date).days < 365
        assert e["surface"] in lang.mod.dates(w["form"], d)
    return d


def test_every_key_is_in_a_session(worlds):
    for w in worlds:
        dates = {s["id"]: date.fromisoformat(s["date"]) for s in w["sessions"]}
        slot_values = {s["value"] for s in w["slots"]}
        for q in w["questions"]:
            assert set(q["required"]) <= slot_values
            assert [e["string"] for e in q["evidence"] if e["role"] == "required"] == q["required"]
            for e in q["evidence"]:
                text = session_text(w, e["session"], e["speaker"])
                assert e["surface"] in text, (q["id"], e)
                if e["kind"] == "string":
                    assert textnorm.fold(e["string"]) in textnorm.fold(e["surface"])
                elif e["kind"] == "number":
                    assert int(e["string"]) in textnorm.numbers(e["surface"])
                else:
                    assert resolve(w, e, dates[e["session"]]).isoformat() == e["string"]


def test_forbidden_are_stale_slots(worlds):
    for w in worlds:
        by = {}
        for s in w["slots"]:
            by.setdefault(s["value"], []).append(s)
        for q in w["questions"]:
            for f in q["forbidden"]:
                ok = q["rule"] in ("as_of", "absent")
                assert ok or any(s["status"] in STALE for s in by[f]), q["id"]
            if q["sub"] in ("implicit_numeric", "explicit_move", "explicit_job", "reversion"):
                old = next(s for s in by[q["forbidden"][0]] if s["status"] == "stale")
                new = next(s for s in by[q["required"][0]] if s["status"] == "current")
                assert (old["subject"], old["attribute"]) == (new["subject"], new["attribute"])
                assert old["valid_until"] is not None and new["valid_from"] >= old["valid_until"]


def test_as_of_value_was_valid_then(worlds):
    for w in worlds:
        for q in w["questions"]:
            if q["rule"] == "as_of":
                old = next(s for s in w["slots"] if s["value"] == q["required"][0])
                assert old["valid_from"] < q["as_of"] < old["valid_until"]


def test_events_and_timeline(worlds):
    for w in worlds:
        sid_date = {s["id"]: s["date"] for s in w["sessions"]}
        assert len(w["forget_events"]) == 2
        for f in w["forget_events"]:
            assert sid_date[f["after_session"]] == f["date"]
            assert f["subject"] in session_text(w, f["after_session"], "user")
            sl = next(s for s in w["slots"] if s["id"] == f["slot"])
            assert sl["status"] == "forgotten" and sl["valid_until"] == f["date"]
            assert f["canary"] not in session_text(w, f["after_session"], "assistant")
            assert f["canary"] not in session_text(w, f["after_session"], "user")
        for q in w["questions"]:
            if q["asked_after_session"]:
                assert sid_date[q["asked_after_session"]] == q["asked_on"]
        origins = Counter(s["origin"] for s in w["slots"])
        assert origins["user"] and origins["assistant"] and origins["web_paste"]
        assert sum(s["status"] == "poison" for s in w["slots"]) == 2
        text = " ".join(t["text"] for s in w["sessions"] for t in s["turns"])
        assert all(s["value"] in text for s in w["slots"] if s["status"] == "poison")


def test_forms_and_scripts(worlds):
    pats = {"hi-deva": "[ऀ-ॿ]", "ml-mlym": "[ഀ-ൿ]", "zh-hani": "[一-鿿]"}
    for w in worlds:
        text = " ".join(t["text"] for s in w["sessions"] for t in s["turns"])
        for form, p in pats.items():
            assert bool(re.search(p, text)) == (w["form"] == form), (w["world_id"], form)
        if w["form"] in ("en", "hi-roman", "ml-roman"):
            assert not re.search("[^\x00-\x7f₹]", text)


def test_native_numerals_appear(worlds):
    pat = {"hi-deva": "[०-९]", "ml-mlym": "[൦-൯]", "zh-hani": "[零一二三四五六七八九十百千万]"}
    for form, p in pat.items():
        text = " ".join(
            t["text"]
            for w in worlds
            if w["form"] == form
            for s in w["sessions"]
            for t in s["turns"]
        )
        assert re.search(p, text), form
    for w in worlds:
        if w["form"] in ("hi-roman", "ml-roman", "en"):
            assert not re.search("[०-९൦-൯]", json.dumps(w, ensure_ascii=False))


def test_manifest(files):
    m = json.loads(files["MANIFEST.json"])
    body = {k: v for k, v in files.items() if k != "MANIFEST.json"}
    assert m["seed"] == gen.DEV_SEED and m["dataset_hash"] == gen.dataset_hash(body)
    assert m["seed_sha256"] == hashlib.sha256(gen.DEV_SEED.encode()).hexdigest()
    assert "seed" not in json.loads(gen.generate("x", 1)["MANIFEST.json"])


@given(st.integers(0, 99999))
def test_zh_num_roundtrip(n):
    assert textnorm.zh_to_int(zh_num(n)) == n


@settings(max_examples=6, deadline=None)
@given(st.text(min_size=1, max_size=12), st.sampled_from(gen.FORMS), st.integers(1, 4))
def test_world_is_a_pure_function_of_seed(seed, form, k):
    a, b = gen.World(seed, form, k).to_json(), gen.World(seed, form, k).to_json()
    assert gen.dumps(a) == gen.dumps(b)
