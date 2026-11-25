#!/usr/bin/env bash
# Plan 4a: bake the offline ORBITAL // RECON page into <repo>/orbital/ for the hub.
# Run on the DEV host (it fetches Shodan/NVD/satellite data); the Pi stays offline.
# Usage: provision/bake-orbital.sh <path-to-orbital-recon-repo> [hosts]
set -euo pipefail

ORBITAL_SRC="${1:?usage: bake-orbital.sh <orbital-recon-dir> [hosts]}"
HOSTS="${2:-}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$REPO/orbital"

# Pinned vendored libraries: URL and SHA-256. A mismatch aborts the bake.
THREE_URL="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"
THREE_SHA="9274bbcec8d96168626c732b5d31c775aa8cfb7eaa0599bec0c175908a2c1ce2"
PHONE_URL="https://cdnjs.cloudflare.com/ajax/libs/libphonenumber-js/1.13.12/libphonenumber-js.min.js"
PHONE_SHA="61b4608a9f4078922ed3d7346e1c5cc69e9b923126a4dfe61c20397507b60809"

fetch_pinned() { # url sha dest
  local url="$1" sha="$2" dest="$3" tmp
  tmp="$(mktemp)"
  curl -sfL --proto '=https' --tlsv1.2 -o "$tmp" "$url"
  if ! echo "$sha  $tmp" | sha256sum -c --quiet -; then
    rm -f "$tmp"
    echo "checksum mismatch for $url — refusing to bake" >&2
    exit 1
  fi
  mv "$tmp" "$dest"
}

cd "$ORBITAL_SRC"
ARGS=(--internetdb --cap 40 --nvd-dates --satellite --patch orbital-recon.html)
[ -n "$HOSTS" ] && ARGS+=(--host "$HOSTS")
python3 shodan_bridge.py "${ARGS[@]}"

mkdir -p "$OUT/vendor"
fetch_pinned "$THREE_URL" "$THREE_SHA" "$OUT/vendor/three.min.js"
fetch_pinned "$PHONE_URL" "$PHONE_SHA" "$OUT/vendor/libphonenumber-js.min.js"

python3 - "$ORBITAL_SRC/orbital-recon.live.html" "$OUT/index.html" "$THREE_URL" "$PHONE_URL" <<'PY'
import re, sys
src, dst, three_url, phone_url = sys.argv[1:5]
s = open(src, encoding="utf-8").read()
# No outbound fonts.
s = re.sub(r'<link[^>]*fonts\.(googleapis|gstatic)\.com[^>]*>\n?', '', s)
# Point the two pinned scripts at the local copies.
for url, local in ((three_url, "vendor/three.min.js"), (phone_url, "vendor/libphonenumber-js.min.js")):
    if url not in s:
        sys.exit(f"expected script not found in page: {url}")
    s = s.replace(url, local)
# Fail closed: no remaining external script or stylesheet may load in the hub origin.
# (Plain links such as the Shodan/MITRE buttons are user-clicked, not loaded.)
bad = re.findall(r'<(?:script|link)[^>]+(?:src|href)=["\']https?://[^"\']+["\']', s, re.I)
if bad:
    sys.exit(f"external script/stylesheet still referenced: {bad[:3]}")
open(dst, "w", encoding="utf-8").write(s)
print("baked:", dst)
PY
