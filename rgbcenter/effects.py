"""Effects as pure functions: LED coordinates + time -> RGB floats (0..1)."""
from __future__ import annotations

import numpy as np


def hsv(h, s=1.0, v=1.0):
    h = np.asarray(h, float) % 1.0
    k = (np.array([5.0, 3.0, 1.0]) + h[..., None] * 6) % 6
    s, v = np.asarray(s, float), np.asarray(v, float)
    f = np.clip(np.minimum(k, 4 - k), 0, 1)
    return v[..., None] * (1 - s[..., None] * f) if v.ndim else v * (1 - s * f)


def even(c):
    """Hue colours at a constant light output, so yellow is not twice as bright as red.

    Works on the squared values because render() applies a gamma of 2.
    """
    c = np.asarray(c, float)
    return c / np.sqrt((c ** 2).sum(-1, keepdims=True))


def level(cols):
    """Colours that take turns: hold white and pastels near one LED's worth of light.

    White drives red, green and blue together, about three times the light of a
    pure colour, so it flashed each time it came round. Single colours are left alone.
    """
    c = np.asarray(cols, float)
    if len(c) < 2:
        return c
    light = (c ** 2).sum(1, keepdims=True)
    return c * np.sqrt(np.minimum(1, 1.2 / np.maximum(light, 1e-6)))


def palette(p, cols):
    """Smooth looping gradient through cols; p in 0..1.

    Blends the light itself (squared values): blending before the gamma made
    every change of colour dip to about half brightness, which looked like a flash.
    """
    c = level(cols)
    x = (np.asarray(p, float) % 1.0) * len(c)
    i = np.floor(x).astype(int) % len(c)
    f = (x - np.floor(x))[..., None]
    return np.sqrt(c[i] ** 2 * (1 - f) + c[(i + 1) % len(c)] ** 2 * f)


def ramp(p, cols):
    """Gradient from the first colour (p=0) to the last (p=1), blended as light."""
    c = level(cols)
    x = np.clip(np.asarray(p, float), 0, 1) * (len(c) - 1)
    i = np.minimum(x.astype(int), max(len(c) - 2, 0))
    f = (x - i)[..., None]
    return np.sqrt(c[i] ** 2 * (1 - f) + c[np.minimum(i + 1, len(c) - 1)] ** 2 * f)


def _add(amp, cols):
    """Overlapping lights (one row each) added together, without shifting the hue where they get too bright."""
    c = np.asarray(cols, float) ** 2
    light = np.einsum("kn,knc->nc" if c.ndim == 3 else "kn,kc->nc", np.asarray(amp, float) ** 2, c)
    return np.sqrt(light / np.maximum(1, light.max(1, keepdims=True)))


def _hash(n):
    """Repeatable random number, 0..1."""
    return np.modf(np.abs(np.sin(np.asarray(n, float) * 12.9898 + 4.1) * 43758.5453))[0]


def _loop(u, ctx):
    """Position, and how many repeats until the pattern starts again.

    Around a fan it must join up after one, and each fan gets its own offset.
    Along the case it can run longer, so it looks less regular.
    """
    return (u + 0.618 * ctx["unit"], 1) if ctx.get("ring") else (u, 3)


def _bands(ctx):
    """Wave counts per repeat: whole numbers join up around a fan, odd ones never quite line up."""
    return (1, 2, 3) if ctx.get("ring") else (0.62, 1.43, 2.31)


def _noise(i, t):
    """Repeatable smooth noise per LED, 0..1."""
    def h(n):
        return np.modf(np.abs(np.sin(i * 12.9898 + n * 78.233) * 43758.5453))[0]
    n = np.floor(t)
    f = t - n
    f = f * f * (3 - 2 * f)
    return h(n) * (1 - f) + h(n + 1) * f


def static(u, idx, t, cols, ctx):
    return np.repeat(np.asarray(cols[:1], float), len(u), 0)


def breathing(u, idx, t, cols, ctx):
    n = int(t / 4) % len(cols)
    lvl = 0.04 + 0.96 * (0.5 - 0.5 * np.cos(t / 4 * 2 * np.pi)) ** 1.6
    return np.repeat(level(cols)[n:n + 1], len(u), 0) * lvl


def rainbow(u, idx, t, cols, ctx):
    return even(hsv(u - t * 0.35))


CYCLE_RATE = 0.07           # trips round the colour wheel per unit of time


def cycle(u, idx, t, cols, ctx):
    return even(hsv(np.full(len(u), t * CYCLE_RATE)))


def gradient(u, idx, t, cols, ctx):
    return palette(u - t * 0.22, cols)


def comet(u, idx, t, cols, ctx):
    pos = t * 0.65
    d = (pos - u) % 1.0
    tail = np.clip(1 - d / 0.45, 0, 1) ** 2.2
    # Each LED changes colour as the head passes it, not the whole tail at once.
    c = level(cols)[np.floor(pos - u).astype(int) % len(cols)]
    return tail[:, None] * c


def comet_rainbow(u, idx, t, cols, ctx):
    pos = t * 0.65
    d = (pos - u) % 1.0
    # Long enough for the whole rainbow to show before it fades; the head drifts through the colours too.
    tail = np.clip(1 - d / 0.85, 0, 1) ** 0.9
    return tail[:, None] * even(hsv(t * 0.05 + d * 1.4))


def scanner(u, idx, t, cols, ctx):
    x, p = u % 1.0, t * 0.9
    since = np.minimum((p - x) % 2, (p + x) % 2)        # since the bar last passed, either way
    c = level(cols)[np.floor(p - since + 1e-6).astype(int) % len(cols)]
    return np.clip(1 - (since - 0.08) / 0.5, 0, 1)[:, None] ** 1.6 * c


def wipe(u, idx, t, cols, ctx):
    c = level(cols if len(cols) > 1 else [cols[0], (0, 0, 0)])
    p = t * 0.4 - (u % 1.0) * 0.75                      # sweeps across, then holds for a moment
    n = np.floor(p).astype(int)
    k = np.clip((p - n) / 0.05, 0, 1)[:, None]
    return np.sqrt(c[(n - 1) % len(c)] ** 2 * (1 - k) + c[n % len(c)] ** 2 * k)


def meteors(u, idx, t, cols, ctx):
    x, span = _loop(u, ctx)
    k = np.arange(3 * span)
    way = t * (0.35 + 0.75 * _hash(k)) + span * _hash(k + 99)
    d = way[:, None] - x
    lap = np.floor(d / span).astype(int)                # a new colour each time round
    amp = np.clip(1 - (d - lap * span) / (0.16 + 0.26 * _hash(k + 50))[:, None], 0, 1) ** 1.8
    return _add(amp, level(cols)[(lap + k[:, None]) % len(cols)])


def collide(u, idx, t, cols, ctx):
    p = t * 0.45
    n, f = int(np.floor(p)), p % 1.0
    x = u % 1.0
    y, h = 1 - np.abs(2 * x - 1), 2 * f                 # 0 at the ends, 1 in the middle
    tail = np.where(y <= h, np.clip(1 - (h - y) / 0.7, 0, 1) ** 1.8, 0)
    q = max(0.0, 2 * f - 1)                             # the burst swells out from the middle: no white flash
    burst = np.clip((q * 1.5 - (1 - y)) / 0.3, 0, 1) * (1 - q) ** 0.8
    c = level(cols)
    a, b = c[2 * n % len(c)], c[(2 * n + 1) % len(c)]
    both = np.sqrt(a ** 2 + b ** 2)
    return _add([tail * (x < 0.5), tail * (x >= 0.5), burst], [a, b, both / max(both.max(), 1e-6)])


def spin(u, idx, t, cols, ctx):
    """Two arms of light circle each fan, and the next fan turns the other way. Cables get a plain chase."""
    spot, unit = (ctx["spot"], ctx["unit"]) if ctx.get("fan") else (u % 1.0, np.zeros(len(u), int))
    d = (t * 0.55 - spot * (1 - 2 * (unit % 2))) % 1.0 * 2
    arm = d.astype(int)
    return np.clip(1 - (d - arm) / 0.95, 0, 1)[:, None] ** 1.5 * level(cols)[(arm + unit) % len(cols)]


def aurora(u, idx, t, cols, ctx):
    x, (i, j, k), w = _loop(u, ctx)[0], _bands(ctx), 2 * np.pi
    a = np.sin(w * (i * x + 0.07 * t) + 1.3 * np.sin(0.31 * t))
    b = np.sin(w * (j * x - 0.10 * t) + 1.1 * np.sin(0.23 * t + 2))
    c = np.sin(w * (k * x + 0.05 * t) + 0.8 * np.sin(0.41 * t + 4))
    curtain = 0.16 + 0.84 * np.clip(0.52 + 0.28 * a + 0.24 * b + 0.14 * c, 0, 1) ** 1.6
    return ramp(0.5 + 0.5 * np.sin(w * (i * x - 0.045 * t) + 1.2 * b), cols) * curtain[:, None]


def ocean(u, idx, t, cols, ctx):
    x, (i, j, k), w = _loop(u, ctx)[0], _bands(ctx), 2 * np.pi
    h = 0.5 + 0.27 * np.sin(w * (i * x - 0.12 * t)) + 0.16 * np.sin(w * (j * x - 0.2 * t) + 1) \
        + 0.09 * np.sin(w * (k * x + 0.07 * t) + 3)
    return ramp((h - 0.08) / 0.84, cols) * (0.3 + 0.7 * np.clip(h, 0, 1))[:, None]


def lava(u, idx, t, cols, ctx):
    x, span = _loop(u, ctx)
    k = np.arange(3 * span)
    pos = k / 3 + 0.04 * t + 0.3 * np.sin(t * (0.22 + 0.3 * _hash(k)) + 6.3 * _hash(k + 20))
    wide = 0.1 + 0.05 * np.sin(t * 0.37 + 6.3 * _hash(k + 40))
    d = np.abs((x - pos[:, None] + span / 2) % span - span / 2)
    f = np.exp(-(d / wide[:, None]) ** 2) + 1e-9
    edge = np.clip((f.sum(0) - 0.25) / 0.5, 0, 1)
    edge = 0.1 + 0.9 * edge * edge * (3 - 2 * edge)
    return np.sqrt((f / f.sum(0)).T @ level(cols)[k % len(cols)] ** 2) * edge[:, None]


def ripple(u, idx, t, cols, ctx):
    x, span = _loop(u, ctx)
    k = np.arange(4 if "y" in ctx else 2 * span)
    q = t * 0.4 + k * 0.618
    n = np.floor(q)
    f = (q - n)[:, None]
    seed = n * 3.7 + k * 11.3
    if "y" in ctx:                                      # a flat surface: real rings
        d = np.hypot(x - _hash(seed)[:, None], ctx["y"] - ctx["y"].max() * _hash(seed + 9)[:, None])
    else:
        d = np.abs((x - span * _hash(seed)[:, None] + span / 2) % span - span / 2)
    amp = np.exp(-((d - 0.5 * f) / 0.1) ** 2) * (1 - f) ** 0.7 * np.clip(f / 0.1, 0, 1)
    return _add(amp, level(cols)[(_hash(seed + 5) * len(cols)).astype(int) % len(cols)])


def plasma(u, idx, t, cols, ctx):
    x, (i, j, k), w = _loop(u, ctx)[0], _bands(ctx), 2 * np.pi
    v = np.sin(w * (i * x + 0.13 * t)) + np.sin(w * (j * x - 0.17 * t) + 2 * np.sin(0.19 * t)) \
        + np.sin(w * (k * x + 0.11 * t) + 1.7 * np.sin(w * (i * x - 0.071 * t)))
    return palette(v * 0.17 + 0.06 * t, cols)


def twinkle(u, idx, t, cols, ctx):
    n = _noise(idx, t * 1.6 + idx * 0.37)
    c = np.asarray(cols, float)[idx.astype(int) % len(cols)]
    return c * (0.06 + 0.94 * np.clip((n - 0.55) / 0.45, 0, 1) ** 1.5)[:, None]


def fire(u, idx, t, cols, ctx):
    n = 0.6 * _noise(idx * 0.7, t * 5) + 0.4 * _noise(idx * 1.9 + 7, t * 9)
    heat = np.clip(0.35 + 0.75 * n, 0, 1)
    return np.stack([heat, heat ** 2.4 * 0.55, heat ** 7 * 0.15], 1)


TEMP_RANGE = {"gpu": (35, 80), "cpu": (40, 105)}     # 105 = where Intel starts cutting power


def temperature(u, idx, t, cols, ctx):
    temp = ctx.get("temp", ctx.get("gpu_temp"))
    if temp is None:
        return np.repeat([[0.1, 0.1, 0.1]], len(u), 0)
    lo, hi = TEMP_RANGE[ctx.get("source", "gpu")]         # blue -> red
    f = float(np.clip((temp - lo) / (hi - lo), 0, 1))
    return np.repeat(even(hsv(np.array([0.6 * (1 - f)]))), len(u), 0)


GAUGE = [(0, 0.85, 0.3), (1, 0.75, 0), (1, 0.05, 0)]    # quiet, busy, flat out


def load(u, idx, t, cols, ctx):
    """Each fan, cable or RAM stick fills up as the chosen part works harder."""
    v = ctx.get("load")
    if v is None:
        return np.repeat([[0.1, 0.1, 0.1]], len(u), 0)
    v = float(np.clip(v / 100, 0, 1))
    spot, n = ctx.get("spot", u % 1.0), ctx.get("count", len(u))
    lit = np.where(np.asarray(n) == 1, 1, np.clip((v - spot) * n, 0, 1))
    return ramp(np.where(np.asarray(n) == 1, v, spot), GAUGE) * (0.1 + 0.9 * lit)[:, None]


# Hour -> colour. Warm morning, bright midday, deep orange evening, dim night.
DAY = [(0, (.3, .1, .01)), (5, (.3, .1, .01)), (6.5, (1, .45, .1)), (9, (1, .72, .42)), (12, (1, .94, .86)),
       (15, (1, .94, .86)), (17.5, (1, .64, .28)), (19.5, (1, .36, .04)), (22, (.5, .17, .02)), (24, (.3, .1, .01))]


def daytime(u, idx, t, cols, ctx):
    hours, c = np.array([h for h, _ in DAY]), np.array([c for _, c in DAY]) ** 2
    now = np.sqrt([np.interp(ctx.get("hour", 12), hours, c[:, i]) for i in range(3)])
    return np.repeat(now[None], len(u), 0)


def screen(u, idx, t, cols, ctx):
    """Colours of the screen, left to right and back, so they join up around a fan."""
    light = ctx.get("screen")
    if light is None:
        return np.repeat([[0.1, 0.1, 0.1]], len(u), 0)
    if not ctx.get("spread", True):
        w = 0.05 + light.max(1) - light.min(1)      # the most colourful parts decide
        return np.repeat(np.sqrt((light * w[:, None]).sum(0, keepdims=True) / w.sum()), len(u), 0)
    x = (1 - np.abs(2 * (u % 1.0) - 1)) * (len(light) - 1)
    i = np.minimum(x.astype(int), len(light) - 2)
    f = (x - i)[:, None]
    return np.sqrt(light[i] * (1 - f) + light[i + 1] * f)


# name -> (function, label, uses colours, max colours, animated, group in the app)
EFFECTS = {
    "static": (static, "Solid", True, 1, False, "Simple"),
    "breathing": (breathing, "Breathing", True, 6, True, "Simple"),
    "cycle": (cycle, "Colour cycle", False, 0, True, "Simple"),
    "rainbow": (rainbow, "Rainbow wave", False, 0, True, "Simple"),
    "gradient": (gradient, "Gradient flow", True, 6, True, "Simple"),
    "wipe": (wipe, "Colour wipe", True, 6, True, "Simple"),
    "comet": (comet, "Comet", True, 6, True, "Movement"),
    "comet_rainbow": (comet_rainbow, "Rainbow comet", False, 0, True, "Movement"),
    "meteors": (meteors, "Meteor shower", True, 6, True, "Movement"),
    "collide": (collide, "Colliding comets", True, 6, True, "Movement"),
    "scanner": (scanner, "Scanner", True, 6, True, "Movement"),
    "spin": (spin, "Fan spin", True, 6, True, "Movement"),
    "aurora": (aurora, "Aurora", True, 6, True, "Calm"),
    "ocean": (ocean, "Ocean", True, 6, True, "Calm"),
    "lava": (lava, "Lava lamp", True, 6, True, "Calm"),
    "twinkle": (twinkle, "Twinkle", True, 6, True, "Lively"),
    "ripple": (ripple, "Ripple", True, 6, True, "Lively"),
    "plasma": (plasma, "Plasma", True, 6, True, "Lively"),
    "fire": (fire, "Fire", False, 0, True, "Lively"),
    "temperature": (temperature, "Temperature", False, 0, True, "Follows your PC"),
    "load": (load, "Load meter", False, 0, True, "Follows your PC"),
    "daytime": (daytime, "Time of day", False, 0, True, "Follows your PC"),
    "screen": (screen, "Match the screen", False, 0, True, "Follows your PC"),
}
# These can swap the chosen colours for every colour. Neighbours in the list are far apart on the wheel.
RAINBOW_OK = ("wipe", "meteors", "collide", "scanner", "spin", "twinkle", "ripple")
WHEEL = [tuple(c) for c in even(hsv(np.arange(12) * 5 % 12 / 12))]


def render(name, u, idx, t, cols, brightness=1.0, ctx=None):
    ctx = ctx or {}
    if ctx.get("rainbow") and name in RAINBOW_OK:
        cols = WHEEL
    rgb = EFFECTS[name][0](u, idx, t, cols or [(1, 1, 1)], ctx)
    # Gamma so mid-tones look right on LEDs, then to bytes.
    return (np.clip(rgb, 0, 1) ** 2.0 * brightness * 255 + 0.5).astype(np.uint8)
