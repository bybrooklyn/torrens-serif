"""
Additions on top of the Fraunces recipe in build.py.

Fraunces stops at the Latin alphabet, its accents, figures and the usual punctuation. This module
adds the pieces a finished text family is expected to have, and fixes the kerning around the
letters build.py redraws. Nothing here is drawn freehand: every new glyph is made from outlines
that are already in the font, so it carries the same weight, softness and proportions.

  * Superior figures 5 6 7 8 9. Fraunces draws only 0 1 2 3 4 as superiors. The missing five are
    the lining figures taken from a heavier point on the weight axis, scaled and lightly
    emboldened. The scale, the weight and the emboldening are fitted, per master, to the five
    superiors Fraunces did draw, so the new ones sit with them (the fit is checked on every build).
  * Inferior figures, denominators, and the vulgar fractions Unicode has (1/3, 5/8, 1/10 ...),
    assembled from the superiors exactly the way Fraunces assembles 1/2, 1/4 and 3/4.
  * OpenType features: frac (type 3/8 and get a real fraction), numr, dnom, sups, sinf, subs and
    tnum (tabular figures, all the width of the widest figure, for columns of numbers).
  * Figure dash, horizontal bar, non-breaking hyphen and the italic's missing U+2010 hyphen.
  * Arrows, lozenge, increment, radical and infinity, built from round-ended strokes the weight of
    the font's own plus sign, so they share its soft ends at every weight.
  * Kerning that follows the redrawn J, j and f. Fraunces' kerning was made for Fraunces' shapes.
    build.py moves those letters' hooks and changes their widths, so pairs such as "YJ", "(j" and
    "f)" drifted: some opened up, some now touch. For every pair that involves a redrawn letter,
    the closest gap between the two letters is measured before and after the redraw, at Thin,
    Regular and Black, and a correction is added so it is the gap Fraunces designed.

Everything is done on the variable font's three masters (Thin, Regular, Black), so it all
interpolates across the weight axis. The static fonts are cut from the result as before.
"""
from __future__ import annotations

import io
import math
import unicodedata

from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.otlLib import builder as otl
from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables import otTables as ot
from fontTools.ttLib.tables import ttProgram
from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent, GlyphCoordinates
from fontTools.ttLib.tables.TupleVariation import TupleVariation
from fontTools.varLib.builder import buildVarData

# --------------------------------------------------------------------------- knobs
INFERIOR_DROP = 180           # how far inferior figures (H₂O) hang below the baseline, in font units
KERN_THRESHOLD = 10           # corrections smaller than this at every weight are left out
KERN_STEP = 2                 # corrections are rounded to this many units

MASTERS = ("thin", "regular", "black")
LOCATION = {"thin": 100, "regular": 400, "black": 900}
PEAK = {"thin": -1.0, "black": 1.0}
FIGURES = ["uni%04X" % (0x30 + i) for i in range(10)]
SUPERIOR_CP = [0x2070, 0xB9, 0xB2, 0xB3, 0x2074, 0x2075, 0x2076, 0x2077, 0x2078, 0x2079]
INFERIOR_CP = [0x2080 + i for i in range(10)]
FRACTIONS = {0x2150: "17", 0x2151: "19", 0x2152: "1/10", 0x2153: "13", 0x2154: "23", 0x2155: "15",
             0x2156: "25", 0x2157: "35", 0x2158: "45", 0x2159: "16", 0x215A: "56", 0x215B: "18",
             0x215C: "38", 0x215D: "58", 0x215E: "78", 0x2189: "03"}


# --------------------------------------------------------------------------- outline geometry
class _Edges(BasePen):
    """Flattens an outline into straight edges (x0, y0, x1, y1) for measuring."""

    def __init__(self, glyphSet=None, steps=8):
        super().__init__(glyphSet)
        self.edges, self.steps, self._start = [], steps, None

    def _moveTo(self, p):
        self._start = p

    def _lineTo(self, p):
        a = self._getCurrentPoint()
        if a != p:
            self.edges.append((a[0], a[1], p[0], p[1]))

    def _qCurveToOne(self, c, p):
        a = self._getCurrentPoint()
        prev = a
        for i in range(1, self.steps + 1):
            t = i / self.steps
            q = ((1 - t) ** 2 * a[0] + 2 * (1 - t) * t * c[0] + t * t * p[0],
                 (1 - t) ** 2 * a[1] + 2 * (1 - t) * t * c[1] + t * t * p[1])
            self.edges.append((prev[0], prev[1], q[0], q[1]))
            prev = q

    def _curveToOne(self, c1, c2, p):
        a = self._getCurrentPoint()
        prev = a
        for i in range(1, self.steps + 1):
            t, u = i / self.steps, 1 - i / self.steps
            q = (u ** 3 * a[0] + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t ** 3 * p[0],
                 u ** 3 * a[1] + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t ** 3 * p[1])
            self.edges.append((prev[0], prev[1], q[0], q[1]))
            prev = q

    def _closePath(self):
        a = self._getCurrentPoint()
        if self._start is not None and a != self._start:
            self.edges.append((a[0], a[1], self._start[0], self._start[1]))


def draw_points(pen, pts, on, ends) -> None:
    """Draw raw TrueType contours (points, on-curve flags, contour ends) into a pen."""
    start = 0
    for end in ends:
        c = list(zip(pts[start:end + 1], on[start:end + 1]))
        start = end + 1
        k = next((i for i, (_, o) in enumerate(c) if o), None)
        if k is None:
            pen.qCurveTo(*[p for p, _ in c], None)
            pen.closePath()
            continue
        c = c[k:] + c[:k]
        pen.moveTo(c[0][0])
        buf = []
        for p, o in c[1:] + [c[0]]:
            if o:
                pen.qCurveTo(*buf, p) if buf else pen.lineTo(p)
                buf = []
            else:
                buf.append(p)
        pen.closePath()


def edges_of_points(pts, on, ends):
    pen = _Edges()
    draw_points(pen, pts, on, ends)
    return pen.edges


def crossings(edges, y):
    """x positions where a horizontal line at y crosses the outline, with winding direction."""
    out = []
    for x0, y0, x1, y1 in edges:
        if (y0 <= y < y1) or (y1 <= y < y0):
            out.append((x0 + (y - y0) * (x1 - x0) / (y1 - y0), 1 if y1 > y0 else -1))
    return sorted(out)


def ink_runs(edges, y):
    """Filled spans along y = const, by the non-zero rule (variable outlines overlap)."""
    runs, wind, begin = [], 0, None
    for x, d in crossings(edges, y):
        before, wind = wind, wind + d
        if before == 0 and wind != 0:
            begin = x
        elif before != 0 and wind == 0:
            runs.append((begin, x))
    return runs


def transpose(edges):
    return [(y0, x0, y1, x1) for x0, y0, x1, y1 in edges]


def bounds(edges):
    xs = [e[0] for e in edges] + [e[2] for e in edges]
    ys = [e[1] for e in edges] + [e[3] for e in edges]
    return min(xs), min(ys), max(xs), max(ys)


def measure(edges):
    """Height, width, the thickest vertical stem at mid-height, the thinnest stroke on the vertical centre line."""
    x0, y0, x1, y1 = bounds(edges)
    across = ink_runs(edges, (y0 + y1) / 2 + 0.5)
    down = ink_runs(transpose(edges), (x0 + x1) / 2 + 0.5)
    return dict(H=y1 - y0, W=x1 - x0,
                v=max((b - a for a, b in across), default=0),
                h=min((b - a for a, b in down), default=0))


class Profiles:
    """Left and right edge of each glyph's ink, sampled every STEP units of height, per master."""
    STEP = 10

    def __init__(self, font: TTFont):
        self.sets = {m: font.getGlyphSet(location={"wght": LOCATION[m]}) for m in MASTERS}
        self.cache = {}

    def get(self, name, master):
        key = (name, master)
        if key not in self.cache:
            gs = self.sets[master]
            pen = _Edges(gs, steps=6)
            gs[name].draw(pen)
            rows = {}
            for x0, y0, x1, y1 in pen.edges:
                lo, hi = min(y0, y1), max(y0, y1)
                if hi == lo:
                    continue
                for k in range(math.ceil(lo / self.STEP), math.floor(hi / self.STEP) + 1):
                    y = k * self.STEP
                    if y == hi:
                        continue
                    x = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
                    a, b = rows.get(k, (x, x))
                    rows[k] = (min(a, x), max(b, x))
            self.cache[key] = (rows, gs[name].width)
        return self.cache[key]

    def gap(self, left, right, master):
        """Closest horizontal distance between two glyphs set side by side, without kerning."""
        (lrows, adv), (rrows, _) = self.get(left, master), self.get(right, master)
        common = lrows.keys() & rrows.keys()
        if not common:
            return None
        return min(adv - lrows[k][1] + rrows[k][0] for k in common)


# --------------------------------------------------------------------------- reading and writing glyphs
def masters_of(font, name):
    """Simple glyph outline at Thin/Regular/Black: ({master: points}, on-curve flags, contour ends, {master: advance})."""
    glyf, gvar = font["glyf"], font["gvar"]
    glyph = glyf[name]
    if glyph.isComposite():
        raise ValueError(f"{name} is a composite")
    coords, ctrl = glyf._getCoordinatesAndControls(name, font["hmtx"].metrics)
    n = len(coords) - 4
    base = [(float(x), float(y)) for x, y in coords[:n]]
    pts, adv = {"regular": base}, {"regular": font["hmtx"][name][0]}
    for tv in gvar.variations.get(name, []):
        if None in tv.coordinates:                          # work on a copy: inferring deltas in place would leave floats
            tv = TupleVariation(dict(tv.axes), list(tv.coordinates))
            tv.calcInferredDeltas(coords, ctrl.endPts)
        m = "thin" if tv.axes["wght"][1] < 0 else "black"
        d = [c or (0, 0) for c in tv.coordinates]
        pts[m] = [(x + dx, y + dy) for (x, y), (dx, dy) in zip(base, d[:n])]
        adv[m] = adv["regular"] + d[n + 1][0] - d[n][0]
    for m in ("thin", "black"):
        pts.setdefault(m, base)
        adv.setdefault(m, adv["regular"])
    on = [f & 1 for f in glyph.flags]
    return pts, on, list(glyph.endPtsOfContours), adv


def advance(font, name, master):
    return font.getGlyphSet(location={"wght": LOCATION[master]})[name].width


def blend(pts, n):
    """Points at normalized weight n: -1 Thin, 0 Regular, 1 Black."""
    other = pts["black"] if n >= 0 else pts["thin"]
    t = abs(n)
    return [(r[0] + t * (o[0] - r[0]), r[1] + t * (o[1] - r[1])) for r, o in zip(pts["regular"], other)]


def _register(font, name, unicode=None):
    order = font.getGlyphOrder()
    if name not in order:
        order = order + [name]
        font.setGlyphOrder(order)
        font["glyf"].setGlyphOrder(order)
    if unicode is not None:
        for table in font["cmap"].tables:
            if table.isUnicode() and (unicode <= 0xFFFF or table.format in (12, 13)):
                table.cmap[unicode] = name


def map_unicode(font, cp, name):
    """Point an extra code point at an existing glyph (e.g. U+2011 at the hyphen)."""
    if cp not in font.getBestCmap():
        _register(font, name, cp)


def add_simple(font, name, pts, on, ends, adv, unicode=None):
    """Write a simple glyph from {master: points} and {master: advance}."""
    _register(font, name, unicode)
    glyph = Glyph()
    glyph.numberOfContours = len(ends)
    glyph.coordinates = GlyphCoordinates([(round(x), round(y)) for x, y in pts["regular"]])
    glyph.flags = bytearray(on)
    glyph.endPtsOfContours = list(ends)
    glyph.program = ttProgram.Program()
    glyph.program.fromBytecode(b"")
    font["glyf"][name] = glyph
    glyph.recalcBounds(font["glyf"])
    font["hmtx"][name] = (round(adv["regular"]), glyph.xMin)
    reg = [(round(x), round(y)) for x, y in pts["regular"]]
    font["gvar"].variations[name] = [
        TupleVariation({"wght": (min(0, PEAK[m]), PEAK[m], max(0, PEAK[m]))},
                       [(round(x) - rx, round(y) - ry) for (x, y), (rx, ry) in zip(pts[m], reg)]
                       + [(0, 0), (round(adv[m]) - round(adv["regular"]), 0), (0, 0), (0, 0)])
        for m in ("thin", "black")]


def add_composite(font, name, parts, adv, unicode=None):
    """Write a composite glyph. parts = [(component name, {master: (x, y)})], adv = {master: advance}."""
    _register(font, name, unicode)
    glyph = Glyph()
    glyph.numberOfContours = -1
    glyph.components = []
    for comp, offset in parts:
        c = GlyphComponent()
        c.glyphName = comp
        c.x, c.y = (round(v) for v in offset["regular"])
        c.flags = 0x4                                       # ROUND_XY_TO_GRID, as the source's composites
        glyph.components.append(c)
    font["glyf"][name] = glyph
    glyph.recalcBounds(font["glyf"])
    font["hmtx"][name] = (round(adv["regular"]), glyph.xMin)
    font["gvar"].variations[name] = [
        TupleVariation({"wght": (min(0, PEAK[m]), PEAK[m], max(0, PEAK[m]))},
                       [(round(o[m][0]) - round(o["regular"][0]), round(o[m][1]) - round(o["regular"][1]))
                        for _, o in parts]
                       + [(0, 0), (round(adv[m]) - round(adv["regular"]), 0), (0, 0), (0, 0)])
        for m in ("thin", "black")]


# --------------------------------------------------------------------------- superiors
def embolden(pts, ends, ex, ey):
    """Grow (or shrink) an outline by ex sideways and ey up/down on every side, keeping its points (FreeType's method)."""
    out = list(pts)
    start = 0
    for end in ends:
        idx = list(range(start, end + 1))
        start = end + 1
        n = len(idx)
        for j, i in enumerate(idx):
            p = pts[i]
            k = 1
            while k < n and pts[idx[(j - k) % n]] == p:
                k += 1
            pp = pts[idx[(j - k) % n]]
            k = 1
            while k < n and pts[idx[(j + k) % n]] == p:
                k += 1
            pn = pts[idx[(j + k) % n]]
            ix, iy = p[0] - pp[0], p[1] - pp[1]
            length = math.hypot(ix, iy) or 1
            ix, iy = ix / length, iy / length
            ox, oy = pn[0] - p[0], pn[1] - p[1]
            length = math.hypot(ox, oy) or 1
            ox, oy = ox / length, oy / length
            d = ix * ox + iy * oy
            if d <= -0.9375:                                # a hairpin: leave it
                continue
            d += 1
            sx, sy = -(iy + oy), ix + ox                    # outward for clockwise (TrueType) contours
            q = -(ox * iy - oy * ix)
            ax, ay = abs(ex), abs(ey)
            lim = min(ax, ay)
            sx = sx * ax / d if (ax * q <= lim * d or q == 0) else sx * lim / q
            sy = sy * ay / d if (ay * q <= lim * d or q == 0) else sy * lim / q
            out[i] = (p[0] + math.copysign(1, ex) * sx, p[1] + math.copysign(1, ey) * sy)
    return out


def _lstsq(xs, ys):
    """Fit ys = a * xs + b."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    a = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    b = my - a * mx
    err = sum(((a * x + b - y) / max(abs(y), 1.0)) ** 2 for x, y in zip(xs, ys))
    return a, b, err


def fit_superiors(font, cmap, italic=False):
    """
    Find, for each master, how Fraunces' superiors relate to its lining figures: which point on the
    weight axis they are drawn from (n), the scale (sx, sy) and the extra weight (ex, ey), and where
    they sit (base) and how they are spaced (sb_a, sb_c). Fitted on the five superiors Fraunces has.
    The italic's superiors lean, so their boxes say little about their spacing: there the side bearings
    are the scaled lining figure's plus one fitted constant (sb_a = 1).
    """
    drawn = range(5)
    sup = {i: masters_of(font, cmap[SUPERIOR_CP[i]]) for i in drawn}
    fig = {i: masters_of(font, FIGURES[i]) for i in drawn}
    n_of = {"thin": -1.0, "regular": 0.0, "black": 1.0}
    fit = {}
    for m in MASTERS:
        target = {i: measure(edges_of_points(sup[i][0][m], sup[i][1], sup[i][2])) for i in drawn}
        best = None
        for step in range(-20, 21):
            n = step / 20
            src = {i: measure(edges_of_points(blend(fig[i][0], n), fig[i][1], fig[i][2])) for i in drawn}
            sx, bx, ex_err = _lstsq([v for i in drawn for v in (src[i]["W"], src[i]["v"])],
                                    [v for i in drawn for v in (target[i]["W"], target[i]["v"])])
            ys_src = [src[i]["H"] for i in drawn] + [src[i]["h"] for i in (0, 2, 3)]
            ys_tgt = [target[i]["H"] for i in drawn] + [target[i]["h"] for i in (0, 2, 3)]
            sy, by, ey_err = _lstsq(ys_src, ys_tgt)
            if best is None or ex_err + ey_err < best[0]:
                best = (ex_err + ey_err, n, sx, bx / 2, sy, by / 2)
        _, n, sx, ex, sy, ey = best
        base, sbx, sby = [], [], []
        for i in drawn:
            s_pts = sup[i][0][m]
            f_pts = blend(fig[i][0], n)
            f_adv = fig[i][3]["regular"] + abs(n) * (fig[i][3]["black" if n >= 0 else "thin"] - fig[i][3]["regular"])
            sb_ = bounds(edges_of_points(s_pts, sup[i][1], sup[i][2]))
            fb_ = bounds(edges_of_points(f_pts, fig[i][1], fig[i][2]))
            base.append(sb_[1] - sy * fb_[1])
            sbx += [sx * fb_[0], sx * (f_adv - fb_[2])]
            sby += [sb_[0], sup[i][3][m] - sb_[2]]
        if italic:
            sb_a, sb_c = 1.0, sum(b - a for a, b in zip(sbx, sby)) / len(sbx)
        else:
            sb_a, sb_c, _ = _lstsq(sbx, sby)
        fit[m] = dict(n=n, sx=sx, ex=ex, sy=sy, ey=ey, base=sum(base) / len(base), sb_a=sb_a, sb_c=sb_c)
    return fit


def make_superior(font, digit, fit):
    """A superior figure from the lining figure, by the fitted recipe. Returns (points, on, ends, advance) per master."""
    pts, on, ends, adv = masters_of(font, FIGURES[digit])
    out, advs = {}, {}
    for m in MASTERS:
        F = fit[m]
        n = F["n"]
        src = blend(pts, n)
        src_adv = adv["regular"] + abs(n) * (adv["black" if n >= 0 else "thin"] - adv["regular"])
        b = bounds(edges_of_points(src, on, ends))
        scaled = embolden([(F["sx"] * x, F["sy"] * y) for x, y in src], ends, F["ex"], F["ey"])
        sb = bounds(edges_of_points(scaled, on, ends))
        lsb = F["sb_a"] * F["sx"] * b[0] + F["sb_c"]
        rsb = F["sb_a"] * F["sx"] * (src_adv - b[2]) + F["sb_c"]
        dx = lsb - sb[0]
        out[m] = [(x + dx, y + F["base"]) for x, y in scaled]
        advs[m] = lsb + (sb[2] - sb[0]) + rsb
    return out, on, ends, advs


def check_superiors(font, cmap, fit) -> None:
    """Rebuild Fraunces' own superiors with the recipe and say how far off they come out."""
    worst = {"height": (0.0, ""), "advance": (0.0, "")}
    for i in range(5):
        real = masters_of(font, cmap[SUPERIOR_CP[i]])
        made = make_superior(font, i, fit)
        for m in MASTERS:
            a = measure(edges_of_points(made[0][m], made[1], made[2]))
            b = measure(edges_of_points(real[0][m], real[1], real[2]))
            for k, off in (("height", abs(a["H"] / b["H"] - 1)), ("advance", abs(made[3][m] - real[3][m]) / real[3][m])):
                if off > worst[k][0]:
                    worst[k] = (off, f"{i} at {m}")
    (h, hw), (w, ww) = worst["height"], worst["advance"]
    flag = "" if h < 0.05 and w < 0.2 else "   ! larger than expected; look at the proofs"
    print(f"  superiors: the recipe rebuilds Fraunces' own 0-4 within {h:.1%} in height ({hw}) "
          f"and {w:.1%} in advance ({ww}){flag}")


# --------------------------------------------------------------------------- strokes for symbols
def _capsule(a, b, r):
    """A stroke from a to b with round ends of radius r, as one clockwise contour of quadratic curves."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length
    theta = math.atan2(ux, -uy)                             # direction of the left-hand normal (-uy, ux)
    pts, on = [], []
    far = r / math.cos(math.radians(22.5))
    for centre, start in ((b, theta), (a, theta - math.pi)):
        for k in range(5):
            ang = start - k * math.pi / 4
            pts.append((centre[0] + r * math.cos(ang), centre[1] + r * math.sin(ang)))
            on.append(1)
            if k < 4:
                ang2 = ang - math.pi / 8
                pts.append((centre[0] + far * math.cos(ang2), centre[1] + far * math.sin(ang2)))
                on.append(0)
    area = sum(pts[i][0] * pts[i - 1][1] - pts[i - 1][0] * pts[i][1] for i in range(len(pts)))
    if area < 0:                                            # make it clockwise, like TrueType outer contours
        pts.reverse()
        on.reverse()
    return pts, on


def _ring(c, rx, ry, t):
    """An elliptical ring of stroke t: outer contour clockwise, inner counter-clockwise."""
    contours = []
    for (ax, ay), clockwise in (((rx + t / 2, ry + t / 2), True), ((rx - t / 2, ry - t / 2), False)):
        pts, on = [], []
        far = 1 / math.cos(math.radians(22.5))
        for k in range(8):
            ang = k * math.pi / 4 * (-1 if clockwise else 1)
            pts.append((c[0] + ax * math.cos(ang), c[1] + ay * math.sin(ang)))
            on.append(1)
            ang2 = ang + (math.pi / 8) * (-1 if clockwise else 1)
            pts.append((c[0] + ax * far * math.cos(ang2), c[1] + ay * far * math.sin(ang2)))
            on.append(0)
        contours.append((pts, on))
    return contours


def _assemble(contours):
    pts, on, ends = [], [], []
    for p, o in contours:
        pts += p
        on += o
        ends.append(len(pts) - 1)
    return pts, on, ends


def stroke_metrics(font, cmap):
    """The plus sign's two stroke weights, its centre height and its side bearings, per master."""
    plus = masters_of(font, cmap[0x2B])
    out = {}
    for m in MASTERS:
        e = edges_of_points(plus[0][m], plus[1], plus[2])
        x0, y0, x1, y1 = bounds(e)
        bar = ink_runs(transpose(e), x0 + (x1 - x0) * 0.15)    # only the horizontal bar out here
        stem = ink_runs(e, y0 + (y1 - y0) * 0.85)              # only the vertical bar up here
        out[m] = dict(th=bar[0][1] - bar[0][0], tv=stem[0][1] - stem[0][0], axis=(y0 + y1) / 2,
                      width=x1 - x0, lsb=x0, rsb=plus[3][m] - x1)
    return out


SLANT = 0.0                                                # set per font in add_symbols (italic angle)


def _symbol(font, name, cp, shape, sm):
    """shape(master metrics) -> list of contours; writes the glyph with the plus sign's side bearings."""
    pts, advs, on, ends = {}, {}, None, None
    for m in MASTERS:
        contours = shape(sm[m])
        p, o, e = _assemble(contours)
        if SLANT:
            axis = sm[m]["axis"]
            p = [(x + (y - axis) * SLANT, y) for x, y in p]
        if on is not None and (o != on or e != ends):
            raise ValueError(f"{name}: masters are not compatible")
        on, ends = o, e
        b = bounds(edges_of_points(p, o, e))
        shift = sm[m]["lsb"] - b[0]
        pts[m] = [(x + shift, y) for x, y in p]
        advs[m] = sm[m]["lsb"] + (b[2] - b[0]) + sm[m]["rsb"]
    add_simple(font, name, pts, on, ends, advs, cp)


def add_symbols(font, cmap, italic_angle):
    global SLANT
    SLANT = math.tan(math.radians(-italic_angle)) if italic_angle else 0.0
    sm = stroke_metrics(font, cmap)

    def arrow(s, heads=(True, False), angle=0.0, length=1.3):
        """A horizontal arrow (pointing right), heads at the right/left end, rotated by angle (degrees)."""
        span = s["width"] * length / 2
        arm = s["width"] * 0.4
        ta = (s["th"] + s["tv"]) / 2                       # diagonal strokes: between the two weights
        c = (0.0, s["axis"])
        tip_r, tip_l = (span - s["th"] / 2, 0.0), (-span + s["th"] / 2, 0.0)
        rot = math.radians(angle)
        shaft = (s["th"] * abs(math.cos(rot)) + s["tv"] * abs(math.sin(rot))) / 2
        parts = [((tip_l[0], 0), (tip_r[0], 0), shaft)]
        for tip, sign, on_ in ((tip_r, -1, heads[0]), (tip_l, 1, heads[1])):
            if on_:
                for up in (1, -1):
                    end = (tip[0] + sign * arm * math.cos(math.radians(45)), up * arm * math.sin(math.radians(45)))
                    parts.append((end, tip, ta / 2))
        out = []
        for a, b, r in parts:
            ra = (c[0] + a[0] * math.cos(rot) - a[1] * math.sin(rot), c[1] + a[0] * math.sin(rot) + a[1] * math.cos(rot))
            rb = (c[0] + b[0] * math.cos(rot) - b[1] * math.sin(rot), c[1] + b[0] * math.sin(rot) + b[1] * math.cos(rot))
            out.append(_capsule(ra, rb, r))
        return out

    arrows = {0x2192: ((True, False), 0), 0x2190: ((True, False), 180), 0x2191: ((True, False), 90),
              0x2193: ((True, False), 270), 0x2194: ((True, True), 0), 0x2195: ((True, True), 90),
              0x2197: ((True, False), 45), 0x2196: ((True, False), 135), 0x2199: ((True, False), 225),
              0x2198: ((True, False), 315)}
    for cp, (heads, angle) in arrows.items():
        length = 1.3 if angle % 90 == 0 else 1.1
        _symbol(font, "uni%04X" % cp, cp, lambda s, h=heads, a=angle, ln=length: arrow(s, h, a, ln), sm)

    cap = font["OS/2"].sCapHeight

    def lozenge(s):
        w, h = cap * 0.62, cap * 1.0
        top, bot = (w / 2, h), (w / 2, 0)
        left, right = (0, h / 2), (w, h / 2)
        r = (s["th"] + s["tv"]) / 4
        return [_capsule(bot, right, r), _capsule(right, top, r), _capsule(top, left, r), _capsule(left, bot, r)]

    def increment(s):
        w, h = cap * 0.92, cap
        r = (s["th"] + s["tv"]) / 4
        a, b, t = (s["th"] / 2, s["th"] / 2), (w - s["th"] / 2, s["th"] / 2), (w / 2, h - r)
        return [_capsule(a, b, s["th"] / 2), _capsule(b, t, r), _capsule(t, a, r)]

    def radical(s):
        r = (s["th"] + s["tv"]) / 4
        top = cap + 180
        p0, p1, p2 = (0, cap * 0.42), (cap * 0.14, cap * 0.5), (cap * 0.42, -60 + r)
        p3, p4 = (cap * 0.78, top - s["th"] / 2), (cap * 1.08, top - s["th"] / 2)
        return [_capsule(p0, p1, r), _capsule(p1, p2, r), _capsule(p2, p3, r), _capsule(p3, p4, s["th"] / 2)]

    def infinity(s):
        x_height = font["OS/2"].sxHeight
        rx, ry = x_height * 0.36, x_height * 0.27
        t = (s["th"] + s["tv"]) / 2
        return _ring((-rx + t / 4, s["axis"]), rx, ry, t) + _ring((rx - t / 4, s["axis"]), rx, ry, t)

    _symbol(font, "uni25CA", 0x25CA, lozenge, sm)
    _symbol(font, "uni2206", 0x2206, increment, sm)
    _symbol(font, "uni221A", 0x221A, radical, sm)
    _symbol(font, "uni221E", 0x221E, infinity, sm)


# --------------------------------------------------------------------------- figures, fractions, dashes
def _ink(font, name, master, profiles):
    rows, adv = profiles.get(name, master)
    xs = [v for r in rows.values() for v in r]
    ys = [k * Profiles.STEP for k in rows]
    return min(xs), min(ys), max(xs), max(ys), adv


def add_figures_and_fractions(font, cmap, italic_angle=0.0):
    fit = fit_superiors(font, cmap, italic=bool(italic_angle))
    lean = math.tan(math.radians(-italic_angle))     # x per unit of y along the italic's slant
    check_superiors(font, cmap, fit)
    for digit in range(5, 10):
        pts, on, ends, adv = make_superior(font, digit, fit)
        add_simple(font, "uni%04X" % SUPERIOR_CP[digit], pts, on, ends, adv, SUPERIOR_CP[digit])
    cmap = font.getBestCmap()
    sups = [cmap[cp] for cp in SUPERIOR_CP]
    sup_adv = {s: {m: advance(font, s, m) for m in MASTERS} for s in sups}

    # inferiors hang below the baseline; denominators stand on it
    for digit, sup in enumerate(sups):
        # moved down along the slant, so an italic inferior leans on the same line as its neighbours
        dy = {m: -fit[m]["base"] - INFERIOR_DROP for m in MASTERS}
        drop = {m: (dy[m] * lean, dy[m]) for m in MASTERS}
        add_composite(font, "uni%04X" % INFERIOR_CP[digit], [(sup, drop)], sup_adv[sup], INFERIOR_CP[digit])
        down = {m: (-fit[m]["base"] * lean, -fit[m]["base"]) for m in MASTERS}
        add_composite(font, FIGURES[digit] + ".dnom", [(sup, down)], sup_adv[sup])

    # vulgar fractions, spaced like Fraunces' own 1/2, 1/4 and 3/4
    profiles = Profiles(font)
    slash = cmap[0x2044]
    model = {}
    for m in MASTERS:
        g1, g2, lead, tail = [], [], [], []
        for cp in (0xBD, 0xBC, 0xBE):
            comps = font["glyf"][cmap[cp]].components
            num = next(c for c in comps if c.y == 0 and c.glyphName != slash)
            den = next(c for c in comps if c.y < -100)
            gs = profiles.sets[m]
            # positions at this master: read the composite's offsets through its variation deltas
            offs = {c.glyphName: [c.x, c.y] for c in comps}
            for tv in font["gvar"].variations[cmap[cp]]:
                if m != "regular" and ("thin" if tv.axes["wght"][1] < 0 else "black") == m:
                    for c, d in zip(comps, tv.coordinates):
                        if d:
                            offs[c.glyphName][0] += d[0]
                            offs[c.glyphName][1] += d[1]
            nx, sx_, dx = offs[num.glyphName][0], offs[slash][0], offs[den.glyphName][0]
            n_ink = _ink(font, num.glyphName, m, profiles)
            d_ink = _ink(font, den.glyphName, m, profiles)
            lead.append(nx + n_ink[0])
            g1.append(_pair_gap(profiles, num.glyphName, slash, m, sx_ - nx, 0, offs[slash][1]))
            den_y = offs[den.glyphName][1]
            g2.append(_pair_gap(profiles, slash, den.glyphName, m, dx - sx_, offs[slash][1], den_y))
            tail.append(gs[cmap[cp]].width - (dx + d_ink[2]))
        model[m] = dict(g1=sum(g1) / 3, g2=sum(g2) / 3, lead=sum(lead) / 3, tail=sum(tail) / 3)

    for cp, spec in FRACTIONS.items():
        num_d, den_d = (spec.split("/") if "/" in spec else (spec[0], spec[1]))
        nums = [sups[int(ch)] for ch in num_d]
        dens = [sups[int(ch)] for ch in den_d]
        parts = {}
        advs = {}
        for m in MASTERS:
            M = model[m]
            drop = -fit[m]["base"]
            x = M["lead"] - _ink(font, nums[0], m, profiles)[0]
            placed = []
            for g in nums:
                placed.append((g, (x, 0)))
                x += sup_adv[g][m]
            last_num, last_x = placed[-1]
            sx_ = last_x[0] + _place_after(profiles, last_num, slash, m, M["g1"], 0, 0)
            placed.append((slash, (sx_, 0)))
            dx = sx_ + _place_after(profiles, slash, dens[0], m, M["g2"], 0, drop)
            for g in dens:
                placed.append((g, (dx, drop)))
                dx += sup_adv[g][m]
            last_den, last_dx = placed[-1]
            end = last_dx[0] + _ink(font, last_den, m, profiles)[2] + M["tail"]
            for i, (g, off) in enumerate(placed):
                parts.setdefault(i, (g, {}))[1][m] = off
            advs[m] = end
        add_composite(font, "uni%04X" % cp, [parts[i] for i in sorted(parts)], advs, cp)

    # tabular figures: every figure centred in the width of the widest
    widest = {m: max(advance(font, f, m) for f in FIGURES) for m in MASTERS}
    for f in FIGURES:
        a = {m: advance(font, f, m) for m in MASTERS}
        add_composite(font, f + ".tf", [(f, {m: ((widest[m] - a[m]) / 2, 0) for m in MASTERS})], widest)

    # dashes
    en = cmap[0x2013]
    en_adv = {m: advance(font, en, m) for m in MASTERS}
    add_composite(font, "uni2012", [(en, {m: ((widest[m] - en_adv[m]) / 2, 0) for m in MASTERS})], widest, 0x2012)
    hyphen = cmap.get(0x2010) or cmap[0xAD]
    map_unicode(font, 0x2010, hyphen)
    map_unicode(font, 0x2011, hyphen)
    map_unicode(font, 0x2015, cmap[0x2014])

    return fit


def _pair_gap(profiles, left, right, master, dx, ly, ry):
    """Closest gap between `left` at (0, ly) and `right` at (dx, ry)."""
    (lr, _), (rr, _) = profiles.get(left, master), profiles.get(right, master)
    step = Profiles.STEP
    shift_l, shift_r = round(ly / step), round(ry / step)
    common = {k + shift_l for k in lr} & {k + shift_r for k in rr}
    if not common:
        return 0
    return min(dx + rr[k - shift_r][0] - lr[k - shift_l][1] for k in common)


def _place_after(profiles, left, right, master, gap, ly, ry):
    """Offset for `right` so that it sits `gap` from `left`."""
    return gap - _pair_gap(profiles, left, right, master, 0, ly, ry)


# --------------------------------------------------------------------------- features
def merge_features(font, fea_text: str) -> None:
    """Compile GSUB feature code on its own and add its lookups and features to the font's GSUB."""
    scratch = TTFont()
    scratch.setGlyphOrder(font.getGlyphOrder())
    addOpenTypeFeaturesFromString(scratch, fea_text, tables=["GSUB"])
    new = scratch["GSUB"].table
    gsub = font["GSUB"].table
    offset = len(gsub.LookupList.Lookup)

    def shift_records(obj):
        if isinstance(obj, list):
            for o in obj:
                shift_records(o)
            return
        if not hasattr(obj, "__dict__"):
            return
        for key, val in vars(obj).items():
            if key in ("SubstLookupRecord", "LookupRecord"):
                for rec in val:
                    rec.LookupListIndex += offset
            elif isinstance(val, (list, ot.BaseTable)):
                shift_records(val)

    for lookup in new.LookupList.Lookup:
        shift_records(lookup)
        gsub.LookupList.Lookup.append(lookup)
    gsub.LookupList.LookupCount = len(gsub.LookupList.Lookup)

    records = gsub.FeatureList.FeatureRecord
    for rec in new.FeatureList.FeatureRecord:
        rec.Feature.LookupListIndex = [i + offset for i in rec.Feature.LookupListIndex]
        pos = next((i for i, r in enumerate(records) if r.FeatureTag > rec.FeatureTag), len(records))
        records.insert(pos, rec)

        def shift(langsys, pos=pos):
            langsys.FeatureIndex = sorted([i + 1 if i >= pos else i for i in langsys.FeatureIndex] + [pos])
            langsys.FeatureCount = len(langsys.FeatureIndex)
            if langsys.ReqFeatureIndex != 0xFFFF and langsys.ReqFeatureIndex >= pos:
                langsys.ReqFeatureIndex += 1

        for srec in gsub.ScriptList.ScriptRecord:
            if srec.Script.DefaultLangSys is not None:
                shift(srec.Script.DefaultLangSys)
            for lrec in srec.Script.LangSysRecord:
                shift(lrec.LangSys)
    gsub.FeatureList.FeatureCount = len(records)


def add_figure_features(font) -> None:
    cmap = font.getBestCmap()
    figs = " ".join(FIGURES)
    sups = " ".join(cmap[cp] for cp in SUPERIOR_CP)
    infs = " ".join(cmap[cp] for cp in INFERIOR_CP)
    dnom = " ".join(f + ".dnom" for f in FIGURES)
    tabs = " ".join(f + ".tf" for f in FIGURES)
    slash, frac_slash = cmap[0x2F], cmap[0x2044]
    fea = f"""
@fig = [{figs}];
@sup = [{sups}];
@inf = [{infs}];
@dnom = [{dnom}];
@tab = [{tabs}];

lookup FracSlash {{ sub @fig {slash}' @fig by {frac_slash}; }} FracSlash;
lookup FracNumerators {{ rsub @fig' [{frac_slash} @sup] by @sup; }} FracNumerators;
lookup FracDenominators {{ sub [{frac_slash} @dnom] @fig' by @dnom; }} FracDenominators;

feature frac {{ lookup FracSlash; lookup FracNumerators; lookup FracDenominators; }} frac;
feature numr {{ sub @fig by @sup; }} numr;
feature dnom {{ sub @fig by @dnom; }} dnom;
feature sups {{ sub @fig by @sup; }} sups;
feature sinf {{ sub @fig by @inf; }} sinf;
feature subs {{ sub @fig by @inf; }} subs;
feature tnum {{ sub @fig by @tab; }} tnum;
"""
    merge_features(font, fea)


# --------------------------------------------------------------------------- kerning
def snapshot(font: TTFont) -> TTFont:
    buf = io.BytesIO()
    font.save(buf)
    buf.seek(0)
    return TTFont(buf)


def changed_glyphs(before: TTFont, after: TTFont):
    """Glyphs whose outline or width differs at any master."""
    out = []
    for m in MASTERS:
        b = before.getGlyphSet(location={"wght": LOCATION[m]})
        a = after.getGlyphSet(location={"wght": LOCATION[m]})
        for name in before.getGlyphOrder():
            if name in out or name not in a:
                continue
            if b[name].width != a[name].width or _rec(b, name) != _rec(a, name):
                out.append(name)
    return out


def _rec(gs, name):
    from fontTools.pens.recordingPen import DecomposingRecordingPen
    pen = DecomposingRecordingPen(gs)
    gs[name].draw(pen)
    return pen.value


def kern_redrawn(font: TTFont, before: TTFont) -> int:
    """Add a kerning lookup that gives every pair involving a redrawn letter its Fraunces gap back."""
    redrawn = changed_glyphs(before, font)
    if not redrawn:
        return 0
    old, new = Profiles(before), Profiles(font)
    partners = sorted(set(font.getBestCmap().values()) | set(redrawn))
    pairs = {}
    for r in redrawn:
        for p in partners:
            for left, right in ((r, p), (p, r)):
                if (left, right) in pairs:
                    continue
                fix = {}
                for m in MASTERS:
                    a, b = old.gap(left, right, m), new.gap(left, right, m)
                    if a is None or b is None:
                        break
                    fix[m] = a - b
                if len(fix) < 3 or max(abs(v) for v in fix.values()) < KERN_THRESHOLD:
                    continue
                pairs[(left, right)] = {m: KERN_STEP * round(v / KERN_STEP) for m, v in fix.items()}
    if not pairs:
        return 0

    # variation deltas go into a new block of the GDEF variation store (regions: Thin, Black)
    store = font["GDEF"].table.VarStore
    regions = []
    for peak in (-1.0, 1.0):
        regions.append(next(i for i, r in enumerate(store.VarRegionList.Region)
                            if len(r.VarRegionAxis) == 1 and r.VarRegionAxis[0].PeakCoord == peak))
    rows, index = [], {}
    for v in pairs.values():
        row = (v["thin"] - v["regular"], v["black"] - v["regular"])
        if row not in index:
            index[row] = len(rows)
            rows.append(row)
    store.VarData.append(buildVarData(regions, [list(r) for r in rows]))
    store.VarDataCount = len(store.VarData)
    outer = len(store.VarData) - 1

    def value(v):
        row = (v["thin"] - v["regular"], v["black"] - v["regular"])
        rec = ot.ValueRecord()
        rec.XAdvance = v["regular"]
        if row != (0, 0):
            dev = ot.Device()
            dev.StartSize, dev.EndSize, dev.DeltaFormat = outer, index[row], 0x8000
            rec.XAdvDevice = dev
        return rec

    # Class kerning, so it stays small: one subtable for pairs that start with a redrawn letter, one for
    # the rest. Their first glyphs don't overlap, so neither can hide the other's pairs.
    glyph_map = font.getReverseGlyphMap()
    firsts_redrawn = {left for left, _ in pairs if left in redrawn}
    subtables = []
    for part in ({k: v for k, v in pairs.items() if k[0] in firsts_redrawn},
                 {k: v for k, v in pairs.items() if k[0] not in firsts_redrawn}):
        if not part:
            continue
        key = {k: tuple(v[m] for m in MASTERS) for k, v in part.items()}
        firsts = sorted({a for a, _ in part})
        seconds = sorted({b for _, b in part})
        rows = {}
        for f in firsts:                                   # first glyphs that kern alike share a class
            rows.setdefault(tuple(key.get((f, s)) for s in seconds), []).append(f)
        class1 = [tuple(sorted(g)) for g in rows.values()]
        cols = {}
        for s in seconds:                                  # and so do second glyphs
            cols.setdefault(tuple(key.get((g[0], s)) for g in class1), []).append(s)
        class_pairs = {}
        for col, members in cols.items():
            class2 = tuple(sorted(members))
            for g, v in zip(class1, col):
                if v is not None:
                    class_pairs[(g, class2)] = (value(dict(zip(MASTERS, v))), None)
        subtables.append(otl.buildPairPosClassesSubtable(class_pairs, glyph_map))
    lookup = otl.buildLookup(subtables, flags=0)
    gpos = font["GPOS"].table
    gpos.LookupList.Lookup.append(lookup)
    gpos.LookupList.LookupCount = len(gpos.LookupList.Lookup)
    for rec in gpos.FeatureList.FeatureRecord:
        if rec.FeatureTag == "kern":
            rec.Feature.LookupListIndex.append(gpos.LookupList.LookupCount - 1)
            rec.Feature.LookupCount = len(rec.Feature.LookupListIndex)
    print(f"  kerning: {len(pairs)} pairs around {len(redrawn)} redrawn glyphs given their Fraunces gaps back")
    return len(pairs)


# --------------------------------------------------------------------------- entry point
def apply(font: TTFont, before_edits: TTFont | None, italic: bool) -> None:
    from fontTools.varLib.hvar import add_HVAR
    if "HVAR" in font:
        del font["HVAR"]                                    # widths come from the outlines until it is rebuilt
    cmap = font.getBestCmap()
    if before_edits is not None:
        kern_redrawn(font, before_edits)
    add_figures_and_fractions(font, cmap, font["post"].italicAngle if italic else 0)
    add_symbols(font, font.getBestCmap(), font["post"].italicAngle if italic else 0)
    add_figure_features(font)
    add_HVAR(font)
