# Code signing policy

**The Keepfold installer is not signed yet.** Windows may say it "protected your PC" when you run `KeepfoldSetup.exe`, and Windows 11 with Smart App Control on may block it. Keepfold plans to apply to SignPath Foundation, which offers free code signing to open-source projects. Until signing is approved, this page describes the policy Keepfold will follow, not something already in effect. See [docs/INSTALL.md](docs/INSTALL.md) for what to do meanwhile.

If signing is approved, this notice will apply to the Windows releases:

Free code signing provided by [SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org).

The certificate is issued to SignPath Foundation, so Windows will show "SignPath Foundation" as the publisher, not Keepfold.

## What is signed today

Nothing is signed with a certificate. The Windows installer has no signature. The Mac app has only an ad-hoc signature (no developer identity, and Apple has not notarized it). The installer and the Mac and Ubuntu release files are published with a `.sha256` checksum, and the app's **Update now** checks the installer against it. The PyPI package is published from GitHub Actions through PyPI trusted publishing.

## What is signed once approved

Once signing is approved, only files built from this repository's own source, by a release build that runs on GitHub-hosted runners from a tagged commit of [alenissacsam-2/keepfold](https://github.com/alenissacsam-2/keepfold). Third-party files that ship inside the installer (Python packages and their libraries) are not signed with this certificate. The Mac and Ubuntu builds are not covered by SignPath.

## Roles

Every release signature needs a manual approval. For now one person holds all three roles.

| Role | Who | What they do |
|---|---|---|
| Author | [alenissacsam-2](https://github.com/alenissacsam-2) | Writes the code and starts the release build |
| Reviewer | [alenissacsam-2](https://github.com/alenissacsam-2) | Reviews the changes in a release |
| Approver | [alenissacsam-2](https://github.com/alenissacsam-2) | Approves each signing request |

Everyone with a role will use multi-factor authentication on GitHub and on SignPath.

## Privacy

Keepfold sends nothing about you anywhere on its own. The only automatic connection is the update check: the app asks GitHub for the latest release and, when there is a newer one, downloads the installer. The request carries nothing about you, and you can turn the automatic check off under **Status > Updates**. See [docs/PRIVACY.md](docs/PRIVACY.md).

## Changes to your computer

The installer puts Keepfold in a folder you choose and adds its shortcuts, a `keepfold` entry on your PATH and Start at login ([docs/INSTALL.md](docs/INSTALL.md) lists the options to skip them). Keepfold changes an AI app's settings only after you click Connect and see the change; after that it keeps its own marked block in that app's rules file up to date. It can be removed under **Settings > Apps > Installed apps**, and your vault is kept.

## Reporting a problem

For a suspicious or wrongly signed file, report it privately as described in [SECURITY.md](SECURITY.md).
