---
name: keepfold-doctor
description: Check that Keepfold works in this Claude Code setup and say what to fix. Use when Keepfold seems missing, quiet or slow, or the user asks "is Keepfold working".
license: MIT
disable-model-invocation: true
allowed-tools: Bash(keepfold doctor:*), Bash(keepfold statusline:*)
---

# /keepfold-doctor

1. Run `keepfold doctor`. It checks the vault, the index, the plugin and its hooks, and the connected apps, and prints one line each.
2. Tell the user in plain words which lines failed and the one fix `doctor` names for each. Run no fix yourself unless the user says so.
3. If everything passed and the user has no status line, mention `keepfold statusline --setup` (it shows the settings change first and changes nothing without `--yes`).
4. Never print vault contents; `doctor` output holds counts and paths only.
