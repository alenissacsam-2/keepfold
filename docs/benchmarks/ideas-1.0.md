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

## X4.10: toolkit battery precision with 8+ negative probes

Pre-registration: `docs/benchmarks/prereg/X4-10.md` (commit `ff7325e7`, before any score).

Data: `BATTERY` (12 prompts) and 12 negative probes from `tests/fixtures/toolkit_probes.json`,
fixture home `tests/fixtures/toolkit_home`. No owner data. Two arms, both deterministic: no model,
and the word-hash stand-in `HashEmbed` (no download, no GPU). The real fastembed model was not run.

Bars and results (precision@5 against the truth set, for battery prompts with 5 or more right skills):

| Line | Bar | No model | Hash stand-in | Verdict |
|---|---|---|---|---|
| 1. Negative probes | at least 8; each serves nothing | 12 probes, 0 serve | 12 probes, 0 serve | PASS |
| 2. Precision@5 | >= 0.8 on each prompt with truth >= 5 | design 1.00, motion video 1.00, security 1.00, LinkedIn post 0.80, motion design 1.00 | same, LinkedIn post 0.80 | PASS (LinkedIn at the bar exactly) |
| 3. Wrong kind in top 3 | none | none (all 12 prompts) | none | PASS |

Informational (truth under 5, no bar): "edit this video" and "video editing" precision@5 0.67,
recall 1.00 (ffmpeg and remotion served, marketing video skill fills the fifth slot).

Battery fix: none needed. The only code change is moving the 12 probe strings from
`tests/toolkit_battery.py` into `tests/fixtures/toolkit_probes.json` (same strings, same order).

Verdict: PASS on all three lines, with the real embedder not measured and LinkedIn at the 0.8 line.

## E2.6: chat-level echo, do MCP sightings carry the hook session id

Pre-registration: `docs/benchmarks/prereg/E2-6.md` (commit `ff7325e7`, before any score).

Data: owner read-only copies of `.keepfold/primed-served.json` (11 sessions) and
`xray.jsonl` (573 rows), copied to a scratch folder and deleted after the run. Counts only; no ids,
session ids or text are recorded here. No browse/, private/, inbox or raw history was read.

| Measure | Count | Bar |
|---|---|---|
| MCP `keepfold_*` rows carrying a hook session id (exact) | 0 of 128 | — |
| `prime-hook` rows carrying a session id | 0 of 445 | — |
| Last 20 Claude Code hook turns with an exact session-id match on an MCP row | 0 of 20 | at least 90 percent (18 of 20) |

Schema reason: the MCP row (`src/keepfold/xray.py`, `record`) carries `ts, tool, client, served,
trimmed, chars` plus `rank, ms, late, asked, chat, toolkit, why, away, upto`; none is the hook's
session id, and the hook's own rows are written without one.

Informational (not the kill line): a content-only join, a served id shared with a session's first
prime, matches 10 of 11 sessions, but ids are common across chats, so this is not a shared id.
Same-app overlap of served ids for the last 20 Claude Code turns: 0 of 20.

Verdict: FAIL on the decisive line (no shared session id). Kill rule applies: app-level echo stays.
No product code was removed in this row: `primed-served.json` also drives delta serving (later
prompts get only new lines), so removing it is a product decision for the lead.


## X4.5: zip-slip and 100:1 bomb through every archive reader

Result: PASS after one fix. Test `tests/test_archive_safety.py` (probe `tests/archive_probe.py`).
Each archive runs through every reader in a fresh process; peak working set is read from the OS.

| Archive | Escapes | Peak RAM (all readers) | Outcome |
|---|---|---|---|
| zip-slip (8 hostile names, a symlink) | 0 | 47 MB | restore refuses; in-memory readers write nothing |
| 1 GiB zeros under each reader's file name | 0 | 61 MB | chats, takeout, calendar, restore refuse; the rest skip the member with a reason |
| 1 GiB `inner.zip` | 0 | 97 MB | refused (was "File is not a zip file" after decompressing all of it) |
| .docx / .pptx 190 MB XML, .xlsx 45 MB | 0 | 247 MB | read within caps |
| 1 GiB `collection.anki21` in an .apkg | 0 | 245 MB | refused (was: 1 GiB written to a temp file first) |

Bar: 0 escapes, 0 readers over the cap (cap used: 1 GiB; idea bar 2 GB). Max measured 247 MB.

Fix: `importers.files.zip_bomb` (members over 1 MB unpacking to over 100x, the bar restore already
used) now guards the shared reader (read time; a nested zip at listing time, since opening it
decompresses it), Anki's .apkg, and the Ollama zip unpack. Not covered by a bomb test: the
.tar.zst Ollama unpack and the Linux update tarball (Linux only; both use tarfile's "data"
filter, so escapes are refused, but there is no size cap); COGX stops at its own total cap and
reports "truncated" rather than refusing.
