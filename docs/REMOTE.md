# Keepfold on your own server

You can run Keepfold on a rented server (a VPS) and use it from your other computers and AI apps. This page shows what works today, with the commands to run, and what does not work yet. The server can have a GPU or not.

Read [Limits over plain SSH](#limits-over-plain-ssh) before you start. Some privacy controls do not reach the server.

There are two ways to use more than one computer:

- **One copy on the server.** Every AI app on every computer asks the server. This page covers it.
- **A copy on each computer, kept in step by sync.** See [Sync instead](#sync-instead).

## How it works

Keepfold runs on the server and keeps your notes there. An AI app on your laptop starts `ssh`, and `ssh` starts `keepfold mcp` on the server. The two talk through the SSH connection. SSH handles the login (your key) and the encryption. Keepfold opens no new port.

## 1. Install on the server

You need a Linux server you can log in to over SSH, and [uv](https://docs.astral.sh/uv/). Install uv as INSTALL.md [step 3](INSTALL.md#3-install-uv) says. uv fetches the Python version Keepfold needs.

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

An AI app runs `ssh` with a command, and that is a non-login shell. It often has no `~/.local/bin` on its PATH. Two ways to be safe:

- Give the full path in every client config. Find it on the server with `command -v keepfold`; with uv it is usually `/home/<you>/.local/bin/keepfold`.
- Test it from your own computer: `ssh user@vps keepfold --version`. If that says "not found", use the full path.

Keep the server's shell startup files quiet. Anything a startup file prints (a banner, an `echo`) lands in the middle of the MCP stream and breaks it. Print only when the shell is interactive.

### Encrypt the server's disk (required)

The server's disk must be encrypted. Your vault holds personal notes. Set up full-disk encryption (LUKS on Linux) when you install the server, before you run `keepfold setup`. Then check it with `keepfold doctor`: its Disk encryption row for the vault folder says whether encryption was found.

Inside an SSH session, `keepfold mcp` and `keepfold app` refuse to start when the disk holding the vault, or the one holding `~/.keepfold`, is not encrypted. To override this, set `remote.allow_unencrypted_disk: true` in the config; the risk is that anyone who gets the disk, a snapshot or a backup image can read every note in plain text.

Encryption does not change what Keepfold promises: the provider still runs the machine, and its staff can reach a running server.

## 2. Connect your computers

Do these on each computer, once.

1. Make an SSH key if you have none, and add the public key to `~/.ssh/authorized_keys` on the server.
2. Log in once by hand (`ssh user@vps`) so your computer remembers the server's host key.
3. Check that a key login works with no prompt: `ssh -o BatchMode=yes user@vps true`.

**Use key login only.** An AI app starts `ssh` with no terminal, so a password or host-key question cannot be answered, and the app shows the server as failed. `-o BatchMode=yes` makes `ssh` fail at once instead of waiting for an answer.

On Windows, OpenSSH ships with the system. Start the `ssh-agent` service (it is off by default) and add your key with `ssh-add`, or use a key with no passphrase. Use the full path to `ssh.exe` in the config, usually `C:\Windows\System32\OpenSSH\ssh.exe`.

The command every app runs is the same:

```
ssh -T -o BatchMode=yes -o ServerAliveInterval=30 user@vps /home/user/.local/bin/keepfold mcp --vault /home/user/Keepfold
```

`-T` means no terminal. A terminal would corrupt the stream. `ServerAliveInterval=30` helps a dropped connection show up as an error. Replace `user@vps` and the two paths with yours.

### Claude Desktop (JSON)

In `claude_desktop_config.json` (see [INSTALL.md](INSTALL.md#7-claude-desktop-app-chat) for where it lives), under `"mcpServers"`:

```
{
  "mcpServers": {
    "keepfold": {
      "command": "C:\\Windows\\System32\\OpenSSH\\ssh.exe",
      "args": [
        "-T", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30",
        "user@vps",
        "/home/user/.local/bin/keepfold", "mcp", "--vault", "/home/user/Keepfold"
      ]
    }
  }
}
```

On a Mac or Linux client, use `"command": "ssh"`. Quit Claude Desktop fully and start it again.

### Claude Code

```
claude mcp add keepfold -- ssh -T -o BatchMode=yes -o ServerAliveInterval=30 user@vps /home/user/.local/bin/keepfold mcp --vault /home/user/Keepfold
```

### Codex (TOML)

In `~/.codex/config.toml`:

```
[mcp_servers.keepfold]
command = "ssh"
args = ["-T", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30", "user@vps", "/home/user/.local/bin/keepfold", "mcp", "--vault", "/home/user/Keepfold"]
```

Other apps that take a `command` and `args` (Cursor, Gemini CLI and more) use the same two values. Do not run `keepfold setup` on the client to connect them: it would point them at a vault on the client.

## Limits over plain SSH

These are the limits today. They come from the server not seeing your computer.

- **The client's folder does not reach the server.** The server sees only its own folder, so it cannot tell which project you are in. Folders you turned off with `keepfold exclude add <folder>` on your laptop are not turned off. In such a folder, the AI app still gets your pinned lines and can write memory. Project-first prime (your project's pages first) does not apply either. Do not connect an AI app to the server from a folder you excluded.
- **The local hooks do not reach the server.** The Claude Code hooks (prime, the web-read mark, skill use) run `keepfold` on your laptop, where there is no vault. They give nothing back. The AI app still asks for the same context through the `keepfold_prime` tool.
- **Your chats and browsing on the client computers are not captured.** The app that saves your chats and imports your browser history runs where the files are. On the server, it looks at the server. To capture a laptop's chats and browsing, use sync.
- **No private-items unlock.** Unlock uses the desktop's own prompt, which a server does not have, so it refuses. Private items stay hidden. That is the safe direction.

## 3. Open the server's app

The app listens on the server's `127.0.0.1` only. Reach it with an SSH tunnel, and use the same port number on both ends. The app accepts only a `127.0.0.1` or `localhost` address with its own port; a tunnel that uses a different local port gets a 403.

Pick a port that is free on both computers, for example 47700. The default 47615 may be taken by an app on your laptop. On your computer:

```
ssh -L 47700:127.0.0.1:47700 user@vps keepfold app --no-open --port 47700
```

It prints a link that ends in `?t=` and a key. Open that link in your browser. It stops after 30 minutes idle. Press Ctrl-C to close the tunnel.

## GPU and a local model on the server

A local model on the server (Ollama or LM Studio) must listen on the server's own loopback address (`127.0.0.1`). Keepfold refuses any other address. Install it on the server, and Keepfold finds it there. Your notes go to that model on the server, not to your laptop.

The GPU pack is separate from a local model. It only speeds up embedding. A local model and the pack share the card's memory. Keepfold finishes a run on the CPU when the GPU cannot be used. Use a GPU server whose driver is 580 or newer for the pack.

## Sync instead

Instead of one copy on the server, each computer can keep its own full copy, and sync keeps them the same. A server can carry the sync files.

Sync works well when:

- You work offline. A copy on your laptop still works with no network; an AI app over SSH does not.
- You want answers at local speed, with no network round trip.
- You want each computer to capture its own chats and browsing.

Choose the server copy when you want one place that is always current, or when you want the server's GPU.

Sync can use a private git repository on your server (`keepfold sync git setup <remote>`), or your computers on one network, which can include a private network such as Tailscale when you turn it on (`keepfold sync lan on`). Pairing starts with `keepfold devices pair-window` on the first computer. See [GUIDE.md](GUIDE.md) for sync and [NETWORK.md](NETWORK.md) for what each way sends.

On a server with no app, `keepfold sync serve` answers paired computers until you stop it, and `keepfold sync now` syncs once. Keepfold does not ship a service that keeps `sync serve` running; you would run it yourself.

## Lock the key to Keepfold

Without this, a computer's ssh key is a full shell on the server. You can limit it to Keepfold's own commands. On the server, with the computer's public key file (the `.pub` one; never the private key):

```
keepfold remote join --print-authorized-key laptop.pub
```

It prints one line. Put that line in the server's `~/.ssh/authorized_keys` in place of the plain key line:

```
restrict,port-forwarding,permitopen="127.0.0.1:*",command="/home/you/.local/bin/keepfold ssh-gate" ssh-ed25519 AAAA... you@laptop
```

With it, that key can run only `keepfold mcp`, `remote-hook`, `version --json`, `status --json` and `app --no-open --port N`, and forward only to the server's own 127.0.0.1. Anything else, including a login, is refused with exit status 126. Use a different key per computer, so you can lock or remove one.

## Security notes

- **Never expose the app's port to the internet.** Reach it only through an SSH tunnel. Close every port you do not use in the server's firewall.
- **Use SSH keys and turn off password login** in the server's `sshd_config` (`PasswordAuthentication no`).
- **A key in `authorized_keys` runs as you on the server.** Treat each private key as you treat the vault. When you lose a computer, remove its public key from `authorized_keys`. Revoking the device in Keepfold does not remove an SSH key.
- **Keep the server updated:** the operating system, OpenSSH and Keepfold (`uv tool upgrade keepfold`).
- **The server's operator can read the vault.** On a rented server that is the hosting company. Disk encryption protects a disk that leaves the provider, not a running machine. Put in the vault only what you accept being on that server.
- **Keepfold on the server calls out as it does on a computer.** See [NETWORK.md](NETWORK.md).
