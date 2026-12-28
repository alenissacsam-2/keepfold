# E-URDU: Urdu-script rules for the phonetic arm (pre-registration)

Written 28 Dec 2026, before any score of the new set was read. Branch `lead/urdu` (from `lead/int9`).
Cause: E2.12 (`prereg/E-PAN.md`) found Urdu-script notes at 1/15 (bm25) and 2/15 (Fast) for a
Devanagari or romanised query, far below other Indic scripts.

## Data (fresh, disjoint from the E2.12 set)

`tests/fixtures/urdu/`, written by a Haiku subagent that did not see `translit.py`, from a short spec:
60 Hindustani note/query pairs (`u-001`..`u-060`; U-D 15 Urdu note + Devanagari query, U-L 20 Urdu note
+ romanised query, D-U 10 Devanagari note + Urdu query, L-U 15 Latin note + Urdu query), 20 traps
(`t-01`..`t-20`, a query with no target and a sound-alike decoy note), 120 notes (60 targets, 20
decoys, 40 distractors). SHA-256 (first 16 hex): docs `c7062f7ba33d9054`, queries `9cbdee52726a4c50`,
traps `80af87526972a595`. Even ids FIT; odd ids (30 queries) and all 20 traps are read once at the end.

## Arms

A: `semantic.recall` as on `lead/int9`. B: the smallest `translit.py` rule changes for causes measured
on the EVEN half (candidates: q->k, ai/ay class, final-vowel rule, nukta and do-chashmi-he aspirates,
unwritten short vowels). Same code, bm25 (no embedder) and Fast (bge-small); `scripts/bench_urdu.py`.

## Bar (decisive line first; stop on its failure)

1. Odd-half recall@5 gain B - A on bm25, paired bootstrap 10,000 draws, seed 0: 95% LB > 0. Fast reported.
2. Every other script on the existing bench (`tests/fixtures/bench`, pooled slices per script): recall LB >= -0.005 vs A.
3. Trap false matches (top 5, all 20) B minus A <= 2.

Ship as default only if all three pass; otherwise remove the rule changes, keep set and results.

## Likeliest failure

Merging Urdu and Hindi sounds into shared keys raises Latin and Hindi false matches (line 3 or 2); a
rule added to fit even ids does not generalise to odd (line 1). Smallest test: line 3 first on even traps.
