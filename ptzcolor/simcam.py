"""A pretend Panasonic PTZ for demo and testing: same HTTP commands, live rendered chart."""
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np

from . import color, video, videocard, vision

W, H = 1280, 720


class SimCamera:
    def __init__(self, chart="new", model="AW-UE150", kelvin=3900, tint=.94, latency=.25, wrong709=False, seed=1):
        self.model, self.latency, self.wrong709 = model, latency, wrong709
        self.kelvin, self.tint = kelvin, tint
        self.he40 = model == "AW-HE40"
        rng = np.random.default_rng(seed)
        self.s = {"OAW": "0", "OSE:31": "0", "DCB": "0", "OSE:72": "0", "OSE:33": "0", "ORG": "1E", "OBG": "1E"}
        if self.he40:
            self.s.update({"OSD:B1": "00C", "OCG": "03", "ORI": "096", "OBI": "096"})
            self.sat = ["OSD:" + c for c in "86 9C 9E 8A C4 C6 8E 90 92 AA AC 96 C0 C2 82 84".split()]
            self.pha = ["OSD:" + c for c in "87 9D 9F 8B C5 C7 8F 91 93 AB AD 97 C1 C3 83 85".split()]
            self.hues = np.array([0, 20, 40, 60, 80, 100, 120, 150, 180, 200, 220, 240, 260, 280, 300, 330.])
        else:
            self.s.update({"OSI:20": "0157C:0", "OSG:39": "80A", "OSG:3A": "7F0"})
            self.s.update({f"OSD:A{i}": "80" for i in range(4, 10)})
            self.s["OSD:B0"] = "80"
            self.sat = [a for a, _, _ in video_axes()]
            self.pha = [b for _, b, _ in video_axes()]
            self.hues = np.array([270, 300, 330, 345, 0, 15, 30, 45, 60, 75, 90, 120, 150, 180, 210, 240.])
        for k in self.sat + self.pha:
            self.s[k] = f"{0x80 + int(rng.integers(-6, 7)):02X}"
        self.s["OSF"] = "0"
        self.scenes = [dict(self.s, OSF=str(i)) for i in range(4)]
        for i in range(1, 4):                                  # make the scenes tell apart
            for k in self.sat + self.pha:
                self.scenes[i][k] = f"{0x80 + int(rng.integers(-9, 10)):02X}"
        self.hist = [(0, dict(self.s))]
        self.lock = threading.Lock()
        # Scene: reflectance per label. 0-23 patches, 24 card frame, 25 wall, 26 white, 27 black.
        ref = card_colors() if chart.startswith("video") else color.reference(chart)
        self.scene = np.vstack([ref, [[.035] * 3], [[.2, .19, .18]], [[.58] * 3], [[.006] * 3], [[.86] * 3], [[.13] * 3], [[.045] * 3], [[.004] * 3]])
        self.labels = self._video(chart == "video-alt") if chart.startswith("video") else self._labels(chart in ("screen", "boxes"))
        self.shade = np.linspace(1.0, .93, W, dtype=np.float32)[None, :, None]
        self.noise = [np.random.default_rng(i).normal(0, 1.6, (H, W, 3)).astype(np.float32) for i in range(4)]
        # The sensor's own color errors: channel crosstalk plus a hue dependent twist.
        self.sensor = np.array([[1.0, .10, -.10], [.09, .83, .08], [-.03, .20, .83]])
        self.sensor /= self.sensor.sum(1, keepdims=True)

    def _labels(self, screen):
        u = 60
        if screen:
            big = np.full((round((4 + 2 * vision.PAD) * u), round((6 + 2 * vision.PAD) * u)), 24, np.uint8)
            off = round(vision.PAD * u)
        else:
            big = np.full((4 * u + 50, 6 * u + 50), 24, np.uint8)
            off = 25
        for i in range(24):
            x, y = off + (i % 6) * u, off + (i // 6) * u
            g = 3 if screen else 5
            big[y + g:y + u - g, x + g:x + u - g] = i
        if screen:
            for k, c in enumerate(vision.marker_corners()):
                x, y = (c[0] * u + off).round().astype(int)
                s = round(vision.MARK * u)
                big[y - 4:y + s + 4, x - 4:x + s + 4] = 26
                m = cv2.aruco.generateImageMarker(vision.DICT, k, s)
                big[y:y + s, x:x + s] = np.where(m > 127, 26, 27)
        h, w = big.shape
        q = np.array([[330, 160], [940, 185], [925, 590], [345, 575]], np.float32)
        M = cv2.getPerspectiveTransform(np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32), q)
        return cv2.warpPerspective(big, M, (W, H), flags=cv2.INTER_NEAREST, borderValue=25)

    def _video(self, alt):
        """Two guesses at the card's proportions. The finder must cope with either."""
        big = np.full((420, 600), 24, np.uint8)
        # column: first label, x range; rows evenly spaced
        cols = {12: (28, 100), 18: (112, 172), 0: (430, 502), 6: (512, 578)} if not alt else \
            {0: (30, 90), 6: (96, 156), 18: (425, 497), 12: (505, 573)}
        for first, (x0, x1) in cols.items():
            for i in range(6):
                j = 5 - i if alt and first >= 12 else i
                big[24 + i * 62 + 5:24 + (i + 1) * 62 - 5, x0:x1] = first + j
        a, b = (190, 412) if not alt else (170, 410)
        for i in range(4):
            big[24 + i * 93 + 4:24 + (i + 1) * 93 - 4, a:b] = 28 + i
        big[4:18, 4:18], big[4:18, 582:596] = 26, 27
        q = np.array([[330, 150], [950, 180], [930, 610], [345, 585]], np.float32)
        M = cv2.getPerspectiveTransform(np.array([[0, 0], [600, 0], [600, 420], [0, 420]], np.float32), q)
        return cv2.warpPerspective(big, M, (W, H), flags=cv2.INTER_NEAREST, borderValue=25)

    # ---- commands
    def command(self, cmd):
        with self.lock:
            if cmd == "QID":
                return "OID:" + self.model
            q = re.fullmatch(r"Q(\w+)(?::(\w\w))?", cmd)
            if q:
                key = "O" + q.group(1) + (":" + q.group(2) if q.group(2) else "")
                key = {"OGR": "ORG", "OGB": "OBG"}.get(key, key)
                if key not in self.s or (key in ("ORG", "OBG") and not self.he40):
                    return "ER1:" + cmd[1:]
                v = self.s[key]
                return f"{key}:{'0x' if ':' in key else ''}{v}"
            if re.fullmatch(r"XSF:[1-4]", cmd):
                self.scenes[int(self.s["OSF"])] = dict(self.s)
                self.s = dict(self.scenes[int(cmd[4]) - 1], DCB=self.s["DCB"])
                self.hist = self.hist[-60:] + [(time.monotonic(), dict(self.s))]
                return cmd
            for key in sorted(self.s, key=len, reverse=True):
                if cmd.startswith(key + ":"):
                    v = cmd[len(key) + 1:]
                    if key in self.sat + self.pha or key.startswith("OSD:A") and not self.he40:
                        if self.s["OSE:31"] != "3" or not 0x41 <= int(v, 16) <= 0xBF:
                            return "ER3:" + key
                    if key in ("OSG:39", "OSG:3A") and not 0x738 <= int(v, 16) <= 0x8C8:
                        return "ER3:" + key
                    self.s[key] = v
                    self.hist = self.hist[-60:] + [(time.monotonic(), dict(self.s))]
                    return cmd
            return "ER1:" + cmd

    # ---- picture
    def state(self):
        t = time.monotonic() - self.latency
        with self.lock:
            return next(s for ts, s in reversed(self.hist) if ts <= t)

    @staticmethod
    def light(k):
        """Rough blackbody color in Rec.709, green = 1."""
        m = 1e6 / k - 1e6 / 6504
        return np.array([np.exp(m * .0036), 1.0, np.exp(-m * .0062)])

    def frame(self):
        s = self.state()
        if s["DCB"] == "1":
            f = np.zeros((H, W, 3), np.float32)
            for i, c in enumerate([[1, 1, 1], *video.BAR_BITS, [0, 0, 0]]):
                f[:, i * W // 8:(i + 1) * W // 8] = np.array(c) * .75 * 255
            return self._encode(f)
        f = (self.colors(s) * 255).astype(np.float32)[self.labels]
        f = cv2.GaussianBlur(f, (0, 0), 1.2) * self.shade + self.noise[int(time.monotonic() * 30) % 4]
        return self._encode(f)

    def colors(self, s):
        """Code value the camera would output for every color in the scene list."""
        L = self.light(self.kelvin) * [1, 1 / self.tint, 1]
        x = (self.scene * L) @ self.sensor.T
        if s["OAW"] == "9":
            k = 2400 + 100 * int(s["OSD:B1"], 16) if self.he40 else int(s["OSI:20"].split(":")[0], 16)
            wb = 1 / self.light(k)
            r, b = ((int(s["ORI"], 16) - 0x96) / 0x96, (int(s["OBI"], 16) - 0x96) / 0x96) if self.he40 else \
                ((int(s["OSG:39"], 16) - 0x800) / 200, (int(s["OSG:3A"], 16) - 0x800) / 200)
            wb = wb * [np.exp(.35 * r), 1, np.exp(.35 * b)]
        else:
            wb = 1 / self.light(self.kelvin * 1.12)            # auto white balance, a bit wrong
        x = x * wb
        y0 = x @ color.LUMA
        x = self._twist(x, np.full(16, .0), 7 * np.sin(np.radians(self.hues * 2)))
        y = (x @ color.LUMA)[:, None]
        x = y + (x - y) * (1 + ((int(s["OCG"], 16) - 3) * .08 if self.he40 else (int(s["OSD:B0"], 16) - 0x80) / 100))
        if s["OSE:31"] == "3":
            if not self.he40:
                a = [(int(s[f"OSD:A{i}"], 16) - 0x80) / 63 * .35 for i in range(4, 10)]
                R, G, B = x.T
                x = np.stack([R + a[0] * (R - G) + a[1] * (R - B), G + a[2] * (G - R) + a[3] * (G - B),
                              B + a[4] * (B - R) + a[5] * (B - G)], 1)
            x = self._twist(x, np.array([(int(s[k], 16) - 0x80) / 63 * .4 for k in self.sat]),
                            np.array([(int(s[k], 16) - 0x80) / 63 * 20. for k in self.pha]))
        x = np.maximum(x * .82 / max(y0[18], .01) * min(1, y0[18] / .8), 0)
        v = np.where(x < .018, 4.5 * x, 1.099 * np.maximum(x, .018) ** .45 - .099)
        return np.where(v > .85, .85 + (v - .85) * .6, v)      # knee

    def _twist(self, x, sat, pha):
        """Saturation / phase per hue sector."""
        mx, mn = x.max(1), x.min(1)
        c = np.maximum(mx - mn, 1e-9)
        r, g, b = x.T
        h = np.where(mx == r, ((g - b) / c) % 6, np.where(mx == g, (b - r) / c + 2, (r - g) / c + 4)) * 60
        o = np.argsort(self.hues)
        hs = np.concatenate([[self.hues[o][-1] - 360], self.hues[o], [self.hues[o][0] + 360]])
        wrap = lambda a: np.interp(h, hs, np.concatenate([[a[o][-1]], a[o], [a[o][0]]]))
        gain, ang = 1 + wrap(sat), np.radians(wrap(pha))
        y = x @ color.LUMA
        cb, cr = (x[:, 2] - y) / 1.8556, (x[:, 0] - y) / 1.5748
        cb, cr = gain * (cb * np.cos(ang) - cr * np.sin(ang)), gain * (cb * np.sin(ang) + cr * np.cos(ang))
        R, B = y + 1.5748 * cr, y + 1.8556 * cb
        return np.stack([R, (y - .2126 * R - .0722 * B) / .7152, B], 1)

    def _encode(self, rgb):
        if self.wrong709:                                      # encoder uses 709 but JPEG readers assume 601
            rgb = rgb @ (np.linalg.inv(video.E601) @ video.E709).T.astype(np.float32)
        bgr = np.clip(rgb[..., ::-1] + .5, 0, 255).astype(np.uint8)
        return cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()

    def serve(self):
        sim = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                u = urlparse(self.path)
                q = parse_qs(u.query)
                kind = "text/plain"
                if u.path == "/cgi-bin/aw_cam":
                    body = sim.command(q["cmd"][0]).encode()
                elif u.path == "/cgi-bin/aw_ptz":
                    body = b"p1"
                elif u.path == "/cgi-bin/camera":
                    body, kind = sim.frame(), "image/jpeg"
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self.httpd.server_port

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def card_colors():
    """Invented stand-ins for the card's chips: right hues give or take a few degrees, uneven saturation."""
    rng = np.random.default_rng(3)
    out = []
    for f in (.58, .30):
        for i in range(6):
            t = np.radians(rng.uniform(-2, 2))
            cb, cr = videocard.BOXES[i] * f * rng.uniform(.9, 1.1)
            cb, cr = cb * np.cos(t) - cr * np.sin(t), cb * np.sin(t) + cr * np.cos(t)
            y = .3 + .35 * float(color.BOX_BITS[videocard._PICK[i]] @ color.LUMA)
            r, b = y + 1.5748 * cr, y + 1.8556 * cb
            out.append([r, (y - .2126 * r - .0722 * b) / .7152, b])
    for i, y in enumerate((.78, .70, .62, .52, .42, .32)):
        t, k = np.radians(123 + (-6, 7, -5, 6, -7, 5)[i]), .085
        r, b = y + 1.5748 * k * np.sin(t), y + 1.8556 * k * np.cos(t)
        out.append([r, (y - .2126 * r - .0722 * b) / .7152, b])
    out += [[v] * 3 for v in videocard.RAMP]
    v = np.clip(np.array(out), .001, 1)
    return np.where(v < .081, v / 4.5, ((v + .099) / 1.099) ** (1 / .45))


def video_axes():
    from .camera import CC_STD
    return CC_STD
