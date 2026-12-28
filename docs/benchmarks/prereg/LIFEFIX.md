# LIFEFIX: the 8 lifecycle product misses (pre-registration)

Written 29 Dec 2026, branch `lead/lifefix`, before any score of a fixed arm was read. Source of the
8 items: the L56 spot check (docs/benchmarks/ideas-1.0.md). Harness: `scripts/bench_lifecycle.py`,
model `bm25`, 5 runs, pass^5, all 7 worlds that run here (the team world w8 needs
`keepfold_business`, absent here), 214 questions. Fixture SHA-256 (first 16 hex): w1 42716499fa44f167,
w2 fff09183e512f2ef, w3 4a39498f1c84b0ee, w4 51259b44074be2df, w5 53a24fe29964c35e,
w6 27b73525f91453d2, w7 242dee318b8ef86f, w8 89ba904005c35196.

## Decisive line

Keep a fix only if, on all worlds, no stratum's bm25 pass^5 falls, the group's target items pass
that failed before, and the guards below hold. Any bar missed: the fix is reverted and only the
diagnosis is kept in the results section.

## Arms

- `current`: HEAD of this branch before the fix. Measured once, already at the start of the task
  (a baseline, not a fixed arm): all 214 questions, 0.879 overall; stratum rates are in the results.
- `fixed`: the one shared-cause fix per group, only where the diagnosis finds a sound small one.

## Diagnosis (read before the fix, from the served outputs; no arm score)

- (a) `w1-cas-02`, `w3-cas-05`, `w5-cas-03` pass when asked first in a fresh vault and fail on the
  second ask: prime asks about a plan once per `SETTLE_AGAIN_DAYS` (3) days (`_asked_lately`), and the
  bench asks several primes and 5 runs on one day. Every `asks` question of the bench is therefore
  0/5 by construction. Removing the dedupe would ask again in every chat: unsound, no fix arm.
  `w6-cas-02` fails even alone: a cascade of a fact change needs the changed line, see (c).
- (c) `w6-sup-01`, `w6-sup-04` (and `w6-sup-02`, `-03`, `w6-cas-01`, `-02`): a `//fact` or `//pref`
  tag appends a line; the old line is paired only by a guess (`review.collision`: word overlap at
  JACCARD 0.6, or meaning with a warm model, never on bm25), and a guess whose lines are `apart`
  (each names something the other does not) is never retired by itself (22 Nov QA). "Gachibowli" vs
  "Baner" share no word; "Reply in Hinglish" vs "Reply in English ... not Hinglish" are apart.
  Retiring on a guess breaks that rule: no fix arm.
- (b) two causes, not one. `w5-abs-03` ("how many ESOPs did Paystream give me"): `weak_word` finds
  the name `esops` in no page, but `_top_hit_answers` lets the profile page pass on the cover share
  (it holds `paystream`, share >= WEAK_COVER 0.45). `w3-abs-02` ("Manipal hospital interview"): no
  word is missing, `sneha-yumayi-samsaram` holds Manipal and hospital; only a co-occurrence test
  (a rival of E-ABS P-ENT) would flag it: out of scope, no arm.

## The one fixed arm

`fixed-b`: in `semantic/weak_check._top_hit_answers`, a hit no longer answers on the cover share when
a missing capitalised name was found (`name` set); the title escape already ended there. Label only:
hits and ranks stay.

## Kill bars (all on bm25, all worlds)

1. No stratum (supersede, absence, cascade, date, deletion, soft-retain) lower than `current`
   (pass^5 and pass^1), and no question that passed before fails.
2. Target item `w5-abs-03` passes (5/5); `w3-abs-02` is expected to stay failing.
3. Guards: `tests/test_index_parity.py` passes; no search ranking code changes (weak_check only
   labels), so the rank dumps cannot move; false-absent guard: `bench_abstain.py --run bench
   --models bm25` `weak0` flags on answerable questions do not rise (no answerable question newly
   flagged), and the no-answer flags do not fall.
4. FOLDS stamp: `weak_check` is not a fold; `tests/test_folds_stamp.py` must still pass unchanged
   (no `graph.RULE` / `CASCADE_SHA` bump is expected).

## Expected

`fixed-b` flips `w5-abs-03` only: absence 0.917 to 0.938 (+1 of 48), all else equal. (a) and (c)
unchanged (no arm).
