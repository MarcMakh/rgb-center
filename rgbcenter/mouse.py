"""Logitech G502 HERO, over its own USB channel (HID++ 2.0, feature 0x8070).

Packet layout as in OpenRGB (GPL-2.0-or-later). Every colour is marked temporary, so
nothing is saved to the mouse. The mouse only shows them once "software control" is
fully on (1, 1); G HUB leaves it at (1, 0) and gets it back on close.

Windows also offers this mouse as a Dynamic Lighting device. That is not used here:
Logitech's service behind it stopped answering after a single unexpected request.
"""
from __future__ import annotations

import time

LOGITECH, KNOWN = 0x046D, {0xC08B: "Logitech G502 HERO"}
LONG, WIRED, SELF = 0x11, 0xFF, 0x0B            # message kind, device index, our own mark on each request
RGB = 0x8070
ZONE_COUNT, GET_CONTROL, SET_CONTROL, SET_EFFECT, GET_EFFECT = 0x00, 0x70, 0x80, 0x30, 0xE0


def find():
    """(USB path, name) of a supported mouse, or None."""
    import hid
    for d in hid.enumerate(LOGITECH):
        if d["product_id"] in KNOWN and (d["usage_page"], d["usage"]) == (0xFF00, 2):
            return d["path"], KNOWN[d["product_id"]]
    return None


def open_hid(path):
    import hid
    h = hid.device()
    h.open_path(path)
    return h


class Mouse:
    warmup = 0

    def __init__(self, finder=find, opener=open_hid):
        self.finder, self.opener = finder, opener
        self.dev, self.name = None, ""
        self.rgb, self.before, self.control = 0, [], (1, 0)

    @property
    def connected(self):
        return self.dev is not None

    def _ask(self, feature, function, *data):
        m = bytes((LONG, WIRED, feature, function | SELF, *data)).ljust(20, b"\0")
        if self.dev.write(m) < 0:
            raise OSError("the mouse was unplugged")
        end = time.monotonic() + 0.4
        while time.monotonic() < end:           # G HUB's answers arrive here too: wait for ours
            r = bytes(self.dev.read(20, 50))
            if len(r) == 20 and r[1] == WIRED:
                if r[2] == feature and r[3] == function | SELF:
                    return r[4:]
                if r[2] == 0xFF and r[3] == feature and r[4] == function | SELF:
                    raise OSError(f"the mouse refused (error {r[5]})")
        raise OSError("the mouse didn't answer")

    def open(self):
        self.close()
        hit = self.finder()
        self.name = hit[1] if hit else ""
        if not hit:
            raise OSError("no supported mouse found")
        self.dev = self.opener(hit[0])
        try:
            self.rgb = self._ask(0, 0, RGB >> 8, RGB & 0xFF)[0]
            zones = self._ask(self.rgb, ZONE_COUNT)[0] if self.rgb else 0
            if not zones:
                raise OSError("this mouse has no lights to control")
            self.before = [self._ask(self.rgb, GET_EFFECT, z)[:6] for z in range(min(zones, 2))]
            c = tuple(self._ask(self.rgb, GET_CONTROL)[:2])
            self.control = c if c != (1, 1) else (1, 0)
            self._ask(self.rgb, SET_CONTROL, 1, 1)
        except OSError:
            self.dev.close()
            self.dev = None
            raise

    def beat(self):
        """True if G HUB had taken the lights back, so the colours must be sent again."""
        if tuple(self._ask(self.rgb, GET_CONTROL)[:2]) == (1, 1):
            return False
        self._ask(self.rgb, SET_CONTROL, 1, 1)
        return True

    def _effect(self, zone, kind, r, g, b, param):
        self._ask(self.rgb, SET_EFFECT, zone, kind, r, g, b, param, 0, 0, 0, 0, 0, 0, 0)     # last 0: do not save

    def send(self, colors):
        for z, c in zip(range(len(self.before)), colors):
            self._effect(z, 1, *c, 2)

    def close(self):
        """Hand the lights back to G HUB."""
        if self.dev:
            try:
                for e in self.before:
                    self._effect(*e)
                self._ask(self.rgb, SET_CONTROL, *self.control)
            except (OSError, ValueError):
                pass
            self.dev.close()
        self.dev = None
