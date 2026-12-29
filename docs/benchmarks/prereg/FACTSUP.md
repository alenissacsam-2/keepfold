# FACTSUP: a typed //fact or //pref that replaces an old line (pre-registration)

Written 29 Dec 2026, branch `lead/factslot`, before the code and before any score of the `slot` arm
was read. Source: the FACT-SUPERSEDE design (option A, section 5). Harness:
`scripts/bench_lifecycle.py`. Fixture SHA-256 (first 16 hex) as in `LIFEFIX.md`: w1 42716499fa44f167,
w2 fff09183e512f2ef, w3 4a39498f1c84b0ee, w4 51259b44074be2df, w5 53a24fe29964c35e,
w6 27b73525f91453d2, w7 242dee318b8ef86f, w8 89ba904005c35196.

## Arms

`current` (int20 HEAD before the change, 0b69cd2a6) and `slot` (A: `review/slots.py`, the slot rule in
`review.collision`, recorded as the `update_of` guess under `review.RULE` 3).

## Primary

The lifecycle bench, `scripts/bench_lifecycle.py --models bm25 --runs 5` (and `--models
bge-small`), all 7 worlds that run (w8 needs keepfold_business), 214 questions, pass^5 and pass^1.

Must improve (kill if any is missed):
1. `w6-sup-01`, `-02`, `-03`, `-04`: each 0/5 -> 5/5, on bm25 **and** Fast (the rule needs no model).
   Supersede stratum: +4 of 46 (+8.7 pt).
2. Overall pass^5 delta > 0, with a world-cluster paired bootstrap (worlds resampled, 10,000 draws,
   seed 0) LB >= 0. The bar is >= 0 and not > 0 by design: the gain sits in one of 7 worlds, so about
   a third of the draws leave it out.

Must not get worse (kill on any):
3. No question that passed in `current` fails in `slot` (item level, all 214, both models). In
   particular all 8 false-contradiction items, the 6 implicit items, the 5 reversions, the 4
   supersedes-link items, and every absence, deletion and soft-retain item.
4. MemLife no-change guard: 36 pooled worlds (dev -3/-4 of each form plus 24 held-out, seed
   `memlife-sota-heldout-27dec`), `memlife run --system keepfold --data-version 5 --runs 5 --ingests 1`,
   bm25 and Fast. Every stratum pass^5 delta is exactly 0.00, and the world-cluster paired bootstrap
   (within form, 10,000 draws, seed 0) is [0, 0]. Poison set S10P: the (a), (b) and false-anchor rows
   are identical to base. Abstention: `bench_abstain.py --run bench --models bm25` 0 flips over 1,082
   rows. (No adapter writes me/* lines, so any move means the change leaked into search: kill and
   investigate.)
5. Timing (both bench slots): Fast-on prime p95 <= 282 ms (+5% of 268.8) and < 300 ms. Recall p95
   within +5% of `current`. The //tag hook stays within test_budgets.
6. test_folds_stamp unchanged. All guard tests pass (test_index_parity, test_privacy_scan,
   test_claims_ledger, test_docs_claims, test_pass_failures, test_vault_writes, test_tracked_paths,
   test_budgets (hook), test_review_auto, test_review_pairs, test_tags, test_fold_kinds). `ruff check`
   and `scripts/check_style.py` are clean.

## Expected (not bars)

w6-cas-01 0/5 -> 5/5 (the cascade fold sees the held pair, cascade +1 of 39). w6-cas-02 stays failing
at pass^5 (LIFEFIX artefact (a)) but may pass on run 1. Overall 189 -> 193 or 194 of 214 (0.883 ->
0.902/0.907). On Fast, no other item moves.

## Likeliest failure, and the pre-registered decision

A foil that the cue and head test accept: an owner's typed "now" line that adds to, rather than
replaces, a line with the same head ("Now I read papers every morning" while "Reads news every
morning" still holds). That line is held from AI answers until a click. The bench barely has such
foils (the false-contradiction items are recall ranking against a friend's note). Smallest test that
shows it: `test_slot_foils`, which includes the 22 Nov pair with "now" added and asserts the result.

Decision, fixed now: with "now" and no additive word, the pair counts as an update (card plus
hold). "also", "too", "bhi" and the other additive words block it (no pair).

Second most likely: a test_budgets hook regression from importing implicit. Fix by copying the four
update-word sets into `slots.py` with a `shortcut:` note, not by dropping the cue.
