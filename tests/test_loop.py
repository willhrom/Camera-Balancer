"""Runs full calibrations against the simulated camera:  python -m tests.test_loop"""
import sys
import time

import numpy as np

from ptzcolor import color, video, videocard, vision
from ptzcolor.camera import PanasonicCamera
from ptzcolor.engine import Engine, restore_state
from ptzcolor.simcam import SimCamera

CASES = [("Video card, keep saturation", dict(chart="video"), "video", "full"),
         ("Video card, 75% boxes", dict(chart="video"), "video", "full"),
         ("Video card, other proportions, tungsten", dict(chart="video-alt", kelvin=2900), "video", "matrix"),
         ("Video card, HE40 matched to the first camera", dict(model="AW-HE40", chart="video", seed=4), "video", "full"),
         ("UE150, card, full", dict(), "new", "full"),
         ("UE150, card, wrong JPEG matrix", dict(wrong709=True), "new", "matrix"),
         ("UE150, tungsten", dict(kelvin=2900, tint=1.05), "new", "matrix"),
         ("UE150, daylight, WB only", dict(kelvin=7500), "new", "wb"),
         ("UE150, screen chart", dict(chart="screen", kelvin=7200, tint=1.0), "screen", "matrix"),
         ("UE150, 75% boxes", dict(chart="boxes", kelvin=7200, tint=1.0), "boxes", "full"),
         ("HE40, 75% boxes", dict(model="AW-HE40", chart="boxes", kelvin=7200), "boxes", "full"),
         ("HE40, card", dict(model="AW-HE40"), "new", "full")]
only = [a for a in sys.argv[1:] if a != "-v"]
CASES = [c for c in CASES if not only or any(o in c[0] for o in only)]
bad = 0
for name, kw, chart, mode in CASES:
    sim = SimCamera(**kw)
    cam = PanasonicCamera("127.0.0.1", sim.serve())
    cam.connect()
    start = dict(sim.s)
    src = video.JpegSource(cam)
    img = src.raw()
    if chart == "video":
        quad = (videocard.find(img) or (0, None))[1]
    else:
        quad = vision.find_screen_chart(img) if chart in ("screen", "boxes") else vision.find_card(img, color.reference(chart))
    if quad is None:
        print("FAIL", name, "chart not found")
        bad += 1
        continue
    t = time.time()
    aim = "boxes" if "boxes" in name else first if "matched" in name else "natural"
    e = Engine(cam, src, chart, quad, aim=aim, log=(lambda s: print("     ", s)) if "-v" in sys.argv else lambda s: None)
    r = e.run(mode)
    if chart == "boxes":
        print("      in boxes", r["before"]["inside"], "->", r["after"]["inside"], " miss", r["before"]["miss"], "->", r["after"]["miss"])
    if chart == "video":
        a, b = r["before"], r["after"]
        if name.endswith("keep saturation"):
            first = np.array(b["codes"])
        print("      hue", a["hue"], "->", b["hue"], "\n      reach", a["reach"], "->", b["reach"], "in boxes", b["inside"],
              "match", a["miss"], "->", b["miss"])
        a["avg"], b["avg"] = a["cost"], b["cost"]
    ok = (r["after"]["cost"] < r["before"]["cost"] and max(map(abs, r["after"]["cast"])) < 2)
    errs = restore_state(cam, r["original"])
    undone = sim.s == start
    ok = ok and undone and not errs
    bad += not ok
    print("ok  " if ok else "FAIL", f"{name}: color error {r['before']['avg']} -> {r['after']['avg']}, "
          f"cast R/B {r['before']['cast']} -> {r['after']['cast']} %, undo {'exact' if undone else 'WRONG'}, {time.time() - t:.0f} s",
          *r["warnings"], *errs)
    if not undone:
        print({k: (start[k], sim.s[k]) for k in start if start[k] != sim.s[k]})
    sim.stop()
sys.exit(bad)
