"""Color science: chart reference values, tone curve recovery, Lab and CIEDE2000."""
import numpy as np

PATCHES = ["Dark skin", "Light skin", "Blue sky", "Foliage", "Blue flower", "Bluish green",
           "Orange", "Purplish blue", "Moderate red", "Purple", "Yellow green", "Orange yellow",
           "Blue", "Green", "Red", "Yellow", "Magenta", "Cyan",
           "White", "Neutral 8", "Neutral 6.5", "Neutral 5", "Neutral 3.5", "Black"]
NEUTRALS = np.arange(18, 24)

# X-Rite / Calibrite published CIE L*a*b* (D50, 2 degree) for the 24 patch chart.
LAB_NEW = np.array([
    [37.54, 14.37, 14.92], [64.66, 19.27, 17.5], [49.32, -3.82, -22.54], [43.46, -12.74, 22.72],
    [54.94, 9.61, -24.79], [70.48, -32.26, -0.37], [62.73, 35.83, 56.5], [39.43, 10.75, -45.17],
    [50.57, 48.64, 16.67], [30.1, 22.54, -20.87], [71.77, -24.13, 58.19], [71.51, 18.24, 67.37],
    [28.37, 15.42, -49.8], [54.38, -39.72, 32.27], [42.43, 51.05, 28.62], [81.8, 2.67, 80.41],
    [50.63, 51.28, -14.12], [49.57, -29.71, -28.32], [95.19, -1.03, 2.93], [81.29, -0.57, 0.44],
    [66.89, -0.75, -0.06], [50.76, -0.13, 0.14], [35.63, -0.46, -0.48], [20.64, 0.07, -0.46]])
LAB_OLD = np.array([
    [37.986, 13.555, 14.059], [65.711, 18.13, 17.81], [49.927, -4.88, -21.905], [43.139, -13.095, 21.905],
    [55.112, 8.844, -25.399], [70.719, -33.397, -0.199], [62.661, 36.067, 57.096], [40.02, 10.41, -45.964],
    [51.124, 48.239, 16.248], [30.325, 22.976, -21.587], [72.532, -23.709, 57.255], [71.941, 19.363, 67.857],
    [28.778, 14.179, -50.297], [55.261, -38.342, 31.37], [42.101, 53.378, 28.19], [81.733, 4.039, 79.819],
    [51.935, 49.986, -14.574], [51.038, -28.631, -28.638], [96.539, -0.425, 1.186], [81.257, -0.638, -0.335],
    [66.766, -0.734, -0.504], [50.867, -0.153, -0.27], [35.656, -0.421, -1.231], [20.461, -0.079, -0.973]])

D50 = np.array([0.96422, 1.0, 0.82521])
D65 = np.array([0.95047, 1.0, 1.08883])
RGB2XYZ = np.array([[0.4124564, 0.3575761, 0.1804375],
                    [0.2126729, 0.7151522, 0.0721750],
                    [0.0193339, 0.1191920, 0.9503041]])      # Rec.709 / sRGB primaries, D65
XYZ2RGB = np.linalg.inv(RGB2XYZ)
LUMA = np.array([0.2126, 0.7152, 0.0722])
_BRAD = np.array([[0.8951, 0.2664, -0.1614], [-0.7502, 1.7135, 0.0367], [0.0389, -0.0685, 1.0296]])


def lab_to_xyz(lab, white):
    fy = (lab[..., 0] + 16) / 116
    f = np.stack([fy + lab[..., 1] / 500, fy, fy - lab[..., 2] / 200], -1)
    d = 6 / 29
    return np.where(f > d, f ** 3, 3 * d * d * (f - 4 / 29)) * white


def xyz_to_lab(xyz, white=D65):
    t = xyz / white
    d = 6 / 29
    f = np.where(t > d ** 3, np.cbrt(np.maximum(t, 0)), t / (3 * d * d) + 4 / 29)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def linear_to_lab(rgb):
    return xyz_to_lab(rgb @ RGB2XYZ.T)


def srgb_encode(x):
    x = np.clip(x, 0, 1)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)


def srgb_decode(x):
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def chart_linear(lab_d50):
    s, d = _BRAD @ D50, _BRAD @ D65
    adapt = np.linalg.inv(_BRAD) @ np.diag(d / s) @ _BRAD
    return lab_to_xyz(lab_d50, D50) @ adapt.T @ XYZ2RGB.T


def screen_rgb8():
    """8 bit values painted in the on-screen chart. The greys are exactly neutral."""
    lin = chart_linear(LAB_NEW)
    lin[NEUTRALS] = (lin[NEUTRALS] @ LUMA)[:, None]
    return np.round(srgb_encode(lin) * 255).astype(np.uint8)


BOX_NAMES = ["Yl", "Cy", "G", "Mg", "R", "B"]
BOX_BITS = np.array([[1, 1, 0], [0, 1, 1], [0, 1, 0], [1, 0, 1], [1, 0, 0], [0, 0, 1]], float)
BOX_PATCHES = ([n + " 75%" for n in BOX_NAMES] + [n + " half" for n in BOX_NAMES]
               + ["Light skin", "Dark skin", "Orange", "Blue sky", "Foliage", "Purple"]
               + ["Gray 90%", "Gray 75%", "Gray 55%", "Gray 40%", "Gray 25%", "Gray 10%"])
YCC = np.array([[-0.114572, -0.385428, 0.5], [0.5, -0.454153, -0.045847]])      # Rec.709 Cb, Cr


def boxes_code():
    """Chart whose first row is exactly the 75% bar colors, so it belongs in the vectorscope boxes."""
    full = BOX_BITS * .75
    return np.vstack([full, full / 2 + .375, screen_rgb8()[[1, 0, 6, 2, 3, 9]] / 255.0,
                      np.repeat([[.90], [.75], [.55], [.40], [.25], [.10]], 3, 1)])


def names(kind):
    return BOX_PATCHES if kind == "boxes" else PATCHES


def screen_paint(kind):
    return np.round(boxes_code() * 255).astype(np.uint8) if kind == "boxes" else screen_rgb8()


def scope_targets(kind):
    """Where each patch belongs on a Rec.709 vectorscope (Cb, Cr)."""
    if kind == "boxes":
        code = boxes_code()
    else:
        x = np.clip(reference(kind), 0, None)
        code = np.where(x < .018, 4.5 * x, 1.099 * np.maximum(x, .018) ** .45 - .099)
    return code @ YCC.T


def reference(kind):
    """Linear Rec.709 target for each patch."""
    if kind == "video":
        from . import videocard
        return videocard.reference()
    if kind == "boxes":
        return srgb_decode(boxes_code())
    if kind == "screen":
        return srgb_decode(screen_rgb8() / 255.0)
    return chart_linear(LAB_OLD if kind == "old" else LAB_NEW)


CLIP = 0.985


def linearize(code, ref):
    """Undo the camera's (unknown) gamma using the chart's own grey steps."""
    y = code[NEUTRALS] @ LUMA
    t = (ref[NEUTRALS] @ LUMA) ** (1 / 2.4)
    keep = code[NEUTRALS].max(1) < CLIP
    if keep.sum() >= 4:
        y, t = y[keep], t[keep]
    y, t = y[::-1], t[::-1]                                   # dark -> light
    out = np.interp(code, y, t)
    lo = (t[1] - t[0]) / (y[1] - y[0])
    hi = (t[-1] - t[-2]) / (y[-1] - y[-2])
    out = np.where(code < y[0], t[0] + (code - y[0]) * lo, out)
    out = np.where(code > y[-1], t[-1] + (code - y[-1]) * hi, out)
    return np.maximum(out, 0) ** 2.4


def ciede2000(lab1, lab2):
    L1, a1, b1 = np.moveaxis(lab1, -1, 0)
    L2, a2, b2 = np.moveaxis(lab2, -1, 0)
    cb = (np.hypot(a1, b1) + np.hypot(a2, b2)) / 2
    g = 0.5 * (1 - np.sqrt(cb ** 7 / (cb ** 7 + 25.0 ** 7)))
    a1p, a2p = a1 * (1 + g), a2 * (1 + g)
    c1, c2 = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1 = np.degrees(np.arctan2(b1, a1p)) % 360
    h2 = np.degrees(np.arctan2(b2, a2p)) % 360
    dh = h2 - h1
    dh = np.where(dh > 180, dh - 360, np.where(dh < -180, dh + 360, dh))
    dh = np.where(c1 * c2 == 0, 0, dh)
    dH = 2 * np.sqrt(c1 * c2) * np.sin(np.radians(dh) / 2)
    Lb, Cb = (L1 + L2) / 2, (c1 + c2) / 2
    hs = h1 + h2
    hb = np.where(np.abs(h1 - h2) <= 180, hs / 2, np.where(hs < 360, (hs + 360) / 2, (hs - 360) / 2))
    hb = np.where(c1 * c2 == 0, hs, hb)
    T = (1 - 0.17 * np.cos(np.radians(hb - 30)) + 0.24 * np.cos(np.radians(2 * hb))
         + 0.32 * np.cos(np.radians(3 * hb + 6)) - 0.20 * np.cos(np.radians(4 * hb - 63)))
    sl = 1 + 0.015 * (Lb - 50) ** 2 / np.sqrt(20 + (Lb - 50) ** 2)
    sc, sh = 1 + 0.045 * Cb, 1 + 0.015 * Cb * T
    rt = (-2 * np.sqrt(Cb ** 7 / (Cb ** 7 + 25.0 ** 7))
          * np.sin(np.radians(60 * np.exp(-((hb - 275) / 25) ** 2))))
    dl, dc = (L2 - L1) / sl, (c2 - c1) / sc
    return np.sqrt(np.maximum(dl ** 2 + dc ** 2 + (dH / sh) ** 2 + rt * dc * dH / sh, 0))
