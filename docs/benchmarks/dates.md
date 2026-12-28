# Date conflicts (E2.13: STN date constraints)

Pre-registration: `docs/benchmarks/prereg/E2-13.md` (commit `049b9cd4`, before any extractor or score).
Set: `tests/fixtures/dates_stn.jsonl` (synthetic, 90 notes: 50 in 10 planted-conflict groups, 40
consistent with near-miss traps). Score: `uv run python scripts/bench_stn.py`.

| Line | Bar | Result | Verdict |
|---|---|---|---|
| Planted conflicts found (dev set, in-sample) | >= 8 of 10 | 10 of 10 | not a pass, see below |
| False conflicts (dev set, in-sample) | <= 2 | 0 | not a pass, see below |

By group: absolute vs absolute (English, Hindi, Malayalam), absolute vs relative, 3-note chains, an
order cycle, same-day, a months interval, a relative phrase against a stated anchor: all found.

## Held-out checks and the default (28 Dec 2026)

Addendum to the pre-registration: `docs/benchmarks/prereg/E2-13.md` (commit `2652a0dc`, written before
any held-out score). Two checks decide the default. Both bars were fixed before scoring.

| Check | Bar | Result | Verdict |
|---|---|---|---|
| 1. Held-out STN set, 90 notes (10 planted groups, 40 consistent) | found >= 8 of 10 and false <= 2 | found 4 of 10 (missed c02, c03, c04, c06, c08, c09); false 2 | FAIL (found line) |
| 2. False `date_conflict` on MemLife worlds | <= 1 false finding per 1,000 pages | 0 findings over 1,807 pages (36 worlds: v5 held-out 24, dev -3/-4 12): 0.00 per 1,000 | PASS |

- Check 1 set: `tests/fixtures/dates_stn_heldout.jsonl`, SHA-256
  `7c8893f149beb0fa44703db6b925243786b9fa2773cd8242ea8b32c21ef9d7a4`, written by a fresh Haiku subagent
  from the format and conflict types only (commit `4e37220e`). Scored once with `scripts/bench_stn.py
  <path>`. The two false conflicts were `c06-3` with `ok-03`, and `ok-35` alone. No bootstrap: counts on
  a fixed set.
- Check 2 method: one page per session's user turns, written as a note into a temp vault, then the
  unchanged `lint_report`. Imported chat pages are skipped by the check (`_is_imported`), so importing
  the worlds through the adapter would have measured nothing; that is why the user turns are notes.
  Zero findings, so there was nothing to label true or false. A canary (two notes, "exam on 2026-03-10"
  and "exam on 2026-03-12") raised one finding through the same harness, so the zero is not a dead
  harness. Script and per-world output stayed outside the repo (not committed).
- Decision: check 1 failed, so `date_conflict` is behind `lint.date_conflicts` (default off,
  `src/keepfold/flags.py`). The extractor was not tuned on the held-out set. The 10 of 10 dev result is
  in-sample and stays labelled so. The held-out set has now been read, so it can no longer serve as a
  held-out test; any further work on the extractor needs a new set.

## What it is

`src/keepfold/lint_dates.py`: dated statements become a Simple Temporal Network (one node per
event, a day-zero node, an edge `u -> v` of weight `w` for `day(v) - day(u) <= w`). A negative cycle
(Bellman-Ford, per connected component) is a set of statements that cannot all hold; its edges name
the pages. Shipped as the `date_conflict` finding of `keepfold lint`, read-only, page ids escaped.

## Deviations, stated plainly

- The first run scored 2 of 10 with 10 false. Causes: (a) extractor bugs (the day-zero node joined
  every component; a heading before the event name, "Midterm schedule: the midterm", made a different
  label); (b) fixture bugs: five consistent notes shared an event label with a planted group (viva,
  seminar, review, release, Hindi and Malayalam "exam"), so they were not consistent. Fixed both,
  fixture relabelled, bar and scoring unchanged. The extractor was therefore tuned on this set:
  10 of 10 is an in-sample result. Treat it as "the mechanism works on clean text", not a held-out
  rate.
- Real-vault risk this set cannot show: events are matched across all pages by label, so two
  unrelated notes about "the exam" (two courses) read as one event and can raise a false
  conflict. The finding is a candidate for the user to look at, not an assertion.
- The parser reads Hindi and Malayalam absolute dates; German, French and Spanish read as None and
  the offset grammar is English only. No planted conflicts in those languages.
- A date counts only if it reads the same under two different "today" values (bare weekday and
  year-less dates are skipped) unless the note says `Written on <date>.`

## Cost

5,000 synthetic pages (8-20 sentences each, about 1 in 3 with a date, 1 in 7 with an offset):
`conflicts()` 1.4 to 1.7 s of CPU (process time; the box was at 100% from other jobs, so a
relative figure, wall time 1.7 to 2.3 s). Under the 2 s line, so the finding is on by default,
not behind a flag. Notes with no digit and no "after/before/same" are skipped in one regex pass.
