# Keepfold trust centre

This is where a security or privacy reviewer starts. It says what Keepfold does to protect data, what it leaves to you, and where to check each statement in the code.

## What we do not have

Keepfold has no SOC 2 report and no ISO 27001 certificate. No auditor has assessed it. No one has registered it with the Cloud Security Alliance STAR registry. Nothing on these pages is an attestation. The control list shows how the controls are met in the code, so a reviewer or an auditor can check it. [claim: n/a]

## The pages

| Page | What it holds |
| --- | --- |
| [AI-CAIQ answers](ai-caiq.md) | Our answers to questions in the style of the CSA AI Consensus Assessment, for a local-first app with an optional team server |
| [Shared responsibility](shared-responsibility.md) | What Keepfold does, what you or your admin does, and what your AI app vendor does |
| [SOC 2 and ISO 27001 control list](controls.md) | Each control, and how Keepfold meets it, or why it does not apply, or that it is your organisation's job |
| [DPDP and GDPR feature map](../COMPLIANCE.md) | Each duty in India's DPDP Act and the EU GDPR, the Keepfold feature that bears on it, and what is not covered. A draft for legal review |

## The short version

- Keepfold keeps your notes in plain Markdown and JSONL files in a folder on your own computer. It has no account and no telemetry. [claim: docs/PRIVACY.md::Local first]
- Every place the code can reach the network is listed in one registry, and a test fails when a module reaches the network without an entry. [claim: src/keepfold/egress.py::REGISTRY; tests/test_egress.py]
- The team server of the Business edition blocks connections outside the private network by default. [claim: ee/keepfold_business/src/keepfold_business/config.py::zero_egress]
- Keepfold does not encrypt the live vault or the live team root. It relies on the disk encryption of your operating system, and the team server refuses to start on a disk it cannot show is encrypted. [claim: docs/TEAM.md::Disk encryption by Keepfold itself; ee/keepfold_business/src/keepfold_business/root.py::disk_problem]
- Backups and exports are sealed with the age format once you have set up a recovery key (`keepfold backup setup`, or `keepfold business backup-setup` on the team server). Before that (or with `--plain` on the team server), a backup is a plain zip. Downloads of a team export, and the `--out` copy, are plain zips. The team keyring can also be wrapped by a key service you run. [claim: src/keepfold/backup/sealed_files.py::_sealing; docs/TEAM.md::Backups of the team root are sealed once you set up a recovery key; docs/TEAM.md::The downloads are plain; ee/keepfold_business/src/keepfold_business/kms.py::Azure]
- A backup can be restored (`keepfold restore`, `keepfold business restore`). Restoring a team root on a new machine does not put the recovery key into that machine's credential store, and no command does that yet. [claim: ee/keepfold_business/src/keepfold_business/rootbackup.py::restore_root; docs/TEAM.md::Restoring on a new machine]
- A shred destroys the keys of sealed backups, so those backups can no longer be opened. It is not erasure under the GDPR. [claim: ee/keepfold_business/src/keepfold_business/cascade.py::shred_backups; docs/TEAM.md::A shred is not erasure under the GDPR]
- A page you forget is removed from your notes, events and caches. A one way hash of it is kept so a later import does not bring it back. A hash is pseudonymised data, not erased data. [claim: src/keepfold/forget/entry.py::forget; src/keepfold/tombstone.py::Tombstone]
- The audit trail of the team server is a hash chain you can verify. [claim: ee/keepfold_business/src/keepfold_business/audit.py::verify]

## Licence boundary

The core is MIT licensed. The Business edition under `ee/` has its own licence file. [claim: LICENSE; ee/keepfold_business/LICENSE]

## Related documents

- [Privacy](../PRIVACY.md) is the full list of what Keepfold sends and where. [claim: docs/PRIVACY.md]
- [The team server guide](../TEAM.md) covers install, sign-in, roles, audit, backup and what is not in 1.0. [claim: docs/TEAM.md]
- [Security policy](../../SECURITY.md) tells you how to report a vulnerability. [claim: SECURITY.md]

## Report a problem

Use GitHub's private vulnerability reporting, as described in the security policy. Do not open a public issue for a security or privacy bug.
