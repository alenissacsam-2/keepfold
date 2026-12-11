#!/usr/bin/env bash
# Pool-style apt repository from the Keepfold .deb (needs apt-utils: apt-ftparchive; gpg to sign).
#   bash packaging/linux/apt/build_repo.sh dist/keepfold_0.9.0_amd64.deb [OUTDIR=dist/apt]
# Layout: OUTDIR/pool/main/k/keepfold/*.deb and OUTDIR/dists/stable/{Release,InRelease,Release.gpg,
# main/binary-amd64/Packages{,.gz}}. Serve OUTDIR over HTTPS (any static host).
# Signing: export APT_SIGN_KEY=<key id or fingerprint> (a key in your own keyring; this repo
# never holds one). Without it the repo is built unsigned and users need [trusted=yes], which is
# for tests only. See README.md.
set -euo pipefail
DEB=${1:?usage: build_repo.sh <keepfold_*.deb> [outdir]}
OUT=${2:-dist/apt}
SUITE=stable
[ -f "$DEB" ] || { echo "no such file: $DEB" >&2; exit 1; }
rm -rf "$OUT"
POOL=$OUT/pool/main/k/keepfold
BIN=$OUT/dists/$SUITE/main/binary-amd64
mkdir -p "$POOL" "$BIN"
cp "$DEB" "$POOL/"
(cd "$OUT" && apt-ftparchive packages pool > "dists/$SUITE/main/binary-amd64/Packages")
gzip -9kf "$BIN/Packages"
cat > "$OUT/apt-release.conf" <<CONF
APT::FTPArchive::Release {
  Origin "Keepfold";
  Label "Keepfold";
  Suite "$SUITE";
  Codename "$SUITE";
  Architectures "amd64";
  Components "main";
  Description "Keepfold apt repository";
};
CONF
apt-ftparchive -c "$OUT/apt-release.conf" release "$OUT/dists/$SUITE" > "$OUT/Release.tmp"
mv "$OUT/Release.tmp" "$OUT/dists/$SUITE/Release"
rm "$OUT/apt-release.conf"
if [ -n "${APT_SIGN_KEY:-}" ]; then
  gpg --batch --yes --default-key "$APT_SIGN_KEY" -abs -o "$OUT/dists/$SUITE/Release.gpg" "$OUT/dists/$SUITE/Release"
  gpg --batch --yes --default-key "$APT_SIGN_KEY" --clearsign -o "$OUT/dists/$SUITE/InRelease" "$OUT/dists/$SUITE/Release"
  # the public key users trust, binary form for signed-by=
  gpg --export "$APT_SIGN_KEY" > "$OUT/keepfold-archive-keyring.gpg"
else
  echo "APT_SIGN_KEY not set: repository left UNSIGNED" >&2
fi
find "$OUT" -type f | sort
