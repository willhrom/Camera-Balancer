"""Checks this project's GitHub releases and, in the packaged Mac app, installs a newer one.

Nothing is installed without a click. A download is used only if it comes from this project's own
releases, matches the SHA-256 GitHub publishes for it, and contains this app in the promised version.
"""
import hashlib
import json
import os
import plistlib
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

BUNDLE_ID = "app.ptzcolormatch"
LIMIT = 600 * 1024 * 1024

HELPER = r"""#!/bin/sh
# Runs after the app has quit: swap in the new version, or put the old one back.
pid="${1:?}"; app="${2:?}"; new="${3:?}"; page="${4:?}"; tmp="${5:?}"; reopen="${6:?}"
old="$(dirname "$app")/.ptz-color-match-old-$$.app"
i=0
while kill -0 "$pid" 2>/dev/null; do
  i=$((i+1))
  if [ $i -gt 300 ]; then rm -rf "${new:?}" "${tmp:?}"; exit 1; fi
  sleep 0.2
done
if mv "$app" "$old" && mv "$new" "$app"; then
  rm -rf "${old:?}"
else
  [ -d "$app" ] || mv "$old" "$app"
  rm -rf "${new:?}"
  [ "$reopen" = 1 ] && open "$page"
fi
rm -rf "${tmp:?}"
[ "$reopen" = 1 ] && open "$app"
exit 0
"""


class UpdateError(Exception):
    pass


def parse(v):
    m = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", v or "")
    return tuple(int(x or 0) for x in m.groups()) if m else None


def build_info():
    """Written into the app by the build. Missing when running from source."""
    try:
        return json.loads((Path(__file__).parent / "build.json").read_text())
    except (OSError, ValueError):
        return {}


def _run(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise UpdateError(f"{Path(cmd[0]).name} failed: {(r.stderr or r.stdout).strip()[-200:]}")
    return r.stdout


class Updater:
    def __init__(self, info=None, api=None, prefix=None, app=None):
        info = build_info() if info is None else info
        self.version, self.repo, self.asset = info.get("version"), info.get("repo"), info.get("asset")
        self.api = api or f"https://api.github.com/repos/{self.repo}/releases/latest"
        self.prefix = prefix or f"https://github.com/{self.repo}/releases/download/"
        self.app = app or self._bundle()
        self.quit = None                                       # set by the window: closes the app
        self.busy = threading.Lock()
        self.release = None
        real = bool(parse(self.version) and parse(self.version) > (0, 0, 0) and self.repo and self.asset)
        self.state = {"version": self.version if real else None, "enabled": real, "status": "idle",
                      "latest": None, "page": None, "progress": 0, "error": None}

    @staticmethod
    def _bundle():
        if not getattr(sys, "frozen", False):
            return None
        p = Path(sys.executable).resolve()
        return p.parents[2] if len(p.parents) > 2 and p.parents[2].suffix == ".app" else None

    def _open(self, url):
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            ctx = ssl.create_default_context()
        kind = "application/vnd.github+json" if url == self.api else "*/*"
        req = urllib.request.Request(url, headers={"User-Agent": "PTZ-Color-Match", "Accept": kind})
        return urllib.request.urlopen(req, timeout=20, context=ctx)

    # ---- look
    def check(self):
        s = self.state
        if not s["enabled"] or not self.busy.acquire(blocking=False):
            return
        try:
            s.update(status="checking", error=None)
            try:
                with self._open(self.api) as r:
                    rel = json.loads(r.read(4_000_000))
            except urllib.error.HTTPError as e:
                if e.code == 404:                              # nothing released yet, or a private repository
                    s["status"] = "current"
                    return
                raise UpdateError("GitHub did not answer the update check. Try again later.")
            except (OSError, ValueError):
                raise UpdateError("Could not reach GitHub to check for updates.")
            new = parse(rel.get("tag_name"))
            hit = next((a for a in rel.get("assets", []) if a.get("name") == self.asset), None)
            if not new or not hit or new <= parse(self.version):
                s["status"] = "current"
                return
            self.release = hit
            s.update(status="available", latest=rel["tag_name"].lstrip("v"),
                     page=f"https://github.com/{self.repo}/releases/tag/{rel['tag_name']}")
        except UpdateError as e:
            s.update(status="error", error=str(e))
        finally:
            self.busy.release()

    def watch(self):
        """Check at start and once a day while the app stays open. Failures stay quiet."""
        def loop():
            while True:
                self.check()
                if self.state["status"] == "error":
                    self.state.update(status="idle", error=None)
                time.sleep(24 * 3600)
        if self.state["enabled"]:
            threading.Thread(target=loop, daemon=True).start()

    # ---- install
    def install(self, reopen=True):
        """Download, verify, stage, and hand over to the helper. Returns True when the app should now quit."""
        s = self.state
        if s["status"] != "available" or not self.busy.acquire(blocking=False):
            return False
        tmp = new = mount = None
        try:
            app = self.app
            if not app:
                raise UpdateError("This copy cannot update itself. Download the new version from the release page.")
            if "/AppTranslocation/" in str(app) or str(app).startswith("/Volumes/"):
                raise UpdateError("Move PTZ Color Match to your Applications folder first, open it from there, then update.")
            a = self.release
            want = re.fullmatch(r"sha256:([0-9a-f]{64})", a.get("digest") or "")
            url = a.get("browser_download_url", "")
            if not want or not url.startswith(self.prefix):
                raise UpdateError("This release cannot be verified. Download it from the release page instead.")
            tmp = Path(tempfile.mkdtemp(prefix="ptz-update-"))
            dmg = tmp / "update.dmg"
            s.update(status="downloading", progress=0, error=None)
            sha, n, size = hashlib.sha256(), 0, max(int(a.get("size") or 0), 1)
            try:
                with self._open(url) as r, open(dmg, "wb") as f:
                    while chunk := r.read(1 << 18):
                        n += len(chunk)
                        if n > LIMIT:
                            raise UpdateError("The download is larger than expected.")
                        sha.update(chunk)
                        f.write(chunk)
                        s["progress"] = round(min(1, n / size), 3)
            except OSError:
                raise UpdateError("The download was interrupted. Check the internet connection and try again.")
            if sha.hexdigest() != want.group(1):
                raise UpdateError("The download does not match what GitHub published, so it was thrown away.")
            s["status"] = "installing"
            mount = tmp / "disk"
            mount.mkdir()
            _run("hdiutil", "attach", str(dmg), "-nobrowse", "-readonly", "-noverify", "-mountpoint", str(mount))
            src = next(mount.glob("*.app"), None)
            if not src:
                raise UpdateError("The download does not contain the app.")
            info = plistlib.loads((src / "Contents/Info.plist").read_bytes())
            if info.get("CFBundleIdentifier") != BUNDLE_ID or parse(info.get("CFBundleShortVersionString")) != parse(s["latest"]):
                raise UpdateError("The download is not the promised version of this app.")
            new = app.parent / ".ptz-color-match-new.app"
            shutil.rmtree(new, ignore_errors=True)
            try:
                _run("ditto", str(src), str(new))
            except UpdateError:
                raise UpdateError(f"No permission to change {app.parent}. Download the new version from the release page.")
            _run("codesign", "--verify", "--deep", "--strict", str(new))
            helper = tmp / "swap.sh"
            helper.write_text(HELPER)
            _run("hdiutil", "detach", str(mount), "-force")
            mount = None
            subprocess.Popen(["/bin/sh", str(helper), str(os.getpid()), str(app), str(new), s["page"], str(tmp),
                              "1" if reopen else "0"], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            s["status"] = "restarting"
            return True
        except Exception as e:
            if mount:
                subprocess.run(["hdiutil", "detach", str(mount), "-force"], capture_output=True)
            if new:
                shutil.rmtree(new, ignore_errors=True)
            if tmp and not (mount and os.path.ismount(mount)):
                shutil.rmtree(tmp, ignore_errors=True)
            s.update(status="available", error=str(e) if isinstance(e, UpdateError) else f"The update failed: {e}")
            return False
        finally:
            self.busy.release()
