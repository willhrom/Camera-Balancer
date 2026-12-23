"""Scene safety:  python -m tests.test_scene"""
import sys
import time

from ptzcolor import server

app = server.App()
app.owed = {}
app.connect({"demo": True, "chart": "new"})
sim, cam = app.sim, app.cam
sent = []
real = sim.command
sim.command = lambda c: (sent.append((sim.s["OSF"], c)), real(c))[1]
bad = 0


def check(name, ok):
    global bad
    bad += not ok
    print("ok  " if ok else "FAIL", name)


def start(**k):
    sent.clear()
    app.calibrate({"chart": "new", "mode": "full", "bars": False, "quad": app.detect({"chart": "new"})["quad"], **k})


def wait():
    while app.job["running"]:
        time.sleep(.1)


def scene(i):
    return sim.s if int(sim.s["OSF"]) == i else sim.scenes[i]


def writes():
    return [(s, c) for s, c in sent if not c.startswith("Q")]


real("XSF:2")                                                  # work in Scene2
other = [dict(scene(i)) for i in (0, 2, 3)]
start(mode="matrix")
wait()
check("finishes in Scene2", app.job["result"] and app.job["result"]["scene_name"] == "Scene2")
check("no scene command sent", not any(c.startswith("XSF") for _, c in writes()))
check("every write went to Scene2", {s for s, _ in writes()} == {"1"})
check("other scenes identical", other == [scene(i) for i in (0, 2, 3)])
start(mode="matrix", others=True)
wait()
r = app.job["result"]
check("optional check visits 3 scenes, finds no change", r and len(r["others"]["scenes"]) == 3 and not r["others"]["changed"])
check("back on Scene2, no warnings", sim.s["OSF"] == "1" and not r["warnings"])
check("only Scene2 written", {s for s, c in writes() if not c.startswith("XSF")} == {"1"} and other == [scene(i) for i in (0, 2, 3)])

# Someone switches scene mid run: at set times, and right as particular commands go out
for delay in (6, 14, 22, ("QSG:3A", 1), ("QSD:A7", 1), ("QSD:A7", 2), ("QSD:90", 2), ("OSD:A5:", 1), ("OSE:31:", 1), ("QSF", 60)):
    before = [dict(scene(i)) for i in range(4)]
    if isinstance(delay, tuple):
        left = [delay[1]]

        def tripwire(c, inner=sim.command):
            if c.startswith(delay[0]) and app.job["running"]:
                left[0] -= 1
                if left[0] == 0:
                    out = inner(c)
                    real("XSF:4")
                    return out
            return inner(c)
        plain, sim.command = sim.command, tripwire
        start()
        wait()
        sim.command = plain
    else:
        start()
        time.sleep(delay)
        real("XSF:4")
        wait()
    hit = [c for s, c in writes() if s == "3"]
    now = [scene(i) for i in range(4)]
    check(f"switch at {delay}: stops, {len(hit)} writes to Scene4, others intact",
          bool(app.job["error"]) and before[3] == now[3] and before[0] == now[0] and before[2] == now[2])
    if delay == 6:
        print("     ", app.job["error"])
    try:
        app.apply({"undo": "owed"})
        check("put back refused in the wrong scene", before[1] == scene(1))
    except server.CameraError:
        check("put back refused in the wrong scene", before[3] == scene(3))
    real("XSF:2")
    app.apply({"undo": "owed"})
    check("put back exact in Scene2", before[1] == scene(1) and not app.owed)
sys.exit(bad)
