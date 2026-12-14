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
NLI sets (no download). Tier M: see the last section (R61 G, 14 Dec).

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

## Perf (R61 F2, `tests/test_contra_perf.py`, `-m perf -n 0 -p no:randomly`; synthetic vaults, rules only)

Synthetic vaults: 300 person names, 6 lines a page, so a name sits on about 200 pages at 10k and
1,000 at 50k (a real vault has far more names). The box was shared with other agents (CPU near
100% from other processes), so wall times carry noise of about 20%. The test asserts the bars:
no-change tick (median of 9, alternating with a floor that opens the index and the ledger and
runs no pass) <= 1 s; every tick <= CAP_S + 1 s; backlog per 1,000 pages <= 60 s at 10k (10
min in all) and <= 72 s at 50k (60 min in all). The backlog row is one tick of 30 s with the
per-day read and new-flag budgets lifted and `EventLog.append` stubbed (a flag is one fsynced
event, about 0.1 s here, and capped at MAX_NEW a day; this fixture clashes far more than a real
vault); the shared name-key fill (`graph.fill`, once per vault, on a thread in the app) is done
before and reported.

| pages | no-change tick (T4 -> F2) | floor | first tick (stores fingerprint) | backlog s per 1k (T4 -> F2) | bar | longest tick |
|---|---|---|---|---|---|---|
| 10,000 | 0.372 s -> 0.139 s (p95 0.187 s) | 0.109 s | 1.63 s | 1,602 -> 39.3 | 60 | 30.06 s |
| 50,000 | 2.041 s -> 0.809 s (p95 0.853 s) | 0.699 s | 2.96 s | 8,649 -> 67.1 | 72 | 30.04 s |

Last run (with the ids hash in the fingerprint); box CPU at 73-80% from other agents.
Backlog in full (10k): 764 pages a tick, so about 13 ticks = 6.6 min; (50k): 448 pages in a
tick, so about 112 ticks = 56 min of tick time. 50k is 7% under its bar: tight, and it moves
with the box's load (78.7 s per 1k was seen on a loaded run before the strict-first
search). Name-key fill (shared, once): 4.2 s at 10k, 19.5 s at 50k; in the app it runs on a thread and a tick only
fills 64 pages inline.

What changed (before: T4's cost centres):
- No-change tick: one fingerprint of the pages (count, newest mtime, summed sizes and
  mtimes, a hash of the ids: a rename keeps size and mtime but is a page never read), the ledger's rows of the pass, the private pages and `ext`, kept in ledger meta
  `nli_fp` after a tick that left nothing to do. Equal -> return, before the event log, `elig`
  and the ledger rows are read. What is left is the index open (the floor). shortcut: a page
  that stops being a folded duplicate changes none of these and waits for its next edit.
- `elig` is built for the changed pages and their partners only; the ledger rows come back as
  tuples, not dicts.
- `_search`: `semantic.recall` weighed every page (0.71 s a search at 50k) and is replaced by one
  FTS5 BM25 statement (`Index.fts_top`): the statement's 2 rarest non-number words must both be on
  the page, and with fewer than SEARCH_LIMIT such pages the rarest alone decides and the other
  ranks. Document frequencies are kept for the tick. A search costs 2.5 ms at 10k and about 4.5 ms
  at 50k here.
- Per-page bounds: MAX_SEARCHES 8 statements, MAX_PARTNERS 12 pages (neighbours, links, then each
  statement's best hit first), a statement cache of 4,096 pages.
- Deadlines: the dating loop, every statement search and every partner read check `until`; a page
  cut short is not marked done, so the next tick starts it again. T4's 30.16 s and 35 s ticks
  at 50k came from a cold graph fill running inline in the tests (the conftest turns the fill
  thread off); the fill is now done before the timed ticks, and in the app it is a thread.

Candidate quality: flags found over 100 sampled pages of the 10k fixture, partners and rules as
in a tick, every partner statement pair that a rule flags counted once. Old = T4's
`semantic.recall` search with every partner (224 flags with the three rule kinds, 140 with
`rule:polarity` and `rule:date` alone, the kinds F1 ships). New = the shipped `_search`
(strict-first, numbers last) with a cap on partner pages. "of all" = the share of the same
search with no cap. Yield is a count, so box load does not touch it.

| SEARCH_TERMS | MAX_PARTNERS | 3 kinds | of old 224 | of all | polarity+date | of old 140 | of all |
|---|---|---|---|---|---|---|---|
| 2 | 6 | 126 | 56% | 21% | 85 | 61% | 26% |
| 2 | 8 | 156 | 70% | 26% | 105 | 75% | 32% |
| 2 | 10 | 193 | 86% | 33% | 131 | 94% | 40% |
| 2 | **12** (ships) | 215 | 96% | 36% | 146 | 104% | 45% |
| 2 | 20 | 315 | 141% | 53% | 194 | 139% | 59% |
| 2 | 32 | 447 | 200% | 76% | 264 | 189% | 81% |
| 2 | all | 590 | 263% | 100% | 327 | 234% | 100% |
| 3 | 12 | 232 | 104% | 42% | 123 | 88% | 52% |
| 3 | all | 559 | 250% | 100% | 235 | 168% | 100% |

The smallest setting that keeps at least 90% of the old yield on both counts is 2 words and 12
partners (cap 10 loses 14% of the three-kind yield). 3 words at cap 12 gives more
three-kind flags but fewer polarity+date flags (88%), the kinds that ship, so 2 words stays.
The backlog bars (60 s and 72 s per 1,000 pages) are met at this setting, so they stay. A cap of 32
instead cost about 30% of the backlog rate in an earlier run (66 against 47 CPU-s per 1k at
10k, before the strict-first search). In a vault with a rare name per entity the neighbours and
the best hit come first and fit under the cap; the fixture does not measure that. A hit that
needs a word prefix, a stem or the warm embedder is lost (shortcut in `_search`).

## Tier M: the real-model check (R61 G, run 14 Dec 2026)

Result: no form passes the bar for either spec. `nli_model.GATE` stays False on all six forms and
`THRESHOLD` stays 0.9. The optional model tier flags nothing today; Tier R ships alone.

Method. `scripts/bench_contra.py --model a|b --split dev|test` (the pre-registration is in its
docstring, committed before any model number was read). The arm scores every pair that both lines
are checkable and no SHIP rule flags (what the pass sends to the model: 785 dev and 774 test
pairs of 1,531 and 1,563) with `nli_model.Model.score` (both directions, the smaller contradiction
probability). Bar per form, same as the rules: precision >= 0.90, Wilson 95% LB >= 0.80,
hard-negative rate <= 2%, and at least 40 "clash" pairs reaching the model on that form. The
threshold was to be the smallest of {0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.98} at which all dev forms
together meet the bar; none did for either spec, so it stays 0.9. Test split scored once per spec
at 0.9, after the dev run (a first test run crashed in the RAM probe after scoring and before any
number was printed; the probe was fixed and the run repeated, nothing else changed). Models
loaded from the pinned revisions with every sha256 matching (the download sealed), CPU only, 2
threads, in a scratch home on D:.

What reaches the model. The rules already take polarity, date and number clashes, so the model
sees only the pairs rules cannot flag: antonym (en only), entity swap and cross-language
positives (about 10-20 a form) against all hard negatives (96-131 a form, 88% of the pairs).
This is the model's hard ground, by design.

### Spec A, mDeBERTa-v3-base-xnli int8 (`b5113eb38ab63efdd7f280f8c144ea8b13f978ce`), test split, threshold 0.9

| form | reach | clash pairs | flagged | true | precision | Wilson LB | hard neg flagged | hard neg rate | go/no-go |
|---|---|---|---|---|---|---|---|---|---|
| en | 146 | 18 | 1 | 1 | 1.000 | 0.207 | 0/128 | 0.000 | no-go (1 flag, 18 reach, LB far under 0.8) |
| hi-deva | 114 | 18 | 0 | 0 | n/a | n/a | 0/96 | 0.000 | no flags |
| hi-roman | 128 | 19 | 0 | 0 | n/a | n/a | 0/109 | 0.000 | no flags |
| ml-mlym | 123 | 14 | 0 | 0 | n/a | n/a | 0/109 | 0.000 | no flags |
| ml-roman | 122 | 16 | 0 | 0 | n/a | n/a | 0/106 | 0.000 | no flags |
| zh | 141 | 10 | 0 | 0 | n/a | n/a | 0/131 | 0.000 | no flags |

Every form also misses the 40-positive floor (10-19 reach the model). Dev, threshold 0.9: 0 flags
on every form. Dev sweep (pooled over forms; precision is the share of flags that are clashes):

| threshold | flagged | precision | Wilson LB | hard neg rate |
|---|---|---|---|---|
| 0.5 | 88 | 0.170 | 0.106 | 0.107 |
| 0.6 | 68 | 0.162 | 0.093 | 0.084 |
| 0.7 | 40 | 0.175 | 0.087 | 0.048 |
| 0.8 | 10 | 0.100 | 0.018 | 0.013 |
| 0.9 / 0.95 / 0.98 | 0 | n/a | n/a | 0.000 |

Why. A is calibrated cautiously (int8, 3-way head): entity swap ("lives in Brindle" against
"lives in Karsk") scores about 0.16 median (max 0.28 on dev), a different place is "neutral" to an
NLI model. Cross-language positives median 0.26, antonym median 0.38. Meanwhile hard negatives of
the kind "Marnie can carry 12 bags / cannot carry 12 cards" (negation plus another subject or
object) reach 0.6-0.9, the same level as true antonyms. So no threshold separates them: at 0.7 a
flag is a clash 17% of the time. Recall of the model alone on test: antonym en 0.100 (CI
0.000-0.300), cross-language 0.000 on all five forms, entity swap 0.000 on all six forms. Rules
plus model together: recall 790/884 = 0.894 on test (rules alone 789; the model adds 1).

### Spec B, multilingual-MiniLMv2-L6 fp32 (`0a71e92a985b6e1ad1828cf67ce9c459639c1dca`), the business row, test split, threshold 0.9

| form | reach | clash pairs | flagged | true | precision | Wilson LB | hard neg flagged | hard neg rate | go/no-go |
|---|---|---|---|---|---|---|---|---|---|
| en | 146 | 18 | 57 | 12 | 0.211 | 0.125 | 45/128 | 0.352 | no-go |
| hi-deva | 114 | 18 | 25 | 0 | 0.000 | 0.000 | 25/96 | 0.260 | no-go |
| hi-roman | 128 | 19 | 32 | 0 | 0.000 | 0.000 | 32/109 | 0.294 | no-go |
| ml-mlym | 123 | 14 | 35 | 0 | 0.000 | 0.000 | 35/109 | 0.321 | no-go |
| ml-roman | 122 | 16 | 40 | 1 | 0.025 | 0.004 | 39/106 | 0.368 | no-go |
| zh | 141 | 10 | 45 | 0 | 0.000 | 0.000 | 45/131 | 0.344 | no-go |

B flags a quarter to a third of all hard negatives, so its hard-negative rate is 13 to 18 times
the 2% line. Dev sweep, pooled: hard-negative rate 0.537 at 0.5, 0.336 at 0.9, 0.208 at 0.95,
0.040 at 0.98 (30 flags, precision 0.100); no threshold meets any line. B does find en entity
swaps (test recall 8/8) and some en antonyms (0.400, CI 0.100-0.700), and nothing in the other
forms (entity swap hi-deva 0.000 test, cross-language 0.000 on all five forms). Rules plus B:
recall 802/884 = 0.907 on test (A: 0.894; rules alone 789), bought with the false flags above.

### Latency and RAM (CPU, 2 threads, onnxruntime `CPUExecutionProvider`, one process)

Per pair = both directions (2 inferences), 80 test-split pairs (half en), after a 2-pair warm-up.
The box was shared with other agents (CPU load 100% at the end of the run), so read these as upper
bounds; one pass, not 3 alternating rounds.

| spec | cold start (load + 2 pairs) | per pair p50 | p95 | max | batched (16 a call) | peak working set |
|---|---|---|---|---|---|---|
| A (int8, 359 MB) | 8.5 s | 293 ms | 615 ms | 1,781 ms | 2.0 pairs/s | 852 MB |
| B (fp32, 450 MB) | 5.8 s | 33 ms | 62 ms | 288 ms | 10.7 pairs/s | 1,131 MB |

Against the plan (expect about 10-30 pairs/s for the int8 base model): A reaches 2.0 pairs/s here,
below the range; at that rate the 2,000-pair cap takes about 1,000 s (17 minutes) of model time a
night, which does not fit the 30 s tick cap without about 35 ticks. B (10.7 pairs/s) is at the low
end of the range: 2,000 pairs is 3 minutes, over about 6 ticks. Peak RAM is 0.85 GB (A) and 1.13 GB
(B) with the benchmark's own data included; the plan sets no RAM bar. The session loads on the first
gated pair and is dropped at the end of the tick, so a tick that sends pairs pays the cold start
(6-9 s of the 30 s tick).

### form_of and the gate

`nli_model.form_of` (a script test plus two word lists for the roman forms) agrees with the
fixture's form on line a for 80.6% of pairs (1,259 of 1,563 test); the misses were not
broken down by form. As gated (all forms off) no pair reaches the network. Had a form gone,
this 19% disagreement would need a look first (a roman-script line the lists miss is read as
`en`).

### Not run (stated)

- Haystack bar (at most 1 false flag per 1,000 pages): the model arm has no haystack run; with
  no form on, the model adds no flag to a haystack.
- XNLI, IndicXNLI, DNLI, DECODE: not downloaded, licences unchecked.
- Comparator C and the 2B LLM arm: not run.
- 3 alternating rounds for latency: one pass on a loaded box.
- Malayalam in-domain: no Malayalam NLI fine-tune was tried (no new models, by the brief).

### What would change the answer

Not the threshold. The scores for the clash pairs the rules cannot flag (entity swap, cross-language)
sit below the scores of negation-with-another-subject hard negatives, so any cut loses on one side.
A model that separates them, or a candidate filter that removes the negation-with-another-subject
pairs before the model (they are the bulk of A's false flags above 0.7), would be the next step;
neither is in this round.
