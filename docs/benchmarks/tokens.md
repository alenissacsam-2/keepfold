# Keepfold tokens at 1e2161d9

Text Keepfold injects into an AI chat. tokens are ESTIMATES (chars/4 and words*1.3), no tokenizer. Prime and hook: min / median / max over 10 first prompts. Fixture vault (vault_mini plus me/ pages), no model.

| Profile | Item | Chars | Tokens (chars/4) | Tokens (words x1.3) | Cap (chars) |
|---|---|---|---|---|---|
| Studying | keepfold_prime context | 808 / 808 / 1239 | 202 / 202 / 310 | 136 / 136 / 213 | 2000 |
| Studying | prime hook output | 1457 / 1457 / 1722 | 364 / 364 / 430 | 259 / 259 / 306 | - |
| Studying | keepfold_context(all) | 967 | 242 | 116 | 2400 |
| Studying | MCP tool list | 19081 | 4770 | 1793 | - |
| My own life and work | keepfold_prime context | 808 / 808 / 1239 | 202 / 202 / 310 | 136 / 136 / 213 | 2000 |
| My own life and work | prime hook output | 1457 / 1457 / 1722 | 364 / 364 / 430 | 259 / 259 / 306 | - |
| My own life and work | keepfold_context(all) | 967 | 242 | 116 | 2400 |
| My own life and work | MCP tool list | 15281 | 3820 | 1595 | - |
| My team or company | keepfold_prime context | 808 / 808 / 1239 | 202 / 202 / 310 | 136 / 136 / 213 | 2000 |
| My team or company | prime hook output | 1457 / 1457 / 1722 | 364 / 364 / 430 | 259 / 259 / 306 | - |
| My team or company | keepfold_context(all) | 967 | 242 | 116 | 2400 |
| My team or company | MCP tool list | 15281 | 3820 | 1595 | - |

Largest block of each prime over the prompts, beside its cap (Student edition):

| Block | Max chars | Cap |
|---|---|---|
| Always | 89 | - |
| Attempt first | 265 | - |
| Goals | 115 | - |
| Preferences | 380 | 800 |
| Profile | 90 | 250 |
| Related | 164 | 450 |
| Teaching contract (core) | 136 | 400 |
