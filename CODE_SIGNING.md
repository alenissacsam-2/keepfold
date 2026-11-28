# Code signing policy

**The Keepfold installer is not signed yet.** Windows may say it "protected your PC" when you run `KeepfoldSetup.exe`, and Windows 11 with Smart App Control on blocks it. Signing is being applied for from SignPath Foundation, which offers free code signing to open-source projects. Until it is approved, this page describes the policy we will follow, not something already in effect. See [docs/INSTALL.md](docs/INSTALL.md) for what to do meanwhile.

If signing is approved, this notice will apply to the Windows releases:

Free code signing provided by [SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org).

The certificate is issued to SignPath Foundation, so Windows will show "SignPath Foundation" as the publisher, not Keepfold.

## What is signed

Once signing is approved, only files built from this repository's own source, by a release build that runs on GitHub-hosted runners from a tagged commit of [alenissacsam-2/keepfold](https://github.com/alenissacsam-2/keepfold). Third-party files that ship inside the installer (Python packages and their libraries) are not signed with this certificate. The Mac and Ubuntu builds are not covered by SignPath.

## Roles

Every release signature needs a manual approval. For now one person holds all three roles.

| Role | Who | What they do |
|---|---|---|
| Author | `<owner: GitHub handle>` | Writes the code and starts the release build |
| Reviewer | `<owner: GitHub handle, or a second reviewer if there is one>` | Reviews the changes in a release |
| Approver | `<owner: GitHub handle>` | Approves each signing request |

Everyone with a role uses multi-factor authentication on GitHub and on SignPath.

## Privacy

Keepfold sends nothing about you anywhere on its own. The only automatic connection is a check with GitHub for a new version, which you can turn off. See [docs/PRIVACY.md](docs/PRIVACY.md).

## Changes to your computer

Keepfold changes other programs' settings (for example an AI app's configuration) only after you click Connect and see the change. It can be removed under **Settings > Apps > Installed apps**, and your vault is kept.

## Reporting a problem

For a suspicious or wrongly signed file, report it privately as described in [SECURITY.md](SECURITY.md).
