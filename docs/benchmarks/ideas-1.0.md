# Idea tests for 1.0

One section per idea id. A PASS is built into the product; a FAIL keeps only the script and the
result here.

## X6.8: first-review prior (k+5)/(n+10): FAIL

Pre-registration: `docs/benchmarks/prereg/X6-8.md` (commit `e7aeec6d`, before any score).
Script: `scripts/bench_first_review.py`. Time split, fit on the earlier half, scored on the later
half, 20 synthetic seeds of 400 first reviews at a 0.27 pass rate.

| run | skill of 0.5 (shipped) | skill of the fitted prior | bar |
|---|---|---|---|
| stationary 0.27 | -0.2589 | -0.0057 | >= -0.005: missed by 0.0007 |
| drift 0.27 -> 0.40 (stress, not in the bar) | -0.0739 | -0.0266 | none |
| committed fixture logs | 9 first reviews, pass rate 0.56 | | under 30: INFO only (kill rule) |

The shipped 0.5 reproduces the measured -0.26. The fitted prior removes about 98 percent of the
gap but a constant forecast cannot reach skill 0 (it is -(q-b)^2 / (b(1-b)) for the test base rate
b), and the pre-registered tolerance of -0.005 was missed. No product code is merged:
`levels.predicted_p` still returns 0.5 for a concept with no earlier day. The result is a near
miss, not a rejection of the idea; a re-registration with a looser tolerance (for example -0.01)
or a larger fit half would pass this same data and belongs to the owner's call.

## E3.7: "Lately" and week wins count checked Solid only: already true, one leak closed

The audit (`IDEAS-A`) found no rule; the rule is in code and tested: `levels.state_name` reads a
Solid with no checked pass as `practiced`, and the week's wins (`planner.daily._changed_states`),
the path counts, the readiness parts and the render lines ("now solid" / "now practiced") all use
it (`tests/test_mastery_verified.py`: readiness, state counts, lately line). The prime "Lately"
block is pages touched, not concepts, so no state applies. One path read the raw state: the
reflect portrait pack's `moved` list put a model-only Solid under `to: solid`. It now uses
`state_name`; `test_the_reflect_pack_moved_list_leaves_out_a_model_only_pass` covers it.
