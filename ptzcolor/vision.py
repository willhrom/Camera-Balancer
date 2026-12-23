"""Finding and sampling the chart, and drawing the on-screen version."""
import cv2
import numpy as np

from . import color

COLS, ROWS = 6, 4
DICT = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
# On-screen chart, in patch units: 6x4 patches with a border that carries four markers.
MARK, PAD = 0.62, 0.9


def marker_corners():
    a, b = -PAD + .14, -PAD + .14 + MARK
    x2, y2 = COLS + PAD - .14 - MARK, ROWS + PAD - .14 - MARK
    out = []
    for x, y in ((a, a), (x2, a), (x2, y2), (a, y2)):
        out.append(np.array([[x, y], [x + MARK, y], [x + MARK, y + MARK], [x, y + MARK]], np.float32))
    return out


def draw_screen_chart(kind="screen", w=1920, h=1080):
    u = min(w / (COLS + 2 * PAD), h / (ROWS + 2 * PAD))
    ox, oy = (w - COLS * u) / 2, (h - ROWS * u) / 2
    img = np.full((h, w, 3), 58, np.uint8)
    rgb = color.screen_paint(kind)
    g = u * .04
    for i in range(24):
        x, y = ox + (i % COLS) * u, oy + (i // COLS) * u
        cv2.rectangle(img, (round(x + g), round(y + g)), (round(x + u - g), round(y + u - g)),
                      [int(v) for v in rgb[i][::-1]], -1)
    for k, c in enumerate(marker_corners()):
        x, y = c[0] * u + (ox, oy)
        s = round(MARK * u)
        q = round(u * .07)
        x, y = round(x), round(y)
        cv2.rectangle(img, (x - q, y - q), (x + s + q, y + s + q), (200, 200, 200), -1)
        m = cv2.aruco.generateImageMarker(DICT, k, s)
        m = np.where(m > 127, 200, 16).astype(np.uint8)
        img[y:y + s, x:x + s] = m[..., None]
    return img


def _enhance(bgr):
    lo, hi = np.percentile(bgr[::4, ::4], (1, 99))
    return np.clip((bgr.astype(np.float32) - lo) * 255 / max(hi - lo, 1), 0, 255).astype(np.uint8)


def find_screen_chart(bgr):
    det = cv2.aruco.ArucoDetector(DICT)
    corners, ids, _ = det.detectMarkers(cv2.cvtColor(_enhance(bgr), cv2.COLOR_BGR2GRAY))
    if ids is None:
        return None
    ref = marker_corners()
    src, dst = [], []
    for c, i in zip(corners, ids.ravel()):
        if i < 4:
            src.append(ref[i])
            dst.append(c.reshape(4, 2))
    if len(src) < 3:
        return None
    H, _ = cv2.findHomography(np.concatenate(src), np.concatenate(dst), cv2.RANSAC, 4)
    if H is None:
        return None
    q = np.array([[[0, 0], [COLS, 0], [COLS, ROWS], [0, ROWS]]], np.float32)
    return cv2.perspectiveTransform(q, H)[0]


def find_card(bgr, ref):
    if not hasattr(cv2, "mcc"):
        return None
    det = cv2.mcc.CCheckerDetector_create()
    kind = getattr(cv2.mcc, "MCC24", 0)
    best = None
    # A strong cast hides the chart from the detector, so also try a rough grey-world balance.
    f = bgr.astype(np.float32)
    gw = np.clip(f * (f.mean() / np.maximum(f.mean((0, 1)), 1)), 0, 255).astype(np.uint8)
    for img in (bgr, gw, _enhance(gw)):
        try:
            try:
                ok = det.process(img, kind, 1)
            except (TypeError, cv2.error):
                det.setColorChartType(kind)
                ok = det.process(img, 1)
            if not ok:
                continue
            for ch in det.getListColorChecker():
                box = np.array(ch.getBox(), np.float32).reshape(4, 2)
                box, score = orient(bgr, box, ref)
                if best is None or score > best[1]:
                    best = (box, score)
        except cv2.error:
            continue
        if best is not None and best[1] > .85:
            break
    return best[0] if best is not None and best[1] > .7 else None


def sample(bgr, quad, cols=COLS, rows=ROWS):
    """Mean code value (0..1 RGB) in the middle of each patch, and the fraction of clipped pixels."""
    if np.ndim(quad) == 3:                                     # separate outline for every patch
        parts = [_patch(bgr, q) for q in quad]
        return np.array([p[0] for p in parts]), np.array([p[1] for p in parts])
    n = 24                                                     # pixels per patch after rectifying
    M = cv2.getPerspectiveTransform(np.asarray(quad, np.float32),
                                    np.array([[0, 0], [cols * n, 0], [cols * n, rows * n], [0, rows * n]], np.float32))
    flat = cv2.warpPerspective(bgr, M, (cols * n, rows * n), flags=cv2.INTER_LINEAR)
    out, clip = np.zeros((cols * rows, 3)), np.zeros(cols * rows)
    a, b = int(n * .3), int(n * .7)
    for i in range(cols * rows):
        x, y = (i % cols) * n, (i // cols) * n
        out[i], clip[i] = _mean(flat[y + a:y + b, x + a:x + b])
    return out, clip


def _mean(p):
    p = p.reshape(-1, 3).astype(float)
    med = np.median(p, 0)
    good = np.abs(p - med).max(1) < 24                         # ignore dust, glare, screen moire
    v = p[good].mean(0) if good.sum() > 10 else med
    return v[::-1] / 255.0, (p.max(1) >= 253).mean()


def _patch(bgr, q):
    M = cv2.getPerspectiveTransform(np.asarray(q, np.float32), np.array([[0, 0], [12, 0], [12, 12], [0, 12]], np.float32))
    return _mean(cv2.warpPerspective(bgr, M, (12, 12), flags=cv2.INTER_LINEAR))


def _score(code, ref):
    enc = np.maximum(ref, 0) ** (1 / 2.2)
    s = 0
    for c in range(3):
        a, b = code[:, c], enc[:, c]
        if a.std() < 1e-3:
            return -1
        s += np.corrcoef(a, b)[0, 1]
    return s / 3


def orient(bgr, quad, ref):
    """Try every rotation / mirror of the four corners and keep the one whose colors fit."""
    best = None
    q = np.asarray(quad, np.float32)
    for base in (q, q[::-1]):
        for k in range(4):
            r = np.roll(base, -k, 0)
            s = _score(sample(bgr, r)[0], ref)
            if best is None or s > best[1]:
                best = (r, s)
    return best
