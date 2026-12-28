# Date conflicts (E2.13: STN date constraints)

Pre-registration: `docs/benchmarks/prereg/E2-13.md` (commit `049b9cd4`, before any extractor or score).
Set: `tests/fixtures/dates_stn.jsonl` (synthetic, 90 notes: 50 in 10 planted-conflict groups, 40
consistent with near-miss traps). Score: `uv run python scripts/bench_stn.py`.

| Line | Bar | Result | Verdict |
|---|---|---|---|
| Planted conflicts found | >= 8 of 10 | 10 of 10 | PASS |
| False conflicts | <= 2 | 0 | PASS |

By group: absolute vs absolute (English, Hindi, Malayalam), absolute vs relative, 3-note chains, an
order cycle, same-day, a months interval, a relative phrase against a stated anchor: all found.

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
