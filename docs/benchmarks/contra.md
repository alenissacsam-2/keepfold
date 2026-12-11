# Contradiction rules (R61 T4 test split, R61 F1 fixes and fresh split)

Status after R61 F1 (11 Dec): the test split below is the T4 run, kept as it was read. It is now
development data (the defects were fixed on dev + test); the held-out result is the "Fresh split"
section. `nli.SHIP` = `rule:polarity`, `rule:date`, `rule:number` (go on every form on the fresh
split). The defect list further down is the T4 finding; its status is in "After the F1 fixes".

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

`SHIP` is one global set; it has no form axis. This was the T4 recommendation; R61 F1 fixed the
defects and re-measured on fresh pairs (below): all three kinds ship. The test split is spent.

## After the F1 fixes (dev + test, development data)

Defects D1-D4 fixed in `night/nli.py` (rule half) on these two splits only, one unit test group
each in `tests/test_night_nli.py`. Both splits together (3,094 pairs; per form n = 80 positives
a category): no hard negative is flagged by any kind on any form, and every (kind, form) cell is
go. `GO_DEV` (the fast gate, `tests/test_contra_eval.py`) holds all 18 cells.

| category | form | recall before | recall after |
|---|---|---|---|
| polarity | en | 0.637 | 1.000 |
| polarity | ml-mlym | 0.000 | 1.000 |
| polarity | ml-roman | 0.000 | 1.000 |
| polarity | zh | 0.675 | 1.000 |
| date | zh | 0.512 | 1.000 |
| date_relative | zh | 0.000 | 1.000 |

rule:number flagged 16 hard negatives a form before (all `number_year`), now 0.
Other categories are unchanged (polarity and date on hi forms, date on en/ml, number: 1.000;
antonym, cross_language and entity_swap stay 0 by design, D5). Fixes:
- D1 number: a year (1900-2100 after in/during/since/until/year/fy, or any other beside another
  number) is no count; two lines whose years differ never clash on their counts (it is a change
  of period). Limit: a lone 4-digit number is a count, and "paid 2000 rupees for 3 kindles" reads
  2000 as a year (a missed clash at worst, never a false flag).
- D2 en polarity: has/have, is/are/am, was/were, can/cannot, will/won't and the do-family agree
  under negation (auxiliary classes, not stems); a different auxiliary (is / was not, can /
  won't, has / had) is another claim and never flags.
- D3 ml polarity: ഇല്ല/അല്ല (illa/alla) and the word it answers (ഉണ്ട്, ആണ്, und, aanu) are one
  slot; a negation suffix on the last word (-illa, -alla, ല്ല) is read against the other line's
  tense ending (-nnu, -i, -um, ാണ്, ുണ്ട്).
- D4 zh: 没有 is the negated 有; an ISO date inside a Han run is padded so the date reader sees
  it; 在/于 before the day is not part of what the line says, so 昨天/前天/今天 against an ISO
  date resolve against the page's date.

## Fresh split (held out; R61 F1, final)

Fixture: `tests/fixtures/contra/fresh.jsonl`, 1,578 invented pairs from
`tests/fixtures/contra/gen_fresh.py` (new names, objects, places, sentence frames and word order
from `gen_pairs.py`; six forms; the same categories; extra year-beside-count hard negatives,
three frame shapes). sha256 `be53eca6561c5e3b7e7656cce3c31f779297ad04dca853ea93ae8e553b0dcdc5`,
checked on every load. Pre-registered in `scripts/bench_contra.py` in the commit that added the
file, before any rule change: bar unchanged; a kind ships only if every form where it fires is
go; read once, after the fixes; the result is final and nothing was tuned after it. The rows
were never opened by hand. Reproduce: `uv run python scripts/bench_contra.py --split fresh`.

Split: fresh, 1578 pairs. Bar: precision >= 0.9, Wilson 95% LB >= 0.8, hard-negative false-flag rate <= 2%.

| rule kind | form | flagged | true | precision | Wilson LB | hard neg flagged | hard neg rate | go/no-go |
|---|---|---|---|---|---|---|---|---|
| rule:polarity | en | 36 | 36 | 1.000 | 0.904 | 0/134 | 0.000 | GO |
| rule:polarity | hi-deva | 36 | 36 | 1.000 | 0.904 | 0/124 | 0.000 | GO |
| rule:polarity | hi-roman | 36 | 36 | 1.000 | 0.904 | 0/126 | 0.000 | GO |
| rule:polarity | ml-mlym | 36 | 36 | 1.000 | 0.904 | 0/125 | 0.000 | GO |
| rule:polarity | ml-roman | 36 | 36 | 1.000 | 0.904 | 0/125 | 0.000 | GO |
| rule:polarity | zh | 25 | 25 | 1.000 | 0.867 | 0/136 | 0.000 | GO |
| rule:date | en | 42 | 42 | 1.000 | 0.916 | 0/134 | 0.000 | GO |
| rule:date | hi-deva | 36 | 36 | 1.000 | 0.904 | 0/124 | 0.000 | GO |
| rule:date | hi-roman | 36 | 36 | 1.000 | 0.904 | 0/126 | 0.000 | GO |
| rule:date | ml-mlym | 36 | 36 | 1.000 | 0.904 | 0/125 | 0.000 | GO |
| rule:date | ml-roman | 36 | 36 | 1.000 | 0.904 | 0/125 | 0.000 | GO |
| rule:date | zh | 40 | 40 | 1.000 | 0.912 | 0/136 | 0.000 | GO |
| rule:number | en | 44 | 44 | 1.000 | 0.920 | 0/134 | 0.000 | GO |
| rule:number | hi-deva | 44 | 44 | 1.000 | 0.920 | 0/124 | 0.000 | GO |
| rule:number | hi-roman | 44 | 44 | 1.000 | 0.920 | 0/126 | 0.000 | GO |
| rule:number | ml-mlym | 44 | 44 | 1.000 | 0.920 | 0/125 | 0.000 | GO |
| rule:number | ml-roman | 44 | 44 | 1.000 | 0.920 | 0/125 | 0.000 | GO |
| rule:number | zh | 44 | 44 | 1.000 | 0.920 | 0/136 | 0.000 | GO |

Recall (a SHIP rule flags the pair; no bar), bootstrap 95% CI, 1,000 resamples, seed 0:

| category | form | n | recall | 95% CI |
|---|---|---|---|---|
| antonym | en | 14 | 0.000 | 0.000-0.000 |
| cross_language | hi-deva | 12 | 0.000 | 0.000-0.000 |
| cross_language | hi-roman | 10 | 0.000 | 0.000-0.000 |
| cross_language | ml-mlym | 11 | 0.000 | 0.000-0.000 |
| cross_language | ml-roman | 11 | 0.000 | 0.000-0.000 |
| cross_language | zh | 8 | 0.000 | 0.000-0.000 |
| date | en | 36 | 1.000 | 1.000-1.000 |
| date | hi-deva | 36 | 1.000 | 1.000-1.000 |
| date | hi-roman | 36 | 1.000 | 1.000-1.000 |
| date | ml-mlym | 36 | 1.000 | 1.000-1.000 |
| date | ml-roman | 36 | 1.000 | 1.000-1.000 |
| date | zh | 36 | 1.000 | 1.000-1.000 |
| date_relative | en | 6 | 1.000 | 1.000-1.000 |
| date_relative | zh | 4 | 1.000 | 1.000-1.000 |
| entity_swap | en | 6 | 0.000 | 0.000-0.000 |
| entity_swap | hi-deva | 6 | 0.000 | 0.000-0.000 |
| entity_swap | hi-roman | 6 | 0.000 | 0.000-0.000 |
| entity_swap | ml-mlym | 6 | 0.000 | 0.000-0.000 |
| entity_swap | ml-roman | 6 | 0.000 | 0.000-0.000 |
| entity_swap | zh | 6 | 0.000 | 0.000-0.000 |
| number | en | 44 | 1.000 | 1.000-1.000 |
| number | hi-deva | 44 | 1.000 | 1.000-1.000 |
| number | hi-roman | 44 | 1.000 | 1.000-1.000 |
| number | ml-mlym | 44 | 1.000 | 1.000-1.000 |
| number | ml-roman | 44 | 1.000 | 1.000-1.000 |
| number | zh | 44 | 1.000 | 1.000-1.000 |
| polarity | en | 36 | 1.000 | 1.000-1.000 |
| polarity | hi-deva | 36 | 1.000 | 1.000-1.000 |
| polarity | hi-roman | 36 | 1.000 | 1.000-1.000 |
| polarity | ml-mlym | 36 | 1.000 | 1.000-1.000 |
| polarity | ml-roman | 36 | 1.000 | 1.000-1.000 |
| polarity | zh | 36 | 0.694 | 0.528-0.833 |

Kinds that ship (fire somewhere, go on every form where they fire): rule:polarity, rule:date, rule:number

Reading it: precision 1.000 and 0 false flags on 1,578 pairs (124-136 hard negatives a form, 22 of
them years beside a count). rule:number passes on all six forms and goes back
into `SHIP`. Recall on the fresh frames: polarity 1.000 on five forms and 0.694 on zh (the
affirmative frame "拿着" against "没拿": the aspect particle 着 is a second difference the rules
do not read); date and number 1.000 on every form; date_relative 1.000. As before, antonym,
cross_language and entity_swap are 0 (not rule work: Tier M). The fresh frames are still
templated (three to six shapes a form), so this says "the fixes generalise to new frames", not
"no false flag on real prose".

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
