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
for file in scripts/galpi_connectors_upgrade.sql scripts/check_connector_schema.py galpi/connectors.sql docs/CONNECTORS.md docs/CONNECTOR-TOOLS.md; do
    test -s "$dest/$file"
    cmp "$file" "$dest/$file"
done
git diff --quiet HEAD -- LICENSE.md galpi scripts web ci/wheels requirements-link.txt requirements.lock package.json package-lock.json public vite.config.mjs index.html
version=2.0.2
if [[ -n "${GALPI_LINK_ARCHIVE:-}" ]]; then
    version=$(.venv/bin/python -c 'import json; print(json.load(open("dist/onedit.json"))["version"])')
    link_sha=$(.venv/bin/python -c 'import sys; from scripts.stage_onedit import LIVE_KITS; print(LIVE_KITS[sys.argv[1]]["server"])' "$version")
    test -s dist/onedit-live.sha256
    test -s dist/onedit-live.app
fi
cmp dist/onedit.json ".onedit/releases/$version/release.json"
cp -r ".onedit/releases/$version" "$dest/.onedit/releases/"
ln -s "releases/$version" "$dest/.onedit/current"
cp -r dist output/qa/sbom "$dest/"
# The default personal editor selected by .onedit/current may be different.
cp ".onedit/releases/$version/runtime/SBOM.cdx.json" "$dest/sbom/onedit.cdx.json"
# Only the immutable release archive, never an initialized server or its private.json.
if [[ -n "${GALPI_LINK_ARCHIVE:-}" ]]; then
    bundle="$dest/.onedit/onedit-link-workspace.tar.gz"
    cp -- "$GALPI_LINK_ARCHIVE" "$bundle"
    echo "$link_sha  $bundle" | sha256sum -c -
    for tool in galpi-install.py check_form_schema.py galpi_forms_upgrade.sql; do
        test -s "$dest/scripts/$tool"
        cmp "scripts/$tool" "$dest/scripts/$tool"
    done
    GALPI_ONEDIT_DEV_KIT="$version" .venv/bin/python -m scripts.form_lab.bundle --check-dist "$dest/dist/forms"
    .venv/bin/python -m pip download --only-binary=:all: --require-hashes -r ci/wheels/link.txt -d "$dest/wheels"
fi
git rev-parse HEAD > "$dest/REVISION"
.venv/bin/python -m pip download --only-binary=:all: --require-hashes -r ci/wheels/host.txt -d "$dest/wheels"
(cd "$dest"; find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
tar -czf output/galpi-offline.tar.gz -C "$tmp" galpi
sha256sum output/galpi-offline.tar.gz
