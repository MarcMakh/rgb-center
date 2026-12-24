"""Draws rgb-fan.ico, a lit case fan. Rerun after changing the design."""
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent.parent / "rgb-fan.ico"
N, SS = 256, 4
S = N * SS
STOPS = ["#ff2d95", "#8b3dff", "#2f7bff", "#00e0ff", "#2dffa8", "#ffd23d", "#ff6a2d"]


def wheel():
    """Rainbow around the centre, starting at the top."""
    y, x = np.mgrid[0:S, 0:S] - S / 2 + .5
    a = (np.arctan2(x, -y) / (2 * np.pi)) % 1 * len(STOPS)
    c = np.array([[int(h[i:i + 2], 16) for i in (1, 3, 5)] for h in STOPS], float)
    i = a.astype(int) % len(STOPS)
    f = (a % 1)[..., None]
    f = f * f * (3 - 2 * f)
    return Image.fromarray((c[i] * (1 - f) + c[(i + 1) % len(STOPS)] * f).astype(np.uint8))


def ring(draw, r, width, v=255):
    c = S / 2
    draw.ellipse([c - r, c - r, c + r, c + r], outline=v, width=round(width))


def blades(simple):
    m = Image.new("L", (S, S))
    d, n, c = ImageDraw.Draw(m), 5 if simple else 7, S / 2
    r0, r1 = S * .10, S * (.30 if simple else .305)
    sweep, wide = math.radians(48), math.radians(360 / n * (.60 if simple else .68))
    for k in range(n):
        base, lead, trail = 2 * math.pi * k / n, [], []
        for t in np.linspace(0, 1.25, 75):
            r, a = r0 + (r1 - r0) * t, base + sweep * t ** 1.15
            w = wide * (.62 + .38 * t)
            lead.append((c + r * math.sin(a + w / 2), c - r * math.cos(a + w / 2)))
            trail.append((c + r * math.sin(a - w / 2), c - r * math.cos(a - w / 2)))
        d.polygon(lead + trail[::-1], fill=255)
    edge = Image.new("L", (S, S))       # round off the blade tips
    ImageDraw.Draw(edge).ellipse([c - r1, c - r1, c + r1, c + r1], fill=255)
    return ImageChops.multiply(m, edge)


def draw(simple=False):
    """simple: bolder shapes for the 16 to 32 px sizes."""
    c, colours = S / 2, wheel()
    tile = Image.new("L", (S, S))
    pad = S * (.0 if simple else .02)
    ImageDraw.Draw(tile).rounded_rectangle([pad, pad, S - pad - 1, S - pad - 1], S * .22, fill=255)
    y = np.linspace(0, 1, S)[:, None, None]
    bg = np.array([27, 30, 46]) * (1 - y) + np.array([8, 9, 15]) * y
    img = Image.fromarray(np.broadcast_to(bg, (S, S, 3)).astype(np.uint8))

    halo, blade = Image.new("L", (S, S)), blades(simple)
    ring(ImageDraw.Draw(halo), S * (.43 if simple else .405), S * (.085 if simple else .05))
    lit = Image.new("L", (S, S))
    lit.paste(halo)
    lit.paste(255, mask=blade)
    glow = np.zeros((S, S), float)
    for blur, k in ((.075, .75), (.03, .55)):
        # Blurred at a quarter of the size: the same look, much faster.
        g = lit.resize((S // 4, S // 4)).filter(ImageFilter.GaussianBlur(S / 4 * blur)).resize((S, S), Image.BICUBIC)
        glow += np.asarray(g) * k * (.45 if simple else 1)
    if not simple:
        # Less glow behind the blades keeps the gaps between them dark.
        glow *= np.where(np.hypot(*(np.mgrid[0:S, 0:S] - c)) < S * .33, .45, 1)
    img = Image.composite(colours, img, Image.fromarray(np.clip(glow, 0, 235).astype(np.uint8)))
    img = Image.composite(colours, img, blade)
    if not simple:
        shade = np.clip(1 - np.hypot(*(np.mgrid[0:S, 0:S] - c)) / (S * .31), 0, 1) * 150
        img = Image.composite(Image.new("RGB", (S, S), "#0b0d16"), img,
                              Image.fromarray((np.asarray(blade) / 255 * shade).astype(np.uint8)))
    img = Image.composite(colours, img, halo)
    if not simple:
        core = Image.new("L", (S, S))
        ring(ImageDraw.Draw(core), S * .388, S * .014, 200)
        img = Image.composite(Image.new("RGB", (S, S), "white"), img, core.filter(ImageFilter.GaussianBlur(S * .004)))
    d = ImageDraw.Draw(img)
    r = S * (.115 if simple else .105)
    d.ellipse([c - r, c - r, c + r, c + r], fill="#10131f")
    r = S * (.06 if simple else .052)
    d.ellipse([c - r, c - r, c + r, c + r], fill="white")
    img.putalpha(tile)
    return img


if __name__ == "__main__":
    full, small = draw(), draw(simple=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    imgs = [(small if n <= 32 else full).resize((n, n), Image.LANCZOS) for n in sizes]
    imgs[-1].save(OUT, sizes=[(n, n) for n in sizes], append_images=imgs[:-1])
    print("saved", OUT)
