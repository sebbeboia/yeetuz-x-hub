#!/usr/bin/env bash
# Plan 4a: bake the offline ORBITAL // RECON page into <repo>/orbital/ for the hub.
# Run on the DEV host (it fetches Shodan/NVD/satellite data); the Pi stays offline.
# Usage: provision/bake-orbital.sh <path-to-orbital-recon-repo> [host,host,...]
set -euo pipefail

ORBITAL_SRC="${1:?usage: bake-orbital.sh <orbital-recon-dir> [hosts]}"
HOSTS="${2:-}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$REPO/orbital"

cd "$ORBITAL_SRC"
ARGS=(--internetdb --cap 40 --nvd-dates --satellite --patch orbital-recon.html)
[ -n "$HOSTS" ] && ARGS+=(--host "$HOSTS")
python3 shodan_bridge.py "${ARGS[@]}"

mkdir -p "$OUT/vendor"
# Pin the same libraries the page loads, so the Pi needs no network.
curl -sfL -o "$OUT/vendor/three.min.js" https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js
curl -sfL -o "$OUT/vendor/libphonenumber-js.min.js" https://cdnjs.cloudflare.com/ajax/libs/libphonenumber-js/1.13.12/libphonenumber-js.min.js

python3 - "$ORBITAL_SRC/orbital-recon.live.html" "$OUT/index.html" <<'PY'
import re, sys
src, dst = sys.argv[1], sys.argv[2]
s = open(src, encoding="utf-8").read()
# No outbound fonts; local copies of the two scripts.
s = re.sub(r'<link[^>]*fonts\.(googleapis|gstatic)\.com[^>]*>\n?', '', s)
s = s.replace("https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js", "vendor/three.min.js")
s = s.replace("https://cdnjs.cloudflare.com/ajax/libs/libphonenumber-js/1.13.12/libphonenumber-js.min.js", "vendor/libphonenumber-js.min.js")
open(dst, "w", encoding="utf-8").write(s)
print("baked:", dst)
PY
