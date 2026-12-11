# Contradiction rules (R61 T4): test-split evaluation

Tier R only (`night/nli.py` `clash`, rules `polarity`, `date`, `number`). Fixture:
`tests/fixtures/contra/pairs.jsonl`, 3,094 invented pairs in six forms, written by
`tests/fixtures/contra/gen_pairs.py` from slot lists (no real vault, no real person). The test
split (sha256(id) last hex digit odd) was frozen in the fixture commit; the bar and the dev go
cells were pre-registered in `scripts/bench_contra.py` before any test number was read.
Reproduce: `uv run python scripts/bench_contra.py --split test`.

How to read it: the fixture is templated (about six frames a form), so the rules meet a narrow
language range. A precision of 1.000 says "no false flag on these frames", not "no false flag
on real prose"; the haystack bench is the check on real text. The 3,094 pairs (not about 600)
are what the "40 test pairs per form per rule kind" floor needs with every kind on every form.
Not measured here: own-vs-outside (the pass's eligibility, `tests/test_night_nli.py`), public
NLI sets (no download), Tier M (not built).

## Test split

Split: test, 1563 pairs. Bar: precision >= 0.9, Wilson 95% LB >= 0.8, hard-negative false-flag rate <= 2%.

| rule kind | form | flagged | true | precision | Wilson LB | hard neg flagged | hard neg rate | go/no-go |
|---|---|---|---|---|---|---|---|---|
| rule:polarity | en | 33 | 33 | 1.000 | 0.896 | 0/128 | 0.000 | GO |
| rule:polarity | hi-deva | 41 | 41 | 1.000 | 0.914 | 0/96 | 0.000 | GO |
| rule:polarity | hi-roman | 42 | 42 | 1.000 | 0.916 | 0/109 | 0.000 | GO |
| rule:polarity | ml-mlym | 0 | 0 | 0.000 | 0.000 | 0/109 | 0.000 | no flags |
| rule:polarity | ml-roman | 0 | 0 | 0.000 | 0.000 | 0/106 | 0.000 | no flags |
| rule:polarity | zh | 29 | 29 | 1.000 | 0.883 | 0/131 | 0.000 | GO |
| rule:date | en | 41 | 41 | 1.000 | 0.914 | 0/128 | 0.000 | GO |
| rule:date | hi-deva | 36 | 36 | 1.000 | 0.904 | 0/96 | 0.000 | GO |
| rule:date | hi-roman | 38 | 38 | 1.000 | 0.908 | 0/109 | 0.000 | GO |
| rule:date | ml-mlym | 43 | 43 | 1.000 | 0.918 | 0/109 | 0.000 | GO |
| rule:date | ml-roman | 40 | 40 | 1.000 | 0.912 | 0/106 | 0.000 | GO |
| rule:date | zh | 31 | 31 | 1.000 | 0.890 | 0/131 | 0.000 | GO |
| rule:number | en | 54 | 45 | 0.833 | 0.713 | 9/128 | 0.070 | no-go |
| rule:number | hi-deva | 57 | 49 | 0.860 | 0.747 | 8/96 | 0.083 | no-go |
| rule:number | hi-roman | 52 | 44 | 0.846 | 0.725 | 8/109 | 0.073 | no-go |
| rule:number | ml-mlym | 50 | 44 | 0.880 | 0.762 | 6/109 | 0.055 | no-go |
| rule:number | ml-roman | 61 | 53 | 0.869 | 0.762 | 8/106 | 0.075 | no-go |
| rule:number | zh | 58 | 49 | 0.845 | 0.731 | 9/131 | 0.069 | no-go |

Recall (a SHIP rule flags the pair; no bar), bootstrap 95% CI, 1,000 resamples, seed 0:

| category | form | n | recall | 95% CI |
|---|---|---|---|---|
| antonym | en | 19 | 0.474 | 0.263-0.684 |
| cross_language | hi-deva | 13 | 0.000 | 0.000-0.000 |
| cross_language | hi-roman | 15 | 0.000 | 0.000-0.000 |
| cross_language | ml-mlym | 10 | 0.000 | 0.000-0.000 |
| cross_language | ml-roman | 11 | 0.000 | 0.000-0.000 |
| cross_language | zh | 4 | 0.000 | 0.000-0.000 |
| date | en | 35 | 1.000 | 1.000-1.000 |
| date | hi-deva | 36 | 1.000 | 1.000-1.000 |
| date | hi-roman | 38 | 1.000 | 1.000-1.000 |
| date | ml-mlym | 43 | 1.000 | 1.000-1.000 |
| date | ml-roman | 40 | 1.000 | 1.000-1.000 |
| date | zh | 53 | 0.585 | 0.472-0.717 |
| date_relative | en | 6 | 1.000 | 1.000-1.000 |
| date_relative | zh | 3 | 0.000 | 0.000-0.000 |
| entity_swap | en | 8 | 0.000 | 0.000-0.000 |
| entity_swap | hi-deva | 5 | 0.000 | 0.000-0.000 |
| entity_swap | hi-roman | 4 | 0.000 | 0.000-0.000 |
| entity_swap | ml-mlym | 4 | 0.000 | 0.000-0.000 |
| entity_swap | ml-roman | 5 | 0.000 | 0.000-0.000 |
| entity_swap | zh | 6 | 0.000 | 0.000-0.000 |
| number | en | 45 | 1.000 | 1.000-1.000 |
| number | hi-deva | 49 | 1.000 | 1.000-1.000 |
| number | hi-roman | 44 | 1.000 | 1.000-1.000 |
| number | ml-mlym | 44 | 1.000 | 1.000-1.000 |
| number | ml-roman | 53 | 1.000 | 1.000-1.000 |
| number | zh | 49 | 1.000 | 1.000-1.000 |
| polarity | en | 39 | 0.615 | 0.462-0.769 |
| polarity | hi-deva | 41 | 1.000 | 1.000-1.000 |
| polarity | hi-roman | 42 | 1.000 | 1.000-1.000 |
| polarity | ml-mlym | 35 | 0.000 | 0.000-0.000 |
| polarity | ml-roman | 42 | 0.000 | 0.000-0.000 |
| polarity | zh | 43 | 0.674 | 0.512-0.814 |

## Dev split (the fast gate `tests/test_contra_eval.py`)

Same bar. Go on dev (fixed in `GO_DEV` before the test run): polarity on en, hi-deva, hi-roman,
zh; date on en, hi-deva, hi-roman, ml-mlym, ml-roman. zh date had 10 flags on dev (Wilson
0.722, no-go) and 31 on test (go): the cell is thin either way.

## Recommendation: which cells SHIP keeps

| rule kind | keep on forms | drop on forms | why |
|---|---|---|---|
| rule:polarity | en, hi-deva, hi-roman, zh | ml-mlym, ml-roman | no flag at all on Malayalam (recall 0): it never fires, so nothing to keep |
| rule:date | en, hi-deva, hi-roman, ml-mlym, ml-roman, zh (zh with low confidence) | none | 0 false flags on test and dev, all forms |
| rule:number | none | all six | 5.5-8.3% of hard negatives flagged (limit 2%): every miss is a year beside a count |

`SHIP` is one global set; it has no form axis. Cells above need the per-form gate table T2 plans
(or a script test in `nli.clash`); `rule:number` should leave `SHIP` until its defect is fixed.
A fixed rule must be re-measured on fresh pairs: the test split is spent.

## nli.py defects found (failing examples)

1. `rule:number` flags a year beside a count. "Orlo sold 14 kites in 2025." vs "Orlo sold 29
   kites in 2026." returns `rule:number` (two different years, two different totals: no
   clash). All 48 hard-negative false flags on test (all forms) are `number_year` pairs. Years (a bare 4-digit
   number 1900-2100, "in 2025") are not stripped like `dates._DATE`. Fix: treat them as dates or
   require equal years.
2. English `has`/`have`: "Pelli has 7 kites at home." vs "Pelli doesn't have 7 kites at home."
   returns None (polarity recall .615 on en). The stems of `has` and `have` differ, so the fact
   bags differ. `keeps`/`keep` is fine, so it is the irregular verb.
3. Malayalam polarity never fires (recall 0.000, both scripts). The negation is not an extra
   word: it replaces the verb (ഉണ്ട് "is there" becomes ഇല്ല "is not"; und becomes illa), so
   the bags differ by that word. Suffix negation (ഇഷ്ടമാണ് / ഇഷ്ടമല്ല, vilkkunnu / vilkkunnilla)
   is not read either. The roman forms miss `illa` in `_INDIC_NEG` too.
4. Chinese: a Han run is one "word", so `没有` is removed leaving "有" on the other side:
   "凯拉的店里有10个钟。" vs "凯拉的店里没有10个钟。" returns None (zh polarity recall .674; frames with
   `不` work). zh `date_relative` fails: "凯拉昨天入职，是20名新员工之一。" vs "凯拉在2026-03-22入职，是20名新员工之一。"
   returns None (`昨天` unsupported there, and the ISO date sits inside the same word run).
5. English antonym paraphrase: only part of the pairs fire (recall .474 on test): "raised"/"cut",
   "keeps ... open"/"closed" are not opposed. Recall only, no bar.
6. Entity swap ("lives in Brindle" vs "lives in Karsk") never fires, on any form: by design the
   rules have no such rule; the model tier is the hope. Cross-language pairs never fire (0).
7. Hard-negative note: no false flag from "used to"/"no longer", "about", ranges, other subject,
   other object, reworded lines or one day written two ways on any form.

## Performance (`tests/test_contra_perf.py`, `-m perf -n 0`; synthetic vaults, rules only)

Box loaded. No-change tick = every page already in the ledger; floor = opening the index and the
ledger without any pass; 3 rounds of 3 alternating runs (9 samples; p95 is the 9-sample 95th).
Backlog rows are single runs (one tick of at most 30 s).

| pages | no-change tick median | p95 | floor median | bar |
|---|---|---|---|---|
| 10,000 | 0.372 s | 3.434 s (first, cold run) | 0.170 s | none stated at 10k |
| 50,000 | 2.041 s | 5.238 s | 0.754 s | <= 1 s: MISS |

| pages | backlog tick, real budgets | backlog, rules only, budgets lifted |
|---|---|---|
| 10,000 | 12.4 s, 6 pages | 19 pages in 30.4 s = 1,602 s per 1k pages |
| 50,000 | 30.16 s, 0 pages done | 5 pages in 43.2 s = 8,649 s per 1k pages |

Bars: <= 10 min of backlog at 10k pages (60 ms a page) and <= 60 min at 50k: both missed by
about 25x. A tick stays inside CAP_S at 10k; at 50k it overran it by 0.16 s with no page done.

Cost centres (cProfile):
- No-change tick at 50k (3.5 s profiled): `Index.__init__` -> `index_store.sync` 1.09 s (the
  floor, not the pass); `Ledger.items(PASS)` 0.61 s (all 50k rows fetched as dicts every tick);
  `idx._private`/`_ok`/`seams.business_mode` for 100k calls 0.6 s (the `elig` set built over
  every page); the rest is `_tick` own time 0.43 s (sigs dict, `harvest.quiet`, loops).
  `list(log.iter_events())` and `harvest.quiet` are not the top cost on this vault (few events).
  Fix: skip the whole tick when one compare says nothing changed (e.g. max mtime_ns and page
  count against a ledger meta), before `elig`, `rows` and `sigs` are built.
- Backlog (profile, 10k pages): `nli._search` -> `semantic.recall` -> `_rank` is 21.4 of 23 s,
  0.71 s per statement: `_rank` runs `weigh` over every page (263,079 weigh calls in 30
  searches, 8.8k a call), so one search costs O(pages). `graph.ensure` and the index sync cost
  8-12 s on the first tick. Fix: do not call `semantic.recall` per statement; look the keys up
  in the index or the graph, or use a bounded FTS query without weighing every page.
