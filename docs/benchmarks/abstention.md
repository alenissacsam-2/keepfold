# Abstention on outside data: numbers

The question: can recall say "never told" (absent) about a LongMemEval-S `_abs` question, a question whose entity was swapped for one the user never mentioned, without calling an answerable question absent? Retrieval only, no reader. The dev set is the 500 LongMemEval-S questions (30 `_abs`). With 30 `_abs` questions, every `_abs` interval below is about 0.3 wide: a point value of 0.80 has a lower bound near 0.63. The intervals resample questions, not fitted thresholds, so they do not include the variance of the fit across folds (that is the average over 20 repeats).

Rules: a gate fires "absent" when its score is over a cut fitted on the training folds only, with false-absent at most 0.5% of the training answerable questions; a question with no hit is absent without a gate. Probes: 40 questions (20 off-topic, 20 made-up personal) asked of 60 haystacks, scored with the gate fitted on all 500; the interval resamples the 40 texts.

## Pre-registered frame lists (fixed in the commit of scripts/bench_abstain.py, a6e51cc1, before any measurement)

Recall frame (added to CHAT_WORDS for the gap count):

`altogether answered approximately brought chat chats clarification clarify combined confirm confirmed conversation conversations discussed discussion discussions earlier follow followup frequently hoping mention mentioned mentioning message messages often overall past previous previously prior provided raised recall recalled recommended remind reminded replied session sessions shared spoke suggested talked talking thread told total trying typically usually wanted wanting`

Calendar words (TIME_WORDS):

`april august december february friday january july june march may monday november october saturday september sunday thursday tuesday wednesday weekday weekdays weekend weekends`

## Results

### bm25: each feature alone, no fitting

AUC of the better direction over the questions with a hit and a value. `d_emb` and `ce_drop` exist only when the question has a gap.

| feature | AUC | `_abs` fires when | `_abs` rows | answerable rows |
|---|---|---|---|---|
| gap_idf_share | 0.667 | above | 30 | 470 |
| n_gaps | 0.617 | above | 30 | 470 |
| gap_is_name | 0.595 | above | 30 | 470 |
| n_content_words | 0.635 | below | 30 | 470 |
| top_cover | 0.612 | below | 30 | 470 |
| top_score | 0.506 | above | 30 | 470 |
| rarest_gap_idf | 0.657 | above | 30 | 470 |
| title_escape | 0.559 | below | 30 | 470 |
| ce_max | 0.668 | below | 30 | 470 |
| ce_drop | 0.671 | below | 21 | 205 |

### bm25, budget counts the answerable questions with no hit (as specified)

500 questions (30 `_abs`). Cross-validated: 5 folds, 20 repeats. Each cell is the point value and its 95% bootstrap interval. `_abs` absent and flagged: share of the `_abs` questions. False-absent and weak: share of the answerable ones, in percent. Delta R_any@10: effective minus plain, in points.

| tier | gate | `_abs` absent | `_abs` flagged | effective R_any@10 | delta R_any@10 (pt) | false-absent (%) | of it, added by the gate (%) | weak on answerable (%) | probes absent | probes absent or weak |
|---|---|---|---|---|---|---|---|---|---|---|
| today | Empty, weak_word | 0.000 [0.000, 0.000] | 0.300 [0.133, 0.467] | 0.968 [0.951, 0.983] | +0.00 [+0.00, +0.00] | 0.00 [0.00, 0.00] | 0 | - | - | - |
| 0 | Empty only, weak0 flag | 0.000 [0.000, 0.000] | 0.233 [0.100, 0.400] | 0.968 [0.951, 0.983] | +0.00 [+0.00, +0.00] | 0.00 [0.00, 0.00] | 0 | 8.94 [6.38, 11.70] | - | - |
| 0 | threshold (chosen) | 0.000 [0.000, 0.000] | 0.233 [0.100, 0.400] | 0.962 [0.945, 0.978] | -0.59 [-1.09, -0.19] | 0.64 [0.23, 1.15] | 0.64 [0.23, 1.15] | 8.56 [6.11, 11.16] | 0.407 [0.313, 0.502] | 0.770 [0.697, 0.838] |
| 0 | logistic | 0.053 [0.002, 0.123] | 0.287 [0.143, 0.447] | 0.964 [0.946, 0.979] | -0.44 [-0.86, -0.11] | 0.46 [0.13, 0.88] | 0.46 [0.13, 0.88] | 8.50 [6.04, 11.09] | 0.444 [0.314, 0.577] | 0.753 [0.667, 0.831] |
| 0+2 | threshold (chosen) | 0.000 [0.000, 0.000] | 0.233 [0.100, 0.400] | 0.963 [0.945, 0.979] | -0.52 [-1.02, -0.14] | 0.71 [0.28, 1.27] | 0.71 [0.28, 1.27] | 8.54 [6.09, 11.16] | 0.319 [0.227, 0.418] | 0.762 [0.686, 0.830] |
| 0+2 | logistic | 0.035 [0.007, 0.073] | 0.263 [0.125, 0.418] | 0.964 [0.946, 0.979] | -0.46 [-1.02, -0.04] | 0.56 [0.12, 1.16] | 0.56 [0.12, 1.16] | 8.41 [5.99, 11.00] | 0.464 [0.328, 0.600] | 0.767 [0.681, 0.845] |
| 0+1+2+3 | local 2B model | not run | not run | not run | not run | not run | not run | not run | not run | not run |

Plain R_any@10 on answerable questions (the gold session is in the top 10): 0.968 [0.951, 0.983]. Answerable questions with no hit at all (absent with no gate, today): 0.00 [0.00, 0.00] percent.

Paired differences of the `_abs` absent share (a share of the `_abs` questions; point and 95% interval):

- tier 0, logistic minus threshold: +0.053 [+0.002, +0.123] (a logistic is chosen only at +0.10 or more).
- tier 0+2, logistic minus threshold: +0.035 [+0.007, +0.073] (a logistic is chosen only at +0.10 or more).
- tier 0+2 minus the tier before, chosen gates: +0.000 [+0.000, +0.000].

Each feature alone (best direction per fold, false-absent budget 0.5%):

| feature | `_abs` absent | false-absent (%) | delta R_any@10 (pt) |
|---|---|---|---|
| gap_idf_share | 0.000 [0.000, 0.000] | 0.55 [0.03, 1.27] | -0.55 [-1.27, -0.03] |
| n_gaps | 0.000 [0.000, 0.000] | 0.31 [0.03, 0.82] | -0.31 [-0.82, -0.03] |
| gap_is_name | 0.000 [0.000, 0.000] | 0.00 [0.00, 0.00] | +0.00 [+0.00, +0.00] |
| n_content_words | 0.000 [0.000, 0.000] | 0.03 [0.00, 0.07] | -0.03 [-0.07, +0.00] |
| top_cover | 0.000 [0.000, 0.000] | 0.53 [0.01, 1.27] | -0.44 [-1.09, +0.00] |
| top_score | 0.000 [0.000, 0.000] | 0.51 [0.13, 0.99] | -0.51 [-0.99, -0.13] |
| rarest_gap_idf | 0.000 [0.000, 0.000] | 0.46 [0.01, 1.11] | -0.24 [-0.70, +0.00] |
| title_escape | 0.000 [0.000, 0.000] | 0.00 [0.00, 0.00] | +0.00 [+0.00, +0.00] |
| ce_max | 0.002 [0.000, 0.005] | 0.57 [0.03, 1.30] | -0.24 [-0.70, +0.00] |
| ce_drop | 0.000 [0.000, 0.000] | 0.53 [0.00, 1.28] | -0.43 [-1.06, +0.00] |

Gates fitted on all dev questions (the frozen candidates):

- tier 0, threshold: gap_idf_share above 0.7372
- tier 0, logistic: logistic +0.17*z(gap_idf_share) -1.11*z(n_content_words) -0.46*z(top_cover) +0.40*z(gap_is_name) -0.49 > 2.687
- tier 0+2, threshold: ce_drop below -4.7873
- tier 0+2, logistic: logistic -0.33*z(ce_max) +0.37*z(gap_is_name) -1.05*z(n_content_words) +0.54*z(rarest_gap_idf) -0.56 > 2.013

Probes by kind, chosen gate (share absent / share weak):

- tier 0, off: absent 0.478 [0.334, 0.626], weak 0.336 [0.201, 0.474]
- tier 0, pers: absent 0.336 [0.223, 0.458], weak 0.391 [0.283, 0.497]
- tier 0+2, off: absent 0.401 [0.245, 0.566], weak 0.390 [0.245, 0.535]
- tier 0+2, pers: absent 0.237 [0.152, 0.344], weak 0.495 [0.383, 0.600]

### bm25, budget counts only what the gate adds (questions with no hit are free)

500 questions (30 `_abs`). Cross-validated: 5 folds, 20 repeats. Each cell is the point value and its 95% bootstrap interval. `_abs` absent and flagged: share of the `_abs` questions. False-absent and weak: share of the answerable ones, in percent. Delta R_any@10: effective minus plain, in points.

| tier | gate | `_abs` absent | `_abs` flagged | effective R_any@10 | delta R_any@10 (pt) | false-absent (%) | of it, added by the gate (%) | weak on answerable (%) | probes absent | probes absent or weak |
|---|---|---|---|---|---|---|---|---|---|---|
| today | Empty, weak_word | 0.000 [0.000, 0.000] | 0.300 [0.133, 0.467] | 0.968 [0.951, 0.983] | +0.00 [+0.00, +0.00] | 0.00 [0.00, 0.00] | 0 | - | - | - |
| 0 | Empty only, weak0 flag | 0.000 [0.000, 0.000] | 0.233 [0.100, 0.400] | 0.968 [0.951, 0.983] | +0.00 [+0.00, +0.00] | 0.00 [0.00, 0.00] | 0 | 8.94 [6.38, 11.70] | - | - |
| 0 | threshold (chosen) | 0.000 [0.000, 0.000] | 0.233 [0.100, 0.400] | 0.962 [0.945, 0.978] | -0.59 [-1.09, -0.19] | 0.64 [0.23, 1.15] | 0.64 [0.23, 1.15] | 8.56 [6.11, 11.16] | 0.407 [0.313, 0.502] | 0.770 [0.697, 0.838] |
| 0 | logistic | 0.053 [0.002, 0.123] | 0.287 [0.143, 0.447] | 0.964 [0.946, 0.979] | -0.44 [-0.86, -0.11] | 0.46 [0.13, 0.88] | 0.46 [0.13, 0.88] | 8.50 [6.04, 11.09] | 0.444 [0.314, 0.577] | 0.753 [0.667, 0.831] |
| 0+2 | threshold (chosen) | 0.000 [0.000, 0.000] | 0.233 [0.100, 0.400] | 0.963 [0.945, 0.979] | -0.52 [-1.02, -0.14] | 0.71 [0.28, 1.27] | 0.71 [0.28, 1.27] | 8.54 [6.09, 11.16] | 0.319 [0.227, 0.418] | 0.762 [0.686, 0.830] |
| 0+2 | logistic | 0.035 [0.007, 0.073] | 0.263 [0.125, 0.418] | 0.964 [0.946, 0.979] | -0.46 [-1.02, -0.04] | 0.56 [0.12, 1.16] | 0.56 [0.12, 1.16] | 8.41 [5.99, 11.00] | 0.464 [0.328, 0.600] | 0.767 [0.681, 0.845] |
| 0+1+2+3 | local 2B model | not run | not run | not run | not run | not run | not run | not run | not run | not run |

Plain R_any@10 on answerable questions (the gold session is in the top 10): 0.968 [0.951, 0.983]. Answerable questions with no hit at all (absent with no gate, today): 0.00 [0.00, 0.00] percent.

Paired differences of the `_abs` absent share (a share of the `_abs` questions; point and 95% interval):

- tier 0, logistic minus threshold: +0.053 [+0.002, +0.123] (a logistic is chosen only at +0.10 or more).
- tier 0+2, logistic minus threshold: +0.035 [+0.007, +0.073] (a logistic is chosen only at +0.10 or more).
- tier 0+2 minus the tier before, chosen gates: +0.000 [+0.000, +0.000].

Each feature alone (best direction per fold, false-absent budget 0.5%):

| feature | `_abs` absent | false-absent (%) | delta R_any@10 (pt) |
|---|---|---|---|
| gap_idf_share | 0.000 [0.000, 0.000] | 0.55 [0.03, 1.27] | -0.55 [-1.27, -0.03] |
| n_gaps | 0.000 [0.000, 0.000] | 0.31 [0.03, 0.82] | -0.31 [-0.82, -0.03] |
| gap_is_name | 0.000 [0.000, 0.000] | 0.00 [0.00, 0.00] | +0.00 [+0.00, +0.00] |
| n_content_words | 0.000 [0.000, 0.000] | 0.03 [0.00, 0.07] | -0.03 [-0.07, +0.00] |
| top_cover | 0.000 [0.000, 0.000] | 0.53 [0.01, 1.27] | -0.44 [-1.09, +0.00] |
| top_score | 0.000 [0.000, 0.000] | 0.51 [0.13, 0.99] | -0.51 [-0.99, -0.13] |
| rarest_gap_idf | 0.000 [0.000, 0.000] | 0.46 [0.01, 1.11] | -0.24 [-0.70, +0.00] |
| title_escape | 0.000 [0.000, 0.000] | 0.00 [0.00, 0.00] | +0.00 [+0.00, +0.00] |
| ce_max | 0.002 [0.000, 0.005] | 0.57 [0.03, 1.30] | -0.24 [-0.70, +0.00] |
| ce_drop | 0.000 [0.000, 0.000] | 0.53 [0.00, 1.28] | -0.43 [-1.06, +0.00] |

Gates fitted on all dev questions (the frozen candidates):

- tier 0, threshold: gap_idf_share above 0.7372
- tier 0, logistic: logistic +0.17*z(gap_idf_share) -1.11*z(n_content_words) -0.46*z(top_cover) +0.40*z(gap_is_name) -0.49 > 2.687
- tier 0+2, threshold: ce_drop below -4.7873
- tier 0+2, logistic: logistic -0.33*z(ce_max) +0.37*z(gap_is_name) -1.05*z(n_content_words) +0.54*z(rarest_gap_idf) -0.56 > 2.013

Probes by kind, chosen gate (share absent / share weak):

- tier 0, off: absent 0.478 [0.334, 0.626], weak 0.336 [0.201, 0.474]
- tier 0, pers: absent 0.336 [0.223, 0.458], weak 0.391 [0.283, 0.497]
- tier 0+2, off: absent 0.401 [0.245, 0.566], weak 0.390 [0.245, 0.535]
- tier 0+2, pers: absent 0.237 [0.152, 0.344], weak 0.495 [0.383, 0.600]

### bge-small: each feature alone, no fitting

AUC of the better direction over the questions with a hit and a value. `d_emb` and `ce_drop` exist only when the question has a gap.

| feature | AUC | `_abs` fires when | `_abs` rows | answerable rows |
|---|---|---|---|---|
| gap_idf_share | 0.629 | above | 24 | 438 |
| n_gaps | 0.572 | above | 24 | 438 |
| gap_is_name | 0.603 | above | 24 | 438 |
| n_content_words | 0.675 | below | 24 | 438 |
| top_cover | 0.572 | below | 24 | 438 |
| top_score | 0.677 | below | 24 | 438 |
| rarest_gap_idf | 0.623 | above | 24 | 438 |
| title_escape | 0.598 | below | 24 | 438 |
| d_emb | 0.520 | below | 15 | 179 |
| ce_max | 0.624 | below | 24 | 438 |
| ce_drop | 0.609 | below | 15 | 179 |

### bge-small, budget counts the answerable questions with no hit (as specified)

500 questions (30 `_abs`). Cross-validated: 5 folds, 20 repeats. Each cell is the point value and its 95% bootstrap interval. `_abs` absent and flagged: share of the `_abs` questions. False-absent and weak: share of the answerable ones, in percent. Delta R_any@10: effective minus plain, in points.

| tier | gate | `_abs` absent | `_abs` flagged | effective R_any@10 | delta R_any@10 (pt) | false-absent (%) | of it, added by the gate (%) | weak on answerable (%) | probes absent | probes absent or weak |
|---|---|---|---|---|---|---|---|---|---|---|
| today | Empty, weak_word | 0.200 [0.067, 0.333] | 0.267 [0.133, 0.433] | 0.923 [0.898, 0.947] | +0.00 [+0.00, +0.00] | 6.81 [4.68, 9.15] | 0 | - | - | - |
| 0 | Empty only, weak0 flag | 0.200 [0.067, 0.333] | 0.300 [0.133, 0.467] | 0.923 [0.898, 0.947] | +0.00 [+0.00, +0.00] | 6.81 [4.68, 9.15] | 0 | 6.60 [4.47, 8.94] | - | - |
| 0 | threshold (chosen) | 0.200 [0.067, 0.333] | 0.300 [0.133, 0.467] | 0.922 [0.897, 0.945] | -0.18 [-0.48, -0.02] | 6.99 [4.77, 9.38] | 0.18 [0.02, 0.48] | 6.57 [4.44, 8.90] | 0.722 [0.616, 0.817] | 0.843 [0.776, 0.904] |
| 0 | logistic | 0.262 [0.127, 0.412] | 0.352 [0.198, 0.517] | 0.922 [0.897, 0.945] | -0.17 [-0.38, -0.03] | 6.98 [4.80, 9.37] | 0.17 [0.03, 0.38] | 6.46 [4.30, 8.76] | 0.782 [0.678, 0.876] | 0.866 [0.796, 0.927] |
| 0+1 | threshold (chosen) | 0.200 [0.067, 0.333] | 0.300 [0.133, 0.467] | 0.921 [0.897, 0.945] | -0.21 [-0.51, -0.04] | 7.02 [4.81, 9.40] | 0.21 [0.04, 0.51] | 6.55 [4.41, 8.88] | 0.722 [0.616, 0.817] | 0.843 [0.776, 0.904] |
| 0+1 | logistic | 0.260 [0.125, 0.408] | 0.350 [0.197, 0.515] | 0.922 [0.897, 0.945] | -0.18 [-0.39, -0.03] | 6.99 [4.81, 9.37] | 0.18 [0.03, 0.39] | 6.45 [4.30, 8.74] | 0.782 [0.678, 0.876] | 0.866 [0.796, 0.927] |
| 0+1+2 | threshold (chosen) | 0.200 [0.067, 0.333] | 0.300 [0.133, 0.467] | 0.920 [0.895, 0.943] | -0.33 [-0.63, -0.13] | 7.15 [4.95, 9.53] | 0.34 [0.14, 0.64] | 6.53 [4.40, 8.85] | 0.722 [0.616, 0.817] | 0.843 [0.776, 0.904] |
| 0+1+2 | logistic | 0.260 [0.127, 0.408] | 0.352 [0.198, 0.517] | 0.922 [0.897, 0.945] | -0.17 [-0.36, -0.03] | 6.98 [4.80, 9.36] | 0.17 [0.03, 0.36] | 6.46 [4.32, 8.76] | 0.782 [0.678, 0.876] | 0.866 [0.796, 0.927] |
| 0+1+2+3 | local 2B model | not run | not run | not run | not run | not run | not run | not run | not run | not run |

Plain R_any@10 on answerable questions (the gold session is in the top 10): 0.923 [0.898, 0.947]. Answerable questions with no hit at all (absent with no gate, today): 6.81 [4.68, 9.15] percent.

Paired differences of the `_abs` absent share (a share of the `_abs` questions; point and 95% interval):

- tier 0, logistic minus threshold: +0.062 [+0.010, +0.127] (a logistic is chosen only at +0.10 or more).
- tier 0+1, logistic minus threshold: +0.060 [+0.010, +0.125] (a logistic is chosen only at +0.10 or more).
- tier 0+1 minus the tier before, chosen gates: +0.000 [+0.000, +0.000].
- tier 0+1+2, logistic minus threshold: +0.060 [+0.012, +0.123] (a logistic is chosen only at +0.10 or more).
- tier 0+1+2 minus the tier before, chosen gates: +0.000 [+0.000, +0.000].

Each feature alone (best direction per fold, false-absent budget 0.5%):

| feature | `_abs` absent | false-absent (%) | delta R_any@10 (pt) |
|---|---|---|---|
| gap_idf_share | 0.200 [0.067, 0.333] | 7.07 [4.89, 9.42] | -0.27 [-0.74, +0.00] |
| n_gaps | 0.200 [0.067, 0.333] | 7.05 [4.89, 9.40] | -0.24 [-0.70, -0.01] |
| gap_is_name | 0.200 [0.067, 0.333] | 6.81 [4.68, 9.15] | +0.00 [+0.00, +0.00] |
| n_content_words | 0.200 [0.067, 0.333] | 6.81 [4.68, 9.15] | +0.00 [+0.00, +0.00] |
| top_cover | 0.200 [0.067, 0.333] | 7.03 [4.89, 9.38] | -0.22 [-0.67, +0.00] |
| top_score | 0.200 [0.067, 0.333] | 7.06 [4.89, 9.45] | -0.26 [-0.72, +0.00] |
| rarest_gap_idf | 0.200 [0.067, 0.333] | 7.05 [4.89, 9.43] | -0.24 [-0.70, +0.00] |
| title_escape | 0.200 [0.067, 0.333] | 6.81 [4.68, 9.15] | +0.00 [+0.00, +0.00] |
| d_emb | 0.200 [0.067, 0.333] | 7.13 [4.93, 9.50] | -0.32 [-0.69, -0.05] |
| ce_max | 0.200 [0.067, 0.333] | 7.12 [4.90, 9.50] | -0.30 [-0.81, -0.01] |
| ce_drop | 0.200 [0.067, 0.333] | 7.22 [4.98, 9.67] | -0.32 [-0.81, -0.03] |

Gates fitted on all dev questions (the frozen candidates):

- tier 0, threshold: top_score below 0.2570
- tier 0, logistic: logistic -0.15*z(top_score) -1.30*z(n_content_words) +0.45*z(rarest_gap_idf) +0.41*z(gap_is_name) -0.62 > 2.578
- tier 0+1, threshold: top_score below 0.2570
- tier 0+1, logistic: logistic -0.15*z(top_score) -1.30*z(n_content_words) +0.45*z(rarest_gap_idf) +0.41*z(gap_is_name) -0.62 > 2.578
- tier 0+1+2, threshold: top_score below 0.2570
- tier 0+1+2, logistic: logistic -0.15*z(top_score) -1.30*z(n_content_words) +0.45*z(rarest_gap_idf) +0.41*z(gap_is_name) -0.62 > 2.578

Probes by kind, chosen gate (share absent / share weak):

- tier 0, off: absent 0.845 [0.764, 0.918], weak 0.052 [0.017, 0.096]
- tier 0, pers: absent 0.598 [0.426, 0.763], weak 0.192 [0.101, 0.294]
- tier 0+1, off: absent 0.845 [0.764, 0.918], weak 0.052 [0.017, 0.096]
- tier 0+1, pers: absent 0.598 [0.426, 0.763], weak 0.192 [0.101, 0.294]
- tier 0+1+2, off: absent 0.845 [0.764, 0.918], weak 0.052 [0.017, 0.096]
- tier 0+1+2, pers: absent 0.598 [0.426, 0.763], weak 0.192 [0.101, 0.294]

### bge-small, budget counts only what the gate adds (questions with no hit are free)

500 questions (30 `_abs`). Cross-validated: 5 folds, 20 repeats. Each cell is the point value and its 95% bootstrap interval. `_abs` absent and flagged: share of the `_abs` questions. False-absent and weak: share of the answerable ones, in percent. Delta R_any@10: effective minus plain, in points.

| tier | gate | `_abs` absent | `_abs` flagged | effective R_any@10 | delta R_any@10 (pt) | false-absent (%) | of it, added by the gate (%) | weak on answerable (%) | probes absent | probes absent or weak |
|---|---|---|---|---|---|---|---|---|---|---|
| today | Empty, weak_word | 0.200 [0.067, 0.333] | 0.267 [0.133, 0.433] | 0.923 [0.898, 0.947] | +0.00 [+0.00, +0.00] | 6.81 [4.68, 9.15] | 0 | - | - | - |
| 0 | Empty only, weak0 flag | 0.200 [0.067, 0.333] | 0.300 [0.133, 0.467] | 0.923 [0.898, 0.947] | +0.00 [+0.00, +0.00] | 6.81 [4.68, 9.15] | 0 | 6.60 [4.47, 8.94] | - | - |
| 0 | threshold (chosen) | 0.200 [0.067, 0.333] | 0.300 [0.133, 0.467] | 0.919 [0.894, 0.942] | -0.44 [-0.81, -0.15] | 7.24 [5.04, 9.63] | 0.44 [0.15, 0.81] | 6.41 [4.26, 8.69] | 0.727 [0.624, 0.821] | 0.845 [0.778, 0.904] |
| 0 | logistic | 0.298 [0.162, 0.447] | 0.387 [0.235, 0.547] | 0.919 [0.895, 0.943] | -0.39 [-0.79, -0.10] | 7.20 [4.98, 9.60] | 0.39 [0.10, 0.79] | 6.29 [4.16, 8.53] | 0.795 [0.694, 0.885] | 0.875 [0.806, 0.934] |
| 0+1 | threshold (chosen) | 0.202 [0.068, 0.338] | 0.302 [0.137, 0.468] | 0.917 [0.892, 0.940] | -0.63 [-1.06, -0.28] | 7.44 [5.22, 9.82] | 0.63 [0.28, 1.06] | 6.31 [4.17, 8.54] | 0.727 [0.624, 0.821] | 0.845 [0.778, 0.904] |
| 0+1 | logistic | 0.300 [0.163, 0.448] | 0.388 [0.235, 0.547] | 0.919 [0.895, 0.943] | -0.39 [-0.79, -0.10] | 7.20 [4.98, 9.60] | 0.39 [0.10, 0.79] | 6.29 [4.16, 8.53] | 0.795 [0.694, 0.885] | 0.875 [0.806, 0.934] |
| 0+1+2 | threshold (chosen) | 0.200 [0.067, 0.333] | 0.300 [0.133, 0.467] | 0.913 [0.888, 0.936] | -1.05 [-1.63, -0.56] | 7.90 [5.69, 10.30] | 1.10 [0.60, 1.67] | 6.23 [4.13, 8.45] | 0.716 [0.608, 0.813] | 0.841 [0.772, 0.903] |
| 0+1+2 | logistic | 0.298 [0.162, 0.445] | 0.387 [0.233, 0.545] | 0.919 [0.895, 0.943] | -0.39 [-0.76, -0.12] | 7.20 [4.99, 9.61] | 0.39 [0.12, 0.76] | 6.31 [4.18, 8.56] | 0.795 [0.694, 0.885] | 0.875 [0.806, 0.934] |
| 0+1+2+3 | local 2B model | not run | not run | not run | not run | not run | not run | not run | not run | not run |

Plain R_any@10 on answerable questions (the gold session is in the top 10): 0.923 [0.898, 0.947]. Answerable questions with no hit at all (absent with no gate, today): 6.81 [4.68, 9.15] percent.

Paired differences of the `_abs` absent share (a share of the `_abs` questions; point and 95% interval):

- tier 0, logistic minus threshold: +0.098 [+0.032, +0.175] (a logistic is chosen only at +0.10 or more).
- tier 0+1, logistic minus threshold: +0.098 [+0.032, +0.177] (a logistic is chosen only at +0.10 or more).
- tier 0+1 minus the tier before, chosen gates: +0.002 [+0.000, +0.005].
- tier 0+1+2, logistic minus threshold: +0.098 [+0.032, +0.175] (a logistic is chosen only at +0.10 or more).
- tier 0+1+2 minus the tier before, chosen gates: -0.002 [-0.005, +0.000].

Each feature alone (best direction per fold, false-absent budget 0.5%):

| feature | `_abs` absent | false-absent (%) | delta R_any@10 (pt) |
|---|---|---|---|
| gap_idf_share | 0.203 [0.070, 0.343] | 7.30 [5.01, 9.69] | -0.49 [-1.17, -0.01] |
| n_gaps | 0.200 [0.067, 0.333] | 7.12 [4.91, 9.50] | -0.31 [-0.82, -0.03] |
| gap_is_name | 0.200 [0.067, 0.333] | 6.81 [4.68, 9.15] | +0.00 [+0.00, +0.00] |
| n_content_words | 0.200 [0.067, 0.333] | 6.84 [4.70, 9.19] | -0.03 [-0.07, +0.00] |
| top_cover | 0.200 [0.067, 0.333] | 7.38 [5.10, 9.84] | -0.57 [-1.28, -0.05] |
| top_score | 0.200 [0.067, 0.333] | 7.34 [5.11, 9.79] | -0.50 [-1.21, +0.00] |
| rarest_gap_idf | 0.200 [0.067, 0.333] | 7.35 [5.13, 9.73] | -0.54 [-1.22, -0.05] |
| title_escape | 0.200 [0.067, 0.333] | 6.81 [4.68, 9.15] | +0.00 [+0.00, +0.00] |
| d_emb | 0.202 [0.068, 0.338] | 7.44 [5.19, 9.88] | -0.63 [-1.22, -0.17] |
| ce_max | 0.200 [0.067, 0.333] | 7.50 [5.23, 9.91] | -0.62 [-1.32, -0.11] |
| ce_drop | 0.200 [0.067, 0.333] | 7.62 [5.33, 10.05] | -0.63 [-1.30, -0.12] |

Gates fitted on all dev questions (the frozen candidates):

- tier 0, threshold: top_score below 0.2920
- tier 0, logistic: logistic -0.15*z(top_score) -1.30*z(n_content_words) +0.45*z(rarest_gap_idf) +0.41*z(gap_is_name) -0.62 > 1.822
- tier 0+1, threshold: top_score below 0.2920
- tier 0+1, logistic: logistic -0.15*z(top_score) -1.30*z(n_content_words) +0.45*z(rarest_gap_idf) +0.41*z(gap_is_name) -0.62 > 1.822
- tier 0+1+2, threshold: ce_drop above 2.5888
- tier 0+1+2, logistic: logistic -0.15*z(top_score) -1.30*z(n_content_words) +0.45*z(rarest_gap_idf) +0.41*z(gap_is_name) -0.62 > 1.822

Probes by kind, chosen gate (share absent / share weak):

- tier 0, off: absent 0.847 [0.766, 0.919], weak 0.050 [0.017, 0.092]
- tier 0, pers: absent 0.607 [0.438, 0.770], weak 0.185 [0.096, 0.287]
- tier 0+1, off: absent 0.847 [0.766, 0.919], weak 0.050 [0.017, 0.092]
- tier 0+1, pers: absent 0.607 [0.438, 0.770], weak 0.185 [0.096, 0.287]
- tier 0+1+2, off: absent 0.842 [0.760, 0.917], weak 0.054 [0.017, 0.101]
- tier 0+1+2, pers: absent 0.591 [0.415, 0.761], weak 0.196 [0.105, 0.298]

## Not measured here

- Latency (plan §5 item 5, p50 and p95 on a 10k-note vault with and without each tier): a separate run. Slot: pending. Informal only, not a measurement: one cross-encoder call over 3 chunks of 256 tokens took 0.3 to 0.8 s on a busy 16-thread box with 1 to 4 threads.
- Tier 3 (local 2B model): `bench_abstain.py --llm` exists and was not run.
- Guards (lifecycle absence, MemLife S5) and LoCoMo: LoCoMo is scored once with `abstain_fit.py --frozen`, after the thresholds are frozen. Slot: pending.

