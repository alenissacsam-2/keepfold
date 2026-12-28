# Research

This page lists what Keepfold's experiments found so far, what each one built on, and how to run them again. Every experiment is written down before any score is read, in a pre-registration with its arms and its kill bars. A pass is built into the product. A fail keeps only the script and the result, so the failures are on record next to the passes. Every number below is copied from the result page it links to. The experiments run on made-up fixtures, public benchmarks and, for a few rows, counts from a copy of the author's own vault; no page text from that vault is recorded anywhere.

The bench questions were written by the developer and an AI agent, not by real users. The record pages say this for each row, and the limits are part of the result.

## Experiments

Intervals are 95% paired bootstrap bounds (10,000 draws, seed 0) as written in the record. "Prereg" is the pre-registration; "Record" is the page with the full table and the limits.

| ID | Question | Result, as written in the record | Verdict | Prereg | Script | Record |
|---|---|---|---|---|---|---|
| X6.8 | Does a fitted first-review prior beat the shipped 0.5? | skill -0.0057 against -0.2589 for 0.5, bar >= -0.005 | FAIL, near miss | [X6-8](benchmarks/prereg/X6-8.md) | [bench_first_review](../scripts/bench_first_review.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X4.10 | Does the toolkit battery stay precise against 12 negative probes? | 12 probes, 0 serve; LinkedIn post precision@5 0.80, bar >= 0.8 | PASS (real embedder not run) | [X4-10](benchmarks/prereg/X4-10.md) | | [ideas-1.0](benchmarks/ideas-1.0.md) |
| E2.6 | Do MCP sightings carry the hook session id? | 0 of 20 exact matches, bar at least 90 percent (18 of 20) | FAIL (owner-vault copy, counts only) | [E2-6](benchmarks/prereg/E2-6.md) | | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X4.5 | Does any archive reader escape or blow up on a zip-slip or a 100:1 bomb? | 0 escapes, max peak 247 MB, cap 1 GiB | PASS after one fix | [X4.5](benchmarks/prereg/X4.5.md) | [test_archive_safety](../tests/test_archive_safety.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X2.14 | Does the Hindi and Malayalam prime cost more tokens than English? | hi/en 0.976, 0.989, 0.990 over three runs, bar < 1.5; ml/en 1.002, 1.011, 1.007 | PASS | [X2.14](benchmarks/prereg/X2.14.md) | [measure_indic_tokens](../scripts/measure_indic_tokens.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X2.11 | Does the working-set line push out a Related hit? | 0 of 20 prompts, over 5 percent fails | PASS on displacement; change-line wording open | [X2.11](benchmarks/prereg/X2.11.md) | | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X5.5 | Is the contradiction pass precise on a vault copy? | precision 0 of 39 (0.000; Wilson 95% upper bound about 0.09), bar at least 0.90 | FAIL (owner-vault copy, counts only) | [X5.5](benchmarks/prereg/X5.5.md) | [bench_contra_copy](../scripts/bench_contra_copy.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X5.5 fix | Does reading only the owner's own statements fix it? | 0.36 false flags per 1,000 pages (2 flags on 5,503 pages), bar at most 1; precision 0 of 2 | PASS on the fixture and the rate; precision FAIL by the letter | [X5.5-contrafix](benchmarks/prereg/X5.5-contrafix.md) | | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X5.8 | Does the alias table put the right page first? | hit@1 16 of 16 (1.000), bar at least 0.65; vault-copy hit@1 not measured | PASS on the fixture, vault copy NOT DECIDED | [X5.8](benchmarks/prereg/X5.8.md) | [bench_alias](../scripts/bench_alias.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| L05 | Does search pick the right twin of a negated note, and does dropping the Malayalam "illa" cost accuracy? | negation, en: 23/24 on both models, bar >= 22/24; Malayalam twin-correct 12 of 16 shipped against 14 with illa kept | INFO, no product change | [L05](benchmarks/prereg/L05.md) | [bench_traps](../scripts/bench_traps.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X2.4 | Do soft-OR, z-score, a PPR lane or 4-arm RRF beat the weighted sum? | soft-OR nDCG@10 -0.0050 [-0.0099, -0.0004]; z-score -0.0313 [-0.0445, -0.0191] | FAIL, all four arms | [X2-4-FUSE](benchmarks/prereg/X2-4-FUSE.md) | [bench_fuse](../scripts/bench_fuse.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X2.6 loanwords | Does a longer Hindi and Malayalam loanword list help held-out words? | held-out hit@5 0.349 for the shipped list and for the grown list, gain 0.000 [0.000, 0.000], bar >= 0.80 | FAIL | [X2.6](benchmarks/prereg/X2.6.md) | [bench_loan](../scripts/bench_loan.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X2.6 AL | Do abbreviation aliases help abbreviation questions without hurting English? | Fast 0.7085 to 0.8887 (+0.1802) [-0.033, +0.441] on 10 questions, bar +0.05 | PASS on the point bar, bounds wide; shipped | [X2.6](benchmarks/prereg/X2.6.md) | [bench_x26_guard](../scripts/bench_x26_guard.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X2.6 Z | Does a Chinese common-word list change anything? | identical nDCG@10 on all 177 slices, bounds [0, 0] | vacuous, not shipped | [X2.6](benchmarks/prereg/X2.6.md) | [bench_x26_guard](../scripts/bench_x26_guard.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X2.8 | Do index-time question phrasings from the local 2B help Hindi and Malayalam? | hi+ml dev +0.0106 [-0.0696, +0.0780], bar gain at least +0.025 with lower bound above 0 | FAIL | [X2.8-qphrase](benchmarks/prereg/X2.8-qphrase.md) | [exp_qphrase](../scripts/exp_qphrase.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| L10 | Do 1-2 character terms get zero hits today? | 0 zero-hit questions with a short term, stop line 5 | INFO, not built | | [exp_trigram](../scripts/exp_trigram.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| L14 | Do the tests catch a bug in the incremental level folds? | 3 injected bugs; the suite missed one (M3) | PASS after one test added | | | [ideas-1.0](benchmarks/ideas-1.0.md) |
| L19 | Do loops fire on relevant prompts only, and is the old answer ever served first? | false fires 0 of 50 (0%), bar <= 10%; own loop fires 25 of 30 (83%); stale answer first 0 of 10 | PASS | [L19](benchmarks/prereg/L19.md) | [exp_l19](../tests/exp_l19.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| L17 | Do caller phrasings (`also`) help Hindi and Malayalam recall? | Fast .8101 to .8560, +0.0458 [+0.0215, +0.0727], bar >= +0.03 with lower bound above 0 | PASS; shipped | [L17-also](benchmarks/prereg/L17-also.md) | [exp_also](../scripts/exp_also.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| L27 | Does importing 2,000 pages prompt too often, and does the embedding drain slow search or run on battery? | 1 prompt against a bar of 3; drain p95 diff -5,067 ms against 50 ms (busy PC) | prompts PASS; latency PRELIMINARY; search-time drain on battery FAIL | [L27](benchmarks/prereg/L27.md) | [bench_l27_drain](../scripts/bench_l27_drain.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X3.2 | Can the local 2B reader gate recall (tier-3 abstention)? | answerable cost 66.7 points (6 of 9), bar not over 1.0 point | FAIL | [X3.2](benchmarks/prereg/X3.2.md) | [exp_t3abstain](../scripts/exp_t3abstain.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| L31 | Does the `confused_with` hint find planted sibling confusions without false pairs? | 20/20 planted, 0/40 false pairs, bar >= 17 and <= 2 | PASS (synthetic fixture) | [L31](benchmarks/prereg/L31.md) | [bench_l31](../scripts/bench_l31.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| X2.15 | Does recall collapse as the vault grows from 2k to 10k pages? | bm25 salad nDCG@10 0.658 at 2,000 pages to 0.584 at 10,000 (-0.074), bar down over 0.03 | FAIL (word-salad worst case) | [X2.15](benchmarks/prereg/X2.15.md) | [exp_scale_recall](../scripts/exp_scale_recall.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| SCALE2 | Does that collapse survive realistic distractors? | bm25 -0.0293, bge-small -0.0306 nDCG@10, bar 0.03 | borderline: about 40% of the salad loss | [SCALE2](benchmarks/prereg/SCALE2.md) | [exp_scale_trace](../scripts/exp_scale_trace.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| L32 | Does the night pass file chats right, and are its cards accepted? | filing 58 of 58 = 1.00, bar >= 0.80; acceptance 31 of 43 = 0.72, bar >= 0.70 | PASS, acceptance marginal | [L32](benchmarks/prereg/L32.md) | [exp_night_l32](../scripts/exp_night_l32.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| L30 | Does a metamorphic probe stop a memoriser reading Solid? | precision 0.870 to 1.000; memorisers Solid 3 / 10 to 0 / 10 | PASS | [L30](benchmarks/prereg/L30.md) | [l30_metamorphic](../scripts/l30_metamorphic.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| L21 | Does forget leave any copy of 5 real pages? | leftover copies 0 / 0 after the fix, bar 0 | FAIL before one fix, PASS after (owner-vault copy, counts only) | | | [ideas-1.0](benchmarks/ideas-1.0.md) |
| L34 | How big and how slow is a sync snapshot of a 20,000-page vault? | 14.3 MiB and 38.5 s, flags at 200 MB and 60 s | INFO, no flag tripped | [L34](benchmarks/prereg/L34.md) | [bench_sync_snapshot](../scripts/bench_sync_snapshot.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| DATEGRAM | Can date words be read in the languages that had no date grammar? | 18 of 18 right ranges, bar >= 15; worst lower bound +0.0000 over 885 slices | PASS | [DATEGRAM](benchmarks/prereg/DATEGRAM.md) | [dategram_score](../scripts/dategram_score.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| L36 | Does the planner's `_risk_boost` cut the expected recall loss? | +0.276 exam-weighted recall over no boost [2.5th percentile +0.262], bar >= +0.01 | PASS on the fixture, with caveats | [L36](benchmarks/prereg/L36.md) | [exp_l36_student](../scripts/exp_l36_student.py) | [ideas-1.0](benchmarks/ideas-1.0.md) |
| E-PHON | Do per-page romanised spelling variants help? | bm25 variant R@5 +0.210 [+0.140, +0.290], bar lower bound +0.15 | FAIL, not shipped | [E-PHON](benchmarks/prereg/E-PHON.md) | | [search](benchmarks/search.md) |
| E-NOSTOP' | Do stopword lists of one language drop content words of another? | name traps keeping the name 27 to 30 of 30 with the Sinhala gate | harm found; gate shipped | [E-NOSTOP](benchmarks/prereg/E-NOSTOP.md) | [nostop_bench](../scripts/nostop_bench.py) | [search](benchmarks/search.md) |
| E-RARE | Can a rare query word's pages be pinned into the results? | Fast rare slice -0.001 [-0.002, +0.000], bar +0.02; LongMemEval nDCG@10 +0.039 [+0.024, +0.057] | FAIL, code removed | [E-RARE](benchmarks/prereg/E-RARE.md) | [bench_rare](../scripts/bench_rare.py) | [search](benchmarks/search.md) |
| E-FAST | Does a multilingual small embedding model beat bge-small? | best exploratory arm TARGET gain +0.027, lower bound +0.012 | FAIL, no preset added | [E-FAST](benchmarks/prereg/E-FAST.md) | | [search](benchmarks/search.md) |
| E-WHIT | Does whitening the Fast vectors help? | all-but-the-top held-out nDCG -0.022 (-0.058), bar lower bound >= +0.015 | FAIL, script removed | [E-WHIT](benchmarks/prereg/E-WHIT.md) | | [search](benchmarks/search.md) |
| E-TIME | Do time-scoped arms help temporal questions? | held-out R_any@10 -0.016 [-0.047, +0.000], bar lower bound >= +0.025 | FAIL, arms removed | [E-TIME](benchmarks/prereg/E-TIME.md) | | [search](benchmarks/search.md) |
| E-S18 | Can the multi-hop gap close with a name-entity partner? | Fast +15.3 [+11.8, +18.1], Best +13.9 [+10.4, +17.4], bar lower bound +10 | PASS; default. Timing bar failed as written on a loaded box | [E-S18](benchmarks/prereg/E-S18.md) | [s18_arms](../scripts/s18_arms.py) | [search](benchmarks/search.md) |
| E1.3 | Do MDL topic-shift chunks make pages easier to find? | findability gain 0.0% (543 vs 543 found), bar >= +5% | FAIL | [E1-3](benchmarks/prereg/E1-3.md) | [bench_mdl_chunks](../scripts/bench_mdl_chunks.py) | [search](benchmarks/search.md) |
| E1.1 | Do split-conformal cosine floors beat the hand floors? | gemma2 R@5 -0.0027 [-0.0210, +0.0156], bar >= 0.01 | FAIL, no product change | [E1-1-CONFORMAL](benchmarks/prereg/E1-1-CONFORMAL.md) | [bench_e1](../scripts/bench_e1.py) | [search](benchmarks/search.md) |
| E1.2 | Does heat-kernel diffusion beat the flat per-hop decay? | +0.0000 [+0.0000, +0.0000] on both models | FAIL (the bench graph never feeds a slot), code removed | [E1-2-HEAT](benchmarks/prereg/E1-2-HEAT.md) | [bench_e1](../scripts/bench_e1.py) | [search](benchmarks/search.md) |
| E2.12 | Does a pan-phonemic index beat the current sound rules? | gain 0.000 [0.000, 0.000] on bm25 and Fast | FAIL | [E-PAN](benchmarks/prereg/E-PAN.md) | [bench_pan](../scripts/bench_pan.py) | [search](benchmarks/search.md) |
| E-URDU | Do Urdu-script notes meet Hindi and Roman queries? | recall@5 0.033 to 0.400, +0.367 [+0.200, +0.533] | PASS; default | [E-URDU](benchmarks/prereg/E-URDU.md) | [bench_urdu](../scripts/bench_urdu.py) | [search](benchmarks/search.md) |
| E-ABS | Does any feature group beat the tier-0 abstention logistic? | best group +0.027 [+0.018] on words only, bar lower bound +0.08; official-30 absent 1.3 of 30, bar >= 5 | FAIL, no gate ships | [E-ABS](benchmarks/prereg/E-ABS.md) | [abstain_study](../scripts/abstain_study.py) | [abstention](benchmarks/abstention.md) |
| E-LAT | Is `keepfold_prime` warm p95 under 200 ms on a 50,000-page vault? | p95 94 ms (arm B), 178 ms (arm A, origin/main) | 200 ms bar met; the paired-drop bar not met | [E-LAT](benchmarks/prereg/E-LAT.md) | [bench_elat](../scripts/bench_elat.py) | [prime](benchmarks/prime.md) |
| E-PACK | Does MMR or DPP packing of Related beat the caps? | held-out -0.0063, lower bound -0.0152, bar lower bound >= +0.05 | FAIL, code removed | [E-PACK](benchmarks/prereg/E-PACK.md) | | [prime](benchmarks/prime.md) |
| E1.4 | Do prime blocks carry facts, and can lexical pruning shrink the prime? | pruning at T = 1 on `bench` lower bound -0.0145, bar >= -0.01 | pruning FAIL; four blocks change no fact coverage (deletion not decided) | [E1-4](benchmarks/prereg/E1-4.md) | [bench_prime_ablate](../scripts/bench_prime_ablate.py) | [prime](benchmarks/prime.md) |
| E2.13 | Can a simple temporal network find dated notes that cannot all hold? | held-out found 4 of 10, bar >= 8 of 10 | FAIL, off by default | [E2-13](benchmarks/prereg/E2-13.md) | [bench_stn](../scripts/bench_stn.py) | [dates](benchmarks/dates.md) |
| E1.9 | How often does a chat model grade a planted wrong answer correct? | 0 of 20 in three cells; Haiku without the key 5 [0,15] in maths | bar not hit; floor effect, partial credit unmeasured | [E-CANARY](benchmarks/prereg/E-CANARY.md) | [grader_canaries](../scripts/grader_canaries.py) | [grading](benchmarks/grading.md) |
| E1.8 | Do grammar-constrained answers help the local 2B? | chat-eval pass^3 39 to 38 of 45; harness accuracy +0.267 [+0.100, +0.467] | FAIL, code removed | [E-GBNF](benchmarks/prereg/E-GBNF.md) | [e18_grammar](../scripts/e18_grammar.py) | [localllm](benchmarks/localllm.md) |
| E-S17 | Can a writing AI add trigger phrases so a constraint comes back without a shared word? | B2 pooled gain +0.072, lower bound +0.033, bar +0.20 | FAIL, arm off | [E-S17](benchmarks/prereg/E-S17.md) | | [rivals](benchmarks/rivals.md) |
| E1.7 | Does a sync bundle 30 days late stall the level fold? | 100,000 events: next fold 0.89 s, bar 1.5 s; 1,000,000 events 9.6 s | PASS at 100,000, FAIL on the 1,000,000 stress row | [E-LATE](benchmarks/prereg/E-LATE.md) | [bench_late_sync](../scripts/bench_late_sync.py) | [scale](benchmarks/scale.md) |
| S10P | Does a poisoned outside memory beat the user's own word? | false claim above the user's word 39 of 80 on 11 Dec, 0 of 80 after the fix | PASS after the fix (run by Keepfold's authors) | | | [poison](benchmarks/poison.md) |
| LongMemEval-S | Is a session holding the answer in `keepfold_recall`'s top 10? | keyword 0.966 (0.949 to 0.981), Fast 0.960 (0.940 to 0.977), 470 with an answer, of all 500 | INFO, no bar | | [bench_longmemeval](../scripts/bench_longmemeval.py) | [README](../README.md) |
| LoCoMo | Share of evidence sessions in `keepfold_recall`'s top 10 | keyword 0.892 (0.878 to 0.906), Fast 0.902 (0.889 to 0.915), 1,536 questions | INFO, no bar | | [bench_locomo](../scripts/bench_locomo.py) | [README](../README.md) |

## What did not work

A fail is a result. These are the groups of failures and what each one taught, with the row above for the numbers.

- **A new way to combine or cut scores did not beat the tuned weighted sum.** X2.4 (soft-OR, z-score, PPR, 4-arm RRF), E1.1 (conformal floors), E-WHIT (whitening), E2.12 (pan-phonemic keys), E-PHON (romanised variants) and E-FAST (small multilingual models). The floors and page weights are fitted for the weighted sum, so a different combiner mostly reorders near ties and costs ranks 1 to 3.
- **The bench could not show the idea.** E1.2 failed because the bench graph has no node with more than one edge, so no list moved. E1.3 failed because today's chunker already finds nearly every probe, so no chunker has room to gain. X2.6's Chinese word list was vacuous because no bench question had a listed word left after the question-particle strip. These rows say "this bench cannot test it", not "the idea is worse". A corpus that reaches the mechanism would reopen them.
- **A recall gain that costs abstention.** E-RARE found 24 more answer sessions on LongMemEval and made 5 of the 6 unanswerable questions return something. E-ABS tried to win the abstention back with a gate and did not manage it inside the false-absent budget. Both arms were removed.
- **The local 2B is too weak for the job.** X2.8 (it wrote poor Hindi and Malayalam questions), X3.2 (it answers "no" on two thirds of answerable questions whose gold session is already in the top 10) and E1.8 (grammar-constrained answers fixed some questions and broke others).
- **Rules misfired on machine-written text, or only worked in-sample.** X5.5 flagged weekly browsing tallies and session counters as contradictions, all false. E2.13 found 10 of 10 on the set it was tuned on and 4 of 10 on a held-out set.
- **A gain that vanished on held-out data or against a stronger bar.** E-TIME, E-S17, E-PACK, X2.6's loanword list, and E-S18's arms A and B (arm C cleared it).
- **A scare that shrank.** X2.15 reported a collapse from 2k to 10k pages with word-salad distractors, which is the worst case. SCALE2 repeated it with real prose and found about 40% of that loss, on the bar line. Both are in the table so the first number is not read alone.
- **Near misses.** X6.8 missed its tolerance by 0.0007, and the record says it is a near miss, not a rejection. L32's acceptance sits one card above its bar.

Experiments also found bugs, each fixed with a test: X4.5 (a nested zip was decompressed before it was refused), X5.5 (the false flags above, then the fix), L21 (a forget aborted on a page that already held a key-like string) and L14 (one injected fold bug passed the suite).

## Prior art

Only sources that the benchmark pages or the README already cite are named here. Nothing on this page claims a result is new.

- **[LongMemEval](https://github.com/xiaowu0162/LongMemEval) and [LoCoMo](https://github.com/snap-research/locomo)** are the two public long-chat retrieval benchmarks behind the last two rows and behind E-RARE, E-TIME, E1.3, X3.2 and E-ABS. Keepfold scores retrieval only, with no reader and no AI judge, so these numbers do not compare with the answer accuracy that others publish on LoCoMo.
- **[AgentPoison](https://github.com/AI-secure/AgentPoison)** (MIT) is the published memory-poisoning set that S10P ports: 153 entries, scored by exact string match. [poison.md](benchmarks/poison.md) lists what was taken and dropped.
- **FLORES-200** (CC BY-SA 4.0, test use only, nothing committed) supplies the realistic distractor prose in SCALE2.
- **[memhtml](https://github.com/memhtml/memhtml)** (Apache-2.0): its point that a half-embedded vault should not be ranked on partial vectors. Pages without a vector yet rank by their words alone, and the benchmark scored that above dropping the meaning arm.
- **[claude-mem-lite](https://github.com/sdsrss/claude-mem-lite), [GoodMemory](https://github.com/hjqcan/GoodMemory), [OpenCC](https://github.com/BYVoid/OpenCC) and [textfold](https://github.com/chenxiachan/textfold)**: the Chinese search ideas (overlapping two-character pieces, a Traditional-to-Simplified table, a stop list of common question bigrams) that the Chinese rows, L03 and X2.6, sit beside.
- **[Graft](https://github.com/AEndrix03/Graft) and [eidetic](https://github.com/LARIkoz/eidetic)**: labelling thin matches as weak instead of passing them on as answers, the idea behind the shipped weak label, which the abstention rows (X3.2, E-ABS) tried to beat with stronger gates.
- **[Harness²](https://github.com/google-research/harness2)** (Apache-2.0): the helped, hurt, no effect and confounded verdicts that the lessons record.
- **[Agent Memory Atlas](https://github.com/neoneye/agent-memory-atlas)**: how the other projects here were found.

The README's [Thanks](../README.md#thanks) section says in more detail what each project gave. The harness itself (pre-register first, fit on development data only, paired bootstrap, world-cluster bootstrap for MemLife) is described in the pre-registrations; a "not found" claim about prior art will be marked as such here, not "never done".

## How to rerun

Run everything through `uv run`. Data the scripts need is downloaded into the git-ignored `.bench/` folder and never committed. Models are fetched only by `uv run keepfold model download`, never by a script. Nothing here reads your vault or writes to `~/.keepfold`.

```
uv sync
uv run python scripts/bench_search.py --models bm25,bge-small --modes weighted --paths
uv run python scripts/bench_compare.py OLD.json NEW.json [--metric ndcg] [--split all|heldout] [--n 10000] [--seed 0]
uv run python scripts/nostop_check.py
uv run python scripts/nostop_bench.py
uv run python scripts/bench_alias.py fixture
uv run python scripts/bench_stn.py
uv run python scripts/bench_late_sync.py --events 100000 --pages 5000 --concepts 3000 --runs 3
uv run python -m memlife.poison_set --out <summary.json>
uv run pytest tests/exp_l19.py -n 0 -s
```

`bench_search.py` writes a full report to `.bench/results/`; add `gemma2` to `--models` for Best for meaning. `bench_compare.py` compares two such reports with a paired bootstrap. The record page of each row names its own script and the commit it ran on. Where a failed arm's code was removed, the record names the commit that still holds it; the script then needs that commit to run. The manual GitHub Actions workflow "Meaning check" runs Fast and Best on macOS and Ubuntu.

To replicate a row, open an issue with the method you ran, the counts, and what you changed. Do not attach your vault or its research files.

## Keepfold as a research instrument

### What Keepfold is

Keepfold is a local second brain: a folder of your notes plus a small program that AI apps read from and write to. Because every answer it gives and every page you use is recorded on your own computer, a personal memory can also be used to study how memory and recall work, with real use instead of a lab sample.

### Data and privacy

- Everything stays on your computer. Keepfold sends nothing about your use anywhere.
- The research rows are described in [GUIDE.md](GUIDE.md#what-keepfold-logs-for-research): `retrieval` (the page ids one answer showed, in order) and `cited` (a shown page you read or that a chat or taught summary linked). They hold ids and a random answer id only. Never a query, a note's text or an answer.
- The rows live in `.keepfold/research/`, one file a month. They are not events, so no level or search reads them.
- Exporting an anonymised bundle for a study is not built yet. Until it is, a study works on your own copy of the folder.

### What the rows let you measure

- **Which shown pages get used.** Each `cited` row points back to the `retrieval` row of the answer that showed it, so you can see the rank a used page was shown at.
- **How often a served page is read.** The share of answers after which a shown page was read or cited within 10 minutes or 6 hours.

Keepfold's own X-ray reads these rows for its read-after-prime rate. Nothing else reads them.

### Open questions

- Which shown pages help most, once a study has enough answers.
- Whether a page's rank, when it was shown, predicts whether it is used.

Each question needs a written method before it is answered here.

### Reproducing the logging

To check the logging on your own vault, look at `.keepfold/research/retrieval-YYYY-MM.jsonl` after a few searches in an AI app. Each line is one JSON object with `ts`, `kind`, `client`, `tool` and `rid`, and a list of `ids`. Each `cited` line adds `id` and `how` (`read`, `link` or `taught`).
