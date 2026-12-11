# Keepfold on managed Macs (Jamf Pro)

**Untested: written without a Mac. Running it on a Mac VM is the owner's step.** Apple Silicon only (as `build.sh`). `.github/workflows/fleet.yml` (job `pkg`) builds, installs and removes the pkg on macos-26; until that run is green it stays unproven.

## 1. Build the package

```bash
bash packaging/macos/build.sh        # Keepfold.app, DMG, update zip (CI does this on a release)
bash packaging/macos/build_pkg.sh    # dist/Keepfold-<v>-macos-arm64.pkg (+ .sha256)
```

`build_pkg.sh` runs `pkgbuild` (component, `/Applications/Keepfold.app`, identifier `io.github.alenissacsam-2.keepfold`) then `productbuild` into a flat `.pkg`. The app is ad-hoc signed (`codesign -s -`) and the pkg is **unsigned**: no Developer ID certificate exists (zero-money rule). A pkg that Jamf pushes runs without a Gatekeeper prompt for the pkg, but the app inside has no Developer ID or notarisation, so Gatekeeper can warn on first open. Options: a Jamf policy script that runs `xattr -dr com.apple.quarantine /Applications/Keepfold.app` (pushed installs normally carry no quarantine flag), or sign and notarise later with your own certificate (`SIGN_ID="Developer ID Installer: ..." bash packaging/macos/build_pkg.sh`).

## 2. Jamf Pro steps

1. Settings, Computer management, Packages, **New**: upload `Keepfold-<v>-macos-arm64.pkg`.
2. Computers, Configuration Profiles, **Upload**: `packaging/macos/keepfold.mobileconfig` (edit the two UUIDs and the organisation first). It only approves Keepfold's login item (macOS 13+) so users get no prompt. Scope it to the same smart group as the policy.
3. Computers, Policies, **New**: General: name "Install Keepfold", trigger Recurring Check-in, frequency Once per computer. Packages: add the pkg, action **Install**. Scope: the target group. Maintenance: Update inventory.
4. Upgrade: upload the newer pkg and change the policy's package (the pkg replaces `/Applications/Keepfold.app`). Users who keep the app's own **Update now** get the same files from the release zip. To stop that, ask each user to turn off **Check for updates automatically** in Status, or set `app:` / `update_check: false` in `~/.keepfold/config.yaml` (per user; Keepfold reads no MDM preference).
5. Uninstall: a policy running `/Applications/Keepfold.app/Contents/MacOS/keepfold-cli uninstall`, per user, or remove `/Applications/Keepfold.app`. Users' vaults and `~/.keepfold` stay.
6. Smart-group criterion for "installed": Application Title is `Keepfold.app`.

## 3. What is not set

Nothing about the user's vault, notes, AI apps or accounts is touched by the pkg or the profile. Each user opens the app once and runs its setup. Keepfold sends no telemetry, so there is no telemetry key to pre-set.
