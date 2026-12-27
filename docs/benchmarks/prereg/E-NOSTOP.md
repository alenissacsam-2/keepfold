# E-NOSTOP': shared-script stopword lists (pre-registration)

Written 27 Dec 2026, before any score of this experiment was read. Branch `lead/nostopb` (from
origin/main `89eed262`). Spec: `docs/design/v12/SEARCH-SOTA-27DEC.md` section 1, section 2 item 3
and the B-NOSTOP' brief. Step 1 (the overlap measurement, `scripts/nostop_check.py`, section
"E-NOSTOP' step 1" of `docs/benchmarks/search.md`) is on main: it found no bench question that loses
a content word, but Hindi / Bengali content words in the mr/ne/as lists (मलाई, हामी, लाई; মই, তাত,
সি) and three English name traps (`nam-018` oya, `nam-019` mama, `nam-029` mage) that lose their
name to Sinhala's romanised list. Nothing below is tuned to a score.

## Question

Does stopping one language's stopword list from acting on another language's text cost recall,
and does it fix the known drops?

## What changes (all query side; the index does not move)

1. **Sinhala gate (not an arm; shipped if it passes the checks below).** `si` joins
   `query_words.ROMAN_PACKS`: its romanised stopwords and frames ("mama", "oya", "mage") leave a
   query only when the query is engaged in Sinhala (`ROMAN_MIN` = 2 distinct words of its romanised
   vocabulary, or one of 3+ letters / a marker in a query with no English function word, or with a
   Sinhala letter).
2. **Shared-script lists.** Devanagari is shared by Hindi (no pack: its words are the Devanagari
   `QUESTION_WORDS`), `mr` and `ne`; Bengali script by `bn` and `as`. The script stopwords and
   frames of `mr`, `ne`, `bn`, `as` act on every text of their script today.
   `query_words.SHARED_ARM` selects, in one process:
   - **A**: today (every list acts on every text of its script). Baseline of every pair.
   - **B**: a list acts only when its language is in the picker's `languages` (config key Setup
     writes, `app/routes/setup.py` `setup_languages`), and always when the picker was never answered
     (key missing or an empty list: today's behaviour, identical to A, checked id for id).
   - **C** (rival, measure only): B, and a shared-script word of a picked pack is kept only if it is a
     stopword in every picked language of its script (Devanagari: hi, mr, ne, with Hindi's list =
     its `QUESTION_WORDS`; Bengali script: bn, as). Frames follow B.

   A pack's list leaves the query as a whole under B: Nepali's list stays on for a Hindi text when
   Nepali is picked (the unavoidable cost of a shared script, which is what the picker is for).

## Data

`tests/fixtures/bench`, all splits: dev 229 (`questions.jsonl`), held-out (`heldout.jsonl`),
no-answer (`negatives-5dec.jsonl`, scored for Empty only). SHA-256:

| File | SHA-256 |
|---|---|
| docs.jsonl | `9b1b5abc69a4bfb08e88c3077f91440184d863fa9448898bf0e5e2911d69f3ee` |
| questions.jsonl | `52165fc1dcc33151c2071655468537396f060895f8d5ab21661dfe4a6f166dec` |
| heldout.jsonl | `6bfdb3969e472a06128b0f4933659cdab37fff4eb8574649ad388a4dc992eb80` |
| negatives-5dec.jsonl | `dd3d1bbaabb432b7d1ed790614a40ba84e38de2fe815ed6309e9f38f3bdeaa8e` |
| scripts/abstain_power/name_traps.jsonl | `eed3e2e4ed494178c8319e72033d87681015126c2997cdd65ce510cde1ad707c` |

Retrievers: bm25 (always) and Fast = bge-small (`BAAI/bge-small-en-v1.5`) if its cache exists under
`D:\Dev\K-Graph\.bench\models`, read-only, offline (`HF_HUB_OFFLINE=1`), never downloaded. Fusion
mode `weighted` (the product's). Metric nDCG@10 per question (`bench_search.scores`).

## Slices and pickers

The picker is set per slice, in process only (`query_words.picked_languages` patched; no config is
read or written, nothing under `~/.keepfold`). A slice is a bench `lang` (roman and script
questions together, dev + held-out), the picker being that language alone:

| Slice | lang | Picker |
|---|---|---|
| Hindi | `hi` | `["hi"]` (no pack: mr and ne lists off) |
| Marathi | `mr` | `["mr"]` |
| Nepali | `ne` | `["ne"]` |
| Bengali | `bn` | `["bn"]` |
| Assamese | `as` | `["as"]` |

Paired per question against A under the same slice. **Pooled non-target** = every dev + held-out
question whose `lang` is not hi, mr, ne, bn, as (the languages whose lists the arms touch), run
under each of the five pickers and the pairs pooled; plus the `["en"]` picker. These questions
should not move at all under B or C (a control). Informational, not part of the bar: a question of
a shared-script language that the picker leaves out (Marathi questions under the Hindi picker),
which loses its own list by design.

The Sinhala gate is measured against main: the same code at origin/main `89eed262` (a read-only
`git archive` of `src/`, shadowing the package by `PYTHONPATH`) is run on all questions once, and
compared with arm A of the new tree (shared lists as today, Sinhala gated) over all questions
(dev + held-out), plus the `si` slice alone.

H1 name traps (`scripts/abstain_power/name_traps.jsonl`, 30 English queries): the query's name
word must stay in `query_words._words`; the three known traps (`nam-018`, `nam-019`, `nam-029`)
must be fixed by the Sinhala gate and the other 27 must not regress. Run on main's and the new
tree's `_words`, no embedder.

## Statistics

Paired bootstrap, 10,000 draws, seed 0 (`scripts/bench_compare.compare`, over the questions both
sides have). One-sided Holm-Bonferroni per language (family-wise alpha 0.05, the five slices): the
test of each is non-inferiority, H0: paired gain <= -0.005; p = the share of bootstrap draws
whose mean paired gain is <= -0.005; sorted ascending, the i-th of 5 must be < 0.05 / (5 - i + 1)
for every i (a slice with no movement has p = 0 and passes).

## Kill bar (copied from the spec, section 2 item 3, plus the name-trap line)

**Keep B or C** (B preferred when both pass: it is the simpler rule) **if** the Hindi slice's paired
gain point is >= 0 with LB > -0.005, **and** the mr / ne / bn slices pass the per-language rules
of section 1 (point guard: no slice down more than 0.5 nDCG points; the Holm test above; as is
reported with them), **and** the pooled non-target LB >= -0.005. An arm that fails any line is
not shipped as the default (the code stays behind `SHARED_ARM`, default "A").
**Plus:** the 3 name traps must be fixed by the Sinhala gate, and the gate ships only if the pooled
bar (Sinhala gate vs main over all non-`si` questions, LB >= -0.005) holds.

Both bm25 and Fast are checked; B or C must clear the bar on both, and the Hindi line is read on each.

## Expected (estimated, written before any score)

Step 1 found no bench question that loses a content word, so B and C are expected to move no bench
question (gain exactly 0 on every slice, LB = 0, name traps fixed by the Sinhala gate alone). The
gates ship for the known drops, not for a bench gain; if a slice moves, the arm that moved it is read
against the bar above and nothing else.

## Tests (not part of the bar)

Hindi Devanagari keeps मलाई when Nepali is not picked, drops it when Nepali is picked; no picker
answer is today's behaviour; Bengali keeps মই when Assamese is not picked; English keeps "mama"
and "oya" while a romanised Sinhala question still drops them; existing romanised-gate tests stay green.
