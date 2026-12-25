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


# name -> (function, label, uses colours, max colours, animated)
EFFECTS = {
    "static": (static, "Solid", True, 1, False),
    "gradient": (gradient, "Gradient flow", True, 6, True),
    "rainbow": (rainbow, "Rainbow wave", False, 0, True),
    "cycle": (cycle, "Colour cycle", False, 0, True),
    "breathing": (breathing, "Breathing", True, 6, True),
    "comet": (comet, "Comet", True, 6, True),
    "comet_rainbow": (comet_rainbow, "Rainbow comet", False, 0, True),
    "twinkle": (twinkle, "Twinkle", True, 6, True),
    "fire": (fire, "Fire", False, 0, True),
    "temperature": (temperature, "Temperature", False, 0, True),
    "screen": (screen, "Match the screen", False, 0, True),
}


def render(name, u, idx, t, cols, brightness=1.0, ctx=None):
    rgb = EFFECTS[name][0](u, idx, t, cols or [(1, 1, 1)], ctx or {})
    # Gamma so mid-tones look right on LEDs, then to bytes.
    return (np.clip(rgb, 0, 1) ** 2.0 * brightness * 255 + 0.5).astype(np.uint8)
