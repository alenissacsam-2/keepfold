# Keepfold on your own server

You can run Keepfold on a rented server (a VPS) and use it from your other computers and AI apps. This page shows the commands to run, what each one changes, and what does not work yet. The server can have a GPU or not.

Read [Limits over plain SSH](#limits-over-plain-ssh) and [Disk encryption: what it covers](#disk-encryption-what-it-covers) before you start. Some privacy controls do not reach the server.

There are two ways to use more than one computer:

- **One copy on the server.** Every AI app on every computer asks the server. This page covers it.
- **A copy on each computer, kept in step by sync.** See [Sync instead](#sync-instead).

## How it works

Keepfold runs on the server and keeps your notes there. On your computer, the AI apps start Keepfold's relay (the `remote mcp` command). The relay opens an `ssh` connection and starts `keepfold mcp` on the server. The two talk through the SSH connection. SSH handles the login (your key) and the encryption. Keepfold opens no new port.

The AI apps' hooks work the same way. They send their small payloads to the server's hook command (`remote-hook`), over `ssh`.

A computer that joined a hub also runs the shell (`keepfold`) against it. The shell uses two more `remote-hook` kinds: `home` for the Home facts and `recall` for search hits. The search query travels as a string inside the JSON on stdin, never as an ssh argument, and the server reads it as data. Like `prime` and `skill`, both refuse an unencrypted disk, and the shell shows the hub's answer as plain one-line text.

## 1. Install on the server

You need a Linux server you can log in to over SSH, and [uv](https://docs.astral.sh/uv/). Install uv as INSTALL.md [step 3](INSTALL.md#3-install-uv) says. uv fetches the Python version Keepfold needs.

Set up disk encryption first. See [Encrypt the server's disk](#encrypt-the-servers-disk).

```
uv tool install keepfold
keepfold setup --yes --no-desktop --no-code
```

`--yes` takes every default and asks nothing, so it works with no keyboard prompts. `--no-desktop` and `--no-code` skip the Claude desktop and Claude Code steps, which a server does not have. `--vault <path>` chooses the notes folder; the default is `~/Keepfold`. To see the plan first, add `--dry-run`.

Download the search model once:

```
keepfold model download
```

On a server with an NVIDIA card, you can add the GPU pack:

```
keepfold model download --gpu
```

The GPU pack speeds up bulk embedding only. It needs an NVIDIA driver version 580 or newer, which Keepfold does not install. Many cloud images ship an older driver; `keepfold doctor` shows a GPU row that says so. See [the GPU section of INSTALL.md](INSTALL.md#optional-gpu-speed-up).

### Keep it running after you log out

Keepfold can run its night passes from a systemd timer. A systemd user timer stops when you log out unless you turn on linger:

```
loginctl enable-linger $USER
keepfold night schedule on
```

`keepfold night schedule status` says whether the timer is set.

### Check that `keepfold` is found without a login shell

The server runs `keepfold` through `ssh`, which starts a non-login shell. That shell often has no `~/.local/bin` on its PATH. The join step asks for the full path on the server (`--keepfold-path`, default `~/.local/bin/keepfold`), so you can leave it alone when uv installed Keepfold there.

Test it from your own computer: `ssh user@vps keepfold --version`. If that says "not found", pass the full path with `--keepfold-path`.

Keep the server's shell startup files quiet. Anything a startup file prints (a banner, an `echo`) lands in the middle of the MCP stream and breaks it. Print only when the shell is interactive.

### Encrypt the server's disk

Your vault holds personal notes. Set up full-disk encryption (LUKS on Linux) when you install the server, before you run `keepfold setup`. Then check it with `keepfold doctor`: its Disk encryption row for the vault folder says whether encryption was found.

Inside an SSH session, `keepfold mcp` and `keepfold app` refuse to start when the disk holding the vault, or the one holding `~/.keepfold`, is not encrypted. A disk Keepfold cannot tell apart counts as not encrypted. The server's `remote-hook prime`, `remote-hook skill`, `remote-hook home` and `remote-hook recall` commands follow the same rule.

To run anyway, put this in the server's `~/.keepfold/config.yaml`:

```yaml
remote:
  allow_unencrypted_disk: true
```

Every start then prints a warning. Only do this when you accept that anyone who gets the disk, a snapshot or a backup image can read every note in plain text.

See [Disk encryption: what it covers](#disk-encryption-what-it-covers) for what this rule does and does not protect.

## 2. Connect your computers

Do these on each computer, once.

1. Make an SSH key if you have none, and add the public key to `~/.ssh/authorized_keys` on the server.
2. Log in once by hand (`ssh user@vps`) so your computer remembers the server's host key.
3. Check that a key login works with no prompt: `ssh -o BatchMode=yes user@vps true`.

**Use key login only.** The AI apps start `ssh` with no terminal, so a password or host-key question cannot be answered, and the app shows the server as failed. Keepfold sets `BatchMode=yes` on every ssh call it makes, so `ssh` fails at once instead of waiting.

Then run join from your computer:

```
keepfold remote join me@my-vps
```

### What join does

`keepfold remote join [USER@]HOST` works in this order:

1. **Checks the server first.** It runs `ssh` and asks the server for its version, its vault and its disk state. If the server cannot be reached, or has no vault yet, join stops and changes nothing.
2. **Shows the plan.** It lists each AI app it would point at the server, and each file it would change.
3. **Asks.** Answer `y` to go on. Use `--yes` to skip the question.

When you say yes, join:

- writes `~/.keepfold/remote.json`, which holds the server address and a random label key that never leaves this computer;
- points each chosen AI app at the relay (`remote mcp`) and, for the hooks, at the server's hook command (`remote-hook`);
- makes a backup of each app file it changes, and records what it changed.

Restart the AI apps after join. Then run `keepfold remote test`.

**Dry run.** `keepfold remote join me@my-vps --dry-run` does the server check and shows the plan. It writes nothing.

**Choose the apps.** By default join uses every AI app it finds on this computer. `--apps claude-code,codex` (comma separated) limits it. The ids are `claude-desktop`, `claude-code`, `gemini-cli`, `cursor`, `vscode`, `windsurf`, `codex`, `zed`, `cline`, `roo-code`, `copilot-cli`, `junie`, and a few more.

**The other options.** `--vault` names the vault folder on the server. `--port` sets the ssh port. `--keepfold-path` sets where `keepfold` is on the server. `--ssh` names the ssh program to use. `--label-mode` picks what the server may see of a folder name; see [Folder labels](#folder-labels).

### How to undo it

`keepfold remote leave` puts everything back:

- it restores each app file from the backup join made;
- if you changed an app file after join, it keeps your changes and takes out only Keepfold's entries, and it warns you about that file;
- it deletes `~/.keepfold/remote.json`.

`keepfold remote leave --yes` asks nothing. Leave does not touch the server, its vault or its SSH key. Remove the computer's public key from the server's `~/.ssh/authorized_keys` yourself.

### Check the connection

- `keepfold remote status` shows the server, the vault, the disk encryption state, the ssh guard, and the label this folder would send. It sends one probe to the server. It writes nothing. Exit codes: 0 all good, 3 not joined, 75 the server could not be reached in time, 1 anything else. Add `--json` for one JSON object.
- `keepfold remote test` checks the whole path: one MCP round trip and one hook round trip. It calls no tool and writes nothing. It uses the same exit codes as `status`.

### Windows

On Windows, join looks for the ssh program in this order:

1. the `--ssh PATH` you give;
2. `C:\Windows\System32\OpenSSH\ssh.exe`, the built-in OpenSSH;
3. the first `ssh` on your PATH.

Use the built-in OpenSSH. It talks to the Windows ssh-agent service, which is off by default. Start the `ssh-agent` service and add your key with `ssh-add`, or use a key with no passphrase.

Git for Windows also has an `ssh.exe`. Join accepts it but warns you. Git's ssh does not use the Windows agent service. A key with a passphrase then needs Pageant or an ssh-agent in Git Bash.

Win32-OpenSSH does not support connection sharing, so each hook opens a new connection. That takes about 0.3 to 1.5 seconds. Keepfold caps each hook at 3 seconds, so a slow server cannot hold up your prompt.

## Folder labels

The server cannot see your folders. To keep your projects apart, the AI apps send a short label for the folder they run in. The label never holds a path, a drive letter, a user name or a git remote URL.

The label has a key, and by default up to three project names. The key is made with a secret salt that stays on your computer, so the server cannot turn it back into a path. The names are the project folder's name, shortened to a slug.

Choose the mode with `--label-mode` at join:

| Mode | What the server gets | What still works |
| --- | --- | --- |
| `names` (default) | A key plus up to three project names | Project-first recall and per-chat marks |
| `hash` | The key only | Per-chat marks. Project-first recall does not work |
| `none` | Nothing | Nothing is scoped to a project. A chat's marks go to the whole vault, the safe direction. Recall has no project first |

Join and `remote status` show what this folder would send, in words. A label can only make the server stricter, never looser. A folder you excluded with `keepfold exclude add` on your computer is treated as excluded: it sends no label and its hooks send nothing.

To change the mode later, run `keepfold remote leave`, then join again with the new `--label-mode`.

## 3. Open the server's app

Run this on your computer:

```
keepfold remote app
```

It starts the app on the server, forwards a port on `127.0.0.1` on your computer, and opens the page in your browser. The forwarded port is the same number on both ends. Use `--port N` (1024 to 65535) to pick one, or leave it out and Keepfold picks a free port. `--no-open` prints the link only.

It stays open until you press Ctrl-C. The server's app stops by itself after 30 minutes idle. The app accepts only a `127.0.0.1` or `localhost` address with its own port.

Never expose the app's port to the internet. The app listens on the server's `127.0.0.1` only, and the tunnel is the only way in.

## GPU and a local model on the server

A local model on the server (Ollama or LM Studio) must listen on the server's own loopback address (`127.0.0.1`). Keepfold refuses any other address. Install it on the server, and Keepfold finds it there. Your notes go to that model on the server, not to your laptop.

The GPU pack is separate from a local model. It only speeds up embedding. A local model and the pack share the card's memory. Keepfold finishes a run on the CPU when the GPU cannot be used. Use a GPU server whose driver is 580 or newer for the pack.

## Limits over plain SSH

These are the limits today. They come from the server not seeing your computer.

- **The server sees your folder label, not your folder.** See [Folder labels](#folder-labels). The server cannot read your files, so it cannot tell what you are working on except through the label.
- **Excluded folders stay excluded.** In a folder you excluded on your computer, the AI app's session connects with no label and the server refuses to read. The hooks send nothing.
- **Your chats and browsing on the client computers are not captured.** The app that saves your chats and imports your browser history runs where the files are. On the server, it looks at the server. To capture a laptop's chats and browsing, use sync.
- **No private-items unlock.** Unlock uses the desktop's own prompt, which a server does not have, so it refuses. Private items stay hidden. That is the safe direction.
- **Hooks wait for the server.** Each hook makes an SSH connection. A slow or offline server delays the hook by up to 3 seconds, then Keepfold falls back.

## Disk encryption: what it covers

The disk rule protects one case: the server's disk leaves the provider. It is not a shield against the provider.

**It covers:**

- the vault's disk at rest on the server, when the disk is pulled, sold or reused after the VPS is deleted;
- a block-storage snapshot of the encrypted volume taken without the key;
- a backup of the raw volume.

**It does not cover:**

- **The running server.** While it runs, the disk is unlocked. Root, anyone with your SSH key and any process running as your user can read the vault in plain text.
- **The hosting company.** The provider runs the machine. Its staff, or the hypervisor, can read guest memory, including the encryption key, and can snapshot a running machine. On a VPS, disk encryption protects against the disk leaving the provider, not against the provider.
- **An unlock key stored beside the disk.** An auto-unlock key on an unencrypted `/boot`, or a keyfile with no TPM, can make the disk show as encrypted while giving little protection against theft. Keepfold cannot tell these apart. Check your setup yourself.
- **Files outside the vault's disk.** Keepfold checks the vault's disk and the disk of `~/.keepfold`, when that is on another volume. Swap, `/tmp` and a backup folder on another volume are not checked.
- **Your computer.** The join file (`remote.json`), your SSH keys, any local vault on your computer, and the AI apps' own chat logs stay on your computer, unencrypted by Keepfold.

Put in the vault only what you accept being on that server.

## Lock the key to Keepfold

Without this, a computer's SSH key is a full shell on the server. You can limit it to Keepfold's own commands. On the server, with the computer's public key file (the `.pub` one; never the private key):

```
keepfold remote join --print-authorized-key laptop.pub
```

It prints one line. Put that line in the server's `~/.ssh/authorized_keys` in place of the plain key line:

```
restrict,port-forwarding,permitopen="127.0.0.1:*",command="/home/you/.local/bin/keepfold ssh-gate" ssh-ed25519 AAAA... you@laptop
```

With it, that key can run only `keepfold mcp`, `remote-hook`, `version --json`, `status --json` and `app --no-open --port N`, and forward only to the server's own 127.0.0.1. Anything else, including a login, is refused with exit status 126. Use a different key per computer, so you can lock or remove one.

This is optional. Use it when you want a lost laptop's key to be limited to Keepfold.

## Security notes

- **Never expose the app's port to the internet.** Reach it only through `keepfold remote app`. Close every port you do not use in the server's firewall.
- **Use SSH keys and turn off password login** in the server's `sshd_config` (`PasswordAuthentication no`).
- **A key in `authorized_keys` runs as you on the server.** Treat each private key as you treat the vault. When you lose a computer, remove its public key from `authorized_keys`. Leaving or revoking on your side does not remove an SSH key.
- **Keep the server updated:** the operating system, OpenSSH and Keepfold (`uv tool upgrade keepfold`).
- **The server's operator can read the vault.** On a rented server that is the hosting company. See [Disk encryption: what it covers](#disk-encryption-what-it-covers).
- **Keepfold on the server calls out as it does on a computer.** See [NETWORK.md](NETWORK.md).

## Sync instead

Instead of one copy on the server, each computer can keep its own full copy, and sync keeps them the same. A server can carry the sync files.

Sync works well when:

- You work offline. A copy on your laptop still works with no network; an AI app over SSH does not.
- You want answers at local speed, with no network round trip.
- You want each computer to capture its own chats and browsing.

Choose the server copy when you want one place that is always current, or when you want the server's GPU.

Sync can use a private git repository on your server (`keepfold sync git setup <remote>`), or your computers on one network, which can include a private network such as Tailscale when you turn it on (`keepfold sync lan on`). Pairing starts with `keepfold devices pair-window` on the first computer. See [GUIDE.md](GUIDE.md) for sync and [NETWORK.md](NETWORK.md) for what each way sends.

On a server with no app, `keepfold sync serve` answers paired computers until you stop it, and `keepfold sync now` syncs once. Keepfold does not ship a service that keeps `sync serve` running; you would run it yourself.
