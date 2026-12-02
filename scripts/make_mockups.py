"""Generate vector product renders for development data and studio print areas.
Run: python3 scripts/make_mockups.py  (writes store/static/img/products/*.svg)"""
import os
from fontTools.ttLib import TTFont
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen

OUT = os.path.join(os.path.dirname(__file__), "..", "store", "static", "img", "products")
CARDO = "/usr/share/fonts/truetype/google-fonts/ofl/cardo/Cardo-Bold.ttf"
f = TTFont(CARDO); gs = f.getGlyphSet(); cmap = f.getBestCmap(); upm = f["head"].unitsPerEm

def text_path(s, size, x, y, anchor="middle", track=0):
    adv = [f["hmtx"][cmap[ord(c)]][0] * size / upm for c in s]
    total = sum(adv) + track * (len(s) - 1)
    cx = x - total / 2 if anchor == "middle" else x
    parts = []
    for c, a in zip(s, adv):
        if c != " ":
            pen = SVGPathPen(gs); sc = size / upm
            gs[cmap[ord(c)]].draw(TransformPen(pen, (sc, 0, 0, -sc, cx, y)))
            parts.append(pen.getCommands())
        cx += a + track
    return " ".join(parts)

GOLD = "url(#gold)"
def defs(bg1, bg2, cloth, cloth_hi):
    return f'''<defs>
<radialGradient id="bg" cx="50%" cy="38%" r="75%"><stop offset="0" stop-color="{bg1}"/><stop offset="1" stop-color="{bg2}"/></radialGradient>
<linearGradient id="cloth" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{cloth_hi}"/><stop offset="1" stop-color="{cloth}"/></linearGradient>
<linearGradient id="gold" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#FFE08A"/><stop offset=".45" stop-color="#F5C242"/><stop offset="1" stop-color="#C89D1F"/></linearGradient>
<filter id="soft" x="-20%" y="-20%" width="140%" height="140%"><feDropShadow dx="0" dy="18" stdDeviation="18" flood-color="#000" flood-opacity=".55"/></filter>
</defs><rect width="1000" height="1000" fill="url(#bg)"/>'''

def mark(cx, cy, size, sub=None):
    p = f'<path d="{text_path("Ð", size, cx, cy + size*0.33)}" fill="{GOLD}"/>'
    if sub:
        p += f'<path d="{text_path(sub, size*0.16, cx, cy + size*0.62, track=size*0.03)}" fill="{GOLD}"/>'
    return p

def svg(body, cloth="#151515", hi="#262626", bg=("#1c1c1c", "#050505")):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000">{defs(bg[0], bg[1], cloth, hi)}{body}</svg>'

TEE = "M340 190 L420 165 Q500 215 580 165 L660 190 L815 285 L760 410 L690 375 L690 840 Q500 860 310 840 L310 375 L240 410 L185 285 Z"
HOODIE = ("M345 230 Q500 110 655 230 L800 320 L850 640 L770 660 L700 420 L700 850 Q500 875 300 850 L300 420 L230 660 L150 640 L200 320 Z")
HOOD = "M380 235 Q500 140 620 235 Q600 330 500 345 Q400 330 380 235 Z"
CREW = "M345 210 Q500 250 655 210 L800 310 L850 650 L770 670 L700 420 L700 840 Q500 865 300 840 L300 420 L230 670 L150 650 L200 310 Z"

items = {}
items["tee-black"] = svg(f'<g filter="url(#soft)"><path d="{TEE}" fill="url(#cloth)"/><path d="M420 165 Q500 215 580 165" fill="none" stroke="#333" stroke-width="10"/></g>' + mark(500, 450, 210, "DOGECOIN.STORE"))
items["tee-white"] = svg(f'<g filter="url(#soft)"><path d="{TEE}" fill="url(#cloth)"/><path d="M420 165 Q500 215 580 165" fill="none" stroke="#cfcfcf" stroke-width="10"/></g>' + f'<path d="{text_path("Ð", 210, 500, 519)}" fill="#111"/>' + f'<path d="{text_path("DOGECOIN.STORE", 26, 500, 578, track=4)}" fill="#111"/>', cloth="#e9e6df", hi="#ffffff")
items["hoodie"] = svg(f'<g filter="url(#soft)"><path d="{HOODIE}" fill="url(#cloth)"/><path d="{HOOD}" fill="#0c0c0c"/><path d="M470 345 L465 470 M530 345 L535 470" stroke="#3a3a3a" stroke-width="6"/><path d="M380 690 L620 690 L600 780 L400 780 Z" fill="#0f0f0f" opacity=".7"/></g>' + mark(500, 540, 150, "BOSSOS"))
items["crewneck"] = svg(f'<g filter="url(#soft)"><path d="{CREW}" fill="url(#cloth)"/><path d="M345 210 Q500 250 655 210 Q500 290 345 210" fill="#0e0e0e"/></g>' + f'<path d="{text_path("Do Only Good", 54, 500, 470, track=2)}" fill="{GOLD}"/><path d="{text_path("Everyday", 54, 500, 535, track=2)}" fill="{GOLD}"/>', cloth="#1d1a14", hi="#2c271d")
items["cap"] = svg('<g filter="url(#soft)"><path d="M250 560 Q260 330 500 300 Q740 330 750 560 Z" fill="url(#cloth)"/><path d="M230 560 Q500 600 770 560 Q800 610 760 640 Q500 700 240 640 Q200 610 230 560 Z" fill="#0b0b0b"/><path d="M500 300 L500 560" stroke="#2b2b2b" stroke-width="5"/><circle cx="500" cy="303" r="12" fill="#2b2b2b"/></g>' + mark(500, 430, 120))
items["mug"] = svg('<g filter="url(#soft)"><path d="M300 300 L640 300 L630 760 Q470 790 310 760 Z" fill="url(#cloth)"/><ellipse cx="470" cy="300" rx="170" ry="34" fill="#0a0a0a" stroke="#2a2a2a" stroke-width="6"/><path d="M640 380 Q780 380 770 520 Q760 650 632 640" fill="none" stroke="#1c1c1c" stroke-width="44"/></g>' + mark(470, 520, 170, "PAY WITH Ð"))
items["tote"] = svg('<g filter="url(#soft)"><path d="M390 300 Q390 170 500 170 Q610 170 610 300" fill="none" stroke="#d9cfb8" stroke-width="26"/><path d="M290 300 L710 300 L740 830 L260 830 Z" fill="url(#cloth)"/></g>' + f'<path d="{text_path("Shop. Create.", 50, 500, 520)}" fill="#141414"/><path d="{text_path("Pay with Ð.", 50, 500, 590)}" fill="#141414"/>', cloth="#d8ccb0", hi="#efe6d2", bg=("#232019", "#070605"))
items["stickers"] = svg('<g filter="url(#soft)">' + "".join(
    f'<g transform="translate({x} {y}) rotate({r})"><circle r="{s}" fill="#111" stroke="#F5C242" stroke-width="10"/>'
    f'<path d="{text_path("Ð", s*1.2, 0, s*0.4)}" fill="{GOLD}"/></g>'
    for x, y, s, r in ((360, 380, 170, -8), (650, 430, 130, 10), (470, 700, 120, 4), (720, 720, 90, -12))) + "</g>")
items["phone-case"] = svg('<g filter="url(#soft)"><rect x="350" y="150" width="300" height="620" rx="54" fill="url(#cloth)"/><rect x="385" y="185" width="110" height="140" rx="30" fill="#0a0a0a" stroke="#333" stroke-width="5"/><circle cx="420" cy="220" r="22" fill="#1a1a1a"/><circle cx="460" cy="290" r="22" fill="#1a1a1a"/></g>' + mark(500, 520, 160))
items["drip-tee"] = svg(f'<g filter="url(#soft)"><path d="{TEE}" fill="url(#cloth)"/></g>' + f'<path d="{text_path("ÐRIP", 150, 500, 500, track=6)}" fill="{GOLD}"/>' +
    "".join(f'<path d="M{x} 505 L{x} {505+h} Q{x+9} {520+h} {x+18} {505+h} L{x+18} 505 Z" fill="{GOLD}"/>' for x, h in ((395, 60), (470, 110), (560, 40), (610, 85))))

os.makedirs(OUT, exist_ok=True)
for name, s in items.items():
    open(os.path.join(OUT, name + ".svg"), "w").write(s)
print("wrote", len(items), "renders to", os.path.abspath(OUT))
