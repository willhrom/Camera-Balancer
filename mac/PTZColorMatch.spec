# pyinstaller mac/PTZColorMatch.spec
import json
import os
import sys

root = os.path.dirname(SPECPATH)
mac = sys.platform == "darwin"
version = os.environ.get("APP_VERSION") or "0.0.0"             # 0.0.0: test build, never offers updates
os.makedirs(os.path.join(root, "build"), exist_ok=True)
info = os.path.join(root, "build", "build.json")
with open(info, "w") as f:
    json.dump({"version": version, "repo": os.environ.get("GITHUB_REPOSITORY"), "asset": os.environ.get("DMG")}, f)
a = Analysis([os.path.join(SPECPATH, "app.py")], pathex=[root],
             datas=[(os.path.join(root, "ptzcolor", f), "ptzcolor") for f in ("ui.html", "chart.html")] + [(info, "ptzcolor")],
             hiddenimports=["ptzcolor.simcam"] + (["AVFoundation"] if mac else []),
             excludes=["tkinter", "matplotlib", "PIL", "scipy", "pandas"])
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="PTZ Color Match", console=not mac, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="PTZ Color Match", upx=False)
if mac:
    BUNDLE(coll, name="PTZ Color Match.app", icon=os.path.join(SPECPATH, "icon.icns"),
           bundle_identifier="app.ptzcolormatch", version=version,
           info_plist={
               "LSMinimumSystemVersion": "14.0",
               "NSHighResolutionCapable": True,
               "NSRequiresAquaSystemAppearance": False,
               "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
               "NSLocalNetworkUsageDescription": "PTZ Color Match talks to your PTZ cameras over the local network.",
               "NSCameraUsageDescription": "PTZ Color Match can view your PTZ camera through an SDI or HDMI capture card."})
