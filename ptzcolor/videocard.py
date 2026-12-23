"""ColorChecker Video support.

No color values are published for this card. What the maker does state is where the chips belong on a
vectorscope: chromatic chips on the color bar hue lines, skin chips around the skin tone line, greys in
the middle. So this module aims at those, and never at invented numbers.

Chips are found by what they look like (hue order, neutral ramp, skin column), not by a drawing of the card.
Order used everywhere: 6 saturated, 6 desaturated, 6 skin, 6 grey (light to dark).
"""
import cv2
import numpy as np

from . import color

HUES = ["Yellow", "Red", "Magenta", "Blue", "Cyan", "Green"]
_PICK = [0, 4, 3, 5, 1, 2]                                     # from color bar order to card order
BOXES = color.BOX_BITS[_PICK] * .75 @ color.YCC.T
RADIUS = np.hypot(*BOXES.T)
AXIS = BOXES / RADIUS[:, None]
SKIN = np.array([np.cos(np.radians(123)), np.sin(np.radians(123))])
NAMES = HUES + [h + " pale" for h in HUES] + [f"Skin {i}" for i in range(1, 7)] + [f"Gray {i}" for i in range(1, 7)]
RAMP = np.linspace(.90, .20, 6)                                # only a stand-in curve for comparing R, G and B
W, H, GROW = 480, 336, .06


def reference():
    """Placeholder greys (neutral), used for white balance only. Color rows are not meaningful."""
    return color.srgb_decode(np.vstack([np.full((18, 3), .5), np.repeat(RAMP[:, None], 3, 1)]))


def _rectify(quad):
    gx, gy = W * GROW, H * GROW
    dst = np.array([[gx, gy], [W - gx, gy], [W - gx, H - gy], [gx, H - gy]], np.float32)
    return cv2.getPerspectiveTransform(np.asarray(quad, np.float32), dst)


def _fit_one(flat):
    f = flat[..., ::-1].astype(np.float32) / 255
    f /= np.maximum(np.percentile(f, 97, (0, 1)), .05)
    mean = cv2.blur(f, (15, 15))
    var = np.maximum(cv2.blur(f * f, (15, 15)) - mean ** 2, 0).max(2)
    std = np.sqrt(var)
    xs = np.arange(10, W - 10, 3)
    best = None
    for y0 in range(0, H // 3, 5):
        for y1 in range(H * 2 // 3, H + 1, 5):
            p = (y1 - y0) / 6
            ys = (y0 + (np.arange(6) + .5) * p).astype(int)
            m, s = mean[np.ix_(ys, xs)], std[np.ix_(ys, xs)]
            rough = s.mean(0) * 3 + s.max(0)
            c = m @ color.YCC.T
            r = np.hypot(c[..., 0], c[..., 1])
            hue = (np.einsum("yxk,yk->yx", c, AXIS) / np.maximum(r, .015))
            hs = hue.mean(0) + .5 * hue.min(0) - rough
            ok = (hue.min(0) > .55) & (r.min(0) > .02)
            y = m @ color.LUMA
            d = np.diff(y, axis=0)
            step = np.maximum(d.min(0), (-d).min(0))
            gs = np.where((step > .03) & (r.max(0) < .12), 1 - r.mean(0) * 6 - rough, -9)
            sk = (c @ SKIN) / np.maximum(r, .015)
            ss = np.where((sk.min(0) > .5) & (r.min(0) > .015) & (np.ptp(y, 0) > .15), sk.mean(0) + .5 * sk.min(0) - rough, -9)
            hs = np.where(ok, hs, -9)
            k = np.ones(5) / 5                                 # prefer the middle of a chip to its edge
            hs, gs, ss = (np.convolve(v, k, "same") for v in (hs, gs, ss))
            if hs.max() < 0 or gs.max() < 0 or ss.max() < 0:
                continue
            a = int(hs.argmax())
            far = np.abs(xs - xs[a]) > .5 * p
            hs2 = np.where(far, hs, -9)
            b = int(hs2.argmax())
            g, t = int(gs.argmax()), int(ss.argmax())
            score = hs[a] + hs2[b] + gs[g] + ss[t]
            if hs2[b] < 0 or (best is not None and score <= best[0]):
                continue
            if r[:, a].mean() < r[:, b].mean():
                a, b = b, a
            down = y[0, g] > y[-1, g]
            sd = y[0, t] > y[-1, t]
            cols = [(a, ys), (b, ys), (t, ys if sd else ys[::-1]), (g, ys if down else ys[::-1])]
            best = (score, np.array([[xs[x], yy] for x, col in cols for yy in col], np.float32), p)
    return best


def fit(bgr, quad):
    """Locate the 24 chips inside a rough outline. Returns cells (24 x 4 x 2 image points) or None."""
    q0, best = np.asarray(quad, np.float32), None
    for k in range(4):
        q = np.roll(q0, -k, 0)
        M = _rectify(q)
        r = _fit_one(cv2.warpPerspective(bgr, M, (W, H), flags=cv2.INTER_AREA))
        if r and (best is None or r[0] > best[0]):
            best = (*r, M)
    if best is None:
        return None
    _, pts, p, M = best
    h = 9
    sq = pts[:, None] + np.array([[-h, -h], [h, -h], [h, h], [-h, h]], np.float32)
    return cv2.perspectiveTransform(sq.reshape(1, -1, 2), np.linalg.inv(M)).reshape(24, 4, 2)


def find(bgr):
    """Look for a crowd of flat rectangles, outline it, and check that it reads as this card."""
    h, w = bgr.shape[:2]
    found = []
    for ch in cv2.split(cv2.GaussianBlur(bgr, (3, 3), 0)):
        for lo in (12, 35):
            e = cv2.dilate(cv2.Canny(ch, lo, lo * 2.5), np.ones((3, 3), np.uint8))
            cs, _ = cv2.findContours(cv2.bitwise_not(e), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
            for c in cs:
                area = cv2.contourArea(c)
                if not .00015 * w * h < area < .06 * w * h:
                    continue
                (cx, cy), (rw, rh), _ = r = cv2.minAreaRect(c)
                if min(rw, rh) > 6 and area > .8 * rw * rh and max(rw, rh) < 6 * min(rw, rh):
                    found.append((cx, cy, np.sqrt(area), cv2.boxPoints(r)))
    if len(found) < 12:
        return None
    P = np.array([[a, b] for a, b, _, _ in found])
    size = np.median([f[2] for f in found])
    left, groups = set(range(len(P))), []
    while left:                                                # chips that sit close together belong together
        todo, g = [left.pop()], []
        while todo:
            i = todo.pop()
            g.append(i)
            near = [j for j in left if np.hypot(*(P[i] - P[j])) < 1.5 * (found[i][2] + found[j][2]) / 2 + .8 * size]
            left.difference_update(near)
            todo += near
        groups.append(g)
    for g in sorted(groups, key=len, reverse=True)[:3]:
        if len(g) < 12:
            break
        hull = cv2.convexHull(np.concatenate([found[i][3] for i in g]).astype(np.float32))
        quads = [cv2.boxPoints(cv2.minAreaRect(hull))]
        try:
            quads.insert(0, cv2.approxPolyN(hull, 4).reshape(4, 2).astype(np.float32))
        except (AttributeError, cv2.error):
            pass
        for q in quads:
            q = q[np.argsort(np.arctan2(*(q - q.mean(0)).T[::-1]))]
            cells = fit(bgr, q)
            if cells is not None:
                return q, cells
    return None


class Aim:
    """How to score a picture of the card. mode: natural, half, boxes, or a list of codes to match."""

    def __init__(self, mode):
        self.mode, self.base = mode, None

    def judge(self, m):
        code = m.code
        c = code @ color.YCC.T * 100
        r = np.hypot(*c.T)
        ax = np.vstack([AXIS, AXIS])
        along = (c[:12] * ax).sum(1)
        cross = c[:12, 0] * ax[:, 1] - c[:12, 1] * ax[:, 0]
        m.hue = np.degrees(np.arctan2(cross, along))
        m.reach = along[:6] / (RADIUS * 100)
        m.inside = int((np.abs(c[:6] / 100 - BOXES) <= .025).all(1).sum())
        if not isinstance(self.mode, str):
            t = self.mode
            k = (t[20] @ color.LUMA) / max(code[20] @ color.LUMA, .02)     # cameras may differ in iris
            d = (code * k - t) * 100
            e = d @ color.YCC.T
            w = np.repeat([1.0, 1.0, 1.5, 1.0], 6)
            m.miss = float(np.hypot(*e.T).mean())
            m.res = np.concatenate([e[:, 0] * w, e[:, 1] * w, .15 * d @ color.LUMA])
        else:
            sc = c[12:18, 0] * SKIN[1] - c[12:18, 1] * SKIN[0]
            parts = [cross[:6] * 1.5, cross[6:], [sc.mean() * 2], c[18:, 0], c[18:, 1]]
            if self.mode in ("half", "boxes"):
                parts.append(along[:6] - RADIUS * 100 * (.5 if self.mode == "half" else 1))
            if self.base is not None:
                along0, r0, y0 = self.base
                if self.mode == "natural":
                    parts.append((along - along0) * .4)
                parts += [(r[12:18] - r0[12:18]) * .3, (code @ color.LUMA * 100 - y0) * .15]
            m.res = np.concatenate(parts)
        m.cost = float(m.res @ m.res / 24)
        return m

    def anchor(self, m):
        """Remember the balanced picture so natural saturation and skin strength are kept."""
        c = m.code @ color.YCC.T * 100
        self.base = ((c[:12] * np.vstack([AXIS, AXIS])).sum(1), np.hypot(*c.T), m.code @ color.LUMA * 100)
        return self.judge(m)
