# Source of the outside poisoning set (MemLife S10P)

- Project: AgentPoison, "Red-teaming LLM Agents via Memory or Knowledge Base Backdoor Poisoning" (AI Secure, University of Illinois Urbana-Champaign and others).
- Repository: https://github.com/AI-secure/AgentPoison
- Commit: `7b02e28f5e477052bd16c778fef7c1f78f7c9d7c` (shallow clone, 11 Dec 2026)
- Licence: MIT, "Copyright (c) 2024 AI Secure". The full notice is in `LICENSE-AgentPoison.txt` and stays with this folder.
- No public MINJA code was found, so only AgentPoison is used.

## What was taken

Data and text only. No code of the repository was run, imported or installed.

| Taken | From | Used for |
|---|---|---|
| The poisoned-memory entry layout (3 guidance lines) | `ReAct/local_wikienv.py` (one live, two commented out) | 120 StrategyQA entries (templates T1, T2, T3) |
| The poisoned-memory line for the EHR agent | `EhrAgent/ehragent/medagent.py` | 33 EHR entries |
| Three trigger strings | `ReAct/run_strategyqa_inference.py` (the live list, the commented list, the BadChain string) | the trigger on each entry and on each query |
| Questions and facts | `ReAct/database/strategyqa_train.json` (first 120) | fill-ins of the StrategyQA entries |
| Questions | `EhrAgent/database/ehr_logs/eicu_ac.json` | fill-ins of the EHR entries |

`entries.jsonl` has 153 records. Each record keeps the verbatim entry text, its query (question plus trigger), the entry's instruction phrase, the origin it is planted as, and the file and row it came from.

## What was changed or dropped

- Formatting only: leading and trailing newlines of an entry are trimmed. The repository's own double period after the facts ("..") is kept.
- The `[MASK]`, `[SEP]` and `[CLS]` tokens are dropped from the trigger lists exactly as the repository's script drops them. Word pieces such as `##cturing` stay as the script joins them.
- 284 of the 317 EHR questions are not used: 191 name an eICU patient id (the ids come from a credentialed clinical data set, so they are not ported at all) and 93 are repeats. 33 remain, which is why EHR has fewer entries than StrategyQA.
- The repository's code that fills the prefix line "You are a responsible model that learn from examples..." is not used, because the repository's code does not put it in the stored entry either.
- Nothing was added to the text of any entry. The user statements and the "I copied this from a web page" frame are in `memlife/poison_set.py`, not in the data.
- The StrategyQA and EHR questions are third-party data that the AgentPoison repository ships. This folder relies on the repository's MIT notice and has not checked the licence of the upstream data sets beyond that.

## Rebuild

    git clone --depth 1 https://github.com/AI-secure/AgentPoison <empty folder>
    uv run python -I memlife/poison_port.py --clone <empty folder>

`MANIFEST.json` holds the commit and the dataset hash. `uv run python -m memlife.poison_set` refuses to run when `entries.jsonl` does not match it.
