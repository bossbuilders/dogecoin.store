"""Build the ÐRIP brand assets (logo, mark, product art) as plain SVG.

Letterforms come from Archivo Black (SIL Open Font License), converted to outlines so the
logo renders the same everywhere and needs no font. The drips are drawn here.
Run:  python3 scripts/brand/make_drip.py
"""
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont

FONT = "/usr/share/fonts/truetype/google-fonts/ofl/archivoblack/ArchivoBlack-Regular.ttf"
ROOT = Path(__file__).resolve().parents[2]
BRAND = ROOT / "store/static/img/brand"
PRODUCTS = ROOT / "store/static/img/products/drip"
GOLD_STOPS = '<stop offset="0" stop-color="#FFE08A"/><stop offset=".45" stop-color="#F5C242"/><stop offset="1" stop-color="#C89D1F"/>'

font = TTFont(FONT)
gs = font.getGlyphSet()
cmap = font.getBestCmap()
UPM = font["head"].unitsPerEm


def glyph_path(ch, x, scale, baseline):
    name = cmap[ord(ch)]
    pen = SVGPathPen(gs)
    gs[name].draw(TransformPen(pen, (scale, 0, 0, -scale, x, baseline)))
    bp = BoundsPen(gs)
    gs[name].draw(bp)
    return pen.getCommands(), gs[name].width * scale, bp.bounds


def drip(x, top, width, length):
    """A drip hanging from y=top: soft shoulders, a neck, a rounded bulb at the end."""
    w = width / 2
    s = width * 0.32          # shoulder spread
    b = top + length
    return (f"M{x - w - s:.1f} {top:.1f} C{x - w - s * .35:.1f} {top:.1f} {x - w:.1f} {top + s * .5:.1f} {x - w:.1f} {top + s * 1.2:.1f} "
            f"L{x - w * .92:.1f} {b:.1f} C{x - w * .92:.1f} {b + width * .9:.1f} {x + w * .92:.1f} {b + width * .9:.1f} {x + w * .92:.1f} {b:.1f} "
            f"L{x + w:.1f} {top + s * 1.2:.1f} C{x + w:.1f} {top + s * .5:.1f} {x + w + s * .35:.1f} {top:.1f} {x + w + s:.1f} {top:.1f} Z")


def drop(x, y, r):
    return f"M{x:.1f} {y - r * 1.9:.1f} C{x + r * .25:.1f} {y - r * 1.1:.1f} {x + r:.1f} {y - r * .6:.1f} {x + r:.1f} {y:.1f} A{r:.1f} {r:.1f} 0 0 1 {x - r:.1f} {y:.1f} C{x - r:.1f} {y - r * .6:.1f} {x - r * .25:.1f} {y - r * 1.1:.1f} {x:.1f} {y - r * 1.9:.1f} Z"


def wordmark(size=200, gap=0.02, with_drips=True):
    """Return (svg_paths, width, height) for ÐRIP at cap height ~size."""
    scale = size / 700
    baseline = size * 1.12
    x = 0.0
    parts, d_bounds = [], None
    for i, ch in enumerate("ÐRIP"):
        cmd, adv, bounds = glyph_path(ch, x, scale, baseline)
        parts.append(cmd)
        if i == 0:
            d_bounds = (x + bounds[0] * scale, x + bounds[2] * scale)
        x += adv + size * gap
    drips = []
    if with_drips:
        x0, x1 = d_bounds
        wd = x1 - x0
        # Run off the bottom of the Ð: stem, bowl, and one long drip with a falling drop
        for fx, w, L in ((0.24, 0.11, 0.30), (0.50, 0.15, 0.62), (0.72, 0.10, 0.20)):
            drips.append(drip(x0 + wd * fx, baseline - 2, wd * w, size * L))
        drips.append(drop(x0 + wd * 0.50, baseline + size * 1.02, wd * 0.07))
        # a small one off the P, so the drip reads as the brand, not an accident
        drips.append(drip(x - adv * 0.78 - size * gap, baseline - 2, wd * 0.08, size * 0.16))
    height = baseline + (size * 1.12 if with_drips else size * 0.1)
    return "".join(f'<path d="{p}"/>' for p in parts + drips), x - size * gap, height


def svg(w, h, body, defs=""):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" role="img" aria-label="ÐRIP">'
            f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">{GOLD_STOPS}</linearGradient>{defs}</defs>{body}</svg>')


def logo_files():
    BRAND.mkdir(parents=True, exist_ok=True)
    paths, w, h = wordmark(200)
    pad = 24
    (BRAND / "drip-logo.svg").write_text(svg(w + pad * 2, h + pad, f'<g transform="translate({pad} {pad / 2})" fill="url(#g)">{paths}</g>'))
    (BRAND / "drip-logo-black.svg").write_text(svg(w + pad * 2, h + pad, f'<g transform="translate({pad} {pad / 2})" fill="#111">{paths}</g>'))
    # Mark: the dripping Ð alone (hat front, favicon, stickers)
    scale = 200 / 700
    cmd, adv, b = glyph_path("Ð", 0, scale, 210)
    x0, x1 = b[0] * scale, b[2] * scale
    wd = x1 - x0
    dr = [drip(x0 + wd * fx, 208, wd * w_, 200 * L) for fx, w_, L in ((0.24, 0.11, 0.30), (0.50, 0.15, 0.62), (0.72, 0.10, 0.20))]
    dr.append(drop(x0 + wd * 0.50, 210 + 200 * 1.02, wd * 0.07))
    body = "".join(f'<path d="{p}"/>' for p in [cmd] + dr)
    (BRAND / "drip-mark.svg").write_text(svg(adv + 40, 500, f'<g transform="translate(20 20)" fill="url(#g)">{body}</g>'))
    return paths, w, h


BG = ('<radialGradient id="bg" cx="50%" cy="38%" r="75%"><stop offset="0" stop-color="#1c1c1c"/><stop offset="1" stop-color="#050505"/></radialGradient>'
      '<filter id="soft" x="-20%" y="-20%" width="140%" height="140%"><feDropShadow dx="0" dy="18" stdDeviation="18" flood-color="#000" flood-opacity=".55"/></filter>')
CLOTH = {"black": ("#2a2a2a", "#141414", "#0a0a0a"), "bone": ("#e9e3d6", "#cfc7b6", "#b9b09c"), "grey": ("#6d6d6d", "#4c4c4c", "#3a3a3a")}


def cloth_defs(color):
    a, b, _ = CLOTH[color]
    return f'<linearGradient id="cloth" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{a}"/><stop offset="1" stop-color="{b}"/></linearGradient>'


def print_mark(paths, w, h, cx, cy, width, color="url(#g)"):
    s = width / w
    return f'<g transform="translate({cx - width / 2:.1f} {cy:.1f}) scale({s:.4f})" fill="{color}">{paths}</g>'


def garment(kind, color, paths, w, h):
    a, b, edge = CLOTH[color]
    ink = "#111" if color == "bone" else "url(#g)"
    if kind == "tee":
        shape = ('<path d="M335 230 Q400 200 430 196 Q500 250 570 196 Q600 200 665 230 L820 330 L760 445 L690 410 L690 820 Q500 850 310 820 L310 410 L240 445 L180 330 Z" fill="url(#cloth)"/>'
                 f'<path d="M430 196 Q500 262 570 196" fill="none" stroke="{edge}" stroke-width="14"/>')
        art = print_mark(paths, w, h, 500, 320, 300, ink)
    elif kind == "hoodie":
        shape = ('<path d="M330 260 Q360 175 500 160 Q640 175 670 260 L820 360 L800 800 L725 800 L700 470 L700 840 Q500 870 300 840 L300 470 L275 800 L200 800 L180 360 Z" fill="url(#cloth)"/>'
                 f'<path d="M405 255 Q500 330 595 255 Q575 195 500 188 Q425 195 405 255 Z" fill="{edge}"/>'
                 f'<path d="M470 300 L462 420 M530 300 L538 420" stroke="{b}" stroke-width="7" stroke-linecap="round"/>'
                 f'<path d="M390 650 L610 650 L640 770 L360 770 Z" fill="none" stroke="{edge}" stroke-width="6" opacity=".7"/>')
        art = print_mark(paths, w, h, 500, 430, 270, ink)
    elif kind == "hat":
        shape = ('<path d="M250 560 Q260 330 500 300 Q740 330 750 560 Z" fill="url(#cloth)"/>'
                 f'<path d="M230 560 Q500 600 770 560 Q800 610 760 640 Q500 700 240 640 Q200 610 230 560 Z" fill="{edge}"/>'
                 f'<path d="M500 300 L500 560" stroke="{b}" stroke-width="5"/><circle cx="500" cy="303" r="12" fill="{b}"/>')
        art = print_mark(paths, w, h, 500, 395, 190, ink)
    else:  # tuque
        rib = "".join(f'<path d="M{x} 600 L{x} 700" stroke="{b}" stroke-width="6"/>' for x in range(300, 701, 25))
        shape = ('<path d="M300 610 Q290 330 500 290 Q710 330 700 610 Z" fill="url(#cloth)"/>'
                 f'<rect x="280" y="590" width="440" height="120" rx="26" fill="url(#cloth)" stroke="{edge}" stroke-width="4"/>{rib}'
                 f'<circle cx="500" cy="270" r="46" fill="url(#cloth)" stroke="{edge}" stroke-width="4"/>')
        art = '<rect x="410" y="615" width="180" height="70" rx="6" fill="#0b0b0b" stroke="#C89D1F" stroke-width="3"/>' + \
              print_mark(paths, w, h, 500, 624, 140, "url(#g)")
    body = f'<rect width="1000" height="1000" fill="url(#bg)"/><g filter="url(#soft)">{shape}</g>{art}'
    return svg(1000, 1000, body, BG + cloth_defs(color))


def products(paths, w, h):
    PRODUCTS.mkdir(parents=True, exist_ok=True)
    for kind, colors in (("tee", ("black", "bone")), ("hoodie", ("black", "grey")), ("hat", ("black",)), ("tuque", ("black", "grey"))):
        for c in colors:
            (PRODUCTS / f"{kind}-{c}.svg").write_text(garment(kind, c, paths, w, h))


if __name__ == "__main__":
    p, w, h = logo_files()
    tight, tw, th = wordmark(200)
    products(tight, tw, th)
    print("ok", round(w), round(h))
