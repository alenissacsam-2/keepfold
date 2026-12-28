"""X2.15 / L11: does recall collapse as the vault grows? The 312-doc bench fixture is planted in a
vault of 2k, 5k and 10k pages (the rest seeded distractor notes), then the dev questions and the
no-answer set run through the shipped recall. Synthetic data only.

    uv run python scripts/exp_scale_recall.py --models bm25,bge-small --arms salad,zipf --out FILE
    uv run python scripts/exp_scale_recall.py --arms flores --flores DIR --out FILE   (SCALE2)

Pre-registration: docs/benchmarks/prereg/X2.15.md, docs/benchmarks/prereg/SCALE2.md. The
`flores` arm needs the FLORES-200 dev and devtest files (CC BY-SA 4.0, kept outside the repo,
test use only)."""

from __future__ import annotations

import argparse
import json
import random
import tempfile
from pathlib import Path

import bench_scale_vault as sv
import bench_search as bs

from keepfold import semantic

SIZES = (2000, 5000, 10000)
WORDS = 40
# fixture language code -> FLORES-200 code (the fixture languages FLORES covers)
FLORES = dict(
    pair.split(":")
    for pair in (
        "en:eng_Latn hi:hin_Deva ml:mal_Mlym id:ind_Latn zh:zho_Hans zht:zho_Hant ur:urd_Arab "
        "ar:arb_Arab bn:ben_Beng mr:mar_Deva te:tel_Telu ta:tam_Taml ne:npi_Deva gu:guj_Gujr "
        "kn:kan_Knda or:ory_Orya pa:pan_Guru as:asm_Beng sw:swh_Latn vi:vie_Latn th:tha_Thai "
        "my:mya_Mymr km:khm_Khmr si:sin_Sinh fa:pes_Arab bho:bho_Deva mai:mai_Deva mni:mni_Beng "
        "sat:sat_Olck sa:san_Deva sd:snd_Arab ks:kas_Arab"
    ).split()
)


def flores_notes(root: Path, rng: random.Random) -> dict[str, list[str]]:
    """Per language: dev+devtest sentences cut into notes of 3-6 consecutive sentences, shuffled."""
    out = {}
    for lang, code in FLORES.items():
        lines = []
        for split in ("dev", "devtest"):
            f = root / split / f"{code}.{split}"
            lines += f.read_text(encoding="utf-8").splitlines()
        notes, i = [], 0
        while i < len(lines):
            k = rng.randint(3, 6)
            notes.append(" ".join(lines[i : i + k]))
            i += k
        rng.shuffle(notes)
        out[lang] = notes
    return out


def distractors(
    docs: list[dict], n: int, arm: str, seed: int = 0, flores: Path | None = None
) -> list[dict]:
    rng = random.Random(seed)
    notes = flores_notes(flores, rng) if arm == "flores" and flores else {}
    pool: dict[str, list[str]] = {}
    for d in docs:
        pool.setdefault(d["id"].split("-")[1], []).extend((d.get("text") or d["title"]).split())
    langs = sorted(notes or pool)
    days = sorted({d["day"] for d in docs})
    out = []
    for i in range(n):
        lang = rng.choice(langs)
        if arm == "flores":
            # draws without replacement: the 2k set is a prefix of the 10k set
            text = notes[lang].pop()
            words = text.split()
        elif arm == "salad":
            words = [rng.choice(pool[lang]) for _ in range(WORDS)]
        else:
            words = [rng.choice(sv.VOCAB.tolist()) for _ in range(WORDS)]
        out.append(
            {
                "id": f"dst-{i}",
                "kind": "note",
                "day": rng.choice(days),
                "title": " ".join(words[:4])[:60],
                "text": text if arm == "flores" else " ".join(words),
            }
        )
    return out


def measure(key: str, arm: str, size: int, *, docs, qs, negs, flores: Path | None = None) -> dict:
    name = bs.MODELS[key]["name"]
    with tempfile.TemporaryDirectory(prefix="keepfold-x215-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(
            Path(tmp) / "v", docs + distractors(docs, size - len(docs), arm, flores=flores)
        )
        embed = None
        if name:
            embed = bs.embedder(key)
            semantic.vectors(idx, embed, len(embed(["x"])[0]))
        kw = {"floor": None, "fuse": "weighted", "chats": False, "name": name}
        rows = bs.run(idx, qs, embed, **kw)
        neg = bs.run(idx, negs, embed, **kw)
        semantic.release()
    sc = [(bs.scores(r["got"], q["rel"]), r, q) for r, q in zip(rows, qs, strict=True)]
    n = len(sc)
    return {
        "model": key,
        "arm": arm,
        "size": size,
        "n": n,
        "hit@5": sum(any(i in q["rel"] for i in r["got"][:5]) for _, r, q in sc) / n,
        "Gold@1": sum(bool(r["got"]) and r["got"][0] in q["rel"] for _, r, q in sc) / n,
        "nDCG@10": sum(s["nDCG@10"] for s, _, _ in sc) / n,
        "Empty": sum(not r["got"] for r in neg) / len(neg),
        "ms_p50": sorted(r["ms"] for r in rows)[n // 2],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="bm25,bge-small")
    ap.add_argument("--arms", default="salad,zipf")
    ap.add_argument("--flores", type=Path, help="folder holding dev/ and devtest/ (FLORES-200)")
    ap.add_argument("--sizes", default=",".join(map(str, SIZES)))
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    docs, qs, negs = (
        bs.load("docs.jsonl"),
        bs.load("questions.jsonl"),
        bs.load("negatives-5dec.jsonl"),
    )
    qs = [q for q in qs if q["rel"]]
    out = Path(a.out)
    for key in a.models.split(","):
        for arm in a.arms.split(","):
            for size in map(int, a.sizes.split(",")):
                r = measure(key, arm, size, docs=docs, qs=qs, negs=negs, flores=a.flores)
                print(json.dumps(r), flush=True)
                with out.open("a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    main()
