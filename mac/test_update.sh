#!/bin/bash
# Proves a built app can update itself: runs a copy marked 0.0.1 and offers it the real build as 99.0.0.
# Runs on GitHub's build machine only. Its temporary folder disappears with the machine.
set -euo pipefail
work="$(mktemp -d)"; name="PTZ Color Match.app"
stamp() {
  /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $2" "$1/Contents/Info.plist"
  codesign --force --deep --sign - "$1"
}
mkdir -p "$work/apps" "$work/dmg" "$work/feed"
ditto "dist/$name" "$work/apps/$name"
info="$(find "$work/apps/$name/Contents" -name build.json -type f | head -1)"
test -n "$info"
printf '{"version": "0.0.1", "repo": "test/test", "asset": "%s"}' "$DMG" > "$info"
stamp "$work/apps/$name" 0.0.1
ditto "dist/$name" "$work/dmg/$name"
stamp "$work/dmg/$name" 99.0.0
hdiutil create -volname "Update test" -srcfolder "$work/dmg" -ov -format UDZO "$work/feed/$DMG"
python3 - "$work/feed" "$DMG" <<'P'
import hashlib, json, os, sys
d, n = sys.argv[1:]
data = open(os.path.join(d, n), "rb").read()
json.dump({"tag_name": "v99.0.0", "assets": [{
    "name": n, "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
    "browser_download_url": "http://127.0.0.1:8799/" + n}]}, open(os.path.join(d, "latest.json"), "w"))
P
python3 -m http.server 8799 --bind 127.0.0.1 --directory "$work/feed" >/dev/null 2>&1 &
srv=$!; trap 'kill $srv' EXIT
sleep 2
"$work/apps/$name/Contents/MacOS/PTZ Color Match" --update-test http://127.0.0.1:8799
v=""
for i in $(seq 60); do
  v="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$work/apps/$name/Contents/Info.plist" 2>/dev/null || true)"
  [ "$v" = 99.0.0 ] && break
  sleep 1
done
[ "$v" = 99.0.0 ] || { echo "Update did not install (still $v)"; ls -la "$work/apps"; exit 1; }
sleep 3
[ "$(ls -A "$work/apps" | wc -l | tr -d ' ')" = 1 ] || { echo "Left files behind"; ls -la "$work/apps"; exit 1; }
"$work/apps/$name/Contents/MacOS/PTZ Color Match" --self-test
echo "update test ok"
