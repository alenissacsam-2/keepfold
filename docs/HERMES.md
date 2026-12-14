# Keepfold and Hermes Agent

Hermes Agent runs on your computer and keeps its own small memory files. Keepfold is your second brain. Together, Hermes knows you from the first message, and what you tell Hermes lands in Keepfold.

## Three ways to connect

**1. The Connect target (start here).** In Keepfold, open **Connect AI apps**, tick **Hermes Agent** and **Apply…**. Keepfold adds its MCP server to Hermes's `config.yaml` and a short block to `SOUL.md`. Hermes can then call the Keepfold tools, and the block tells it to start each chat with `keepfold_prime`. Undo and Disconnect work as for every other app. Details: [CONNECT.md](CONNECT.md#hermes-agent).

**2. The memory plugin.** Hermes can run one memory plugin next to its own files. The Keepfold plugin lives in `integrations/hermes-keepfold/`. It reads Keepfold at the start of a turn and passes each turn to it, without the model having to ask, so your `//pref:`, `//fact:` and `//forget:` lines are saved. The chats themselves come in through `keepfold import hermes` ([below](#bring-your-hermes-memory-in)). It starts one local `keepfold mcp` program with Hermes and talks only to that. It is not in Hermes's plugin catalog. To install it, copy the folder to `plugins/keepfold` in Hermes's home folder, run `hermes memory setup` and pick **keepfold**. Keepfold gives the app named `hermes-keepfold` only your pinned core lines until you give it more in **Connect AI apps**. Everything it hands Hermes is marked as notes, not instructions. The folder's [README](../integrations/hermes-keepfold/README.md) has the steps and the limits.

**3. By hand.** Add this to `config.yaml` in Hermes's home folder, with the path to your own `keepfold` and notes folder:

```yaml
mcp_servers:
  keepfold:
    command: C:\Users\you\AppData\Local\Programs\Keepfold\bin\keepfold.exe
    args: [mcp, --vault, C:\Users\you\Notes]
```

Then paste the [instructions text](CONNECT.md#the-instructions-to-paste) into `SOUL.md` in the same folder.

## What is sent where

Nothing leaves your computer because of Keepfold. Hermes starts `keepfold mcp` as a local program and talks to it through its input and output. No network port opens.

What Hermes does with the text it reads from Keepfold is Hermes's business. If you use a cloud model with Hermes, that model sees what Hermes passes to it, including Keepfold answers. Keepfold's answers follow your privacy settings: private notes and ID numbers stay masked, as for any other app.

Keepfold marks note text as untrusted data. Hermes shows it to the model as reference text. Keep your Hermes tool approvals on if you import notes from sources you do not trust.

## How this differs from Honcho and Holographic

Honcho and Holographic are memory providers for Hermes. Only one runs at a time.

- **Honcho** is a hosted memory service. Hermes sends your turns to it over the internet.
- **Holographic** is a local fact store in a SQLite file. It stays on your computer, and only Hermes uses it.
- **Keepfold** is also local. It is shared with all your other AI apps, it keeps your notes, topics and study history, and you can read and edit everything as plain files.

You can connect Keepfold as an MCP server (way 1) and still use Honcho or Holographic as the memory provider. The Keepfold memory plugin (way 2) takes the provider slot.

## Fixing a wrong fact in Hermes and everywhere else

Hermes Agent's issue [#143221](https://github.com/NousResearch/hermes-agent/issues/143221), "correct a wrong fact across memory and learned skills in one step", describes this problem. When you tell Hermes a fact is wrong, it can fix one memory entry, and its background review may patch one skill. Nothing finds every place the same wrong claim was saved, in its memory files and in the skills it learned, so the stale copy survives wherever you did not look. The issue proposes a `/correct <what is wrong> -> <what it should say>` command that searches first, shows a numbered before and after preview, and writes only after you say yes. It is an open feature request, and this page makes no claim about what Hermes will do with it.

Keepfold's answer works the same way for your notes. After `keepfold import hermes`, what Hermes remembered about you is lines on your profile, and what it learned is playbooks, so one search covers them all:

```
keepfold correct "Deploys to port 8080" --to "Deploys to port 9090"
```

It lists every place the claim lives (about-me lines, goals, playbook rules and evidence, plans, other pages), with the new line each could get, and changes nothing. `--propose` sends the about-me fixes to Review, where you Approve each one. When your AI app revises a line, the old one moves to `## Past` with its end day, so you can still see what was true before. [CORRECT.md](CORRECT.md) shows real output.

Limits: this fixes Keepfold's copies. It does not edit Hermes's own `MEMORY.md`, `USER.md` or skills. Fix those in Hermes (the issue above is about doing that), and run the import again if you want the corrected lines here. Only about-me lines can wait in Review; other pages are listed for you to edit.

## Undo

**Connect AI apps** shows **Undo the last change** for Hermes. It restores `config.yaml` and `SOUL.md` exactly as they were. **Disconnect** removes only Keepfold's entry and block.

## Bring your Hermes memory in

If you have used Hermes for a while, it already knows things about you. `keepfold import hermes` copies that into Keepfold, so every AI app can use it.

```
keepfold import hermes --dry-run
keepfold import hermes
```

Keepfold finds your Hermes folder the same way Connect does. Give `--home C:\Users\you\.hermes` if yours is somewhere else. `--dry-run` prints the counts and writes nothing.

What comes over:

- **Memory.** Each entry in `memories/USER.md` and `memories/MEMORY.md` becomes one line about you in your profile. These are guesses made by an AI, so they stay marked as guesses until you confirm them. An entry that reads like an instruction to an AI, or hides invisible characters, is left out.
- **Skills.** Each skill you made in `skills/` becomes a playbook. A playbook an agent wrote waits in Review, and AI apps do not use it until you confirm it. The skills Hermes ships with, and the folders it keeps for itself, are left alone.
- **Chats.** Each of your Hermes chats becomes a chat page with your own messages only, as for any imported chat. Runs that Hermes started by itself (scheduled jobs, helper agents, Kanban tasks) and chats you hid in Hermes are skipped. A chat that grew since the last import updates its page.

Keepfold reads a copy of Hermes's `state.db` and never changes Hermes's files. If your Hermes uses a newer database format than this Keepfold knows, it says so and imports nothing from your chats. Update Keepfold and run it again.

Running it again adds nothing new. Anything you told Keepfold to forget stays forgotten, and a line you retired is not brought back. The first line it prints says how many items were read, imported, already there and skipped, and why.

Hermes has no `--yes`: a run without `--dry-run` writes. A real run that imports something ends with a `Batch <id>` line that gives the exact undo command. A dry run prints no such line. To take a run back, run:

```
keepfold import undo <batch>
```

It removes the lines, playbooks and chat pages that run added. A page you changed since the import stays, and the undo message counts it. What you undo is not imported again on a later run.
