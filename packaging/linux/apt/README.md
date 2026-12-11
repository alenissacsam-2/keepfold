# Keepfold apt repository

Builds a pool-style apt repo from the release `.deb` (`packaging/linux/build.sh` makes it).

```bash
bash packaging/linux/apt/build_repo.sh dist/keepfold_0.9.0_amd64.deb dist/apt
```

Needs `apt-utils` (`apt-ftparchive`) and, to sign, `gpg`. Host `dist/apt` on any static HTTPS server (GitHub Pages, a bucket, an internal web server).

## Signing

Make a key yourself, off the repo, and keep the private half out of git:

```bash
gpg --quick-generate-key "Keepfold apt <you@example.org>" rsa4096 sign 2y
export APT_SIGN_KEY=<KEYID>        # placeholder: your own key id or fingerprint
bash packaging/linux/apt/build_repo.sh dist/keepfold_0.9.0_amd64.deb dist/apt
```

The script writes `Release`, `Release.gpg`, `InRelease` and `keepfold-archive-keyring.gpg` (the public key). No key ships in this repository and none is created by the script. Unsigned builds are for tests only.

## Client side (Ubuntu 24.04 and later, Debian 12 and later)

```bash
sudo install -d /etc/apt/keyrings
sudo curl -fsSL https://apt.example.org/keepfold-archive-keyring.gpg -o /etc/apt/keyrings/keepfold.gpg
echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/keepfold.gpg] https://apt.example.org stable main" \
  | sudo tee /etc/apt/sources.list.d/keepfold.list
sudo apt update && sudo apt install keepfold
```

Replace `apt.example.org` with where you host the repo. For a fleet, push the keyring file and the `.list` line with your config management (Ansible, Puppet, cloud-init), then `apt install keepfold` as a normal package; `unattended-upgrades` then updates it.

Test without signing (never in production): `deb [arch=amd64 trusted=yes] file:/path/to/dist/apt stable main`. `.github/workflows/fleet.yml` (job `apt`) runs exactly this in a clean `ubuntu:24.04` container.
