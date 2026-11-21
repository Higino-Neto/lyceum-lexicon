#!/usr/bin/env bash
# Publishes build/out as the GitHub Release v<version> of this repository.
set -euo pipefail
version="${1:?usage: ./publish.sh <version>}"
out="build/out"
test -f "$out/manifest.json"
grep -q "\"version\": \"$version\"" "$out/manifest.json" || { echo "manifest version differs from $version" >&2; exit 1; }
gh release create "v$version" "$out"/*.db "$out/manifest.json" \
  --title "Lyceum Lexicon $version" \
  --notes "Wiktionary dictionary packs built from the Wiktextract dump. Data: CC BY-SA 4.0 / GFDL, Wiktionary contributors." \
  --latest
