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
cmp dist/onedit.json .onedit/releases/1.8.0/release.json
cp -r .onedit/releases/1.8.0 "$dest/.onedit/releases/"
ln -s releases/1.8.0 "$dest/.onedit/current"
cp -r dist output/qa/sbom "$dest/"
# Only the immutable release archive, never an initialized server or its private.json.
if [[ -n "${GALPI_LINK_ARCHIVE:-}" ]]; then
    bundle="$dest/.onedit/onedit-link-workspace.tar.gz"
    cp -- "$GALPI_LINK_ARCHIVE" "$bundle"
    echo "63536b412cafc8f12bb03a8ca45412e9d873b72e51a95184b8fa553307bcdfdf  $bundle" | sha256sum -c -
    .venv/bin/python -m pip download --only-binary=:all: -r requirements-link.txt -d "$dest/wheels"
fi
git rev-parse HEAD > "$dest/REVISION"
.venv/bin/python -m pip download --only-binary=:all: -r requirements.lock -d "$dest/wheels"
(cd "$dest"; find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
tar -czf output/galpi-offline.tar.gz -C "$tmp" galpi
sha256sum output/galpi-offline.tar.gz
