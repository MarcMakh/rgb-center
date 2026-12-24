"""MSI Mystic Light driver for the PRO Z890-S WIFI (MS-7E54).

USB HID 0DB0:0076, 290-byte config report (0x50) + 727-byte per-LED report (0x51).
Protocol derived from OpenRGB's MSIMotherboard761Controller (GPL-2.0-or-later).

Nothing here is written to the board's flash unless save=True is passed: by
default a reboot puts the board back to whatever it had stored.
"""
from __future__ import annotations

import threading
import time

import hid

VID, PID = 0x0DB0, 0x0076
SETUP_LEN = 290
MAX_LEDS = 240
ALL_SLOT = 17 * 16

# header -> (config row, per-LED hdr0, per-LED hdr1, gen1 port or None, max LEDs)
HEADERS = {
    "JARGB1": (0, 0x04, 0, 0, 240),
    "JARGB2": (1, 0x04, 1, 1, 240),
    "JARGB3": (2, 0x04, 2, 2, 240),
    "JAF":    (3, 0x08, 0, 3, 240),
    "JRGB1":  (9, 0x02, 0, None, 1),
}
MODES = {"off": 0, "wave": 1, "static": 2, "fire": 3, "breathing": 4,
         "ring": 5, "lightning": 6, "meteor": 8}
DIRECT = 9


class MsiBoard:
    def __init__(self):
        self.lock = threading.RLock()
        self.dev = None
        self.setup = bytearray(SETUP_LEN)
        self.dirty = False
        self.ready_ports: set[int] = set()
        self.name = ""

    # -- connection -------------------------------------------------------
    def open(self):
        with self.lock:
            self.close()
            d = hid.device()
            d.open(VID, PID)
            self.dev = d
            self.name = f"{d.get_manufacturer_string()} {d.get_product_string()}"
            raw = bytes(d.get_feature_report(0x50, SETUP_LEN))
            if len(raw) != SETUP_LEN or raw[0] != 0x50:
                self.close()
                raise OSError(f"unexpected config report ({len(raw)} bytes)")
            self.setup = bytearray(raw)
            self.ready_ports.clear()
            self._global_switch()

    def close(self):
        with self.lock:
            if self.dev:
                self.dev.close()
            self.dev = None

    @property
    def connected(self):
        return self.dev is not None

    # -- 64-byte command channel ------------------------------------------
    def _cmd(self, op, **at):
        buf = bytearray(64)
        buf[0], buf[1] = 0x01, op
        for k, v in at.items():
            buf[int(k[1:])] = v
        if self.dev.write(bytes(buf)) < 0:
            raise OSError("command write failed")
        return bytes(self.dev.read(64, 50) or b"")

    def _global_switch(self):
        """Turn the board's master RGB switch on if it is off."""
        r = self._cmd(0xBA)
        self.master_reply = r
        if len(r) > 6 and r[1] == 0x5A and r[6] == 0:
            self._cmd(0xBB, b6=1)

    def _gen1(self, port):
        """Plain 3-pin ARGB devices only respond with the port in Gen1 mode."""
        if port is not None and port not in self.ready_ports:
            self._cmd(0x84, b6=port, b7=0)
            self.ready_ports.add(port)
            self.dirty = True

    # -- config rows ------------------------------------------------------
    def _unsync(self):
        """Slot 17 is "all headers"; with its sync bit on (the factory state) the
        board copies that slot's effect over every header, so switch it off."""
        if self.setup[ALL_SLOT + 15] & 0x80:
            self.setup[ALL_SLOT + 1] = 0
            self.setup[ALL_SLOT + 15] &= 0x7F
            self.dirty = True

    def _row(self, header, values: dict[int, int]):
        self._unsync()
        base = HEADERS[header][0] * 16
        for k, v in values.items():
            if self.setup[base + k] != v:
                self.setup[base + k] = v
                self.dirty = True

    def flush(self, save=False):
        with self.lock:
            if save:
                self.dirty = True
            if not self.dirty:
                return
            self.setup[-1] = 1 if save else 0
            try:
                self._feature(bytes(self.setup))
            finally:
                self.setup[-1] = 0
            self.dirty = False
            time.sleep(0.05 if save else 0.02)

    def _feature(self, data):
        if self.dev.send_feature_report(data) < 0:
            raise OSError("feature report failed")

    def set_effect(self, header, mode, colors=((255, 255, 255),), speed=1, brightness=5,
                   rainbow=False, reverse=False, leds=None):
        """Run an effect on the board itself (keeps going with the app closed)."""
        with self.lock:
            colors = [tuple(c) for c in colors][:4] or [(255, 255, 255)]
            v = {1: MODES[mode], 14: len(colors) - 1,
                 15: (0x40 if reverse else 0) | (0 if rainbow else 0x20)
                     | (max(0, min(5, brightness)) << 2) | (max(0, min(2, speed)))}
            for i in range(4):
                for j, x in enumerate(colors[min(i, len(colors) - 1)]):
                    v[2 + i * 3 + j] = x
            if leds:
                v[16] = min(leds, HEADERS[header][4])
            self._gen1(HEADERS[header][3])
            self._row(header, v)

    def set_direct(self, header, leds):
        with self.lock:
            self._gen1(HEADERS[header][3])
            self._row(header, {1: DIRECT, 14: 3, 15: 0x95 if header == "JRGB1" else 0x15,
                               16: min(leds, HEADERS[header][4])})

    def send_leds(self, header, colors):
        """colors: list of (r, g, b). Header must be in direct mode and flushed."""
        _, h0, h1, _, cap = HEADERS[header]
        colors = colors[:cap]
        buf = bytearray(7 + MAX_LEDS * 3)
        buf[:7] = bytes((0x51, 0x09, h0, h1, 0, 0, len(colors)))
        for i, (r, g, b) in enumerate(colors):
            buf[7 + i * 3:10 + i * 3] = bytes((r, g, b))
        with self.lock:
            self._feature(bytes(buf))

    def read_config(self):
        with self.lock:
            return bytes(self.dev.get_feature_report(0x50, SETUP_LEN))
