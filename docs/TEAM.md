# The team server

This page is for the person who runs a Keepfold team server (the admin) and for the people who join it (members). It covers Keepfold Teams, which is a separate package, `keepfold-business`. The core of Keepfold stays MIT. See [the boundary](../README.md#mit-and-keepfold-teams).

Keepfold Teams has two plans. **Teams** is for small groups: shared spaces and a team server that runs on a laptop or a VPS. **Enterprise** is for larger firms and adds single sign-on and SCIM, key management, audit export, retention rules and an admin console. The package, the commands and the config keys keep the name `business`, so the `keepfold business` commands serve both plans.

The commands here are the ones the package has today. Where something is not built yet, the page says so.

## What the team server is, and is not

**It is** one program (`keepfold business serve`) on one machine in your office. Your firm's AI apps connect to it with a personal token, and it gives each person:
- a **personal space**, which only that person can read;
- access to **shared spaces** they were granted, where an AI app's write waits for a steward to approve it.

Every space is a normal Keepfold vault: Markdown notes and JSONL events in plain files on that machine's disk. You can open, search, back up and take them with you.

**It is not** a cloud service, a company account or a hosted product. Keepfold does not run it for you, and the license does not let anyone else host it for you either. It does not serve the Keepfold desktop app or Chat. A SCIM endpoint lets your identity provider [add and remove people and groups](#scim-provisioning).

**What stays on the machine.**
- Pages, events, tokens, sign-in data and the audit trail never leave it. The server makes no update check, downloads no model and calls no cloud model.
- It reads nothing from the home folder of the account it runs under while serving a request: no chat transcripts, no browsing history, no watched folders.
- The one outside connection it can make is to your own sign-in provider (OIDC), when someone signs in through it. With `zero_egress` on, which is the default, even that is refused unless the provider sits on your private network. SAML makes no connection from the server at all. A connector an admin names in `team.yaml` is the one exception (see [Connectors](#connectors)).
- With `zero_egress` off, it can also fetch an AI app's public client metadata document when that app signs in by browser (see [AI apps that sign in by browser](#ai-apps-that-sign-in-by-browser)).

**Zero egress mode.** `zero_egress: true` in `team.yaml` is the default. `serve` then stops any connection to an address outside your private network (loopback, 10.x, 172.16 to 31.x, 192.168.x, link-local and `fc00::/7`). `serve` refuses to start if `team.yaml` names a cloud model or an OIDC issuer outside those ranges. Name lookups go to the computer's own resolver. The search model, if you want one, is downloaded with `keepfold model download` before you start the server.

## Install

On the machine that will be the server:

1. Install Keepfold and `keepfold-business` into the same environment. `keepfold-business` is not on PyPI yet, so it comes from a checkout of the repository, at the same version as Keepfold. From the checkout's folder:

```
uv tool install . --with ./ee/keepfold_business
```

   `keepfold-business` always has the same version as Keepfold. This route has not been tried on a clean machine yet.

2. Check that the command is there:

```
keepfold business --help
```

3. Make the team root, a folder that will hold everything. Give it the names people will use to reach this machine:

```
keepfold business init /srv/keepfold-team --host keepfold.firm.example --host localhost --port 8443
```

   `--host` can be repeated, and the first one goes into the links. Without it, `init` uses the computer's name, `localhost` and `127.0.0.1`. The port is 8443 unless you give another. `init` is safe to run again: the team id and the start of the evaluation stay, and it prints a fresh first-admin link each time.

   It prints the team root, the team id, the evaluation dates, the **CA fingerprint** and the first-admin link.

4. Check the machine:

```
keepfold business doctor /srv/keepfold-team
```

   `doctor` checks `team.yaml`, disk encryption, TLS and zero egress, and says how to fix what failed.

5. Start the server:

```
keepfold business serve /srv/keepfold-team
```

   It runs until you stop it. To start it at boot, print the unit for this operating system and install it yourself. `service` only prints it and never installs anything:

```
keepfold business service /srv/keepfold-team --print
```

   On Linux that is a systemd unit, on macOS a launchd plist, on Windows a `schtasks` command.

Developed and tried on Windows. A team server has not been run on a real Mac or Linux machine yet.

### Full-disk encryption

The team root must be on an encrypted disk: BitLocker on Windows, FileVault on a Mac, LUKS (or ZFS encryption) on Linux. If `team.yaml` names a `backup_dir`, that disk must be encrypted too. `serve` refuses to start otherwise, and `doctor` reports a failure. A disk whose state cannot be read counts as not encrypted.

```
keepfold business serve /srv/keepfold-team --accept-unencrypted-disk
```

That flag starts the server anyway, shows a warning, and writes the choice to the audit trail. Use it for a test, not for real work. Keepfold does not encrypt the files itself: anyone with an unencrypted disk or backup can read every space.

### team.yaml

The settings are in `team.yaml` in the team root. Edit it and restart `serve`. The keys are:

| Key | Default | What it does |
|---|---|---|
| `hosts` | the computer's name, `localhost`, `127.0.0.1` | The names the server answers to. A request for any other name is refused. They also go into the certificate. |
| `bind` | `0.0.0.0` | The address it listens on. |
| `port` | `8443` | The HTTPS port. |
| `tls` | `generated` | `generated` makes its own certificate authority. `files` uses your own certificate. |
| `tls_cert`, `tls_key` | empty | The PEM files, when `tls` is `files`. |
| `oidc` | none | OIDC sign-in providers (below). |
| `saml` | none | SAML sign-in providers (below). |
| `zero_egress` | `true` | See above. |
| `zero_egress_except_connectors` | none | Connector ids allowed to reach their own public host while `zero_egress` is on. See [Connectors](#connectors). |
| `git` | `false` | Whether the vaults use git. Off, because a forget cannot reach git history. |
| `backup_dir` | empty | Where you keep backups. Used to check that its disk is encrypted (for plain copies), by `backup-shred` to find the backups whose keys it destroys, by the forget receipt to say which backups still hold a page, and by **Status** for the newest backup. |
| `token_ttl_days` | `90` | How long a new token lives by default. |
| `session_idle_minutes`, `session_hours` | `30`, `8` | When a web sign-in ends: after this much quiet, or this long in all. |
| `webhooks` | none | Endpoints that get each audit record, signed, and a daily chain head. See [SIEM push and webhooks](#the-audit-trail-and-exports). |
| `oauth_dcr` | `false` | Lets AI apps register themselves for browser sign-in (an older, deprecated way). See [AI apps that sign in by browser](#ai-apps-that-sign-in-by-browser). |

If you change `hosts`, the server makes a new certificate for the new names the next time it starts. The certificate authority stays, so members do not have to trust anything again.

## TLS and trust

The server speaks HTTPS with TLS 1.3 only. With `tls: generated`, `init` makes a certificate authority (CA, valid for 10 years) and a server certificate signed by it. Members' computers pin the CA, so nothing else can pose as your server.

Pinning is only safe if the person checks they pinned the right one. So:

- The **CA fingerprint** (a SHA-256, 32 pairs of hex digits) is printed by `init` and `doctor`, and shown to admins on the **Settings** page of the team pages.
- Give it to each member **by another route than the server**: say it in person, or send it by a message you already trust. Do not email it from the server.
- When a member joins, their computer shows the fingerprint it saw and asks if it matches, or checks it against the one they typed. If they differ, nothing is trusted and nothing changes.

With `tls: files`, the Settings page shows the fingerprint of your certificate file instead.

## The first admin

`init` prints a link like `https://keepfold.firm.example:8443/auth/bootstrap#<code>`. Open it in a browser within 72 hours. It works once, makes the first admin, and then stops working. The code sits after the `#`, so browsers do not send it to the server in the address, and it is not in the logs. If it ran out or was used, run `keepfold business init` again for a new one.

The person who opens it chooses an email and, for a local account, a password of at least 12 characters, and sets up an authenticator app. (If you will use OIDC, they can skip the password and sign in through the provider.) The server shows the authenticator's secret as text and as an `otpauth://` link, once. There is no QR image in 1.0: type the secret into the authenticator app.

## People and sign-in

There are two ways to sign in to the team pages. They can be used together.

**Local accounts.** A password (at least 12 characters) and a code from an authenticator app (TOTP). Both are needed every time. After 5 wrong tries in a row the account is locked for 15 minutes. Every refusal reads the same, so a sign-in does not tell anyone which accounts exist.

**Your own OIDC provider.** Add it to `team.yaml`:

```
oidc:
  - issuer: https://login.firm.example/realms/firm
    client_id: keepfold
    client_secret_file: server/oidc-secret.txt
    name: Firm sign-in
    domains: [firm.example]
```

`issuer` must be exactly what the provider puts in its tokens. `client_secret_file` is optional and is a path inside the team root. `name` is optional. `domains` is required: the server refuses to start, and `keepfold business doctor` fails, when a provider has no allowed email domains, because then any account at the provider could join. Register `https://<your host and port>/auth/oidc/callback` with the provider. People are matched by the provider's issuer and subject, never by email alone. A first sign-in matches only a person an admin already added, with that exact email, when the provider says the email is verified. Nobody is created by signing in.

**Your own SAML provider.** Entra ID, Okta, Google Workspace, Keycloak and other SAML 2.0 identity providers work. Add the provider to `team.yaml`:

```
saml:
  - id: firm
    name: Firm sign-in
    entity_id: https://sts.firm.example/adfs/services/trust
    sso_url: https://sts.firm.example/adfs/ls/
    cert_file: server/saml-firm.pem
    email_attribute: http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress
    groups_attribute: http://schemas.microsoft.com/ws/2008/06/identity/claims/groups
    domains: [firm.example]
    email_trusted: true
```

Copy the values from your provider by hand: the server does not fetch its metadata. `id` is 1 to 40 letters, digits, `-` or `_`. `entity_id` is exactly the provider's own entity ID (the `Issuer` in what it sends). `sso_url` is its `https://` sign-in address. `cert_file` is the provider's signing certificate as one PEM certificate, in a file inside the team root: it is the only key the server trusts, and the certificate inside a response is never trusted. Replace the file when the provider rotates its certificate; the server reads it at each sign-in, and refuses an expired one. `name`, `email_attribute`, `groups_attribute`, `domains` and `email_trusted` are optional. A bad entry stops `serve` with a message that names the entry, never a value.

Register the server with the provider. Its page at `https://<your host and port>/auth/saml/metadata?p=<id>` is the SP metadata: the entity ID (that same address), the assertion consumer service (`https://<your host and port>/auth/saml/acs`, HTTP-POST) and the name ID formats, with no key. Ask for a **persistent** name ID if the provider offers it; an email or unspecified one works. A **transient** name ID is refused, because it is different at every sign-in.

- **People start at the server.** A person opens the sign-in page and picks the provider. A sign-in that starts at the provider (an app tile) is refused. Each request lasts 10 minutes and works once, and only for the browser that made it.
- **The assertion must be signed.** A signed response around an unsigned assertion is refused. SHA-1 signatures and digests are refused. An encrypted assertion is not supported: turn assertion encryption off at the provider. The server checks the issuer, the audience (the entity ID above), the recipient, the request it answers, the times (at most 2 minutes of clock difference) and the status. It takes the person only from the part that was signed. An assertion it has already seen is refused until it expires.
- **Who signs in.** Exactly as for OIDC: people are matched by the provider's entity ID and the name ID, never by email alone, and nobody is created by signing in. A first sign-in matches only a person an admin already added, by `email_attribute`, and only when `email_trusted` is `true` (it is `false` unless you say so: say it only if the provider checks that attribute). `domains` is required, as for OIDC, and limits the email's domain.
- **Groups.** Name the attribute that carries the person's groups in `groups_attribute`, and map a group with `--issuer` set to the provider's `entity_id`, as shown under Groups. The sync works as it does for OIDC. An attribute the provider did not send, or its group overage marker, leaves memberships as they are.
- **Failures.** Every refusal reads the same on the page. The audit records `auth.fail` with a short reason word and no names. A sign-in is `auth.signin`.
- The server makes no outbound connection for SAML: the person's browser goes to the provider, so `zero_egress` needs nothing for it. The server's requests are not signed.

### Adding a person

On the **People** page, an admin adds a person with an email, a name and a role. The person is *invited*: they take a seat at their first sign-in.

- **With local accounts** (no `oidc` in `team.yaml`), adding a person shows a one-time sign-in link, `https://<host>/auth/invite#<code>`. Send it to them. It works once and lasts 72 hours. They open it, set a password and an authenticator, and they are in. Only a hash of the code is kept, and a new link for the same person cancels the old one.
- **With OIDC or SAML**, the provider signs people in, so there is no link.

### New sign-in link: the reset

For someone who lost their phone or forgot their password, the admin uses **New sign-in link** on the People page. It switches off that person's password and authenticator, signs them out of the pages, and makes a new one-time link. Their **AI app tokens keep working**: revoke those separately if the phone was stolen, on the Tokens and kill switch page. You cannot do this to your own account from the pages.

### The command line

On the server machine you can do the same without a browser. The commands take `--root <team root>`, or the `KEEPFOLD_TEAM_ROOT` environment variable, or work in the current folder if it is the team root.

```
keepfold business users add ana@example.com --name Ana --role member --root /srv/keepfold-team
keepfold business users list --root /srv/keepfold-team
keepfold business users link ana@example.com --root /srv/keepfold-team
keepfold business users role ana@example.com viewer --root /srv/keepfold-team
keepfold business users disable ana@example.com --root /srv/keepfold-team
keepfold business users enable ana@example.com --root /srv/keepfold-team
```

`users link` prints the one-time link, for a first sign-in or a reset. It is also how **the only admin gets back in** after losing their phone: run it on the server machine for your own email. Anyone who can run commands on that machine can do this, which is why the machine itself must be locked down.

`users add` from the command line makes the person *active* at once, so they take a seat now. The web page invites instead.

## Roles, spaces and grants

**Roles** are set per person:
- **admin** manages people, spaces, grants, tokens, retention, the audit trail, exports, the license and the kill switch. An admin does **not** read spaces by being admin: reading a space needs a grant, like anyone else. An admin cannot change their own role or status, so a team is never left without one.
- **member** can read and write where granted, and has a personal space.
- **viewer** can only read in shared spaces, whatever the grant says. Their personal space stays writable.

**Spaces.** A shared space has an id (lowercase letters, digits, `-` and `.`; not `users`, `server` or one starting `u-`) and a name. Create one on the **Spaces and access** page. A space id is never reused. Shared spaces hold notes, resources, projects, decisions and loops, and no personal `me/` pages. In 1.0 a space cannot be deleted from the pages.

**Grants** give a person (or **Everyone**) one of three levels, each including the ones before:
- **read**: search and read the space;
- **write**: also propose pages and changes;
- **steward**: also approve or reject proposals, and undo an approval.

A change takes effect on the person's next call, not on a timer.

**Filtered and per-space search.** On the team server `keepfold_find` searches the person's own Keepfold and every space they can read. The filters `where`, `since`, `until` and `source` work the same in each space as in the personal search, with the same checks and error text, and cut inside each space before the results are merged, so a filter never leaves the list short while enough pages match. The extra argument `space` limits a search to one readable space, or to `personal` for the person's own Keepfold. A space the person cannot read, or that does not exist, gives an empty result, the same in both cases. With a `query` and no `space`, the filters apply to the shared spaces as well; with no `query`, a `where` listing still shows the person's own Keepfold only.

### Groups

A grant can name a **group** instead of one person. A group has a name and members. Everyone in it gets the level the group has on a space, together with any grant of their own (the highest wins). The role still applies: a viewer in a group with `write` can only read.

Make and fill groups from the command line (or the `/api/team/admin/groups` routes, admin only):

```
keepfold business groups add Engineering
keepfold business groups members Engineering --add ann@example.com
keepfold business groups list
keepfold business groups rm Engineering
```

A group's members are the people an admin put in it. A group grant follows membership at the next call: adding or removing a member, or deleting the group, changes what they can reach on their next request, not on a timer. Deleting a group removes its grants and memberships and its id is never reused. Removing a person from the team (see Forget and removing a person) also takes them out of every group.

**Mapping a group to your sign-in provider.** To keep a group in step with a group in your identity provider, map it and name the claim that carries the person's groups:

```
keepfold business groups map Engineering --issuer https://login.firm.example/realms/firm --external-id eng
```

```
oidc:
  - issuer: https://login.firm.example/realms/firm
    groups_claim: groups
```

A SAML provider works the same way with `groups_attribute` (see Your own SAML provider). At each sign-in through that provider, the person's membership in the groups mapped to that provider is set to exactly the group values in the token (added and removed). Sync **never** creates a group, never changes a local group, and never changes a group mapped to another provider. A group value nobody mapped is ignored. If the token has no such claim, the claim is not a list, it has more than 500 values or a value longer than 256 characters, or the provider says the list was too long for the token (an overage), the memberships stay as they are and the audit records `group.sync` with `skipped` and the reason. Each sync, skipped or done, is one `group.sync` record with counts only. Making or deleting a group (`group.create`, `group.delete`), mapping it (`group.map`) and each member added or removed are audited too.

### The steward queue and receipts

An AI app's write to a shared space does not go in directly. It becomes a **proposal** in that space's queue. Members see theirs under **My proposals**. A steward sees the space's proposals on the **Queue** page: they can edit a proposal, approve it, or reject it. Approving runs the normal write, stamped with the proposer's name. A rejected proposal's text is deleted.

When a member opens a shared page in search, a small table under it says who proposed each line, who approved it and on which day. It is worked out from the space's own history each time and stores nothing. A line nobody's write is on record for (imported, or edited on disk) shows as unknown. If a steward edits a proposal before approving it, the lines the steward added are shown as the steward's own. A person who has left shows as "a former member"; emails are never shown. Only members who may read the page see the table.

**Conflicts.** When a proposal says the opposite of a line already on the page, or of another open proposal for the same page (the same facts with one of them negated, or a comparison turned round: "uses Postgres" and "never uses Postgres"), the steward sees it flagged, with both lines, before approving. Two proposals that say the same thing are a copy, not a conflict. The check is plain word matching on the server, with no AI call, so it catches clear opposites, not every disagreement. The proposer never sees the flag.

**Decisions.** When a steward approves a flagged proposal, or rejects one, the server records the decision: who decided, which proposal won, which lost (by its queue id, never its text) and the steward's optional one-line reason (up to 300 characters, no secrets). The record lives in the space's history, not on the page, so an approval still undoes as before. Rejecting a proposal that an earlier approval already named as the loser adds nothing, unless the steward gives a reason. Forgetting the page removes its decisions too; removing a person drops their proposals and the flags that pointed at them.

**Decisions on file.** When an AI app proposes a change to an existing page, the answer carries `decisions`: up to 3 `decision` pages in the same space that link to that page (a `[[link]]` either way, `related`, or the decision's `project`), newest first, each with its id, title, date and status. An app can read them before the steward decides, so it stops quietly undoing what the team settled. The steward sees the same list under the proposal on the **Queue** page. Only pages the person may read are listed, and the list is always there (empty when nothing applies), so a missing page, a page with no decisions and a hidden decision look the same. A new page (an add) has no page to look up and carries no list. Nothing is stored and nothing is added to the audit trail. An admin turns it off for the whole team with `show_decisions: false` in `team.yaml`; it is on by default.

Each approval shows up as a **receipt** (the **Receipts** page: the last 30 days of what was saved to a space, with an **Undo**).

Limits: 25 open proposals per person and 500 per space. A proposal holds a page of kind note, resource, project, decision or loop, or an edit that appends to a section, sets a field or ticks an item. Text that looks like a secret is refused. Pending text is kept outside the search index, so nothing unapproved is searchable.

**ID numbers.** Every member of a space, and an admin's export, can read the space's pages, so an Aadhaar, PAN, passport or card number never gets in. The server replaces each one with a note such as "[PAN removed: shared space]" before it stores the proposal, and again on a steward's edit, on a steward's reason and at approval. Only numbers that pass their own check are replaced: a card number needs a valid check digit, an Aadhaar number its own check digit, and a passport number must stand next to the word "passport". The answer to the proposer and the audit record say how many numbers were removed and of which types, never the numbers. Your own personal space on the team server is not changed. An admin can turn this off for the whole team, or limit it to some types, with `privacy:` in `team.yaml` (`hide_ids: false`, or `hide_id_types: [pan, card]`).

### Retention

On the **Spaces and access** page an admin can set **Delete pages after (days)** for a space (1 to 3650). Every 6 hours the server removes pages not changed for that long, by the file's last change time, at most 100 pages per space per pass, and drops old open proposals. It uses the same full forget as `keepfold forget`, and writes a `retention.pass` record to the audit trail. Retention does not run for a space on [legal hold](#legal-hold).

## Bring in a team's memory from another tool

The admin runs the import on the server machine, from an export file made with the other tool:
`keepfold business import <file> --source <tool>`, where the tool is basicmem (Basic Memory),
cogx (Cognee), langmem, letta, mem0, memobase, memos, mempalace, paste, redis, supermemory or
zep. It takes three steps.

To pull a team's memory straight from Supermemory instead of from a file, run
`keepfold business import fetch --from supermemory --namespace <ns> --out <folder>` first. It asks
for the API key at a prompt and never stores the key, logs it or writes it to the folder or the
audit log. It calls only `api.supermemory.ai`, through the server's egress gate, and only to list
documents and memories. While `zero_egress` is on, add `--allow-host api.supermemory.ai`. If a
fetch stops part way, the same command again carries on where it stopped and saves no document
twice. `keepfold business doctor` shows the last fetch. Then import the folder as above, with
`--source supermemory`.

1. **Dry run.** With no `--map`, it reads the export and writes `scope-map.yaml` next to the file,
   and nothing else. It never overwrites a map. It prints up to 30 rows; the file has all of them,
   up to 2000 per key (values past that use their default).
2. **Plan.** With `--map scope-map.yaml` and no `--yes`, it checks every target and prints the
   counts and the emails that have no account. It writes nothing.
3. **Run.** With `--map scope-map.yaml --yes`, it lands the records and prints a batch id.

The map has one row per distinct user, project, namespace, org, agent, session and tag, each with a
count, three short masked samples and a target you edit:

| Target | Where the lines go |
|---|---|
| `person:<email>` | That live user's personal vault, as guesses the person can confirm. |
| `space:<id>` | An existing shared space. An import never makes a space. |
| `unclaimed:<source user id>` | A sealed waiting area on the server, for someone with no account yet. |
| `skip` | Nowhere. |

- By default a user row whose value is a live user's email goes to that person, another source user
  id goes to its unclaimed area, and every other row is `skip`.
- A record goes by its user row first, then project, namespace, org, agent, session, then its tags.
  The first target that is not `skip` wins.
- ID numbers (Aadhaar, PAN, passport, card) are masked in every field before any text reaches the
  server, the map's samples included.
- A shared space never gets a private record, a held record, a health record, or a line with a
  health, HR or family word within six words of a name. Such a line goes to its own person as a held
  guess, else to their unclaimed area, else nowhere when no user is known. A fact bound for a space
  becomes a page, and a chat never goes to a space.
- A person record with an email and a role (read or write) grants that role on the mapped space to
  a live user. It never lowers a grant.
- `keepfold business import undo <batch>` takes back the lines, the waiting lines and the grants of
  that run. A grant someone has changed since is left alone.
- Imported pages in a shared space stay marked as AI-written until someone confirms them. A steward
  of the space confirms them in bulk with `keepfold business import confirm --space <id>`. Without
  `--yes` it only previews: the page count, sample lines and how many pages contradict a live page.
  `--batch <batch>` and `--filter <tag>` narrow it. Held pages, pages about a person, `me/` and
  person pages are never confirmed. `keepfold business import confirm undo <confirm id>` puts the
  marks back.
- `keepfold business import claim <email> --source-user <id>` gives the waiting lines to that live
  user as guesses, then deletes the area; lines it cannot read stay.
  `keepfold business import unclaimed drop <source user id>` deletes them. A daily job deletes areas
  older than `imports.unclaimed_days` in `team.yaml` (1 to 365, default 90).
- The audit log holds counts only, never a line, a key or an email, and no source user id is ever a
  file name.

### Client books: Tally and GST returns

An accounting firm keeps each client apart. `keepfold business import <file> --source tally` reads
Tally XML exports (Export > XML, from TallyPrime or Tally.ERP 9); `--source gst` reads GSTR-1 and
GSTR-3B return JSON from the GST portal or the offline tool. The file can be one export, a folder
or a .zip. Each client gets its own space, `client-<name>-<code>`, made if missing: the company in
the export for Tally, the return's GSTIN for GST, and a short code from that name, so two clients
whose names differ only in a spelled-out `&` or past 60 characters never share a space (case and
punctuation do not count; a name with no Latin letters is `client-<code>`). The import prints each
space. Pass `--client "<name>"` to put a client's Tally books and returns in one space. Nothing
from one client is written into another's space or into
anyone's personal space, and the space has no grants until you add them, so a member of one
client's space cannot find, recall or read another's pages. `--dry-run` counts and writes nothing,
not even the space. Re-importing the same files changes nothing; a changed export updates its pages.

- Tally: one page per ledger (group, GSTIN, opening and closing balance, open bills with the overdue
  ones marked, counted against the export's last voucher day) and one page per ledger and month
  (voucher counts and totals per voucher type). A ledger with a malformed GSTIN is skipped and
  counted.
- GST: one page per return period. GSTR-1 lists B2B totals, each counterparty by GSTIN and name, and
  the HSN summary; GSTR-3B lists outward tax, net input credit and tax payable per head. A bad GSTIN
  (state code, PAN shape or check character) anywhere refuses the file.
- A file with a DTD or an entity declaration is refused, the size limits of `keepfold import` apply,
  and amounts are never read as floating point. The audit log holds counts only, never a name or a
  GSTIN.

## Tokens and the kill switch

AI apps authenticate with a **token**: `kft_` and 43 characters. A token carries no permissions. What it may see is looked up again on every call, so a revoke or a grant change applies to the very next call.

- A member makes tokens on the **Apps and tokens** page (a label, such as `laptop`, and how many days, up to 366). The token is shown **once**. The server keeps only its SHA-256.
- Admins see everyone's tokens (never the tokens themselves), with last use, and can revoke any of them.
- On the command line:

```
keepfold business token issue ana@example.com --label laptop --days 90 --root /srv/keepfold-team
keepfold business token list --live --root /srv/keepfold-team
keepfold business token revoke t-01example --root /srv/keepfold-team
keepfold business token revoke --user ana@example.com --root /srv/keepfold-team
keepfold business token revoke --all --root /srv/keepfold-team
```

**The kill switch** refuses every token at once, until you resume. Use it if you think a token leaked or an AI app misbehaves.
- On the **Tokens and kill switch** page, type `STOP` and press the button. Everyone is signed out of the pages, you too. People can sign in again; their AI apps stay stopped. **Resume access** turns it off.
- On the command line:

```
keepfold business kill on --root /srv/keepfold-team
keepfold business kill status --root /srv/keepfold-team
keepfold business kill off --root /srv/keepfold-team
```

The command-line `kill on` stops the AI app tokens. Only the page version also signs people out of the pages.

### AI apps that sign in by browser

An AI app that supports MCP sign-in can connect to `https://<your server>/mcp` with no pasted token. The app opens a browser at the team server. The person signs in there as usual (password and authenticator code, or your OIDC or SAML provider), sees which app is asking and where it will send them back, and clicks **Allow** or **Deny**.

- The app gets an ordinary team token for the server's `/mcp` endpoint; the server's pages and other endpoints, the [REST API](#rest-api-and-sdks) included, refuse it. It carries no permissions of its own: it sees exactly what that person may see, like a token made on **Apps and tokens**. It lives one hour, and the app renews it with a refresh token that works once and lasts 30 days. However often it renews, a sign-in ends after `token_ttl_days` (90 by default), and the person signs in again.
- Each app sign-in is one entry on **Apps and tokens** and in `keepfold business token list`, labelled `oauth-<app name>`. Revoking it ends the app's access and its refresh token. The kill switch stops it too, until you resume.
- The app must send the browser back to an `https://` address or to `http://localhost` on the person's own computer. An app that only has its own kind of link (such as `cursor://`) cannot sign in by browser here; give it a team token instead.
- An app names itself with the web address of its own public description (a client metadata document). The server fetches that once per sign-in, so it needs `zero_egress: false`. With `zero_egress` on, AI apps sign in by browser only with `oauth_dcr: true`; otherwise, use a token.
- `oauth_dcr: true` turns on the older way, where an app registers itself first. It is deprecated, so leave it off unless an app needs it.
- The server keeps only hashes of the codes and tokens. The audit trail records, with the caller's network address, `oauth.register`, `oauth.approve`, `oauth.deny`, `oauth.grant`, `oauth.refresh`, `oauth.reuse` (a used code or refresh token came back, so that sign-in was ended) and `oauth.fail` (a refused app, return address or PKCE check; at most one line every 10 seconds), and a revoke from the app as `token.revoke`.

### Turning a tool off for an AI app

An admin can turn Keepfold tools off for one AI app, or for every app that has no rule of its own. The app's call to a turned-off tool is refused with the error `app_policy`, and the tool is left out of the list of tools the app sees. This works on the next call, with no new sign-in.

- **Which app is calling** is what the server recorded when the app signed in by browser: its OAuth client id (above). It is never the name the app sends about itself in the MCP handshake, which any app can fake, and never the label of a token, which a member picks. A token made by hand (the command line, or **Apps and tokens**) belongs to no app, so only the `default` rule applies to it.
- **Rules.** A rule is a list of tool names for one client id. The special id `default` applies to every app with no rule of its own. An app with a rule follows only that rule, so an empty list exempts an app from `default`. Removing a rule puts the app back under `default`.
- **Find the client id** in the audit trail: `oauth.grant` records it as `client`. An app that names itself with a metadata document (the usual way) has that address as its id. An app that registered itself (`oauth_dcr`) has an id starting `kfc-`.
- **Limit.** An app that signs in again under a new registration gets a new client id and so no rule. If you restrict an app, also set `default` to the tools no unlisted app should have.
- **Tool names are checked.** A name that is not a Keepfold tool is refused with a 400 and `did_you_mean`, and nothing is saved, so a typo cannot leave a tool on by mistake.
- **Fails closed.** If the server cannot read the rules, it refuses the call and lists no tools.
- **API** (admin only, same session and CSRF check as the other admin pages; the admin page for it comes later): `GET /api/team/admin/policy` reads the rules, and `POST /api/team/admin/policy` with `{"app": "<client id or default>", "tools": ["keepfold_find"]}` sets one (`"tools": null` removes the rule).
- **Audit.** A change is recorded as `policy.set` (who, which app, which tools). A refused call is recorded as a normal `mcp.read` or `mcp.write` record with the result `error`, `error` set to `app_policy` and the `app` that was refused.

## REST API and SDKs

A script can use the same Keepfold tools over plain JSON, at `https://<your server>/api/v1/`. It is the same gate as `/mcp`, not a second path: a REST call runs the same tool, for the same person, as an MCP call with the same token. So a person sees only their own space and the shared spaces they may read, a write to a shared space waits in the steward queue, IDs are masked, the kill switch, a revoked token and an admin's [rule for an app](#turning-a-tool-off-for-an-ai-app) apply on the next call, and page text comes back wrapped in `<untrusted_note>`.

- **Sign-in.** `Authorization: Bearer kft_...` only: a team token made in the CLI or on **Apps and tokens**. An AI app's browser sign-in token works at `/mcp` only and is a 401 here. A missing, wrong, expired or revoked token is a 401 with a `WWW-Authenticate` header. Cookies are never read here, and the server sends no `Access-Control-*` header, so a web page on another origin cannot call it or read an answer.
- **Which program is calling.** A call can name its program in an `X-Keepfold-Client` header, as an AI app does in its MCP handshake; the person's [agent profiles](GUIDE.md) match on that name. Without it, the name is `keepfold-rest`, which no default profile matches: the script sees the shared spaces it may read and the pinned core page, not the person's other personal pages, until their profile names it.
- **Endpoints.**

| Route | What it does |
|---|---|
| `POST /api/v1/tools/{name}` | Runs a tool. The JSON body is the tool's arguments; the answer is `{"result": ...}`, exactly the tool's own result over MCP. |
| `GET /api/v1/find` | `keepfold_find`. Query parameters `q`, `limit`, `where`, `since`, `until`, `source`, `space`. |
| `GET /api/v1/pages/{ref}` | `keepfold_read`. `ref` is a page id or `@space/id`. |
| `GET /api/v1/me` | Your user id, your role, and the spaces you may read and write. |
| `GET /api/v1/openapi.json` | An OpenAPI 3.1 description of the tools you may call. |

Only the tools `/mcp` lists for that person are served, minus the study tools and `keepfold_write`. A tool name that is not served is a 404, the same as an unknown route. The tools and their arguments are in [tools.md](tools.md).

- **Errors** are `{"error": {"code": "...", "message": "..."}}`: 400 (the arguments do not fit: the tool's own `invalid_argument` text), 401, 403 (`not_allowed`, or `app_policy` for a tool an admin turned off for the app), 404, 413 (a body over 1,000,000 bytes), 429 (more than 120 calls a minute on one token, with `Retry-After`) and 503 (the vault is still indexing; retry). A page that is missing, in a space you cannot read or in a space that does not exist is the same 404, so an answer never tells you what exists.
- **Audit.** Each tool call is recorded as `mcp.read` or `mcp.write`, like an MCP call, with `via` set to `rest`; a refused token is `auth.fail` with `via` `rest`. A record holds the tool, hashed page ids and the result, never the token, a query or page text. Search text sent with `GET /api/v1/find` and a page id in `GET /api/v1/pages/{ref}` travel in the URL, so a proxy in front of the server may log them; use `POST /api/v1/tools/keepfold_find` for searches that must stay out of logs. The server's own access log keeps the path with the page id masked, and never the query.

```
curl --cacert ca.pem -H "Authorization: Bearer $KEEPFOLD_TOKEN" \
  "https://team.example.com:8443/api/v1/find?q=merger"
curl --cacert ca.pem -H "Authorization: Bearer $KEEPFOLD_TOKEN" -H "Content-Type: application/json" \
  -d '{"kind": "note", "title": "Q3 plan", "space": "hr"}' \
  https://team.example.com:8443/api/v1/tools/keepfold_add
```

### SDKs

Two small clients live in the repo under `sdk/`. They are not published. Both send the same requests as the `curl` lines above, use only their language's standard tools (no dependencies), and keep to these rules:

- The token goes into one header. It is never in a `repr`, `str`, error message or log line.
- A base URL must be `https`. `http` is accepted only for `localhost`, `127.0.0.1` and `::1`.
- A redirect is never followed, so the token cannot be sent to another host.
- A failed call raises `KeepfoldError` with `code`, `message` and `status` (0 when the server did not answer). A body over the server's cap gets a 413, but the closing connection can hide it: an oversized upload may show as status 0.

**Python** (`sdk/python/`, package `keepfold-client`, standard library only):

```python
from keepfold_client import Client

c = Client("https://team.example.com:8443", token, ca_file="ca.pem")
c.find("merger", limit=5)  # GET /api/v1/find
c.read("@hr/some-page")  # GET /api/v1/pages/{ref}
c.add("note", "Q3 plan", space="hr")
c.me()
c.call("keepfold_recall", query="merger")
```

**TypeScript** (`sdk/typescript/`, `fetch` only; `typescript` is a dev dependency):

```ts
import { KeepfoldClient } from "./src/index.ts";

const c = new KeepfoldClient("https://team.example.com:8443", token);
await c.find("merger", { limit: 5 });
```

The server's certificate comes from its own authority: pass `ca_file` in Python, or set `NODE_EXTRA_CA_CERTS` for Node. Each client has a README with the full list. Python tests run against a real local server: `uv run pytest --rootdir sdk/python sdk/python/tests`. TypeScript tests: `node --test "test/*.test.ts"` in `sdk/typescript`.

## SCIM provisioning

If your identity provider (Entra ID, Okta, or any SCIM 2.0 client) should add and remove people and keep groups in step, point it at the server's SCIM endpoint. SCIM is a second, separate door from `/mcp` and `/api/v1`: it has its own token, and a SCIM token opens nothing else.

- **Base URL.** `https://<your server>/scim/v2`. The provider needs a bearer token (below). `GET /scim/v2/ServiceProviderConfig`, `/ResourceTypes` and `/Schemas` say what is supported: PATCH yes, filter yes (`maxResults` 200), Bulk, sort, ETags and change-password no.
- **The server must be reachable by the provider.** A cloud provider (Entra, Okta) calls your server from the internet. A server on your office network, as most teams run it, is not reachable from there. Opening that path (a reverse proxy, a VPN gateway, or the provider's on-premises agent) is a step for you as the owner; Keepfold does not do it, and the server never calls out. Without it, SCIM does not run. Add and remove people on the People page, or with the command line, as before.
- **The token.** An admin makes it on the command line (or with the admin routes under `/api/team/admin/scim/`):

```
keepfold business scim token new
keepfold business scim token list
keepfold business scim token revoke s-01example
```

`keepfold business scim token new` takes `--label` (where it will be used, such as `entra`) and `--days` (1 to 366, default 365). The token is `kfs_` and 43 characters, shown **once**; the server keeps only its SHA-256, in its own table. It works on `/scim/v2` only: `/mcp`, `/api/v1` and the web pages refuse it, and a member's, AI app's or command-line token (`kft_...`) is refused on `/scim/v2`. A revoked, expired or unknown token is a 401, and the kill switch refuses it too. It is checked on every request, so a revoke applies on the next call. There is a limit of 600 requests a minute on one token (a 429 with `Retry-After`).

**What the provider can do**

- **Users.** List (with `startIndex`, `count` and the filter), create, read, replace (PUT), PATCH (`add`, `replace`, `remove`; Entra's capital `Replace` and the string `"False"` for `active` are accepted) and delete. `userName` is the person's email, compared without regard to case. The SCIM `id` is the person's id on the server (`u-...`). `externalId` and the name (`name.formatted`, or the given and family names, or `displayName`) are stored; other attributes are ignored. A new person is a `member`, **invited**: they take a seat at their first sign-in through your provider, as for a person an admin adds. A create for an email that exists is a 409 `uniqueness`, except for a person who was deprovisioned by SCIM: they are re-activated and linked, with the same id (an admin-disabled user stays disabled and is refused with 409).
- **Groups.** List, create (with members), read, replace, PATCH (`displayName`, `externalId`, `members`, `members[value eq "u-..."]`) and delete. A SCIM group is a group the provider owns; its `externalId` is the provider's, or the group's own id when none is sent. A change to its members reaches each person's next call, like any group. At most 1,000 members in one request (a 400 `tooMany`). `excludedAttributes=members` leaves the member list out of an answer.
- **Filters.** Only `attr eq "value"`, on `userName`, `externalId`, `displayName` and `id` for users, and `displayName`, `externalId` and `id` for groups. Anything else is a 400 `invalidFilter`. A `PUT` applies the attributes it carries; it does not clear the ones it leaves out.

**What the provider cannot do**

- **Erase anyone.** Deleting a user, or setting `active` to `false`, **deprovisions** them: the person is disabled (their sign-ins end and their seat is freed), every token of theirs is revoked, and their personal space is zipped into `server/exports/` (kept 7 days) for an admin to hand over. Their personal space and pages are never removed by SCIM. Erasing a person stays an admin action (**Remove**, with its legal-hold check; see Forget and removing a person). Setting `active` to `true` enables a SCIM-deprovisioned person again (their old tokens stay revoked and they make new ones), but never re-enables someone an admin disabled (409; an admin must re-enable them in Keepfold). SCIM never deprovisions the last active admin (a 403).
- **Set or change a role.** Roles are set by an admin, on the People page. A `roles` attribute is ignored; as a PATCH path it is a 400.
- **Touch a group it does not own.** A group an admin made on the People page, or one mapped to a sign-in group, is not in any SCIM answer; its id is a 404 on every method, and it cannot be changed through SCIM.

Errors are SCIM errors (`urn:ietf:params:scim:api:messages:2.0:Error`, with `status` as text and a `scimType` where the standard has one). The `detail` is a fixed sentence: it never repeats a value you sent, and never a token. A body over the server's limit (1,000,000 bytes by default) is a 413.

**Audit.** Every SCIM action is one record whose action begins with `scim`: a token issued or revoked, a user created, updated, deprovisioned or re-activated, and a group created, updated or deleted. A record holds ids and counts only (never a name, an email, an attribute value or a token), with `via` set to `scim` and the token's id as the actor. A refused SCIM token is `auth.fail` with `via` `scim`. A deprovision's export is also recorded as `export.personal`.

## Joining from a member's computer

You need three things from your admin: the team's address (`https://...`), a **join code**, and the **CA fingerprint** (said to you by another route). The join code is a token you make yourself on the team pages, on **Apps and tokens**. Copy it when it is shown: it is shown once.

**In the Keepfold app:** open the **Business** screen, **Join a team**, and paste the address, the join code and the fingerprint.

**In a terminal:**

```
keepfold business join https://keepfold.firm.example:8443 --fingerprint AB:CD:...
```

The join code is read from standard input, never from the command line: a terminal asks for it without showing it, or you can pipe it in. Without `--fingerprint`, the command shows what it saw and asks you to confirm it matches.

Joining:
1. fetches the server's certificates and pins only the one whose fingerprint you confirmed;
2. checks the code with the server;
3. writes `~/.keepfold/team.json` (the address, the code and the pinned certificate), readable by your account only;
4. points each installed AI app's Keepfold entry at `keepfold business bridge`, and its prompt hook at `keepfold business hook`. Every file it changes is backed up first.

While you are joined, your AI apps use the team server's Keepfold, including your personal space there, instead of the Keepfold on your own computer. Your own vault is not touched, and not used by those apps until you leave.

The hook checks your own `exclude:` folders on your computer first. A prompt from an excluded folder is never sent to the server. If the server does not answer within 3 seconds, the hook falls back to a plain reminder, and your chat goes on.

To go back:

```
keepfold business leave
```

`leave` puts each AI app's settings back from the backups made when you joined, removes what the join made, and deletes `team.json`. If an app's file changed since, `leave` takes only Keepfold's entries out of it instead of overwriting your changes. Your personal space stays on the server, with the admin's rules; ask the admin to export or remove it.

## The audit trail and exports

The server writes an **audit trail**: one line per sign-in, failed sign-in, token, user or space change, grant, proposal, approval, read, write, export, backup, forget and license change. Each line says what, who, how (web, AI app, command line or the server itself), which space, and the result. It never holds a query, a title or any page text. A page is stored only as a keyed hash, so you can follow one page through the trail without the trail ever naming it. Each line also holds the hash of the line before it, so a changed or removed line shows.

On the **Audit** page admins can filter, **Verify chain** and export. On the server machine:

```
keepfold business audit verify /srv/keepfold-team
keepfold business audit list /srv/keepfold-team --action token.create --limit 20
keepfold business audit export /srv/keepfold-team audit.jsonl --since 2026-12-01
keepfold business audit trim /srv/keepfold-team --before 2026-06
```

`trim` removes whole old monthly files; `verify` still passes afterwards. The audit files are in `server/audit/` in the team root, and the key that hashes page ids is in the same folder. `keepfold business backup` copies this folder with the rest, so old hashes can still be matched after a restore.

**SIEM push and webhooks.** The chain is tamper-evident, not immutable: someone with the disk can rewrite it whole. To keep a copy outside the server, list endpoints in `team.yaml`:

```yaml
webhooks:
  - name: siem                          # letters, digits, _ and -, unique
    url: https://siem.corp.example/hook # https only, no user:password in it
    secret_env: KEEPFOLD_HOOK_SIEM      # the NAME of an environment variable on the server
    events: [auth., token.create, chain.head]   # optional; "auth." is a prefix; default is all
```

Each audit record is sent after it is written, as JSON (the fields the trail stores: page ids stay hashed, no page text). Once a day (UTC) a `chain.head` event sends the trail's last record number and hash; if the trail is ever rewritten, that hash will not match. Events wait in `server/webhooks/outbox/`, so a restart loses none; each is retried with growing pauses (5 s up to 1 hour) and after 8 failed tries moves to `server/webhooks/dead/`. A slow or down endpoint never slows the server. With `zero_egress` on, the server refuses to start when a webhook host is outside the private network; with it off, the host may be public (never a link-local address). Delivery is at least once: use the event id to drop repeats.

Each request has `X-Keepfold-Event-Id`, `X-Keepfold-Timestamp` (unix seconds) and `X-Keepfold-Signature: v1=<hex>`, the HMAC-SHA256 of `<timestamp>.<body>` keyed with the secret. The receiver recomputes it, compares in constant time and rejects a timestamp more than 5 minutes old:

```python
from keepfold_business.webhooks import verify

ok = verify(secret, request_headers, raw_body_bytes, tolerance_s=300)
```

**Exports.** An export is a zip of one space, made with the core's backup code.
- Any member can export their **own** personal space (**My export**).
- A steward of a space, or an admin, can export that space. An admin's export is written to the audit trail as an admin export.
- Exports sit in `server/exports/` for 7 days and are then removed. Once the team has a recovery key (see [Backup and recovery](#backup-and-recovery)) each one is an encrypted `.zip.age` file whose key only this server holds. Before that, they are plain zips, not encrypted: take the file where it should go, then remove it.

On the server machine, the command line does the same with the same rules:

```
keepfold business export hr --out hr.zip --root /srv/keepfold-team
keepfold business export gus@example.com --reason offboarding --root /srv/keepfold-team
keepfold business export hr --format mem --root /srv/keepfold-team
```

`--format` is `zip` (the default: the vault as it is), `okf` or `mem`. `okf` and `mem` are for handing a space to another tool or to a reviewer: the pages as Markdown that each have a `type` plus an index.md (`okf`), or a valid Portable Memory 1.2 bundle with a manifest, one line a page in `items/keepfold.page.jsonl`, the forget list as keyed hashes (never the forgotten text) in `items/keepfold.forgotten.jsonl` and a CHECKSUMS file (`mem`; `mem validate` from the portable-memory tool accepts it). Both are still one zip in `server/exports/`, made after the same role check, and both include private pages, as the zip does. The audit record of an `okf` or `mem` export also names the format.

The first exports the shared space `hr` and also copies it to a new file, `hr.zip`, a plain zip even when the one in `server/exports/` is sealed. The export stays in `server/exports/` for its 7 days either way. The second exports a person's personal space. For anyone but its owner, the person must be disabled or removed, and you must give a `--reason`, as on the pages. An admin never exports an active person's personal space. The command prints where the zip is. The audit trail records these as made by `cli`.

**Sealed exports.** With a recovery key, every export in `server/exports/` is sealed: a new key is made for each export and kept in `server/keys/export-keyring.age`, sealed to the recovery key (and to the key service, if `backup_kms` is set). That keyring is a separate file from the backup keyring: the `keyring.age` beside a backup never holds an export key, and a sealed backup leaves `server/keys/` out. `--format okf` and `--format mem` are sealed too.

- **Expiry destroys the key.** When an export is 7 days old the server destroys its key, then removes the folder. A copy of the `.zip.age` that left the folder can no longer be opened after that. If the key cannot be destroyed at that moment, the folder stays and the next run tries again. A copy of `export-keyring.age` made before the expiry still opens the export, for example in a disk snapshot or a sync service's version history.
- **The downloads are plain.** The **My export** download, a steward's or admin's space export on the pages, and the `--out` copy are plain, unencrypted zips: the server opens its own sealed file to make them. Protect that copy as you would the vault itself. The sealed original is destroyed at expiry; the copy you took is not.
- **Not included:** passphrase-encrypted exports. A sealed export has no passphrase to hand over, because its key is held by this server alone. If you need a file that someone outside can open with a passphrase, use the core's `keepfold export notes --encrypt` on a person's own notes folder; the server does not offer it.

**Export always works**, in every license state, including after the license has lapsed. See [The license](#the-license).

## Connectors

A connector is a read-only mirror of another system, kept inside the team server. It copies what the other system holds and follows the other system's own access rules: a person sees an item in Keepfold only if the source lets them see it. Keepfold never writes anything back. The items are a cache. They are not in backups, exports or legal holds, and forgetting one removes Keepfold's copy only; the original stays where it came from.

Every kind was tested on fake servers built from the vendor docs. The Microsoft kinds (SharePoint, Teams, Outlook) and the Google kinds (Drive, Gmail, Meet) have not run against a live tenant yet. The Atlassian, Linear, Notion, HubSpot, Zoom and Salesforce field names were also read from the docs only, and wait for a live check.

Someone removed at the source loses access in Keepfold within an hour, sooner when sync is healthy. Every 10 minutes the server asks the source again who may read each scope. A scope whose answer is older than 60 minutes (the default, `stale_after_minutes`) is hidden until the next good answer, so an outage can only hide items, never show them. Notion is the one exception: Keepfold cannot see Notion sharing, so only an edit of the declared readers changes who reads.

| Kind | What it mirrors | Credential | Hosts |
|---|---|---|---|
| `github` | Issues, pull requests, comments and Markdown files of one organisation | GitHub App private key | `api.github.com`, or your GitHub Enterprise Server host |
| `slack` | Threads of public and private channels the bot is in | Bot token (`xoxb-`) | `slack.com` |
| `linear` | Issues and their last 50 comments, by team | OAuth app id and secret (JSON) | `api.linear.app` |
| `notion` | Pages under the roots an admin declares | Internal integration token | `api.notion.com` |
| `sharepoint` | Files and site pages of the listed sites | Entra app certificate key | `login.microsoftonline.com`, `graph.microsoft.com`, your SharePoint host |
| `gdrive` | Files of the listed shared drives | Service account key | `oauth2.googleapis.com`, `admin.googleapis.com`, `www.googleapis.com` |
| `teams` | Threads of team channels (never chats) | Entra app certificate key | `login.microsoftonline.com`, `graph.microsoft.com` |
| `outlook` | Inbox and Sent Items of the listed mailboxes | Entra app certificate key | `login.microsoftonline.com`, `graph.microsoft.com` |
| `gmail` | Threads of the listed mailboxes | Service account key | `oauth2.googleapis.com`, `admin.googleapis.com`, `gmail.googleapis.com` |
| `confluence` | Current pages of one site | Atlassian service account (JSON) | `api.atlassian.com`, `auth.atlassian.com` |
| `jira` | Issues of one site | Atlassian service account (JSON) | `api.atlassian.com`, `auth.atlassian.com` |
| `hubspot` | Deals, tickets and their notes in listed pipelines | Private app access token | `api.hubapi.com` |
| `zoom` | AI Companion meeting summaries of one account | Server-to-Server OAuth app id and secret (JSON) | `zoom.us`, `api.zoom.us` |
| `gmeet` | Transcripts (and optionally Gemini notes) of the listed organizers' meetings | Service account key | `oauth2.googleapis.com`, `admin.googleapis.com`, `meet.googleapis.com`, `www.googleapis.com` |
| `salesforce` | Opportunities and Cases with their notes, comments and case emails | Connected app private key | `login.salesforce.com` or `test.salesforce.com`, and your My Domain host |

### Setting one up

The steps are the same for every kind. Each kind's page below gives its upstream setup, its config and its credential.

1. Create the app or account upstream, with the permissions the kind's page lists.
2. Add the connector. `--audience` says who may see the connector at all (`*`, a group or a person); the source's own rules narrow it further. `--config` is a JSON object with no secrets in it. Connector configuration lives in the database, not in `team.yaml`; the one `team.yaml` key a connector needs is `zero_egress_except_connectors`, below.
3. Put the credential in with `keepfold business connector credential <id> --root /srv/keepfold-team`. It reads the credential from standard input or a hidden prompt, never from an argument, and it goes into the server's credential store: never into `team.yaml`, the database, the audit trail or the logs. A private key is piped from its file, for example `keepfold business connector credential sp < key.pem`, and is kept as given (up to 8192 bytes).
4. Under `zero_egress`, name the connector in `team.yaml` (see [Zero egress and connectors](#zero-egress-and-connectors)).
5. Turn it on with `keepfold business connector enable <id> --root /srv/keepfold-team`. `keepfold business connector list` shows each connector, whether it is on and whether its credential is set.

Every kind also takes these optional settings in its config. A value outside its range is refused.

| Setting | Default | Range |
|---|---|---|
| `stale_after_minutes` | 60 | 15 to 1440 |
| `changes_every_minutes` | 5 | 1 to 1440 |
| `acl_every_minutes` | 10 | 1 to 1440, and below `stale_after_minutes` |
| `identities_every_minutes` | 60 | 1 to 1440 |
| `reconcile_every_minutes` | 1440 (60 for Linear, Notion, Teams, Confluence, Jira, HubSpot, Zoom and Salesforce) | 60 to 10080 |
| `max_requests` | 600 | 1 to 600 (a run's budget; it can only be lowered) |
| `max_items` | 200000 (3000 for SharePoint) | 1 to 200000 |
| `max_age_days` | none (90 for Teams) | 1 to 36500 |

The server matches people to their accounts at the source by verified email where the source vouches for it. An admin maps the rest by hand: `keepfold business connector map github --ext 4242 --user x --root /srv/keepfold-team` (`--ext` is the source's account id, `--list` shows the mappings, `--remove` drops one). A source account with no Keepfold user mapped to it grants nobody. Linear and Notion do not say an email is verified, so their emails map only when the domain is one of the `domains` of an identity provider in `team.yaml`; with none listed, only an admin mapping works.

### The GitHub connector

It mirrors one GitHub organisation, through a GitHub App.

**Upstream.** Create a GitHub App for the organisation. Give it read-only access only: Metadata, Issues, Pull requests and Contents on repositories, and Members on the organisation. Install it on the organisation and note the App id and the installation id. Make a private key for the App and keep the `.pem` file. No permission is a write permission.

**Config and credential.** `org` (the organisation login), `app_id` and `installation_id` are required. `host` (a GitHub Enterprise Server name only, not an address with a path), `max_files_per_repo` (0 to 5000, default 500) and `max_file_kb` (1 to 256, default 256) are optional. The credential is the App's private key.

```
keepfold business connector add github --kind github --audience '*' --config '{"org": "acme", "app_id": "123456", "installation_id": 7890123}' --root /srv/keepfold-team
```

**What it mirrors.** For each repository the App can see: issues and pull requests, their conversation comments, and the Markdown files on the default branch. Review comments and wikis are left out. Nothing else is read.

**Who may see an item.** A public repository is open to everyone the connector's audience names. A private repository is open to the people GitHub lists as able to read it: direct collaborators, outside collaborators, team members and organisation members through the base permission. An internal repository adds every member of the organisation. A person is matched by GitHub's numeric user id, never by login, because a login can be renamed and re-used. A person GitHub does not list sees nothing.

**Removing someone.** A person removed upstream loses the repository at the next ACL pass (10 minutes by default). A repository the App can no longer see is deleted at once. A repository whose collaborator list cannot be read keeps its last list until `stale_after_minutes`, then hides.

**Hosts.** `api.github.com`, or the Enterprise Server host in `host`.

### The Slack connector

It mirrors the public and private channels of one workspace, read with a bot token.

**Upstream.** Create a Slack app in the workspace and install it. Give the bot these scopes, all read-only: `channels:read`, `groups:read`, `channels:history`, `groups:history`, and for people `users:read` and `users:read.email`. Never give it `im:*`, `mpim:*` or a write scope. Invite the bot to each channel to mirror: a channel the bot is not in is not mirrored. The credential is the bot token that starts with `xoxb-`; any other token kind, a user token included, is refused before a request is made.

**Config.** `workspace` is required: the subdomain of `acme.slack.com`, used for links only. `history_per_minute` (1 to 50, default 1) is how many history calls and how many replies calls the connector makes in a minute. `page_size` (1 to 200, default 15) is the messages asked per call. `thread_days` (0 to 30, default 1) is how far back a late reply to an old thread is looked for. The defaults fit an app that Slack rate-limits strictly. If the app is an internal app of the workspace, raise `history_per_minute` and `page_size`.

```
{"workspace": "acme", "history_per_minute": 40, "page_size": 200}
```

**What it mirrors.** Threads: a root message with all its replies is one item, and a message without replies is its own item. Messages written by apps and webhooks are left out. Direct messages and group direct messages are never listed, asked for or stored, even if the token could see them. An archived channel is not mirrored.

**Who may see an item.** The members of the channel. A public channel is not open to everyone: only its members read it, which is narrower than in Slack. A Slack user with no Keepfold user mapped to them grants nobody. A member list that cannot be read whole fails the scope, and the scope keeps its last list.

**Removing someone.** A person who leaves a channel loses it at the next ACL pass. A channel that is archived, or that the bot has left, is gone at once and its items go with it. If the member list cannot be read, the last list stands until `stale_after_minutes`, then the channel hides.

**Hosts.** `slack.com`.

**Limits.** With the default of one history call a minute, the first sweep of a busy workspace takes a long time; that is Slack's limit for most apps, not a fault. A thread older than `thread_days` is refreshed by the reconcile, which also finds deleted messages (daily by default). A restart loses the queue of threads waiting to be refreshed; the next listing may read a thread twice and never misses one. A thread whose replies fail three turns in a row is skipped in that sweep so it cannot stall its channel.

### The Linear connector

It mirrors one Linear workspace's issues, through an OAuth app that acts as itself.

**Upstream.** Create an OAuth app in Linear and turn on its client credentials grant with the `read` scope. The scope is read-only. The credential is JSON, `{"client_id": "...", "client_secret": "..."}`. A personal API key is refused before a request, because it carries one person's private-team access. The app sees every public team. Add the app to each private team to mirror: a team it cannot see is not mirrored.

**Config.** None of its own, only the settings in the table above. Linear has no feed for hard deletes, so the reconcile runs hourly by default.

```
{}
```

**What it mirrors.** Issues: title, description and the last 50 comments, by team. Documents, projects and per-issue sharing are not mirrored.

**Who may see an item.** A public team is read by every active, non-guest user of the workspace and by the team's own members (so a guest who belongs to the team reads it). Any other team, and any team whose visibility is missing or unknown, is read by its members only. Nothing is open to everyone. The readers are worked out from visibility and membership, not from what an answer contains. A guest or an inactive user never maps from an email.

**Removing someone.** A person removed from a team loses read at the next refresh of the team's member list. A member list that no pass confirms for `stale_after_minutes` is emptied, so only direct grants remain. A change of a team's visibility shows at the next ACL pass. An archived issue is deleted by the next changes pass, and a hard delete by the hourly reconcile.

**Hosts.** `api.linear.app`.

**Limits.** The app token lives in memory only, at most 24 hours. A rate limit pauses the turn.

### The Notion connector

It mirrors the pages under roots an admin declares, for the readers the admin declares. **Keepfold cannot see Notion sharing; the readers you declare are the readers.** Notion's API has no per-page reader list, so Keepfold does not guess one. Nothing is mirrored until a root is declared.

**Upstream.** Create an internal integration in Notion with the read content and read user information (with email) capabilities, and share each root page with it. An integration sees only what is shared with it. The credential is the integration token. Nothing is written upstream.

**Config.** `roots` is a list of up to 50 entries, each `{"page": "<page id>", "readers": [...]}`. A root with no readers is refused. A reader is `user:<Notion user id>`, `group:<name>` or `domain:<domain>`. `groups` (optional, up to 100) maps a lower-case group name to 1 to 1000 Notion user ids.

```
{"roots": [{"page": "0f3c1b9a2d4e4f6a8b7c9d0e1f2a3b4c", "readers": ["group:eng", "user:11111111-2222-3333-4444-555555555555"]}],
 "groups": {"eng": ["11111111-2222-3333-4444-555555555555", "66666666-7777-8888-9999-000000000000"]}}
```

**What it mirrors.** Pages: the pages, database rows and child pages below each declared root, read as plain text. A page's public link is never read. Text stops at 5 levels of blocks and 2000 blocks a page; the tree is walked at most 10 pages deep and 5000 pages a root; child pages beyond those cuts are not mirrored.

**Who may see an item.** The declared readers of the page's root. A root nested inside another root is read only by people who are readers of both: the readers are the intersection of every declared root above the page, and an empty intersection reads for nobody. A `domain:` reader meets only the same `domain:` reader. Nothing is public. A person not declared reads nothing.

**Removing someone.** Notion sharing changes upstream do not reach Keepfold. A revocation takes effect when an admin edits the declaration (the server audits every edit as `connector.update`, with the actor), at the next ACL pass. A page put in the trash leaves at the next changes pass; a page moved out of the tree leaves at the hourly reconcile; a root that Notion no longer shows goes stale and hides at `stale_after_minutes`.

**Hosts.** `api.notion.com`.

**Limits.** An edit is seen at minute resolution, so a page edited in the same minute as the last walk is read again, never missed. The kind defaults to an hourly reconcile.

### The SharePoint connector

It mirrors the document libraries of the sites an admin lists, read as an Entra app with a certificate.

**Upstream.** Register an app in Microsoft Entra ID, add a certificate to it, and note the tenant id, the application (client) id and the certificate's SHA-256 thumbprint (the SHA-1 thumbprint the portal shows first is refused). Give the app these application permissions: `Sites.Read.All`, `Files.Read.All`, `GroupMember.Read.All`, `User.Read.All` and `Domain.Read.All`. All are read-only. Never give it `Sites.FullControl.All`. The credential is the certificate's RSA private key (2048 bits or more, PEM or DER).

**Config.** `tenant` (the directory id or its domain name; `common`, `organizations` and `consumers` are refused), `client_id`, `thumbprint` and `sharepoint_host` are required, and `sites` is a list of 1 to 20 entries of the form `<sharepoint host>:/sites/<name>` on that host. `authority` and `graph_host` are optional and name another Microsoft cloud.

```
{"tenant": "00000000-0000-0000-0000-000000000001", "client_id": "00000000-0000-0000-0000-000000000002", "thumbprint": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "sharepoint_host": "acme.sharepoint.com", "sites": ["acme.sharepoint.com:/sites/handbook"]}
```

**What it mirrors.** One item per file in a library of a listed site, for `.docx`, `.xlsx`, `.pptx`, `.txt`, `.md`, `.markdown` and `.csv`, and one per site page (`.aspx`, its text web parts). A PDF, an image or a folder is left out. Personal OneDrives are not mirrored: only the listed sites are read.

**Who may see an item.** The people and groups the item's permission list gives a role that reads (read, write or owner, and the SharePoint roles that include read). An Entra group's members come from the group's flat member list; a SharePoint site group is expanded through SharePoint's own API. A sharing link counts only when it names specific people. Grants nobody: a link for the whole organisation, an anonymous link, "Everyone" and "Everyone except external users", and any guest.

**Removing someone.** Permissions are re-read at every ACL pass, and a site group is expanded again each pass even when the permission list is unchanged, so a person removed from a site group loses read at the next pass. A person removed from an Entra group loses read when the group's member list refreshes. A permission list or site group that cannot be read whole keeps its last good state until `stale_after_minutes`, then hides. A deleted file is deleted by the next changes pass.

**Hosts.** `login.microsoftonline.com`, `graph.microsoft.com` and the SharePoint host in `sharepoint_host` (or the `authority` and `graph_host` you named).

**Limits.** At most 3000 items by default (`max_items`), because reading one item's permissions costs five SharePoint units. Permission changes are not taken from the change feed (that needs `Sites.FullControl.All`), so only the ACL pass sees them. File bytes come from each file's pre-authenticated download link, which is never logged or stored.

### The Google Drive connector

It mirrors the files of the shared drives an admin lists, read through a service account with domain-wide delegation. My Drive is not mirrored.

**Upstream.** In Google Cloud, create a service account and a key for it. In the Google Workspace admin console, a super admin authorizes the service account's client id for domain-wide delegation with these scopes: `drive.readonly` and four Directory scopes: `admin.directory.user.readonly`, `admin.directory.group.readonly`, `admin.directory.domain.readonly` and `admin.directory.group.member.readonly`. All are read-only. Delegation can take up to 24 hours to apply. The delegated user (`admin` below) must be a Manager of every listed shared drive, so that the permission lists are whole, and must hold read-only Directory roles. The credential is the service account's private key in PEM form (the `private_key` value of the key file, not the whole JSON file).

**Config.** `client_email` (the service account's address, ending `.gserviceaccount.com`), `key_id`, `admin` and `drives` (1 to 50 shared drive ids) are required. `customer` (default `my_customer`) and `max_files` (1 to 5000, default 5000) are optional.

```
{"client_email": "<name>@<project>.iam.gserviceaccount.com", "key_id": "0123456789abcdef", "admin": "drive-admin@example.com", "drives": ["0AAAAAAAAAAAAAAAAAAAA"]}
```

**What it mirrors.** One item per file of the listed shared drives. Docs and Slides are read as text, Sheets as CSV (the first sheet), text and Markdown files as they are, and `.docx`, `.pptx` and `.xlsx` through the Office reader. Other types, a file over 4 MB, and an export Drive refuses are not mirrored. At most `max_files` files, the oldest by creation, so a new file never displaces an old one.

**Who may see an item.** The user, group and domain permissions on the file, inherited ones included. A user is matched by the Directory, so an outside or deleted account grants nothing. A domain permission counts only when the file is discoverable and the Directory marks the domain verified. Grants nobody: `anyone`, a link-only domain permission, a target audience, published or metadata-only views, and an unknown type or role. A file under a limited-access folder, or itself limited, is not mirrored, and neither is a file whose folder chain cannot be followed up to a listed drive.

**Removing someone.** The ACL pass re-reads every file each `acl_every_minutes`, because Drive's change feed may not show sharing edits. A person removed from a file loses it at the next pass; one removed from a group, at the next group refresh. A file not re-verified within `stale_after_minutes` is invisible. A removed, trashed, moved-out or newly limited file is deleted at once by the changes pass.

**Hosts.** `oauth2.googleapis.com`, `admin.googleapis.com` and `www.googleapis.com`.

**Limits.** The ACL pass costs one request per file per pass: 5000 files take about nine 600-request turns, and the changes pass waits meanwhile. Oversize and unsupported files are fetched again at each reconcile.

### The Teams connector

It mirrors the channels of the teams an admin lists, read as an Entra app with a certificate. Chats are never read: no chat path exists in the module.

**Upstream.** Register an Entra app with a certificate, as for SharePoint. Give it these application permissions, all read-only: `ChannelMessage.Read.All`, `ChannelMember.Read.All`, `TeamMember.Read.All`, `Channel.ReadBasic.All`, `Team.ReadBasic.All`, `User.Read.All` and `Domain.Read.All`. `ChannelMessage.Read.All` is a protected API: the tenant files a request with Microsoft before it works. The credential is the certificate's private key.

**Config.** `tenant`, `client_id` and `thumbprint` as for SharePoint, and `teams`: the word `all`, or a list of 1 to 200 team ids. `authority` and `graph_host` are optional. The kind defaults `reconcile_every_minutes` to 60 and `max_age_days` to 90.

```
{"tenant": "00000000-0000-0000-0000-000000000001", "client_id": "00000000-0000-0000-0000-000000000002", "thumbprint": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "teams": ["00000000-0000-0000-0000-0000000000a1"]}
```

**What it mirrors.** One item per thread (a root message and its replies) of every standard, private and shared channel of the listed teams. System events and deleted messages are left out.

**Who may see an item.** A standard channel is read by the members of its team. A private or shared channel is read by its own members. A member counts only when the tenant's directory lists them as an enabled member: a guest, a user from another tenant, a disabled user, and anything that is not an Entra user grant nobody, even with an admin mapping. A member list that cannot be read whole fails that channel and keeps its last list.

**Removing someone.** A person removed from a private channel loses it at the next ACL pass. A person removed from a team loses its standard channels when the team's member list refreshes. A refused list keeps the last good state until `stale_after_minutes`, then hides. A deleted channel takes its threads with it; a deleted message is deleted by the changes pass, or at the hourly reconcile when Microsoft does not return it.

**Hosts.** `login.microsoftonline.com` and `graph.microsoft.com` (or the `authority` and `graph_host` you named).

**Limits.** A shared channel's whole message list is re-read each sweep. `teams: all` lists up to 200 teams, and it is documented by Microsoft but has not run against a live tenant; list team ids to go past 200. The first sweep reaches back `max_age_days`.

### The Outlook connector

It mirrors the Inbox and Sent Items of the mailboxes an admin lists, and no other mailbox, read as an Entra app with a certificate.

**Upstream.** Register an Entra app with a certificate, as for SharePoint. Give it these application permissions, all read-only: `Mail.Read`, `User.Read.All`, `GroupMember.Read.All` and `Domain.Read.All`. `Mail.Read` reaches every mailbox in the tenant until it is scoped. Scope it to the listed mailboxes with RBAC for Applications in Exchange and remove the Entra-level consent for it. Keepfold cannot check this. `rbac_confirmed: true` is the admin's statement that this was done, and the config is refused without it. The credential is the certificate's private key.

**Config.** `tenant`, `client_id` and `thumbprint` as for SharePoint, `rbac_confirmed` (must be `true`) and `mailboxes` (1 to 50): an Entra object id for a user mailbox, or `{"id": "<object id>", "readers_group": "<Entra group id>"}` for a shared mailbox. A shared mailbox without `readers_group` is refused. Mailboxes not listed are never read.

```
{"tenant": "00000000-0000-0000-0000-000000000001", "client_id": "00000000-0000-0000-0000-000000000002", "thumbprint": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "rbac_confirmed": true,
 "mailboxes": ["00000000-0000-0000-0000-0000000000b1", {"id": "00000000-0000-0000-0000-0000000000b2", "readers_group": "00000000-0000-0000-0000-0000000000c1"}]}
```

**What it mirrors.** One item per message in the Inbox or Sent Items of a listed mailbox: subject, text, sender, time and link. Attachments, other folders, drafts and conversation grouping are left out. Mail text is untrusted and always marked external.

**Who may see an item.** A user mailbox is read by its owner alone, and only while the owner is an enabled member of the tenant. FullAccess holders and delegates are not mirrored: Microsoft Graph cannot list them, and Keepfold does not run Exchange PowerShell. A shared mailbox is read by the members of its `readers_group`, which is the admin's declaration, not what Exchange enforces. Anything unreadable or unknown grants nobody.

**Removing someone.** An owner who is disabled or leaves loses the mailbox at the next ACL read. A person removed from a `readers_group` loses it when the group's member list refreshes; if the list cannot be read, the last good list stands until `stale_after_minutes`, then hides. A mailbox taken out of the config, or deleted upstream, goes at the next scope pass and its items are deleted. A turn that cannot list the mailboxes hides everything at `stale_after_minutes`.

**Hosts.** `login.microsoftonline.com` and `graph.microsoft.com` (or the `authority` and `graph_host` you named).

**Limits.** A message moved between the two folders can show again only at the next reconcile. With `max_age_days` set, only mail received since then is read.

### The Gmail connector

It mirrors the mailboxes an admin lists, read through a service account with domain-wide delegation, one delegated token per mailbox.

**Upstream.** Create a service account and a key, and have a super admin authorize its client id for domain-wide delegation, as for Google Drive, with these scopes: `gmail.readonly` and the same four read-only Directory scopes as for Google Drive. The only scope that is not read-only is `gmail.settings.basic`. Keepfold asks for it only when Gmail refuses `gmail.readonly` for the list of a mailbox's delegates, uses it for no other call, and sends only GET with it. Authorize it too if that refusal happens in your domain. The credential is the service account's private key in PEM form.

**Config.** `client_email`, `key_id` and `admin` (a Directory reader) as for Google Drive, and `mailboxes` (1 to 50 email addresses). `customer` and `max_threads` (1 to 20000 per mailbox, default 2000, the newest) are optional. A listed address the Directory does not know as an active user is not mirrored.

```
{"client_email": "<name>@<project>.iam.gserviceaccount.com", "key_id": "0123456789abcdef", "admin": "dir-admin@example.com", "mailboxes": ["ceo@example.com"]}
```

**What it mirrors.** One item per thread of a listed mailbox. A thread with any message labelled spam, trash, draft or chat is not mirrored, and a thread that gains such a label is deleted. Text comes from the plain-text parts (an HTML-only part is reduced to text); attachments are never read. Mail is marked external.

**Who may see an item.** The mailbox's owner, and each delegate the owner has accepted who is an active user of the Directory. A delegate who is external, pending, rejected, expired or unknown grants nobody. Gmail allows up to 1000 delegates (raised from 25 in January 2021); a longer list is refused as not one Gmail sends. Admin access to a mailbox is not mirrored. Nothing is public.

**Removing someone.** A delegate removed upstream loses the mail at the next ACL pass. A mailbox taken out of the config, or whose owner leaves the Directory, goes at the next scope pass and its items are deleted. If the delegate list cannot be read, the last list stands until `stale_after_minutes`, then the mailbox hides.

**Hosts.** `oauth2.googleapis.com`, `admin.googleapis.com` and `gmail.googleapis.com`.

**Limits.** A mailbox of 2000 threads takes about four 600-request turns to fetch, and the ACL pass waits meanwhile. Gmail keeps history for about a week: a mailbox idle longer is listed again, and a thread trashed meanwhile is removed by the next reconcile (daily), not at once.

### The Confluence connector

It mirrors one Confluence Cloud site's current pages, under the page restrictions of the site.

**Upstream.** Create a service account in Atlassian admin with an OAuth 2.0 credential (client credentials), and add it to every space to mirror: a page it cannot see is not mirrored. Give the credential these read-only granular scopes: `read:page:confluence`, `read:content.metadata:confluence`, `read:folder:confluence`, `read:whiteboard:confluence`, `read:database:confluence`, `read:space:confluence`, `read:space` + `.permission` + `:confluence`, `read:configuration:confluence`, `read:content-details:confluence`, `read:group:confluence` and `read:user:confluence`. The credential is JSON: `{"client_id": "...", "client_secret": "..."}`, plus `"org_api_key"` if you want email mapping (see below).

**Config.** `cloud_id` (the site's UUID) is required. `org_id` (the Atlassian organization id), `site` (a name under `atlassian.net`) and `max_pages` (1 to 50000, default 5000, the most recently modified) are optional. Without `org_id` and the `org_api_key`, only admin mappings work.

```
{"cloud_id": "00000000-0000-0000-0000-0000000000d1", "org_id": "00000000-0000-0000-0000-0000000000d2", "site": "acme.atlassian.net"}
```

**What it mirrors.** Pages with the status current, as plain text from the page body. Macros are dropped with their bodies. Blog posts, folders and whiteboards are not mirrored. Archived and trashed pages are deleted.

**Who may see an item.** No Confluence endpoint lists a page's viewers, so Keepfold works them out: the space's readers, narrowed by the view restriction of every ancestor and of the page itself. With no restriction, the readers are the space's users and groups. With any restriction, they are the intersection, as users. Grants nobody: the access classes (anonymous, authenticated users, all licensed users), principals of any other type, public links (never asked for), a group that no longer exists, app and customer accounts, a restriction that names nobody (for example one to an Atlassian Team, which the APIs do not list), and a node whose state Keepfold does not know. Guests map to a team user only through the identity mapping, which they normally fail. A site in a role mode Keepfold cannot read (`ROLES_TRANSITION`) fails the scope with `roles_mode`, and nothing from that scope is mirrored.

**Removing someone.** A restriction change does not change a page's modified time, so the ACL pass re-reads every page, and a restriction added upstream hides the page at the next pass. The space's readers and each ancestor's restriction are cached for 5 minutes, so at the default settings the next pass sees a revocation. A group change re-expands within `stale_after_minutes`. A page that moves takes the readers of its new place. A trashed page leaves at the next changes pass; a purged page, at the hourly reconcile. A failing page fails its scope only, and the last list stands until `stale_after_minutes`.

**Hosts.** `api.atlassian.com` and `auth.atlassian.com` (the token host).

**Limits.** The ACL pass costs about 3 requests a page plus one per restricted node, so on a site near 5000 pages raise `acl_every_minutes`. Email mapping reads the organization's managed accounts only, and only with `org_id` and `org_api_key`.

### The Jira connector

It mirrors one Jira Cloud site's issues, under the browse rules of each project's permission scheme.

**Upstream.** Create a service account in Atlassian admin with an OAuth 2.0 credential (client credentials). It needs Browse Projects on every project to mirror and Administer Jira, so that it can read the permission schemes and the project role actors. That is a broad account whatever the scopes are: keep its credential only in the server's credential store. Give the credential these read-only scopes: `read:jira-work`, `read:jira-user`, `read:permission-scheme:jira` and `read:project-role:jira`, plus the scopes that let it list groups and their members. The credential is JSON, as for Confluence.

**Config.** `cloud_id` is required; `org_id` and `site` are optional, as for Confluence.

```
{"cloud_id": "00000000-0000-0000-0000-0000000000d1", "org_id": "00000000-0000-0000-0000-0000000000d2"}
```

**What it mirrors.** Issues of the live projects the account can browse: summary, description and the last 50 comments, as text. A comment limited to a role or group, and an internal Service Management comment, is left out. An issue with an issue security level is never mirrored, and a level added later removes the issue at the next reconcile.

**Who may see an item.** The people who may browse the project, worked out from its permission scheme: groups, named users, project roles and the project lead. Grants nobody: `anyone`, application roles, reporter, assignee, custom-field holders and any holder type Keepfold does not know. A team-managed project, which has no scheme, stays hidden.

**Removing someone.** A person removed from a group loses read at the next refresh of the group's member list. A scheme change shows at the next ACL pass. A failing project keeps its last list until `stale_after_minutes`, then hides. A moved issue takes the readers of its new project. There is no deletion feed: a deleted issue is removed by the hourly reconcile.

**Hosts.** `api.atlassian.com` and `auth.atlassian.com` (the token host).

**Limits.** The field names were read from the published API shapes and have not been checked against a live site. Email mapping needs `org_id` and `org_api_key`, as for Confluence.

### The HubSpot connector

It mirrors the deals and tickets of the pipelines an admin lists, with their notes, read through a HubSpot private app token. Contacts, companies and logged emails are never read.

**Upstream.** Create a private app in HubSpot and give it these read-only scopes: `crm.objects.deals.read`, `crm.objects.tickets.read`, `crm.objects.owners.read`, `settings.users.read` and `settings.users.teams.read`. HubSpot's scope list names no scope for notes, calls and meetings. If the notes read is refused (a 403 on `/crm/v3/objects/notes`), check the "Required Scopes" part of that endpoint's reference page and add what it names. Add no write scope. The credential is the private app's access token, as it is shown once.

**Config.** `pipelines` and `view_rules_confirmed` are required. Other keys are optional.

- `pipelines`: the pipeline ids to mirror, for each of `deals` and `tickets` that `objects` lists, as `{"deals": ["default"], "tickets": ["0"]}`. A pipeline HubSpot does not know stops the sync. Records in other pipelines are never read for text.
- `view_rules_confirmed`: must be `true`. It states that the listed pipelines have no access restriction and that the mirrored fields (deal name, stage, close date and description; ticket subject, content and stage; note, call and meeting text) have no field permission. HubSpot's API cannot show either, so the config is refused without it.
- `objects`: a subset of `deals`, `tickets`, `notes`, `calls` and `meetings`. The default is `deals`, `tickets` and `notes`. At least one of `deals` and `tickets` is needed.
- `team_view` (default `false`): see below.
- `all_viewers`: HubSpot user ids that hold the "All" view of deals and tickets. They read every mirrored record.
- `deny_users`: HubSpot user ids that read nothing, even a record they own. A user id in `all_viewers` or `deny_users` that HubSpot does not list stops the sync.

The kind defaults `reconcile_every_minutes` to 60.

```
{"pipelines": {"deals": ["default"], "tickets": ["0"]}, "view_rules_confirmed": true, "objects": ["deals", "tickets", "notes"]}
```

**What it mirrors.** One item per deal, ticket, note (and call and meeting, when listed) in the listed pipelines. A note, call or meeting is mirrored only when it is attached to a mirrored deal or ticket. A property that your portal marks sensitive is never read.

**Who may see an item.** HubSpot's API does not show what each seat may view, so Keepfold grants only what it can prove or what you declare. A deal or ticket is read by its owner, by every Super Admin, and by the `all_viewers`. With `team_view: true`, which states that every primary member of every team has team view or wider on deals and tickets, the owner's primary team reads it too. Secondary team members and parent teams read nothing. An unassigned record, an archived owner and an owner without a user grant nobody beyond the Super Admins and `all_viewers`. A note, call or meeting is read by everyone who reads any of its mirrored deals and tickets. A seat whose CRM view right is "None" can still read the records it owns, because the API does not show that right. List such a seat in `deny_users`.

**Removing someone.** A change of owner shows at the next ACL pass. A person removed from a team, or deactivated, loses read at the next refresh of the team list. A deleted or merged record, and one that leaves a listed pipeline, is removed at the next scopes pass. A failing list keeps the last ACL until `stale_after_minutes`, then hides.

**Hosts.** `api.hubapi.com`.

**Limits.** Keepfold reads at most four searches a second and 600 requests a turn. A 429 pauses the connector for the time HubSpot names, or 60 seconds. The listing reads every record of each listed object, so an object with more than 60 000 records stops with `too_many_pages`. The field names were read from the published API shapes and have not been checked against a live portal.

### The Zoom connector

It mirrors the AI Companion meeting summaries of one Zoom account. Only the meeting's host may read a summary.

**Upstream.** In the Zoom App Marketplace, create a Server-to-Server OAuth app for the account and activate it. Give it these granular scopes, all read-only: `meeting:read:list_summaries:admin`, `meeting:read:summary:admin` and `user:read:list_users:admin`. Zoom's scope page is the authority for the exact names, and the last one was not checked there yet. AI Companion meeting summaries must be turned on for the account. The credential is JSON with the app's client id and secret: `{"client_id": "...", "client_secret": "..."}`.

**Config.** `account_id` (the Zoom account id) is required. `users` (1 to 500 Zoom user ids or emails) is optional: only the meetings those people host are mirrored. The default is every host.

```
{"account_id": "AAAAAAAAAAAAAAAAAAAAAA"}
```

**What it mirrors.** One item per meeting summary of the last 365 days (or `max_age_days`): the topic, the start time, the overview, the details and the next steps, as text. Recordings, transcripts, chat, whiteboards, Zoom Docs, webinars and phone are not mirrored. Zoom serves transcript and recording files through a redirect, and the server follows no redirect.

**Who may see an item.** The host of the meeting, and only while the host is an active user of the Zoom account. A host who is unknown, pending, inactive or a Zoom Room grants nobody: the summary is stored and stays invisible. Zoom's setting that shares a summary with participants names nobody through the API, and share links and passcodes are link-based, so none of them grants anything. Account admins grant nothing. This is narrower than Zoom. Zoom does not say that an email is verified, so a host maps to a Keepfold user only when the email's domain is one of the `domains` of an identity provider in `team.yaml`, or when an admin maps the host by hand.

**Removing someone.** A host who leaves the account, or is deactivated, loses the summaries at the next ACL pass. An edited summary is fetched again by the changes pass. Zoom has no deletion feed: a deleted summary is removed by the hourly reconcile, or by the next scopes pass.

**Hosts.** `api.zoom.us` and `zoom.us` (the token host).

**Limits.** The server lists a year of summaries in windows of at most 30 days at each scopes pass, about 13 requests for a quiet account and more for a busy one. A daily Zoom limit pauses the connector until the time Zoom names; a limit with no time pauses it 60 seconds.

### The Google Meet connector

It mirrors the transcripts of the meetings the listed organizers held, and optionally the Gemini notes of those meetings. Meet saves each one as a Google Doc in the organizer's Drive, and the server reads the Doc through a service account with domain-wide delegation.

**Upstream.** In Google Cloud, create a service account and a key for it, as for the Google Drive connector. In the Google Workspace admin console, a super admin authorizes the service account's client id for domain-wide delegation with these scopes: `meetings.space.readonly`, `drive.readonly` and the four Directory scopes the Drive connector lists, all read-only. Delegation can take up to 24 hours to apply. Each listed organizer needs meeting transcripts to be switched on. The credential is the service account's private key in PEM form.

**Config.** `client_email`, `key_id`, `admin` and `organizers` (1 to 500 email addresses of the people who hold the meetings) are required. `customer` is optional, as for Drive. `notes` (true or false, default false) also mirrors Gemini notes. It is off by default because Google may still offer that part of the Meet API only as a preview.

```
{"client_email": "<name>@<project>.iam.gserviceaccount.com", "key_id": "0123456789abcdef", "admin": "meet-admin@example.com", "organizers": ["host@example.com"]}
```

**What it mirrors.** One item per Doc: its text under a header with the meeting code and the start and end time. A Doc counts only when it is a Google Doc in the organizer's own Drive, not in the trash, and the organizer is its only owner. A Doc in a shared drive, or one the host owns while the listed organizer only attended, is not mirrored under that organizer. It is mirrored under the host if the host is listed. Recordings, chat and participant lists are not mirrored. An organizer who is not an active Directory user, or whose access Google refuses, is skipped.

**Who may see an item.** The Doc's own Drive permissions, read as its owner so that the list is whole: a named user, a group and a discoverable verified domain. Grants nobody: anyone, anyone with the link, a link-only domain, an outside user and a deleted account. A list that cannot be read whole writes no access list, and the last good one stands until `stale_after_minutes`.

**Removing someone.** The ACL pass reads each Doc again every `acl_every_minutes`. A person removed from a Doc loses it at the next pass, and one removed from a group at the next group refresh. A trashed Doc, or one whose owner changed, is gone at once at the next pass. The changes pass also deletes a trashed or removed Doc and fetches an edited one again.

**Hosts.** `oauth2.googleapis.com`, `admin.googleapis.com`, `meet.googleapis.com` and `www.googleapis.com`.

**Limits.** A meeting whose transcript is still being written is asked again for up to 7 days, and one with no transcript yet for 2 hours. The server remembers finished meetings only until it restarts, so the first turns after a restart spend requests listing them again. The ACL pass costs two requests per Doc per pass. Zoom and Meet fixtures were written from the docs only: neither connector has run against a live account yet.

### The Salesforce connector

It mirrors one Salesforce org's Opportunities and Cases, with their notes, case comments and case emails, under Salesforce's own record access. A person reads a record in Keepfold only when Salesforce says they can read it and they hold read on every field Keepfold mirrors.

**Upstream.** Create an integration user and a connected app (or External Client App) that uses the OAuth 2.0 JWT bearer flow. Upload a certificate for it, give it the OAuth scope `api`, and pre-authorize the integration user for the app. Salesforce has no read-only OAuth scope, so read-only is the integration user's own permissions. The user needs these, and no edit right of any kind:

- Read and View All on Opportunity and Case, so that record access can be asked for every mapped user.
- View Setup and Configuration, to read field and object permissions, permission set assignments and the user list.
- View Restriction and Scoping Rules, to read restriction rules (see Limits).
- API Only, so the account cannot sign in.

The credential is the certificate's RSA private key (PEM or DER, 2048 bits or more).

**Config.** `host` (your My Domain host, ending in `.my.salesforce.com`), `client_id` (the app's consumer key) and `username` (the integration user's username) are required. `login_host` is `login.salesforce.com` (the default) or `test.salesforce.com` for a sandbox. `objects` is `opportunity`, `case` or both (the default). `notes` (default true) turns notes on or off, and `emails` (default false) turns Case emails on. `max_records` (default 5000, 1 to 50000) caps the records of each object, newest first.

```
{"host": "acme.my.salesforce.com", "client_id": "3MVG9...", "username": "keepfold@example.com", "emails": true}
```

This kind checks access every 30 minutes (`acl_every_minutes`) and reconciles every 60.

**What it mirrors.** Opportunity name, stage, close date, next step and description (not the amount). Case subject, status and description, with its case comments inside the Case item. A classic Note that is not private, a ContentNote linked to a mirrored record, and, when `emails` is on, the emails of a mirrored Case. Not read: tasks, events, accounts, contacts, leads, files and custom objects.

**Who may see an item.** For each person who is mapped to a Salesforce user, Keepfold asks Salesforce whether they can read the record. That answer already covers sharing rules, the role hierarchy, territories, teams and View All. Keepfold then keeps only people who can read the object and every mirrored field. A permission that reaches a field only through a permission set group grants nothing. A note, a case comment and a case email take the readers of their record. A ContentNote takes the readers of every mirrored record it is linked to, and a note with no mirrored record is not mirrored. Portal, community, guest and integration users never read. A person nobody mapped to a Salesforce user is never asked about and reads nothing.

The people are matched to Salesforce users by the user's federation id (a single sign-on name that is an email), or by hand: `keepfold business connector map sf --ext 005000000000001AAA --user x --root /srv/keepfold-team`. Salesforce does not say an email is verified, so an email matches only for a domain listed under an identity provider in `team.yaml`. A person who was just mapped reads nothing until the next ACL pass.

**Removing someone.** A change of sharing does not touch the record, so it shows at the next ACL pass, 30 minutes at most. A user made inactive leaves every record at that pass. A failing batch keeps the last list until `stale_after_minutes`, then hides. Deleted records come from Salesforce's deletion feed, and the hourly reconcile catches the rest.

**Hosts.** `login.salesforce.com` (or `test.salesforce.com`) for the token, and the My Domain host from `host`. The token answer must name that same host; if it names another, the run fails and nothing is sent there.

**Limits.** The field names were read from the published API shapes and have not been checked against a live org. Restriction rules can narrow records that the access answer still allows, so Keepfold reads them on every run. A rule on Opportunity, Case, Note, ContentNote or EmailMessage stops that kind. If the rules cannot be read, the sync stops. Salesforce meters API calls per day. Keepfold reads the quota once per run and pauses for one hour when less than 20 percent is left, and also on a limit error. A full ACL pass costs about one call per 1000 records and mapped users (30 mapped users and 5000 records take about 150 calls). A comment deleted from a Case shows at the next change of the Case or the reconcile. Salesforce's API logs show which users Keepfold asks about.

### Zero egress and connectors

With `zero_egress` on (the default), the server refuses a connection to a public host, and every host in the table above, except an Enterprise Server or private-network host, is public. A connector is therefore refused until an admin names it, by its connector id, in `team.yaml`:

```
zero_egress_except_connectors:
  - github
```

That is the only exception. A listed connector may reach its own hosts and nothing else, and every other connector stays refused. A connector whose host is on your private network, such as a GitHub Enterprise server inside the firm, needs no listing. A listing that names no connector is a configuration error: `serve` refuses to start, and `keepfold business doctor` fails with the name.

`keepfold business doctor` and the Status page name each exception, for example "zero egress on, except: api.github.com (connector github)".

### Forget, and the doctor rows

An admin forgets one connector item by its reference, `@conn/<connector id>/<item id>`, which is the id the item has in search results. It works on the **Forget** page and on the command line:

```
keepfold business forget @conn/github/x --root /srv/keepfold-team
```

The item is gone from Keepfold and is not fetched again, even if it changes at the source. The audit trail records it as `connector.forget`. The sync itself is recorded as `connector.sync`, with counts and one reason word, never item text.

`keepfold business doctor` has one row per connector: how many items it holds, how many scopes are fresh, stale (hidden) or still waiting for their access list, and the last sync error word. It also fails when a space has an id that connectors reserve (`conn`, or one that starts with `conn-`).

## Forget and removing a person

**Forget a page.** The **Forget** page (admins) removes one page, its events and its caches from every space, and every removed person's space. Write `@space/page-id` to limit it to one space. It cannot be undone, and shows a receipt of where it was removed. The page asks for a reason code (`asked`, `legal`, `mistake`, `retention` or `other`), which the audit trail records; it never records free text. Admins and stewards have the right in code; the pages offer it to admins only. Lines a person types as `//forget` in their own notes are swept every hour in every vault.

On the server machine you can do the same without a browser:

```
keepfold business forget merger-plan --root /srv/keepfold-team
keepfold business forget @hr/merger-plan --yes --root /srv/keepfold-team
```

The command lists where it found the page, asks you to type the page ref to confirm, forgets it and prints the receipt. `--yes` skips the question, for a script. It uses the same code and has the same reach as the page: every shared space, and the personal space of a disabled or removed person, never an active person's. The audit trail records it as made by `cli`. Backups and exports made earlier still hold the page, and the receipt says so.

**Remove a person.** First **Disable** them on the People page (this ends their sign-ins and frees their seat). Then type their email to **Remove** them. The server first zips their personal space into `server/exports/` (kept 7 days), then deletes it, revokes their tokens and grants, drops their open proposals, and erases their email, name and sign-in details. Their id stays, and is never reused. Their pages in shared spaces stay, because they belong to the space. An admin never reads an active person's personal space.

## The license

Keepfold Teams is source-available under its own license, not MIT. It is a draft that has not yet been reviewed by a lawyer or named a licensor, so read `ee/keepfold_business/LICENSE` and ask before relying on it.

- **Evaluation:** a new team root runs free for **30 days and up to 5 active users**, with no key and no network call.
- **After that, with no key:** shared spaces stop being served. Sign-in, the admin pages and every person's personal space keep working.
- **A key** is a text starting with `KFB1.`, signed offline. It is tied to one team (your team id) and names a number of seats and an expiry date. After it expires there are **14 days of grace**, with a banner. Activating more people than the seats is refused; nobody already active is cut off.
- **The check is offline.** The server never contacts anyone about the license. It checks at start and once a day. If the computer's clock goes more than a day behind the last time the server saw, the license counts as expired until the clock is right.

```
keepfold business license status --root /srv/keepfold-team
keepfold business license install KFB1.... --root /srv/keepfold-team
keepfold business license install key.txt --root /srv/keepfold-team
keepfold business license remove --root /srv/keepfold-team
```

`status` shows the state (evaluation, licensed, grace or expired), the firm, the people counted against the seats, the days left and the **team id** to ask for a key with. Admins can also see this and install a key on the **License** page. The pages show a banner in evaluation, in grace, after expiry, and in the last 30 days of a key.

**Your data is never held back.** In every state, a person can export their own space and admins and stewards can export shared spaces. Every vault is plain Markdown and JSONL on your disk. To turn a team vault back into a plain one that the free core opens with no key and no business package, run `keepfold vault release <path>`. It asks you to type the path to confirm, and from then on no permissions apply to that folder.

The license is a legal and practical boundary, not copy protection. Someone could change the code to skip the check, and the license forbids it.

## Backup and recovery

Backups of the team root are sealed once you set up a recovery key. A sealed backup is encrypted with the age file format. Do this once, on the server machine:

```
keepfold business backup-setup
```

It asks for a passphrase twice (at least 14 characters, at least 6 different ones; add `--passphrase-stdin` to read it from one line of input in a script, and `--root` to name the team root). It then prints the recovery public key and the recovery key, a line that starts `AGE-SECRET-KEY-1`, once. Write the recovery key down and keep it offline.

Where it goes: the private half stays in the server machine's credential store; `server/keys/recovery-identity.age` holds it under your passphrase (a standard age file); the public half is `backup_recovery` in `team.yaml`. A second run refuses, because a new key would orphan every backup made with the old one. If you lose the passphrase and the written recovery key, and the credential store with them, nobody can open your backups, Keepfold included.

Then one command copies the whole team root, on the server machine, while the server keeps running:

```
keepfold business backup /mnt/backup/keepfold-2026-12-06 --root /srv/keepfold-team
```

With `backup_recovery` in `team.yaml` the backup is sealed by itself. `--seal` makes it sealed or refuses, if there is no key. `--plain` writes the old plain copy instead.

**What a sealed backup holds.** The folder must be new or empty and outside the team root. It holds only ciphertext, so its disk need not be encrypted:

- `backup-manifest.json`: the size and SHA-256 of each file, and nothing readable but space and user ids.
- `root.zip.age`: `team.yaml`, the rest of `server/` (including `server/tls/`, the license key and the audit key), and the audit chain, checked before sealing. Left out: `server/keys/`, `server/exports/` and `server/tmp/` (exports carry their own keys), and `connectors/` (a cache that a restore syncs again).
- `spaces/<space-id>.zip.age`, one for each shared space.
- `users/<user-id>.zip.age`, one for each person's personal space, sealed under that person's own key.

Next to the backup folder, in the folder that holds it, sit two more files: `keyring.age` (the keys of every backup there, sealed to the recovery key) and a copy of `recovery-identity.age`. Keep both with the backups. Keep the passphrase and the written recovery key somewhere else. The live keyring is `server/keys/backup-keyring.age`; it is written again, and so is `keyring.age`, by every backup and every shred.

Every file in a sealed backup is **shreddable**: it has no key of its own, and its key lives only in the keyring. That is what makes a shred possible (below). Anyone with a sealed file but no key sees file names, sizes, dates and key ids, not pages.

**A plain copy** (`--plain`, or before setup) keeps the old rules: the folder must be on an encrypted disk, the same check as `serve`, so an unreadable disk counts as not encrypted. `--accept-unencrypted-disk` goes ahead anyway and writes that choice to the audit trail. Use it for a test, not for real work. A plain copy holds every space in plain files, and every key.

How the copy stays whole while people work:
- `team.db` and the search stores inside each vault are copied with SQLite's own online backup, so you never get a half-written database.
- Each space and personal space is copied while holding its lock, the one every write takes. Its pages and events are from one moment. Different spaces are copied at slightly different moments.
- The audit trail is copied in one piece, then checked: the command verifies the chain on the copy. If it does not verify, the command says so, keeps no backup and exits with an error.
- The work is staged in `server/tmp/` on the team root's own disk and removed when the command ends, so no plain copy is left in the backup folder, whatever fails.
- The copy is built beside its folder and renamed at the end, so a folder that is there is a whole backup. If the rename fails or the command is stopped, the keys it made are shredded and nothing is left.

The command writes a `backup.create` record with counts of files, databases and spaces, never a page or a path. A restore writes a `restore.create` record on the new root with its counts of files, vaults, records and forgets applied again; a dry run writes nothing. The folder's `backup-manifest.json` is checked on restore. Do not edit a backup.

**Bring your own key (BYOK).** You can also seal the keyring to a key that your firm keeps in its own key service. The adapters are Azure Key Vault, Google Cloud KMS, AWS KMS and HashiCorp Vault Transit. Name the key in `team.yaml`; the file holds names and addresses, never a secret:

```yaml
backup_kms:
  provider: azure        # vault, aws, azure or gcp
  key: https://contoso-vault.vault.azure.net/keys/keepfold-backup
```

What `key` is for each provider:
- `azure`: the key's URL, `https://<vault>.vault.azure.net/keys/<name>`, an RSA key. `authority` and `scope` are optional, for another cloud.
- `gcp`: `projects/<p>/locations/<l>/keyRings/<r>/cryptoKeys/<k>`. `endpoint` and `token_endpoint` are optional, for a private address.
- `aws`: the key id or ARN. `region` is read from an ARN, or given.
- `vault`: the Transit key name. `endpoint` is needed (Vault has no default address), and `mount` if it is not `transit`.

The credential for the service sits in the server machine's credential store under the name `kms-<provider>` (for example `kms-azure`): the Vault token as text, AWS keys, an Azure tenant, client id and secret, or the Google service-account file as JSON. Keepfold has no command to put it there yet. It never goes in `team.yaml`.

What the key service does:
- It wraps the keyring files only: the backup keyring and the export keyring each get a second way in, next to the recovery key. A file of a backup is never wrapped by the service on its own, so a shred (below) stays possible.
- The service sees a 32-byte key and a context, never a page. Its answers can refuse service. A dead service stops a backup with its reason and leaves nothing behind. The passphrase and the written recovery key still open a backup while the service is down.
- Hosts and the zero egress rule: each adapter calls only its own service (Azure and Google also call their sign-in host). Under zero egress (the default) a public host is refused and the error names it. Reach the service through a private endpoint (a VPC endpoint, Private Link, Vault on your network), or set `zero_egress: false`.
- Without Keepfold Teams, a core restore of a backup that only the key service opens says so.

**Shred a backup's key.** `keepfold business backup-shred` destroys the keys of the sealed backups made before a date (add `--before 2026-06-01`). It looks in the folder `backup_dir` names in `team.yaml`, and in any folder you add with `--dir`. Both keyring copies change. The files stay on disk, but they can no longer be opened, by Keepfold or by anyone who holds them, wherever they are. A restore of one says "This backup's key was shredded on <date>, so it can no longer be opened."

- **Legal hold blocks it.** If any backup it would reach holds a space that is on [legal hold](#legal-hold), nothing is shredded and nothing changes. The command says which spaces, and a refused `backup.shred` record is written.
- **Personal spaces are not shredded by date.** A person's key covers all of their backups, so it is shredded when that person is removed, not by `backup-shred`. The command says how many personal-space files still open.
- **A removed person.** When a person is removed, their key is shredded last, after their export and the deletions. Their personal space in every older sealed backup becomes unreadable, and no backup is rewritten. Their name and email in older copies of `team.db`, and their pages and events in shared spaces, stay in those backups until the backups themselves are shredded or deleted. If the key cannot be shredded at that moment, the removal still goes through and says so; run it again to retry. The code has a way to keep the key for a legal claim (`keep_backup_key`, with a reason of up to 200 characters, recorded by length only), but no page or command offers it yet.
- **Plain and portable backups.** A plain copy has no key to destroy: the command names it, and you delete the file. Files that do not open under this team's keyring (damaged, forged, or another server's) are named and left alone.
- **Records.** Each run writes one `backup.shred` record with key ids and counts only.

The claim, exactly: shredding a backup's key makes that backup unreadable. This holds only while no copy of the key survives. Copies can survive in:
- a copy of `keyring.age` made before the shred, for example on another disk, in a sync service's version history or in a file-system snapshot;
- an escrow copy in a folder you did not name to the command;
- anything already opened, such as a restored root or an export someone unpacked.

A shred is not erasure under the GDPR, and no regulator has accepted it as erasure. It does not touch live data: forget and remove person do that.

A page you forget stays in older backups until you shred their keys or delete them. The forget receipt says which of the team's backups are unreadable already and which still hold the page.

## Restore

```
keepfold business restore /mnt/backup/keepfold-2026-12-06 /srv/keepfold-team-new
```

1. Stop the server and move the damaged team root aside. A restore never writes over a team root: the target must be a new or empty folder, on an encrypted disk (or pass `--accept-unencrypted-disk`).
2. Run the command. Add `--dry-run` first to check the backup and the target and write nothing.
3. Start the server on the new folder: `keepfold business serve /srv/keepfold-team-new`.

**Opening a sealed backup.** On the same server, the recovery key in its credential store opens it with no prompt. On another machine, give the passphrase or the written recovery key, one line each from standard input: `--passphrase-stdin` reads the passphrase, `--recovery-key-stdin` reads the key (the passphrase first, if you give both). Without either, a terminal asks for the passphrase. Keep `recovery-identity.age` and `keyring.age` beside the backup folder, as they were made. If the key service is set up in `team.yaml`, it opens the keyring too.

**Restoring on a new machine.** The restore works, and the new root gets the keyring and `recovery-identity.age`. It does not put the recovery key into the new machine's credential store, and there is no command for that yet. Until there is, on the restored root `keepfold business backup` stops with `backup_key_missing` ("The recovery key is not in this computer's credential store, so the keyring cannot be opened"), and so do the commands that open the keyring. The restored data is whole; the new sealed backups wait for that command.

What the command does, in order:
- It checks every file of the backup against the manifest. A backup with a changed, missing or extra file, a link, or no manifest is refused, and nothing is written. For a sealed backup it also opens each file and checks every block of it before a byte is used, so a changed, cut or reordered file is refused too. The backup is never written to disk as a plain zip: only the new root is.
- It copies into a folder beside the target and renames it into place at the end, so the target is either whole or absent. It follows no link and writes nothing outside the target.
- If a removed person's key was shredded, their personal space is skipped, not an error, and the command lists the ids it skipped. If a shared space's key was shredded, the restore stops and says why.
- It verifies the audit chain on the copy. If the chain does not verify, nothing is restored.
- It applies the forget list again to every space and personal space, so a page you forgot after the backup does not come back. Forgets made after the backup come from the old root when you pass it as `--root /srv/keepfold-team`, and otherwise from this machine's own record of them. If a forget cannot be applied (its key is not on this machine), the restore stops and says so.
- The search indexes and vectors are not restored. They are rebuilt the first time they are used.

The restore does not write an audit record into the restored chain. If you lose `server/tls/`, members will have to join again, because the certificate authority changes. If you lose the audit key, the trail still verifies, but old page hashes can no longer be matched.

## Status

The admin page **Status** (read only) shows: the time and size of the newest backup it finds (in the folder `backup_dir` names in `team.yaml`; without one, the time of the last `backup.create` record), whether the audit chain verifies and its last record number, the free space of the disk the team root is on, how many people and spaces there are, how many spaces have a search index, and each zero egress exception ("zero egress on, except: api.github.com (connector github)"). It shows no page text and no folder names.

## What is not in 1.0

- SCIM is users and groups only: no Bulk, no sort, and it never erases a person or sets a role. SAML is sign-in only: no encrypted assertions, no sign-in that starts at the provider, no signed requests and no logout.
- Chat, the dashboard and the brain on the team server. The server has no route for them.
- Two-steward approval.
- Passphrase-encrypted exports from the server, and a QR code for the authenticator. A server export is sealed with a key only the server holds, and its downloads are plain zips.
- A command to put the recovery key into a new machine's credential store after a restore, and one to put the key service credential there. Neither exists yet.
- Keeping a removed person's backup key for a legal claim from a page or a command. The code can; nothing offers it.
- Disk encryption by Keepfold itself. The live team root relies on the operating system's full-disk encryption. Only backups and exports are sealed by Keepfold.
- Deleting a space. The pages also cannot export a disabled person's personal space: `keepfold business export` does that one.
- Running on a real Mac or Linux server has not been tried yet.

## Home and usage

`GET /api/team/home` is the answer for a member's Home screen. It lists up to 20 pages changed in the last `days` days (1 to 90, default 7) in spaces the member can read, with the page title cut to 120 characters, the time and who made the change. It also gives the review queue: for a steward, the number of proposals waiting and the first 20 with their age and proposer, and for everyone, how many of their own proposals are still open. For an admin it adds the Status facts and the last 10 audit records (action, person, time, result; no IP and no detail). It reads event logs and proposal files only: it builds no search index and writes no audit record.

`GET /api/team/admin/usage` is the admin usage page (`days` 1 to 365, default 30). It shows seats licensed and used, one row per person (last sign-in, last activity and counts of reads, writes, proposals and approvals in the window), one row per space (people with a grant, writes, open proposals) and one row per day (people active, reads, writes). Every read record counts as one read. It shows no page text, no folder names, no IP addresses and no audit detail. Sign-ins and activity older than the window are not looked at, so a person who was last active before it shows no date.

## New-hire pack and who knows X

Two pages for any signed-in member. Both are read only: they change no page, and each writes one audit record (`web.read`).

- **New-hire pack** (`/api/team/onboarding`). For each shared space the person can read, it lists the stewards, up to 10 decision pages (newest first), up to 10 pages with the most approved writes in the last 90 days, and up to 5 people with the most approved lines in the last 90 days. It shows page titles (cut at 120 characters) and names, never page text. Personal spaces are not in it. A space the person cannot read is not in it, not even as a count.
- **Who knows X** (`/api/team/who?q=...`). It searches the spaces the person can read and, for the pages it finds, counts per person the lines they wrote and the lines they approved. It returns the top 10 names with their last day and up to 5 pages each, and the pages found. A person whose lines are only in spaces the asker cannot read does not appear. A deleted person and a line with no known writer are left out. It never shows an email address.

## Legal hold

An admin can put a shared space on legal hold, for example when the firm expects a dispute and must not lose evidence. A personal space cannot be held. Set a hold with `keepfold business hold <space> --reason "..."` or from the admin API (`POST /api/team/admin/spaces/hold` with `id`, `hold` true or false and a `reason`), and lift it with `keepfold business hold <space> --clear`. A reason is needed to set a hold and is cut to 200 characters. Each change writes one audit record, `hold.set` or `hold.clear`.

While a space is held:

- Retention does not run for it. Its `retention.pass` record says `held: true` and counts 0.
- The scheduled `//forget` sweep skips it.
- A forget of a page in it is refused with "This space is on legal hold; an admin must lift the hold first." The refusal is audited as a `forget.page` record with result `refused`, and nothing is changed in any space.
- Removing a person still removes their account and erases their data everywhere else, but their open proposals in a held space are kept. The `forget.user` record says how many were kept. This is the exemption for legal claims in Article 17(3)(e) of the GDPR.

- A shred of backup keys that would reach a backup holding the space is refused, and nothing changes. See [Backup and recovery](#backup-and-recovery). Removing a person still shreds their personal-space key, because a personal space cannot be held.

Lifting the hold does not delete anything by itself. Retention and the sweep take up the space again at their next run.

## Share links

A share link lets a member show one page of a shared space to someone who has no account. **They are off by default.** An admin turns them on, and sets the longest a link may live (7 days unless changed, never more than 30), with `POST /api/team/admin/share` (`on` true or false, `max_days`). Each change is a `policy.set` audit record. With the switch off, nobody can make a link, and every link already made stops working.

- **Making one.** A member who can read a page in a shared space makes a link to that one page (`POST /api/team/share` with the page ref `@space/page-id` and optionally `days`). A personal page is never shared. The link, `/s/<token>`, is shown once: the server keeps only a hash, so a lost link cannot be shown again, only replaced. A member lists their own links (`GET /api/team/share`, never with the token) and the maker, a steward of the space or an admin can revoke one (`POST /api/team/share/revoke`).
- **What it shows.** Opening the link needs no sign-in. It shows that page's title and text, read only, as plain escaped text: no links, images, web addresses or markup. It shows no other page, no space list and no search. The page is sent with `no-store` and `no-referrer` and the same content security policy as the rest of the server.
- **How it dies.** At every open the server checks, as the person who made the link, right now, that they can still read that page. The link answers with the same plain 404 as a made-up address, and gives no hint why, when it has expired or been revoked, the switch is off, the maker lost access to the space or was disabled or removed, the space was deleted or the page was forgotten. Opens are limited per address, like sign-in attempts. Links that have been dead for 30 days are deleted.
- **Audit.** `share.create`, `share.revoke` and `share.open` (opens are written in batches, like `web.read`). Each names the link by id and the space, and the page only as a keyed hash. None holds the token or any page text. An open is recorded as the person who made the link, with the way `share`.