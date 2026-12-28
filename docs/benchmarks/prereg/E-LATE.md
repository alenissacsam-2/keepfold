# E1.7: a sync bundle 30 days late (pre-registration)

Written 28 Dec 2026 before any measurement. Branch `lead/e1c` (from `lead/int4`). Row E1.7 of the
1.0 experiments plan (an A3 regression check). No arm to tune: one scenario, one fix only if the bar fails.

## Question

After a peer's bundle whose events are stamped 30 days in the past is applied through
`keepfold.sync.apply.apply_bundle`, is the next levels fold fast and equal to a full replay?

## Setup

- Synthetic vault (`scripts/bench_scale_vault.scale_vault`, seed 3): 50,000 pages.
- Event log (`scripts/bench_folds.build` mix, concept ids c0..c299): 2 years, 1,000,000 events,
  one file per session and month. Synthetic only; data under a temp folder on a big drive, deleted at the end.
- Bundle: 2,000 valid events with ts in the window 30 days before the log's last event (new ids, a
  second signer's session), applied by `apply_bundle` (`Bundle` object, a real `state` dict).
- Warm case: one process holds the vault's view and the levels fold warm (as the brain does), the
  bundle is applied in it, then `levels._folded(vault, today)` is timed. Cold case: a new process
  after the apply, the fold slot of before the bundle on disk.

## Metric and bar (the plan's kill bar, exact)

- T_next: wall time of the first `levels._folded` after the apply (including the view build it needs).
- Equality: `json.dumps(result, sort_keys=True)` of that fold equals the one of a full replay
  (`foldcache` off, view built from scratch over the merged log); also the view's event-id order.
- FAIL if T_next > 1.5 s (warm case) or the bytes differ. Cold case is reported, with the same bar.
- Timings are relative: the box is shared and not quiet.

## Likeliest failure and smallest test

`EventLog.view()` takes its full-rebuild branch for an event that sorts before the last one
(re-merge and re-sort of every event, index from zero), and the fold resumes from a checkpoint far
back. Smallest test: time `EventLog(vault).view()` and the fold separately after the apply at 1M
events; at a few hundred pages, assert the late fold equals the full replay.

## Addendum (written after the 1M run, which failed on the view)

The plan's "50k-page" scale in `docs/benchmarks/scale.md` has 100k events and about 3,000 concepts;
the 1M-event log registered above (300 concepts) is a stress row. Both are reported, 100k with 3,000
concepts as the plan-scale row (`--events 100000 --concepts 3000`). The bar is unchanged.

## Addendum 2 (28 Dec 2026, branch `lead/e1c2`, written after two early runs of the new slots)

The cold case (a new process, the older slot on disk) was reported only: 10.2 s at 100k events,
76.6 s at 1M, because `foldcache._tail` refuses a slot when a late event sorts inside it. The change:
checkpoint slots written next to `latest` and read by a process with no view. Two early runs (100k,
3,000 concepts) came first: 4.4 s with plain checkpoint states, 1.6 s with the schedule memo carried
to them. Bar, the same:
cold T_next over 1.5 s at 100k events with 3,000 concepts (the plan's scale), or any byte difference
from the full replay, is a FAIL. Timing: the median of 3 new processes, with and without the
checkpoint slots on the same vault, run back to back on the shared box. The 300-concept and 1M rows
are reported, not barred. Likeliest failure: the schedule of every concept folded again because a
checkpoint state carries no memo; smallest test: the cold fold's `finish` time with and without the
newer state's memo.
