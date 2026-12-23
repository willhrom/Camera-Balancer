"""Local web app. Listens on this computer only."""
import json
import re
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np

from . import color, video, videocard, vision
from .camera import CameraError, PanasonicCamera, SceneChanged
from .engine import Cancelled, Engine, restore_state
from .updater import Updater

HERE = Path(__file__).parent
SAVE = Path.home() / "PTZ Color Match"
CHARTS = ("new", "old", "screen", "boxes", "gray", "video")


class App:
    def __init__(self):
        self.cam = self.src = self.sim = None
        self.lock = threading.Lock()                           # one user of the camera at a time
        self.last = self.cells = None
        self.kinds = {}
        self.job = {"running": False, "f": 0, "text": "", "log": [], "error": None, "result": None}
        self.stop = threading.Event()
        self.updater, self.updating = Updater(), False
        self.scene, self.scene_at = None, 0
        try:                                                   # settings still owed to a camera, by address
            self.owed = json.loads((SAVE / "unfinished.dat").read_text())
        except (OSError, ValueError):
            self.owed = {}

    def key(self):
        return None if not self.cam else "demo" if self.sim else self.cam.host

    def owe(self, item):
        self.owed.pop(self.key(), None)
        if item:
            self.owed[self.key()] = item
        try:
            SAVE.mkdir(exist_ok=True)
            (SAVE / "unfinished.dat").write_text(json.dumps({k: v for k, v in self.owed.items() if k != "demo"}))
        except OSError:
            pass

    def scenes(self):
        """Active scene for the page, asked at most every 1.5 s and never during a calibration."""
        if self.cam and not self.job["running"] and time.monotonic() - self.scene_at > 1.5 and self.lock.acquire(blocking=False):
            try:
                self.scene_at = time.monotonic()
                self.scene = self.cam.scene()
            except CameraError:
                pass
            finally:
                self.lock.release()
        o = self.owed.get(self.key()) if self.cam else None
        return {"code": self.scene, "name": self.cam.scene_name(self.scene) if self.cam and self.scene is not None else None,
                "owed": o and o["name"]}

    def update(self, d):
        if d.get("action") == "check":
            self.updater.check()
        elif d.get("action") == "install":
            if self.job["running"]:
                raise CameraError("Let the calibration finish, or stop it, before updating.")
            if not self.updating:
                self.updating = True
                threading.Thread(target=self._update, daemon=True).start()
        return self.updater.state

    def _update(self):
        try:
            if self.updater.install() and self.updater.quit:
                time.sleep(1.2)                                # let the page show that it is restarting
                self.updater.quit()
        finally:
            if self.updater.state["status"] != "restarting":
                self.updating = False

    def idle(self):
        if self.updating:
            raise CameraError("The app is updating.")
        if self.job["running"]:
            raise CameraError("A calibration is running. Stop it first.")
        if not self.cam:
            raise CameraError("Connect to a camera first.")

    def close(self):
        if self.src:
            self.src.close()
        if self.sim:
            self.sim.stop()
        self.cam = self.src = self.sim = self.last = None

    def connect(self, d):
        if self.job["running"]:
            raise CameraError("A calibration is running. Stop it first.")
        with self.lock:
            self.close()
            self.job["result"] = self.job["error"] = None
            try:
                if d.get("demo"):
                    from .simcam import SimCamera
                    chart = d.get("chart")
                    self.sim = SimCamera(chart=chart if chart in ("old", "screen", "boxes", "video") else "new")
                    cam = PanasonicCamera("127.0.0.1", self.sim.serve())
                    kind = "jpeg"
                else:
                    if not d.get("host", "").strip():
                        raise CameraError("Enter the camera's IP address.")
                    cam = PanasonicCamera(d["host"], user=d.get("user", ""), password=d.get("password", ""))
                    kind = d.get("source")
                cam.connect()
                if not cam.awake():
                    raise CameraError("The camera is in standby. Switch it on, then connect again.")
                self.src = video.open_source(kind, cam, d.get("option", ""))
                self.last = self.src.raw()
                self.cam = cam
                self.scene_at, self.scene = 0, None
                self.owed.pop("demo", None)
            except CameraError:
                self.close()
                raise
        return {"model": cam.model, "host": cam.host, "source": self.src.name, "demo": bool(self.sim)}

    def frame(self):
        if self.src and not self.job["running"] and self.lock.acquire(blocking=False):
            try:
                if self.src:
                    self.last = self.src.raw()
            finally:
                self.lock.release()
        f = self.last
        if f is None:
            return None
        if f.shape[1] > 1280:
            f = cv2.resize(f, (1280, round(f.shape[0] * 1280 / f.shape[1])), interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()

    def detect(self, d):
        self.idle()
        chart = d.get("chart")
        with self.lock:
            f = self.last = self.src.raw()
        h, w = f.shape[:2]
        if chart == "gray":
            a, b = .06 * h / w, .06
            return {"found": False, "quad": [[.5 - a, .5 - b], [.5 + a, .5 - b], [.5 + a, .5 + b], [.5 - a, .5 + b]]}
        if chart == "video":
            if d.get("quad"):
                q = np.array(d["quad"], float) * [w, h]
                cells = videocard.fit(f, q)
            else:
                q, cells = videocard.find(f) or (None, None)
            if q is None:
                a, b = .3 * h / w * 1.4, .3
                q = np.array([[.5 - a, .5 - b], [.5 + a, .5 - b], [.5 + a, .5 + b], [.5 - a, .5 + b]]) * [w, h]
            self.cells = cells
            return {"found": cells is not None, "quad": (q / [w, h]).tolist(),
                    "cells": None if cells is None else (cells / [w, h]).tolist()}
        q = vision.find_screen_chart(f) if chart in ("screen", "boxes") else vision.find_card(f, color.reference(chart))
        if q is None:
            a, b = .3 * h / w, .2
            return {"found": False, "quad": [[.5 - a, .5 - b], [.5 + a, .5 - b], [.5 + a, .5 + b], [.5 - a, .5 + b]]}
        return {"found": True, "quad": (q / [w, h]).tolist()}

    def scope(self, d):
        """What a vectorscope would show for each patch in the newest frame."""
        f, chart, src = self.last, d.get("chart"), self.src
        q = np.array(d.get("quad"), float)
        if f is None or src is None or chart not in CHARTS or chart == "gray" or q.shape != (4, 2):
            return {"points": None}
        if chart == "video":
            if self.cells is None:
                return {"points": None}
            code = src.correct(vision.sample(f, self.cells)[0])
            return {"points": (code @ color.YCC.T).round(4).tolist(), "targets": [],
                    "level": round(float(code[18] @ color.LUMA * 100)), "ok": True}
        q = (q * [f.shape[1], f.shape[0]]).astype(np.float32)
        q, score = vision.orient(f, q, color.reference(chart))
        code = src.correct(vision.sample(f, q)[0])
        k = 19 if chart == "boxes" else 18
        return {"points": (code @ color.YCC.T).round(4).tolist(), "targets": color.scope_targets(chart).round(4).tolist(),
                "level": round(float(code[k] @ color.LUMA * 100)), "ok": bool(score > .6)}

    def calibrate(self, d):
        self.idle()
        if self.key() in self.owed:
            raise CameraError(f"{self.owed[self.key()]['name']} still holds settings from an interrupted calibration. "
                              "Select that scene and put its old settings back first.")
        chart, mode = d.get("chart"), d.get("mode")
        if chart not in CHARTS or mode not in ("wb", "matrix", "full"):
            raise CameraError("Unknown chart or mode.")
        q = np.array(d.get("quad"), float)
        if q.shape != (4, 2) or not np.isfinite(q).all():
            raise CameraError("Find the chart first.")
        with self.lock:
            f = self.last = self.src.raw()
        q = (q * [f.shape[1], f.shape[0]]).astype(np.float32)
        aim = "natural"
        if chart == "video":
            q = videocard.fit(f, q)
            if q is None:
                raise CameraError("The chips could not be recognized. Drag the corners to the outer corners of the "
                                  "whole block of chips, and check that the card is evenly lit and in focus.")
            aim = d.get("aim")
            if aim not in ("natural", "half", "boxes"):
                if aim not in self.profiles():
                    raise CameraError("Pick what to aim for.")
                aim = np.array(json.loads((SAVE / aim).read_text())["after"]["codes"])
        elif chart != "gray":
            q, score = vision.orient(f, q, color.reference(chart))
            if score < .6:
                raise CameraError("The patches inside the outline do not look like this chart. "
                                  "Drag the corners to the outer corners of the patch area, or pick the right chart.")
        self.stop.clear()
        self.job = {"running": True, "f": 0, "text": "Starting", "log": [], "error": None, "result": None}
        threading.Thread(target=self._work, args=(chart, mode, q, bool(d.get("bars")), aim, bool(d.get("others"))), daemon=True).start()
        return {}

    def _work(self, chart, mode, quad, bars, aim, others):
        job = self.job

        def progress(f, t):
            job["f"], job["text"] = round(f, 3), t

        def seen(f):
            self.last = f
        with self.lock:
            e = Engine(self.cam, self.src, chart, quad, log=job["log"].append, progress=progress,
                       cancelled=self.stop.is_set, on_frame=seen, aim=aim)
            try:
                res = e.run(mode, bars, others)
                res["when"] = time.strftime("%Y-%m-%d %H.%M")
                if not self.sim:
                    res["profile"] = self.save(res)
                job["result"] = res
            except Exception as err:
                if not isinstance(err, (CameraError, Cancelled)):
                    traceback.print_exc()
                msg = "Stopped." if isinstance(err, Cancelled) else str(err) if isinstance(err, CameraError) \
                    else f"Unexpected problem: {err}"
                if getattr(e, "original", None):
                    name = self.cam.scene_name(e.scene)
                    owed = {"state": e.original, "scene": e.scene, "name": name}
                    progress(job["f"], "Putting your settings back")
                    try:
                        bad = restore_state(self.cam, e.original)
                        if bad:
                            self.owe(owed)
                        msg += (" Some settings could not be put back: " + " ".join(bad)) if bad else \
                            f" The original settings are back in {name}."
                    except SceneChanged as moved:
                        self.owe(owed)
                        if not isinstance(err, SceneChanged):
                            msg += f" {moved}"
                        msg += f" {name} is part way through. Select {name} again, then press Put old settings back."
                        msg += self.stray()
                job["error"] = msg
            finally:
                self.cam.scene_lock = None
                job["running"] = False

    def stray(self):
        """Could the very last write have hit the newly selected scene? Look."""
        try:
            label, read, value = self.cam.last_write
            if read() == value:
                return f" Also check {label} in the new scene: the switch came at the same moment as that change."
        except (TypeError, CameraError):
            pass
        return ""

    def save(self, res):
        SAVE.mkdir(exist_ok=True)
        name = re.sub(r"[^\w.\- ]", "_", f"{res['model']} {res['host']} {res['when']}") + ".json"
        (SAVE / name).write_text(json.dumps(res, indent=1))
        return name

    def profiles(self):
        return sorted((p.name for p in SAVE.glob("*.json")), key=lambda n: n[-21:], reverse=True) if SAVE.exists() else []

    def matches(self):
        """Saved ColorChecker Video results another camera can be matched to."""
        out = []
        for n in self.profiles():
            if n not in self.kinds:
                try:
                    self.kinds[n] = json.loads((SAVE / n).read_text()).get("chart")
                except (OSError, ValueError):
                    self.kinds[n] = None
            if self.kinds[n] == "video":
                out.append(n)
        return out

    def apply(self, d):
        self.idle()
        scene = None
        if d.get("undo") == "owed":
            o = self.owed.get(self.key())
            if not o:
                raise CameraError("Nothing is waiting to be put back.")
            st, scene = o["state"], o["scene"]
        elif d.get("undo"):
            if not self.job["result"]:
                raise CameraError("Nothing to undo.")
            st = self.job["result"]["original" if d["undo"] == "before" else "final"]
            scene = self.job["result"].get("scene")
        else:
            if d.get("name") not in self.profiles():
                raise CameraError("That saved calibration is gone.")
            r = json.loads((SAVE / d["name"]).read_text())
            if r["model"] != self.cam.model:
                raise CameraError(f"That calibration is for a {r['model']}, but this is a {self.cam.model}.")
            st = r["final"]
        with self.lock:
            now = self.cam.scene()
            if scene is not None and now != scene:
                raise CameraError(f"Those settings belong to {self.cam.scene_name(scene)}, but the camera is on "
                                  f"{self.cam.scene_name(now)}. Select {self.cam.scene_name(scene)} first.")
            self.cam.scene_lock = now
            try:
                errs = restore_state(self.cam, st)
            finally:
                self.cam.scene_lock = None
        if errs:
            raise CameraError(" ".join(errs))
        if d.get("undo") == "owed":
            self.owe(None)
        return {"scene": self.cam.scene_name(now)}


def make_handler(app, port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def send(self, body, kind="application/json", code=200, extra=()):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            p = self.path.split("?")[0]
            if self.headers.get("Host") not in hosts:
                return self.send({"error": "Forbidden"}, code=403)
            try:
                if p == "/":
                    self.send((HERE / "ui.html").read_bytes(), "text/html; charset=utf-8")
                elif p == "/chart":
                    self.send((HERE / "chart.html").read_bytes(), "text/html; charset=utf-8")
                elif p == "/chart.png":
                    png = cv2.imencode(".png", vision.draw_screen_chart("boxes" if "boxes" in self.path else "screen"))[1].tobytes()
                    self.send(png, "image/png",
                              extra=[("Content-Disposition", 'attachment; filename="color-chart-75.png"' if "boxes" in self.path else 'attachment; filename="color-chart.png"')] if "save" in self.path else [])
                elif p == "/frame.jpg":
                    f = app.frame()
                    self.send(f, "image/jpeg") if f else self.send({"error": "No picture"}, code=404)
                elif p == "/api/update":
                    self.send(app.updater.state)
                elif p == "/api/scene":
                    self.send(app.scenes())
                elif p == "/api/status":
                    self.send({"job": app.job, "profiles": app.profiles(), "matches": app.matches(), "connected": bool(app.cam)})
                else:
                    self.send({"error": "Not found"}, code=404)
            except CameraError as e:
                self.send({"error": str(e)}, code=503)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_POST(self):
            # The custom header means other web sites open in this browser cannot send commands.
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.headers.get("Host") not in hosts or self.headers.get("X-PTZ") != "1":
                return self.send({"error": "Forbidden"}, code=403)
            try:
                d = json.loads(body or b"{}")
                fn = {"/api/connect": app.connect, "/api/detect": app.detect, "/api/calibrate": app.calibrate,
                      "/api/apply": app.apply, "/api/scope": app.scope, "/api/update": app.update, "/api/stop": lambda d: app.stop.set() or {}}.get(self.path)
                self.send(fn(d)) if fn else self.send({"error": "Not found"}, code=404)
            except CameraError as e:
                self.send({"error": str(e)}, code=400)
            except Exception as e:
                traceback.print_exc()
                self.send({"error": f"Unexpected problem: {e}"}, code=500)

        def log_message(self, *a):
            pass
    return Handler


def start(port=8765):
    """Start serving. Returns (app, http server, url)."""
    app = App()
    for p in range(port, port + 20):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", p), None)
            break
        except OSError:
            continue
    else:
        raise SystemExit("No free port found.")
    srv.RequestHandlerClass = make_handler(app, p)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return app, srv, f"http://127.0.0.1:{p}"


def finish(app):
    """Stop a running calibration and wait until the camera has its old settings back."""
    app.stop.set()
    t = time.monotonic()
    while app.job["running"] and time.monotonic() - t < 60:
        time.sleep(.1)


def main(open_browser=True):
    app, _, url = start()
    print(f"PTZ Color Match is running at {url}\nLeave this window open. Close it, or press Ctrl+C, to quit.", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        finish(app)
