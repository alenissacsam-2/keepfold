# Corrections

## Policy

When a published quantitative claim in `README.md`, `memlife/README.md`, or `docs/` turns out to be wrong, misstated, or measured under a flawed assumption:

1. Record the correction here with the date, affected file, old value, new value, cause, and fixing commit hash.
2. Fix the published number and its wording in `README.md` and the affected doc at the same time.
3. Update the corresponding row in [docs/CLAIMS.md](CLAIMS.md) (never edit history silently).

## Log

| Date | File | Old value | New value | Cause | Commit |
|---|---|---|---|---|---|
| 2026-12-11 | `README.md` | "142 with an answer, of a 150-question sample (seed 1): 0.944 / 0.965" | "470 with an answer, of all 500: 0.966 / 0.960" | The row showed a 150-question sample; the full 500-question run (`docs/benchmarks/search.md`, `bab3ebff`) shows keyword and Fast level, so the sample overstated Fast's lead. | `e7abe32e` |
| 2026-12-08 | `README.md` | "On 17 Chinese questions, Fast went from 0.329 to 0.947" | words only `0.329` to `0.947`, Fast `0.380` to `0.940` | The README gave the words-only before and after values as Fast's; `docs/benchmarks/search.md` had them right. | `ad8b0af6d60ac10d66fe3ee83936a09b68ab0c90` |
| 2026-12-08 | `docs/GUIDE.md` | Chat test pass bar `35 of 40`; `--no-model` runs `14` data questions | `52 of 60`; `15` | Stale from the 40-question suite; `chat_eval.json` has 60 questions, `pass_bar` 52 and 15 code questions. | `ad8b0af6d60ac10d66fe3ee83936a09b68ab0c90` |
| 2026-12-08 | `docs/benchmarks/search.md` | `338` and `312` documents; 2 Dec rows labelled "coming in 0.9.0" | `343` documents; rows labelled "On main on 2 Dec", plus the 0.9.0 release scores | The fixture grew to 343 documents on 3 to 5 Dec and 0.9.0 has shipped. | `ad8b0af6d60ac10d66fe3ee83936a09b68ab0c90` |
| 2026-12-05 | `README.md` | `150` questions in the LongMemEval-S sample (`150 (a sample, seed 1)`) | `142` answerable questions of a `150`-question sample (`142 with an answer, of a 150-question sample (seed 1)`) | The seed-1 150-question sample includes 8 unanswerable `_abs` questions with no answer session; top-10 recall is measured over the 142 questions that have an answer. | `925e4b8084b04494fdb01c213eaa2861233639ff` |
| 2026-12-05 | `README.md`, `docs/benchmarks/search.md` | LongMemEval-S sample top-10 recall `0.923` (keyword) / `0.944` (Fast); `README.md` banner `92%` / `94%` | `0.944` (keyword) / `0.965` (Fast); `README.md` banner `94%` / `96%` | `scripts/bench_longmemeval.py` had imported sessions under Keepfold's default privacy settings, marking the answer sessions of 12 of the 142 answerable sample questions (38 of 470 in the full set) private and excluding them from the search index. Importing every public session as searchable corrected the measurement. | `f8bfb2a8f204af50110a22c15f4de7cc0d4756e5` |
| 2026-12-04 | `README.md`, `docs/benchmarks/search.md` | LoCoMo `keepfold_recall` R@5 / R@10 `0.708 / 0.763` (keyword) and `0.720 / 0.766` (Fast); "returned nothing for 98 of 1,536 questions" | `0.824 / 0.892` (keyword) and `0.840 / 0.902` (Fast) | Two causes: (1) `scripts/bench_locomo.py` imported with default privacy settings, marking 35 of 272 sessions (22 health, 13 sexuality) private and hiding evidence for 273 questions in categories 1 to 4; (2) Fast's cosine floor truncated long-chat lists until `chats=true` began filling remaining slots with `near` matches. | `72d7b7b13e056d78c7eebcfc8c40007cfc810e47`, `42477ce8db8bf0035f225729c361948880e2050f` |
| 2026-12-02 | `docs/benchmarks/search.md`, `tests/fixtures/bench/README.md` | Held-out 38 questions described as "never used to choose a setting"; earlier on-main scores `0.764` (Fast) / `0.868` (Best for meaning) | Search alone on 116: words only `0.752` (`0.737` held-out), Fast `0.780` (`0.771` held-out), Best `0.873` (`0.891` held-out); `keepfold_recall` `0.793` / `0.894`; wording updated so the 38 are no longer called never used | Held-out scores were read while comparing the script-only Hindi/Malayalam word list against a version that also listed romanised words, so the 38 questions were no longer unexamined. | `dd85e0328e28dbfee998070353d5106d69ef6951` |
