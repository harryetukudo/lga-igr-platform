#!/usr/bin/env bash
# Assemble the browser demo (static site for GitHub Pages) from the real staff portal plus demo/web.
#   scripts/build_browser_demo.sh _site
set -euo pipefail
out="${1:-_site}"
root="$(cd "$(dirname "$0")/.." && pwd)"
rm -rf "$out" && mkdir -p "$out"
cp -r "$root/app/web/." "$out/"
cp -r "$root/demo/web/." "$out/"
cp -r "$root/demo/walkthrough" "$out/walkthrough"
# Load the demo stand-in before the portal script, and its styles after the portal's.
python3 - "$out/index.html" <<'PY'
import sys
p = sys.argv[1]; s = open(p, encoding="utf-8").read()
assert '<script src="app.js"></script>' in s and '<link rel="stylesheet" href="style.css">' in s
s = s.replace('<link rel="stylesheet" href="style.css">', '<link rel="stylesheet" href="style.css">\n<link rel="stylesheet" href="demo.css">')
s = s.replace('<script src="app.js"></script>', '<script src="vendor/qrcode.js"></script>\n<script src="demo.js"></script>\n<script src="app.js"></script>')
s = s.replace("<title>IGR Revenue Portal</title>", "<title>IGR Revenue Portal (browser demo)</title>")
open(p, "w", encoding="utf-8").write(s)
PY
touch "$out/.nojekyll"
echo "browser demo built in $out"
