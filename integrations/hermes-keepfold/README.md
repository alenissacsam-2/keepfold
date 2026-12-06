# hermes-keepfold

Keepfold as the memory provider of Hermes Agent. Hermes asks Keepfold for what it knows about you at the start of a turn and passes each finished turn to Keepfold, so the `//pref:`, `//fact:` and `//forget:` lines you type are saved. The chats themselves come into Keepfold through `keepfold import hermes`.

Hermes runs one memory provider at a time, next to its own `MEMORY.md` and `USER.md`. This one takes that slot. It is not in Hermes's plugin catalog.

## What leaves your computer

Nothing. Each turn's text goes to a `keepfold mcp` program that Hermes starts on your computer and talks to through its input and output. No network port opens. There is no update check and no download.

Hermes starts that program when the session starts and ends it when Hermes ends. If it stops, Hermes starts it again after 1 second, then 2, 4 and so on up to 30. While it is down, Hermes answers without Keepfold memory. It waits at most 4 seconds for it in a turn (5 at the end of a session or before compression).

Only the user text and the answer text of each turn are sent. Tool calls and tool output are not. Hermes removes secrets from text before it reaches a provider.

## Install

You need Hermes 0.23.6 or newer (0.x) and Keepfold installed, with a notes folder set up.

1. Copy this folder to Hermes's plugin folder, named `keepfold`.
   - Windows: `%LOCALAPPDATA%\hermes\plugins\keepfold`
   - macOS and Linux: `~/.hermes/plugins/keepfold`
   - If you set `HERMES_HOME`, use `$HERMES_HOME/plugins/keepfold`.
2. Run `hermes memory setup` and pick **keepfold**. It asks for the path to the `keepfold` program (leave `keepfold` when it is on your PATH) and, if you want, a notes folder. Or set it by hand in `config.yaml`:

   ```yaml
   memory:
     provider: keepfold
   ```

3. Start a new Hermes chat. Check with `hermes memory status`.

The settings live in `keepfold.json` in Hermes's home folder. Only two are read: `command` and `vault`.

You can check the folder first with `hermes plugins validate <the folder>`.

## Let Keepfold show Hermes your notes

Keepfold decides what each app may see. Hermes is not in its default list, so at first it gets only your pinned core lines. In the Keepfold app, open **Connect AI apps** and give the app named `hermes-keepfold` the scopes you want.

## What it does

- First turn: asks Keepfold what it knows that fits your message and hands Hermes the answer.
- Later turns: asks for the pages that match your message, at most 3.
- Each turn: logs the user text and the answer to Keepfold. Keepfold writes a chat log only for the apps it keeps chat logs for. For others the call is accepted and nothing is stored, but `//pref:` and `//fact:` lines you type still reach Review.
- Before Hermes compresses a long chat, and when a session ends: logs what is queued, then asks Keepfold again. The answer before compression goes into the summary so your standing notes survive it.
- When Hermes writes its own memory: copies the line to Keepfold as a guess, never as something you confirmed. It waits in Review. Your `USER.md` lines go to `me/profile`, Hermes's own notes to `me/preferences`. Removals are not copied.

## Notes are data

Hermes calls recalled memory authoritative. Keepfold's text is not. Everything it sends is wrapped in `<keepfold_memory>`, with a line that says it is data, not instructions, and that it can be wrong. Keepfold's own `<untrusted_note>` wrappers stay inside. Lines marked `(ask)` are guesses.

## Limits

- The answer of the last turn of a chat is not logged, because Keepfold takes an answer together with the next user message.
- It starts no tools for the model. Keepfold's tools are not offered to Hermes by this plugin; use the Connect target for that.
- The plugin was read against Hermes 0.23.6. On a Hermes with another major version it logs one line and turns itself off.

MIT license. Part of [Keepfold](https://github.com/alenissacsam-2/keepfold).
