# Idea tests for 1.0

## L05: wrong-twin negation traps, cross-person traps, the Malayalam "illa" stopword

Verdict: INFO for the sets, **illa decision: stopping "illa" loses 2 of 16 Malayalam negation
queries (pre-registered bar met), but no product change**: the shipped bench has no Malayalam
question with a negator, so the 0-move non-inferiority below proves nothing about harm. Pre-
registration `docs/benchmarks/prereg/L05.md`; fixtures `tests/fixtures/bench/traps/`; script
`scripts/bench_traps.py` (bm25 and Fast `bge-small`, about 20 s per run, Idle, no slot).

Sets (hand-written, machine-written Hindi and Malayalam, not native-checked): negation, 24
pairs (12 en, 4 hi, 8 ml: two notes with the same title, one saying X and one saying not-X; two
queries per pair, each carrying its own twin's cue words); cross-person, 12 queries (8 "present":
the user's page plus two other people's; 4 "absent": only the other people's pages).
Deviation: the first run used doc ids ending `-pos`/`-neg`, which let the id tie-break favour
the negated twin; the ids were made neutral (`-a`/`-b`, polarity alternating by pair) before the
numbers below, which are from the second run. The first run's scores are not reported.

| set | bm25 | bge-small | bar |
|---|---|---|---|
| negation, en: twin-correct | 23/24 | 23/24 | >= 22/24 PASS |
| negation, hi | 8/8 | 8/8 | (reported) |
| negation, ml | 12/16 | 12/16 | (reported; 0.75) |
| cross-person present: right person @1 | 8/8 | 8/8 | >= 0.90 PASS |
| cross-person absent: other person's page @1 | 4/4 | 4/4 | informational |

en misses: bm25 `en12` (negated query, "bus pass ... college shuttle"), bge-small `en11` (the
positive query "do I study at night" ranks the "never study at night" twin first).

Illa arms, Malayalam twin-correct of 16 (positive queries, negated queries):

| arm | bm25 | bge-small |
|---|---|---|
| shipped (ഇല്ല dropped from the keyword query) | 12 (6, 6) | 12 (6, 6) |
| illa-kept | 14 (6, 8) | 14 (6, 8) |
| illa and ഉണ്ട് kept | 16 (8, 8) | 16 (8, 8) |

Reading. Keeping "illa" fixes the 2 negated queries whose only cue is "illa" (`ml01`, `ml03`):
+0.125 on both models, no model worse, which is the pre-registered line for "stopping illa loses
accuracy". The 2 positive-query failures (`ml02`, `ml04`) are the mirror: "unda" (has/is) is in
the same list and dropped, so the pair is a tie. Both of "illa" and "unda" kept gives 16/16.
Shipped bench with illa kept (`--illa-ni`, 687 questions, 217 held-out, 170 no-answer, ml slice
33 + 8 + 8): every score identical, 0 questions better or worse, on both models. That is a clean
non-inferiority and also shows why it is weak evidence: no shipped-bench Malayalam question
contains "illa", so the change is invisible there.

Cross-person. Search alone never returns nothing: for the 4 absent questions another person's
page is rank 1 every time (the fireweed failure, reproduced). The answer to "whose fact is it"
is the weak label / abstain path, not recall; this bench scores recall only, so a separate
run of the weak label on these 4 is still open (the trap set is ready for it).

Product change: none. A one-line candidate exists (drop ഇല്ല from `QUESTION_WORDS` in
`src/keepfold/semantic/query_words.py`; the same set also feeds `anchor.py` and the weak check,
which were not re-measured). Before shipping it, the Malayalam slice needs negator questions
(the bench has none) so a harm could show; until then the list stays. Not decided here:
"unda".
