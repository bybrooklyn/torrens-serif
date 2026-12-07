#!/usr/bin/env python3
"""
Build the font family from the Fraunces variable sources (SIL OFL 1.1).

    python3 build.py                     # writes into the parent folder
    python3 build.py --family "New Name" # rename the whole family in one go
    python3 build.py --out /some/dir

Needs:  pip install "fonttools[woff]" skia-pathops
        (skia-pathops is optional; without it the static fonts keep overlapping contours)

What it does, in order:
  1. Pins Fraunces' SOFT axis to 100 and optical size to OPSZ, keeps the weight axis,
     and moves the default weight from Black (900) to Regular (400).
  2. Makes the upright h/m/n/s (and plain &) the default glyphs. The leaning "wonky"
     forms stay in the font behind ss01, the swash ampersand behind ss02.
  3. Straightens the upright J, j and f, whose stems Fraunces bends before the hook
     (J_STYLE, J_LOWER_STYLE, F_STYLE).
  4. Rewrites names, weight/style bits, named instances and the STAT table.
  5. Writes variable TTF + WOFF2, static TTF + WOFF2 per weight, fonts.css, specimen.html.
"""
from __future__ import annotations

import argparse
import sys
import unicodedata
from array import array
from pathlib import Path

from fontTools.otlLib.builder import buildStatTable
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables import otTables as ot
from fontTools.ttLib.tables._f_v_a_r import NamedInstance
from fontTools.ttLib.tables._g_l_y_f import GlyphCoordinates
from fontTools.varLib import instancer
from fontTools.varLib.hvar import add_HVAR

import additions

# --------------------------------------------------------------------------- knobs
FAMILY = "Torrens Serif"   # change this (or pass --family) and rebuild to rename everything
VERSION = "1.001"
MODIFIED_BY = "bybrooklyn"

SOFT = 100                    # 0 = sharp serifs/terminals … 100 = fully rounded
OPSZ = 72                     # 9 = wide, sturdy text cut … 144 = tight, high-contrast display cut
DEFAULT_WEIGHT = 400
WONKY_DEFAULT = False         # True: leaning h/m/n/s (Fraunces' own display default) are the base glyphs
SWASH_AMPERSAND_DEFAULT = False
J_STYLE = "baseline"          # capital J: "baseline" = straight stem, open hook sitting on the baseline
                              #            "descending" = same shape, hook hangs below the baseline
                              #            "original" = Fraunces' J, whose stem kinks right over a tucked-in hook
F_STYLE = "straight"          # lowercase f: "straight" = upright stem into a compact hook
                              #              "original" = Fraunces' f, whose neck leans left under a wide curled hook
J_LOWER_STYLE = "straight"    # lowercase j: "straight" = stem runs straight down into the hook
                              #              "original" = Fraunces' j, with the same kink as its capital J
BUILD_ITALIC = True
ADDITIONS = True              # superiors 5-9, fractions, frac/sups/tnum…, arrows, and kerning for the redrawn
                              # J, j and f (see build/additions.py). False builds the plain recipe above.

WEIGHTS = [("Thin", 100), ("Light", 300), ("Regular", 400), ("Medium", 500),
           ("SemiBold", 600), ("Bold", 700), ("Black", 900)]

HERE = Path(__file__).resolve().parent
SOURCES = {False: HERE / "source" / "Fraunces-Roman-VF.ttf",
           True: HERE / "source" / "Fraunces-Italic-VF.ttf"}
WIN = (3, 1, 0x409)
AMPERSAND = "uni0026"


# --------------------------------------------------------------------------- helpers
def ps_family(family: str) -> str:
    return "".join(ch for ch in family if ch.isalnum())


def style_label(wname: str, italic: bool) -> str:
    if not italic:
        return wname
    return "Italic" if wname == "Regular" else f"{wname} Italic"


def add_name(font: TTFont, text: str) -> int:
    """Return a name ID >= 256 holding `text`, reusing an existing record if there is one."""
    table = font["name"]
    for rec in table.names:
        if rec.nameID >= 256 and rec.toUnicode() == text:
            return rec.nameID
    return table.addName(text, platforms=(WIN,), minNameID=255)


def subtables(lookup):
    for st in lookup.SubTable:
        yield st.ExtSubTable if hasattr(st, "ExtSubTable") else st


def feature_record(gsub, tag):
    return next((r for r in gsub.FeatureList.FeatureRecord if r.FeatureTag == tag), None)


# --------------------------------------------------------------------------- alternates
def read_wonk_pairs(font: TTFont) -> dict[str, str]:
    """Fraunces ships the wonky glyphs as defaults and maps them to `.alt` (regular) in ss01."""
    gsub = font["GSUB"].table
    rec = feature_record(gsub, "ss01")
    pairs: dict[str, str] = {}
    for li in rec.Feature.LookupListIndex:
        for st in subtables(gsub.LookupList.Lookup[li]):
            pairs.update(st.mapping)
    return pairs


def set_stylistic_set(font: TTFont, tag: str, label: str, mapping: dict[str, str]) -> None:
    """Point stylistic set `tag` at a fresh single-substitution lookup, creating the feature if needed."""
    gsub = font["GSUB"].table
    st = ot.SingleSubst()
    st.mapping = dict(mapping)
    lookup = ot.Lookup()
    lookup.LookupType, lookup.LookupFlag, lookup.SubTable, lookup.SubTableCount = 1, 0, [st], 1
    gsub.LookupList.Lookup.append(lookup)
    gsub.LookupList.LookupCount = len(gsub.LookupList.Lookup)
    index = gsub.LookupList.LookupCount - 1

    params = ot.FeatureParamsStylisticSet()
    params.Version, params.UINameID = 0, add_name(font, label)

    rec = feature_record(gsub, tag)
    if rec is not None:
        rec.Feature.LookupListIndex, rec.Feature.LookupCount = [index], 1
        rec.Feature.FeatureParams = params
        return

    feat = ot.Feature()
    feat.LookupListIndex, feat.LookupCount, feat.FeatureParams = [index], 1, params
    rec = ot.FeatureRecord()
    rec.FeatureTag, rec.Feature = tag, feat
    records = gsub.FeatureList.FeatureRecord
    pos = next((i for i, r in enumerate(records) if r.FeatureTag > tag), len(records))
    records.insert(pos, rec)
    gsub.FeatureList.FeatureCount = len(records)

    def shift(langsys):
        langsys.FeatureIndex = [i + 1 if i >= pos else i for i in langsys.FeatureIndex] + [pos]
        langsys.FeatureCount = len(langsys.FeatureIndex)
        if langsys.ReqFeatureIndex != 0xFFFF and langsys.ReqFeatureIndex >= pos:
            langsys.ReqFeatureIndex += 1

    for srec in gsub.ScriptList.ScriptRecord:
        if srec.Script.DefaultLangSys is not None:
            shift(srec.Script.DefaultLangSys)
        for lrec in srec.Script.LangSysRecord:
            shift(lrec.LangSys)


def rewire_alternates(font: TTFont, pairs: dict[str, str]) -> None:
    """
    `pairs` is Fraunces' {wonky default: regular .alt}. Depending on the knobs, promote the
    regular forms to be what the cmap points at, and keep every other feature working for them.
    """
    letters = {k: v for k, v in pairs.items() if k != AMPERSAND}
    amp = {k: v for k, v in pairs.items() if k == AMPERSAND}
    promote: dict[str, str] = {}
    if not WONKY_DEFAULT:
        promote.update(letters)
    if not SWASH_AMPERSAND_DEFAULT:
        promote.update(amp)

    # 1. cmap: characters now land on the promoted glyphs
    for table in font["cmap"].tables:
        if table.isUnicode():
            for cp, glyph in list(table.cmap.items()):
                if glyph in promote:
                    table.cmap[cp] = promote[glyph]

    # 2. every existing substitution that started from an old default gets a twin
    #    that starts from the new default (case, locl, aalt, f-ligatures …)
    def twin(glyph, new_key=None):
        if new_key is not None and glyph == new_key:   # "x -> x.alt" becomes "x.alt -> x"
            return next(k for k, v in promote.items() if v == new_key)
        return promote.get(glyph, glyph)

    gsub = font["GSUB"].table
    for lookup in gsub.LookupList.Lookup:
        for st in subtables(lookup):
            if isinstance(st, ot.SingleSubst):
                if all(pairs.get(k) == v for k, v in st.mapping.items()):
                    continue                       # Fraunces' own wonk toggles; replaced below
                for k, v in list(st.mapping.items()):
                    if k in promote:
                        st.mapping.setdefault(promote[k], twin(v, promote[k]))
            elif isinstance(st, ot.AlternateSubst):
                for k, alts in list(st.alternates.items()):
                    if k in promote:
                        st.alternates.setdefault(promote[k], [twin(a, promote[k]) for a in alts])
            elif isinstance(st, ot.LigatureSubst):
                for first, ligs in list(st.ligatures.items()):
                    for lig in list(ligs):
                        comps = [first] + list(lig.Component)
                        new_comps = [twin(c) for c in comps]
                        if new_comps == comps:
                            continue
                        new = ot.Ligature()
                        new.Component, new.LigGlyph = new_comps[1:], twin(lig.LigGlyph)
                        new.CompCount = len(new_comps)
                        bucket = st.ligatures.setdefault(new_comps[0], [])
                        bucket.append(new)
                        bucket.sort(key=lambda l: -len(l.Component))   # longest match first

    # 3. stylistic sets switch to whichever set of forms is *not* the default
    def toggle(group):
        return {v: k for k, v in group.items()} if set(group) <= set(promote) else dict(group)

    set_stylistic_set(font, "ss01", "Upright letterforms" if WONKY_DEFAULT else "Wonky letterforms", toggle(letters))
    set_stylistic_set(font, "ss02", "Plain ampersand" if SWASH_AMPERSAND_DEFAULT else "Swash ampersand", toggle(amp))


# --------------------------------------------------------------------------- glyph edits
#
# Fraunces gives a few letters a deliberate wobble: the stem bends sideways just before the hook.
# The edits below straighten those stems. Nothing is drawn freehand. Each one takes the original
# points for the hook (the curves and the ball terminal), slides them over as a rigid piece until
# they meet a straight stem, and adjusts how open the hook is. The same recipe runs on the Thin,
# Regular and Black outlines, so the letters still interpolate across every weight.

MASTERS = ("thin", "regular", "black")


def _master(tv) -> str:
    return "thin" if tv.axes["wght"][1] < 0 else "black"


def glyph_masters(font: TTFont, name: str):
    """
    A simple glyph's outline at the three corners of the weight axis: Thin, Regular (the default), Black.
    Returns ({master: [(x, y), ...]}, on-curve flags, {"thin"|"black": phantom-point deltas}).
    """
    glyf = font["glyf"]
    coords, ctrl = glyf._getCoordinatesAndControls(name, font["hmtx"].metrics)
    n = len(coords) - 4                                     # the last four are the metrics "phantom" points
    base = [(float(x), float(y)) for x, y in coords[:n]]
    out, phantom = {"regular": base}, {}
    for tv in font["gvar"].variations[name]:
        if None in tv.coordinates:                          # stored compactly; expand the skipped points
            tv.calcInferredDeltas(coords, ctrl.endPts)
        out[_master(tv)] = [(x + dx, y + dy) for (x, y), (dx, dy) in zip(base, tv.coordinates[:n])]
        phantom[_master(tv)] = [d or (0, 0) for d in tv.coordinates[n:]]
    on_curve = [flag & 1 for flag in glyf[name].flags]
    return out, on_curve, phantom


def set_glyph_masters(font, name, new, flags, ends, phantom, wider) -> None:
    """Write a simple glyph back at all three masters. `wider[master]` is added to its advance width."""
    glyf = font["glyf"]
    glyph = glyf[name]
    glyph.coordinates = GlyphCoordinates(new["regular"])
    glyph.flags = array("B", flags)
    glyph.endPtsOfContours = list(ends)
    glyph.numberOfContours = len(ends)
    glyph.recalcBounds(glyf)
    for tv in font["gvar"].variations[name]:
        key = _master(tv)
        ph = list(phantom[key])
        ph[1] = (ph[1][0] + wider[key] - wider["regular"], ph[1][1])
        tv.coordinates = [(x - rx, y - ry) for (x, y), (rx, ry) in zip(new[key], new["regular"])] + ph
    font["hmtx"][name] = (font["hmtx"][name][0] + wider["regular"], glyph.xMin)


def follow_in_composites(font, name, moved, wider) -> None:
    """
    Keep glyphs that are assembled from `name` in step with it (ff fi fl, Ĵ, ĳ, ǉ …).
    `moved[master]` is how far the letter's stem shifted right, `wider[master]` its extra advance.
    Accents sitting on the letter follow its stem; letters after it follow its width.
    """
    glyf, hmtx = font["glyf"], font["hmtx"]
    codepoint = {}
    for cp, glyph_name in font.getBestCmap().items():
        codepoint.setdefault(glyph_name, cp)

    def is_letter(glyph_name):
        root = glyph_name.split(".")[0]
        cp = codepoint.get(glyph_name, codepoint.get(root))
        if cp is None and root.startswith("uni") and len(root) == 7:
            cp = int(root[3:], 16)
        return cp is not None and unicodedata.category(chr(cp)) in ("Lu", "Ll")

    for other in font.getGlyphOrder():
        comp = glyf[other]
        if not comp.isComposite() or all(c.glyphName != name for c in comp.components):
            continue
        add = {m: [] for m in MASTERS}                      # per component, per master
        total = dict.fromkeys(MASTERS, 0.0)                 # extra advance accumulated so far
        base_at = dict.fromkeys(MASTERS, 0.0)               # where an accent on the current letter must go
        for c in comp.components:
            letter = is_letter(c.glyphName)
            for m in MASTERS:
                add[m].append(total[m] if letter else base_at[m])
                if letter:
                    edited = c.glyphName == name
                    base_at[m] = total[m] + (moved[m] if edited else 0)
                    total[m] += wider[m] if edited else 0
        for i, c in enumerate(comp.components):
            c.x += round(add["regular"][i])
        count = len(comp.components)
        for tv in font["gvar"].variations[other]:
            key = _master(tv)
            deltas = [d or (0, 0) for d in tv.coordinates]
            for i in range(count):
                deltas[i] = (deltas[i][0] + round(add[key][i] - add["regular"][i]), deltas[i][1])
            deltas[count + 1] = (deltas[count + 1][0] + round(total[key] - total["regular"]), deltas[count + 1][1])
            tv.coordinates = deltas
        comp.recalcBounds(glyf)
        hmtx[other] = (hmtx[other][0] + round(total["regular"]), comp.xMin)


def _spread(points, P, anchor, i_from, i_to, new_from, new_to):
    """Re-place a curve handle so it keeps its proportional position between two moved points."""
    t = (P[anchor][0] - P[i_from][0]) / (P[i_to][0] - P[i_from][0])
    return new_from + t * (new_to - new_from)


def redraw_capital_J(font: TTFont) -> bool:
    """Capital J: straight stem, hook opening out to the left (optionally hanging below the baseline)."""
    if J_STYLE == "original":
        return False
    name = "uni004A"
    masters, on_curve, phantom = glyph_masters(font, name)
    if len(on_curve) != 51 or set(masters) != set(MASTERS):
        print("  ! capital J has an unexpected outline; leaving it as it is")
        return False

    widen = 70                                              # extra room inside the hook, in font units
    lift = {"thin": 60, "regular": 100, "black": 140}       # how high up the stem the outer curve starts
    drop = 230 if J_STYLE == "descending" else 0

    def rebuild(P, lift_by):
        stem_left, stem_right = P[25][0], P[45][0]
        slide = P[19][0] - stem_left                        # how far the kink had pushed the bowl right
        H = [[x - slide, y] for x, y in P[3:20]]            # old points 3..19
        half = H[16][0] - H[13][0]                          # inner bottom to the stem edge
        k = (half + widen / 2) / half
        for i in range(1, 12):
            H[i][0] -= widen                                # ball terminal and the curves in and out of it
        H[0][0] -= widen / 2                                # outer bottom, kept centred under the counter
        H[1][0] = H[0][0] - (P[3][0] - P[4][0]) * k
        H[13][0] -= widen / 2                               # inner bottom
        H[12][0] = H[13][0] - (P[16][0] - P[15][0]) * k
        H[14][0] = H[13][0] + (P[17][0] - P[16][0]) * k
        bottom_x, bottom_y = H[0]
        start_y = P[0][1] + lift_by
        tension_y = bottom_y + (start_y - bottom_y) * ((P[1][1] - bottom_y) / (P[0][1] - bottom_y))
        tension_x = bottom_x + (stem_right - bottom_x) * ((P[2][0] - P[3][0]) / (P[0][0] - P[3][0]))
        outer = [[stem_right, start_y], [stem_right, tension_y], [tension_x, P[2][1]]]
        lower = [(x, y - drop) for x, y in outer + H]
        return lower + list(P[25:46])                       # top serif and stem are untouched

    regular = masters["regular"]
    shift = round(regular[19][0] - regular[25][0] + widen)  # the hook grew leftwards; move the letter right to match
    new = {m: [(round(x + shift), round(y)) for x, y in rebuild(P, lift[m])] for m, P in masters.items()}
    flags = [1, 0, 0] + on_curve[3:20] + on_curve[25:46]
    same = dict.fromkeys(MASTERS, shift)
    set_glyph_masters(font, name, new, flags, [len(flags) - 1], phantom, same)
    follow_in_composites(font, name, same, same)
    return True


def straighten_lowercase_j(font: TTFont) -> bool:
    """Lowercase j and dotless j: the same fix as the capital, on the tail below the baseline."""
    if J_LOWER_STYLE == "original":
        return False
    counter = {"thin": 190, "regular": 140, "black": 85}    # room inside the hook
    lift = {"thin": 30, "regular": 60, "black": 100}
    give_back = 0.5                                         # share of the tail's extra reach returned as width

    def rebuild(P, room, lift_by):
        stem_left, stem_right = P[31][0], P[0][0]
        slide = P[25][0] - stem_left
        change = room - (P[25][0] - P[18][0])               # negative = tighter than Fraunces
        H = [[x - slide, y] for x, y in P[8:26]]            # old points 8..25
        for i in range(3, 13):
            H[i][0] -= change                               # ball terminal, rigid
        k_out = ((P[8][0] - P[12][0]) + change / 2) / (P[8][0] - P[12][0])
        H[0][0] -= change / 2                               # outer bottom
        H[1][0] = H[0][0] - (P[8][0] - P[9][0]) * k_out
        H[2][0] = H[0][0] - (P[8][0] - P[10][0]) * k_out
        half = P[25][0] - P[22][0]
        k_in = (half + change / 2) / half
        H[14][0] -= change / 2                              # inner bottom
        H[13][0] = H[14][0] - (P[22][0] - P[21][0]) * k_in
        H[15][0] = H[14][0] + (P[23][0] - P[22][0]) * k_in
        bottom_x, bottom_y = H[0]
        start_y = P[5][1] + lift_by
        tension_y = bottom_y + (start_y - bottom_y) * ((P[6][1] - bottom_y) / (P[5][1] - bottom_y))
        tension_x = bottom_x + (stem_right - bottom_x) * ((P[7][0] - P[8][0]) / (P[5][0] - P[8][0]))
        return [[stem_right, start_y], [stem_right, tension_y], [tension_x, P[7][1]]] + H

    done = False
    for name, expected in (("uni006A", 62), ("uni0237", 49)):          # j, dotless j
        masters, on_curve, phantom = glyph_masters(font, name)
        if len(on_curve) != expected or set(masters) != set(MASTERS):
            print(f"  ! {name} has an unexpected outline; leaving it as it is")
            continue
        ends = list(font["glyf"][name].endPtsOfContours)
        lower = {m: rebuild(P, counter[m], lift[m]) for m, P in masters.items()}
        shift = {m: round(give_back * (masters[m][12][0] - min(x for x, _ in lower[m][3:]))) for m in MASTERS}
        new = {m: [(round(x + shift[m]), round(y)) for x, y in lower[m] + [list(p) for p in masters[m][32:]]]
               for m in MASTERS}
        flags = [1, 0, 0] + on_curve[8:26] + on_curve[32:]
        removed = len(on_curve) - len(flags)
        set_glyph_masters(font, name, new, flags, [e - removed for e in ends], phantom, shift)
        follow_in_composites(font, name, shift, shift)
        done = True
    return done


def straighten_lowercase_f(font: TTFont) -> bool:
    """
    Lowercase f: Fraunces leans the neck to the left above the crossbar and swings a wide hook back
    over it. Here the neck stands straight on the stem and the hook is pulled in. Because the hook now
    reaches further right of the stem, the letter gets a little wider (more so in heavy weights) and
    the crossbar's right arm is lengthened to sit under it. ff, fi and fl are built from this glyph.
    """
    if F_STYLE == "original":
        return False
    name = "uni0066"
    masters, on_curve, phantom = glyph_masters(font, name)
    if len(on_curve) != 76 or set(masters) != set(MASTERS):
        print("  ! lowercase f has an unexpected outline; leaving it as it is")
        return False
    counter = {"thin": 175, "regular": 140, "black": 100}   # room inside the hook
    arm = 0.5                                               # share of the hook's extra reach given to the crossbar

    def rebuild(P, room):
        P = [list(p) for p in P]
        slide = P[34][0] - P[39][0]                         # stands the leaning neck upright on the stem
        grow = slide - ((P[52][0] - P[59][0]) - room)       # how far the ball end of the hook moves right
        N = {i: list(P[i]) for i in range(39, 60)}
        for i in (39, 40, 58, 59):
            N[i][0] += slide                                # left side of the arch
        for i in range(45, 55):
            N[i][0] += grow                                 # ball terminal, rigid
        for i in (42, 56):
            N[i][0] += (slide + grow) / 2                   # top of the arch, outside and inside
        N[41][0] = _spread(N, P, 41, 39, 42, N[39][0], N[42][0])
        N[43][0] = _spread(N, P, 43, 42, 46, N[42][0], N[46][0])
        N[44][0] = _spread(N, P, 44, 42, 46, N[42][0], N[46][0])
        N[55][0] = _spread(N, P, 55, 56, 53, N[56][0], N[53][0])
        N[57][0] = _spread(N, P, 57, 59, 56, N[59][0], N[56][0])
        ease = [N[59][0], P[65][1] + 0.45 * (N[59][1] - P[65][1])]     # inner edge runs straight, then eases out to the crossbar
        bar = [[x + arm * grow, y] if 68 <= i <= 74 else [x, y] for i, (x, y) in enumerate(P)][65:76]
        return P[0:35] + [N[i] for i in range(39, 60)] + [ease] + bar, grow

    built = {m: rebuild(P, counter[m]) for m, P in masters.items()}
    new = {m: [(round(x), round(y)) for x, y in built[m][0]] for m in MASTERS}
    wider = {m: round(built[m][1]) for m in MASTERS}
    flags = on_curve[0:35] + on_curve[39:60] + [0] + on_curve[65:76]
    set_glyph_masters(font, name, new, flags, [len(flags) - 1], phantom, wider)
    follow_in_composites(font, name, dict.fromkeys(MASTERS, 0), wider)
    return True


def apply_glyph_edits(font: TTFont) -> None:
    edits = [redraw_capital_J(font), straighten_lowercase_j(font), straighten_lowercase_f(font)]
    if any(edits):
        add_HVAR(font)                                      # advance widths changed; rebuild their variation table


# --------------------------------------------------------------------------- naming / metadata
def rebuild_fvar_and_stat(font: TTFont, italic: bool, family: str) -> None:
    ps = ps_family(family)
    (axis,) = font["fvar"].axes
    assert axis.axisTag == "wght"
    axis.axisNameID = add_name(font, "Weight")
    font["fvar"].instances = []
    for wname, w in WEIGHTS:
        label = style_label(wname, italic)
        inst = NamedInstance()
        inst.coordinates = {"wght": float(w)}
        inst.subfamilyNameID = add_name(font, label)
        inst.postscriptNameID = add_name(font, f"{ps}-{label.replace(' ', '')}")
        font["fvar"].instances.append(inst)

    weight_values = []
    for wname, w in WEIGHTS:
        value = dict(value=w, name=wname)
        if w == 400:
            value.update(flags=0x2, linkedValue=700)       # "Regular" is elidable and links to Bold
        weight_values.append(value)
    ital_values = ([dict(value=1, name="Italic")] if italic
                   else [dict(value=0, name="Roman", flags=0x2, linkedValue=1)])
    buildStatTable(font,
                   [dict(tag="wght", name="Weight", ordering=0, values=weight_values),
                    dict(tag="ital", name="Italic", ordering=1, values=ital_values)],
                   elidedFallbackName=2, macNames=False)


def set_identity(font: TTFont, wname: str, weight: int, italic: bool, family: str, is_vf: bool) -> str:
    """Names, weight class and style bits for one font file. Returns its PostScript name."""
    ps = ps_family(family)
    label = style_label(wname, italic)
    bold = weight == 700 and not is_vf
    ribbi = weight in (400, 700)
    table = font["name"]
    for name_id in (0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 16, 17, 25):
        table.removeNames(nameID=name_id)

    def put(name_id, text):
        table.setName(text, name_id, *WIN)

    if ribbi:
        put(1, family)
        put(2, label)                                       # Regular / Italic / Bold / Bold Italic
    else:
        put(1, f"{family} {wname}")
        put(2, "Italic" if italic else "Regular")
        put(16, family)
        put(17, label)
    psname = f"{ps}-{label.replace(' ', '')}"
    put(0, "Copyright 2018 The Fraunces Project Authors (https://github.com/undercasetype/Fraunces). "
           f"Modified 2026 by {MODIFIED_BY} and renamed {family}.")
    put(3, f"{VERSION};NONE;{psname}")
    put(4, f"{family} {label}")
    put(5, f"Version {VERSION}")
    put(6, psname)
    put(9, f"Phaedra Charles and Flavia Zimbardi (Fraunces); modified by {MODIFIED_BY}")
    put(10, f"{family} is a modified version of Fraunces by Undercase Type: softness pinned at {SOFT}, "
            f"optical size pinned at {OPSZ}, weight kept variable, upright h/m/n/s as defaults "
            "(wonky forms in ss01, swash ampersand in ss02), upright J, j and f redrawn with straight stems.")
    put(12, "https://github.com/undercasetype/Fraunces")
    put(13, "This Font Software is licensed under the SIL Open Font License, Version 1.1. "
            "This license is available with a FAQ at: https://openfontlicense.org")
    put(14, "https://openfontlicense.org")
    if is_vf:
        put(25, ps + ("Italic" if italic else "Roman"))

    os2 = font["OS/2"]
    os2.usWeightClass = weight
    os2.achVendID = "NONE"
    sel = os2.fsSelection & ~0b1100001                      # clear ITALIC, BOLD, REGULAR
    if italic:
        sel |= 1 << 0
    if bold:
        sel |= 1 << 5
    if not italic and not bold:
        sel |= 1 << 6
    os2.fsSelection = sel | (1 << 7)                        # USE_TYPO_METRICS: same line height everywhere
    font["head"].macStyle = (1 if bold else 0) | (2 if italic else 0)
    font["head"].fontRevision = float(VERSION)
    return psname


# --------------------------------------------------------------------------- build steps
def build_variable(italic: bool, family: str) -> TTFont:
    font = TTFont(SOURCES[italic])
    pairs = read_wonk_pairs(font)
    font = instancer.instantiateVariableFont(
        font, {"SOFT": SOFT, "opsz": OPSZ, "WONK": 1, "wght": (100, DEFAULT_WEIGHT, 900)})
    font["name"].names = []
    rewire_alternates(font, pairs)
    before = additions.snapshot(font) if ADDITIONS and not italic else None
    if not italic:
        apply_glyph_edits(font)                             # the italic's J, j and f are conventional already
    if ADDITIONS:
        additions.apply(font, before, italic)
    rebuild_fvar_and_stat(font, italic, family)
    set_identity(font, "Regular", DEFAULT_WEIGHT, italic, family, is_vf=True)
    # Variable outlines keep overlapping strokes; this flag tells macOS/iOS to fill them as one shape.
    instancer.setMacOverlapFlags(font["glyf"])
    return font


def build_static(vf_path: Path, wname: str, weight: int, italic: bool, family: str) -> TTFont:
    try:
        import pathops  # noqa: F401
        overlap = instancer.OverlapMode.REMOVE_AND_IGNORE_ERRORS
    except ImportError:
        overlap = instancer.OverlapMode.KEEP_AND_SET_FLAGS
    font = instancer.instantiateVariableFont(TTFont(vf_path), {"wght": weight}, overlap=overlap)
    if "STAT" in font:
        del font["STAT"]
    for name_id in [r.nameID for r in font["name"].names if r.nameID >= 256]:
        keep = {p.UINameID for rec in font["GSUB"].table.FeatureList.FeatureRecord
                if (p := rec.Feature.FeatureParams) is not None and hasattr(p, "UINameID")}
        if name_id not in keep:
            font["name"].removeNames(nameID=name_id)
    set_identity(font, wname, weight, italic, family, is_vf=False)
    return font


def save_both(font: TTFont, base: Path) -> None:
    base.parent.mkdir(parents=True, exist_ok=True)
    font.flavor = None
    font.save(base.with_suffix(".ttf"))
    font.flavor = "woff2"
    font.save(base.with_suffix(".woff2"))
    font.flavor = None


def render_templates(out: Path, family: str) -> None:
    ps = ps_family(family)
    for tmpl in sorted((HERE / "templates").glob("*.tmpl")):
        text = tmpl.read_text(encoding="utf-8")
        slug = "-".join(family.lower().split())
        text = (text.replace("__FAMILY__", family).replace("__PS__", ps).replace("__SLUG__", slug)
                    .replace("__VERSION__", VERSION).replace("__OPSZ__", str(OPSZ)).replace("__SOFT__", str(SOFT)))
        (out / tmpl.name.removesuffix(".tmpl")).write_text(text, encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--family", default=FAMILY)
    ap.add_argument("--out", type=Path, default=HERE.parent)
    args = ap.parse_args()
    family, out, ps = args.family, args.out, ps_family(args.family)

    for italic in ([False, True] if BUILD_ITALIC else [False]):
        vf = build_variable(italic, family)
        vf_base = out / (f"{ps}-Italic-Variable" if italic else f"{ps}-Variable")
        save_both(vf, vf_base)
        print("wrote", vf_base.with_suffix(".ttf").name, "+ .woff2")
        for wname, weight in WEIGHTS:
            static = build_static(vf_base.with_suffix(".ttf"), wname, weight, italic, family)
            base = out / "static" / f"{ps}-{style_label(wname, italic).replace(' ', '')}"
            save_both(static, base)
            print("wrote static/" + base.with_suffix(".ttf").name, "+ .woff2")
    render_templates(out, family)
    return 0


if __name__ == "__main__":
    sys.exit(main())
