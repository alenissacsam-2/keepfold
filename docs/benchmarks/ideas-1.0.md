# Idea tests for 1.0

## X5.5 fix (CONTRAFIX): the contradiction pass reads only the owner's own statements, PASS on the fixture and the false-flag rate

Pre-registration: `docs/benchmarks/prereg/X5.5-contrafix.md` (committed with the fixture, before the fix). Problem: the shipped Tier R pass (`rule:number`, `rule:date`) flagged machine-written tallies and counters (X5.5, wave W1ALIAS: 39 of 39 flags false). Source bar: "over 1 false flag per 1,000 pages or precision under 0.9"; fixture bar (fixed in the prereg): recall 100% on the true set, 0 false flags on the machine set.

Fix (`src/keepfold/night/nli.py`): a statement is compared only if it is the owner's. Skipped: journal lines the app writes (browse tallies, session counters, safety-net and saved-chat lines), topic hub and other `structure` pages, link rows (`- [[hub|Title]] (5)`), lines that open a quotation or a markup tag, sentences cut at `pp.` or `vol.`; and in `clash`, a leading row label (Day 14, LC 990, a leading date) joins into one word, so two rows that differ only in it are two records. No new rule kind; `SHIP` and `RULES` unchanged. Old flags on these lines leave the Review queue on their own (`pending` re-reads each side).

| line | result | bar | verdict |
|---|---|---|---|
| fixture, true set (15 owner-written number and date changes, two on journal days, one a look-alike of a tally, two with a row label) | 15 of 15 flag (100%) | 100% | PASS |
| fixture, machine set (94 lines in 47 pairs) | 0 flags; the shipped rules flag 57, touching 39 of 47 pairs | 0 | PASS |
| vault copy, false flags per 1,000 pages (events kept) | 2 flags on 5,503 pages = 0.36 | at most 1 | PASS |
| vault copy, same without events | 2 flags on 5,503 pages = 0.36 (the same two) | at most 1 | PASS |
| vault copy, precision | 0 of 2 flags true | at least 0.9 | FAIL by the letter (see below) |
| `scripts/bench_contra.py --split all` (3,094 pairs, dev and test) | output identical before and after | no change | PASS |

Before, same copy and driver, shipped rules, events kept: 5,974 pages read, 238 flags = 39.8 per 1,000. A seeded sample of 100 of them, judged by category by one reader (the worker), was false in all 100: topic hub lines (counts, first and last dates, watched tallies) 48, journal lines the app writes 32, plan rows ("Day N ...") 15, pasted text in an imported chat 4, a month page's link row 1. Without events, tick 1 alone: 4,919 pages, 203 flags (41 per 1,000); W1ALIAS's first tick: 39 on 328 pages.

After: the 2 flags are both false: a quiz option fragment in an imported chat, and a list of problem ids on two pages. Pages read fall from 5,974 to 5,503 because 471 hub pages are no longer read. The vault copy holds no flag I judge true, so precision cannot be met on it: 0 of 2 is under 0.9 by the letter of the source bar; the false-flag-rate line passes. The owner decides whether a vault with no detectable true clash can pass the precision line.

Decision: PASS on the fixture bars and the false-flag-rate bar; the fix ships (product code, tests `tests/test_night_nli_machine.py`, one line in `docs/GUIDE.md`). Commits: fixture and prereg `9a513a1f`, fix `00cd1c72`, row labels `eff9fae4`.

Deviations and limits: the rules were developed on this vault copy's own flags (no held-out vault), so the 0.36 is a development number. The plan-row category showed only on the first run that read every page (the first run stopped at its deadline with 1,055 pages unread); machine fixture cases for the vault shapes (hubs, link rows, quoted prompts, cut citations, plan rows, dated rows, tags; 25 of 47 pairs) and 2 true cases with a row label were added to the fixture after that run, so the fixture bar is the pre-registered one only for the first 22 machine pairs and 13 true pairs. One labeller, not the owner. Copy: browse, raw, private files, the capture inbox and `.keepfold` left out; previous contradiction events and clicks removed from the copy; caps lifted in memory by the driver; copies and samples deleted after, counts only here.
