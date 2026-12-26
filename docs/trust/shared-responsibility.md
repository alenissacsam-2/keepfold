# Shared responsibility

Three parties touch your data: Keepfold, you (or the admin of your team), and the vendor of each AI app you connect. This page says who does what. Each line names the file where you can check it.

Keepfold has no SOC 2 report and no ISO 27001 certificate. See the [trust centre](README.md).

## What Keepfold does

| Area | What Keepfold does | Where |
| --- | --- | --- |
| Local storage | Keeps notes and events as plain files in a folder you choose, with no account | [claim: docs/PRIVACY.md::Local first] |
| Safe writes | Every change to the vault takes a lock, writes a temporary file and swaps it in with a retry | [claim: src/keepfold/vault/lockfile.py::lock; src/keepfold/atomic.py::replace] |
| Network | Lists every place that can reach the network, and fails a test when one is missing | [claim: src/keepfold/egress.py::REGISTRY; tests/test_egress.py] |
| Zero egress on the server | Refuses connections outside the private network unless the admin turns it off | [claim: src/keepfold/egress.py::EgressBlocked; ee/keepfold_business/src/keepfold_business/egress.py::EgressError] |
| Untrusted note text | Wraps note text in `<untrusted_note>` for AI apps and sets a strict content security policy on the dashboard | [claim: src/keepfold/ask.py::untrusted_note; src/keepfold/dashboard/export.py::default-src 'none'] |
| Secrets and ID numbers | Scans for secrets before saving and masks ID numbers | [claim: src/keepfold/vault/secret_scan.py::scan_secrets; src/keepfold/idmask.py::mask] |
| Forget | Removes a page from notes, events and caches, and keeps pseudonymised hashes so imports do not restore it. Git history, backups and what AI apps already received stay | [claim: src/keepfold/forget/entry.py::forget; src/keepfold/tombstone.py::Tombstone] |
| Team access control | Applies roles, spaces and grants on every server request | [claim: ee/keepfold_business/src/keepfold_business/policy.py::can] |
| Sign-in | Stores passwords as salted scrypt hashes, supports an authenticator code, and verifies sign-in tokens from an OpenID Connect provider | [claim: ee/keepfold_business/src/keepfold_business/local_auth.py::hash_password; ee/keepfold_business/src/keepfold_business/oidc.py::check_id_token] |
| AI app sign-in | Lets AI apps sign in by browser with OAuth and PKCE | [claim: ee/keepfold_business/src/keepfold_business/oauth.py::s256] |
| Tokens | Keeps only the SHA-256 of a token and offers revoke and a kill switch | [claim: ee/keepfold_business/src/keepfold_business/tokens.py::kill] |
| Audit trail | Writes a chained audit trail without page text and lets an admin verify it | [claim: ee/keepfold_business/src/keepfold_business/audit.py::record] |
| Transport | Makes a certificate for the team server so members connect over TLS | [claim: ee/keepfold_business/src/keepfold_business/tls.py::ensure] |
| Updates | Checks installer checksums and backs up the vault before an update | [claim: src/keepfold/update.py::hashlib; docs/STABILITY.md::Update backs up first] |
| Disclosure | Takes vulnerability reports in private | [claim: SECURITY.md] |

## What you or your admin does

| Area | What you do | Where |
| --- | --- | --- |
| Disk encryption | Turn on BitLocker, FileVault or LUKS. Keepfold does not encrypt the live vault or team root itself | [claim: docs/TEAM.md::Full-disk encryption; docs/TEAM.md::Disk encryption by Keepfold itself] |
| Backups | Run `keepfold backup setup` (or `keepfold business backup-setup`) and keep the recovery key and passphrase offline. Without them a backup is a plain zip and needs an encrypted disk | [claim: src/keepfold/backup/sealed_files.py::_sealing; docs/TEAM.md::Backups of the team root are sealed once you set up a recovery key] |
| Exports | Treat a downloaded team export, and the `--out` copy, as a plain zip | [claim: docs/TEAM.md::The downloads are plain] |
| Key service | If you use your own key service, run it and keep its credential. Keepfold has no command yet to put that credential on the machine | [claim: docs/TEAM.md::Bring your own key (BYOK)] |
| Restore on a new machine | Expect to restore the data but not the recovery key. No command moves the key into the new machine's credential store yet | [claim: docs/TEAM.md::Restoring on a new machine] |
| Device security | Lock your screen, patch your operating system and control who can use your account | [claim: org] |
| Choosing AI apps | Decide which AI apps to connect and which folders to exclude | [claim: docs/PRIVACY.md::What the AI model sees] |
| Cloud processing | Decide whether to turn on a cloud model for any category | [claim: docs/PRIVACY.md::Your cloud model's address] |
| Team roles | Pick admins, stewards and grants, and review the audit trail | [claim: docs/TEAM.md::Roles, spaces and grants] |
| People | Disable and remove people when they leave | [claim: docs/TEAM.md::Remove a person] |
| Retention | Set how long old pages stay | [claim: docs/TEAM.md::Retention] |
| Single sign-on and provisioning | Run your own identity provider. Keepfold signs in through OpenID Connect or SAML 2.0 and takes users and groups through SCIM | [claim: docs/TEAM.md::What is not in 1.0] |
| Legal duties | Decide your lawful basis, answer data subject requests and run your own risk assessment | [claim: org] |

## What the AI app vendor does

| Area | What the vendor does | Where |
| --- | --- | --- |
| Model processing | An AI app you connect sends whatever Keepfold returns to its own AI provider. That provider's terms and settings decide storage and training | [claim: docs/PRIVACY.md::What the AI model sees] |
| Their security | The vendor secures its own app, accounts and servers | [claim: org] |
| Rules files | An AI app may keep your pinned lines in its own rules files | [claim: docs/PRIVACY.md::The AI apps you connect] |

Keepfold cannot control what a vendor does with data after the tool returns it. Keepfold's tools leave private pages out of what they hand over, but private is a rule the tools follow, not a lock on the files, and anything the tools do return is the vendor's to process.

## What nobody covers yet

Keepfold does not encrypt the live vault or team root, and the downloads of server exports are plain zips. No command moves the recovery key into a new machine's credential store after a restore. The team server sends each signed audit record only to the `webhooks` endpoints you list in `team.yaml`. [claim: docs/TEAM.md::SIEM push and webhooks]
