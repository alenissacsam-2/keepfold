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

## E-ABS and E-IND: feature groups against the tier-0 logistic (27 Dec 2026)

Pre-registered in `docs/benchmarks/prereg/E-ABS.md` at commit `86449189` (the feature groups, the two hit-list conditions, the CV protocol, every kill bar and the expected results, written before any score was read; a later commit, `aad3bc81`, only took a drive path out of the file for the privacy scan). Collector: `scripts/bench_abstain.py` with `scripts/abstain_features.py`; fit and bars: `scripts/abstain_study.py` (5 x 20 grouped CV, 10,000 paired draws, as above). Rows: `lme.jsonl` and `lme-1of4.jsonl` (the LongMemEval questions with the English and dated power rows asked of their own vaults), `power.jsonl` (the 150 Indic no-answer questions) and `bench.jsonl` (the bench fixture, 692 + 220 answerable and 170 no-answer questions), SHA-256 `d87d7152...`, `934fde63...`, `f7375862...` and `75fc62d3...` (first 8 hex digits). Models: words only (bm25), Fast (bge-small) and Best (EmbeddingGemma 2), each hit list with the rare-word pin off and on (`/rareB`); Best only on the bench and the Indic power set, not on LongMemEval.

**What differs from the pre-registration (all forced by machine time, none chosen after a score):**

- **LongMemEval ran on 179 of the 500 questions, not 500.** One pass took 45 to 145 s per haystack on a box shared with other benches (about 100 s on average); the 470 would have taken 12 hours. I ran the 30 official `_abs` questions and the haystacks of the 200 English entity-swap items first (their source questions are the answerable rows), so the answerable denominator is **149 questions, not 470**. At 149, one false-absent is 0.67%: the held-out line "point <= 0.5%" can pass only at zero false-absents, and an interval bound is near 2.5% even for the best gate. Every false-absent figure below is a lower-power estimate than the 470 one in the tables above (tier 0 on words only read 0.46% on 470 and reads 0.94% here).
- The 40 probes of the older tables were not run (`--no-probes`).
- Best (`gemma2`) on LongMemEval and the English power set: not run, as pre-registered (CPU cost).
- **T3 (a local 2B model over the top-3 passages): not run.** No Ollama or OpenAI-compatible endpoint was serving at the start or the end of the run (checked on ports 11434 and 1234, nothing started or installed).
- **Timing was measured on a loaded machine** (two other benches and test suites ran), per question inside the collector.

### Verdict: nothing clears E-ABS, nothing clears E-IND; no gate ships

- **E-ABS fails on every group, on every hit list.** The paired gain over tier 0 on the 200 English power items has a lower bound far under +0.08: the best is QPP on words only at +0.027 [+0.018], and on Fast no group beats tier 0 (QPP +0.004, ERAS -0.004, familiarity -0.217, cross-encoder -0.200, P-ENT -0.366). The held-out false-absent point is over 0.5% for every group, tier 0 included (0.94% words only, 1.04% Fast). The official-30 point is over today's bar for tier 0 (0.108 words only against 0.053; 0.400 on Fast against 0.200), but on Fast the total false-absent (6.41%) is above today's (5.37%).
- **Expected against measured.** QPP "fails" (expected): each of its numbers is a weak feature (AUC 0.51 to 0.60) and the group gains at most +0.027. P-ENT "passes" (expected) did **not**: `pent_cover` is the strongest single feature of the study (AUC 0.87 words only, 0.86 Fast and 0.86 with the pin) and `pent_missing_name` is next (0.83), but at the 0.5% false-absent budget a cut that clears the answerable questions fires on little (a guess at why, not measured: many answerable questions have their answer in a passage other than the top chunk, so their cover is low too); fitted, the P-ENT group is no better than tier 0 and on Fast far worse. ERAS ties tier 0 (expected). T3 has no number.
- **P-ENT and ERAS cost.** P-ENT's own work (spans and windows, rare terms apart in `t_rare_ms`) read a median of 2.8 to 3.5 ms and a p95 of 13 to 34 ms in these rows, against the bar of p95 <= 2 ms on the prime path: not met here, on a loaded box (a quiet-box microbenchmark of the function alone, 60 LongMemEval questions, warm cache, read a median of 0.9 ms and a p95 of 1.3 ms; that is not a measurement of the bar, which asks for the prime path). ERAS read a median of 34 to 51 ms and a p95 of about 190 to 206 ms over the triggered questions (bar 40 ms): not met.
- **E-IND fails.** On Best the best group (familiarity cuts, or the combined group) abstains on 0.724 of the 150 + 24 Indic no-answer questions against 0.534 for Empty alone: a paired gain of +0.189 with a lower bound of +0.133, under the +0.30 bar; **0 of the official 24** are abstained (bar: 8); the effective nDCG change is -0.0018 [-0.0053] pooled (bar: lower bound >= -0.005; missed by 0.0003) but the per-language point guard fails (worst: Gujarati -0.042, Sindhi -0.053 for tier 0), and the held-out false-absent is 0.58% [UB 1.20%] against 0.5% [1.0%]. Fast and words only read the same way: gains of +0.01 to +0.03 over Empty alone. The pre-registered doubt held: the Indic no-answer items have their evidence taken out, not swapped, so their content words sit in other sessions and a lexical gate sees a covered question.
- **Joint (rare-word pin + gate): not cleared, reported for the owner.** The pin brings the answerable no-hit share from 5.37% down to 2.01% (the pin's gain, as E-RARE found), while the official-30 Empty falls from 6 to 1. A gate restores it: today's tier-0 logistic fitted on the pinned lists marks 7.4 of the 30 official questions absent (count line: pass, floor 5; today 6), with a total false-absent of 2.85% against 5.37% today and the English power set at 0.453 against 0.160. So on this sample the pin plus the tier-0 gate does more than today on both numbers. It fails the pre-registered reading only because the gate-added false-absent (0.84% [UB 2.28%]) cannot be resolved below the 0.5% / 1.0% lines with 149 answerable questions, and because the two E-RARE retrieval lines (bench rare-slice gain, the Punjabi guard) failed in E-RARE and no gate changes them. `RARE_ARM` stays `"off"`; nothing ships, and tier 0 is not product code today (`weak_word` is the shipped label), so the joint is a candidate for a full 470-question run, not a result.
- **Not run, and what would change it:** the 321 LongMemEval answerable questions that were not run would tighten every false-absent figure (about 3 more hours of one shared bench lock for 125 haystacks per shard); a gate fitted on 470 may pass the false-absent lines the 149 cannot.

### Tables

#### English pool, bm25, scope `total`

| group | gate | official-30 absent | English 200 absent | gain over tier 0 [LB, Bonf. LB] | held-out false-absent % [UB] | total false-absent % | FA pt / UB / gain / official / vs today |
|---|---|---|---|---|---|---|---|
| tier0 | logistic | 0.108 | 0.229 | +0.000 [+0.000, +0.000] | 0.94 [2.55] | 0.94 | FAIL / FAIL / FAIL / pass / FAIL |
| ce | threshold | 0.022 | 0.164 | -0.065 [-0.130, -0.158] | 0.74 [2.15] | 0.74 | FAIL / FAIL / FAIL / FAIL / FAIL |
| fam | logistic | 0.110 | 0.237 | +0.007 [+0.004, +0.003] | 0.94 [2.55] | 0.94 | FAIL / FAIL / FAIL / pass / FAIL |
| qpp | logistic | 0.125 | 0.257 | +0.027 [+0.018, +0.015] | 0.97 [2.58] | 0.97 | FAIL / FAIL / FAIL / pass / FAIL |
| pent | logistic | 0.085 | 0.223 | -0.006 [-0.059, -0.079] | 0.84 [2.35] | 0.84 | FAIL / FAIL / FAIL / pass / FAIL |
| combo | logistic | 0.067 | 0.213 | -0.017 [-0.070, -0.088] | 0.87 [2.35] | 0.87 | FAIL / FAIL / FAIL / pass / FAIL |

Today's lists (Empty alone): official-30 0.000, English 200 0.005, answerable no-hit 0.00%.

Winner (every line): none.

| group | dated no-answer (40) absent |
|---|---|
| tier0 | 0.175 |
| ce | 0.075 |
| fam | 0.175 |
| qpp | 0.175 |
| pent | 0.000 |
| combo | 0.000 |

- `t_pent_ms`: median 3.53 ms, p95 33.61 ms over 379 questions (bar 2.0 ms).

| feature | AUC | `_abs` fires when | `_abs` rows | answerable rows |
|---|---|---|---|---|
| ce_max | 0.714 | below | 229 | 149 |
| ce_drop | 0.768 | below | 184 | 53 |
| fok_level | 0.521 | below | 229 | 149 |
| nqc_10 | 0.598 | below | 221 | 141 |
| wig_10 | 0.533 | above | 192 | 122 |
| smv_10 | 0.595 | below | 221 | 141 |
| pot_margin | 0.534 | below | 221 | 141 |
| med_mad_z | 0.601 | below | 192 | 122 |
| pent_cover | 0.869 | below | 229 | 149 |
| pent_rare | 0.558 | below | 224 | 149 |
| pent_missing_name | 0.834 | above | 229 | 149 |

#### English pool, bge-small, scope `gate`

| group | gate | official-30 absent | English 200 absent | gain over tier 0 [LB, Bonf. LB] | held-out false-absent % [UB] | total false-absent % | FA pt / UB / gain / official / vs today |
|---|---|---|---|---|---|---|---|
| tier0 | logistic | 0.400 | 0.563 | +0.000 [+0.000, +0.000] | 1.04 [2.58] | 6.41 | FAIL / FAIL / FAIL / pass / FAIL |
| ce | threshold | 0.235 | 0.363 | -0.200 [-0.269, -0.293] | 0.77 [2.21] | 6.14 | FAIL / FAIL / FAIL / pass / FAIL |
| fam | logistic | 0.290 | 0.346 | -0.217 [-0.264, -0.279] | 1.11 [2.82] | 6.48 | FAIL / FAIL / FAIL / pass / FAIL |
| qpp | logistic | 0.400 | 0.567 | +0.004 [-0.001, -0.002] | 1.34 [2.99] | 6.71 | FAIL / FAIL / FAIL / pass / FAIL |
| pent | threshold | 0.230 | 0.197 | -0.366 [-0.430, -0.453] | 0.74 [2.15] | 6.11 | FAIL / FAIL / FAIL / pass / FAIL |
| eras | logistic | 0.393 | 0.559 | -0.004 [-0.007, -0.007] | 1.11 [2.65] | 6.48 | FAIL / FAIL / FAIL / pass / FAIL |
| combo | logistic | 0.288 | 0.373 | -0.190 [-0.245, -0.264] | 1.21 [2.92] | 6.58 | FAIL / FAIL / FAIL / pass / FAIL |

Today's lists (Empty alone): official-30 0.200, English 200 0.160, answerable no-hit 5.37%.

Winner (every line): none.

| group | dated no-answer (40) absent |
|---|---|
| tier0 | 0.700 |
| ce | 0.350 |
| fam | 0.275 |
| qpp | 0.700 |
| pent | 0.250 |
| eras | 0.700 |
| combo | 0.175 |

- `t_pent_ms`: median 2.91 ms, p95 13.07 ms over 379 questions (bar 2.0 ms).
- `t_eras_ms`: median 50.51 ms, p95 205.78 ms over 189 questions (bar 40.0 ms).

| feature | AUC | `_abs` fires when | `_abs` rows | answerable rows |
|---|---|---|---|---|
| ce_max | 0.688 | below | 192 | 141 |
| ce_drop | 0.780 | below | 152 | 47 |
| fam_top_all | 0.662 | below | 192 | 141 |
| fam_gap_all | 0.679 | below | 192 | 141 |
| fok_level | 0.513 | below | 192 | 141 |
| nqc_10 | 0.533 | above | 192 | 141 |
| wig_10 | 0.568 | below | 192 | 141 |
| smv_10 | 0.526 | above | 192 | 141 |
| pot_margin | 0.511 | above | 192 | 141 |
| med_mad_z | 0.510 | above | 192 | 141 |
| pent_cover | 0.864 | below | 192 | 141 |
| pent_rare | 0.547 | below | 189 | 141 |
| pent_missing_name | 0.838 | above | 192 | 141 |
| v_perp_e | 0.751 | above | 143 | 46 |

#### English pool, bge-small/rareB, scope `gate`

| group | gate | official-30 absent | English 200 absent | gain over tier 0 [LB, Bonf. LB] | held-out false-absent % [UB] | total false-absent % | FA pt / UB / gain / official / vs today |
|---|---|---|---|---|---|---|---|
| tier0 | logistic | 0.248 | 0.453 | +0.000 [+0.000, +0.000] | 0.84 [2.28] | 2.85 | FAIL / FAIL / FAIL / pass / pass |
| ce | threshold | 0.068 | 0.253 | -0.200 [-0.271, -0.295] | 0.77 [2.21] | 2.79 | FAIL / FAIL / FAIL / FAIL / pass |
| fam | logistic | 0.145 | 0.282 | -0.171 [-0.208, -0.222] | 1.07 [2.75] | 3.09 | FAIL / FAIL / FAIL / FAIL / pass |
| qpp | logistic | 0.250 | 0.460 | +0.007 [-0.001, -0.004] | 0.91 [2.45] | 2.92 | FAIL / FAIL / FAIL / pass / pass |
| pent | logistic | 0.152 | 0.311 | -0.142 [-0.198, -0.215] | 0.84 [2.32] | 2.85 | FAIL / FAIL / FAIL / FAIL / pass |
| eras | logistic | 0.235 | 0.435 | -0.019 [-0.028, -0.032] | 1.01 [2.45] | 3.02 | FAIL / FAIL / FAIL / pass / pass |
| combo | logistic | 0.150 | 0.359 | -0.093 [-0.145, -0.163] | 1.54 [3.49] | 3.56 | FAIL / FAIL / FAIL / FAIL / pass |

Today's lists (Empty alone): official-30 0.033, English 200 0.045, answerable no-hit 2.01%.

Winner (every line): none.

Joint (pin on + gate): answerable no-hit 2.01% against 5.37% today (pass).

| group | official-30 absent (count; today 6, floor 5) | count line | every English-pool line | joint |
|---|---|---|---|---|
| tier0 | 7.4 | pass | FAIL | FAIL |
| ce | 2.0 | FAIL | FAIL | FAIL |
| fam | 4.3 | FAIL | FAIL | FAIL |
| qpp | 7.5 | pass | FAIL | FAIL |
| pent | 4.6 | FAIL | FAIL | FAIL |
| eras | 7.1 | pass | FAIL | FAIL |
| combo | 4.5 | FAIL | FAIL | FAIL |

| group | dated no-answer (40) absent |
|---|---|
| tier0 | 0.500 |
| ce | 0.225 |
| fam | 0.175 |
| qpp | 0.500 |
| pent | 0.050 |
| eras | 0.500 |
| combo | 0.375 |

- `t_pent_ms`: median 2.76 ms, p95 15.99 ms over 379 questions (bar 2.0 ms).
- `t_eras_ms`: median 33.89 ms, p95 191.21 ms over 217 questions (bar 40.0 ms).

| feature | AUC | `_abs` fires when | `_abs` rows | answerable rows |
|---|---|---|---|---|
| ce_max | 0.701 | below | 220 | 146 |
| ce_drop | 0.757 | below | 176 | 51 |
| fam_top_all | 0.681 | below | 220 | 146 |
| fam_gap_all | 0.689 | below | 220 | 146 |
| fok_level | 0.512 | below | 220 | 146 |
| nqc_10 | 0.515 | below | 220 | 146 |
| wig_10 | 0.592 | below | 220 | 146 |
| smv_10 | 0.520 | below | 220 | 146 |
| pot_margin | 0.513 | above | 220 | 146 |
| med_mad_z | 0.525 | below | 220 | 146 |
| pent_cover | 0.855 | below | 220 | 146 |
| pent_rare | 0.560 | below | 217 | 146 |
| pent_missing_name | 0.822 | above | 220 | 146 |
| v_perp_e | 0.751 | above | 167 | 50 |

#### Indic pool, bm25

| group | gate | 150+24 absent (today) | gain over today [LB] | official-24 (today) | nDCG change [LB] | worst language | Holm rejects | held-out FA % [UB] | gain / 8 of 24 / nDCG / guard / Holm / FA pt / FA UB |
|---|---|---|---|---|---|---|---|---|---|
| tier0 | threshold | 0.495 (0.483) | +0.013 [+0.007] | 0.0 (0) | -0.0020 [-0.0049] | kok -0.0375 | none | 0.39 [0.76] | FAIL / FAIL / pass / FAIL / pass / pass / pass |
| fam | threshold | 0.496 (0.483) | +0.013 [+0.007] | 0.0 (0) | -0.0020 [-0.0051] | kok -0.0375 | none | 0.41 [0.78] | FAIL / FAIL / FAIL / FAIL / pass / pass / pass |
| qpp | threshold | 0.495 (0.483) | +0.012 [+0.007] | 0.0 (0) | -0.0019 [-0.0049] | kok -0.0375 | none | 0.45 [0.82] | FAIL / FAIL / pass / FAIL / pass / pass / pass |
| pent | threshold | 0.495 (0.483) | +0.013 [+0.007] | 0.0 (0) | -0.0020 [-0.0049] | kok -0.0375 | none | 0.39 [0.76] | FAIL / FAIL / pass / FAIL / pass / pass / pass |
| combo | threshold | 0.495 (0.483) | +0.012 [+0.007] | 0.0 (0) | -0.0020 [-0.0050] | kok -0.0375 | none | 0.46 [0.83] | FAIL / FAIL / pass / FAIL / pass / pass / pass |

#### Indic pool, bge-small

| group | gate | 150+24 absent (today) | gain over today [LB] | official-24 (today) | nDCG change [LB] | worst language | Holm rejects | held-out FA % [UB] | gain / 8 of 24 / nDCG / guard / Holm / FA pt / FA UB |
|---|---|---|---|---|---|---|---|---|---|
| tier0 | threshold | 0.639 (0.609) | +0.029 [+0.015] | 3.0 (3) | -0.0040 [-0.0088] | kok -0.0425 | none | 0.72 [1.40] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| fam | threshold | 0.637 (0.609) | +0.028 [+0.014] | 3.0 (3) | -0.0046 [-0.0095] | kok -0.0425 | none | 0.88 [1.56] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| qpp | threshold | 0.637 (0.609) | +0.028 [+0.014] | 3.0 (3) | -0.0046 [-0.0095] | kok -0.0425 | none | 0.82 [1.51] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| pent | threshold | 0.639 (0.609) | +0.029 [+0.015] | 3.0 (3) | -0.0040 [-0.0088] | kok -0.0425 | none | 0.72 [1.40] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| eras | threshold | 0.630 (0.609) | +0.021 [+0.011] | 3.0 (3) | -0.0039 [-0.0081] | kok -0.0400 | none | 0.87 [1.51] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| combo | threshold | 0.631 (0.609) | +0.022 [+0.011] | 3.0 (3) | -0.0044 [-0.0091] | kok -0.0425 | none | 0.93 [1.60] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |

#### Indic pool, bge-small/rareB

| group | gate | 150+24 absent (today) | gain over today [LB] | official-24 (today) | nDCG change [LB] | worst language | Holm rejects | held-out FA % [UB] | gain / 8 of 24 / nDCG / guard / Holm / FA pt / FA UB |
|---|---|---|---|---|---|---|---|---|---|
| tier0 | threshold | 0.624 (0.592) | +0.032 [+0.017] | 3.0 (3) | -0.0040 [-0.0088] | kok -0.0425 | none | 0.71 [1.39] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| fam | threshold | 0.624 (0.592) | +0.032 [+0.018] | 3.0 (3) | -0.0055 [-0.0104] | kok -0.0350 | none | 0.96 [1.63] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| qpp | threshold | 0.623 (0.592) | +0.031 [+0.016] | 3.0 (3) | -0.0043 [-0.0092] | kok -0.0425 | none | 0.77 [1.44] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| pent | threshold | 0.624 (0.592) | +0.032 [+0.017] | 3.0 (3) | -0.0040 [-0.0088] | kok -0.0425 | none | 0.71 [1.39] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| eras | threshold | 0.618 (0.592) | +0.026 [+0.014] | 3.0 (3) | -0.0040 [-0.0084] | kok -0.0400 | none | 0.88 [1.52] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| combo | threshold | 0.620 (0.592) | +0.028 [+0.017] | 3.0 (3) | -0.0054 [-0.0100] | kok -0.0350 | none | 1.02 [1.68] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |

#### Indic pool, gemma2

| group | gate | 150+24 absent (today) | gain over today [LB] | official-24 (today) | nDCG change [LB] | worst language | Holm rejects | held-out FA % [UB] | gain / 8 of 24 / nDCG / guard / Holm / FA pt / FA UB |
|---|---|---|---|---|---|---|---|---|---|
| tier0 | threshold | 0.669 (0.534) | +0.134 [+0.087] | 0.0 (0) | -0.0036 [-0.0084] | sd -0.0531 | none | 0.60 [1.22] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| fam | threshold | 0.724 (0.534) | +0.189 [+0.133] | 0.0 (0) | -0.0018 [-0.0053] | gu -0.0417 | none | 0.58 [1.20] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| qpp | threshold | 0.669 (0.534) | +0.134 [+0.087] | 0.0 (0) | -0.0036 [-0.0084] | sd -0.0531 | none | 0.60 [1.22] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| pent | threshold | 0.669 (0.534) | +0.134 [+0.087] | 0.0 (0) | -0.0036 [-0.0084] | sd -0.0531 | none | 0.60 [1.22] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| eras | threshold | 0.669 (0.534) | +0.134 [+0.087] | 0.0 (0) | -0.0036 [-0.0084] | sd -0.0531 | none | 0.60 [1.22] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| combo | threshold | 0.724 (0.534) | +0.189 [+0.133] | 0.0 (0) | -0.0018 [-0.0053] | gu -0.0417 | none | 0.58 [1.20] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |

#### Indic pool, gemma2/rareB

| group | gate | 150+24 absent (today) | gain over today [LB] | official-24 (today) | nDCG change [LB] | worst language | Holm rejects | held-out FA % [UB] | gain / 8 of 24 / nDCG / guard / Holm / FA pt / FA UB |
|---|---|---|---|---|---|---|---|---|---|
| tier0 | threshold | 0.665 (0.534) | +0.130 [+0.083] | 0.0 (0) | -0.0036 [-0.0084] | sd -0.0531 | none | 0.60 [1.22] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| fam | threshold | 0.724 (0.534) | +0.189 [+0.133] | 0.0 (0) | -0.0018 [-0.0053] | gu -0.0417 | none | 0.58 [1.20] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| qpp | threshold | 0.665 (0.534) | +0.130 [+0.083] | 0.0 (0) | -0.0036 [-0.0084] | sd -0.0531 | none | 0.60 [1.22] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| pent | threshold | 0.665 (0.534) | +0.130 [+0.083] | 0.0 (0) | -0.0036 [-0.0084] | sd -0.0531 | none | 0.60 [1.22] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| eras | threshold | 0.665 (0.534) | +0.130 [+0.083] | 0.0 (0) | -0.0036 [-0.0084] | sd -0.0531 | none | 0.60 [1.22] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |
| combo | threshold | 0.724 (0.534) | +0.189 [+0.133] | 0.0 (0) | -0.0018 [-0.0053] | gu -0.0417 | none | 0.58 [1.20] | FAIL / FAIL / FAIL / FAIL / pass / FAIL / FAIL |

T3 (local 2B model): not run (no endpoint serving).

Frozen gates were written to a scratch file only (nothing ships); the coefficients of tier 0 on words only, for the record: `logistic +1.98*z(gap_is_name) -0.79*z(top_cover) -0.44*z(n_gaps) -0.34*z(n_content_words) +0.57 > 3.273`.

## H1 held-out power: partial run, stopped (28 Dec 2026)

Section 0a of `docs/design/v12/SEARCH-SOTA-27DEC.md` asks for the full power run: the 390 items of `scripts/gen_abstain_power.py` (english_abs 200, indic_noans 150, dated_noans 40) collected by `scripts/bench_abstain.py --run power` with the shipped defaults: the words-only and Fast (`bge-small`) modes, the rare-word pin off (no `--rare`), the cross-encoder on. Models were read only from a local folder; nothing was downloaded, and the LongMemEval-S file was read as the source only.

**Outcome: partial. The run was stopped after 71 of 275 vault groups.** About 2 h 20 min of collection gave 103 of 200 English items and 21 of 40 dated items, in both modes (248 rows). The per-group time went from about 75 s to 530 to 650 s as the box filled with other Idle-priority benchmarks and test runs. The remaining 204 groups would have taken more than a day, so the run was stopped and the rows kept. It is resumable: `done_keys` skips every (item, mode) row already written.

- **Indic (150 items): not run.** Groups are ordered by haystack id and the memlife haystacks sort after the English ones, so no Indic row exists yet. Every per-language Indic slice (15 items each) is missing.
- **Official 30 `_abs`: not in this run** (they come from the LongMemEval rows, not from the power sets).
- **Set checks.** `gen_abstain_power.py` regenerated all seven files, and every SHA-256 matched `scripts/abstain_power/MANIFEST.json` (english_abs `8310bfee...`, dated_noans `879341ee...`, indic_noans `0d54ee3b...`, variants `03717400...`, sound_alikes `800aea74...`, homographs `68ee6b50...`, name_traps `eed3e2e4...`). A second run with `--check` matched too.

**Per-slice numbers (partial).** "Catch" is the shipped tier 0 on a no-answer item: no hit at all, or `weak_word`'s rule fires. 95% intervals are percentile bootstrap, 10,000 draws, seed 0.

| slice | mode | n | baseline catch | 95% CI | MDE, gain |
|---|---|---|---|---|---|
| english_abs | bm25 | 103 | 0.379 | [0.291, 0.476] | 0.168 |
| english_abs | bge-small | 103 | 0.437 | [0.340, 0.534] | 0.172 |
| dated_noans | bm25 | 21 | 0.476 | [0.286, 0.667] | 0.383 |
| dated_noans | bge-small | 21 | 0.524 | [0.333, 0.762] | 0.383 |
| indic_noans | both | 0 | not run | not run | not run |

**Minimum detectable effect.** One-sided alpha 0.05 (the E-ABS bars are 95% lower bounds) and power 0.80. The spec does not state a power, so 0.80 is an assumption. The formula is the two-sample approximation `(z_0.95 + z_0.80) x sqrt(2p(1-p)/n)` at the baseline `p`. It treats the candidate and tier 0 as independent samples, so it is conservative: a paired comparison on the same items needs fewer items.

**Reading.** At n = 103 the English slice resolves a gain of about +0.17 unpaired. The E-ABS English bar (lower bound at least +0.08) needs a paired design on more items than this run has. The dated slice (n = 21) resolves only about +0.38. Power for the false-absent bars is not computed here, since this run has no answerable rows. The earlier LongMemEval denominator (149 answerable, above) is the limit: one false-absent is 0.67%.

**To finish (resume on a quiet box).** Run `scripts/bench_abstain.py --run power` with the LongMemEval-S file, `--power-dir scripts/abstain_power`, the default models, and `--models-dir` set to the cross-encoder's cache folder (the one that holds `models--Xenova--ms-marco-MiniLM-L-6-v2`), not to the default `~/.keepfold/models`, which must not be read. The collector reports `power n/275` per group. Then rerun the per-slice table on the completed `power.jsonl`.

**Notes.** The embedding load printed fastembed's "Local file sizes do not match the metadata" warning for `BAAI/bge-small-en-v1.5`; the model loaded from the local folder and nothing was fetched, but the cached files should be checked against the pinned hashes before the full run is trusted. Timing was measured on a loaded box and is not reported.

## H1 held-out power: full run (29 Dec 2026)

The resume of the 28 Dec partial run, finished. `scripts/bench_abstain.py --run power` with the shipped defaults (bm25 and bge-small, rare-word pin off, cross-encoder on), the LongMemEval-S file as the source, `--power-dir scripts/abstain_power`, the cross-encoder read from its cache folder. Nothing was downloaded. The 248 rows of the partial run were kept (`done_keys` skipped them); the collector then wrote the remaining 532 rows.

**Outcome: complete. 275 of 275 vault groups, 780 rows** (390 items x 2 modes: english_abs 200, dated_noans 40, indic_noans 150). Collector wall time 3,778 s on a box that was not loaded by other benches (timing is not a result here). The seven power sets were regenerated with `gen_abstain_power.py` first and `--check` matched every SHA-256 in `scripts/abstain_power/MANIFEST.json`.

**Per-slice catch (tier 0 on a no-answer item).** Catch = no hit at all, or `weak_word`'s rule fires (`has_hits` false, or `weak0` true). 95% intervals are percentile bootstrap on the item indicator, 10,000 draws, `numpy.random.default_rng(0)`. MDE is the section-0 formula, one-sided alpha 0.05, power 0.80 (assumed), `(z_0.95 + z_0.80) x sqrt(2p(1-p)/n)` at the baseline p. Unpaired, so conservative.

| slice | mode | n | catch | 95% CI | MDE, gain |
|---|---|---|---|---|---|
| english_abs | bm25 | 200 | 0.365 | [0.295, 0.430] | 0.120 |
| english_abs | bge-small | 200 | 0.420 | [0.350, 0.490] | 0.123 |
| dated_noans | bm25 | 40 | 0.425 | [0.275, 0.575] | 0.275 |
| dated_noans | bge-small | 40 | 0.450 | [0.300, 0.600] | 0.277 |
| indic hi-deva | bm25 / bge-small | 15 | 1.000 / 1.000 | [1.000, 1.000] | 0.000 (no room) |
| indic hi-roman | bm25 / bge-small | 15 | 1.000 / 1.000 | [1.000, 1.000] | 0.000 (no room) |
| indic ml-mlym | bm25 / bge-small | 15 | 1.000 / 1.000 | [1.000, 1.000] | 0.000 (no room) |
| indic ml-roman | bm25 / bge-small | 15 | 1.000 / 1.000 | [1.000, 1.000] | 0.000 (no room) |
| indic bn | bm25 / bge-small | 15 | 0.733 / 0.867 | [0.467, 0.933] / [0.667, 1.000] | 0.402 / 0.309 |
| indic ur | bm25 / bge-small | 15 | 0.533 / 0.600 | [0.267, 0.800] / [0.333, 0.867] | 0.453 / 0.445 |
| indic mr | bm25 / bge-small | 15 | 0.867 / 0.933 | [0.667, 1.000] / [0.800, 1.000] | 0.309 / 0.226 |
| indic te | bm25 / bge-small | 15 | 0.800 / 0.867 | [0.600, 1.000] / [0.667, 1.000] | 0.363 / 0.309 |
| indic ta | bm25 / bge-small | 15 | 0.867 / 1.000 | [0.667, 1.000] / [1.000, 1.000] | 0.309 / 0.000 (no room) |
| indic ne | bm25 / bge-small | 15 | 0.667 / 0.800 | [0.400, 0.867] / [0.600, 1.000] | 0.428 / 0.363 |
| indic_noans (all) | bm25 | 150 | 0.847 | [0.787, 0.907] | 0.103 |
| indic_noans (all) | bge-small | 150 | 0.907 | [0.860, 0.953] | 0.084 |

**Reading.** The english_abs slice at n = 200 resolves a gain of about +0.12 unpaired (was +0.17 at n = 103). The E-ABS English bar (paired lower bound at least +0.08) needs the paired comparison against tier 0 on these items, which this table does not compute; the table is baseline only. The dated slice (n = 40) resolves about +0.28. Indic per-form slices are at 15 items: the MDE is 0.3 to 0.45 for most forms, and the hi and ml forms sit at catch 1.000 with nothing to gain. Power for the false-absent bars is still not computed: this run's answerable side is the LongMemEval denominator (149 answerable, see the 27 Dec section), not these sets.

**What these rows can and cannot give (29 Dec 2026).** All 780 rows are no-answer items, so they cannot give the paired gain of a fitted gate (its cut is set on answerable questions at 0.5% false-absent) or a false-absent rate (no answerable denominator). The E-ABS verdict therefore stands as the 28 Dec FAIL: the best gate was QPP on words only at +0.027 [LB +0.018] against the bar of LB >= +0.08. What the power run does give is the baseline catch and the MDE per slice in the table above, which size a future rerun.

**Still open.** The false-absent side; the fastembed "local file sizes do not match the metadata" warning for `BAAI/bge-small-en-v1.5` (the cached files are not yet checked against pinned hashes).

## E-ABS full LongMemEval run: the joint RARE-B + gate reading (28 Dec 2026)

Pre-registered in `docs/benchmarks/prereg/E-ABS.md` (the joint condition, fixed before any score). The run the 27 Dec section above could not finish: all 500 LongMemEval-S haystacks (470 answerable, 30 official `_abs`), Fast (`bge-small`, local bench model, `--no-probes`), each hit list with the rare-word pin off (`bge-small`) and on (`bge-small/rareB`), 1,000 rows, collected by `scripts/bench_abstain.py` on the commit that held arm B (`566b9c6b`), 27,538 s. Scored by `scripts/abstain_study.py --modes bge-small,bge-small/rareB` (5 x 20 grouped CV, 10,000 paired draws). The 200 English entity-swap items were **not** in this run, so the "English 200" columns are empty and the power-set gain bar (LB >= +0.08) is **not measured**; with it unmeasured, "every E-ABS line" cannot pass.

**Verdict: FAIL. `RARE_ARM` is not flipped to `"B"`; arms B and C are removed from the product code** (the E-RARE kill rule: a failed arm's code is not merged; it lives in commit `566b9c6b` and earlier).

| Line (joint reading, `E-ABS.md`) | Number | Bar | Verdict |
|---|---|---|---|
| 1. Official-30 absent on the B lists, best gate (count; today 6, Empty alone) | tier 0 1.3, ce 1.2, fam 1.3, qpp 1.4, pent 1.3, eras 1.3, combo 1.4 | >= 5 | FAIL, every group |
| 2a. Answerable no-hit share, B against off | 1.49% against 6.60% | not up | pass |
| 2b. Total false-absent on B (empty + gate-added) against today's Fast | 2.15% (tier 0) to 2.40% (combo) against 7.11% (gate on off) | no higher | pass |
| 3a. Held-out false-absent point on B | 0.64% to 0.91% (tier 0 0.66% [UB 1.40%]) | <= 0.5% | FAIL, every group |
| 3b. Held-out false-absent UB on B | 1.34% to 1.67% | <= 1.0% | FAIL, every group |
| 3c. Paired gain over tier 0 on the English 200, LB | not measured (no English-200 rows) | >= +0.08 | not met |
| 3d. Official-30 point on B (Fast) | 0.043 to 0.047 | >= 0.200 | FAIL |
| Inherited from E-RARE (not re-run): bench rare-slice gain, Punjabi guard | failed in E-RARE | | FAIL |

On the off lists (today's default) the best gate reads held-out false-absent 0.51% [UB 1.03%] (tier 0), just over both lines, official-30 0.307; no group beats tier 0 (gain +0.000 everywhere, the English-200 column being empty). P-ENT p95 12.98 ms (B) and 40.06 ms (off) against the 2 ms bar; ERAS p95 166 to 188 ms against 40 ms (loaded box). Best single features: `fam_top_all` AUC 0.69 (off) and 0.72 (B), `ce_max` 0.63 / 0.66, `pent_cover` 0.60 / 0.59.

Reading. The 27 Dec partial run (149 answerable) suggested a gate restored the official-30 (7.4 of 30 on the pinned lists); on the full 470 the fitted gates restore 1.2 to 1.4 of 30, so that did not carry over. The pin does what E-RARE said (no-hit 6.60% down to 1.49%) and still empties the entity-swapped no-answer questions of their "not found" (Empty 6 down to 1); no gate recovers it inside the false-absent budget.

## Rerun after the weak_word name-cover change (30 Dec 2026)

`weak_check.py` changed after the 28 Dec LongMemEval run and the 28 Dec partial H1 collection (commit `7a3b43854`, 29 Dec: a name in no page ends weak_word's cover escape), so the committed readings above were collected on older code. Both collections were rerun on `9074047fc` with the same items, the same seven power sets (SHA-256 matched `MANIFEST.json` after regeneration), models read only from the local bench folder, nothing downloaded. The older readings above stay as history.

- **H1 power, 275 of 275 groups, 780 rows** (`bm25` and `bge-small`, rare pin off, cross-encoder on), 3,378 s. Paired against the 29 Dec rows item by item (10,000 draws, seed 0): **0 of 780 catch flags changed**, every slice difference is +0.000 [+0.000, +0.000]. Every catch figure in the 29 Dec table stands.
- **LongMemEval-S, 500 of 500 haystacks** (470 answerable, 30 official `_abs`), `bge-small`, rare pin off, `--no-probes`, 11,653 s, scored by `scripts/abstain_study.py --modes bge-small` (5 x 20 grouped CV, 10,000 draws). Against the 28 Dec off-arm rows the table is unchanged: tier 0 held-out false-absent 0.51% [UB 1.03%], official-30 0.307, total false-absent 7.11%, every gain +0.000 and every AUC equal. Only the `t_*` timings differ (a quieter box): P-ENT p95 4.96 ms (was 40.06) and ERAS p95 28.01 ms (was 166.71); the P-ENT bar of 2 ms still fails.
- **English 200 now measured** (the 28 Dec run lacked those rows; here `lme.jsonl` and `power.jsonl` are scored together, `bge-small`, joint pool): English-200 absent 0.474 for tier 0; best paired gain over tier 0 is `fam` +0.024 [LB -0.006] against the bar of LB >= +0.08. Tier 0 held-out false-absent on this pool 0.68% [UB 1.29%]. Every group fails the false-absent point and bound lines. The E-ABS verdict stays **FAIL**.
- **Claims:** no committed number in this file changed. Not rerun: the `bge-small/rareB` arm (the code was removed on 28 Dec), `gemma2`, LoCoMo and the bench fixture.

## Replay: finite-sample cut for the false-absent line (30 Dec 2026)

**This section is a replay on stored rows, not a fresh run.** No retrieval ran. Rows: `abst30-out/lme.jsonl` and `power.jsonl` (the 30 Dec collection at `9074047fc`, bge-small, rare pin off), re-scored with `scripts/abstain_study.py` fit (5 x 20 grouped CV, 10,000 paired draws). The Indic and bench lines use the 27 Dec rows (older code, one vault), so they are a sanity check, not the headline.

**What the 0.51% is.** "Tier 0" here is the gate fitted per fold (`abstain_fit.fit_rule`), not product code; the shipped label is `weak_word`, and the shipped catch figures (english_abs 0.365 bm25 / 0.420 bge-small) do not depend on it. The held-out false-absent is the gate's out-of-fold rate over the 470 answerable questions, scope `gate` (the 6.60% with no hit at all are not in it; the `total` column stays at 7.11%). A cut that lets k of n training answerable questions over it lets the next exchangeable one over with probability (k+1)/(n+1). A training fold has n = 376, `floor(0.005 x 376)` = 1 is allowed, so the expected held-out rate is 2/377 = 0.53%, whatever the features are. The measured 0.51% is that number.

**The nine questions behind the 2.4 of 470** (each is a share of the 20 repeats that fired it; the logistic, 30 Dec rows):

| id | share | query | gold rank | gap word(s) |
|---|---|---|---|---|
| gpt4_f420262d | 0.80 | the airline flown on Valentine's day | 1 | flied, valentine |
| 0edc2aef | 0.60 | a hotel for the upcoming trip to Miami | 1 | miami |
| 8e91e7d9 | 0.45 | the total number of siblings | 4 | siblings |
| 25e5aa4f | 0.15 | where the Bachelor's in Computer Science was completed | 1 | bachelor, computer |
| d3ab962e | 0.15 | total distance of the hikes on two consecutive weekends | 2 | distance, hikes |
| 75499fd8 | 0.10 | what breed is my dog | 1 | breed |
| 2318644b | 0.05 | accommodation cost per night, Hawaii against Tokyo | 1 | accommodations, hawaii, compared |
| 6f9b354f | 0.05 | the color the bedroom walls were repainted | 1 | color |
| gpt4_d12ceb0e | 0.05 | average age of me, my parents and my grandparents | 1 | grandparents |

Causes. (A) A query word no page holds, while the gold page is rank 1 and answers it by another word (Valentine's day for 14 February, siblings for a brother and a sister, Bachelor's for a degree, Miami as the place a preference applies to): 6 questions (the first five rows and the Hawaii one), 2.20 of the 2.40. (B) A short generic question with one content gap (breed, color, grandparents): 3 questions, 0.20; in two the word is in the top chunk and the gap is a stemming and frame miss. (C) Overlapping A: the gold is not first (d3ab962e rank 2, 8e91e7d9 rank 4), 0.60. These are not fixable one by one: with the cut refitted on each fold, removing one question's feature makes another the false-absent. Re-fitted with the finite-sample cut the false-absent set is different (352ab8bd, c4ea545c, d3ab962e, gpt4_7ca326fa; 1.2 of 470).

**The change.** `abstain_fit.FINITE_SAMPLE` (default off, so every older table reproduces; `abstain_study.py --finite-sample` turns it on): `allowed = floor(BUDGET x (n + 1)) - 1` instead of `floor(BUDGET x n)`. It is derived from the exchangeability argument above, not fitted; it was run once per setting, no sweep. Unit tests: `test_finite_sample_reads_the_budget_against_n_plus_one`, `test_finite_sample_allows_none_in_a_fold_of_470`.

**Before and after** (tier-0 gate, bge-small, scope `gate`; held-out false-absent in percent of the answerable questions with 95% UB; absent shares of the no-answer sets; Empty alone and the shipped flag for reference):

| set | measure | before | after (finite-sample) | Empty alone | shipped (Empty or weak0) |
|---|---|---|---|---|---|
| LongMemEval-S, 470 + 30 | held-out false-absent | 0.51 [UB 1.03] | **0.26 [UB 0.63]** | | |
| | official-30 absent (gate) | 0.307 | 0.200 | 0.200 | |
| | official-30 flagged (gate or weak0) | 0.432 | 0.333 | | |
| | chosen gate | logistic | threshold (`top_score` below 0.243) | | |
| LongMemEval-S + english_abs 200 (E-ABS pool) | held-out false-absent | 0.68 [UB 1.29] | **0.36 [UB 0.71]** | | |
| | english_abs 200 absent | 0.474 | 0.422 | 0.160 | 0.420 |
| | official-30 absent | 0.367 | 0.352 | 0.200 | |
| | dated 40 absent (gate fitted on the pool, out of sample) | 0.700 | 0.575 | 0.175 | |
| Indic pool (27 Dec rows), bge-small | held-out false-absent | 0.72 [UB 1.40] | 0.47 [UB 0.96] | | |
| | indic_noans 150 absent | 0.721 | 0.702 | 0.687 | 0.907 |
| Indic pool, bm25 | held-out false-absent | 0.71 [UB 1.34] | 0.60 [UB 1.19] | | |
| | indic_noans 150 absent | 0.575 | 0.568 | 0.560 | 0.847 |

Reading. The finite-sample cut brings the false-absent under both lines on the LongMemEval-S pool (0.26% [UB 0.63%]) and on the E-ABS pool (0.36% [UB 0.71%]). The price is the gate's own catch: on LongMemEval-S the gate adds nothing over Empty alone any more (3 of the 30 official questions it used to add are gone); on the E-ABS pool english_abs falls from 0.474 to 0.422, which is the shipped flag's 0.420, and dated from 0.700 to 0.575 (5 of 40). The shipped catch figures (english_abs 0.365 bm25 / 0.420 bge-small, dated 0.425 / 0.450, Indic 0.847 / 0.907) do not move: nothing in `src/` changed. On the bench fixture (27 Dec rows, fitted on the dev questions and scored once on the 217 held-out answerable ones) the held-out count is the same before and after for bge-small (7 of 217 with the 4 empty ones; 3 added by the gate), 4 to 3 for bm25: there the cut is not the limit, the vault differs from the one it was fitted on.

**Caveats, stated plainly.** (1) The "held-out" of these lines is the out-of-fold rate over the same 470 questions the gate is fitted on in the other folds; no second answerable set with this code exists in the rows. (2) The `total` false-absent is untouched by this change and dominated by retrieval: 6.85% after (7.11% before), of which 6.60% are answerable questions with no hit at all; the 1.0 line as written is the `gate` scope. (3) E-ABS stays FAIL on the gain line (no group beats tier 0 by +0.08) and the English-200 `fam` gain is the same +0.024 [LB -0.006] story; this change does not touch it. (4) bm25 on LongMemEval was not re-collected on 30 Dec, so it is not replayed.

**Confirmatory run, if wanted (not started, about 3.2 h):** `uv run python scripts/bench_abstain.py --run lme` on the LongMemEval-S file with the same flags as the 30 Dec run (bge-small, rare pin off, `--no-probes`, local models folder; 11,653 s), then `uv run python scripts/abstain_study.py --rows <lme.jsonl> <power.jsonl> --modes bge-small --finite-sample`. The cut does not change the retrieval, so the stored rows already give the same numbers; the run would only guard against a collection fault.

## Paired LongMemEval-S: v0.22.0 against current code (30 Dec 2026)

The 1.0 search gate asks whether retrieval got worse since the last release. The same 500 LongMemEval-S haystacks (470 answerable, 30 official `_abs`) were collected twice by `scripts/bench_abstain.py --run lme --models bge-small`, with the rare-word pin off, the local bench models (Fast, `bge-small`, and the cross-encoder), and the same `.bench/longmemeval/longmemeval_s_cleaned.json`. Old side: tag `v0.22.0` (`a11ffd41`), 8,091 s, rows `lme.jsonl` SHA-256 `7e6b26f3...` (first 8 hex digits). New side: commit `9074047fc` (the 30 Dec rerun), rows SHA-256 `55ee17af...`. v0.22.0 has no `--rare` and no `--no-probes` flag: it has no rare-word pin (the same as `--rare off`), and it writes extra probe rows, which the comparison drops (only `kind = q` rows are paired, by question id).

Scored per question from the rows (`gold_rank`, `has_hits`, `weak0`), paired by id, 95% percentile bootstrap of the new-minus-old mean, 10,000 paired draws, `numpy.random.default_rng(11)` (as `abstain_study.paired`).

| Metric | n | v0.22.0 | 9074047fc | Difference | 95% interval | Verdict |
|---|---|---|---|---|---|---|
| R@1 | 470 | 0.8447 | 0.8447 | +0.0000 | [+0.0000, +0.0000] | no regression |
| R@5 | 470 | 0.9128 | 0.9128 | +0.0000 | [+0.0000, +0.0000] | no regression |
| R@10 | 470 | 0.9255 | 0.9255 | +0.0000 | [+0.0000, +0.0000] | no regression |
| MRR@10 | 470 | 0.8733 | 0.8733 | +0.0000 | [+0.0000, +0.0000] | no regression |
| Answerable no hit (false-absent, Empty alone) | 470 | 0.0660 | 0.0660 | +0.0000 | [+0.0000, +0.0000] | no regression |
| Answerable no hit or weak (tier 0) | 470 | 0.1191 | 0.1191 | +0.0000 | [+0.0000, +0.0000] | no regression |
| Official-30 absent (Empty alone) | 30 | 0.2000 | 0.2000 | +0.0000 | [+0.0000, +0.0000] | no regression |
| Official-30 absent (tier 0) | 30 | 0.3333 | 0.3333 | +0.0000 | [+0.0000, +0.0000] | no regression |

The top-10 id list is identical on 500 of 500 questions, so every per-type recall is identical too (R@10: knowledge-update 1.000, multi-session 0.934, single-session-assistant 0.946, single-session-preference 0.933, single-session-user 0.984, temporal-reasoning 0.835).

**Verdict: no regression, and no change, on every metric.** The intervals are zero-width because the two runs rank the same ids in the same order on this bench path. Limit: `bench_abstain.py` drives the bench's own retrieval, so this shows no drift in that path (rare-word pin off, no probes); it does not exercise the product code the 0.22 to current commits changed elsewhere.
