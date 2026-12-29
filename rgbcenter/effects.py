"""Effects as pure functions: LED coordinates + time -> RGB floats (0..1)."""
from __future__ import annotations

import random
from functools import lru_cache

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


def focus(spot, count, done, t, colour):
    """Focus timer: fills from the start as time passes. Once the time is up (done >= 1) it glows softly."""
    if done >= 1:
        lit = np.full(len(spot), 0.3 + 0.7 * (0.5 - 0.5 * np.cos(t / 3.2 * 2 * np.pi)))
    else:
        lit = 0.22 + 0.78 * np.where(np.asarray(count) == 1, done, np.clip((done - spot) * count, 0, 1))
    return np.asarray(colour, float) * np.clip(lit, 0, 1)[:, None]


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


def heartbeat(u, idx, t, cols, ctx):
    p = t * 0.75
    f = p % 1.0
    lvl = np.exp(-((f - 0.24) / 0.095) ** 2) + 0.72 * np.exp(-((f - 0.5) / 0.1) ** 2)
    return np.repeat(level(cols)[int(p) % len(cols)][None], len(u), 0) * (0.12 + 0.88 * min(1.0, lvl))


def rain(u, idx, t, cols, ctx):
    c = level(cols)
    if "row" in ctx:                                    # down the keys, every column with its own drops
        col = ctx["col"].astype(int)
        q = t * (0.45 + 0.4 * _hash(col)) + _hash(col + 31)
        n = np.floor(q)
        d = (q - n) * 10.5 - 1 - ctx["row"]             # rows since the drop fell past
        amp = np.where(d >= 0, np.clip(1 - d / 3.2, 0, 1) ** 1.5, np.clip(1 + d, 0, 1)) * (_hash(n * 7.7 + col) < 0.75)
        return amp[:, None] * c[(_hash(n * 3.1 + col) * len(c)).astype(int) % len(c)]
    x, span = _loop(u, ctx)
    k = np.arange(6 * span)
    way = t * (0.45 + 0.35 * _hash(k)) + span * _hash(k + 77)
    d = way[:, None] - x
    lap = np.floor(d / span).astype(int)
    amp = np.clip(1 - (d - lap * span) / 0.12, 0, 1) ** 1.4 * (0.5 + 0.5 * _hash(k + 5))[:, None]
    return _add(amp, c[(lap + k[:, None]) % len(c)])


def helix(u, idx, t, cols, ctx):
    """Two strands: weaving round each other on the keys, running through each other along a cable."""
    c = level(cols if len(cols) > 1 else [cols[0], (1, 1, 1)])[:2]
    w = 2 * np.pi
    if "row" in ctx:
        turn = w * (ctx["col"] / 15 - 0.32 * t)
        amp = [np.exp(-((ctx["row"] - 2.5 - way * 2.4 * np.sin(turn)) / 0.75) ** 2) * (0.7 + 0.3 * way * np.cos(turn))
               for way in (1, -1)]
    else:
        x = _loop(u, ctx)[0]
        a, b = (np.clip(np.cos(w * (2 * x - way * 0.3 * t)), 0, 1) ** 1.3 for way in (1, -1))
        front = 0.5 + 0.5 * np.cos(2 * w * x)           # they pass in front of each other in turn: added up, they made white
        amp = [a * (1 - b * (1 - front)), b * (1 - a * front)]
    return _add(amp, c)


@lru_cache(1)
def _snake_game(rows=6, cols=22, steps=560):
    """A game played in advance, so every redraw agrees: (cells from head to tail, dot) for each step."""
    rnd = random.Random(7)

    def around(p):
        return [(p[0] + a, p[1] + b) for a, b in ((0, 1), (1, 0), (0, -1), (-1, 0)) if 0 <= p[0] + a < rows and 0 <= p[1] + b < cols]

    def room(p, body):
        """Free cells it could still reach from here, so it does not trap itself."""
        seen, todo = {p}, [p]
        while todo and len(seen) <= len(body) + 4:
            new = [q for q in around(todo.pop()) if q not in seen and q not in body]
            seen.update(new)
            todo += new
        return min(len(seen), len(body) + 4)

    body, dot, out = [(3, 4), (3, 3), (3, 2)], (1, 14), []
    for _ in range(steps):
        out.append((tuple(body), dot))
        ways = [p for p in around(body[0]) if p not in body[:-1]]
        if not ways or len(body) > 15:
            body = body[:3]                             # sheds its tail and starts growing again
            ways = [p for p in around(body[0]) if p not in body]
        head = min(ways, key=lambda p: (-room(p, body[:-1]), abs(p[0] - dot[0]) + abs(p[1] - dot[1]), rnd.random()))
        body = [head] + (body if head == dot else body[:-1])
        if head == dot:
            dot = rnd.choice([(r, c) for r in range(rows) for c in range(cols) if (r, c) not in body])
    return out


def snake(u, idx, t, cols, ctx):
    c = level(cols if len(cols) > 1 else [cols[0], (1, 1, 1)])
    if "row" in ctx:
        game, p = _snake_game(), t * 7
        n, f = int(p), p % 1.0
        glow, dots = np.zeros((6, 22)), np.zeros((6, 22))
        for (body, dot), share in ((game[n % len(game)], 1 - f), (game[(n + 1) % len(game)], f)):
            for i, cell in enumerate(body):
                glow[cell] += share * (1 - 0.6 * i / len(body))
            dots[dot] += share
        cell = ctx["row"].astype(int), ctx["col"].astype(int)
        return _add([glow[cell], dots[cell] * (0.8 + 0.2 * np.sin(t * 5))], c[:2])
    x, span = _loop(u, ctx)
    head = t * 0.4

    def at(j):
        return j * 0.55 + 0.25 * float(_hash(j))

    def long(j):
        return 0.18 + 0.06 * (j % 6)
    j = int(head / 0.55)
    j -= at(j) > head                                   # the last dot it ate
    since = head - at(j)
    size = long(j - 1) + (long(j) - long(j - 1)) * min(1.0, since / 0.15)
    d = (head - x) % span
    body = np.clip((size - d) / 0.04, 0, 1) * (1 - 0.35 * np.clip(d / size, 0, 1))
    o = (x - at(j + 1) + span / 2) % span - span / 2
    return _add([body, np.exp(-(o / 0.03) ** 2) * min(1.0, since / 0.12) * (body < 0.05)], c[:2])


def fireworks(u, idx, t, cols, ctx):
    """A spark climbs, then opens into glowing embers. They swell and fade: no flash."""
    x, span = _loop(u, ctx)
    k = np.arange(3 if "row" in ctx else 2 * span)
    q = t * 0.4 + k * 0.618
    n = np.floor(q)
    f, seed = (q - n)[:, None], n * 5.3 + k * 17.1
    up, g = np.clip(f / 0.32, 0, 1), np.clip((f - 0.3) / 0.7, 0, 1)
    if "row" in ctx:                                    # climbs from the bottom row of keys
        side, top = 2 + 18 * _hash(seed)[:, None], 1 + 2 * _hash(seed + 3)[:, None]
        behind = ctx["row"] - (6 - (6 - top) * up)
        spark = np.exp(-((ctx["col"] - side) / 0.55) ** 2) * np.where(behind >= 0, np.clip(1 - behind / 2.6, 0, 1), np.clip(1 + behind, 0, 1))
        d = np.hypot(ctx["row"] - top, ctx["col"] - side) / 5.5
    else:
        o = (x - span * _hash(seed)[:, None] + span / 2) % span - span / 2
        behind = -0.42 * (1 - up) - o
        spark = np.where(behind >= 0, np.clip(1 - behind / 0.14, 0, 1), np.clip(1 + behind / 0.035, 0, 1))
        d = np.abs(o) / 0.3
    size = 1 - (1 - g) ** 2.4
    burst = 0.95 * np.exp(-((d - size) / 0.2) ** 2) + 0.65 * np.clip((size - d) / 0.2, 0, 1)
    burst = burst * np.clip(g / 0.16, 0, 1) * (1 - g) ** 1.1 * (0.72 + 0.28 * _noise(idx, t * 5))
    amp = np.minimum(1, burst + 0.85 * spark * np.clip(f / 0.06, 0, 1) * np.clip((0.4 - f) / 0.1, 0, 1))
    return _add(amp, level(cols)[(_hash(seed + 5) * len(cols)).astype(int) % len(cols)])


def candle(u, idx, t, cols, ctx):
    """One slow flame for each fan, cable or RAM stick."""
    unit = np.asarray(ctx.get("unit", np.zeros(len(u))), float)
    flame = 0.6 * _noise(unit * 3.1 + 1, t * 0.8) + 0.25 * _noise(unit * 7.7 + 5, t * 2.1) + 0.15 * _noise(idx * 0.9, t * 1.1)
    heat = 0.44 + 0.56 * flame
    return np.stack([heat, 0.56 * heat ** 1.4, 0.16 * heat ** 3], 1)


def typing(u, idx, t, cols, ctx):
    """Rings from every key pressed. ctx["hits"]: (row, column, seconds ago, running number)."""
    c, rate = level(cols), ctx.get("rate", 0.87)
    if "clicks" in ctx:                                 # the mouse: each click is a pulse of its own light
        amp = [(np.clip(age / 0.05, 0, 1) * np.exp(-age * 3.2 * rate), n) for age, n in ctx["clicks"]]
        d = np.zeros(len(u))
    else:
        amp = []
        for row, col, age, n in ctx.get("hits", ()):
            if "row" in ctx:
                d = np.hypot(ctx["row"] - row, ctx["col"] - col)
            else:                                       # the same place from left to right, on every fan and cable
                d = 22 * np.abs((u - (col + 0.5) / 22 + 0.5) % 1.0 - 0.5)
            fade = np.clip(1 - age * rate / 1.15, 0, 1) ** 1.2 * np.clip(0.4 + age / 0.08, 0, 1)
            amp.append((np.exp(-((d - 14 * rate * age) / 1.3) ** 2) * fade, n))
    rows = [np.full(len(u), 0.3)] + [np.broadcast_to(a, len(u)) for a, _ in amp]
    return _add(rows, c[[0] + [int(n) % len(c) for _, n in amp]])


# name -> (function, label, uses colours, max colours, animated, group in the app)
EFFECTS = {
    "static": (static, "Solid", True, 1, False, "Simple"),
    "breathing": (breathing, "Breathing", True, 6, True, "Simple"),
    "cycle": (cycle, "Colour cycle", False, 0, True, "Simple"),
    "rainbow": (rainbow, "Rainbow wave", False, 0, True, "Simple"),
    "gradient": (gradient, "Gradient flow", True, 6, True, "Simple"),
    "wipe": (wipe, "Colour wipe", True, 6, True, "Simple"),
    "heartbeat": (heartbeat, "Heartbeat", True, 6, True, "Simple"),
    "comet": (comet, "Comet", True, 6, True, "Movement"),
    "comet_rainbow": (comet_rainbow, "Rainbow comet", False, 0, True, "Movement"),
    "meteors": (meteors, "Meteor shower", True, 6, True, "Movement"),
    "collide": (collide, "Colliding comets", True, 6, True, "Movement"),
    "scanner": (scanner, "Scanner", True, 6, True, "Movement"),
    "spin": (spin, "Fan spin", True, 6, True, "Movement"),
    "rain": (rain, "Rain", True, 6, True, "Movement"),
    "helix": (helix, "Double helix", True, 2, True, "Movement"),
    "aurora": (aurora, "Aurora", True, 6, True, "Calm"),
    "ocean": (ocean, "Ocean", True, 6, True, "Calm"),
    "lava": (lava, "Lava lamp", True, 6, True, "Calm"),
    "candle": (candle, "Candlelight", False, 0, True, "Calm"),
    "twinkle": (twinkle, "Twinkle", True, 6, True, "Lively"),
    "ripple": (ripple, "Ripple", True, 6, True, "Lively"),
    "plasma": (plasma, "Plasma", True, 6, True, "Lively"),
    "fire": (fire, "Fire", False, 0, True, "Lively"),
    "fireworks": (fireworks, "Fireworks", True, 6, True, "Lively"),
    "snake": (snake, "Snake", True, 2, True, "Lively"),
    "typing": (typing, "Typing ripples", True, 6, True, "Reacts to you"),
    "temperature": (temperature, "Temperature", False, 0, True, "Follows your PC"),
    "load": (load, "Load meter", False, 0, True, "Follows your PC"),
    "daytime": (daytime, "Time of day", False, 0, True, "Follows your PC"),
    "screen": (screen, "Match the screen", False, 0, True, "Follows your PC"),
}
# These can swap the chosen colours for every colour. Neighbours in the list are far apart on the wheel.
RAINBOW_OK = ("wipe", "meteors", "collide", "scanner", "spin", "twinkle", "ripple", "rain", "fireworks", "heartbeat", "typing")
WHEEL = [tuple(c) for c in even(hsv(np.arange(12) * 5 % 12 / 12))]


def render(name, u, idx, t, cols, brightness=1.0, ctx=None):
    ctx = ctx or {}
    if ctx.get("rainbow") and name in RAINBOW_OK:
        cols = WHEEL
    rgb = EFFECTS[name][0](u, idx, t, cols or [(1, 1, 1)], ctx)
    # Gamma so mid-tones look right on LEDs, then to bytes.
    return (np.clip(rgb, 0, 1) ** 2.0 * brightness * 255 + 0.5).astype(np.uint8)
