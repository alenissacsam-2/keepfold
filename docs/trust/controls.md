# SOC 2 and ISO 27001 control list

This list shows how Keepfold meets the controls in the SOC 2 trust services criteria and in ISO 27001:2022 Annex A, as far as they apply. It is a map for reviewers and auditors. It is not a certificate.

Keepfold has no SOC 2 report and no ISO 27001 certificate. No auditor has assessed these answers. The control names are our short summaries, so check them against the standards themselves. See the [trust centre](README.md).

Each line has one of three statuses:

- **Met in code** means the code or a project document does it. The marker names the file.
- **Not applicable** means the control covers something Keepfold the project does not run, such as a data centre or a hosted service.
- **Organisation** means the deploying organisation, or the user, does it. Keepfold gives no control for it.

## SOC 2 security (common criteria)

| Criteria | Status | How Keepfold meets it |
| --- | --- | --- |
| CC1 Control environment | Organisation | A firm that deploys the team server sets its own governance and roles. The project publishes its security policy [claim: SECURITY.md] |
| CC2 Communication and information | Met in code | The privacy page and the team guide say what is stored, sent and not covered [claim: docs/PRIVACY.md; docs/TEAM.md] |
| CC3 Risk assessment | Organisation | The deploying organisation runs its own risk assessment [claim: org] |
| CC4 Monitoring activities | Met in code | The team server has a verifiable audit trail [claim: ee/keepfold_business/src/keepfold_business/audit.py::verify] |
| CC5 Control activities | Met in code | Tests and CI check the controls on every change [claim: .github/workflows/ci.yml; tests/test_egress.py] |
| CC6.1 Logical access | Met in code | Roles, spaces and grants apply on every team server request [claim: ee/keepfold_business/src/keepfold_business/policy.py::can] |
| CC6.1 Authentication | Met in code | Salted scrypt passwords, authenticator codes, OpenID Connect and OAuth with PKCE [claim: ee/keepfold_business/src/keepfold_business/local_auth.py::hash_password; ee/keepfold_business/src/keepfold_business/oidc.py::check_id_token; ee/keepfold_business/src/keepfold_business/oauth.py::s256] |
| CC6.2 Add and remove access | Met in code | An admin disables then removes a person, which revokes tokens and grants [claim: ee/keepfold_business/src/keepfold_business/cascade.py::remove_user] |
| CC6.3 Least privilege | Met in code | Being an admin is not a grant to read a space [claim: docs/PRIVACY.md::Team server (Business edition)] |
| CC6.4 Physical access | Not applicable | Keepfold hosts nothing. The user or firm secures the machine [claim: n/a] |
| CC6.5 Disposal of data | Met in code | Forget removes a page and its copies. Git history, backups and what AI apps already received stay [claim: src/keepfold/forget/entry.py::forget] |
| CC6.6 Boundary protection | Met in code | The local app listens on 127.0.0.1 only. The team server blocks connections outside the private network by default [claim: src/keepfold/app/server/web.py::HOST; ee/keepfold_business/src/keepfold_business/egress.py::EgressError] |
| CC6.7 Data in transit | Met in code | The team server serves TLS with a certificate it makes [claim: ee/keepfold_business/src/keepfold_business/tls.py::ensure] |
| CC6.7 Data at rest | Met in code | The team server requires an encrypted disk. Keepfold does not encrypt the live vault or team root itself. Backups and server exports are sealed (see 8.24) [claim: ee/keepfold_business/src/keepfold_business/root.py::disk_problem; docs/TEAM.md::Disk encryption by Keepfold itself] |
| CC6.8 Malicious software | Not applicable | Keepfold does not manage endpoints. The user or firm runs malware protection [claim: n/a] |
| CC7.1 Vulnerability detection | Met in code | A leak scan and threat tests run in the suites [claim: tests/test_privacy_scan.py; ee/keepfold_business/tests/test_threats_isolation.py; ee/keepfold_business/tests/test_threats_connectors.py] |
| CC7.2 Monitoring for anomalies | Met in code | The audit trail records sign-ins, failed sign-ins, token and grant changes. Alerting on it is the organisation's job; the server can push each signed record to a SIEM endpoint listed in `team.yaml` (`webhooks`) [claim: ee/keepfold_business/src/keepfold_business/audit.py::record; docs/TEAM.md::What is not in 1.0] |
| CC7.3 Incident evaluation | Organisation | The deploying organisation runs its own response. The project takes private reports [claim: SECURITY.md] |
| CC7.4 Incident response | Organisation | The deploying organisation owns response and notification [claim: org] |
| CC7.5 Recovery | Met in code | Backup, export and restore exist: `keepfold restore` for a vault, `keepfold business restore` for a team root. Restoring a team root on a new machine does not put the recovery key into its credential store, and no command does that yet [claim: ee/keepfold_business/src/keepfold_business/rootbackup.py::backup_root; ee/keepfold_business/src/keepfold_business/rootbackup.py::restore_root; src/keepfold/backup/restoring.py::restore; docs/TEAM.md::Restoring on a new machine] |
| CC8.1 Change management | Met in code | Releases pass CI, and an update backs the vault up first. Release builds publish a CycloneDX SBOM and a GitHub build attestation (actions/attest), checked as in the install guide [claim: .github/workflows/ci.yml; docs/STABILITY.md::Update backs up first; .github/workflows/release-apps.yml::actions/attest@; docs/INSTALL.md::Verify a release] |
| CC9.1 Business disruption | Organisation | The firm plans its own continuity [claim: org] |
| CC9.2 Vendor management | Met in code | Every outside service is listed in the registry, and the user chooses AI apps and cloud models [claim: src/keepfold/egress.py::REGISTRY; docs/PRIVACY.md::What the AI model sees] |

## SOC 2 other categories

| Criteria | Status | How Keepfold meets it |
| --- | --- | --- |
| A1 Availability | Organisation | The user or firm runs the machine and its uptime. Safe writes protect files from half-written changes [claim: src/keepfold/atomic.py::replace; src/keepfold/vault/lockfile.py::lock] |
| C1 Confidentiality | Met in code | Private pages are left out of what tools return, as a rule the tools follow and not a lock on the files [claim: docs/PRIVACY.md::Private is a rule Keepfold's tools follow] |
| PI1 Processing integrity | Met in code | The server stamps event fields, and the vault format is checked [claim: src/keepfold/events.py::Server-stamped; src/keepfold/vault_format.py] |
| P1 Notice | Met in code | The privacy page [claim: docs/PRIVACY.md] |
| P2 Choice and consent | Met in code | Cloud processing and each automatic network call have a switch [claim: src/keepfold/egress.py::switch] |
| P3 Collection | Met in code | No account and no telemetry [claim: docs/PRIVACY.md::Local first] |
| P4 Use, retention and disposal | Met in code | Forget, and per space retention on the team server [claim: src/keepfold/forget/entry.py::forget; ee/keepfold_business/src/keepfold_business/cascade.py::retention_pass] |
| P5 Access | Met in code | A person can read their own notes, since they are plain files, and a team member can export their personal space [claim: docs/PRIVACY.md::Local first; ee/keepfold_business/src/keepfold_business/exports.py] |
| P6 Disclosure to third parties | Met in code | What AI apps receive is described, and the user chooses which apps to connect [claim: docs/PRIVACY.md::What the AI model sees] |
| P7 Quality | Organisation | The user keeps their notes correct [claim: org] |
| P8 Monitoring and enforcement | Organisation | The deploying organisation handles complaints and requests [claim: org] |

## ISO 27001:2022 Annex A, organisational controls

| Control | Status | How Keepfold meets it |
| --- | --- | --- |
| 5.1 Policies for information security | Organisation | The firm writes its own. The project publishes its security policy [claim: SECURITY.md] |
| 5.2 to 5.4 Roles, segregation and management duties | Organisation | The firm assigns them. The server separates admin, steward and member roles [claim: ee/keepfold_business/src/keepfold_business/policy.py::view_for] |
| 5.7 Threat intelligence | Organisation | [claim: org] |
| 5.8 Security in project management | Organisation | [claim: org] |
| 5.9 Inventory of assets | Organisation | [claim: org] |
| 5.10 Acceptable use | Organisation | [claim: org] |
| 5.12 and 5.13 Classification and labelling | Met in code | A page can be marked private, and share tiers decide what Keepfold shows when it writes as the user [claim: src/keepfold/vault/note.py::is_private] |
| 5.14 Information transfer | Met in code | Every outbound connection is listed and switchable [claim: src/keepfold/egress.py::REGISTRY] |
| 5.15 Access control | Met in code | Roles, spaces and grants [claim: ee/keepfold_business/src/keepfold_business/policy.py::can] |
| 5.16 Identity management | Met in code | People records, disable and remove [claim: ee/keepfold_business/src/keepfold_business/users.py; ee/keepfold_business/src/keepfold_business/cascade.py::remove_user] |
| 5.17 Authentication information | Met in code | Passwords are salted scrypt hashes, tokens are SHA-256 hashes [claim: ee/keepfold_business/src/keepfold_business/local_auth.py::hash_password; ee/keepfold_business/src/keepfold_business/tokens.py::_hash] |
| 5.18 Access rights | Met in code | An admin sets grants and can revoke tokens [claim: ee/keepfold_business/src/keepfold_business/spaces.py; ee/keepfold_business/src/keepfold_business/tokens.py::revoke] |
| 5.19 to 5.22 Supplier relationships | Met in code | The registry lists each outside service. The AI app vendor's terms are the user's to choose [claim: src/keepfold/egress.py::REGISTRY; docs/trust/shared-responsibility.md] |
| 5.23 Cloud services | Not applicable | Keepfold the project runs no cloud service [claim: n/a] |
| 5.24 to 5.28 Incident management | Organisation | The firm runs its own. The project takes private reports [claim: SECURITY.md] |
| 5.29 and 5.30 Continuity and ICT readiness | Organisation | The firm plans its own. Backup is built in [claim: src/keepfold/backup/writing.py] |
| 5.31 Legal and contractual requirements | Organisation | The firm decides its duties [claim: org] |
| 5.32 Intellectual property | Met in code | The licence boundary is public [claim: LICENSE; ee/keepfold_business/LICENSE] |
| 5.33 Protection of records | Met in code | Plain files with a lock, atomic writes and a chained audit trail [claim: src/keepfold/vault/lockfile.py::lock; ee/keepfold_business/src/keepfold_business/audit.py::verify] |
| 5.34 Privacy and PII protection | Met in code | No telemetry, forget, ID number hiding [claim: docs/PRIVACY.md; src/keepfold/idmask.py::mask] |
| 5.35 and 5.36 Independent review and compliance | Not applicable | No independent review has happened yet [claim: n/a] |
| 5.37 Documented operating procedures | Met in code | The install, setup and team guides [claim: docs/INSTALL.md; docs/SETUP.md; docs/TEAM.md] |

## ISO 27001:2022 Annex A, people controls

| Control | Status | How Keepfold meets it |
| --- | --- | --- |
| 6.1 to 6.4 Screening, terms and awareness | Organisation | [claim: org] |
| 6.5 Responsibilities after termination | Met in code | An admin disables then removes a leaver [claim: ee/keepfold_business/src/keepfold_business/cascade.py::remove_user] |
| 6.6 Confidentiality agreements | Organisation | [claim: org] |
| 6.7 Remote working | Organisation | The user secures the device. The team server serves TLS [claim: ee/keepfold_business/src/keepfold_business/tls.py::ensure] |
| 6.8 Reporting events | Met in code | Private vulnerability reporting [claim: SECURITY.md] |

## ISO 27001:2022 Annex A, physical controls

| Control | Status | How Keepfold meets it |
| --- | --- | --- |
| 7.1 to 7.14 Physical security, equipment and disposal | Organisation | Keepfold runs on the user's or firm's hardware. It has no physical controls [claim: org] |

## ISO 27001:2022 Annex A, technological controls

| Control | Status | How Keepfold meets it |
| --- | --- | --- |
| 8.1 User endpoint devices | Organisation | [claim: org] |
| 8.2 Privileged access | Met in code | Admin is not a read grant, and admin exports of a personal space are audited [claim: docs/PRIVACY.md::Team server (Business edition)] |
| 8.3 Information access restriction | Met in code | Private pages, the access gate and team policy [claim: src/keepfold/vault/note.py::is_private; ee/keepfold_business/src/keepfold_business/policy.py::can] |
| 8.4 Access to source code | Met in code | The core is MIT licensed and open [claim: LICENSE] |
| 8.5 Secure authentication | Met in code | Authenticator codes, OpenID Connect, OAuth with PKCE, and an attempt limiter [claim: ee/keepfold_business/src/keepfold_business/local_auth.py::Limiter; ee/keepfold_business/src/keepfold_business/oauth.py::s256] |
| 8.6 Capacity management | Organisation | [claim: org] |
| 8.7 Protection against malware | Organisation | [claim: org] |
| 8.8 Technical vulnerabilities | Met in code | Private reporting and security tests [claim: SECURITY.md; ee/keepfold_business/tests/test_threats_isolation.py; ee/keepfold_business/tests/test_threats_connectors.py] |
| 8.9 Configuration management | Met in code | Settings in one file per user, and the team config in `team.yaml` [claim: ee/keepfold_business/src/keepfold_business/config.py::zero_egress] |
| 8.10 Information deletion | Met in code | Forget, with the limits stated in its receipt [claim: src/keepfold/forget/entry.py::forget] |
| 8.11 Data masking | Met in code | ID numbers are hidden from cloud AI apps and secrets are masked in logs [claim: src/keepfold/idmask.py::mask; src/keepfold/secret_rules.py::mask] |
| 8.12 Data leakage prevention | Met in code | The network registry, zero egress and a leak scan of shipped files [claim: src/keepfold/egress.py::REGISTRY; tests/test_privacy_scan.py] |
| 8.13 Information backup | Met in code | `keepfold backup`, sealed once a recovery key is set up and a plain zip before that, and the team root backup, sealed once `keepfold business backup-setup` has run. A plain team copy (`--plain`) refuses an unencrypted disk unless the admin accepts it [claim: src/keepfold/backup/sealed_files.py::_sealing; ee/keepfold_business/src/keepfold_business/rootbackup.py::DiskRefused; docs/TEAM.md::Backups of the team root are sealed once you set up a recovery key] |
| 8.14 Redundancy | Organisation | [claim: org] |
| 8.15 Logging | Met in code | The team audit trail, and local logs without note text [claim: ee/keepfold_business/src/keepfold_business/audit.py::record; src/keepfold/secret_rules.py::log_safe] |
| 8.16 Monitoring activities | Organisation | The audit trail can be read and exported. Watching it is the firm's job [claim: ee/keepfold_business/src/keepfold_business/audit.py::export] |
| 8.17 Clock synchronisation | Organisation | The team server stamps times from its own clock and checks the licence for clock problems [claim: ee/keepfold_business/src/keepfold_business/license.py::_clock_problem] |
| 8.20 to 8.22 Network security and segregation | Met in code | Loopback only for the local app, private network only for the team server by default, TLS [claim: src/keepfold/egress.py::EgressBlocked; ee/keepfold_business/src/keepfold_business/tls.py::ensure] |
| 8.23 Web filtering | Not applicable | [claim: n/a] |
| 8.24 Use of cryptography | Met in code | TLS, scrypt, SHA-256, Ed25519 licence signatures, and the age format for sealed backups and exports. The keyring can be wrapped by a key service (BYOK), and a shred destroys keys, which is not erasure under the GDPR. The live vault and team root are not encrypted by Keepfold [claim: ee/keepfold_business/src/keepfold_business/license.py::Ed25519PrivateKey; src/keepfold/seal.py; ee/keepfold_business/src/keepfold_business/kms.py::Azure; docs/TEAM.md::A shred is not erasure under the GDPR; docs/TEAM.md::Disk encryption by Keepfold itself] |
| 8.25 to 8.29 Secure development and testing | Met in code | Lint and tests in CI, security tests for the team server [claim: .github/workflows/ci.yml; ee/keepfold_business/tests/test_threats_isolation.py; ee/keepfold_business/tests/test_threats_connectors.py] |
| 8.30 Outsourced development | Not applicable | [claim: n/a] |
| 8.31 Separation of environments | Organisation | [claim: org] |
| 8.32 Change management | Met in code | CI on every change, and a vault backup before an update [claim: .github/workflows/ci.yml; docs/STABILITY.md::Update backs up first] |
| 8.33 Test information | Met in code | Tests use made-up fixtures and never a real vault [claim: tests/test_fixture_vaults.py] |
| 8.34 Audit testing | Not applicable | No external audit has happened yet [claim: n/a] |

## Gaps we know about

- No SOC 2 report and no ISO 27001 certificate.
- Keepfold does not encrypt the live vault or the live team root. Server export downloads and the `--out` copy are plain zips, and a backup is a plain zip until a recovery key is set up. There are no passphrase-encrypted exports from the team server. [claim: docs/TEAM.md::Disk encryption by Keepfold itself; docs/TEAM.md::The downloads are plain]
- SIEM: records reach one only through the `webhooks` endpoints listed in `team.yaml`. SAML is sign-in only (no encrypted assertions, provider-started sign-in or logout) and SCIM is users and groups only.
- No command puts the recovery key, or the key service credential, into a new machine's credential store after a restore. [claim: docs/TEAM.md::Restoring on a new machine]
