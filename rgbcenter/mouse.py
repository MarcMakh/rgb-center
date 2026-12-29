"""Logitech G502 HERO, over its own USB channel (HID++ 2.0, feature 0x8070).

Packet layout as in OpenRGB (GPL-2.0-or-later). Every colour is marked temporary, so
nothing is saved to the mouse. The mouse only shows them once "software control" is
fully on (1, 1); G HUB leaves it at (1, 0) and gets it back on close.

Windows also offers this mouse as a Dynamic Lighting device. That is not used here:
Logitech's service behind it stopped answering after a single unexpected request.
"""
from __future__ import annotations

import time
from collections import deque

LOGITECH, KNOWN = 0x046D, {0xC08B: "Logitech G502 HERO"}
LONG, WIRED, SELF = 0x11, 0xFF, 0x0B            # message kind, device index, our own mark on each request
RGB = 0x8070
ZONE_COUNT, GET_CONTROL, SET_CONTROL, SET_EFFECT, GET_EFFECT = 0x00, 0x70, 0x80, 0x30, 0xE0


class NoAnswer(OSError):
    pass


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
    patience = 4        # seconds of silence before it counts as disconnected

    def __init__(self, finder=find, opener=open_hid):
        self.finder, self.opener = finder, opener
        self.dev, self.name, self.heard = None, "", 0.0
        self.rgb, self.before, self.control = 0, [], (1, 0)
        self.rival = deque(maxlen=6)            # when another program last set the lights

    @property
    def connected(self):
        return self.dev is not None

    @property
    def shared(self):
        """Another program, such as Windows' Dynamic Lighting, is colouring the mouse too."""
        r = self.rival                          # once or twice is only G HUB changing profile
        return self.connected and len(r) == r.maxlen and time.monotonic() - r[0] < 30

    def _ask(self, feature, function, *data):
        m = bytes((LONG, WIRED, feature, function | SELF, *data)).ljust(20, b"\0")
        for _ in range(4):                      # a request is lost when two programs talk at once: ask again
            if self.dev.write(m) < 0:
                raise OSError("the mouse was unplugged")
            end = time.monotonic() + 0.12       # it normally takes 2 ms
            while time.monotonic() < end:       # answers to other programs arrive here too: wait for ours
                r = bytes(self.dev.read(20, 30))
                if len(r) != 20 or r[1] != WIRED:
                    continue
                if r[2] == feature and r[3] == function | SELF:
                    if function == GET_EFFECT and r[4] != data[0]:
                        continue                # a late answer about the other light
                    self.heard = time.monotonic()
                    return r[4:]
                if r[2] == 0xFF and r[3] == feature and r[4] == function | SELF:
                    raise OSError(f"the mouse refused (error {r[5]})")
                if self.rgb and r[2] == self.rgb and r[3] & 0xF0 == SET_EFFECT and r[3] & 0x0F != SELF:
                    self.rival.append(time.monotonic())
        raise NoAnswer("the mouse didn't answer")

    def _silent(self):
        """It goes quiet for a moment when another program keeps it busy. Too long, and it is gone."""
        if time.monotonic() - self.heard > self.patience:
            raise NoAnswer("the mouse didn't answer")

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
        try:
            if tuple(self._ask(self.rgb, GET_CONTROL)[:2]) == (1, 1):
                return False
            self._ask(self.rgb, SET_CONTROL, 1, 1)
        except NoAnswer:
            self._silent()
        return True

    def _effect(self, zone, kind, r, g, b, param):
        self._ask(self.rgb, SET_EFFECT, zone, kind, r, g, b, param, 0, 0, 0, 0, 0, 0, 0)     # last 0: do not save

    def send(self, colors):
        try:
            for z, c in zip(range(len(self.before)), colors):
                self._effect(z, 1, *c, 2)
        except NoAnswer:
            self._silent()                      # the next colours are along in a moment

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
