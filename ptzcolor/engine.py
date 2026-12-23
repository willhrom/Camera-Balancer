"""Closed loop calibration: change a setting, look at the chart, keep what measurably helps."""
import time

import numpy as np

from . import color, video, videocard, vision
from .camera import CameraError, SceneChanged


class Cancelled(Exception):
    pass


GRAY_USE = np.array([18, 19, 20, 21, 22])
GRAY_W = np.array([.5, 1, 1, 1, .5])


BOX = .025                                                     # half width of a vectorscope box


class Measurement:
    def __init__(self, code, clip, ref, card, boxes=None, scale=1.0):
        self.code, self.clip, self.card = code, clip, card
        if card:                                               # single grey card
            lin = np.maximum(code, 1e-4) ** 2.2
            self.cast = np.log(lin[0, [0, 2]] / lin[0, 1])
            self.res = self.cast * 10
            self.cost = float(np.sum(self.cast ** 2))
            self.de = np.array([np.hypot(*color.linear_to_lab(lin / lin[0, 1] * .4)[0, 1:])])
            self.avg = float(self.de[0])
            self.lin = lin
            return
        lin = color.linearize(code, ref)
        # Remove overall exposure so brightness is not mistaken for color.
        g = GRAY_USE[1:]
        lin = lin * (ref[g] @ color.LUMA).sum() / max((lin[g] @ color.LUMA).sum(), 1e-6)
        self.lin = lin
        bad = clip > .05
        w = GRAY_W * ~bad[GRAY_USE]
        ratio = np.log(np.maximum(lin, 1e-4) / np.maximum(ref, 1e-4))
        r = ratio[GRAY_USE]
        self.cast = (r[:, [0, 2]] - r[:, [1]]).T @ w / max(w.sum(), 1e-6)     # log(R/G), log(B/G)
        lab, lref = color.linear_to_lab(lin), color.linear_to_lab(ref)
        self.de = color.ciede2000(lref, lab)
        self.avg = float(self.de[~bad].mean()) if (~bad).any() else 99.0
        pw = np.ones(24)
        pw[[0, 1]] = 2.0                                       # skin tones matter most
        pw[bad] = 0
        d = (lab - lref) / (1 + 0.045 * np.hypot(lref[:, 1], lref[:, 2]))[:, None]
        self.res = np.concatenate([d[:, 1] * pw, d[:, 2] * pw, .25 * d[:, 0] * pw])
        self.cost = float(self.res @ self.res / (pw ** 2).sum())
        self.inside = None
        if boxes is not None:
            # Judge the picture the way a vectorscope does. Scale is 1 unless the iris is clearly
            # off, so that a wrong iris is not "fixed" with saturation.
            e = (code * scale - boxes) * 100
            pw = np.repeat([2.0, .5, 1.0, 1.0], 6)
            pw[bad] = 0
            c = e @ color.YCC.T
            self.res = np.concatenate([c[:, 0] * pw, c[:, 1] * pw, .15 * (e @ color.LUMA) * pw])
            self.cost = float(self.res @ self.res / (pw ** 2).sum())
            self.miss = float(np.hypot(*(code[:6] @ color.YCC.T - boxes[:6] @ color.YCC.T).T).mean() * 100)
            self.inside = int((np.abs((code[:6] - boxes[:6]) @ color.YCC.T) <= BOX).all(1).sum())


class Engine:
    def __init__(self, cam, source, chart, quad, log=print, progress=None, cancelled=lambda: False, on_frame=None, aim="natural"):
        self.cam, self.src, self.chart, self.quad = cam, source, chart, quad
        self.card = chart == "gray"
        self.ref = None if self.card else color.reference(chart)
        self.boxes = color.boxes_code() if chart == "boxes" else None
        self.log, self.progress = log, progress or (lambda f, t: None)
        self.cancelled, self.on_frame = cancelled, on_frame or (lambda f: None)
        self.settle, self.frames = 0.6, 3
        self.aim = videocard.Aim(aim) if chart == "video" else None
        self.scale = 1.0
        self.now = {}                                          # control key -> value on the camera
        self.warnings = []
        self.lin, self.cc = [], []

    # ---- looking
    def look(self, frames=None, settle=None):
        if self.cancelled():
            raise Cancelled()
        time.sleep(self.settle if settle is None else settle)
        self.cam.check_scene()
        for attempt in range(12):
            codes, clips = [], []
            for _ in range(frames or self.frames):
                f = self.src.raw()
                c, k = vision.sample(f, self.quad, *((1, 1) if self.card else (vision.COLS, vision.ROWS)))
                codes.append(c)
                clips.append(k)
            self.on_frame(f)
            code = self.src.correct(np.mean(codes, 0))
            steady = np.max(np.ptp(codes, 0)) < .06
            y = code @ color.LUMA
            seen = steady and (self.card or bool(np.all(np.diff(y[18:24]) < -0.004)))
            if seen:
                m = Measurement(code, np.max(clips, 0), self.ref, self.card, self.boxes, self.scale)
                return self.aim.judge(m) if self.aim else m
            if self.cancelled():
                raise Cancelled()
            if attempt == 2:
                self.log("The chart is blocked or moving. Waiting for a clear view.")
            time.sleep(.5)
        raise CameraError("Lost sight of the chart: its grey steps no longer read light to dark. "
                          "Check that nothing is in front of it, that it is in even light, and that the corners are placed right.")

    # ---- settings
    def set(self, values):
        for k, v in values.items():
            c = self.cam.controls[k]
            v = c.clamp(v)
            if self.now.get(k) != v:
                self.cam.write(c, v)
                self.now[k] = v

    def load(self, ctls):
        for c in ctls:
            v = self.cam.read(c)
            if v is not None:
                self.now[c.key] = v
        self.cam.check_scene()                                 # or these could be another scene's values

    def snapshot(self):
        return {"wb": self.cam.wb_mode(), "matrix": self.matrix, "values": dict(self.now)}

    def restore(self, s):
        restore_state(self.cam, s)
        self.now.update(s["values"])
        self.matrix = s["matrix"]

    # ---- the other scenes
    def survey(self, text):
        """Visit every other scene, read its color settings, and come back. Writes nothing."""
        cam, home, out = self.cam, self.scene, {}
        ctls = list(cam.controls.values())
        try:
            for code in range(len(cam.scene_names())):
                if code == home:
                    continue
                if self.cancelled():
                    raise Cancelled()
                self.progress(self.at, f"{text}: {cam.scene_name(code)}")
                cam.select_scene(code)
                time.sleep(.5)
                d = {"White balance mode": cam.wb_mode(), "Matrix type": cam.matrix_type()}
                d.update({c.label: cam.read(c) for c in ctls})
                out[cam.scene_name(code)] = d
        finally:
            cam.select_scene(home)
            time.sleep(2)
        return out

    # ---- stages
    def check_path(self):
        self.progress(.03, "Checking the video path with color bars")
        try:
            self.cam.bars(True)
        except CameraError:
            self.log("This camera did not accept the color bar command, so the video path was not checked.")
            return
        try:
            seg, t = None, time.monotonic()
            while seg is None and time.monotonic() - t < 5:
                time.sleep(.5)
                f = self.src.raw()
                self.on_frame(f)
                seg = video.find_bars(f)
            if seg is not None:
                time.sleep(.5)
                seg = video.find_bars(self.src.raw())
        finally:
            self.cam.bars(False)
            time.sleep(1.2)
        if seg is None:
            self.log("Could not read the color bars from the picture, so the video path was not checked.")
            return
        err, fix, scale, text = video.diagnose_bars(seg)
        if err > .06:
            self.warnings.append("Color bars do not read correctly through this video source, so matrix results may "
                                 "be off. An SDI or HDMI capture card is more trustworthy.")
            self.log(f"Color bars are off by {err * 100:.0f}% through this source.")
            return
        self.src.fix, self.src.scale = fix, scale
        self.log(f"Video path decodes color {text}" + (". Correcting for it." if fix is not None or scale[0] else "."))

    def find_settle(self):
        """Move R gain, time how long the picture takes to follow. Also proves we control what we see."""
        self.progress(.08, "Timing the camera's response")
        r = self.cam.controls["r"]
        self.settle = .25
        base = self.look(2).cast[0]
        v0 = self.now["r"]
        far = r.hi if v0 <= (r.lo + r.hi) / 2 else r.lo
        t0 = time.monotonic()
        self.set({"r": far})
        last, moved, stable, t_done = base, False, 0, None
        while time.monotonic() - t0 < 6:
            c = self.look(1, settle=.04).cast[0]
            if not moved and abs(c - base) > .02:
                moved = True
            if moved:
                if abs(c - last) < .006:
                    stable += 1
                    if stable == 1:
                        t_done = time.monotonic() - t0
                    if stable >= 3:
                        break
                else:
                    stable = 0
            last = c
        self.set({"r": v0})
        if not moved:
            self.settle = .6
            return False
        self.settle = min(4.0, max(.15, (t_done or 2) * 1.25 + .05))
        time.sleep(self.settle)
        self.log(f"The picture follows a change in about {t_done or 2:.1f} s.")
        return True

    def temperature(self):
        """One dimensional search: find where red and blue balance."""
        c = self.cam.controls.get("temp")
        if not c:
            return
        kelvin = c.query == "QSI:20"
        to_x = (lambda v: -1e6 / v) if kelvin else float
        to_v = (lambda x: -1e6 / x) if kelvin else float
        seen = {}

        def f(v):
            v = c.clamp(v)
            if v not in seen:
                self.set({"temp": v})
                m = self.look(2)
                seen[v] = m.cast[0] - m.cast[1]                # > 0 means too warm
                self.progress(.14 + .015 * len(seen), "Finding the color temperature")
            return seen[v]

        start = c.clamp(self.now.get("temp", c.lo))
        lo_x, hi_x = to_x(c.lo), to_x(c.hi)
        a = start
        fa = f(a)
        b = c.clamp(to_v(to_x(a) + (hi_x - lo_x) * (.12 if to_x(a) < (lo_x + hi_x) / 2 else -.12)))
        f(b)
        for _ in range(7):
            v1, v2 = sorted(seen, key=lambda v: abs(seen[v]))[:2]
            if abs(seen[v1]) < .012 or seen[v1] == seen[v2]:
                break
            pos = [v for v in seen if seen[v] > 0]
            neg = [v for v in seen if seen[v] <= 0]
            if pos and neg:                                    # bracketed: stay inside
                v1, v2 = min(pos, key=lambda v: seen[v]), max(neg, key=lambda v: seen[v])
            x1, x2 = to_x(v1), to_x(v2)
            x = x1 - seen[v1] * (x2 - x1) / (seen[v2] - seen[v1])
            v = c.clamp(to_v(min(hi_x, max(lo_x, x))))
            if v in seen:
                break
            f(v)
        best = min(seen, key=lambda v: abs(seen[v]))
        self.set({"temp": best})
        self.log(f"Color temperature: {c.show(best)}")

    def gains(self, start=.28, rounds=5, quiet=False):
        cr, cb = self.cam.controls["r"], self.cam.controls["b"]
        m = self.look()
        best = (np.abs(m.cast).max(), dict(r=self.now["r"], b=self.now["b"]), m)
        J = getattr(self, "J", None)
        if J is None:
            J = np.zeros((2, 2))
            for k, c in enumerate((cr, cb)):
                v0 = self.now[c.key]
                span = (c.hi - c.lo) * .15
                step = span if v0 + span <= c.hi else -span
                self.set({c.key: v0 + step})
                J[:, k] = (self.look().cast - m.cast) / (self.now[c.key] - v0)
                self.set({c.key: v0})
            if abs(np.linalg.det(J)) < 1e-12:
                raise CameraError("R and B gain do not change the picture in this white balance mode.")
            self.J = J
        for i in range(rounds):
            self.progress(start + .02 * i, "Balancing red and blue gain")
            d = -np.linalg.solve(J, m.cast)
            old = np.array([self.now["r"], self.now["b"]], float)
            self.set({"r": old[0] + d[0], "b": old[1] + d[1]})
            step = np.array([self.now["r"], self.now["b"]]) - old
            if not step.any():
                break
            m2 = self.look()
            err = m2.cast - (m.cast + J @ step)                # learn from the miss
            J = J + np.outer(err, step) / (step @ step)
            m = m2
            e = np.abs(m.cast).max()
            if e < best[0]:
                best = (e, dict(r=self.now["r"], b=self.now["b"]), m)
            if e < .003:
                break
        self.set(best[1])
        if not quiet:
            self.log(f"R gain {cr.show(self.now['r'])}, B gain {cb.show(self.now['b'])}")
            if best[0] > .03 and any(self.now[c.key] in (c.lo, c.hi) for c in (cr, cb)):
                self.warnings.append("A gain hit the end of its range before the picture was neutral. The light is "
                                     "probably too green or magenta for the camera to correct fully.")
        return best[2]

    def fit(self, ctls, m, lo, hi, text, rounds, reg):
        """Measured-response least squares over many controls at once."""
        half = np.array([(c.hi - c.lo) / 2 for c in ctls])
        zero = np.array([c.zero for c in ctls], float)
        x = np.array([self.now[c.key] for c in ctls], float)
        J = np.zeros((m.res.size, len(ctls)))
        for k, c in enumerate(ctls):
            self.progress(lo + (hi - lo) * .75 * k / len(ctls), text)
            s = .3 * half[k] if x[k] + .3 * half[k] <= c.hi else -.3 * half[k]
            self.set({c.key: x[k] + s})
            J[:, k] = (self.look().res - m.res) / ((self.now[c.key] - x[k]) / half[k])
            self.set({c.key: x[k]})
        self.look(1)                                           # let the last reset take effect
        lam, fails = reg, 0
        for i in range(rounds):
            self.progress(lo + (hi - lo) * (.75 + .25 * i / rounds), text)
            u = (x - zero) / half
            free = np.ones(len(ctls), bool)
            d = np.zeros(len(ctls))
            for _ in range(8):                                 # solve, pinning anything that hits a limit
                Jf = J[:, free]
                rhs = Jf.T @ (m.res + J[:, ~free] @ d[~free]) + lam * u[free]
                d[free] = -np.linalg.solve(Jf.T @ Jf + lam * np.eye(free.sum()) * 2, rhs)
                t = u + d
                bl = np.array([(c.lo - c.zero) / h for c, h in zip(ctls, half)])
                bh = np.array([(c.hi - c.zero) / h for c, h in zip(ctls, half)])
                over = free & ((t < bl) | (t > bh))
                if not over.any():
                    break
                d[over] = np.clip(t, bl, bh)[over] - u[over]
                free &= ~over
                if not free.any():
                    break
            self.set({c.key: v for c, v in zip(ctls, x + d * half)})
            nx = np.array([self.now[c.key] for c in ctls], float)
            step = (nx - x) / half
            if not step.any():
                break
            m2 = self.look()
            J = J + np.outer(m2.res - m.res - J @ step, step) / (step @ step)
            if m2.cost < m.cost:
                gain = (m.cost - m2.cost) / m.cost
                x, m = nx, m2
                if gain < .02:
                    break
            else:
                self.set({c.key: v for c, v in zip(ctls, x)})
                lam, fails = lam * 6, fails + 1
                if fails >= 3:
                    break
        return self.look()

    # ---- everything
    def run(self, mode="full", bars=True, others=False):
        cam = self.cam
        cam.scene_lock = self.scene = cam.scene()
        name = cam.scene_name(self.scene)
        if self.scene is None:
            self.log("This camera does not report scenes. Changes go to its current settings.")
        else:
            self.log(f"Working in {name} only.")
        surveyed = None
        if others and (self.scene is None or self.scene >= len(cam.scene_names())):
            self.warnings.append("This model's scene numbering is not known to the app, so the other scenes were not checked.")
        elif others:
            self.at = .01
            cam.discover_wb()
            cam.discover_matrix()
            surveyed = self.survey("Reading the other scenes")
        self.matrix = cam.matrix_type()
        original = {"wb": cam.wb_mode(), "matrix": self.matrix, "values": {}}
        cam.check_scene()
        self.original = original
        if not cam.awake():
            raise CameraError("The camera is in standby. Switch it on first.")
        if bars and not self.card:
            self.check_path()
        before = self.look(5)
        self.exposure(before)
        self.progress(.06, "Reading current settings")

        # White balance must be manual, or the camera would fight every change.
        ready = False
        for wb in ("9", "1", "2"):
            try:
                cam.set_wb_mode(wb)
            except CameraError:
                continue
            time.sleep(.3)
            cam.discover_wb()
            if "r" not in cam.controls or "b" not in cam.controls:
                continue
            if wb != "9":
                cam.controls.pop("temp", None)
            for k in ("temp", "r", "b"):
                self.now.pop(k, None)
            wbc = [cam.controls[k] for k in ("temp", "r", "b") if k in cam.controls]
            self.load(wbc)
            keep = {c.key: self.now[c.key] for c in wbc if c.key in self.now}
            original["manual_wb"] = wb
            original["values"].update(keep)
            time.sleep(.5)
            if self.find_settle():
                ready = True
                break
            for k in keep:
                original["values"].pop(k, None)
        if not ready:
            raise CameraError("The camera accepts commands but the picture does not react. Check that the picture shown "
                              "here comes from this camera, that it is not in Full Auto, and that no other controller is "
                              "holding its white balance.")
        self.wb = wb
        self.set({"r": cam.controls["r"].zero, "b": cam.controls["b"].zero})
        if "temp" in cam.controls:
            self.temperature()
        m = self.gains()
        if self.aim:
            self.aim.anchor(m)
        best = (m.cost, self.snapshot(), m)
        self.log(f"White balance done. {self.state(m)}")

        if mode != "wb" and not self.card:
            m = self.matrix_stage(mode, m, original)
            if m is not None and m.cost < best[0]:
                best = (m.cost, self.snapshot(), m)
            else:
                self.log("Matrix changes did not beat the camera's own color, so they were not kept.")
                self.restore(best[1])
        self.progress(.97, "Final check")
        after = self.look(5)
        final = self.snapshot()
        checked = None
        if surveyed is not None:
            self.at = .98
            now = self.survey("Checking the other scenes")
            diff = [f"{s}: {k}" for s in surveyed for k in surveyed[s] if surveyed[s][k] != now[s].get(k)]
            lost = [cam.controls[k].label for k, v in final["values"].items() if cam.read(cam.controls[k]) != v]
            checked = {"scenes": list(surveyed), "changed": diff}
            if diff:
                self.warnings.append("These settings in other scenes are different from before: " + ", ".join(diff) + ".")
            else:
                self.log(f"Checked {', '.join(surveyed)}: no color setting changed.")
            if lost:
                self.warnings.append(f"After coming back, {name} did not keep: " + ", ".join(lost) + ".")
        self.progress(1, "Done")
        rep = self.report(before, after, original, final)
        rep.update(scene=self.scene, scene_name=name, others=checked)
        return rep

    def matrix_stage(self, mode, m, original):
        cam = self.cam
        if self.matrix is None:
            self.log("This camera has no adjustable matrix over the network. White balance only.")
            return None
        # Matrix values can only be read reliably and written in USER.
        try:
            cam.set_matrix_type("3")
        except CameraError:
            self.log("This camera does not offer a USER matrix. White balance only.")
            return None
        self.matrix = "3"
        self.lin, self.cc = cam.discover_matrix()
        if not self.lin and not self.cc:
            self.log("No matrix settings answered. White balance only.")
            return None
        if (self.boxes is not None or self.aim) and "sat" in cam.controls:
            self.lin = self.lin + [cam.controls["sat"]]        # reaching the boxes needs overall saturation too
        self.load(self.lin + self.cc)
        for c in self.lin + self.cc:
            original["values"][c.key] = self.now[c.key]
        had = {c.key: self.now[c.key] for c in self.lin + self.cc}
        m1 = self.look()
        zero = {c.key: c.zero for c in self.lin + self.cc}
        self.set(zero)
        m2 = self.look()
        if m1.cost < m2.cost:
            self.set(had)
            self.look(1)
            m2 = m1
        m = m2
        if self.lin:
            m = self.fit(self.lin, m, .40, .55, "Tuning the linear matrix", 5, .3)
            self.log(f"Linear matrix tuned. {self.state(m)}")
            m = self.gains(.55, 3, quiet=True)
        if self.cc and (mode == "full" or not self.lin):
            m = self.fit(self.cc, m, .58, .92, "Tuning color correction, one hue at a time", 5, 3.0)
            self.log(f"Color correction tuned. {self.state(m)}")
            m = self.gains(.93, 3, quiet=True)
        return m

    def state(self, m):
        if self.aim:
            return f"Average hue error {np.abs(m.hue[:6]).mean():.1f} degrees"
        return f"Average color error {m.avg:.1f}"

    def exposure(self, m):
        w = float((m.code[0 if self.card else 18] @ color.LUMA) * 100)
        if m.clip[0 if self.card else 18] > .05 or w > 98:
            self.warnings.append("The lightest patch is overexposed. Close the iris a little and run again for a better result.")
        elif self.boxes is None and not self.card and w < 55:
            self.warnings.append(f"The chart is dark (the lightest patch reads {w:.0f}%). Aim for 75 to 90%.")
        if self.boxes is not None:
            y = float(m.code[19] @ color.LUMA * 100)
            if not 71 <= y <= 79:
                self.scale = 75 / max(y, 5)
                self.warnings.append(f"The 75% gray patch reads {y:.0f}%. {'Open' if y < 75 else 'Close'} the iris until it reads "
                                     "about 75%, or the colors will land short of the boxes or past them.")
        g = self.cam.ask_mode("QSE:72")
        if g == "7":
            self.warnings.append("The camera is in HLG (HDR). This app aims at standard Rec.709 color, so switch to an SDR "
                                 "gamma or use White balance only.")
        if self.cam.ask_mode("QSE:33") not in (None, "0"):
            self.warnings.append("Dynamic Range Stretch is on. It changes contrast by scene, so turn it off for a repeatable match.")

    def report(self, before, after, original, final):
        def side(m):
            if self.aim:
                return {"scope": (m.code @ color.YCC.T).round(4).tolist(), "codes": m.code.round(4).tolist(),
                        "cast": [round(float((np.exp(v) - 1) * 100), 1) for v in m.cast], "cost": round(m.cost, 3),
                        "hue": [round(float(v), 1) for v in m.hue[:6]], "reach": [round(float(v) * 100) for v in m.reach],
                        "inside": m.inside if isinstance(self.aim.mode, str) and self.aim.mode == "boxes" else None, "miss": round(getattr(m, "miss", -1), 1)}
            return {"scope": None if self.card else (m.code @ color.YCC.T).round(4).tolist(), "inside": getattr(m, "inside", None),
                    "miss": round(getattr(m, "miss", 0), 1), "cost": round(m.cost, 3), "avg": round(m.avg, 2), "max": round(float(m.de.max()), 2), "de": [round(float(v), 1) for v in m.de],
                    "cast": [round(float((np.exp(v) - 1) * 100), 1) for v in m.cast],
                    "rgb": (color.srgb_encode(m.lin if not self.card else m.lin / m.lin.max() * .5) * 255).round().astype(int).tolist()}
        rows = []
        for k, v in final["values"].items():
            c = self.cam.controls[k]
            o = original["values"].get(k)
            if k in ("temp", "r", "b") or (self.matrix == "3" and (v != c.zero or v != o)):
                rows.append([c.label, "" if o is None else c.show(o), c.show(v)])
        return {"model": self.cam.model, "host": self.cam.host, "chart": self.chart, "before": side(before), "after": side(after),
                "target": None if self.card or self.aim else (color.srgb_encode(self.ref) * 255).round().astype(int).tolist(),
                "patches": ["Card"] if self.card else videocard.NAMES if self.aim else color.names(self.chart), "settings": rows, "warnings": self.warnings,
                "original": original, "final": final}


def restore_state(cam, s):
    """Write a saved state back. Tries every setting even if one is refused."""
    vals, errs = s["values"], []

    def attempt(fn, *a):
        try:
            fn(*a)
        except SceneChanged:
            raise
        except CameraError as e:
            errs.append(str(e))
    wbk = [k for k in ("temp", "r", "b") if k in vals]
    mk = [k for k in vals if k not in ("temp", "r", "b")]
    if mk:
        attempt(cam.set_matrix_type, "3")
        if any(k not in cam.controls for k in mk):
            cam.discover_matrix()
        for k in mk:
            if k in cam.controls:
                attempt(cam.write, cam.controls[k], vals[k])
    if s.get("matrix") is not None:
        attempt(cam.set_matrix_type, s["matrix"])
    if wbk:
        attempt(cam.set_wb_mode, s.get("manual_wb") or s["wb"])
        time.sleep(.2)
        if any(k not in cam.controls for k in wbk):
            cam.discover_wb()
        for k in wbk:
            if k in cam.controls:
                attempt(cam.write, cam.controls[k], vals[k])
    if s.get("wb") is not None:
        attempt(cam.set_wb_mode, s["wb"])
    return errs
