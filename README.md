# Torrens Serif 1.0

A soft serif display family. Variable weight from 100 to 900, upright and italic.

Torrens Serif is a **modified [Fraunces](https://github.com/undercasetype/Fraunces) under a new name**, not a typeface drawn from scratch. The letterform design is Phaedra Charles and Flavia Zimbardi's, of Undercase Type, and is open source under the SIL Open Font License 1.1. What Torrens Serif adds is the recipe and the packaging:

- Softness pinned at the maximum, so serifs and terminals are fully rounded.
- Optical size pinned at 72, the cut meant for headings: sturdy strokes, tight spacing.
- Weight kept as a live axis, with the default moved from Black to Regular.
- Upright `h m n s` and a plain `&` as the defaults. Fraunces' leaning "wonky" letters are still in the font behind `ss01`, and its swash ampersand behind `ss02`.
- Overlap flags set on the variable outlines so macOS and iOS fill them cleanly.
- **Straightened J, j and f.** Fraunces bends the stems of these three letters sideways just before the hook. Here the stems run straight. The hooks are the original curves and ball terminals, slid into place and tightened, so they match the other letters at every weight. The f is about 4% wider at Regular so its hook clears tall neighbors by the same margin as before, and ff, fi, fl and the other glyphs built from these letters follow. The italic was conventional already and is unchanged.

698 glyphs and about 42,000 kerned pairs, the same coverage as Fraunces.

This is the first public release. It continues from earlier private builds made under the name Brooklyn Orchard.

See it in use, and try it on your own words, at [bybrooklyn.dev/projects/torrens-serif](https://bybrooklyn.dev/projects/torrens-serif/).

## Files

| File | Use |
|---|---|
| `TorrensSerif-Variable.woff2` | Website, upright. All weights in 85 KB. |
| `TorrensSerif-Italic-Variable.woff2` | Website, italic. |
| `fonts.css` | The two `@font-face` rules plus helper classes. |
| `TorrensSerif-Variable.ttf`, `TorrensSerif-Italic-Variable.ttf` | Desktop install, variable. |
| `static/` | One TTF and WOFF2 per weight and style, for apps that can't use variable fonts. |
| `specimen.html` | Type tester. Open it from this folder. |
| `build/` | The script and sources that produce everything above. |

Install either the two variable TTFs or the static TTFs on a computer, not both. They share a family name and will collide.

## On a website

Copy `fonts.css` and the two `-Variable.woff2` files into the same folder, then:

```html
<link rel="stylesheet" href="/fonts/fonts.css">
```

```css
h1, h2 { font-family: "Torrens Serif", Georgia, serif; font-weight: 400; line-height: 1.12; }
h1 em  { font-style: italic; }             /* real italics, not a slanted fake */
.logo  { font-weight: 560; }               /* any value from 100 to 900 */
.fancy { font-feature-settings: "ss01", "ss02"; }   /* wonky letters + swash ampersand */
```

## Rebuild or rename

```sh
pip install "fonttools[woff]" skia-pathops
python3 build/build.py --family "New Name"
```

That renames every font file, every internal name record, the CSS and the specimen in one pass. The knobs at the top of `build/build.py` change the design recipe:

| Knob | Default | What it does |
|---|---|---|
| `SOFT` | 100 | 0 gives crisp serifs, 100 fully rounded. |
| `OPSZ` | 72 | 9 is wide and sturdy for small text, 144 is tight and high contrast. |
| `WONKY_DEFAULT` | False | True makes the leaning h m n s the base letters, as stock Fraunces does at large sizes. |
| `SWASH_AMPERSAND_DEFAULT` | False | True makes the swash ampersand the base. |
| `J_STYLE` | "baseline" | "descending" hangs the J's hook below the baseline. "original" restores Fraunces' J. |
| `J_LOWER_STYLE` | "straight" | "original" restores Fraunces' lowercase j. |
| `F_STYLE` | "straight" | "original" restores Fraunces' lowercase f. |
| `WEIGHTS` | Thin to Black | Which static cuts and named instances get written. |

## License and credit

Fraunces is Copyright 2018 The Fraunces Project Authors and licensed under the SIL Open Font License 1.1. Because Torrens Serif is a modified version, it is under the same license. See `OFL.txt`. In short, and this is a summary rather than legal advice:

- You can use it anywhere, including commercial sites and products, embed it and modify it.
- If you pass the font files on, `OFL.txt` and the copyright notice go with them, and the files stay under the OFL.
- The font files can't be sold on their own.
- Don't name a modified version "Fraunces", and don't use its designers' names to promote yours. Crediting them, as this file does, is fine.

## Limits

- One optical size. It is a heading cut, so it runs tight in long paragraphs.
- No small caps and no figure-style alternates. Fraunces doesn't have them either.
- The static fonts are unhinted, like the source. They render well on current systems.
