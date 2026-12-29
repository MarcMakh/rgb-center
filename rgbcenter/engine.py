"""Turns the config into light: renders frames and feeds each device."""
from __future__ import annotations

import ctypes
import logging
from collections import deque
import threading
import time

import numpy as np

from . import config as cfgmod
from .effects import CYCLE_RATE, EFFECTS, RAINBOW_OK, focus, level, render
from .keyboard import COLS, ROWS
from .msi import HEADERS
from .watch import find_game

log = logging.getLogger("rgbcenter")
FPS, RAM_FPS, KEY_FPS, MOUSE_FPS = 40, 12, 25, 20
FADE = 0.2                  # seconds to cross from one look to the next
TEMP_BANDS = {"gpu": (50, 65), "cpu": (65, 95)}
# the card saves every change, so it only gets cool / warm / hot
GPU_BAND_TEMPS, GPU_BAND_HOLD = (40, 58, 75), 60
ALERT_HOLD, ALERT_CLEAR, ALERT_DROP = 5, 10, 5   # s too hot to start, s cooler to end, degrees cooler
IDLE_DIM, FOCUS_GLOW = 0.2, 90     # brightness while away; seconds the keyboard glows when time is up
ALERT_PULSE = 1.4           # seconds per pulse: a slow swell, never a strobe
# Closest effect each device can run by itself.
GPU_MAP = {"static": "static", "gradient": "glide", "rainbow": "prism", "cycle": "fade", "breathing": "breathe",
           "comet": "beacon", "comet_rainbow": "prism", "twinkle": "bokeh", "fire": "static", "temperature": "static",
           "screen": "static", "wipe": "glide", "meteors": "beacon", "collide": "beacon", "scanner": "beacon",
           "spin": "beacon", "aurora": "glide", "ocean": "glide", "lava": "glide", "ripple": "bokeh", "plasma": "prism",
           "load": "static", "daytime": "static", "heartbeat": "breathe", "rain": "beacon", "helix": "glide",
           "candle": "static", "fireworks": "bokeh", "snake": "beacon", "typing": "static"}
MSI_MAP = {"static": "static", "gradient": "wave", "rainbow": "wave", "cycle": "wave", "breathing": "breathing",
           "comet": "meteor", "comet_rainbow": "wave", "twinkle": "lightning", "fire": "fire", "temperature": "static",
           "screen": "static", "wipe": "wave", "meteors": "meteor", "collide": "meteor", "scanner": "meteor",
           "spin": "meteor", "aurora": "wave", "ocean": "wave", "lava": "wave", "ripple": "wave", "plasma": "wave",
           "load": "static", "daytime": "static", "heartbeat": "breathing", "rain": "meteor", "helix": "wave",
           "candle": "static", "fireworks": "lightning", "snake": "meteor", "typing": "static"}
OWN_COLOUR = {"fire": (255, 70, 0), "candle": (255, 80, 6)}     # when a device can only hold one
# Time of day on the card: one colour per part of the day (from this hour, colour of that hour),
# so it is saved to the card's memory a handful of times a day.
DAY_PARTS = [(0, 2), (5.5, 6.5), (8, 9), (11, 13), (16.5, 17.5), (18.5, 19.5), (21, 2)]


def pace(s):
    """How fast an effect's own clock runs."""
    return 0.25 * 12 ** (s["speed"] / 100)


def is_rainbow(s):
    return s["effect"] in ("rainbow", "cycle", "comet_rainbow") or s["rainbow"] and s["effect"] in RAINBOW_OK


def hour_now():
    t = time.localtime()
    return t.tm_hour + t.tm_min / 60 + t.tm_sec / 3600


def day_part(hour):
    return max(i for i, (start, _) in enumerate(DAY_PARTS) if hour >= start)


def one_colour(effect, ctx):
    """An effect that shows the same colour everywhere, as bytes."""
    return tuple(int(x) for x in render(effect, np.zeros(1), np.zeros(1), 0, [], 1.0, ctx)[0])


def rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def places(leds, units):
    """Which fan or row each LED is on, its place there, and how many LEDs that one has."""
    i = np.arange(leds)
    per = max(1, leds // max(1, units))
    unit = np.minimum(i // per, units - 1)
    n = np.where(unit == units - 1, leds - per * (units - 1), per)
    return unit, i - unit * per, n


def coords(leds, units, reverse, flow, first, size):
    """Pattern position of each LED; every whole number starts the pattern again.

    The repeat is a fixed number of LEDs, not the configured total, so a wrong
    LED count cannot stretch a pattern until a fan shows a single colour.
    """
    i = np.arange(leds)
    if flow != "each":
        return (first + (leds - 1 - i if reverse else i)) / size
    _, k, n = places(leds, units)
    p = k / n
    if reverse:
        p = 1 - p - 1 / n
    # Whole repeats only, so the pattern joins up around a fan.
    return p * np.maximum(1, np.round(n / size))


def keys(s):
    """Pattern position of each key, and what effects need to know about a flat surface.

    The keyboard always shows whole patterns, left to right with a slight slant.
    """
    row, col = np.divmod(np.arange(ROWS * COLS), COLS)
    x = COLS - 1 - col if s["reverse"] and s["effect"] not in ("load", "screen") else col
    step = max(1, round(COLS * 2.5 / s["size"])) / COLS     # a key is about as wide as 2.5 LEDs
    u = (x + (0 if s["effect"] == "ripple" else 0.4 * row)) * step
    if s["effect"] == "screen":
        u = col / (COLS - 1) / 2                            # the effect runs across and back: only go across
    spot = np.arctan2(row - (ROWS - 1) / 2, x - (COLS - 1) / 2) / (2 * np.pi) % 1 if s["effect"] == "spin" else col / COLS
    return u, {"ring": True, "fan": True, "unit": np.zeros(len(u), int), "count": COLS, "spot": spot, "y": row * step,
               "row": row, "col": x}


def lift(f, brightness, boost):
    """Brighten the in-between shades: light through keycaps looks dimmer than bare LEDs.

    Keeps each colour, keeps black black, and never goes above the chosen brightness.
    """
    top = max(1.0, 255 * brightness / 100)
    v = np.clip(f.max(1, keepdims=True) / top, 1e-6, 1)
    return np.minimum(f * v ** (-0.75 * boost / 100) + 0.5, 255).astype(np.uint8)


class GpuTemp:
    def __init__(self):
        self.h = None
        try:
            self.n = ctypes.WinDLL("nvml.dll")
            h = ctypes.c_void_p()
            if self.n.nvmlInit_v2() == 0 and self.n.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) == 0:
                self.h = h
        except (OSError, AttributeError):
            pass

    def read(self):
        t = ctypes.c_uint()
        if self.h and self.n.nvmlDeviceGetTemperature(self.h, 0, ctypes.byref(t)) == 0:
            return t.value
        return None

    def load(self):
        """How busy the card is, in percent."""
        u = (ctypes.c_uint * 2)()       # graphics, memory
        if self.h and self.n.nvmlDeviceGetUtilizationRates(self.h, u) == 0:
            return u[0]
        return None


class CpuLoad:
    """How busy the processor is, in percent, since the last look."""

    def __init__(self):
        self.last = None

    def read(self):
        idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        now, last = (idle.value, kernel.value + user.value), self.last      # kernel time includes idle
        self.last = now
        if last is None or now[1] <= last[1]:
            return None
        return round(100 * (1 - min(1, (now[0] - last[0]) / (now[1] - last[1]))))


class Engine:
    def __init__(self, path, msi, gpu, ram, temp=None, cpu=None, screen=None, keyboard=None, mouse=None, watch=None):
        self.path, self.msi, self.gpu, self.ram, self.watch = path, msi, gpu, ram, watch
        self.playing = self.focus = None        # {"name", "scene"} of the game on now; {"start", "length"}
        self._missed, self._games_due = 0, 0.0
        self._dim = self._dim_to = 1.0          # brightness while nobody is there
        self._busy_at = -1e9
        self._presses, self._clicks, self._press_no = deque(maxlen=16), deque(maxlen=5), 0
        self.cfg = cfgmod.load(path)
        self.lock = threading.RLock()
        self.stop_evt = threading.Event()
        self.wake = threading.Event()
        self.identify = None                    # {"header", "part", "until"}
        self.frames: dict[str, np.ndarray] = {}
        self.errors = {"msi": "", "gpu": "", "ram": "", "keyboard": "", "mouse": ""}
        self.temp = temp or GpuTemp()
        self.cpu, self.screen, self.keyboard, self.mouse = cpu, screen, keyboard, mouse
        self._seen = self._shown = None         # screen colours: latest, and smoothed
        self.displays, self.errors["screen"] = [], ""
        self.cpu_load = CpuLoad()
        self._day = None
        self.ctx = {"gpu_temp": None, "cpu_temp": None, "gpu_load": None, "cpu_load": None}
        self.fps = 0.0
        self._phase: dict[str, float] = {}
        self._rev = 0
        self._gpu_due = 0.0
        self._gpu_wake, self._gpu_changed = threading.Event(), 0.0
        self._band, self._band_since = None, 0.0
        self.alert = None                       # {"source", "temp", "limit", "test"} while lights warn
        self._hot: dict[str, float] = {}        # source -> since when it has been too hot
        self._cool_since = self._test_until = 0.0
        self._taps: list[float] = []            # when the card was seen red
        self._looks: dict[str, dict] = {}       # key -> what is showing, for fades
        self._fade_end = 0.0
        self._save_due = 0.0
        self.threads = []

    @property
    def cfg(self):
        return self._cfg

    @cfg.setter
    def cfg(self, c):
        # Settings as chosen, and what is shown: a game can bring its own look.
        g = self.playing
        self._cfg, self.live = c, cfgmod.stilled(cfgmod.with_look(c, g["scene"]) if g and g["scene"] else c)

    # -- control ----------------------------------------------------------
    def start(self):
        for f in (self._msi_loop, self._ram_loop, self._slow_loop) + ((self._cpu_loop,) if self.cpu else ()) + (
                (self._screen_loop,) if self.screen else ()) + ((self._watch_loop, self._press_loop) if self.watch else ()):
            t = threading.Thread(target=f, daemon=True, name=f.__name__)
            t.start()
            self.threads.append(t)
        for key, dev, frame, fps in (("keyboard", self.keyboard, self._keys, KEY_FPS), ("mouse", self.mouse, self._mouse, MOUSE_FPS)):
            if dev:
                t = threading.Thread(target=self._gear_loop, args=(key, dev, frame, fps), daemon=True, name=key)
                t.start()
                self.threads.append(t)

    def update(self, raw):
        new = cfgmod.clean(raw)
        with self.lock:
            now = time.monotonic()
            new["gpu"]["sync"] = self.cfg["gpu"]["sync"]    # only tap() changes this, not a stale window
            gpu_keys = ("on", "still", "brightness", "scene", "gpu", "idle")
            if any(new[k] != self.cfg[k] for k in gpu_keys):
                # Sliders and colour pickers send a stream of values: let them settle.
                # The first value of a burst still goes straight out, so one click is never late.
                burst = now - self._gpu_changed < 0.35 and self._dragging(self.cfg, new)
                self._gpu_due, self._gpu_changed = now + (0.35 if burst else 0), now
                self._gpu_wake.set()
                if any(new["scene"][k] != self.cfg["scene"][k] for k in ("effect", "source")):
                    src = new["scene"]["source"]
                    self._band = self._band_for(self.ctx[src + "_temp"], src)
            if new["games"] != self.cfg["games"]:
                self._games_due = 0.0           # look again right away
            self.cfg = new
            self._rev += 1
            self._save_due = now + 0.5
        self.wake.set()
        return new

    # -- things that happen by themselves ---------------------------------
    def _look_changed(self):
        """Something other than the settings changed what is shown."""
        with self.lock:
            self.cfg = self.cfg
            src = self.live["scene"]["source"]
            self._band = self._band_for(self.ctx[src + "_temp"], src)
            self._gpu_due = time.monotonic()
        self._gpu_wake.set()
        self.wake.set()

    def _track_game(self):
        """Swap in a game's look while it runs. Two misses in a row end it: games restart themselves."""
        g, found = self.cfg["games"], None
        if g["on"] and (g["list"] or g["any"]):
            hit = find_game(self.watch.windows(), g["list"], self.watch.library() if g["any"] else ())
            if hit:
                found = {"name": hit["name"], "scene": hit["scene"] if "scene" in hit else g["any"]}
        self._missed = 0 if found or not self.playing else self._missed + 1
        if found != self.playing and (found or self._missed > 1 or not g["on"]):
            self.playing, self._missed = found, 0
            self._look_changed()

    def _track_idle(self, now):
        i, to = self.cfg["idle"], 1.0
        if i["on"]:
            if self.playing or self.focus or self.watch.busy():
                self._busy_at = now             # playing with a controller, or watching something
            if min(self.watch.idle(), now - self._busy_at) >= i["minutes"] * 60:
                to = 0.0 if i["mode"] == "off" else IDLE_DIM
        if to != self._dim_to:
            self._dim_to = to
            if i["card"] or self._card_dim() != 1:
                self._gpu_due = now
                self._gpu_wake.set()
            self.wake.set()

    def _card_dim(self):
        return self._dim_to if self.cfg["idle"]["card"] else 1

    def _watch_loop(self):
        while not self.stop_evt.is_set():
            now = time.monotonic()
            try:
                if now >= self._games_due:
                    self._games_due = now + 3
                    self._track_game()
                self._track_idle(now)
            except (OSError, ValueError) as e:
                log.warning("watching the PC: %s", e)
            if self.focus and now > self.focus["start"] + self.focus["length"] + FOCUS_GLOW:
                self.set_focus(None)
            self.stop_evt.wait(0.25)

    def _press_loop(self):
        """Reads the keys only while Typing ripples is on show."""
        while not self.stop_evt.is_set():
            if not self._scene_with(self.live, "typing"):
                self._presses.clear()
                self._clicks.clear()
                self.stop_evt.wait(0.3)
                continue
            cells, clicks = self.watch.presses()
            now = time.monotonic()
            for cell in cells:
                self._press_no += 1
                self._presses.append((now, *cell, self._press_no))
            if clicks:
                self._press_no += 1
                self._clicks.append((now, self._press_no))
            self.stop_evt.wait(0.016)

    def set_focus(self, minutes):
        """Start the focus timer, or stop it with None."""
        self.focus = {"start": time.monotonic(), "length": max(1, min(180, minutes)) * 60} if minutes else None
        self.wake.set()

    def _focus_done(self):
        """How far the timer has come: 0 to 1, or None when it is not running."""
        f = self.focus
        return min(1.0, (time.monotonic() - f["start"]) / f["length"]) if f else None

    def _focus_frame(self, c, spot, count):
        done, f = self._focus_done(), c["focus"]
        done = 1.0 if done is None else done    # stopped a moment ago
        col = [v / 255 for v in rgb(f["done"] if done >= 1 else f["color"])]
        b = c["brightness"] / 100 if c["on"] else 0
        light = focus(np.asarray(spot, float), count, done, time.monotonic(), col)
        return (light ** 2 * b * 255 + 0.5).astype(np.uint8)

    def _focus_everywhere(self, c):
        """The timer lives on the keyboard; without one, the other lights show it."""
        return self.focus and not self.alert and not (self.keyboard and self.keyboard.connected and c["keyboard"]["on"])

    # -- matching the card's own clock ------------------------------------
    def _sync_speed(self, c):
        """The card's speed if it is running its own colour cycle alongside ours, else None."""
        if c["scene"]["effect"] != "cycle" or c["gpu"]["mode"] != "follow" or not c["on"]:
            return None
        return str(self.gpu_settings(c)["speed"])

    def _sync(self, c):
        return c["gpu"]["sync"].get(self._sync_speed(c))

    def _card_hue(self, c, now):
        """Where the card is in its cycle, or None if that is not known."""
        s, start = self._sync(c), getattr(self.gpu, "shown_at", None)
        if not s or start is None:
            return None
        return (now - start - s["offset"]) / s["period"] * (-1 if s["reverse"] else 1)

    def tap(self, action="red", now=None):
        """The user says the card is red right now. Two or more taps give its rhythm."""
        now = time.monotonic() if now is None else now
        with self.lock:
            c, sp = self.cfg, self._sync_speed(self.live)
            start = getattr(self.gpu, "shown_at", None)
            if sp is None:
                raise ValueError("choose Colour cycle, with the card matching everything else")
            table = dict(c["gpu"]["sync"])
            if action == "reset":
                table.pop(sp, None)
                self._taps = []
            elif action == "reverse":
                if sp in table:
                    table[sp] = {**table[sp], "reverse": not table[sp]["reverse"]}
            else:
                if start is None:
                    raise ValueError("the card is still starting; try again in a moment")
                self._taps = [t for t in self._taps if t > start] + [now]
                t, old = self._taps, table.get(sp)
                period = old["period"] if old else t[1] - t[0] if len(t) > 1 else None
                if period is not None:
                    if period < 0.5:
                        self._taps = [now]
                        raise ValueError("that was too quick; tap once each time the card turns red")
                    offset = t[0]
                    if len(t) > 1:
                        # Fit all taps: the longer they span, the smaller one late tap counts.
                        n = np.round((np.array(t) - t[0]) / period)
                        if n[-1] > 0:
                            period, rel = (float(x) for x in np.polyfit(n, np.array(t) - t[0], 1))
                            offset = t[0] + rel
                    table[sp] = {"period": period, "offset": (offset - start) % period,
                                 "reverse": bool(old and old["reverse"])}
            self.cfg = {**c, "gpu": {**c["gpu"], "sync": cfgmod.clean_sync(table)}}
            self._rev += 1
            self._save_due = now + 0.5
        return self.sync_status()

    def sync_status(self):
        s = self._sync(self.live)
        return {"taps": len(self._taps), "period": round(s["period"], 2) if s else None,
                "reverse": bool(s and s["reverse"])}

    @staticmethod
    def _dragging(old, new):
        a, b = old["scene"], new["scene"]
        if (old["on"], old["still"], a["source"], old["gpu"]["mode"], a["effect"], len(a["colors"])) != \
                (new["on"], new["still"], b["source"], new["gpu"]["mode"], b["effect"], len(b["colors"])):
            return False
        return sum(x != y for x, y in zip(a["colors"], b["colors"])) < 2    # two at once is a preset

    @staticmethod
    def _band_for(temp, source="gpu"):
        return None if temp is None else sum(temp >= x for x in TEMP_BANDS[source])

    def set_identify(self, header, part=None):
        self.identify = {"header": header, "part": part, "until": time.monotonic() + 120} if header in HEADERS else None
        self.wake.set()

    def stop(self):
        """Hand the lights over to the hardware, then stop."""
        self.stop_evt.set()
        self.wake.set()
        for t in self.threads:
            t.join(2)
        if self._save_due:
            cfgmod.save(self.path, self.cfg)
            self._save_due = 0.0
        try:
            if self.msi.connected:
                self._hand_over()
                self.msi.close()
        except (OSError, ValueError) as e:
            log.warning("hand-over failed: %s", e)
        self.ram.close()
        for dev in (self.keyboard, self.mouse):
            if dev:
                dev.close()

    def _hand_over(self):
        c = self.live
        for h, parts in c["headers"].items():
            if not parts:
                continue
            s = parts[0]["scene"] or c["scene"]
            mode = MSI_MAP[s["effect"]] if c["on"] and c["brightness"] else "off"
            cols = [one_colour("daytime", {"hour": hour_now()})] if s["effect"] == "daytime" else [rgb(x) for x in s["colors"]]
            if s["effect"] == "candle":
                cols = [OWN_COLOUR["candle"]]
            self.msi.set_effect(h, mode, cols[:1] if mode in ("static", "breathing") else cols,
                                speed=s["speed"] // 34, brightness=max(1, round(c["brightness"] / 20)),
                                rainbow=is_rainbow(s), reverse=s["reverse"],
                                leds=sum(p["leds"] for p in parts))
        self.msi.flush()

    # -- rendering --------------------------------------------------------
    def _advance(self, dt, c):
        for key, shown, tau in (("gpu_temp", "temp", 2), ("cpu_temp", "temp_cpu", 2),
                                ("gpu_load", "load_gpu", 0.6), ("cpu_load", "load_cpu", 0.6)):
            raw = self.ctx[key]
            if raw is not None:     # glide between readings; keep the last one if a read fails
                now = self.ctx.get(shown, raw)
                self.ctx[shown] = now + (raw - now) * min(1.0, dt / tau)

        s = self._scene_with(c, "screen")
        if s and self._seen is not None:
            if self._shown is None:
                self._shown = self._seen
            tau = 0.9 * 0.06 ** (s["speed"] / 100)      # 0.9 s when slow, 0.05 s when quick
            self._shown = self._shown + (self._seen - self._shown) * (1 - np.exp(-dt / tau))

        def step(key, s):
            self._phase[key] = self._phase.get(key, 0.0) + dt * pace(s)
        self._dim += max(-dt / 2.5, min(dt / 0.4, self._dim_to - self._dim))     # gently down, quickly back
        step("main", c["scene"])
        hue = self._card_hue(c, time.monotonic())
        if hue is not None:         # everything else follows the card
            self._phase["main"] = hue / CYCLE_RATE
        for parts in c["headers"].values():
            for p in parts:
                if p["scene"]:
                    step(p["id"], p["scene"])

    def _part(self, c, key, scene, leds, units, reverse, first, fan=False):
        s = scene or c["scene"]
        if s["effect"] == "rain" and key == "ram":
            reverse = not reverse               # the sticks are numbered from the bottom: rain falls
        u = coords(leds, units, reverse != s["reverse"], s["flow"], first, s["size"])
        unit, k, n = places(leds, units)
        if self._focus_everywhere(c):
            return self._focus_frame(c, k / n, n)
        flip = reverse != (s["reverse"] and s["effect"] != "load")      # a gauge always fills from the start
        return self._draw(c, key if scene else "main", s, u, np.arange(first, first + leds, dtype=float), {
            "ring": s["flow"] == "each", "fan": fan, "count": n, "spot": (n - 1 - k if flip else k) / n,
            "unit": unit if key != "ram" else unit + first // max(1, leds)})

    def _keys(self, c):
        s = c["keyboard"]["scene"]
        u, ctx = keys(s or c["scene"])
        if self.focus and not self.alert:       # key by key: down each column, then on to the next
            n = ROWS * COLS
            f = self._focus_frame(c, (np.tile(np.arange(COLS), ROWS) * ROWS + np.repeat(np.arange(ROWS), COLS)) / n, n)
        else:
            f = self._draw(c, "keyboard" if s else "main", s or c["scene"], u, np.arange(len(u), dtype=float), ctx)
        return f if self.alert else lift(f, max(1, c["brightness"] * (1 if self.focus else self._dim)), c["keyboard"]["boost"])

    def _mouse(self, c):
        """Two lights so close together that they act as one spot."""
        s, now = c["mouse"]["scene"], time.monotonic()
        return self._draw(c, "mouse" if s else "main", s or c["scene"], np.array([0.0, 0.1]), np.arange(2.0), {
            "ring": True, "fan": False, "unit": np.zeros(2, int), "count": 1, "spot": np.zeros(2), "spread": False,
            "clicks": [(now - t, n) for t, n in list(self._clicks) if now - t < 3]})

    def _draw(self, c, clock, s, u, idx, where):
        """One frame for one part. where: what the effect needs to know about its shape."""
        if self.alert and c["on"]:
            swell = 0.5 - 0.5 * np.cos(time.monotonic() / ALERT_PULSE * 2 * np.pi)
            f = np.zeros((len(u), 3), np.uint8)
            f[:, 0] = round(255 * max(c["brightness"], 50) / 100 * (0.06 + 0.94 * swell))
            return f
        cols = [tuple(v / 255 for v in rgb(x)) for x in s["colors"]]
        b = c["brightness"] / 100 * self._dim if c["on"] else 0
        ctx = {"temp": self.ctx.get("temp_cpu" if s["source"] == "cpu" else "temp"), "source": s["source"],
               "load": self.ctx.get("load_" + s["source"]), "hour": hour_now(), "rainbow": s["rainbow"],
               "screen": self._shown, "spread": s["spread"], **where}
        if s["effect"] == "typing":
            now = time.monotonic()
            ctx.update(rate=pace(s), hits=[(row, col, now - t, n) for t, row, col, n in list(self._presses) if now - t < 5])
        return render(s["effect"], u, idx, self._phase.get(clock, 0.0), cols, b, ctx)

    def _fade(self, key, frame, c, scene):
        """Cross-fade when the look changes, instead of cutting straight to it."""
        s, now = scene or c["scene"], time.monotonic()
        look = (c["on"], c["brightness"], s["effect"], tuple(s["colors"]), s["reverse"], s["flow"], s["size"], s["source"],
                s["spread"], s["rainbow"], bool(self.alert), bool(self.focus), (self._focus_done() or 0) >= 1)
        st = self._looks.get(key)
        if st is None or st["shown"].shape != frame.shape:
            st = self._looks[key] = {"look": look, "old": frame, "start": -FADE, "shown": frame}
        if st["look"] != look:
            st.update(look=look, old=st["shown"], start=now)
            self._fade_end = now + FADE + 0.1
        k = (now - st["start"]) / FADE
        if k < 1:
            frame = (st["old"] * (1 - k) + frame * k + 0.5).astype(np.uint8)
        st["shown"] = frame
        return frame

    def _header_frames(self, c):
        out, first = {}, 0
        ident = self.identify
        if ident and time.monotonic() > ident["until"]:
            ident = self.identify = None
        for h, parts in c["headers"].items():
            bufs = []
            for p in parts:
                if ident:
                    f = np.zeros((p["leds"], 3), np.uint8)
                    if h == ident["header"] and ident["part"] in (None, p["id"]):
                        f[:] = (90, 90, 90)
                        f[-1] = (255, 0, 0)     # marks the last LED while counting
                else:
                    f = self._part(c, p["id"], p["scene"], p["leds"], p["units"], p["reverse"], first,
                                   p["kind"] == "fan")
                    f = self._fade(p["id"], f, c, p["scene"])
                bufs.append(f)
                self.frames[p["id"]] = f
                first += p["leds"]
            f = np.concatenate(bufs) if bufs else np.zeros((1, 3), np.uint8)
            # Always send the full strip so LEDs past the configured end go dark.
            out[h] = np.vstack([f, np.zeros((HEADERS[h][4] - len(f), 3), np.uint8)])
        return out

    # -- device threads ---------------------------------------------------
    def _msi_loop(self):
        last, sent, rev, check, refresh = time.monotonic(), {}, -1, 0.0, 0.0
        while not self.stop_evt.is_set():
            now = time.monotonic()
            dt, last = min(now - last, 0.25), now
            c = self.live
            self._advance(dt, c)
            try:
                if not self.msi.connected:
                    self.msi.open()
                    for h in HEADERS:
                        self.msi.set_direct(h, HEADERS[h][4])
                    self.msi.flush()
                    self.errors["msi"], sent, check = "", {}, now + 5
                elif now > check:
                    # Sleep or another RGB app can drop the board out of direct mode.
                    check = now + 5
                    cur = self.msi.read_config()
                    if any(cur[HEADERS[h][0] * 16 + 1] != 9 for h in HEADERS):
                        log.info("board left direct mode; reconnecting")
                        self.msi.close()
                        continue
                frames = self._header_frames(c)
                force = now > refresh
                if force:
                    refresh = now + 2
                for h, f in frames.items():
                    b = f.tobytes()
                    if force or sent.get(h) != b:
                        self.msi.send_leds(h, f.tolist())
                        sent[h] = b
            except (OSError, ValueError) as e:
                self.errors["msi"] = str(e) or "connection lost"
                self.msi.close()
                self._header_frames(c)
                self.stop_evt.wait(3)
                continue
            took = time.monotonic() - now
            animated = self.identify is None and c["on"] and (self.alert or self.focus or self._dim != self._dim_to or any(
                EFFECTS[s["effect"]][4] for s in
                [c["scene"]] + [p["scene"] for ps in c["headers"].values() for p in ps if p["scene"]]))
            self.fps = 0.9 * self.fps + 0.1 / max(took, 1 / FPS)
            if animated or self._rev != rev or now < self._fade_end:
                rev = self._rev
                self.stop_evt.wait(max(0.001, 1 / FPS - took))
            else:
                self.wake.wait(0.25)
                self.wake.clear()

    def _ram_loop(self):
        sent, retry, last = {}, 0.0, time.monotonic()
        while not self.stop_evt.is_set():
            now = time.monotonic()
            dt, last = min(now - last, 0.25), now
            c = self.live
            s = c["ram"]["scene"]
            if s:
                self._phase["ram"] = self._phase.get("ram", 0.0) + dt * pace(s)
            if not self.ram.connected:
                if now >= retry:
                    retry = now + 5
                    try:
                        self.ram.open()
                        self.errors["ram"], sent = "", {}
                    except Exception as e:      # openrgb-python raises many types
                        self.errors["ram"] = str(e) or type(e).__name__
                self.stop_evt.wait(0.5)
                continue
            try:
                counts = self.ram.leds()
                for i, n in enumerate(counts):
                    f = self._part(c, "ram", s, n, 1, False, i * n, True)
                    f = np.zeros_like(f) if self.identify else self._fade(f"ram{i}", f, c, s)
                    self.frames[f"ram{i}"] = f
                    b = f.tobytes()
                    if sent.get(i) != b:
                        self.ram.send(i, f.tolist())
                        sent[i] = b
            except Exception as e:
                self.errors["ram"] = str(e) or type(e).__name__
                self.ram.close()
            self.stop_evt.wait(1 / RAM_FPS)

    def _gear_loop(self, key, dev, frame, fps):
        """Keyboard or mouse: follows live, and is handed back to its own software when switched off."""
        sent, last, beat, refresh = None, time.monotonic(), 0.0, 0.0
        while not self.stop_evt.is_set():
            now = time.monotonic()
            dt, last = min(now - last, 0.25), now
            c = self.live
            s = c[key]["scene"]
            if s:
                self._phase[key] = self._phase.get(key, 0.0) + dt * pace(s)
            if not c[key]["on"]:
                if dev.connected:
                    dev.close()
                self.frames.pop(key, None)
                self.errors[key] = ""
                self.stop_evt.wait(0.3)
                continue
            try:
                if not dev.connected:
                    dev.open()
                    self.errors[key], sent, beat = "", None, 0.0
                    self.stop_evt.wait(dev.warmup)
                    continue
                if now >= beat:
                    beat = now + 1
                    if dev.beat():
                        sent = None
                f = self._fade(key, frame(c), c, s)
                self.frames[key] = f
                b = f.tobytes()
                if sent != b or now >= refresh:
                    refresh = now + 2           # again now and then, in case something took over for a while
                    dev.send(f.tolist())
                    sent = b
            except (OSError, ValueError) as e:
                if self.errors[key] != str(e):
                    log.info("%s: %s", key, e)
                self.errors[key] = str(e) or "connection lost"
                dev.close()
                self.frames.pop(key, None)
                self.stop_evt.wait(5)
                continue
            self.stop_evt.wait(max(0.001, 1 / fps - (time.monotonic() - now)))

    def gpu_settings(self, c):
        g, s = c["gpu"], c["scene"]
        b = round(c["brightness"] * self._card_dim()) if c["on"] else 0
        if g["mode"] == "off" or not b:
            return dict(mode="static", c1=(0, 0, 0), brightness=0)
        if self.alert:
            return dict(mode="breathe", c1=(255, 0, 0), brightness=max(b, 50), speed=70)
        if g["mode"] != "follow":
            return dict(mode=g["mode"], c1=rgb(g["color"]), brightness=b, speed=g["speed"])
        cols = [rgb(x) for x in s["colors"]]
        mode = "prism" if is_rainbow(s) and s["effect"] in RAINBOW_OK else GPU_MAP[s["effect"]]
        if s["effect"] in ("comet", "breathing", "meteors", "collide", "scanner", "spin", "heartbeat", "rain", "snake") or mode == "glide":
            cols = [tuple(int(v) for v in x) for x in np.rint(level(np.array(cols) / 255) * 255)]
        c1 = OWN_COLOUR.get(s["effect"], cols[0])
        if s["effect"] == "temperature":
            t = GPU_BAND_TEMPS[self._band or 0]
            c1 = one_colour("temperature", {"temp": t})
        if s["effect"] == "daytime":
            c1 = one_colour("daytime", {"hour": DAY_PARTS[day_part(hour_now())][1]})
        c2 = cols[1] if len(cols) > 1 else (0, 0, 0)
        # One colour cannot flow: the card would glide between it and black, i.e. flash.
        if mode == "glide" and len(cols) < 2:
            mode = "static"
        if mode in ("fade", "prism"):       # these ignore colours: do not restart them over one
            c1, c2 = (255, 0, 0), (0, 0, 0)
        return dict(mode=mode, c1=c1, c2=c2, brightness=b,
                    speed=max(0, min(100, s["speed"] + 2 * g["pace"])),
                    direction=0 if s["reverse"] else 1)

    def _slow_loop(self):
        """GPU writes, temperature and saving: nothing here needs to be quick."""
        retry = temp_due = load_due = 0.0
        while not self.stop_evt.is_set():
            now = time.monotonic()
            if now >= load_due:
                load_due = now + 0.5
                self.ctx["cpu_load"] = self.cpu_load.read()
                self.ctx["gpu_load"] = getattr(self.temp, "load", lambda: None)()
            if now >= temp_due:
                temp_due = now + 2
                self.ctx["gpu_temp"] = self.temp.read()
                self._track_band(now)
                self._track_alert(now)
                self._track_day(now)
            if not self.gpu.connected and now >= retry:
                retry = now + 30
                try:
                    self.gpu.open()
                    self.errors["gpu"] = ""
                    self._gpu_due = now     # catch up; skipped if the card already matches
                except (OSError, AttributeError) as e:
                    self.errors["gpu"] = str(e)
            if self.gpu.connected and self._gpu_due and now >= self._gpu_due:
                with self.lock:
                    self._gpu_due, c = 0.0, self.live
                try:
                    look = self.gpu_settings(c)
                    if self._sync_speed(c) and getattr(self.gpu, "shown_at", None) is None:
                        look["restart"] = True      # once per start: we must know when its cycle began
                    self.gpu.set_look(**look)
                    self.errors["gpu"] = ""
                except OSError as e:
                    self.errors["gpu"] = str(e)
                    log.warning("GPU: %s", e)
            if self._save_due and now >= self._save_due:
                with self.lock:
                    self._save_due, c = 0.0, self.cfg
                try:
                    cfgmod.save(self.path, c)
                except OSError as e:
                    log.error("could not save settings: %s", e)
            self._gpu_wake.wait(0.1)
            self._gpu_wake.clear()

    def _cpu_loop(self):
        while not self.stop_evt.is_set():
            self.ctx["cpu_temp"] = self.cpu.read()
            self.stop_evt.wait(2 if self.ctx["cpu_temp"] is not None else 5)

    @staticmethod
    def _scene_with(c, effect):
        """The first look that uses this effect, or None: the screen and the keys are only read when needed."""
        if not c["on"]:
            return None
        looks = [c["scene"], c["ram"]["scene"], c["keyboard"]["scene"], c["mouse"]["scene"]] + [p["scene"] for ps in c["headers"].values() for p in ps]
        return next((s for s in looks if s and s["effect"] == effect), None)

    def _screen_loop(self):
        from .screen import columns
        ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        try:
            self.displays = self.screen.displays()
        except OSError as e:
            log.warning("screens: %s", e)
        while not self.stop_evt.is_set():
            s = self._scene_with(self.live, "screen")
            if s is None:
                if self.screen.display is not None:
                    self.screen.close()
                    self._seen = self._shown = None
                self.stop_evt.wait(0.2)
                continue
            try:
                if self.screen.display != s["display"]:
                    self.displays = self.screen.displays()      # one may have been plugged in since
                    self.screen.open(s["display"])
                img = self.screen.grab()
                if img is not None:
                    self._seen = columns(img)
                self.errors["screen"] = ""
                self.stop_evt.wait(0.04)
            except OSError as e:
                # Normal while Windows is locked, asks for permission, or changes resolution.
                if not self.errors["screen"]:
                    log.info("screen: %s", e)
                self.errors["screen"] = str(e)
                self.screen.close()
                self.stop_evt.wait(1)
        self.screen.close()

    def _track_band(self, now):
        """Recolour the card only once it has stayed cooler or hotter for a while."""
        scene = self.live["scene"]
        band = self._band_for(self.ctx[scene["source"] + "_temp"], scene["source"])
        if band is None or band == self._band:
            self._band_since = now
        elif self._band is None or now - self._band_since >= GPU_BAND_HOLD:
            self._band, self._band_since = band, now
            if scene["effect"] == "temperature" and self.cfg["gpu"]["mode"] == "follow":
                self._gpu_due = now

    def _track_day(self, now):
        """The card holds one colour for each part of the day."""
        part, before = day_part(hour_now()), self._day
        self._day = part
        if before not in (None, part) and self.live["scene"]["effect"] == "daytime" and self.cfg["gpu"]["mode"] == "follow":
            self._gpu_due = now

    def _track_alert(self, now):
        """Start after ALERT_HOLD s too hot; end once clearly cooler, so it cannot flicker on and off."""
        a, before = self.cfg["alert"], self.alert
        temps = {s: self.ctx[s + "_temp"] for s in ("cpu", "gpu")}
        for s, t in temps.items():
            if a["on"] and t is not None and t >= a[s]:
                self._hot.setdefault(s, now)
            else:
                self._hot.pop(s, None)
        due = [s for s, since in self._hot.items() if now - since >= ALERT_HOLD]
        if due:
            s = max(due, key=lambda x: temps[x] - a[x])
            self.alert = {"source": s, "temp": temps[s], "limit": a[s], "test": False}
            self._cool_since = now
        elif self.alert and self.alert["test"]:
            if now >= self._test_until:
                self.alert = None
        elif self.alert:
            s = self.alert["source"]
            if temps[s] is not None:
                self.alert = {**self.alert, "temp": temps[s]}
                if temps[s] > a[s] - ALERT_DROP:
                    self._cool_since = now
            if not a["on"] or now - self._cool_since >= ALERT_CLEAR:
                self.alert = None
        if bool(before) != bool(self.alert):
            x = self.alert
            log.info("overheat alert: %s", f"{x['source']} at {x['temp']}, limit {x['limit']}" if x else "over")
            self._alert_changed(now)

    def _alert_changed(self, now):
        self._gpu_due = now             # one saved change on the card when it starts, one when it ends
        self._gpu_wake.set()
        self.wake.set()

    def test_alert(self):
        """Show the warning for a few seconds."""
        now = time.monotonic()
        if not self.alert:
            self._test_until = now + 7
            self.alert = {"source": "cpu", "temp": self.ctx["cpu_temp"], "limit": self.cfg["alert"]["cpu"], "test": True}
            self._alert_changed(now)

    # -- for the UI -------------------------------------------------------
    def status(self):
        f, g = self.focus, self.playing
        return {"msi": {"ok": self.msi.connected, "error": self.errors["msi"], "fps": round(self.fps)},
                "gpu": {"ok": self.gpu.connected, "error": self.errors["gpu"], "version": self.gpu.version},
                "ram": {"ok": self.ram.connected, "error": self.errors["ram"], "leds": self.ram.leds()},
                **{k: {"ok": bool(d and d.connected), "error": self.errors[k], "name": d.name if d else "",
                       "shared": bool(getattr(d, "shared", False))}
                   for k, d in (("keyboard", self.keyboard), ("mouse", self.mouse))},
                "gpu_temp": self.ctx["gpu_temp"], "cpu_temp": self.ctx["cpu_temp"],
                "cpu_error": self.cpu.error if self.cpu else "", "sync": self.sync_status(), "identify": self.identify,
                "alert": self.alert, "cpu_load": self.ctx["cpu_load"], "gpu_load": self.ctx["gpu_load"],
                "playing": g and {"name": g["name"], "effect": (g["scene"] or {}).get("effect")},
                "away": self._dim_to < 1, "focus": f and {"left": max(0, round(f["start"] + f["length"] - time.monotonic()))},
                "displays": self.displays, "screen_error": self.errors["screen"]}

    def snapshot(self):
        return {k: f.tobytes().hex() for k, f in list(self.frames.items())}
