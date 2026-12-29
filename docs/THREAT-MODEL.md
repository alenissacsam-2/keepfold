# Threat model

What Keepfold protects, from whom, and what it does not protect. [PRIVACY.md](PRIVACY.md) has the promises in plain words, [NETWORK.md](NETWORK.md) the hosts, [FORGET.md](FORGET.md) the removal. This page is the map behind them.

## What is worth protecting

- **Your vault**: Markdown pages and JSONL events in a folder you choose, plus the private pages and browsing inside it.
- **The secrets in `~/.keepfold`**: the app's wake key (`app.json`, which holds only the key that finds and wakes the running app; it opens no notes or settings), the file fallback for device and backup keys (`keys/`, with `backup-keyring.age`; the device keys live in your system's credential store when it works), the sync state (the `sync/` folder, which holds `peers.json`, plus `pairing-attempts.json`, `pairing-lan.json`, `pairing-request.json` and `device-names.json`), `team.json`, and the Telegram bot token and forget key, which live in your system's credential store.
- **Your settings** (`config.yaml`): they decide who may read what.

## Trust boundaries

| Boundary | What crosses it | What Keepfold does |
|---|---|---|
| **An AI app over MCP** (`keepfold mcp`, standard input and output) | Tool calls in, note text out | The app sees only what its profile allows, and what it is served leaves for its provider. Private pages and browsing are not served (a `--private` server is the one way). Every note text arrives inside `<untrusted_note>` as data, never instructions. Event fields (`id`, `ts`, `day`, `source`, `actor`, `predicted_p`, `grader.client`) are stamped by the server and never taken from a tool call. |
| **Note text** (pages you wrote, imports, clipped web pages, chats) | Text that may hold instructions aimed at an AI | Treated as untrusted everywhere it is shown: wrapped over MCP, escaped in cards and the dashboard, links and images stripped, `<private>` spans served as `[private]`, secret-shaped values as `[redacted]`, instruction-like lines flagged and served as quoted text. A line an AI app writes about you is a guess until you click. |
| **The app's page** (`keepfold app`, 127.0.0.1, port 47615 or any free port) | HTTP from the browser or window | Two keys that change each launch. The session key lives in the app's memory only and is sent on every request as `X-Keepfold-Token` or, for the page, as an HttpOnly, SameSite=Strict cookie; a browser gets it through a single-use link (valid 15 seconds) that the app opens itself and redirects away. The wake key in `app.json` opens only four routes (job status, and show, capture and open-browser, which let a second launch find and wake the app) and no other. The Host must be the app's own loopback address (DNS rebinding) and any Origin its own. A change is a POST with a JSON body, never a GET. The page's content security policy blocks outside scripts. The brain port that hooks use needs a mutual HMAC check. |
| **A coding agent with file access** (Claude Code, Codex, Cursor) | Reads and writes of the vault's files | Keepfold's tools follow the privacy rules; the files are plain, so an agent that opens them is outside those rules. `keepfold guard on` adds a Claude Code hook (the **file guard**) that denies reads of private pages, `browse/private/`, `.keepfold/`, the vault's `.git/` and the secrets in `~/.keepfold`, and writes to its own switch. |
| **The network** | Every outbound call | One registry (`src/keepfold/egress.py`) lists each place the code can reach the network, and a test fails when code and registry disagree. Calls follow one set of rules: https only, no redirects, one lookup then a pinned address, no private or link-local targets for an address someone else chose. A page fetch (`keepfold clip`) obeys robots.txt. Two things reach the local network only while you have turned them on: the same-network sync listener (TCP 47616, which answers only your paired computers, and a new computer asking to join while a pairing window you opened is open) and the broadcast that looks for your computers (UDP 47616; pairing a new computer over the network turns it on). |
| **Your other computers** (`keepfold sync`) | Encrypted, signed bundles in a folder, on a USB drive, in a git repository, or over an encrypted connection on your own network | Only your own devices can open them; a revoked device's later bundles are refused, and a direct connection refuses a device that is not on the list. Keepfold refuses a sync folder that is inside the vault or that contains it. Whoever can write to the folder, the drive or the repository can delete files there and so delay sync, but cannot read or forge them. The folder shows devices as `device-` and a hash, never the name you gave. Pairing now resists someone who can write to the sync folder: the new computer commits to a secret before the first computer's challenge, so a code cannot be ground to match. Over the network the new computer joins only after you type a second 6-digit code that only your real first computer shows after it approves, so a computer that merely pretends to be the first one cannot make the new one join. |

## What Keepfold defends

- A planted line in a note, a web page or a chat reaching your AI apps as an instruction (the checks and the quoting above; `keepfold doctor --security` fires known attacks and prints PASS or FAIL).
- A page on the other side of the local port: a website you visit cannot call the app (token, Host and Origin checks).
- A model overwriting what you told it: its changes to claim lines are guarded, and its writes after you forgot something cannot bring the text back.
- Surprise connections: nothing reaches out unless a feature that needs it is on, and the registry says which.

## What it does not defend

- **Anything that runs as you.** A program with your file access reads the vault: it is plain text. The file guard is a speed bump for one agent. It judges command and path text only, so a path built at run time, a wildcard or a copy by another tool gets through, and it passes everything when it cannot read its settings.
- **Another server you run on this computer.** A browser sends a `localhost` cookie to every port, so another local server started by the same user can receive the app's session cookie. That is accepted: such a server already runs as you and could read the vault files directly, so it gains nothing the previous point does not already give it.
- **An AI app's provider.** What an app is served leaves your computer for that app's company. Keepfold decides what to serve; it cannot take it back. Local-model-only mode (`privacy.local_model_only`) keeps note text from every app that is not a local model.
- **Old copies.** A forget cannot reach git history, backups, copies you made, or text an AI app already received ([FORGET.md](FORGET.md) lists them).
- **Telegram.** If you switch the phone bot on, what passes through it can be read by Telegram.
- **Your operating system.** Keepfold does not encrypt the live vault.

## A server you reach over SSH

A VPS or other server holds the vault as plain files, and its disk can be copied, snapshotted or retired without you. When `keepfold mcp` or `keepfold app` starts inside an SSH session (`SSH_CONNECTION` or `SSH_CLIENT` is set), Keepfold checks once, at start, that the disk under the vault is encrypted (LUKS, BitLocker, FileVault or ZFS). If it is not, or Keepfold cannot tell, it refuses to start: one line on stderr, nothing on stdout, exit code 1. The config key `remote.allow_unencrypted_disk: true` overrides it and logs the risk on every start. This is a check of the disk, not a lock: it does not protect a running server from someone who is logged in as you, and it does not look at the network path (use SSH or another encrypted tunnel).

## If your laptop is stolen

A thief who gets past your sign-in, or who takes the disk out, can read the vault, the private pages and `~/.keepfold` as plain files. Keepfold does not encrypt them. What helps, most useful first:

1. Turn on full-disk encryption before it happens (BitLocker, FileVault, LUKS). It is the one thing that keeps the files unreadable at rest.
2. Revoke the stolen computer from another one (`keepfold devices revoke`): it gets no new bundles and what it sends is ignored. What it already holds stays on it.
3. Change what the files name: any key or password you pasted into a note (Keepfold refuses to save secret-shaped values, but older text is yours), and revoke the Telegram bot in BotFather.
4. Backups are plain zips until you run `keepfold backup setup`; an encrypted backup opens only with the passphrase or the recovery key, so keep that key off the laptop.
5. The Windows Hello, Touch ID or login prompt that unlocks private items in the app is a lock on the page, not on the files.
