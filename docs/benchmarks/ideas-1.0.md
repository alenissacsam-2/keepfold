# Idea tests for 1.0

## L12: prime deadline notice and timing line (built, option B)

Build row: no bar beyond tests. The deadline lives in the prompt hook (`prime_hook.BUDGET`, 3 s), not in the MCP `keepfold_prime` tool, which has no time limit. A later prompt past the budget already gets `LATE_LINE` ("did not finish ..."). Added: a timing line in `~/.keepfold/logs/timing.log` (`crashlog.timing`, a `secret_rules.log_safe` line) with the budget, the ms elapsed, the client and the innermost function the prime thread is in. No skipped-blocks note: no partial context exists. Test: `tests/test_hook_guards.py::test_a_forced_short_budget_logs_the_timing_and_says_it_did_not_finish`.

## L13: capture health line in prime (already built)

Build row: found already built, nothing new added. `src/keepfold/prime/capture.py` `capture_line()` adds one `## Chat capture` line naming the app when its newest automatic `chat_saved` is more than 3 days old while one of its transcripts changed inside that window. It is served by the first hook prompt (`prime_hook._first_context`) and by the MCP prime (`tools/prime.py`). Tests in `tests/test_capture_line.py`: `test_stalled_app_in_use_shows_the_line` (stopped: the line names the app), `test_recent_save_shows_nothing` and `test_app_no_longer_used_shows_nothing` (healthy: no line), plus once-per-stall, room and hook/MCP serving cases. The EDGE-RECOUNT B2 T3 row (14 Dec) predates this and is stale.
