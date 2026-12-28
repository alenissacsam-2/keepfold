# Ideas for 1.0: measured results

One section per row of the 1.0 idea programme (`docs/design/v12/EXPERIMENTS-1.0.md`). Each section
names its pre-registration (`docs/benchmarks/prereg/`), the data and the bar, copied before any
score was read. A PASS is built into 1.0; a FAIL keeps only the script and the result.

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

Data: owner read-only copies of `D:/LearnerVault/.keepfold/primed-served.json` (11 sessions) and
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
