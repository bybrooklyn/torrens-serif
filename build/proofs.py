"""
Proof sheets for Torrens Serif, written as PNGs into proofs/.

    python3 build/proofs.py                       # proofs of the fonts in the repo
    python3 build/proofs.py --before /some/build  # adds before/after sheets against an earlier build

Needs Pillow built with raqm (for OpenType features). The kerning sheet sets each pair three ways:
Fraunces as designed (the reference the kerning is restored to), the earlier build, and this one.
"""
from __future__ import annotations

import argparse
import io
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
WEIGHTS = (("thin", 100), ("regular", 400), ("black", 900))
INK, PAPER, GREY = 20, 255, 140

PANGRAMS = [
    "Sphinx of black quartz, judge my vow.",
    "Jackdaws love my big sphinx of quartz.",
    "The five boxing wizards jump quickly.",
    "Fjords, jigs & jabs: Jakob's jaunty fjeld.",
]
ALPHABET = [
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "abcdefghijklmnopqrstuvwxyz",
    "0123456789 ⁰¹²³⁴⁵⁶⁷⁸⁹ ₀₁₂₃₄₅₆₇₈₉",
    ".,:;…!?¡¿ “”‘’«»‹› ()[]{} /\\| -‐‑‒–—― *†‡§¶ @&#%‰",
    "ÀÁÂÃÄÅĀĂĄÇĆČĎĐÈÉÊËĒĖĘĚĞĢĪĮÍÎÏĶĹĻĽŁŃŅŇÑÒÓÔÕÖØŌŐŒŔŘŚŠŞȘŤȚÙÚÛÜŪŮŰŲÝŸŹŻŽÞ",
    "àáâãäåāăąçćčďđèéêëēėęěğģīįíîïķĺļľłńņňñòóôõöøōőœŕřśšşșťțùúûüūůűųýÿźżžþßĳ",
]
NEW = [
    ("superiors", "H⁰¹²³⁴⁵⁶⁷⁸⁹  x²+y⁵=z⁹  10⁶ m", None),
    ("inferiors", "H₀₁₂₃₄₅₆₇₈₉  H₂O  CO₂  C₆H₁₂O₆", None),
    ("fractions", "½ ¼ ¾ ⅓ ⅔ ⅕ ⅖ ⅗ ⅘ ⅙ ⅚ ⅐ ⅛ ⅜ ⅝ ⅞ ⅑ ⅒ ↉", None),
    ("frac", "1/2 cup, 3/16 inch, 22/7, 365/366", ["frac"]),
    ("tnum", "1,111.10  2,048.75  9,876.54", ["tnum"]),
    ("proportional", "1,111.10  2,048.75  9,876.54", None),
    ("dashes", "1‒4 · 3–5 · a—b · ―quote · non‑breaking", None),
    ("symbols", "← ↑ → ↓ ↔ ↕ ↖ ↗ ↘ ↙  ◊ ∆ √ ∞  + − × ÷ = ≠", None),
]
KERN_PAIRS = ["YJ", "VJ", "TJ", "AJ", "“J", "(J", "LJ", "(j", "[j", "“j", ",j", "gj", "yj",
              "f)", "f]", "f?", "f”", "f’", "f!", "f*", "fo", "fe", "f.", "ff"]
KERN_WORDS = ["“Jupiter” (jade) [jam] of) if? off” Joy, Jet, jigs.", "YJ VJ TJ (j [j “j f) f] f? f” f!"]


def reference_fraunces(italic: bool) -> str:
    """Fraunces as Torrens Serif is cut from it, before any change: SOFT 100, opsz 72, WONK 1."""
    src = HERE / "source" / ("Fraunces-Italic-VF.ttf" if italic else "Fraunces-Roman-VF.ttf")
    out = Path("/tmp") / f"proof-fraunces-{'italic' if italic else 'roman'}.ttf"
    if not out.exists():
        f = instancer.instantiateVariableFont(TTFont(src), {"SOFT": 100, "opsz": 72, "WONK": 1})
        f.save(out)
    return str(out)


def font(path, size, weight):
    f = ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.RAQM)
    f.set_variation_by_axes([weight])
    return f


def label_font(size=22):
    return font(ROOT / "TorrensSerif-Variable.ttf", size, 400)


class Sheet:
    """Rows of text, added top to bottom, saved as one PNG."""

    def __init__(self, width=2400):
        self.width, self.rows = width, []

    def add(self, text, f, features=None, label=None, colour=INK, gap=0.35):
        self.rows.append((text, f, features, label, colour, gap))

    def space(self, h=30):
        self.rows.append((None, h, None, None, None, 0))

    def save(self, path, margin=60, label_w=260):
        lab = label_font()
        heights = []
        for text, f, *_rest in self.rows:
            if text is None:
                heights.append(f)
            else:
                heights.append(int(f.size * (1.2 + _rest[3])))
        im = Image.new("L", (self.width, sum(heights) + 2 * margin), PAPER)
        d = ImageDraw.Draw(im)
        y = margin
        for (text, f, feats, label, colour, _), h in zip(self.rows, heights):
            if text is not None:
                if label:
                    d.text((margin, y + f.size * 0.55), label, font=lab, fill=GREY)
                d.text((margin + label_w, y), text, font=f, fill=colour, features=feats)
            y += h
        im.save(path)
        print("wrote", path.relative_to(ROOT) if path.is_relative_to(ROOT) else path)


def styles():
    return ((False, ROOT / "TorrensSerif-Variable.ttf"), (True, ROOT / "TorrensSerif-Italic-Variable.ttf"))


def sheet_pangrams(out):
    s = Sheet()
    for italic, path in styles():
        for wname, w in WEIGHTS:
            for i, p in enumerate(PANGRAMS[:2]):
                s.add(p, font(path, 64, w), label=f"{wname}{' italic' if italic else ''}" if i == 0 else None)
            s.space(16)
        s.space(30)
    for wname, w in WEIGHTS:
        s.add("Fjords, jigs & jabs: Jakob’s jaunty fjeld, a fine fifth of jam.", font(ROOT / "TorrensSerif-Variable.ttf", 40, w), label=wname)
        s.add("Fjords, jigs & jabs: Jakob’s jaunty fjeld, a fine fifth of jam.", font(ROOT / "TorrensSerif-Italic-Variable.ttf", 40, w))
    s.save(out / "pangrams.png")


def sheet_alphabet(out):
    s = Sheet()
    for italic, path in styles():
        for i, line in enumerate(ALPHABET):
            size = 52 if i < 4 else 38
            s.add(line, font(path, size, 400), label=("italic" if italic else "roman") if i == 0 else None)
        s.space(40)
    s.save(out / "alphabet.png")


def sheet_new(out):
    s = Sheet()
    for italic, path in styles():
        for wname, w in WEIGHTS:
            for i, (name, text, feats) in enumerate(NEW):
                s.add(text, font(path, 46, w), feats, label=f"{wname}{' italic' if italic else ''}" if i == 0 else name)
            s.space(30)
    s.save(out / "new-glyphs.png")


def sheet_kerning(out, before: Path | None):
    """Roman only: the italic's J, j and f are Fraunces' own, so its kerning is unchanged."""
    s = Sheet()
    for italic, path in styles()[:1]:
        ref = reference_fraunces(italic)
        old = before / path.name if before else None
        for wname, w in (("regular", 400), ("black", 900)):
            tag = f"{wname}{' italic' if italic else ''}"
            line = "  ".join(KERN_PAIRS)
            s.add(line, font(ref, 44, w), label=f"Fraunces, {tag}", colour=GREY)
            if old:
                s.add(line, font(old, 44, w), label="before")
            s.add(line, font(path, 44, w), label="after")
            s.space(24)
        s.space(20)
    for italic, path in styles()[:1]:
        for text in KERN_WORDS:
            if before:
                s.add(text, font(before / path.name, 56, 400), label="before")
            s.add(text, font(path, 56, 400), label="after")
        s.space(20)
    s.save(out / "kerning.png")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--before", type=Path, help="folder with an earlier build, for before/after")
    ap.add_argument("--out", type=Path, default=ROOT / "proofs")
    args = ap.parse_args()
    args.out.mkdir(exist_ok=True)
    sheet_pangrams(args.out)
    sheet_alphabet(args.out)
    sheet_new(args.out)
    sheet_kerning(args.out, args.before)


if __name__ == "__main__":
    main()
