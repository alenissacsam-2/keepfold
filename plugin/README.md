# Keepfold for Claude

Keepfold is a memory for your AI apps that lives on your own computer. The AI apps you connect, such as Claude, Cursor and Codex, read from it and add to it, so a new chat can start from what you already told them. It is free, MIT licensed, and has no account and no telemetry.

## What this plugin adds
- The Keepfold MCP server (`keepfold mcp`): tools to search, read and save notes in your Keepfold folder (your vault).
- The `/keepfold` skill: study and review modes, and rules for saving what you say as you go.
- Hooks, in Claude Code and Cowork only.

## You need Keepfold installed first
This plugin does not contain Keepfold. It starts the `keepfold` program that is already on your computer. Install it from https://github.com/alenissacsam-2/keepfold (Windows installer, or `uv tool install keepfold`). Without it the MCP server cannot start. On claude.ai chat the local server and the hooks do not load, so use Cowork on your computer or Claude Code.

## What it runs and what it sends
Everything runs on your computer. The hooks run these commands:
- On your first prompt in a chat, and after a compact, resume or clear: `keepfold prime-hook`. It reads your prompt and adds the matching notes to the chat.
- Before a compact: `keepfold prime-hook`, which asks Claude to save durable items first.
- When a session ends: `keepfold session sweep`, which closes Keepfold sessions that are finished.
- After a web, browser, file-read or other non-Keepfold tool: `keepfold taint`. It only marks your vault, so later writes are known to follow outside content.
The plugin sends nothing to any server by itself. The only automatic network call in Keepfold is a check with GitHub for a new version, which you can turn off. Notes shown to Claude are wrapped as untrusted text.

## Privacy
Your notes stay in a folder you pick. The apps you connect see what Keepfold hands them. See docs/PRIVACY.md in the repository.

## Limits
Keepfold is in beta until 1.0. Please open an issue at https://github.com/alenissacsam-2/keepfold/issues.
