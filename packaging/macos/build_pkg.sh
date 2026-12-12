#!/usr/bin/env bash
# Flat installer package for Jamf / MDM from the Keepfold.app that build.sh made:
#   bash packaging/macos/build.sh && bash packaging/macos/build_pkg.sh
# Into dist/: Keepfold-<v>-macos-arm64.pkg, installing /Applications/Keepfold.app (+ .sha256).
# UNTESTED: written without a Mac; the Mac VM run is the owner's step. Unsigned (no Developer ID):
# MDM-pushed packages run fine, a double-click shows Gatekeeper's warning. To sign, pass
# SIGN_ID="Developer ID Installer: ..." (a certificate we do not have; never put it in the repo).
set -euo pipefail
cd "$(dirname "$0")/../.."
APP=dist/macos-build/Keepfold.app
[ -d "$APP" ] || { echo "run packaging/macos/build.sh first ($APP missing)" >&2; exit 1; }
VERSION=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$APP/Contents/Info.plist")
NAME=Keepfold-$VERSION-macos-$(uname -m)
STAGE=dist/macos-build/pkg
rm -rf "$STAGE"
mkdir -p "$STAGE/root/Applications"
ditto "$APP" "$STAGE/root/Applications/Keepfold.app"
SIGN=()
[ -n "${SIGN_ID:-}" ] && SIGN=(--sign "$SIGN_ID")
# the component package; the .app is not relocatable, so an update replaces it in place
pkgbuild --root "$STAGE/root" --identifier io.github.alenissacsam-2.keepfold --version "$VERSION" \
  --install-location / "$STAGE/component.pkg"
# the product archive (flat pkg MDMs take)
# ${SIGN[@]+...}: an empty array under set -u is "unbound" in macOS bash 3.2
productbuild --package "$STAGE/component.pkg" ${SIGN[@]+"${SIGN[@]}"} "dist/$NAME.pkg"
(cd dist && shasum -a 256 "$NAME.pkg" > "$NAME.pkg.sha256")
pkgutil --check-signature "dist/$NAME.pkg" || true
ls -l "dist/$NAME.pkg"
