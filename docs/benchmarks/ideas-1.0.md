# Idea tests for 1.0

## X2.4: soft-OR, z-score, PPR lane and 4-arm RRF fusion: FAIL (all four arms)

Pre-registration `prereg/X2-4-FUSE.md` (commit 65351687). Arm code `semantic/fuse_arms.py` and its hooks
in `rank.py` at commit 0ef6da95, then removed (kill rule); `scripts/bench_fuse.py` stays (needs that
commit's code to run). Bench: `tests/fixtures/bench` as E1.1 (692 questions, of which the 116 the 0.8.0
tuning used; judge = odd ids + 220 held-out, 175 no-answer), training even ids, paired bootstrap 10,000
draws seed 0.

Decisive model first: bge-small. Every arm failed its decisive line there, so the gemma2 run was
stopped (no runs for the record). One 40-question smoke run of the script was read before the full run;
no arm, grid value or bar changed after it.

Judge, bge-small, A to arm (point, 95% bounds):

| arm | R@5 | nDCG@10 | verdict |
|---|---|---|---|
| S soft-OR | -0.0013 [-0.0069, +0.0039] | -0.0050 [-0.0099, -0.0004] | FAIL: LB not above 0; 7 language slices down over 0.01 (hi, id, sw, si, mai, doi, sa) |
| Z z-score | -0.0291 [-0.0456, -0.0134] | -0.0313 [-0.0445, -0.0191] | FAIL: LB not above 0; 23 slices down over 0.01 |
| P(0.1) PPR lane (train pick) | -0.0010 [-0.0049, +0.0016] | +0.0002 [-0.0003, +0.0007] | FAIL: LB not above 0, R@5 under +0.03; bn and ne LB under -0.005 |
| R RRF 4-arm, position-aware | +0.0005 [-0.0040, +0.0038] | -0.0179 [-0.0257, -0.0103] | FAIL: R@5 under +0.02; every type class falling (cross, date, title, topic) |

False-present (no-answer) was unchanged (161/175) for every arm. Training table: A nDCG@10 0.6583; S
0.6557, Z 0.6323, R 0.6460, P(0.05..0.4) 0.6579-0.6582 (P moved 70-143 of the lists, nDCG flat).

Reading: the floors and page weights are fitted for the weighted sum, so a different combiner only
reorders near ties and costs ranks 1-3. The PPR lane is flat because the bench graph has degree at
most 1 (E1.2 note): it cannot test PPR on multi-hop links; a MemLife S18 run is the test that could
(not run, outside this row's bench). Verdict: the weighted sum stays; nothing shipped, no flag.

