# AI-CAIQ answers

This is a self-assessment written in the style of the Cloud Security Alliance AI Consensus Assessment Questionnaire (AI-CAIQ). It follows the control domains of that framework, but the wording of the questions here is ours. It is not a registered CSA STAR entry, and no one has audited it. Keepfold has no SOC 2 report and no ISO 27001 certificate. See the [trust centre](README.md).

Keepfold is a local-first app. Your notes sit on your own computer. The Business edition adds a team server that a firm runs on its own machine. Keepfold the project runs no cloud service that holds your data, so many cloud questions answer "not applicable". Each answer names the file where you can check it. A line marked "organisation" is the job of the person or firm that runs Keepfold.

Answer key: **Yes** means the code or a document does it. **No** means Keepfold does not do it. **N/A** means it does not apply to a local-first app. **Organisation** means the deploying organisation does it.

## Audit and assurance

| Question | Answer | Evidence |
| --- | --- | --- |
| Is there an independent audit report such as SOC 2? | No. There is no report and no certificate yet | [claim: n/a] |
| Can a customer review the code and the controls? | Yes. The core is MIT licensed and the controls are listed with the file that meets each one | [claim: LICENSE; docs/trust/controls.md] |
| Do automated checks run on every change? | Yes. CI runs the linter and the quick test suite | [claim: .github/workflows/ci.yml] |

## Application and interface security

| Question | Answer | Evidence |
| --- | --- | --- |
| Is note text treated as untrusted input? | Yes. It is wrapped in `<untrusted_note>` for AI apps and escaped in the dashboard | [claim: src/keepfold/ask.py::untrusted_note; src/keepfold/dashboard/export.py::default-src 'none'] |
| Does the local app accept requests from other computers? | No. It listens on 127.0.0.1 only | [claim: src/keepfold/app/server/web.py::HOST] |
| Are fields that prove who did what set by the server? | Yes. Event ids, times and source are stamped by the server, never taken from tool input | [claim: src/keepfold/events.py::Server-stamped] |
| How is vulnerability reporting handled? | Privately, through GitHub's private vulnerability reporting | [claim: SECURITY.md] |

## Business continuity and resilience

| Question | Answer | Evidence |
| --- | --- | --- |
| Can the user back up and restore their data? | Yes. `keepfold backup` writes a zip of the vault, `keepfold restore` unpacks one into a new or empty folder, and an update backs the vault up first | [claim: src/keepfold/backup/restoring.py::restore; docs/STABILITY.md::Update backs up first] |
| Can a team admin back up the team server? | Yes. `keepfold business backup` copies the team root, and `keepfold business restore` puts a backup into a new or empty folder. Restoring on a new machine does not put the recovery key into its credential store, and no command does that yet | [claim: ee/keepfold_business/src/keepfold_business/rootbackup.py::backup_root; ee/keepfold_business/src/keepfold_business/rootbackup.py::restore_root; docs/TEAM.md::Restoring on a new machine] |
| Does Keepfold protect against half-written files? | Yes. Writes use a lock, a temporary file and an atomic replace | [claim: src/keepfold/vault/lockfile.py::lock; src/keepfold/atomic.py::replace] |
| Is there a disaster recovery site or a service level? | N/A. Keepfold runs on the user's machine and sells no hosted service | [claim: n/a] |

## Change control

| Question | Answer | Evidence |
| --- | --- | --- |
| Are installer updates checked before use? | Yes. The installer and its checksum come from GitHub releases and the checksum is compared | [claim: src/keepfold/update.py::hashlib] |
| Does an update need the user to start it? | Yes for installing. The automatic update check is off until the user switches it on | [claim: src/keepfold/egress.py::app.update_check] |
| Is the data format versioned? | Yes. A settings file with a newer version is not written to | [claim: docs/STABILITY.md::A settings file with a `version:`] |

## Cryptography, encryption and key management

| Question | Answer | Evidence |
| --- | --- | --- |
| Does Keepfold encrypt the live vault at rest? | No. The live vault and the live team root are not encrypted by Keepfold. They rely on the operating system's full-disk encryption | [claim: docs/TEAM.md::Disk encryption by Keepfold itself] |
| Does the team server require an encrypted disk? | Yes. It refuses to start on a disk not shown to be encrypted, unless the admin accepts the risk, and that choice is audited | [claim: ee/keepfold_business/src/keepfold_business/root.py::disk_problem; ee/keepfold_business/src/keepfold_business/rootbackup.py::DiskRefused] |
| Is data encrypted in transit on the team server? | Yes. The server makes its own certificate authority and server certificate for TLS | [claim: ee/keepfold_business/src/keepfold_business/tls.py::ensure] |
| How are passwords and tokens stored? | Passwords as salted scrypt hashes, tokens as SHA-256 hashes, and the authenticator secret sealed with a key made from the password | [claim: ee/keepfold_business/src/keepfold_business/local_auth.py::hash_password; ee/keepfold_business/src/keepfold_business/tokens.py::_hash] |
| Are licence keys signed? | Yes, with Ed25519 | [claim: ee/keepfold_business/src/keepfold_business/license.py::Ed25519PrivateKey] |
| Are exports and backups encrypted? | Backups are, once a recovery key is set up: each is a sealed age file, and without a key the backup is a plain zip (`--plain` on the team server also writes one). Team server exports in `server/exports/` are sealed, but the downloads and the `--out` copy are plain zips. A core `keepfold export notes --encrypt` file is sealed under a passphrase | [claim: src/keepfold/backup/sealed_files.py::_sealing; src/keepfold/export_notes.py::export_sealed; docs/TEAM.md::Sealed exports; docs/TEAM.md::The downloads are plain] |
| Can the keys that seal backups be held by the customer? | Yes. The team server wraps its keyring with Azure Key Vault, Google Cloud KMS, AWS KMS or HashiCorp Vault Transit. Keepfold has no command yet to put that service's credential into the credential store | [claim: ee/keepfold_business/src/keepfold_business/kms.py::Azure; docs/TEAM.md::Bring your own key (BYOK)] |
| Can old backups be made unreadable? | Yes. A shred destroys the keys of sealed backups made before a date, so they cannot be opened. It is not erasure under the GDPR, a copy of the keyring made earlier still opens them, and a legal hold blocks it | [claim: ee/keepfold_business/src/keepfold_business/cascade.py::shred_backups; src/keepfold/backup/sealed_files.py::shred_before; docs/TEAM.md::A shred is not erasure under the GDPR] |

## Data centre security

| Question | Answer | Evidence |
| --- | --- | --- |
| Who secures the physical machines? | N/A for Keepfold the project, which hosts nothing. The user or the firm secures the computer or server | [claim: org] |

## Data security and privacy lifecycle

| Question | Answer | Evidence |
| --- | --- | --- |
| Where is data stored? | On the user's computer, in the vault folder and `~/.keepfold`. In the Business edition, on the firm's server | [claim: docs/PRIVACY.md::Local first; docs/PRIVACY.md::Team server (Business edition)] |
| Does Keepfold send telemetry? | No | [claim: docs/PRIVACY.md::Local first] |
| Can a customer see every outbound connection? | Yes. One registry lists them, `keepfold doctor --privacy` prints it, and a test keeps it complete | [claim: src/keepfold/egress.py::summary; tests/test_egress.py] |
| Can the team server be kept from the internet? | Yes. Zero egress is on by default and blocks connections outside the private network | [claim: ee/keepfold_business/src/keepfold_business/config.py::zero_egress; ee/keepfold_business/src/keepfold_business/egress.py::EgressError] |
| Are secrets and ID numbers kept out of stored notes and AI apps? | Partly. Keepfold scans for secrets before saving, and hides Aadhaar, PAN, passport and card numbers from cloud AI apps | [claim: src/keepfold/vault/secret_scan.py::scan_secrets; src/keepfold/idmask.py::mask] |
| Can a person delete their data? | Yes. `keepfold forget` removes a page and its copies. Git history, backups and what AI apps already received stay, and the receipt says so | [claim: src/keepfold/forget/entry.py::forget; docs/PRIVACY.md::What it cannot remove] |
| Does forget stop the same text coming back on import? | Yes. A tombstone of pseudonymised hashes is checked when notes and chats are imported. A hash is pseudonymised, not erased | [claim: src/keepfold/tombstone.py::Tombstone; src/keepfold/chat_import/landing.py::tombstone] |
| Is data retained on a schedule? | On the team server, an admin sets a retention period per space. On a personal computer, the user decides | [claim: ee/keepfold_business/src/keepfold_business/cascade.py::retention_pass] |
| Can a person take their data out? | Yes. `keepfold backup` and note export are built in, and a team member can export their personal space | [claim: src/keepfold/backup/writing.py; src/keepfold/export_notes.py] |

## Governance, risk and compliance

| Question | Answer | Evidence |
| --- | --- | --- |
| Is there a written privacy statement? | Yes | [claim: docs/PRIVACY.md] |
| Is there a data protection impact assessment or a lawful basis statement? | Organisation. The deploying firm decides its lawful basis and runs its own assessment | [claim: org] |
| Is the MIT and commercial boundary public? | Yes | [claim: LICENSE; ee/keepfold_business/LICENSE] |

## Human resources

| Question | Answer | Evidence |
| --- | --- | --- |
| Are staff background checks and training in place? | N/A. The project has no hosted service and its maintainers never see user data | [claim: n/a] |
| Can a team remove a leaver's access? | Yes. An admin disables the person, which ends their sign-ins, then removes them, which revokes tokens and grants | [claim: ee/keepfold_business/src/keepfold_business/cascade.py::remove_user] |

## Identity and access management

| Question | Answer | Evidence |
| --- | --- | --- |
| Does the team server enforce roles and least privilege? | Yes. Roles, spaces and grants apply on every request, and being an admin is not a grant to read a space | [claim: ee/keepfold_business/src/keepfold_business/policy.py::can; docs/PRIVACY.md::Team server (Business edition)] |
| Is multi-factor sign-in supported? | Yes. Local sign-in supports an authenticator code | [claim: ee/keepfold_business/src/keepfold_business/local_auth.py::totp] |
| Is single sign-on supported? | Yes. OpenID Connect and SAML 2.0 sign-in (SAML without encrypted assertions, provider-started sign-in or logout), and SCIM for users and groups | [claim: ee/keepfold_business/src/keepfold_business/oidc.py::check_id_token; ee/keepfold_business/src/keepfold_business/saml.py::finish; docs/TEAM.md::What is not in 1.0] |
| How do AI apps authenticate to the team server? | By token, or by browser sign-in using OAuth 2.1 with PKCE | [claim: ee/keepfold_business/src/keepfold_business/oauth.py::s256; ee/keepfold_business/src/keepfold_business/tokens.py::issue] |
| Can access be cut off at once? | Yes. A token can be revoked, and a kill switch refuses all tokens | [claim: ee/keepfold_business/src/keepfold_business/tokens.py::kill] |
| Is sign-in guarded against guessing? | Yes. A limiter caps attempts per address in a time window | [claim: ee/keepfold_business/src/keepfold_business/local_auth.py::Limiter] |

## Interoperability and portability

| Question | Answer | Evidence |
| --- | --- | --- |
| Is data in an open format? | Yes. Plain Markdown and JSONL files | [claim: docs/PRIVACY.md::Local first] |
| Is the tool interface documented? | Yes | [claim: docs/tools.md] |
| Is the interface stable between versions? | Yes. The stability promise is written down | [claim: docs/STABILITY.md] |

## Infrastructure and virtualization security

| Question | Answer | Evidence |
| --- | --- | --- |
| Is there multi-tenant isolation between customers? | N/A. Each user or firm runs its own copy. Inside a team server, spaces are separate vaults checked by the access policy | [claim: ee/keepfold_business/src/keepfold_business/policy.py::view_for] |

## Logging and monitoring

| Question | Answer | Evidence |
| --- | --- | --- |
| Is there an audit log of admin and access events? | Yes, on the team server. Each line has a hash of the line before it | [claim: ee/keepfold_business/src/keepfold_business/audit.py::record] |
| Can the log be checked for tampering? | Yes. `keepfold business audit verify` checks the chain | [claim: ee/keepfold_business/src/keepfold_business/audit.py::verify] |
| Does the log hold personal content? | No. It holds no query, title or page text. A page appears only as a keyed hash | [claim: ee/keepfold_business/src/keepfold_business/audit.py::hid] |
| Can logs go to a SIEM? | Yes, by webhook: the admin lists SIEM endpoints in `team.yaml`, and each signed record is pushed to them. An admin can also export the trail as a file | [claim: docs/TEAM.md::SIEM push and webhooks; ee/keepfold_business/src/keepfold_business/audit.py::export] |
| Do local logs keep note text? | No. They keep status lines and error types | [claim: src/keepfold/secret_rules.py::log_safe] |

## Security incident management

| Question | Answer | Evidence |
| --- | --- | --- |
| Is there a way to report an incident? | Yes. Private reporting through GitHub | [claim: SECURITY.md] |
| Is there a breach notification process? | Organisation. The project holds no user data and cannot see a breach on a user's machine. A firm that runs the team server owns its own notification duty | [claim: org] |

## Supply chain management

| Question | Answer | Evidence |
| --- | --- | --- |
| Which external services does Keepfold call? | GitHub for updates, Hugging Face for the search model, and the sources of local models and packages, each listed and each started by the user or by a switchable check | [claim: src/keepfold/egress.py::REGISTRY; docs/PRIVACY.md::Where Keepfold connects: the registry] |
| Are dependencies locked? | Yes. CI installs from a lock file | [claim: .github/workflows/ci.yml] |
| Is the AI model provider chosen by the user? | Yes. The user picks the AI apps and any cloud model. The vendor's own terms apply | [claim: docs/PRIVACY.md::What the AI model sees] |

## Threat and vulnerability management

| Question | Answer | Evidence |
| --- | --- | --- |
| Is there a test that checks data does not leak into shipped files? | Yes. A scan fails on private paths and email addresses in shipped files | [claim: tests/test_privacy_scan.py] |
| Are prompt injection risks handled? | Yes, as design rules: untrusted note wrapping, a private subject gate, and refusing private people pages after outside text was read | [claim: docs/PRIVACY.md::Prompt injection; src/keepfold/taint.py] |
| Are there leak and threat tests for the team server? | Yes | [claim: ee/keepfold_business/tests/test_leak_gate.py; ee/keepfold_business/tests/test_threats_isolation.py; ee/keepfold_business/tests/test_threats_connectors.py] |

## Universal endpoint management

| Question | Answer | Evidence |
| --- | --- | --- |
| Does Keepfold manage the user's devices? | N/A. It does not. Device controls are the user's or the firm's job | [claim: org] |

## Model security and transparency

| Question | Answer | Evidence |
| --- | --- | --- |
| Does Keepfold train or fine-tune a model on user data? | No. It trains no model. Its search model is a downloaded embedding model that runs on the user's computer | [claim: docs/PRIVACY.md::When Keepfold uses the network; src/keepfold/semantic/model_load.py] |
| Can the user see what an AI app was told? | Yes. The app's X-ray page shows what an AI app got | [claim: src/keepfold/xray.py; docs/PRIVACY.md::What the AI model sees] |
| Does Keepfold record who graded a result? | Yes. The grader client is stamped by the server, and the model name is self-reported | [claim: src/keepfold/events.py::grader] |
