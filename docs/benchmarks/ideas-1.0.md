# Ideas 1.0: experiment results

One section per idea id. Each section names its pre-registration in `docs/benchmarks/prereg/`, the bar
copied from the source, the measured numbers against the bar, and the verdict.

## X2.14: real tokens of the Hindi and Malayalam prime

Pre-registration: `docs/benchmarks/prereg/X2.14.md`. Bar: "Indic prime stays under 1.5x the English token
count at equal characters (no change); otherwise per-script caps."

Data: `tests/fixtures/prime_indic/texts.json` (three notes, one goal, one preference, five prompts in
English, Hindi and Malayalam). Measured text: the `context` of `keepfold_prime` for each prompt, one fresh
vault per language, embedder FakeEmbed. Measurement: `scripts/measure_indic_tokens.py`.

| Tokenizer (local file) | hi/en tokens per char (bar < 1.5) | ml/en | script lines only, hi/en | ml/en |
|---|---|---|---|---|
| multilingual-e5-small (decisive) | 0.976, 0.989, 0.990 over three runs | 1.002, 1.011, 1.007 | 0.962 | 1.061 |
| embeddinggemma-2 (sensitivity) | 0.988, 0.980 over two runs | 1.007, 1.006 | 0.956 | 1.063 |

The run-to-run spread comes from random session ids and timestamps in the prime text. The script-only
column keeps only the lines that carry the language's own script (the rest is English scaffolding); it was
added after the first decisive reading and is a stress check, not the bar.

Verdict: PASS on every line. Indic primes use about the same tokens per character as English. No budget
change, no product code.

Caveats: both tokenizers are multilingual SentencePiece models with large Indic vocabularies. The chat
model's own tokenizer is not available offline, so the real count there may differ. Tool payloads (the MCP
tool list, recall results) were not measured.

## X2.11: 48-hour working-set line on a 20-prompt golden set

Pre-registration: `docs/benchmarks/prereg/X2.11.md`. Golden set: `tests/fixtures/prime_working_set/golden.json`
(20 prompts, pages written on their days, clock 28 Dec 2026). Bar: "working set displaces a Related hit in
over 5 percent of prompts; change line useful in fewer than 1 of 10 or over 150 characters".

Built line measured: the "Lately" block (`prime_blocks.put_lately`), which uses `LATELY_DAYS = 7`, not 48
hours. The 48-hour window is not built.

| Check | Result | Bar | Verdict |
|---|---|---|---|
| Related hits displaced by the working-set block (ON vs OFF) | 0 of 20 prompts | over 5 percent fails | PASS |
| Lately lines equal the pre-registered expectation | 16 of 20 | hypothesis: all 20 empty | hypothesis not confirmed |
| Change line useful, under 1 of 10 or over 150 characters | not measured | see below | open |

The four prompts that differ from the expectation (kept as strict xfail in `tests/test_prime_working_set.py`,
expectations not edited):
- "kubernetes basics", "sourdough hydration ratio", "tax deadlines": the Lately block shows the recent page that
  shares a title word and that Related did not return. This is the rule working as written; the
  hypothesis missed it.
- "python list comprehension": shows "Tax return checklist". Defect: the title match is a substring
  (`w in title`), so "list" matches "checklist". A word-level match would need care, because Python's `\w`
  splits Devanagari and Malayalam words at combining marks. Open for the owner.

The change-line half is not measured. The built change block ("Since you last looked", `since_last.py`) writes
"new <kind>" or "me line changed". The "was X now Y" wording the source asks for is not built; that wording
is a product decision, so it is left open.

Verdict: displacement PASS. The working-set line stays as built. The substring defect and the change-line
wording are open.

Run-to-run note (X2.11): the same golden vault gave different Lately lines in two processes. Run alone
(fresh process, several hash seeds), the four prompts above come out as recorded. In the shared-process
gate run (`-n 1` with the other gate modules), "kubernetes basics" and "tax deadlines" came out empty (two of the three rule cases), the
pre-registered expectation. The cause is not found. Until it is, those four xfails are non-strict. Open.
