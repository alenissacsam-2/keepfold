# Network exposure

This page lists, for each feature, what can reach Keepfold from the network (inbound), which hosts Keepfold calls (outbound), and what data leaves your computer. [PRIVACY.md](PRIVACY.md) explains the promises behind it. The code behind the outbound list is the registry in `src/keepfold/egress.py`; a test fails when the code and the registry disagree.

## Features on your own computer

| Feature | Inbound | Outbound hosts | What data leaves |
|---|---|---|---|
| The app page (`keepfold app`) | 127.0.0.1 only, port 47615 when it is free (any free port otherwise). Every request needs a key that changes each launch, and the Host and Origin must be the app's own. | None | Nothing |
| The brain port (hooks, warm prime) | 127.0.0.1 only, a random port, after a mutual HMAC check. | None | Nothing |
| The MCP server (`keepfold mcp`) | None. It talks to the AI app through standard input and output. | None | Nothing. The AI app sees what the tools return and sends it to its own AI provider. |
| The browsing receiver | None (no port since 0.3.2) | None | Nothing |
| Local model (Ollama, LM Studio) | None | 127.0.0.1 only (Ollama on port 11434, or LM Studio's port) | Nothing leaves this computer. Your question and the notes it needs go to the model on this computer. |
| Search, recall, prime, dashboard, hooks, Chat, Review, imports | None | None | Nothing |

## Features that call out

| Feature | Inbound | Outbound hosts | What data leaves | When |
|---|---|---|---|---|
| Update check and update download | None | api.github.com, github.com, objects.githubusercontent.com, release-assets.githubusercontent.com | Nothing about you, not even your Keepfold version. | A minute after the app starts, every 6 hours, and when you click. Off with Check for updates automatically. |
| Setup downloads (Ollama, Git, a local model) | None | ollama.com, registry.ollama.ai, git-scm.com, Homebrew, LM Studio's catalogue | The name of a local model, to look up its size. | Only when you click Install, Download or Get. |
| Search model | None | huggingface.co | Nothing about you. Hugging Face's telemetry is off. | Only from `keepfold model download` or Setup. |
| Voice memo model | None | pypi.org, huggingface.co | Nothing about you. | Only from `keepfold model download --voice` or its button. |
| GPU pack | None | pypi.org | Nothing about you. `uv` downloads `onnxruntime-gpu` and NVIDIA's CUDA and cuDNN libraries (about 1.2 GB, once, into `~/.keepfold/gpu`), hash-checked. | Only from `keepfold model download --gpu` or its button. |
| Fast search pack (usearch) | None | pypi.org | Nothing about you. `uv` installs the pinned `usearch` package. | Only from `keepfold model download --ann`. |
| Disagreement-checker model | None | huggingface.co | Nothing about you. The pinned files are hash-checked. | Only from `keepfold model download nli`, which is refused without `--force` while no language uses the checker. |
| Cloud model for browsing titles | None | The one address you set in `cloudllm` | Titles of browsed pages and their sites, for categories you set to cloud, with your API key. | Only when you turn on cloud processing. |
| A web page you ask for (`keepfold clip`, a web address you paste and keep in the app's Home box, and an AI app's page request when `web.agent_fetch` is on) | None | The site in the address you give, on port 80 or 443, public addresses only | The page address, with a `Keepfold/<version> (+<repo URL>)` user agent and nothing about you. No cookies, no sign in, no notes. | When you run `keepfold clip`, or keep a pasted web address in the Home box. An AI app may ask for a page only when `web.agent_fetch` is `true` (default `false`). |
| Phone bot (Telegram) | None (the app polls outward; no port opens) | api.telegram.org | Your messages to your bot and its replies: the due list, the questions and answers of a review, a due reminder's title, and the title and first line of each note `/ask` finds. The bot's token is part of every address, as Telegram requires. Private notes and browsing are never in a reply. | Only while the phone bot is on (Settings, Phone, or `keepfold bot on`), which it is not until you set it up. It asks for new messages about every 25 seconds; when it is off nothing is sent. |
| Claude Code plugin | None | github.com, through Claude Code | Nothing about you. Claude Code downloads the plugin. | Only when you connect Claude Code or say yes in setup. |
| Installing and upgrading | None | pypi.org, files.pythonhosted.org, github.com, through uv | Nothing about you. | When you install or apply an update. |
| Sync through a git repository (`keepfold sync git setup`) | None | The git remote you choose (for example a private repository on GitHub, GitLab or Codeberg, or your own server), through your own git | Encrypted, signed sync bundles, the public device list and signed acknowledgements. The host sees how many devices you have, file sizes and times, and your IP address; it never sees note text. | Only after you set a remote; every 10 minutes and when you click Sync now. |
| Sync with a USB drive (`keepfold sync usb setup`) | None | None | Nothing goes over a network. The drive holds the same encrypted files as a sync folder. | When a Keepfold sync drive is plugged in. |

## Business edition

| Feature | Inbound | Outbound hosts | What data leaves | When |
|---|---|---|---|---|
| Team server | The address and port in `team.yaml` (default 0.0.0.0, port 8443), TLS 1.3 only. A request needs a Host from the allowlist and a token or session. | None, with zero egress on (the default). The server refuses any connection outside the private network. | Nothing | Always. Public routes, with no token: the share link `/s/{token}` (off by default), `/auth/login.js`, `/auth/providers`, `/auth/invite`, the SAML sign-in return and metadata, `/register` when `oauth_dcr` is on, and SCIM (it needs a bearer token). |
| Sign in with the firm's provider | The browser's return to the server | The firm's own OIDC provider (set by an admin; private addresses allowed) | The sign-in code with its PKCE verifier, the client id and the client secret, when set | Only when someone signs in through it |
| An AI app signs in by browser | The browser's return to the server | The AI app's client metadata document, the https address the app chose as its client id | Nothing about the person or the team. It is one GET of that document. | Only when zero egress is off |
| Member side (`join`, `hook`, `bridge`) | None | The team server the member joined, and no other | The member's prompt and tool calls, to the firm's own server | While an AI app runs them |
| SAML, SCIM, SIEM and webhooks, backup key service, connectors, memory-tool import | None | Only the hosts an admin names in `team.yaml` or on the command line; the list is the Business egress registry (`keepfold business doctor` prints it) | Connector requests, audit events to a listed webhook, and keys (never page text) to a backup key service | Only when the admin has set it up; with zero egress on, only the hosts named as exceptions |

## The rules every outbound call follows

These apply to every call that uses `keepfold.egress.opener`: the cloud model, the local model client (loopback only, plain http), the setup's Ollama model size lookup (only `registry.ollama.ai`), the Business edition's two fetches, the team hook (with the member's pinned CA) and the web fetcher (below). The rest skip it, each for a reason:

- **The update check and the update and setup downloads** go to hosts that Keepfold fixes itself (GitHub and its download hosts), so nobody else chooses those addresses. They follow your system's proxy setting on purpose, because a corporate network allows nothing else, and so they are not pinned. They speak https only (file, ftp, data and plain http have no handler) and treat a redirect as an error that is checked by hand against GitHub's download hosts.
- **Team join's certificate fetch** is a raw TLS socket, because it has to read the server's certificate chain before anything is trusted, which urllib cannot do. It still checks the address with `egress.check` (link-local and metadata addresses refused) and connects to the address it checked. Its token check goes through the opener.
- **The member side `bridge`** is the one async client (the MCP SDK's httpx transport). It connects only to the team server the member joined, over TLS 1.3 against the pinned CA, and has no address pin.
- **Tools that run another program** (`ollama pull`, `lms get`, winget, Homebrew, Claude Code's plugin download) make their own connections, and take your system's proxy setting.

- **A host allowlist.** A request carries a policy. The cloud model's policy allows only the host you configured. A host outside the allowlist is refused before any name lookup.
- **One lookup, then pin.** The name is looked up once, every address in the answer is checked, and the connection goes to an address that passed. The name is never looked up again between the check and the connect, so a name that answers a public address now and an inside address a moment later (DNS rebinding) gets nowhere. TLS still checks the certificate and the server name against the host name.
- **Addresses always refused.** Link-local addresses (169.254.0.0/16, which holds the cloud metadata address, and fe80::/10), the other cloud metadata addresses (fd00:ec2::254 for AWS over IPv6, 100.100.100.200 for Alibaba, 192.0.0.192 for Oracle), the unspecified address and multicast.
- **Addresses refused for a URL somebody else chose.** Also loopback, private and every other address that is not public, and any IPv6 address outside global unicast (2000::/3), which keeps out fec0::/10 and the old ::a.b.c.d form. This covers an AI app's client metadata address and a cloud base address. Setting `local_server: true` on the cloud model allows an address inside your network, never a link-local one.
- **IPv4 inside IPv6.** An address in 64:ff9b::/96 (NAT64), ::ffff:0:0/96 (IPv4 mapped) or 2002::/16 (6to4) is judged by the IPv4 address inside it, so 64:ff9b::a9fe:a9fe is the metadata address and is refused. Teredo (2001::/32) hides its IPv4 address and is refused as not public. The zero egress guard on the team server never counts a NAT64 address as private, because it leaves for the translator.
- **https only, no proxy, no redirect.** The opener refuses plain http (unless the request's policy sets `allow_http`, which only the web fetcher and the local model client do, and the local client checks first that the address is loopback), file, ftp, data and every other scheme, ignores proxy settings, and treats a redirect as an error (an HTTPError that still carries Location). Following a redirect would copy the Authorization header to another host and drop the request's policy. A caller that must follow redirects reads Location from the error and checks each hop as a new request.
- **Sync clients only.** Outbound calls use urllib. A test fails when code under `src/keepfold` or the Business package imports an async HTTP client (aiohttp, httpx) or opens an async connection. The one exception is the member side `bridge`, which connects only to the team server the member joined. With the zero egress guard on, an asyncio connect to an address outside the private network is refused too, on Windows as well (asyncio's Windows loop raises no audit event, so the guard checks `sock_connect`).

## Web pages (`webfetch`)

`src/keepfold/webfetch.py` is the only code that fetches a web page. Only `keepfold clip`, the Home box when you keep a pasted web address in it, and `keepfold_clip` when `web.agent_fetch` is on, call it. It uses the opener above with public addresses only, and adds these rules.

- **Each hop is a new request.** Redirects are followed by Keepfold, at most 5. Every hop is checked again: http or https only, no user name or password in the address, port 80 or 443 only, then the name is looked up once, every address is checked and the connection is pinned to one that passed. A redirect from https to plain http is refused. A redirect loop is refused.
- **Plain http is allowed, and said.** An http page is pinned the same way, and its result says it came without encryption.
- **Caps.** 10 MB on the wire and 10 MB after unpacking (a gzip bomb fails), 10 seconds to connect and 30 seconds in all (a slow trickle ends at 30 seconds), and at most 1 request a second to one host from one running Keepfold. Only gzip and deflate are asked for, never br.
- **Page types.** Only `text/html`, `application/xhtml+xml`, `text/plain` and `text/markdown` come back. The text is read in the page's own character set (header, then the meta tag), else utf-8.
- **PDFs.** `keepfold clip` also takes a link to a PDF (`application/pdf`, up to 20 MB on the wire and after unpacking, with the same time cap, robots.txt check, pinning and redirect rules). The bytes are never read in the main program: only the document reader's child process opens them, with the same time limit and OCR switches as the documents import. A PDF that times out, is encrypted or has no text is skipped with a plain sentence.
- **robots.txt is obeyed.** Before every request, including each redirect, Keepfold reads the site's robots.txt (through the same checked and pinned request, with the same user agent) and refuses a page it disallows. A `Disallow` is final. A missing file (a 4xx answer) allows everything. If the file cannot be read (a 5xx answer, a timeout), Keepfold treats the site as closed for a few minutes and does not fetch. A `Crawl-delay` longer than 1 second sets the wait between requests to that site, up to 30 seconds. The rules are kept in memory for a day and never written to disk, so no list of the sites you clipped is left outside the vault; a new Keepfold process reads robots.txt again.
- **Plain errors.** A refusal or failure is one plain sentence. It never repeats the address, so a name and password typed into one are never shown.
- **No proxy (known limit).** Pinning needs a direct connection, so the fetcher ignores your system's proxy setting. On a network that allows web access only through a proxy it cannot reach a site. Keepfold does not send these requests through a proxy, because the proxy would look the name up again and the check would no longer hold.
- **Known limit.** A name lookup gives up after 5 seconds, though the system's resolver call itself cannot be interrupted.

Tests: `tests/test_webrobots.py` (the robots.txt matcher and cache), `tests/test_webfetch.py` (a fake resolver and a loopback server that only a test's own connect replacement can reach), `tests/test_egress_pin.py` (the address rules, the pin, NAT64, the async checks, the cloud model with the guard on), `tests/test_cloudllm.py`, `tests/test_egress_guard.py`, and `ee/keepfold_business/tests/test_egress_kb.py` (the two Business fetches, with the guard on).
