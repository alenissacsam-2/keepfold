# Pre-registration SCALE2: does the L11 collapse survive realistic distractors? (28 Dec 2026)

Committed before any score of the `flores` arm was read. Follow-up to X2.15 (prereg/X2.15.md), which found a
collapse from 2k to 10k pages under 40-word word-salad distractors and none under made-up-syllable distractors.

## Question

Word salad (random draws of the fixture's own words) is a worst case for lexical search. Is the collapse real
with realistic distractors: coherent, multi-sentence natural-language notes that answer nothing in the bench?

## Bars (copied exactly from prereg/X2.15.md; no new bars)

- Decisive line: 10,000 pages versus 2,000 pages, per model (bm25 first, then bge-small).
- COLLAPSE if any of: nDCG@10 down more than 0.03; Empty on the no-answer set down more than 0.15; Gold@1 (top
  hit relevant) down 0.05 or more.
- The looser brief bar (nDCG@10 within 0.05 of 2k) is also reported; the source bar decides.
- Source row X2.15: "recall@1 loses under 0.05 from 343 to 10,000 pages (no action); nDCG@10 down over 0.03 or
  `Empty` on the no-answer set down over 0.15 (re-calibrate the floor)".
- Metrics: hit@5, Gold@1, nDCG@10 (bench_search.scores), Empty (negatives-5dec.jsonl), ms_p50.
- Kill rule: bm25 is decisive. If bm25 collapses, run bge-small at 2k and 10k only (as in X2.15), then trace the
  cause; if bm25 does not collapse, bge-small still runs 2k and 10k (the embedding side could differ).
- If COLLAPSE: trace the cause on 10 losing questions (which distractor outranks the gold and why), propose the
  smallest fix with an expected effect, build nothing. If NOT: write that the salad result is a worst case only.

## Arm `flores` (realistic distractors)

- Source: FLORES-200 (Meta/NLLB; official tarball flores200_dataset.tar.gz from dl.fbaipublicfiles.com, 25,585,843
  bytes, sha256 b8b0b76783024b85797e5cc75064eb83fc5288b41e9654dabc7be6ae944011f6; no published digest, size matches
  the server's Content-Length). Licence CC BY-SA 4.0. Test use only; kept in a folder outside the repo, never
  committed. FLORES is Wikinews, Wikijunior and Wikivoyage text, so it is real, coherent prose.
- Build: per language, dev (997) plus devtest (1,012) sentences, in order, cut into notes of 3 to 6 consecutive
  sentences (uniform draw), notes shuffled. The fixture languages FLORES covers (32 of 39: en hi ml id zh zht ur ar
  bn mr te ta ne gu kn or pa as sw vi th my km si fa bho mai mni sat sa sd ks) are drawn uniformly per note, as in
  the salad arm; fixture languages without FLORES (kok doi brx and the yt/web/hs/mnib groups) get no distractors.
- Seeded (seed 0), sampled without replacement, nested: the 2k distractor set is a prefix of the 10k set, so the
  two sizes differ only by added notes. Day: random fixture day. Title: first 4 words (60 chars max).
- Planted: all fixture docs (tests/fixtures/bench/docs.jsonl sha256 9b1b5abc69a4bfb08e88c3077f914401..., 1,018
  docs), so every relevant page is present at every size; distractors = size - 1,018. Questions:
  questions.jsonl sha256 52165fc1dcc33151..., relevant-page questions only; negatives: negatives-5dec.jsonl sha256
  dd3d1bbaabb432b7....
- Engine as X2.15: bench_search.make_vault + shipped recall (weighted fusion, limit 10, model's own floor, today
  2026-11-29), CPU only, Idle priority, one process, no model download.
- Sizes: 2,000 and 10,000 only (the decisive line).

## Expected

Realistic notes share fewer exact query words with a question than salad built from the question's own
vocabulary, and FLORES topics (news, travel, science) differ from the study-note fixture. Expected: a smaller drop
than salad (about -0.01 to -0.03 nDCG@10), likely under the bar. The likeliest failure: BM25 length
normalisation plus the best-hit scaling in keyword_arm.py lets long multi-sentence notes (about 82 words, twice
the salad length) with common query terms outrank short gold notes. Smallest test: trace 10 losing questions.
