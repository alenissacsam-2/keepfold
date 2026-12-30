# DPDP and GDPR feature map

**Draft for legal review. Not legal advice.**

This page maps the duties in two laws to the Keepfold features that bear on them. The laws are India's Digital Personal Data Protection Act, 2023 (the Act) with the Digital Personal Data Protection Rules, 2025 (the Rules), and the EU General Data Protection Regulation (GDPR). It says what the features do. It does not say that Keepfold, or anyone who runs it, complies with either law. Keepfold has no audit, certificate or attestation for either law. [claim: n/a]

Every row names its backing file or symbol. A test checks that each one still exists. [claim: tests/test_compliance_claims.py]

## Sources and how they were checked

- The Act: the text on indiacode.nic.in, as on 19 November 2025. Section numbers below were read in that text.
- The Rules: G.S.R. 846(E), published 13 November 2025 and hosted on meity.gov.in. Rule numbers below were read in that text. Rules 3 and 5 to 16 start 18 months after publication, and Rule 4 starts one year after. The corrigendum G.S.R. 892(E) was not read.
- The GDPR: Regulation (EU) 2016/679. The EUR-Lex site refused automated access while this page was drafted. The article numbers come from the author's knowledge of the Regulation and were not re-read in the official text. A reviewer must check each one on eur-lex.europa.eu.
- Product facts come from [Privacy](PRIVACY.md), [the team server guide](TEAM.md), the [trust centre](trust/README.md) and the code.

## Who is the fiduciary or controller

The answer depends on how Keepfold is run. Each setup is listed with the open question for the lawyer.

| Setup | Who runs it | Role of Keepfold's maker | Role of the user or organisation |
| --- | --- | --- | --- |
| Personal app on the user's own device | The user | None. The maker receives no data, runs no service and has no account system. | The user processes their own data on their own device. The Act excludes personal data processed by an individual for a personal or domestic purpose (section 3(c)(i)). The GDPR has a similar household exemption (Article 2(2)(c)). Whether this fits a student who keeps a learner model for study is a question for the lawyer. |
| Keepfold Teams server | The deploying organisation, on its own machine | None while the organisation hosts it. The licence does not let anyone else host it for the organisation. | The organisation decides why and how members' data is processed. That makes it the Data Fiduciary under the Act and the controller under the GDPR. |
| A third party hosts the team server for an organisation | The host | Not offered today. If the maker or anyone else hosted it, the host would likely be a Data Processor (Act section 8(2), GDPR Article 28). | The organisation stays fiduciary or controller. |
| The AI app a person connects (Claude, ChatGPT, Gemini, Cursor and others) | The AI app's vendor | None | The vendor decides what it does with text Keepfold returns. It is a separate party. For a team, whether it is a processor, a recipient or a separate fiduciary or controller depends on the organisation's contract and settings. |

Open questions for the lawyer:

1. Does the personal-or-domestic exclusion (Act section 3(c)(i), GDPR Article 2(2)(c)) cover the personal app in every case, including a student whose school asks them to use it?
2. In the team setup, is the organisation alone the fiduciary or controller, and are the AI vendors its processors, its recipients or separate fiduciaries or controllers?
3. Would the maker become a processor, or a joint fiduciary or controller, through support access, a hosted offer or a future update service? Today the maker has no access to any deployment.
4. Does the learner model count as tracking or behavioural monitoring of children (Act section 9(3)) or as profiling (GDPR Article 4(4)), when a school deploys it for minors?

## Status words

| Word | Meaning |
| --- | --- |
| Covered | A Keepfold feature performs the duty or the technical part of it. The row names the code or test. |
| Partly | A feature helps. The row says what is left to the organisation. |
| Not covered | Keepfold has no feature for it. |
| Deployer's duty | The deploying organisation must do it. Keepfold gives no feature. |

## DPDP Act 2023 and Rules 2025

| Duty | Source | Status | What Keepfold does | Backing |
| --- | --- | --- | --- | --- |
| Notice before a consent request: itemised data, purpose, how to withdraw, how to use rights, how to complain to the Board | Act section 5, Rule 3 | Partly | The personal app has no fiduciary to give notice. For a team, Privacy lists what the server stores, who can read it and what it never reads, and the organisation can adapt that text. Keepfold shows members no notice at join and does not store that a notice was given. | [claim: docs/PRIVACY.md::Team server (Business edition)] |
| Consent that is free, specific, informed and clear, limited to what is needed | Act sections 4(1)(a) and 6(1) to 6(3) | Partly | In the personal app each import, each AI app connection and each cloud category (a kind of browsing that cloud AI apps may read) is a choice the user makes. A cloud AI app sees a category only when the user opts that category in. For a team, Keepfold records no consent. An employer may rely on another ground, such as section 7(i) for employment, which is the organisation's call. | [claim: src/keepfold/browse/privacy.py::_hidden_categories; docs/PRIVACY.md::What the AI model sees] |
| Proof that notice was given and consent obtained | Act section 6(10) | Not covered | Keepfold keeps no consent record. | [claim: n/a] |
| Withdraw consent with ease comparable to giving it, and stop processing | Act sections 6(4) to 6(6) | Partly | In the personal app the user turns a source, an AI app or a cloud category off, and runs forget to remove what was kept. In the team server an admin can disable a member, revoke tokens or use the kill switch. There is no per-purpose consent to withdraw. | [claim: src/keepfold/share.py::set_kill; ee/keepfold_business/src/keepfold_business/tokens.py::kill; ee/keepfold_business/src/keepfold_business/cascade.py::remove_user] |
| Consent Manager | Act sections 6(7) to 6(9), Rule 4 | Not covered | Keepfold does not act as a Consent Manager and does not integrate with one. | [claim: n/a] |
| Legitimate uses, such as employment | Act section 7 | Deployer's duty | The organisation picks the ground for each purpose. | [claim: org] |
| Accuracy and completeness where data affects a decision or is disclosed to another fiduciary | Act section 8(3) | Partly | Lines about a person carry a status of yours, confirmed or guess, and an AI app's inference stays a guess until the person confirms it. Keepfold makes no decision about a person that the Act would call an effect on them. | [claim: src/keepfold/claims.py; src/keepfold/export_notes.py::claims.jsonl] |
| Technical and organisational measures | Act section 8(4), Rule 6(1)(g) | Partly | Access rules, a single access gate, write checks and a drift test for network calls. Organisational measures are the deployer's. | [claim: src/keepfold/access.py::may_see; tests/test_egress.py] |
| Reasonable security safeguards: encryption, obfuscation, masking or tokens | Act section 8(5), Rule 6(1)(a) | Partly | Aadhaar, PAN, passport and card numbers are masked before text reaches a cloud AI app. Passwords are salted scrypt hashes. Tokens are stored as SHA-256 only. The team server makes a TLS certificate. Keepfold does not encrypt files. It relies on disk encryption, and the team server refuses to start on a disk it cannot show is encrypted. | [claim: src/keepfold/idmask.py::mask; ee/keepfold_business/src/keepfold_business/local_auth.py::hash_password; ee/keepfold_business/src/keepfold_business/tls.py::ensure; ee/keepfold_business/src/keepfold_business/root.py::disk_problem] |
| Access control | Rule 6(1)(b) | Covered | Roles, spaces and grants are checked on every team request. A token carries no permission, so a revoke applies to the next call. An admin does not read a space by being admin. | [claim: ee/keepfold_business/src/keepfold_business/policy.py::can; ee/keepfold_business/tests/test_policy.py] |
| Logs, monitoring and review to detect unauthorised access | Rule 6(1)(c) | Partly | The team server writes a hash chained audit trail with no page text that an admin can verify. Keepfold does not alert on anything. The deployer must review the trail. | [claim: ee/keepfold_business/src/keepfold_business/audit.py::verify; ee/keepfold_business/tests/test_audit.py] |
| Backups for continued processing | Rule 6(1)(d) | Covered | A vault backup before every update, `keepfold backup`, and a team root backup that checks the audit chain. The team server has no restore command. | [claim: src/keepfold/backup/writing.py::backup; ee/keepfold_business/src/keepfold_business/rootbackup.py::backup_root; docs/TEAM.md::What is not in 1.0] |
| Retain logs and data for one year for detection and investigation | Rules 6(1)(e) and 8(3) | Not covered | The audit trail has no retention rule of its own. An admin can trim old monthly files by hand with `keepfold business audit trim`. The deployer sets the retention period. | [claim: n/a] |
| Processor contract with security terms | Act section 8(2), Rule 6(1)(f) | Deployer's duty | Keepfold's maker is not a processor in either setup. The organisation signs contracts with any host and with AI vendors. | [claim: org] |
| Breach intimation to the Board and each affected person; 72 hour detailed report | Act section 8(6), Rule 7 | Deployer's duty | Keepfold has no breach detector and sends no notice. The project holds no user data and cannot see a breach on anyone's computer. The audit trail, token revoke and kill switch help an organisation investigate and contain one (`keepfold business audit`, `token revoke`, `kill on`). | [claim: org] |
| Erase data when consent is withdrawn or the purpose is served | Act section 8(7) | Partly | `keepfold forget` removes a page from notes, events and caches and prints a receipt of what it could not remove. The team server forgets a page across spaces, removes a person with their personal space and email, and deletes pages older than a retention period set per space. A one way hash of a forgotten page stays so an import does not bring it back. A hash is pseudonymised data, not erased data. | [claim: src/keepfold/forget/entry.py::forget; src/keepfold/tombstone.py::Tombstone; tests/test_forget.py::test_canary_leaves_every_store; ee/keepfold_business/src/keepfold_business/cascade.py::retention_pass] |
| Deemed purpose end after inactivity, with 48 hour warning, for e-commerce, gaming and social media classes | Act section 8(8), Rule 8(1) and (2), Third Schedule | Not covered | The Third Schedule names classes of fiduciary that Keepfold's users are not expected to be. Keepfold has no inactivity timer for people. | [claim: n/a] |
| Publish contact of a person who answers questions | Act section 8(9), Rule 9 | Deployer's duty | Keepfold publishes no contact for a deployment. | [claim: org] |
| Grievance redress mechanism, answer within a stated period of at most 90 days | Act sections 8(10) and 13, Rule 14(3) | Not covered | Keepfold has no grievance channel. SECURITY.md takes vulnerability reports only. | [claim: SECURITY.md] |
| Right to a summary of data and the parties it was shared with | Act section 11 | Partly | The personal app's files are the user's own. `keepfold export notes` writes pages, a levels file and a claims file. Privacy and the network registry list every party Keepfold can send data to. A team member can export their personal space. The server has no search by person across shared spaces. | [claim: src/keepfold/export_notes.py::export; src/keepfold/egress.py::REGISTRY; ee/keepfold_business/src/keepfold_business/exports.py::personal] |
| Right to correction, completion and updating | Act section 12(1) and 12(2) | Partly | Pages are plain Markdown the user edits. An AI app corrects a page with `keepfold_patch`. In a shared team space a change waits in a steward queue that can edit or reject it. Keepfold has no request form or tracker. | [claim: docs/tools.md::keepfold_patch; ee/keepfold_business/src/keepfold_business/queue.py] |
| Right to erasure | Act section 12(3) | Partly | As for section 8(7). The receipt names what stays: git history, backups, raw exports, what AI apps already received and synced folder history. | [claim: src/keepfold/forget/entry.py::forget; docs/PRIVACY.md::What it cannot remove] |
| Right to nominate another person for death or incapacity | Act section 14, Rule 14(4) | Not covered | Keepfold has no nominee feature. A team admin can export a disabled or removed member's personal space with a stated reason, which is the nearest feature (`keepfold business export`). | [claim: n/a] |
| Publish how to make a rights request | Rule 14(1) and (2) | Deployer's duty | Keepfold publishes no request route for a deployment. | [claim: org] |
| Verifiable parental consent; no tracking or behavioural monitoring of children; no targeted advertising | Act section 9, Rules 10 to 12, Fourth Schedule | Not covered | Keepfold has no age check and no parental consent flow. It has no advertising. The Fourth Schedule gives educational institutions limited exemptions, which a school must assess itself. | [claim: n/a] |
| Significant Data Fiduciary: India based Data Protection Officer, independent auditor, yearly impact assessment and audit, algorithm diligence | Act section 10, Rule 13 | Deployer's duty | Keepfold gives an organisation inputs: the audit trail, the network registry and the trust pages. It has no DPO, auditor or assessment tool. | [claim: org] |
| Data localisation set by the Government for a Significant Data Fiduciary | Rule 13(4) | Partly | The team server runs on the organisation's own machine. With zero egress on, which is the default, it refuses connections outside the private network. | [claim: ee/keepfold_business/src/keepfold_business/config.py::zero_egress; ee/keepfold_business/src/keepfold_business/egress.py::EgressError] |
| Transfer outside India, subject to the Government's restrictions | Act section 16, Rule 15 | Partly | Keepfold sends nothing outside the device unless the user asks. The registry lists every network call, and a test fails when one is missing. The team server blocks outside connections by default. Text that an AI app receives goes to that vendor wherever it runs. The deployer chooses the AI apps and checks any country restriction. | [claim: src/keepfold/egress.py::REGISTRY; tests/test_egress.py; docs/PRIVACY.md::Where Keepfold connects: the registry] |

## GDPR

| Duty | Source | Status | What Keepfold does | Backing |
| --- | --- | --- | --- | --- |
| Lawfulness, fairness and transparency | Art. 5(1)(a) | Partly | Privacy states what is kept and where it goes. The team notice and the lawful basis are the organisation's. | [claim: docs/PRIVACY.md::Local first] |
| Purpose limitation | Art. 5(1)(b) | Partly | Pages marked private stay out of tools. A folder on the exclude list is skipped. Cloud use is per category and opt in. The organisation sets the purposes. | [claim: src/keepfold/access.py::may_see; docs/GUIDE.md::keepfold exclude add] |
| Data minimisation | Art. 5(1)(c) | Partly | No telemetry and no account. The team audit trail never holds a query, a title or page text. Page ids appear only as keyed hashes. | [claim: docs/PRIVACY.md::Local first; ee/keepfold_business/src/keepfold_business/audit.py::hid] |
| Accuracy | Art. 5(1)(d) | Partly | As for Act section 8(3). | [claim: src/keepfold/claims.py] |
| Storage limitation | Art. 5(1)(e) | Partly | Retention per team space, and forget. There is no retention rule for a personal vault. The user decides. | [claim: ee/keepfold_business/src/keepfold_business/cascade.py::retention_pass; docs/TEAM.md::Retention] |
| Integrity and confidentiality | Art. 5(1)(f), Art. 32 | Partly | As for Act section 8(5) and Rule 6. The trust centre lists the controls and the gaps, among them no file encryption by Keepfold. | [claim: docs/trust/controls.md::Gaps we know about; ee/keepfold_business/src/keepfold_business/tokens.py::kill] |
| Accountability | Art. 5(2), Art. 24 | Deployer's duty | The trust pages and the claim checks help a reviewer. Keepfold keeps no records on behalf of the organisation. | [claim: org] |
| Lawful basis | Art. 6 | Deployer's duty | The organisation names a basis for each purpose. Keepfold does not record one. | [claim: org] |
| Conditions for consent and withdrawal | Art. 7 | Partly | As for Act sections 6 and 6(4). Keepfold keeps no consent record. | [claim: src/keepfold/browse/privacy.py::_hidden_categories; src/keepfold/share.py::set_kill] |
| Child's consent | Art. 8 | Not covered | No age check and no parental consent flow. | [claim: n/a] |
| Special categories, such as health | Art. 9 | Partly | A chat imported as private, such as health, never feeds the shared profile. Private pages stay out of AI app tools. The Article 9 condition is the organisation's. | [claim: docs/PRIVACY.md::Your data; src/keepfold/access.py::audience_of_note] |
| Transparent communication and time limits for requests | Art. 12 | Deployer's duty | Keepfold has no request log and no deadline clock. | [claim: org] |
| Information to give the data subject | Art. 13 and 14 | Deployer's duty | As for Act section 5. | [claim: org] |
| Right of access | Art. 15 | Partly | As for Act section 11. The `access` log shows each time an AI app acted as the user. In the team server, the audit trail records reads by person. | [claim: src/keepfold/share.py::access_rows; ee/keepfold_business/src/keepfold_business/exports.py::personal] |
| Right to rectification | Art. 16 | Partly | As for Act section 12(2). | [claim: docs/tools.md::keepfold_patch] |
| Right to erasure | Art. 17(1) | Partly | As for Act section 8(7) and 12(3). | [claim: src/keepfold/forget/entry.py::forget; tests/test_forget.py::test_canary_leaves_every_store] |
| Tell other controllers to erase | Art. 17(2) | Not covered | The receipt lists AI apps among what stays. Keepfold cannot reach an AI vendor's copy. | [claim: n/a] |
| Right to restriction | Art. 18 | Partly | A private page, an exclude folder and the kill switch keep data out of tools without removing it. There is no named restriction mode. | [claim: src/keepfold/share.py::set_kill; docs/GUIDE.md::keepfold exclude add] |
| Notify recipients of rectification or erasure | Art. 19 | Not covered | Keepfold sends no such notice. | [claim: n/a] |
| Right to data portability | Art. 20 | Covered | Notes are plain Markdown and JSONL. `keepfold export notes` writes pages, a levels file, a claims file and the event files, minus private pages by default. A team member exports their personal space as a zip. Export works in every licence state. | [claim: src/keepfold/export_notes.py::export; tests/test_export_notes.py; ee/keepfold_business/src/keepfold_business/exports.py::personal; docs/TEAM.md::Export always works] |
| Right to object | Art. 21 | Partly | The user turns a source, an AI app or a cloud category off. A team member's objection goes to the organisation. | [claim: docs/PRIVACY.md::What the AI model sees] |
| Automated decisions with legal or similar effect | Art. 22 | Partly | Levels and review dates are computed from events to schedule study. No Keepfold feature makes a decision about a person with legal or similar effect. A school or employer that uses the output that way is the organisation's concern. | [claim: src/keepfold/levels/folds.py] |
| Controller responsibility | Art. 24 | Deployer's duty | See Article 5(2). | [claim: org] |
| Data protection by design and by default | Art. 25 | Covered | The vault is local files. There is no telemetry. Network calls are listed in one registry that a test keeps complete. The team server blocks outside connections by default. People pages are private by default. Cloud use is opt in. Secrets are scanned before saving. | [claim: src/keepfold/egress.py::REGISTRY; tests/test_egress.py; ee/keepfold_business/src/keepfold_business/config.py::zero_egress; src/keepfold/vault/secret_scan.py::scan_secrets] |
| Joint controllers | Art. 26 | Deployer's duty | Keepfold sets no joint arrangement. The organisation decides if it shares purposes with another party. | [claim: org] |
| Processor contract | Art. 28 | Deployer's duty | The maker is not a processor in either setup. A host or an AI vendor that processes for the organisation needs the organisation's contract. | [claim: org] |
| Records of processing | Art. 30 | Partly | Keepfold keeps no register of processing. The network registry and Privacy can feed one. | [claim: src/keepfold/egress.py::REGISTRY] |
| Security of processing | Art. 32 | Partly | See Article 5(1)(f). | [claim: docs/trust/controls.md::Gaps we know about] |
| Breach notice to the authority within 72 hours | Art. 33 | Deployer's duty | See Act section 8(6). | [claim: org] |
| Breach notice to the data subject | Art. 34 | Deployer's duty | See Act section 8(6). | [claim: org] |
| Data protection impact assessment | Art. 35 | Deployer's duty | Keepfold has no DPIA tool. A team that deploys it for students or for health data should assess it. | [claim: org] |
| Data protection officer | Art. 37 to 39 | Deployer's duty | Keepfold has no DPO. The organisation decides if it needs one. | [claim: org] |
| Transfers to third countries | Art. 44 to 49 | Partly | As for Act section 16. Keepfold relies on no transfer mechanism. The deployer picks AI apps and sets the transfer basis for text they receive. | [claim: src/keepfold/egress.py::REGISTRY; ee/keepfold_business/src/keepfold_business/config.py::zero_egress] |

## Gaps between the promises and the code

These are things a reader might expect from the documents. This section is for the owner to decide on.

- A forget leaves a keyed hash of what it removed, and the team audit trail keeps a person's id after they are removed. Both are written in the documents. Neither is erasure in the legal sense.
- Forget cannot reach the git history, backups, exports or an AI vendor's copy. The receipt says so.
- The team server has no consent record, no notice at join, no grievance route, no request tracker and no breach tool.
- Keepfold has no age check. The student edition may serve minors.
- The audit trail has no default retention, so a one year rule needs the deployer's own routine.
- Exports and backups are plain files, and Keepfold does not encrypt them.
- The official GDPR text was not read for this draft.
