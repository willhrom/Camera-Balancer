"""Updater logic, with small stand-ins for the Mac tools:  python -m tests.test_update"""
import hashlib
import json
import os
import plistlib
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ptzcolor.updater import BUNDLE_ID, Updater, parse

bad = 0


def check(name, ok):
    global bad
    bad += not ok
    print("ok  " if ok else "FAIL", name)


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


root = Path(tempfile.mkdtemp())
feed, shim = root / "feed", root / "shim"
feed.mkdir()
shim.mkdir()
TOOLS = {
    "hdiutil": """import sys, tarfile
a = sys.argv
if a[1] == "attach":
    tarfile.open(a[2]).extractall(a[a.index("-mountpoint") + 1], filter="data")
""",
    "ditto": "import sys, shutil\nshutil.copytree(sys.argv[1], sys.argv[2])\n",
    "codesign": "",
    "open": f"import sys\nopen({str(root / 'opened')!r}, 'a').write(sys.argv[1] + chr(10))\n"}
for tool, body in TOOLS.items():
    (shim / tool).write_text(f"#!{sys.executable}\n{body}")
    (shim / tool).chmod(0o755)
os.environ["PATH"] = f"{shim}:{os.environ['PATH']}"
srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(feed)))
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"


def bundle(path, version, ident=BUNDLE_ID):
    (path / "Contents").mkdir(parents=True)
    (path / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": ident, "CFBundleShortVersionString": version}))
    return path


def publish(tag="v1.1.0", inside="1.1.0", ident=BUNDLE_ID, digest=None, url=None, asset="A.dmg"):
    d = Path(tempfile.mkdtemp(dir=root))
    with tarfile.open(feed / "A.dmg", "w") as t:
        t.add(bundle(d / "PTZ Color Match.app", inside, ident), "PTZ Color Match.app")
    data = (feed / "A.dmg").read_bytes()
    (feed / "latest.json").write_text(json.dumps({"tag_name": tag, "assets": [{
        "name": asset, "size": len(data), "digest": digest or "sha256:" + hashlib.sha256(data).hexdigest(),
        "browser_download_url": url or base + "/A.dmg"}]}))


def fresh(version="1.0.0"):
    app = bundle(Path(tempfile.mkdtemp(dir=root)) / "PTZ Color Match.app", version)
    u = Updater({"version": version, "repo": "me/x", "asset": "A.dmg"}, base + "/latest.json", base + "/", app)
    u.check()
    return u, app


def ver(app):
    try:
        return plistlib.loads((app / "Contents/Info.plist").read_bytes())["CFBundleShortVersionString"]
    except OSError:
        return None


check("1.10.0 is newer than 1.9.0", parse("v1.10.0") > parse("1.9.0"))
for tag in ("v1.0.0", "v0.9.0", "nightly"):
    publish(tag)
    check(f"{tag} is not offered to 1.0.0", fresh()[0].state["status"] == "current")
publish(asset="Other.dmg")
check("release without this Mac's download is not offered", fresh()[0].state["status"] == "current")
check("test and source builds never offer updates",
      not Updater({"version": "0.0.0", "repo": "a/b", "asset": "x"}).state["enabled"] and not Updater({}).state["enabled"])
for name, kw in (("wrong checksum", dict(digest="sha256:" + "0" * 64)), ("missing checksum", dict(digest="none")),
                 ("download from elsewhere", dict(url="http://example.com/A.dmg")), ("different app inside", dict(ident="other")),
                 ("different version inside", dict(inside="1.0.5"))):
    publish(**kw)
    u, app = fresh()
    check(f"refused: {name}", not u.install() and bool(u.state["error"]) and ver(app) == "1.0.0" and len(os.listdir(app.parent)) == 1)
publish()
u, app = fresh()
code = f"""import sys; sys.path.insert(0, {os.getcwd()!r})
from pathlib import Path
from ptzcolor.updater import Updater
u = Updater({{"version": "1.0.0", "repo": "me/x", "asset": "A.dmg"}}, {base!r} + "/latest.json", {base!r} + "/", Path({str(app)!r}))
u.check(); assert u.install(), u.state"""
subprocess.run([sys.executable, "-c", code], check=True)
for _ in range(50):
    if ver(app) == "1.1.0":
        break
    time.sleep(.1)
time.sleep(.6)
check("good update is swapped in after quitting, nothing left behind", ver(app) == "1.1.0" and len(os.listdir(app.parent)) == 1)
check("the new version is opened", (root / "opened").read_text().strip() == str(app))
sys.exit(bad)
