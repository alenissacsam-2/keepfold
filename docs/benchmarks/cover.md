# Keyword cover by IDF share (S12, 11 Dec 2026)

Question: under the cosine floor, `semantic._rank` admits a keyword hit only if the page matches
`MIN_KW_COVER` (0.5) of the query's terms, counted equally. 32 of 470 answerable LongMemEval-S
questions (6.8%) get no hit from the product path; BM25 has the gold session in its top 10 for 29
of them. Would an IDF-weighted cover, or a BM25 backfill, bring them back without losing the
cheap abstention the floor gives today?

Result: **no variant is adopted; production code is unchanged.** The IDF cover does not help
(held-out R@10 -0.004 at the best t, CI includes 0; it also costs LoCoMo 7.6 points). The backfill
gains 6.3 points of R@10 (CI 3.4 to 9.5) but empties 46 points fewer probes.

## Method (pre-registered in `scripts/bench_cover.py` before any number was read)

- Variants, by monkeypatching `semantic._cover`, `MIN_KW_COVER` and `semantic._rank` inside the
  script: **A** today (count share >= 0.5); **Bxx** the share of the query's IDF weight the page
  matches >= xx/100, idf = log((n+1)/(1+df)) over the terms `_cover` counts, the phonetic arm
  alike, t in {0.4, 0.5, 0.6}; **C** when the hybrid has no hit, the BM25 ranking (recall without
  the embedder) fills the list; **Dxx** B plus C.
- Data: LongMemEval-S (470 answerable, 30 `_abs`, 2,400 probe rows: 40 off-topic or made-up
  personal questions on 60 seeded haystacks, as `bench_abstain.py`) and LoCoMo (10 conversations,
  all categories). Product search surface: `semantic.recall(idx, q, embed, 10, chats=True,
  near=True)`, bge-small (the `fast` preset), no cross-encoder, no LLM. Each haystack is built
  and embedded once; every variant runs on it. Variant A reproduces the S08 rows exactly (83 of 83
  rows checked on the smoke run).
- Split: sha256 of the question id (a probe: of its haystack's question id), last hex digit even
  = dev (231 answerable), odd = held-out (239 answerable, 14 unanswerable, probes on 30
  haystacks). t for B and D is picked on dev only (best answerable R@10, ties by R@1, then the
  higher t). Every number below is held-out unless it says otherwise.
- CIs: 95% percentile bootstrap, 1,000 resamples over questions (probes over their haystacks),
  seed 0; the difference to A is paired.
- Accept rule (the lead's, fixed first): best held-out R@10 among the variants whose probe empty
  rate falls by at most 5 points against A (off and pers each) and whose unanswerable empty count
  falls by at most 3 of 30 (taken on all 30; a bound "of 30" has no held-out half; t was not
  picked on it), then bench_search and memlife not lower than A beyond noise. None passing: no
  production change.
- Not run: gemma. Its folder is in the model cache, but the bench loader for it
  (`bench_search.embedder`) rewrites a tokenizer file inside the cache folder, and the cache is
  read-only here; a read-only loader was out of scope. bge-small only.

## Results

### bge-small: LongMemEval-S, held-out split (odd), 95% bootstrap CIs, 1,000 resamples

Dev picks (answerable R@10 on 231 dev questions): B -> B40, D -> D60.

| variant | R@1 | R@5 | R@10 | zero-hit | unans. empty | probe empty off | probe empty pers |
|---|---|---|---|---|---|---|---|
| A | 0.845 [0.799, 0.888] | 0.921 [0.882, 0.953] | 0.925 [0.888, 0.956] | 0.071 [0.040, 0.106] | 0.214 [0.000, 0.467] | 0.840 [0.818, 0.862] | 0.593 [0.570, 0.619] |
| B40 (dev pick) | 0.849 [0.804, 0.894] | 0.921 [0.883, 0.952] | 0.921 [0.883, 0.952] | 0.075 [0.044, 0.110] | 0.357 [0.111, 0.643] | 0.858 [0.838, 0.879] | 0.742 [0.716, 0.767] |
| B50 | 0.837 [0.789, 0.882] | 0.891 [0.848, 0.929] | 0.891 [0.848, 0.929] | 0.105 [0.068, 0.146] | 0.429 [0.167, 0.700] | 0.962 [0.950, 0.975] | 0.890 [0.869, 0.910] |
| B60 | 0.803 [0.755, 0.853] | 0.849 [0.802, 0.895] | 0.849 [0.802, 0.895] | 0.146 [0.102, 0.191] | 0.500 [0.250, 0.769] | 0.988 [0.981, 0.995] | 0.908 [0.886, 0.930] |
| C | 0.883 [0.839, 0.922] | 0.979 [0.958, 0.996] | 0.987 [0.970, 1.000] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.380 [0.353, 0.406] | 0.127 [0.102, 0.152] |
| D40 | 0.887 [0.846, 0.923] | 0.983 [0.964, 0.996] | 0.987 [0.970, 1.000] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.380 [0.353, 0.406] | 0.127 [0.102, 0.152] |
| D50 | 0.891 [0.850, 0.929] | 0.979 [0.958, 0.996] | 0.987 [0.970, 1.000] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.380 [0.353, 0.406] | 0.127 [0.102, 0.152] |
| D60 (dev pick) | 0.891 [0.850, 0.929] | 0.975 [0.953, 0.992] | 0.983 [0.964, 0.996] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.380 [0.353, 0.406] | 0.127 [0.102, 0.152] |

Held-out: 239 answerable, 14 unanswerable, probes on 30 haystacks.

Paired R@10 difference to A (held-out answerable):

- B40: -0.0042 [-0.0177, 0.0086]
- B50: -0.0335 [-0.0583, -0.0125]
- B60: -0.0753 [-0.1082, -0.0412]
- C: 0.0628 [0.0335, 0.0954]
- D40: 0.0628 [0.0335, 0.0954]
- D50: 0.0628 [0.0335, 0.0954]
- D60: 0.0586 [0.0271, 0.0950]

Accept rule, constraints 1 and 2 (probes held-out; unanswerable on all 30):

| variant | probe off drop (pts) | probe pers drop (pts) | unans. empty (of 30) | held-out R@10 | pass |
|---|---|---|---|---|---|
| A | 0.0 | 0.0 | 6 (A 6) | 0.925 | yes |
| B40 | -1.8 | -14.8 | 8 (A 6) | 0.921 | yes |
| B50 | -12.2 | -29.7 | 11 (A 6) | 0.891 | yes |
| B60 | -14.8 | -31.5 | 13 (A 6) | 0.849 | yes |
| C | 46.0 | 46.7 | 0 (A 6) | 0.987 | no |
| D40 | 46.0 | 46.7 | 0 (A 6) | 0.987 | no |
| D50 | 46.0 | 46.7 | 0 (A 6) | 0.987 | no |
| D60 | 46.0 | 46.7 | 0 (A 6) | 0.983 | no |

Best held-out R@10 among those that pass 1 and 2 (A excluded): B40

Answerable R@10 by question type (all 470, no CI):

| type | n | A | B40 | B50 | B60 | C | D40 | D50 | D60 |
|---|---|---|---|---|---|---|---|---|---|
| knowledge-update | 72 | 1.000 | 0.986 | 0.972 | 0.958 | 1.000 | 1.000 | 1.000 | 1.000 |
| multi-session | 121 | 0.934 | 0.934 | 0.901 | 0.851 | 0.992 | 0.992 | 0.992 | 0.983 |
| single-session-assistant | 56 | 0.946 | 0.946 | 0.946 | 0.946 | 0.964 | 0.964 | 0.964 | 0.964 |
| single-session-preference | 30 | 0.933 | 0.900 | 0.900 | 0.900 | 0.967 | 0.967 | 0.967 | 0.967 |
| single-session-user | 64 | 1.000 | 0.984 | 0.984 | 0.953 | 1.000 | 1.000 | 1.000 | 1.000 |
| temporal-reasoning | 127 | 0.819 | 0.843 | 0.756 | 0.709 | 0.976 | 0.976 | 0.976 | 0.976 |

### bge-small: LoCoMo, held-out (773 questions of categories 1-4 with evidence, 233 adversarial)

| variant | R@10 | R@10 pooled all splits | cat5 empty |
|---|---|---|---|
| A | 0.894 [0.874, 0.913] | 0.891 | 0.000 [0.000, 0.000] |
| B40 | 0.818 [0.792, 0.843] | 0.818 | 0.060 [0.031, 0.090] |
| B50 | 0.773 [0.742, 0.799] | 0.779 | 0.137 [0.094, 0.178] |
| B60 | 0.731 [0.699, 0.761] | 0.738 | 0.223 [0.174, 0.275] |
| C | 0.902 [0.884, 0.919] | 0.899 | 0.000 [0.000, 0.000] |
| D40 | 0.892 [0.871, 0.909] | 0.891 | 0.000 [0.000, 0.000] |
| D50 | 0.892 [0.872, 0.911] | 0.893 | 0.000 [0.000, 0.000] |
| D60 | 0.896 [0.877, 0.914] | 0.896 | 0.000 [0.000, 0.000] |

## Reading

- C and D: R@10 .925 -> .987 (temporal-reasoning .819 -> .976, multi-session .934 -> .992), 29
  questions gained, 0 lost. But the hybrid's empty answer is also its abstention: probes empty
  .840 -> .380 (off) and .593 -> .127 (pers), unanswerable empty 6 -> 0 of 30. Constraint 1 (and
  2) fail, so C and D are out. Adding B does not change that (D = C on empties).
- B: an IDF cover is stricter, not looser. A query word that no page holds has the largest IDF
  (log(n+1)), so a long question's absent common words ("days", "passed") weigh more in the
  denominator than they did, and the cover falls. Over the 470 answerable: zero-hit 32 (A) -> 35
  (B40) -> 51 (B50) -> 66 (B60); B40 gains 4 questions at R@10 and loses 4. Empties on probes rise
  (B passes constraints 1 and 2 only because they bound a fall), which is more abstention and
  less recall: the held-out R@10 is not above A at any t, and LoCoMo R@10 falls .894 -> .818
  (B40).
- The finding's cause (common words the page lacks) is right, but weighing by IDF does not fix it
  while a word in no page counts as the rarest of all. Untested here: giving a word in no page
  weight 0 (the cover of the words some page holds), and gating the backfill (C) by a feature that
  separates the 29 recovered questions from probes (weak_word's gaps, the top BM25 hit's cover).
  Neither was in the pre-registered set, so neither is claimed.
- bench_search and memlife were not run: no variant passed the rule, so there is no chosen variant
  to compare with A.

Raw rows: `.bench/cover/` (git-ignored). Rerun: `uv run python scripts/bench_cover.py run --lme
<longmemeval_s_cleaned.json> --locomo <locomo10.json>`, then `... report`. About 2.4 hours on a
shared CPU, resumable.
