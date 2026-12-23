"""Panasonic PTZ control over HTTP (aw_cam / aw_ptz CGI).

Command codes come from Panasonic's published Interface Specifications. Nothing is
assumed about a model: every control is queried first and only used if the camera answers.
"""
import re
import time
import urllib.error
import urllib.request


class CameraError(Exception):
    pass


class SceneChanged(CameraError):
    """Somebody selected another scene while we were adjusting this one."""


class Control:
    """One adjustable integer setting."""

    def __init__(self, key, label, set_fmt, query, lo, hi, zero, digits, suffix=""):
        self.key, self.label, self.set_fmt, self.query = key, label, set_fmt, query
        self.lo, self.hi, self.zero, self.digits, self.suffix = lo, hi, zero, digits, suffix

    def clamp(self, v):
        return int(min(self.hi, max(self.lo, round(v))))

    def show(self, v):
        if self.key == "temp":
            if self.query == "QSI:20":
                return f"{v} K"
            if self.hi == 0x4B:
                return f"{2400 + 100 * v} K"
            return f"step {v}"
        d = v - self.zero
        return f"{d:+d}" if d else "0"


MATRIX_AXES = ["R-G", "R-B", "G-R", "G-B", "B-R", "B-G"]
# (saturation code, phase code, name)
CC_STD = [("OSD:80", "OSD:81", "B-Mg"), ("OSD:82", "OSD:83", "Mg"), ("OSD:84", "OSD:85", "Mg-R"),
          ("OSD:9A", "OSD:9B", "Mg-R-R"), ("OSD:86", "OSD:87", "R"), ("OSD:9C", "OSD:9D", "R-R-Yl"),
          ("OSD:88", "OSD:89", "R-Yl"), ("OSD:9E", "OSD:9F", "R-Yl-Yl"), ("OSD:8A", "OSD:8B", "Yl"),
          ("OSJ:1C", "OSJ:1D", "Yl-Yl-G"), ("OSD:8C", "OSD:8D", "Yl-G"), ("OSD:8E", "OSD:8F", "G"),
          ("OSD:90", "OSD:91", "G-Cy"), ("OSD:92", "OSD:93", "Cy"), ("OSD:94", "OSD:95", "Cy-B"),
          ("OSD:96", "OSD:97", "B")]
CC_HE40 = [("OSD:86", "OSD:87", "R"), ("OSD:9C", "OSD:9D", "R-R-Yl"), ("OSD:9E", "OSD:9F", "R-Yl-Yl"),
           ("OSD:8A", "OSD:8B", "Yl"), ("OSD:C4", "OSD:C5", "Yl-Yl-G"), ("OSD:C6", "OSD:C7", "Yl-G-G"),
           ("OSD:8E", "OSD:8F", "G"), ("OSD:90", "OSD:91", "G-Cy"), ("OSD:92", "OSD:93", "Cy"),
           ("OSD:AA", "OSD:AB", "Cy-Cy-B"), ("OSD:AC", "OSD:AD", "Cy-B-B"), ("OSD:96", "OSD:97", "B"),
           ("OSD:C0", "OSD:C1", "B-B-Mg"), ("OSD:C2", "OSD:C3", "B-Mg-Mg"), ("OSD:82", "OSD:83", "Mg"),
           ("OSD:84", "OSD:85", "Mg-R")]
HE40_FAMILY = re.compile(r"AW-(HE(35|38|40|42|48|58|65|68|70|75)|HN(38|40|65|70)|UE(63|65|70)|UN70)")


class PanasonicCamera:
    def __init__(self, host, port=80, user="", password="", timeout=4):
        host = re.sub(r"^https?://", "", host.strip()).rstrip("/")
        if ":" in host:
            host, p = host.rsplit(":", 1)
            port = int(p)
        if not re.fullmatch(r"[A-Za-z0-9.\-]+", host):
            raise CameraError("That does not look like an IP address or host name.")
        self.host, self.port, self.user, self.password = host, port, user, password
        self.timeout = timeout
        self.base = f"http://{host}:{port}"
        mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        if user:
            mgr.add_password(None, self.base, user, password)
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPDigestAuthHandler(mgr), urllib.request.HTTPBasicAuthHandler(mgr))
        self._last = 0.0
        self.model = "Unknown"
        self.controls = {}
        self.scene_lock = None                                 # scene code that writes are allowed in
        self.last_write = None

    # ---- transport
    def get(self, path):
        try:
            with self.opener.open(self.base + path, timeout=self.timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise CameraError("The camera wants a user name and password (or the ones given are wrong).")
            raise CameraError(f"The camera answered HTTP {e.code} for {path.split('?')[0]}.")
        except ValueError:
            raise CameraError("The camera uses a login method this app does not support.")
        except OSError as e:
            raise CameraError(f"No answer from {self.host}:{self.port} ({getattr(e, 'reason', e)}).")

    def cam(self, cmd, res=1):
        wait = 0.05 - (time.monotonic() - self._last)         # be gentle with the camera's CPU
        if wait > 0:
            time.sleep(wait)
        try:
            return self.get(f"/cgi-bin/aw_cam?cmd={cmd}&res={res}").decode("ascii", "replace").strip()
        finally:
            self._last = time.monotonic()

    def ask(self, query):
        """Query a setting. Returns the text after the command name, or None if unsupported."""
        for _ in range(3):
            r = self.cam(query)
            if "ER2" in r[:4].upper():                         # busy
                time.sleep(0.3)
                continue
            break
        if not r or re.match(r"r?ER\d", r, re.I):
            return None
        # QSG:39 -> OSG:39:800     QAW -> OAW:9     QGR -> OGR / ORG
        n = query.count(":") + 1
        parts = r.split(":")
        return ":".join(parts[n:]) if len(parts) > n else None

    # ---- scenes. Picture settings, the matrix included, always land in the scene that is active.
    def scene(self):
        """Active scene as the camera reports it: 0 is the first scene. None if it has no scenes."""
        s = self.ask("QSF")
        try:
            return None if s is None else int(s.split(":")[0].lower().replace("0x", ""), 16)
        except ValueError:
            return None

    def scene_names(self):
        if HE40_FAMILY.match(self.model) or self.model in ("AW-HE50", "AW-HE60"):
            return ["Manual1", "Manual2", "Manual3", "Full Auto"]
        if re.match(r"AW-UE(80|50|40|30)$", self.model):
            return ["Scene1", "Scene2", "Scene3", "Full Auto"]
        if re.match(r"AW-(HE120|HE130|HR140|HE145|UE150A?|UE155|UN145|UE100)$", self.model):
            return ["Scene1", "Scene2", "Scene3", "Scene4"]
        return []

    def scene_name(self, code):
        n = self.scene_names()
        return "the current scene" if code is None else n[code] if code < len(n) else f"scene code {code}"

    def check_scene(self):
        if self.scene_lock is None:
            return
        now = self.scene()
        if now is not None and now != self.scene_lock:
            raise SceneChanged(f"The camera was switched from {self.scene_name(self.scene_lock)} to {self.scene_name(now)}. "
                               f"Nothing more was written.")

    def select_scene(self, code):
        """Only used by the optional check of the other scenes. The set code is one above the reported code."""
        self.order(f"XSF:{code + 1}", guard=False)
        for _ in range(20):
            time.sleep(.1)
            if self.scene() == code:
                return
        raise CameraError(f"The camera did not switch to {self.scene_name(code)}.")

    def order(self, cmd, guard=True):
        if guard:
            self.check_scene()
        for _ in range(4):
            r = self.cam(cmd)
            m = re.match(r"r?ER(\d)", r, re.I)
            if not m:
                return
            if m.group(1) != "2":
                break
            time.sleep(0.4)
        why = {"1": "is not supported by this camera", "2": "was refused because the camera is busy or in standby",
               "3": "is out of range or not allowed in the current mode"}.get(m.group(1), "failed")
        raise CameraError(f"Command {cmd} {why}.")

    def ask_mode(self, query):
        """Like ask, for one-digit mode settings. '0x3' and '3' mean the same."""
        s = self.ask(query)
        return None if s is None else f"{s.split(':')[0].lower().replace('0x', '').lstrip('0') or '0'}"

    # ---- settings
    def read(self, ctl):
        s = self.ask(ctl.query)
        if s is None:
            return None
        try:
            return int(s.split(":")[0].lower().replace("0x", ""), 16)
        except ValueError:
            return None

    def write(self, ctl, value):
        self.order(ctl.set_fmt.format(f"{ctl.clamp(value):0{ctl.digits}X}") + ctl.suffix)
        self.last_write = (ctl.label, lambda: self.read(ctl), ctl.clamp(value))

    def connect(self):
        r = self.cam("QID")
        m = re.search(r"OID:([\w\-]+)", r)
        if not m:
            raise CameraError(f"{self.host} answered, but not like a Panasonic PTZ camera.")
        self.model = m.group(1)
        return self.model

    def awake(self):
        try:
            return self.get("/cgi-bin/aw_ptz?cmd=%23O&res=1").decode("ascii", "replace").strip() != "p0"
        except CameraError:
            return True

    def wb_mode(self):
        return self.ask_mode("QAW")

    def set_wb_mode(self, m):
        self.order(f"OAW:{m}")
        self.last_write = ("White balance mode", self.wb_mode, m)

    def matrix_type(self):
        return self.ask_mode("QSE:31")

    def set_matrix_type(self, m):
        self.order(f"OSE:31:{m}")
        self.last_write = ("Matrix type", self.matrix_type, m)

    def _probe(self, *cands):
        for c in cands:
            if self.read(c) is not None:
                self.controls[c.key] = c
                return c
        return None

    def discover_wb(self):
        for k in ("temp", "r", "b"):
            self.controls.pop(k, None)
        wide = bool(re.search(r"UE160|UB300", self.model))
        lo, hi = (0x418, 0xBE8) if wide else (0x738, 0x8C8)
        self._probe(Control("temp", "Color temperature", "OSI:20:{}", "QSI:20", 2000, 15000, 0, 5, ":0"),
                    Control("temp", "Color temperature", "OSD:B1:{}", "QSD:B1", 0,
                            0x4B if HE40_FAMILY.match(self.model) else 0x78, 0, 3))
        for key, label, n, l36, i, g, q in (("r", "R gain", "39", "36", "ORI", "ORG", "QGR"),
                                            ("b", "B gain", "3A", "38", "OBI", "OBG", "QGB")):
            self._probe(Control(key, label, f"OSG:{n}:{{}}", f"QSG:{n}", lo, hi, 0x800, 3),
                        Control(key, label, f"OSL:{l36}:{{}}", f"QSL:{l36}", 0x418, 0xBE8, 0x800, 3),
                        Control(key, label, i + ":{}", "Q" + i[1:], 0, 0x12C, 0x96, 3),
                        Control(key, label, g + ":{}", q, 0, 0x3C, 0x1E, 2))

    def discover_matrix(self):
        """Call with matrix type USER active. Returns (linear matrix controls, color correction controls)."""
        lin, cc = [], []
        he120 = self.model == "AW-HE120"
        for i, ax in enumerate(MATRIX_AXES):
            c = (Control(f"m{i}", f"Matrix {ax}", f"OSD:{0x2F + i:02X}:{{}}", f"QSD:{0x2F + i:02X}", 0, 0x3E, 0x1F, 2)
                 if he120 else
                 Control(f"m{i}", f"Matrix {ax}", f"OSD:{0xA4 + i:02X}:{{}}", f"QSD:{0xA4 + i:02X}", 0x41, 0xBF, 0x80, 2))
            if self._probe(c) is None:
                break
            lin.append(c)
        if len(lin) < 6:
            lin = []
        self.controls.pop("sat", None)
        top = 0xA8 if re.search(r"HE130|HR140|UE160|UB300", self.model) else 0xE3
        self._probe(Control("sat", "Chroma level", "OSD:B0:{}", "QSD:B0", 0x1D, top, 0x80, 2),
                    *([Control("sat", "Chroma level", "OCG:{}", "QCG", 0, 6, 3, 2)]
                      if HE40_FAMILY.match(self.model) or he120 else []))
        if not he120:
            he40 = bool(HE40_FAMILY.match(self.model))
            for s, p, name in (CC_HE40 if he40 else CC_STD):
                slo, shi = (0x61, 0x9F) if he40 else (0x41, 0xBF)
                a = self._probe(Control("s" + s, f"{name} saturation", s + ":{}", "Q" + s[1:], slo, shi, 0x80, 2))
                b = a and self._probe(Control("p" + p, f"{name} phase", p + ":{}", "Q" + p[1:], 0x41, 0xBF, 0x80, 2))
                if a and b:
                    cc += [a, b]
        return lin, cc

    def bars(self, on):
        self.order("DCB:1" if on else "DCB:0", guard=False)       # not a scene setting
