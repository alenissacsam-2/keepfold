# Keepfold and Hermes Agent

Hermes Agent runs on your computer and keeps its own small memory files. Keepfold is your second brain. Together, Hermes knows you from the first message, and what you tell Hermes lands in Keepfold.

## Three ways to connect

**1. The Connect target (start here).** In Keepfold, open **Connect AI apps**, tick **Hermes Agent** and **Apply…**. Keepfold adds its MCP server to Hermes's `config.yaml` and a short block to `SOUL.md`. Hermes can then call the Keepfold tools, and the block tells it to start each chat with `keepfold_prime`. Undo and Disconnect work as for every other app. Details: [CONNECT.md](CONNECT.md#hermes-agent).

**2. The memory plugin (not ready yet).** Hermes can run one memory plugin next to its own files. The Keepfold plugin will live in `integrations/hermes-keepfold/`. It primes each turn from Keepfold and logs each turn to it, without the model having to ask. It talks only to the local Keepfold server. Install it from this repository, as the README of that folder says. It is not in Hermes's plugin catalog.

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

## Undo

**Connect AI apps** shows **Undo the last change** for Hermes. It restores `config.yaml` and `SOUL.md` exactly as they were. **Disconnect** removes only Keepfold's entry and block.
