#!/usr/bin/env bash
# Run from a clean Git checkout after build + sbom. No application data.
set -euo pipefail
umask 077
mkdir -p output
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
dest="$tmp/galpi"
mkdir -p "$dest/.onedit/releases"
git archive HEAD | tar -x -C "$dest"
test -s "$dest/LICENSE.md"
git diff --quiet HEAD -- LICENSE.md galpi scripts web requirements.lock package.json package-lock.json public vite.config.mjs index.html
cmp dist/onedit.json .onedit/releases/2.0.2/release.json
cp -r .onedit/releases/2.0.2 "$dest/.onedit/releases/"
ln -s releases/2.0.2 "$dest/.onedit/current"
cp -r dist output/qa/sbom "$dest/"
# Only the immutable release archive, never an initialized server or its private.json.
if [[ -n "${GALPI_LINK_ARCHIVE:-}" ]]; then
    bundle="$dest/.onedit/onedit-link-workspace.tar.gz"
    cp -- "$GALPI_LINK_ARCHIVE" "$bundle"
    echo "6b40e5d628582b6c58ef605700f2f202a00351739c4b588774c7c29094576a59  $bundle" | sha256sum -c -
    .venv/bin/python -m pip download --only-binary=:all: -r requirements-link.txt -d "$dest/wheels"
fi
git rev-parse HEAD > "$dest/REVISION"
.venv/bin/python -m pip download --only-binary=:all: -r requirements.lock -d "$dest/wheels"
(cd "$dest"; find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
tar -czf output/galpi-offline.tar.gz -C "$tmp" galpi
sha256sum output/galpi-offline.tar.gz
