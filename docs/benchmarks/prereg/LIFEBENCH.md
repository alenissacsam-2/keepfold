# LIFEBENCH: the lifecycle bench asks every prime on one real-time day (pre-registered)

Written before any score of the changed harness was read. Follows the LIFEFIX table, group (a).

## The artefact

Prime asks about a plan or test once per `SETTLE_AGAIN_DAYS` (3) days. It finds earlier asks in the
X-ray ring by the row's `ts`. The bench moves the server clock to each world's days, but
`xray.record` stamps rows with the real wall clock, so every row reads as "just now" from the
world's clock (the bench's days lie before real today). The first prime that asks about a page
therefore silences that page for every later prime and for runs 2 to 5. Every question that expects
an `asks` line after the first fails by construction (LIFEFIX: 12 of 39 cascade questions, 11 at
0/5 and one at 1/5). This is a bench artefact, not a product bug.

## What changes (scripts/bench_lifecycle.py only)

1. `model()` also patches `keepfold.xray.datetime` so a row's stamp is the world's clock minus
   `SETTLE_AGAIN_DAYS + 1` days. Each prime is then treated as a chat more than the settle window
   after the previous one, which is what the scenario means (separate chats on separate days).
   The server clock, `today`, plan deadlines, every event stamp and the product code do not change.
2. A unit test of the day logic in `tests/test_bench_lifecycle.py`.

No product file changes.

## Expected effect

- Group (a) w1-cas-02, w3-cas-05, w5-cas-03 and the other `asks` questions that read 0/5 or 1/5
  because of the dedupe: move to 5/5, unless a real cause is behind them.
- w6-cas-02 stays failing (LIFEFIX: fails asked alone; its plan rests on an unpaired `//fact`).
- Non-asks questions: no change. The X-ray stamp is read only by `_asked_lately` in the bench
  paths (`recent_reads` is used by the app Home page only).
- Cannot predict a count; expect at most the 12 asks questions to move, w6-cas-02 excepted.

## Rules

- No item that passed before may fail. Any non-asks item that moves is explained or the change is
  reverted.
- Compare per item (passes of 5) against the LIFEFIX run on the same commit base, bm25 and
  bge-small, `--runs 5`. Report every item whose pass count changed.
- A new pass on an `asks` item is not a product gain: it only removes the artefact. The headline
  lifecycle number is reported with and without these items.

## Group (b) w3-abs-02

Not done here (see the commit message and report): needs a co-occurrence check in the product.
