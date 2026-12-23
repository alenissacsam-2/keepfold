# Let your AI install Keepfold

This page is for an AI assistant, such as Claude Code, Codex or Cursor. You paste one line into the chat. The assistant reads this page and does the steps below.

The assistant asks before it changes anything. You see each file before it is written.

## The line to paste

> Read https://github.com/alenissacsam-2/keepfold/blob/main/docs/AGENT-INSTALL.md and install Keepfold for me. Follow it step by step, and ask me before each change.

## What the assistant does

1. **Check the tools.** Run `uv --version` and `git --version`. If one is missing, stop and point to [INSTALL.md](INSTALL.md), section 3 (uv) and section 2 (git).
2. **Check for Keepfold.** Run `keepfold --version`. If it prints a version, Keepfold is already here. Go to step 5.
3. **Get the program.** Ask first. Then run:

   ```
   git clone https://github.com/alenissacsam-2/keepfold ~/Keepfold-app
   cd ~/Keepfold-app
   uv tool install --editable .
   ```

   Keep the `Keepfold-app` folder. The program runs from it. It is not your vault.
4. **Check the install.** Run `keepfold --version` again. If the terminal says `keepfold` is not found, run `uv tool update-shell`, open a new terminal and try again.
5. **Show the plan.** Run `keepfold setup --dry-run`. It prints what setup would do and changes nothing. Show the list to the person and ask if they want to go on.
6. **Set up.** Two ways. The app is easier for most people:
   - Run `keepfold app`. Let the person click through **Setup** in the browser page that opens.
   - Or, after the person says yes to the list from step 5, run `keepfold setup --yes --no-model`. It takes the default answers and skips the search model download.
7. **Connect the AI apps.** Keepfold writes an app's settings only when the person clicks **Apply…** in the app. So run `keepfold app` and tell the person to open **Connect AI apps**, tick the apps they use, click **Apply…**, read the file list and confirm. Keepfold backs up each file first.
   - For Cursor or Gemini CLI, `keepfold setup --print-mcp-config` prints a JSON snippet and changes nothing. Show the snippet. The person decides where it goes.
   - Do not edit an app's settings file by hand.
8. **Check.** Run `keepfold doctor`. It exits with 1 if any check fails. Read each FAIL line and its fix to the person. Run `keepfold doctor --privacy` to show where Keepfold connects.
9. **Tell the person what to click.** Fully quit and reopen each connected app. In Claude, quit from the tray icon, not only the window. Then try a question about the person's own notes.

## Rules for the assistant

- Show every file or setting you are about to change, and wait for a clear yes. This covers the clone, the install, **Apply…**, the Claude Code plugin and any config file.
- Never print a key, a token or a password. If one shows up in output, say so, do not repeat it, and stop.
- Never open or change `~/.keepfold` by hand. Never change, move or delete the notes folder (the vault). Keepfold's own commands handle both.
- Do not download a model unless the person says yes. The search model is about 65 MB (Fast) or about 200 MB (Best for meaning). Only `keepfold model download` fetches a model.
- Do not delete anything. Do not run `keepfold uninstall` unless the person asks for it.
- If a step fails, stop. Show the message and ask what to do next.

## When it is done

Tell the person:

- which AI apps are connected,
- what `keepfold doctor` said,
- that they can open `keepfold app` at any time to change settings.

Then point them to [GUIDE.md](GUIDE.md) for daily use, and to [INSTALL.md](INSTALL.md) if something went wrong.
