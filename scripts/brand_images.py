"""Draw the README's brand images: the logo SVGs and the PNG posters (social preview, hero, three steps, banners).

The look is the app's own, read from the code and copied here so the images need no build of the web app:
web/src/Logo.tsx (the paper box and the wordmark as paths), web/src/mascot.css (the box palette),
web/src/shell/tokens.css (the dawn sky, the matte card, the ember). The SVGs are written directly and carry no
font. The PNGs are HTML pages with Mona Sans (web/node_modules/@fontsource-variable/mona-sans) drawn by the
Chrome the tests use, so GitHub needs no font either. No network, no new pip dependency (Pillow is used only to
shrink the PNGs and to check their size when it is installed).

    uv run python scripts/brand_images.py [--only NAME ...] [--sheet PATH]
"""

# ruff: noqa: E501  (the HTML and SVG strings are one piece each; the wordmark path is one line)
from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
IMAGES = REPO / "docs" / "images"
BRAND = IMAGES / "brand"
FONT_FILE = (
    REPO / "web/node_modules/@fontsource-variable/mona-sans/files/mona-sans-latin-wdth-normal.woff2"
)
CHROME_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "google-chrome",
    "chromium",
)

# the mascot's palette (mascot.css) and the tokens the posters use (tokens.css)
INK, FACE, FLAP, CREASE, RED, EYE, PAPER = (
    "#141414",
    "#DDD6C9",
    "#F3EFE6",
    "#B9B1A1",
    "#E2492B",
    "#F6F2EA",
    "#F4F1E8",
)
TX, TX_SOFT, CARD, EMBER, EM, RAIL_TEXT = (
    "#17151c",
    "#443f4d",
    "#fffdfb",
    "#ff5b36",
    "#ba4e36",
    "#f6f2ea",
)
SKY = ("#fbf2e9", "#fae5d9", "#fbc4b3")  # dawn: top, middle (the page ground), horizon
SHADOW = "rgb(40 30 70 / 0.20)"
CARD_SHADOW = "0 0 0 1px rgb(23 21 28 / 0.07), 0 1px 2px rgb(40 30 70 / 0.08), 0 12px 30px rgb(40 30 70 / 0.15)"

# Logo.tsx: the wordmark "keepfold" (Mona Sans 118 % wide, weight 820), 1000 units to the em, drawn as paths
WORD = "M49 0V-729H242.2V-341.9L301.4 -401.1L449.7 -540.9H689.2L449 -325.3L693.7 0H458L343.1 -158.5L310.8 -208.4L242.2 -146.8V0H49ZM951.4 9.8Q852.5 9.8 782.6 -24.8Q712.8 -59.5 675.6 -121.6Q638.5 -183.8 638.5 -266.6Q638.5 -355.9 677.3 -419.2Q716.1 -482.6 786.6 -516.3Q857.1 -550 951.8 -550Q1060.8 -550 1132.5 -509Q1204.1 -468 1236.2 -394.9Q1268.4 -321.9 1257.8 -225.3H837.8Q838.5 -192.8 853.8 -170.7Q869.1 -148.6 896.4 -137.4Q923.8 -126.1 959.6 -126.1Q999.1 -126.1 1028.1 -139.7Q1057.1 -153.3 1065.6 -174.4H1253.4Q1243.6 -116.5 1202.8 -75.3Q1161.9 -34.1 1097.4 -12.2Q1032.8 9.8 951.4 9.8ZM833.5 -319.7 825.1 -331.2H1076L1065.9 -320.5Q1065.9 -352.5 1052.7 -374.6Q1039.5 -396.7 1014 -408Q988.5 -419.4 951.8 -419.4Q915.9 -419.4 889.8 -407.4Q863.7 -395.4 849.4 -373.1Q835.1 -350.7 833.5 -319.7ZM1588.4 9.8Q1489.5 9.8 1419.6 -24.8Q1349.8 -59.5 1312.6 -121.6Q1275.5 -183.8 1275.5 -266.6Q1275.5 -355.9 1314.3 -419.2Q1353.1 -482.6 1423.6 -516.3Q1494.1 -550 1588.8 -550Q1697.8 -550 1769.5 -509Q1841.1 -468 1873.2 -394.9Q1905.4 -321.9 1894.8 -225.3H1474.8Q1475.5 -192.8 1490.8 -170.7Q1506.1 -148.6 1533.4 -137.4Q1560.8 -126.1 1596.6 -126.1Q1636.1 -126.1 1665.1 -139.7Q1694.1 -153.3 1702.6 -174.4H1890.4Q1880.6 -116.5 1839.8 -75.3Q1798.9 -34.1 1734.4 -12.2Q1669.8 9.8 1588.4 9.8ZM1470.5 -319.7 1462.1 -331.2H1713L1702.9 -320.5Q1702.9 -352.5 1689.7 -374.6Q1676.5 -396.7 1651 -408Q1625.5 -419.4 1588.8 -419.4Q1552.9 -419.4 1526.8 -407.4Q1500.7 -395.4 1486.4 -373.1Q1472.1 -350.7 1470.5 -319.7ZM1928 167V-540.9H2110.3L2116.8 -462.4H2123.9Q2145.8 -501.2 2192 -525.3Q2238.2 -549.5 2307.9 -549.5Q2364.3 -549.5 2410 -530.2Q2455.6 -511 2489 -474.8Q2522.4 -438.7 2540.4 -386.8Q2558.5 -335 2558.5 -269.8Q2558.5 -183.6 2527.1 -120.8Q2495.8 -58 2439.1 -24.1Q2382.4 9.9 2306.7 9.9Q2266.8 9.9 2231.4 -0.9Q2196.1 -11.6 2169.6 -31.3Q2143.1 -51 2127.3 -78.1H2120.5V167H1928ZM2243.2 -137.1Q2281.3 -137.1 2308.2 -152.7Q2335.2 -168.2 2350 -198.1Q2364.8 -228.1 2364.8 -269.8Q2364.8 -312.2 2350.5 -341.6Q2336.1 -371 2309.2 -386.7Q2282.4 -402.4 2244.5 -402.4Q2204.8 -402.4 2177 -387.1Q2149.1 -371.7 2134.8 -345Q2120.5 -318.2 2120.5 -283.4V-257.1Q2120.5 -222.3 2135.1 -195.2Q2149.7 -168.1 2177.4 -152.6Q2205.2 -137.1 2243.2 -137.1ZM2643.9 0V-394.2H2555.5V-541H2643.9V-580.2Q2643.9 -652.1 2689.1 -690.5Q2734.3 -729 2818.6 -729H2959.4V-604.4H2881.6Q2858.4 -604.4 2847.4 -595.6Q2836.4 -586.7 2836.4 -566.3V-541H2949.2V-394.2H2836.4V0H2643.9ZM3256.5 9.9Q3185.4 9.9 3127.4 -8.6Q3069.5 -27.2 3027.8 -63.2Q2986.1 -99.3 2963.5 -151.4Q2941 -203.5 2941 -270.3Q2941 -358 2979.8 -420.6Q3018.6 -483.3 3089.3 -517Q3160 -550.7 3256.5 -550.7Q3327.6 -550.7 3385.5 -532.1Q3443.4 -513.6 3485.1 -477.5Q3526.8 -441.4 3549.3 -389.4Q3571.8 -337.4 3571.8 -270.3Q3571.8 -183.7 3533.4 -120.6Q3494.9 -57.5 3424.4 -23.8Q3353.9 9.9 3256.5 9.9ZM3256.5 -138.5Q3295.9 -138.5 3323.3 -153.9Q3350.8 -169.3 3365.1 -199Q3379.3 -228.6 3379.3 -270.3Q3379.3 -302.2 3371.2 -326.9Q3363 -351.6 3347.4 -368.5Q3331.8 -385.4 3308.9 -394.2Q3286 -402.9 3256.5 -402.9Q3217.7 -402.9 3190.2 -387.5Q3162.7 -372.1 3148.5 -342.6Q3134.2 -313 3134.2 -270.3Q3134.2 -238.5 3142.3 -214.1Q3150.5 -189.7 3166.1 -172.9Q3181.8 -156 3204.5 -147.3Q3227.1 -138.5 3256.5 -138.5ZM3603 0V-729H3795.5V0H3603ZM4079.3 9.1Q4023 9.1 3977 -10.2Q3931 -29.5 3897.6 -66.1Q3864.3 -102.7 3846.3 -154.6Q3828.2 -206.5 3828.2 -270.9Q3828.2 -357.5 3859.7 -420.2Q3891.2 -482.9 3948.2 -516.8Q4005.2 -550.8 4080.5 -550.8Q4120.8 -550.8 4155.9 -540.4Q4191 -530 4217.6 -510.4Q4244.3 -490.8 4259.4 -462.8H4266.8V-729H4459.4V0H4276.2L4270.6 -78.3H4262.5Q4241.5 -39.7 4195.2 -15.3Q4148.9 9.1 4079.3 9.1ZM4143.3 -138Q4182.5 -138 4210 -153.2Q4237.5 -168.5 4251.8 -195.7Q4266.2 -223 4266.2 -258V-283.8Q4266.2 -319.4 4251.6 -346.2Q4237 -372.9 4209.9 -388Q4182.9 -403.1 4144.5 -403.1Q4106 -403.1 4078.7 -387.6Q4051.4 -372.1 4036.9 -342.6Q4022.5 -313.1 4022.5 -270.9Q4022.5 -229.7 4036.7 -199.7Q4050.9 -169.8 4078 -153.9Q4105 -138 4143.3 -138Z"
W = 0.19  # wordmark units to mark units
WORD_X = 286 - 49 * W
BASE = 257.5  # the feet's baseline in mark units
LOCKUP_W = WORD_X + 4410 * W - 124
LOCKUP_H = BASE + 167 * W - 68
LOCKUP_RATIO = LOCKUP_W / 192  # lockup width per unit of mark height


# ---- the mark and the lockup (SVG fragments in Logo.tsx's coordinates) -------------------------


def mark_inner(on: str = "paper", *, legs: bool = True, eye: float = 5) -> str:
    """Logo.tsx's Mark: legs (optional), then the box. `on` is "paper" (a light ground) or "ink" (a dark one: the
    ink face gets a crease hairline and the legs an outline so they read)."""
    ink = on == "ink"
    leg_style = (
        f' stroke="{CREASE}" stroke-width="6.3" stroke-linejoin="round" paint-order="stroke"'
        if ink
        else ""
    )
    out = []
    if legs:
        out.append(
            f'<g fill="{INK}"{leg_style}><path d="M154 214L166 218L149 257H141Z"/>'
            '<path d="M188 225L198 222L197 246H190Z"/><path d="M220 216L230 213L245 257H237Z"/></g>'
        )
    out += [
        f'<path fill="{INK}" d="M131 125L161 92L178 103L215 94L205 110L256 128L182 147Z"/>',
        f'<path fill="{FACE}" d="M161 92L230 74Q235 74 238 79Q240 85 233 88L179 103Q170 104 161 92Z"/>',
        f'<path fill="{FACE}" d="M189 111L205 107L256 128L224 133Z"/>',
        f'<path fill="{FACE}" d="M131 125L182 147V226L131 203Z"/>',
        f'<path fill="{CREASE}" d="M131 125L157 174L182 226L155 176ZM182 147L156 177L131 203L158 174Z"/>',
        f'<path fill="{INK}" d="M182 147L256 128V206L182 226Z"/>',
        f'<path fill="{RED}" d="M175 125L204 118V131L182 147Z"/>',
        f'<path fill="{FLAP}" d="M131 125L159 118L193 133L182 147Z"/>',
        f'<g fill="{EYE}"><circle cx="203" cy="176" r="{eye}"/><circle cx="238" cy="166" r="{eye}"/></g>',
    ]
    if ink:
        out.append(
            f'<path fill="none" stroke="{CREASE}" stroke-width="6.3" stroke-linejoin="round" stroke-linecap="round" '
            'd="M182 147L256 128V206L182 226"/>'
        )
    return "".join(out)


def word_path(fill: str) -> str:
    return f'<path fill="{fill}" transform="translate({WORD_X:.2f} {BASE}) scale({W})" d="{WORD}"/>'


def mark_svg(on: str, title: str = "Keepfold") -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="124 68 140 192" width="140" height="192" role="img">'
        f"<title>{title}</title>{mark_inner(on)}</svg>\n"
    )


def lockup_svg(on: str) -> str:
    word = RAIL_TEXT if on == "ink" else TX
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="124 68 {LOCKUP_W:.1f} {LOCKUP_H:.1f}" '
        f'width="{round(LOCKUP_W)}" height="{round(LOCKUP_H)}" role="img"><title>Keepfold</title>'
        f"{mark_inner(on)}{word_path(word)}</svg>\n"
    )


def write_svgs() -> list[Path]:
    files = {
        # keepfold-mark.svg for a dark ground, -day for a light one (the names the old files had)
        "keepfold-mark.svg": mark_svg("ink"),
        "keepfold-mark-day.svg": mark_svg("paper"),
        "keepfold-wordmark.svg": lockup_svg("ink"),
        "keepfold-wordmark-day.svg": lockup_svg("paper"),
        "keepfold-lockup-light.svg": lockup_svg("paper"),
        "keepfold-lockup-dark.svg": lockup_svg("ink"),
    }
    out = []
    for name, body in files.items():
        p = BRAND / name
        p.write_bytes(body.encode())
        out.append(p)
    return out


# ---- HTML pieces for the posters ---------------------------------------------------------------


def box_html(
    h: float, *, legs: bool = True, style: str = "", eye: float = 5, glow: bool = False
) -> str:
    """The mascot box h px tall, as an absolutely placed SVG. `style` carries left/top (and a transform)."""
    ratio = 192 if legs else 162
    w = h * 140 / ratio
    halo = ""
    if glow:  # the ember light the flap gives when it saves: one soft radial, behind the box
        r = h * 0.3
        cx, cy = (190 - 124) / 140 * w, (127 - 68) / ratio * h
        halo = (
            f'<div style="position:absolute;left:{cx - r:.0f}px;top:{cy - r:.0f}px;width:{2 * r:.0f}px;height:{2 * r:.0f}px;'
            f'background:radial-gradient(closest-side,rgb(255 91 54 / .30),rgb(255 91 54 / 0));"></div>'
        )
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="124 68 140 {ratio}" width="{w:.1f}" height="{h:.1f}" '
        f'style="position:relative;display:block;overflow:visible">{mark_inner("paper", legs=legs, eye=eye)}</svg>'
    )
    return (
        f'<div style="position:absolute;width:{w:.1f}px;height:{h:.1f}px;{style}">{halo}{svg}</div>'
    )


def lockup_html(mark_h: float, style: str, word_fill: str = TX) -> str:
    unit = mark_h / 192
    w, h = LOCKUP_W * unit, LOCKUP_H * unit
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="124 68 {LOCKUP_W:.1f} {LOCKUP_H:.1f}" width="{w:.1f}" '
        f'height="{h:.1f}" style="display:block;overflow:visible">{mark_inner("paper")}{word_path(word_fill)}</svg>'
    )
    return f'<div style="position:absolute;width:{w:.1f}px;height:{h:.1f}px;{style}">{svg}</div>'


def feet_shadow(cx: float, y: float, rx: float, ry: float) -> str:
    return (
        f'<div style="position:absolute;left:{cx - rx:.0f}px;top:{y - ry:.0f}px;width:{2 * rx:.0f}px;height:{2 * ry:.0f}px;'
        f'background:radial-gradient(closest-side,{SHADOW},rgb(40 30 70 / 0));"></div>'
    )


def card_html(
    w: float, h: float, style: str, inner: str = "", *, fill: str = CARD, fold: float = 0
) -> str:
    """A matte paper card. `fold` > 0 turns the top-right corner over (a dog-ear). Shadow on the wrapper, so the
    clipped corner keeps a clean edge."""
    clip = (
        f"clip-path:polygon(0 0,calc(100% - {fold}px) 0,100% {fold}px,100% 100%,0 100%);"
        if fold
        else ""
    )
    ear = ""
    if fold:
        ear = (
            f'<div style="position:absolute;right:0;top:0;width:{fold}px;height:{fold}px;'
            "background:linear-gradient(45deg,#ddd6c9,#f3efe6 70%);"
            "clip-path:polygon(0 0,100% 100%,0 100%);border-bottom-left-radius:6px;"
            'filter:drop-shadow(-2px 3px 3px rgb(40 30 70 / .18));"></div>'
        )
    return (
        f'<div style="position:absolute;width:{w}px;height:{h}px;{style};filter:drop-shadow(0 1px 1px rgb(40 30 70 / .10)) '
        'drop-shadow(0 14px 22px rgb(40 30 70 / .16));">'
        f'<div style="position:absolute;inset:0;background:{fill};border-radius:{min(22, h // 8)}px;{clip}'
        f'box-shadow:inset 0 0 0 1px rgb(23 21 28 / .06);">{inner}</div>{ear}</div>'
    )


GRAIN = (
    "url(\"data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='240' height='240'>"
    "<filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='2' seed='7'/>"
    "<feColorMatrix values='0 0 0 0 .25  0 0 0 0 .2  0 0 0 0 .3  0 0 0 .55 0'/></filter>"
    "<rect width='100%' height='100%' filter='url(%23n)'/></svg>\")"
)


def sky_css(extra: str = "") -> str:
    return f"background:linear-gradient(in oklch 180deg,{SKY[0]} 0%,{SKY[1]} 55%,{SKY[2]} 100%);{extra}"


def page(w: int, h: int, body: str, extra_css: str = "") -> str:
    font = FONT_FILE.as_uri()
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
@font-face{{font-family:"Mona Sans";src:url("{font}") format("woff2-variations");font-weight:200 900;font-stretch:75% 125%}}
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{width:{w}px;height:{h}px;overflow:hidden}}
body{{position:relative;font-family:"Mona Sans",system-ui,sans-serif;color:{TX};-webkit-font-smoothing:antialiased;
  font-optical-sizing:auto;text-rendering:geometricPrecision}}
.t{{position:absolute;white-space:nowrap}}
.grain{{position:absolute;inset:0;background-image:{GRAIN};opacity:.035;mix-blend-mode:multiply;pointer-events:none}}
{extra_css}
</style></head><body>{body}</body></html>"""


def text(x, y, s, size, *, weight=500, stretch=100, color=TX, extra="") -> str:
    return (
        f'<div class="t" style="left:{x}px;top:{y}px;font-size:{size}px;font-weight:{weight};font-stretch:{stretch}%;'
        f'color:{color};line-height:1.2;{extra}">{s}</div>'
    )


def sun(x: str, y: str, rx: int, ry: int) -> str:
    return (
        f'<div style="position:absolute;inset:0;background:radial-gradient(ellipse {rx}px {ry}px at {x} {y},'
        'rgb(255 255 255 / .55),rgb(255 255 255 / 0));"></div>'
    )


# the card with the one kept fact: three lines, each led by an ember dot (the hero and the third step)
FACTS = ("2nd-year CS", "prefers Python", "exam 12 Jan")


def facts_html(size: float, gap: float, left: float, top: float) -> str:
    rows = []
    for i, f in enumerate(FACTS):
        y = top + i * (size * 1.2 + gap)
        d = size * 0.3
        rows.append(
            f'<div style="position:absolute;left:{left}px;top:{y + size * 0.6 - d / 2:.1f}px;width:{d:.1f}px;height:{d:.1f}px;'
            f'border-radius:50%;background:{EMBER}"></div>'
            f'<div class="t" style="left:{left + d + size * 0.38:.1f}px;top:{y:.1f}px;font-size:{size}px;font-weight:640;'
            f'font-stretch:108%;line-height:1.2;letter-spacing:-.01em">{f}</div>'
        )
    return "".join(rows)


def kept_card(style: str, *, scale: float = 1.0, footer: bool = True) -> str:
    """The folded card: 'Kept once' over the three facts, the file name under a hairline. 430 x 340 at scale 1
    (258 x 170 without the footer at 0.6)."""
    s = scale
    w, h = 430 * s, (340 if footer else 283) * s
    inner = text(
        34 * s,
        30 * s,
        f'<span style="color:{EMBER}">&#9679;</span>&nbsp;Kept once',
        21 * s,
        weight=620,
        stretch=108,
        color=EM,
    ) + facts_html(38 * s, 10 * s, 34 * s, 84 * s)
    if footer:
        inner += (
            f'<div style="position:absolute;left:{34 * s}px;right:{34 * s}px;top:{h - 70 * s}px;height:1px;background:rgb(23 21 28 / .12)"></div>'
            + text(
                34 * s,
                h - 52 * s,
                "me/profile.md",
                20 * s,
                weight=450,
                color=TX_SOFT,
                extra='font-family:Consolas,"Cascadia Mono",monospace;',
            )
        )
    return card_html(w, h, style, inner, fold=round(58 * s))


# ---- the posters --------------------------------------------------------------------------------


def social_html() -> str:
    w, h = 1280, 640
    mh = 200
    lw = LOCKUP_W * mh / 192
    x0 = (w - lw) / 2
    top = 150
    feet_y = top + (BASE - 68) / 192 * mh
    mark_cx = x0 + (193 - 124) / 192 * mh
    body = (
        f'<div style="position:absolute;inset:0;{sky_css()}"></div>'
        + sun("18%", "0%", 900, 460)
        + '<div class="grain"></div>'
        + feet_shadow(mark_cx, feet_y + 4, 118, 14)
        + lockup_html(mh, f"left:{x0:.1f}px;top:{top}px")
        + text(
            0,
            440,
            "One memory for every AI app.<br>On your computer.",
            46,
            weight=560,
            stretch=106,
            extra=f"width:{w}px;text-align:center;white-space:normal;line-height:1.28;letter-spacing:-.005em",
        )
        + text(
            0,
            574,
            "Free and open source &middot; Windows, Mac, Ubuntu",
            24,
            weight=480,
            color=TX_SOFT,
            extra=f"width:{w}px;text-align:center",
        )
    )
    return page(w, h, body)


def hero_html() -> str:
    w, h = 1600, 900
    desk = 560
    body = (
        f'<div style="position:absolute;left:0;top:0;width:{w}px;height:{desk + 30}px;{sky_css()}"></div>'
        + sun("20%", "10%", 1000, 520)
        # the paper desk: a flat band, a bright top edge, darker toward the viewer
        + f'<div style="position:absolute;left:0;top:{desk}px;width:{w}px;height:{h - desk}px;'
        f"background:linear-gradient(180deg,#f7f4ec 0%,{PAPER} 14%,#ebe6d9 100%);"
        'box-shadow:0 -1px 0 rgb(255 255 255 / .8),0 -10px 24px rgb(40 30 70 / .06)"></div>'
        + '<div class="grain" style="opacity:.05"></div>'
        # the box on the desk
        + feet_shadow(420, 722, 250, 28)
        + box_html(520, style="left:230px;top:210px", glow=True)
        # the card stack: two behind, the kept card in front, standing on the desk
        + feet_shadow(1060, 728, 300, 24)
        + card_html(
            480,
            366,
            "left:840px;top:360px;transform:rotate(6deg);transform-origin:50% 100%",
            fill="#ece6d8",
        )
        + card_html(
            480,
            366,
            "left:820px;top:360px;transform:rotate(-5deg);transform-origin:50% 100%",
            fill="#f3efe6",
        )
        + kept_card(
            "left:824px;top:350px;transform:rotate(-1.2deg);transform-origin:50% 100%", scale=1.12
        )
    )
    return page(w, h, body)


# three steps ---------------------------------------------------------------------------------------


def pill(x: float, y: float, label: str, *, dashed: bool = False) -> str:
    border = f"1.5px dashed {CREASE}" if dashed else "none"
    shadow = "none" if dashed else CARD_SHADOW
    bg = "transparent" if dashed else CARD
    color = TX_SOFT if dashed else TX
    return (
        f'<div style="position:absolute;left:{x}px;top:{y}px;width:128px;height:44px;border-radius:22px;background:{bg};'
        f"box-shadow:{shadow};border:{border};display:flex;align-items:center;justify-content:center;"
        f'font-size:20px;font-weight:600;font-stretch:104%;color:{color}">{label}</div>'
    )


def step1_art(ox: float, oy: float) -> str:
    """A folder with two plain files standing in it. The art box is 410 x 230 at (ox, oy)."""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="55 30 320 180" width="410" height="230" '
        f'style="position:absolute;left:{ox}px;top:{oy}px">'
        f'<path d="M95 52H168L184 72H316Q330 72 330 86V196Q330 206 320 206H105Q95 206 95 196Z" fill="{FACE}" stroke="{CREASE}" stroke-width="2" stroke-linejoin="round"/>'
        f'<g transform="rotate(-5 175 110)"><rect x="120" y="44" width="116" height="116" rx="8" fill="{CARD}" stroke="{CREASE}" stroke-width="1.5"/>'
        f'<path d="M136 72H212M136 90H220M136 108H198M136 126H212" stroke="#d3cbbb" stroke-width="5" stroke-linecap="round"/>'
        f'<circle cx="138" cy="58" r="4.5" fill="{EMBER}"/></g>'
        f'<g transform="rotate(6 255 110)"><rect x="214" y="52" width="104" height="108" rx="8" fill="{FLAP}" stroke="{CREASE}" stroke-width="1.5"/>'
        f'<path d="M230 82H296M230 100H288M230 118H300" stroke="#d3cbbb" stroke-width="5" stroke-linecap="round"/></g>'
        f'<path d="M95 100H316Q330 100 330 114V196Q330 206 320 206H105Q95 206 95 196Z" fill="{FLAP}" stroke="{CREASE}" stroke-width="2" stroke-linejoin="round"/>'
        f'<path d="M95 100Q95 100 330 100" stroke="#fff" stroke-width="1.5" opacity=".7"/>'
        f'<text x="112" y="190" font-size="18" font-weight="560" fill="{TX_SOFT}" font-family="Consolas,Cascadia Mono,monospace">Keepfold/</text>'
        "</svg>"
    )


def step2_art(ox: float, oy: float) -> str:
    """The box in the middle, six app pills round it, an ember line from each. The art box is 410 x 230."""
    cx, cy = ox + 205, oy + 118
    left = [("Claude", 14), ("Cursor", 92), ("VS Code", 170)]
    right = [("Codex", 14), ("Gemini CLI", 92), ("and more", 170)]
    lines, pills = [], []
    for side, items in ((0, left), (1, right)):
        for label, dy in items:
            px = ox + 6 if side == 0 else ox + 410 - 6 - 128
            py = oy + dy + 2
            ex = px + 128 if side == 0 else px
            lines.append(
                f'<path d="M{ex} {py + 22}C{(ex + cx) / 2} {py + 22},{(ex + cx) / 2} {cy},{cx + (-38 if side == 0 else 38)} {cy}" '
                f'fill="none" stroke="{EMBER}" stroke-width="2.2" stroke-linecap="round" opacity="{0.45 if label == "and more" else 1}"/>'
            )
            lines.append(f'<circle cx="{ex}" cy="{py + 22}" r="4.5" fill="{EMBER}"/>')
            pills.append(pill(px, py, label, dashed=label == "and more"))
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="900" style="position:absolute;left:0;top:0">{"".join(lines)}</svg>'
    return (
        svg
        + "".join(pills)
        + box_html(120, legs=True, style=f"left:{cx - 120 * 140 / 192 / 2:.1f}px;top:{cy - 70}px")
    )


def step3_art(ox: float, oy: float) -> str:
    """The mascot, glowing, beside the one kept card. The art box is 410 x 230."""
    return (
        feet_shadow(ox + 78, oy + 212, 70, 9)
        + box_html(190, style=f"left:{ox + 14}px;top:{oy + 22}px", glow=True)
        + feet_shadow(ox + 280, oy + 214, 120, 9)
        + kept_card(
            f"left:{ox + 152}px;top:{oy + 42}px;transform:rotate(-2deg);transform-origin:50% 100%",
            scale=0.6,
            footer=False,
        )
    )


def steps_html() -> str:
    w, h = 1600, 900
    cw, ch, gap = 450, 580, 45
    x0, y0 = 80, 168
    cards = [
        (
            "1",
            "Install it and pick a folder",
            "Everything lives as plain files on your computer.",
            step1_art,
        ),
        (
            "2",
            "Connect your AI apps",
            "One click for Claude, Cursor, VS Code, Codex, Gemini CLI and more.",
            step2_art,
        ),
        (
            "3",
            "It remembers as you go",
            "What you work on, decide and study is saved. Your next chat can pick it up.",
            step3_art,
        ),
    ]
    body = (
        f'<div style="position:absolute;inset:0;{sky_css()}"></div>'
        + sun("12%", "0%", 1100, 500)
        + '<div class="grain"></div>'
        + text(
            x0,
            50,
            "How Keepfold works",
            62,
            weight=740,
            stretch=114,
            extra="letter-spacing:-.015em",
        )
    )
    for i, (n, title, desc, art) in enumerate(cards):
        x = x0 + i * (cw + gap)
        body += f'<div style="position:absolute;left:{x}px;top:{y0}px;width:{cw}px;height:{ch}px;border-radius:30px;background:{CARD};box-shadow:{CARD_SHADOW}"></div>'
        body += (
            f'<div style="position:absolute;left:{x + 28}px;top:{y0 + 26}px;width:46px;height:46px;border-radius:50%;background:{EM};'
            f'color:#fff;display:flex;align-items:center;justify-content:center;font-size:25px;font-weight:700;font-stretch:112%">{n}</div>'
        )
        body += art(x + 20, y0 + 70)
        body += text(
            x + 34,
            y0 + 322,
            title,
            40,
            weight=700,
            stretch=108,
            extra=f"width:{cw - 68}px;white-space:normal;line-height:1.14;letter-spacing:-.012em;text-wrap:balance",
        )
        body += text(
            x + 34,
            y0 + 442,
            desc,
            26,
            weight=450,
            color=TX_SOFT,
            extra=f"width:{cw - 68}px;white-space:normal;line-height:1.38",
        )
        if i < 2:  # a small ember chevron between the cards
            body += (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="26" height="26" viewBox="0 0 26 26" style="position:absolute;left:{x + cw + (gap - 26) / 2}px;top:{y0 + ch / 2 - 13}px">'
                f'<path d="M8 3L18 13L8 23" fill="none" stroke="{EM}" stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round"/></svg>'
            )
    body += text(
        0,
        800,
        "Your notes stay on your computer. No account and no telemetry.",
        34,
        weight=560,
        stretch=106,
        extra=f"width:{w}px;text-align:center;letter-spacing:-.005em",
    )
    return page(w, h, body)


# banners ---------------------------------------------------------------------------------------------


def banner_html(w: int, h: int, *, text_x: float, mark_h: float, art_h: float) -> str:
    """The banner at its 1x size: the lockup and the line on the left, the box and a card on the right."""
    ty = h * 0.5 - mark_h * 0.8
    lw = LOCKUP_W * mark_h / 192
    line_size = round(mark_h * 0.27)
    feet = ty + (BASE - 68) / 192 * mark_h
    ax = w - 90 - art_h * 1.95  # the box, a gap, then the card ends 90 px from the edge
    base_y = h * 0.5 + art_h * 0.5
    card_s = art_h * 0.7 / 283  # the card without its file line, so the facts stay readable
    card_w, card_h = 430 * card_s, 283 * card_s
    body = (
        f'<div style="position:absolute;inset:0;{sky_css()}"></div>'
        + sun("14%", "0%", int(w * 0.7), int(h * 1.1))
        + '<div class="grain"></div>'
        + feet_shadow(text_x + (193 - 124) / 192 * mark_h, feet + 3, mark_h * 0.6, mark_h * 0.07)
        + lockup_html(mark_h, f"left:{text_x}px;top:{ty:.1f}px")
        + text(
            text_x,
            ty + mark_h * 1.36,
            "Keepfold is a memory for your AI apps<br>that lives on your own computer.",
            line_size,
            weight=520,
            stretch=104,
            color=TX,
            extra=f"line-height:1.3;white-space:normal;width:{lw + 80:.0f}px",
        )
        + feet_shadow(ax + art_h * 0.36, base_y + 3, art_h * 0.46, art_h * 0.06)
        + box_html(art_h, style=f"left:{ax:.1f}px;top:{base_y - art_h * 0.984:.1f}px", glow=True)
        + feet_shadow(ax + art_h * 1.2, base_y + 3, card_w * 0.55, art_h * 0.05)
        + kept_card(
            f"left:{ax + art_h * 0.84:.1f}px;top:{base_y - card_h:.1f}px;transform:rotate(-2deg);transform-origin:50% 100%",
            scale=card_s,
            footer=False,
        )
    )
    return page(w, h, body)


BANNERS = {
    "banner-x": (1500, 500, 1, {"text_x": 130, "mark_h": 124, "art_h": 270}),
    "banner-bluesky": (
        1500,
        500,
        2,
        {"text_x": 130, "mark_h": 124, "art_h": 270},
    ),  # the X design at twice the pixels
    "banner-linkedin": (1584, 396, 1, {"text_x": 330, "mark_h": 100, "art_h": 210}),
}


# ---- rendering ----------------------------------------------------------------------------------------


def chrome_path() -> str:
    for c in CHROME_CANDIDATES:
        if Path(c).exists() or shutil.which(c):
            return c
    raise SystemExit("Chrome not found")


def render(html: str, out: Path, w: int, h: int, scale: int = 1) -> None:
    with tempfile.TemporaryDirectory(prefix="brand_img_") as tmp:
        src = Path(tmp) / "page.html"
        src.write_bytes(html.encode())
        shot = Path(tmp) / "shot.png"
        cmd = [
            chrome_path(),
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            f"--user-data-dir={Path(tmp) / 'profile'}",
            f"--window-size={w},{h}",
            f"--force-device-scale-factor={scale}",
            "--virtual-time-budget=4000",
            "--allow-file-access-from-files",
            f"--screenshot={shot}",
            src.as_uri(),
        ]
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        out.parent.mkdir(parents=True, exist_ok=True)
        shrink(shot, out)


def hex_rgb(h: str) -> tuple[int, int, int]:
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def shrink(src: Path, out: Path, limit: int = 400_000) -> None:
    """Copy src to out as an optimised PNG. Past `limit` bytes (Chrome dithers the skies, which the PNG codec
    cannot squeeze) it becomes a 256-colour PNG whose palette is 240 adaptive colours plus the brand colours, so a
    small ember dot stays ember. Without Pillow the PNG is copied as Chrome wrote it."""
    try:
        from PIL import Image
    except ImportError:
        shutil.copyfile(src, out)
        return
    im = Image.open(src).convert("RGB")
    im.save(out, optimize=True)
    if out.stat().st_size <= limit:
        return
    keep = [
        hex_rgb(c)
        for c in (
            INK,
            FACE,
            FLAP,
            CREASE,
            RED,
            EYE,
            PAPER,
            TX,
            TX_SOFT,
            CARD,
            EMBER,
            EM,
            RAIL_TEXT,
            "#ffffff",
            "#ece6d8",
            "#ebe6d9",
        )
    ]
    adaptive = im.quantize(colors=256 - len(keep), method=Image.Quantize.MEDIANCUT).getpalette()[
        : 3 * (256 - len(keep))
    ]
    pal = Image.new("P", (1, 1))
    pal.putpalette(adaptive + [v for rgb in keep for v in rgb])
    for dither in (Image.Dither.FLOYDSTEINBERG, Image.Dither.NONE):
        im.quantize(palette=pal, dither=dither).save(out, optimize=True)
        if out.stat().st_size <= limit:
            return  # the dithered one first (smooth skies); undithered only if that is still too big


def targets() -> dict[str, tuple]:
    """name -> (output paths, html, width, height, device scale)."""
    t = {
        "social": (
            [IMAGES / "social-preview.png", BRAND / "social-preview.png"],
            social_html(),
            1280,
            640,
            1,
        ),
        "hero": ([IMAGES / "hero.png"], hero_html(), 1600, 900, 1),
        "steps": ([IMAGES / "three-steps.png"], steps_html(), 1600, 900, 1),
    }
    for name, (w, h, scale, kw) in BANNERS.items():
        t[name] = ([BRAND / f"{name}.png"], banner_html(w, h, **kw), w, h, scale)
    return t


def contact_sheet(paths: list[Path], out: Path) -> None:
    from PIL import Image, ImageDraw

    cell, pad = 560, 24
    thumbs = []
    for p in paths:
        im = Image.open(p).convert("RGB")
        im.thumbnail((cell, cell))
        thumbs.append((p.name, im))
    cols = 3
    rows = -(-len(thumbs) // cols)
    row_h = int(cell * 0.62 + 40 + pad)
    sheet = Image.new("RGB", (cols * (cell + pad) + pad, rows * row_h + pad), "#e8e4dc")
    draw = ImageDraw.Draw(sheet)
    for i, (name, im) in enumerate(thumbs):
        x = pad + (i % cols) * (cell + pad)
        y = pad + (i // cols) * row_h
        sheet.paste(im, (int(x), int(y)))
        draw.text((x, y + im.height + 6), name, fill="#17151c")
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--only", nargs="*", help="social hero steps banner-x banner-bluesky banner-linkedin svg"
    )
    ap.add_argument("--sheet", type=Path, help="also write a contact sheet of every output here")
    args = ap.parse_args()
    outs: list[Path] = []
    if not args.only or "svg" in args.only:
        outs += write_svgs()
    for name, (paths, html, w, h, scale) in targets().items():
        if args.only and name not in args.only:
            continue
        render(html, paths[0], w, h, scale)
        for extra in paths[1:]:
            shutil.copyfile(paths[0], extra)
        outs += paths
        print(name, "->", ", ".join(str(p.relative_to(REPO)) for p in paths))
    if args.sheet:
        contact_sheet([p for p in outs if p.suffix == ".png"], args.sheet)


if __name__ == "__main__":
    main()
