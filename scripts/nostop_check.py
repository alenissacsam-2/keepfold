"""E-NOSTOP' step 1: how much do the ungated shared-script stopword lists cost?

A measurement, no product code. `uv run python scripts/nostop_check.py`

(a) Lists the words of one pack's list that are content words of the language that shares its
script: mr/ne script stopwords vs Hindi, bn vs as, as vs bn, and Sinhala's romanised stopwords
vs English. A word is a function word of the target when it is in that language's own question
and stopword lists; the rest are candidates that a person must judge by meaning.

(b) Runs `query_words._words` (the function search turns a question into terms with) on every
bench question and the abstain_power sets twice: as today, and with the other packs' ungated
lists taken out of the shared tables (an in-process patch; no config is read or written). A
question that keeps a word only in the second run lost that word to the other pack's list.

Hindi is the only language here without a pack, so its own function words are the Devanagari
QUESTION_WORDS; the English ones are STOPWORDS plus QUESTION_WORDS.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from keepfold import langpack
from keepfold.index import STOPWORDS
from keepfold.semantic import query_words as qw

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "tests" / "fixtures" / "bench"
POWER = ROOT / "scripts" / "abstain_power"

# target language -> (packs whose ungated lists act on its text, the part of the list)
PAIRS = {
    "hi": (("mr", "ne"), "script"),
    "bn": (("as",), "script"),
    "as": (("bn",), "script"),
    "en": (("si",), "roman"),
}
norm = qw._norm


def pack_words(code: str, field: str, part: str) -> set[str]:
    return set(langpack.per_pack(field, part).get(code, ()))


def own_function_words(lang: str) -> set[str]:
    """Words the target language itself reads as function words."""
    if lang == "hi":
        return set(qw.QUESTION_WORDS)  # the Devanagari block of QUESTION_WORDS
    if lang == "en":
        return set(STOPWORDS) | set(qw.QUESTION_WORDS)
    # bn <-> as: the language's own pack is its only list
    own = pack_words(lang, "stopwords", "script")
    for f in pack_words(lang, "frames", "script"):
        own.update(qw.WORD_RE.findall(norm(f)))
    return {norm(w) for w in own}


def overlaps() -> dict[str, dict[str, tuple[list[str], list[str]]]]:
    """{target: {pack: (stopwords, frame-only words) that are not the target's function words}}.
    A stopword leaves any query; a frame word leaves only inside its whole frame."""
    out: dict[str, dict[str, tuple[list[str], list[str]]]] = {}
    for lang, (packs, part) in PAIRS.items():
        func = own_function_words(lang)
        out[lang] = {}
        for c in packs:
            stop = {norm(w) for w in pack_words(c, "stopwords", part)}
            frame = {w for f in pack_words(c, "frames", part) for w in qw.WORD_RE.findall(norm(f))}
            out[lang][c] = (sorted(stop - func), sorted(frame - stop - func))
    return out


def _others(excluded: tuple[str, ...], field: str, part: str) -> set[str]:
    """What every ungated pack not in `excluded` lists for `field`, which stays in the tables."""
    return {
        w
        for c, ws in langpack.per_pack(field, part).items()
        if c not in excluded and (part == "script" or c not in qw.ROMAN_PACKS)
        for w in ws
    }


def patched(lang: str):
    """Context: the shared tables with the other packs' lists out, `lang`'s own kept."""
    packs, part = PAIRS[lang]
    gone_stop = {norm(w) for c in packs for w in pack_words(c, "stopwords", part)}
    gone_stop -= {norm(w) for w in _others(packs, "stopwords", part)}
    gone_stop -= set(own_function_words(lang)) | set(qw.QUESTION_WORDS)
    gone_frames = {f for c in packs for f in pack_words(c, "frames", part)}
    gone_frames -= _others(packs, "frames", part)
    return gone_stop, gone_frames


class Sim:
    def __init__(self, lang: str):
        self.lang = lang
        self.stop, self.frames = patched(lang)

    def __enter__(self):
        self.saved = (qw._DROP, qw._FRAMES, qw._FRAME_HEADS, qw._PACK_FRAMES)
        qw._PACK_FRAMES = frozenset(qw._PACK_FRAMES - self.frames)
        qw._DROP = frozenset(qw._DROP - self.stop)
        qw._FRAMES = qw._frame_table(qw._PACK_FRAMES)
        qw._FRAME_HEADS = frozenset(qw._FRAMES)
        qw._tables.cache_clear()
        return self

    def __exit__(self, *_):
        qw._DROP, qw._FRAMES, qw._FRAME_HEADS, qw._PACK_FRAMES = self.saved
        qw._tables.cache_clear()


def rows() -> list[tuple[str, str, str, str]]:
    """(set, id, target language, question) for every question the check reads."""
    out = []

    def add(name, path, lang_of):
        for line in path.read_text("utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if lang := lang_of(r):
                    out.append((name, r["id"], lang, r["q"]))

    for name, f in (
        ("dev", "questions.jsonl"),
        ("held-out", "heldout.jsonl"),
        ("no-answer", "negatives-5dec.jsonl"),
    ):
        add(name, BENCH / f, lambda r: r["lang"] if r["lang"] in PAIRS else None)
    if (POWER / "name_traps.jsonl").exists():
        add("h1-name-traps", POWER / "name_traps.jsonl", lambda r: "en")
    if (POWER / "indic_noans.jsonl").exists():
        form = {"hi-deva": "hi", "bn": "bn"}
        add("h1-indic-noans", POWER / "indic_noans.jsonl", lambda r: form.get(r.get("form")))
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # Devanagari and Bengali on a cp1252 console
    print("== (a) overlap: words of the other pack's list that are not the target's function words")
    for lang, by_pack in overlaps().items():
        for c, (stop, frame) in by_pack.items():
            print(f"{c} -> {lang}: {len(stop)} stopwords, {len(frame)} frame-only words")
            print("   stopwords: " + " ".join(stop))
            print("   frame-only: " + " ".join(frame))
    data = rows()
    tally: dict[tuple[str, str], list[int]] = {}
    print("\n== (b) questions that keep a word only when the other packs' lists are out")
    for lang in PAIRS:
        sim = Sim(lang)
        for name, qid, qlang, q in data:
            if qlang != lang:
                continue
            base = qw._words(q)
            with sim:
                alt = qw._words(q)
            t = tally.setdefault((name, lang), [0, 0])
            t[0] += 1
            lost = [w for w in alt if w not in base]
            if lost:
                t[1] += 1
                src = {
                    w: [
                        c
                        for c in PAIRS[lang][0]
                        if w in {norm(x) for x in pack_words(c, "stopwords", PAIRS[lang][1])}
                    ]
                    or ["frame"]
                    for w in lost
                }
                print(f"[{name}] {qid} ({lang}): lost {lost} to {src}  q={q!r}")
    print("\n== counts: set, language, questions, questions that lose a word")
    for (name, lang), (n, k) in sorted(tally.items()):
        print(f"{name:16} {lang}  {n:4}  {k:3}")


if __name__ == "__main__":
    main()
