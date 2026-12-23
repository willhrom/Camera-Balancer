"""Picture sources: camera JPEG snapshots, RTSP stream, or an SDI/HDMI capture card."""
import os
import sys
import threading
import time

import cv2
import numpy as np

from .camera import CameraError

E601 = np.array([[0.299, 0.587, 0.114], [-0.168736, -0.331264, 0.5], [0.5, -0.418688, -0.081312]])
E709 = np.array([[0.2126, 0.7152, 0.0722], [-0.114572, -0.385428, 0.5], [0.5, -0.454153, -0.045847]])


def allow_capture():
    """macOS treats capture cards as cameras and wants the user's permission first."""
    os.environ["OPENCV_AVFOUNDATION_SKIP_AUTH"] = "1"          # OpenCV can only ask from the main thread
    try:
        from AVFoundation import AVCaptureDevice
    except ImportError:
        return
    answered = threading.Event()
    result = []

    def reply(ok):
        result.append(ok)
        answered.set()
    AVCaptureDevice.requestAccessForMediaType_completionHandler_("vide", reply)
    answered.wait(60)
    if not (result and result[0]):
        raise CameraError("macOS is blocking the capture card. Allow PTZ Color Match in System Settings, "
                          "Privacy & Security, Camera, then connect again.")


class Source:
    fix = None           # 3x3 on code values, plus black/white rescale, found by the color bar check
    scale = (0.0, 1.0)

    def raw(self):
        """Return a fresh BGR uint8 frame."""
        raise NotImplementedError

    def correct(self, code):
        lo, hi = self.scale
        code = (code - lo) / (hi - lo)
        return code @ self.fix.T if self.fix is not None else code

    def close(self):
        pass


class JpegSource(Source):
    name = "Camera web preview (JPEG)"

    def __init__(self, cam):
        self.cam, self.n, self.path = cam, int(time.time()) % 100000, None
        for p in ("/cgi-bin/camera?resolution=1280&page={}", "/cgi-bin/camera?resolution=640&page={}",
                  "/cgi-bin/view.cgi?action=snapshot&n={}"):
            self.path = p
            try:
                self.raw()
                return
            except CameraError as e:
                err = e
        raise CameraError(f"Could not get a picture from the camera's web preview. {err} "
                          "Turn JPEG transmission on in the camera's web page, or use RTSP or a capture card.")

    def raw(self):
        self.n += 1
        data = self.cam.get(self.path.format(self.n))
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
        if img is None:
            raise CameraError("The camera did not return a picture.")
        return img


class StreamSource(Source):
    """RTSP or a capture device. A thread keeps only the newest frame so nothing is stale."""

    def __init__(self, target, name):
        self.name = name
        if isinstance(target, str):
            os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS",
                                  "rtsp_transport;tcp|fflags;nobuffer|flags;low_delay")
            self.cap = cv2.VideoCapture(target, cv2.CAP_FFMPEG)
        else:
            if sys.platform == "darwin":
                allow_capture()
            self.cap = cv2.VideoCapture(target)
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
        if not self.cap.isOpened():
            raise CameraError(f"Could not open {name}. Check that it is switched on and not used by another program.")
        self.cond, self.frame, self.count, self.run = threading.Condition(), None, 0, True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        self.raw()

    def _loop(self):
        while self.run:
            ok, f = self.cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            with self.cond:
                self.frame, self.count = f, self.count + 1
                self.cond.notify_all()
        self.cap.release()

    def raw(self):
        with self.cond:
            n = self.count
            if not self.cond.wait_for(lambda: self.count > n, timeout=8):
                raise CameraError(f"No video is arriving from {self.name}.")
            return self.frame

    def close(self):
        self.run = False
        self.thread.join(2)


def open_source(kind, cam, option=""):
    if kind == "rtsp":
        login = ""
        if cam.user:
            from urllib.parse import quote
            login = f"{quote(cam.user, safe='')}:{quote(cam.password, safe='')}@"
        return StreamSource(f"rtsp://{login}{cam.host}:554/mediainput/h264/stream_1", "the RTSP stream")
    if kind == "capture":
        try:
            i = int(option or 0)
        except ValueError:
            raise CameraError("The capture device must be a number (0, 1, 2 ...).")
        return StreamSource(i, f"capture device {i}")
    return JpegSource(cam)


# ---- color bar check -------------------------------------------------------
BAR_BITS = np.array([[1, 1, 0], [0, 1, 1], [0, 1, 0], [1, 0, 1], [1, 0, 0], [0, 0, 1]], float)


def find_bars(bgr):
    """Find yellow, cyan, green, magenta, red, blue side by side. Returns 6x3 code values or None."""
    h, w = bgr.shape[:2]
    row = cv2.resize(bgr[int(h * .22):int(h * .38)], (320, 1), interpolation=cv2.INTER_AREA)[0, :, ::-1] / 255.0
    segs, start = [], 0
    for x in range(1, 321):
        if x == 320 or np.abs(row[x] - row[start:x].mean(0)).max() > 0.08:
            if x - start >= 12:
                a = row[start + 3:x - 3]
                segs.append(a.mean(0))
            start = x
    for i in range(len(segs) - 5):
        s = np.array(segs[i:i + 6])
        mid = (s.max() + s.min()) / 2
        if np.array_equal(s > mid, BAR_BITS > .5):
            return s
    return None


def diagnose_bars(seg):
    """Work out how this video path decodes color. Returns (fix, scale, text)."""
    best = None
    for name, fix in (("as expected", None),
                      ("with the wrong YCbCr matrix (709 read as 601)", np.linalg.inv(np.linalg.inv(E601) @ E709)),
                      ("with the wrong YCbCr matrix (601 read as 709)", np.linalg.inv(np.linalg.inv(E709) @ E601))):
        for rng, sc in (("", (0.0, 1.0)), (" and limited range", (16 / 255, 235 / 255))):
            c = (seg - sc[0]) / (sc[1] - sc[0])
            c = c @ fix.T if fix is not None else c
            on = BAR_BITS > .5
            amp = c[on].mean()
            # 75% or 100% bars; blacks at 0
            lvl = min((.75, 1.0), key=lambda v: abs(v - amp))
            err = float(np.sqrt(np.mean((c - BAR_BITS * lvl) ** 2)))
            if best is None or err < best[0] - 0.008:
                best = (err, fix, sc, name + rng)
    return best
