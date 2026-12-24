"""Zotac RTX 50-series GPU lighting over NVAPI I2C (port 1, address 0x4B).

Based on OpenRGB's ZotacBlackwellGPUController (GPL-2.0-or-later), corrected with
FireStorm captures from an identical card (OpenRGB issue 4790):
  0x20 profile: 0 = look while the GPU is idle, 1 = look while it is active
       (OpenRGB calls this "always 0", which only ever changes the idle look)
  0x21 zone: 0 logo, 1 side bar, 2 infinity mirror, 3 all (needs 0x2F = 1)
  0x16 master enable, 0x17 commit. Writing 0x20 + 0x21 also selects what is read.
The card stores every change itself, so this is only written when a setting
changes and is never used for streamed animation.
"""
from __future__ import annotations

import ctypes as C
import threading
import time

ADDR = 0x4B
MODES = {"static": 0x01, "breathe": 0x02, "fade": 0x03, "wink": 0x04, "glide": 0x08, "prism": 0x09,
         "bokeh": 0x0A, "beacon": 0x0B, "tandem": 0x18, "tidal": 0x19, "astra": 0x20, "cosmic": 0x21,
         "volta": 0x22}
ALL_ZONES = 3
NVIDIA_5070TI, ZOTAC_SUBSYS = 0x2C0510DE, 0x276219DA


class _I2C(C.Structure):
    _fields_ = [("version", C.c_uint32), ("display_mask", C.c_uint32), ("is_ddc", C.c_uint8),
                ("addr", C.c_uint8), ("reg", C.POINTER(C.c_uint8)), ("reg_size", C.c_uint32),
                ("data", C.POINTER(C.c_uint8)), ("size", C.c_uint32), ("speed", C.c_uint32),
                ("speed_khz", C.c_uint32), ("port", C.c_uint8), ("port_set", C.c_uint32)]


class ZotacGpu:
    def __init__(self):
        self.lock = threading.RLock()
        self.gpu = None
        self.version = ""
        self._enabled = False
        self.shown_at = None    # when the look on show was last (re)started by us
        self._stored = {}       # profile -> registers known to be on the card

    def open(self):
        with self.lock:
            self.gpu, self._stored, self._enabled = None, {}, False
            qi = C.WinDLL("nvapi64.dll").nvapi_QueryInterface
            qi.restype, qi.argtypes = C.c_void_p, [C.c_uint32]

            def fn(i, *a):
                p = qi(i)
                if not p:
                    raise OSError(f"NVAPI function {i:08X} missing")
                return C.CFUNCTYPE(C.c_int, *a)(p)

            if fn(0x0150E828)():
                raise OSError("NVAPI failed to start")
            hs, n = (C.c_void_p * 64)(), C.c_int()
            if fn(0xE5AC921F, C.c_void_p, C.c_void_p)(hs, C.byref(n)) or not n.value:
                raise OSError("no NVIDIA GPU found")
            ids = fn(0x2DDFB66E, C.c_void_p, *[C.c_void_p] * 4)
            self._read = fn(0x4D7B0709, C.c_void_p, C.c_void_p, C.c_void_p)
            self._write = fn(0x283AC65A, C.c_void_p, C.c_void_p, C.c_void_p)
            for h in hs[:n.value]:
                dev, sub, rev, ext = (C.c_uint32() for _ in range(4))
                if ids(h, C.byref(dev), C.byref(sub), C.byref(rev), C.byref(ext)):
                    continue
                if (dev.value, sub.value) != (NVIDIA_5070TI, ZOTAC_SUBSYS):
                    continue
                self.gpu = h
                ver = self._xfer(self._read, 0xF0, bytes(32)).split(b"\0")[0]
                # Only ever write to a chip that identifies itself as expected.
                if not ver.startswith(b"N762"):
                    self.gpu = None
                    raise OSError(f"unexpected GPU lighting firmware {ver!r}")
                self.version = ver.decode("ascii")
                return
            raise OSError("this Zotac card was not found")

    @property
    def connected(self):
        return self.gpu is not None

    def _xfer(self, func, reg, data: bytes):
        buf = (C.c_uint8 * max(1, len(data)))(*data)
        r, unk = (C.c_uint8 * 1)(reg), C.c_uint32()
        info = _I2C(C.sizeof(_I2C) | 3 << 16, 0, 0, ADDR << 1, r, 1, buf, len(data), 0xFFFF, 0, 1, 1)
        for _ in range(5):
            st = func(self.gpu, C.byref(info), C.byref(unk))
            if not st:
                break
            time.sleep(0.004)       # another program (Afterburner, HWiNFO) is using the bus
        if st:
            raise OSError(f"GPU I2C register 0x{reg:02X} failed ({st})")
        return bytes(buf)

    def _put(self, reg, v):
        self._xfer(self._write, reg, bytes([v]))
        time.sleep(0.011)       # FireStorm's pace; at 3 ms the zone select gets lost

    def read_look(self, profile, zone):
        """Registers 0x22-0x2F as stored for one profile and zone."""
        with self.lock:
            self._put(0x20, profile)
            self._put(0x21, zone)
            time.sleep(0.01)
            return [self._xfer(self._read, r, b"\0")[0] for r in range(0x22, 0x30)]

    def set_look(self, mode="static", c1=(255, 255, 255), c2=(0, 0, 0), brightness=100, speed=50, direction=1,
                 restart=False):
        """Whole card, idle and active. Returns True if anything was written."""
        regs = (MODES[mode], *c1, *c2, max(0, min(100, brightness)), max(0, min(100, speed)), direction, 0, 1, 1, 1)
        with self.lock:
            # Active first: that is the look on show, so the change is seen sooner.
            for profile in (1, 0):
                if profile not in self._stored:
                    self._stored[profile] = tuple(self.read_look(profile, ALL_ZONES))
            # Skip what the card already holds, to spare its memory.
            todo = [p for p in (1, 0) if self._stored[p] != regs or (restart and p == 1)]
            if not todo:
                return False
            if not self._enabled:
                self._put(0x16, 1)
                self._enabled = True
            for attempt in range(3):
                for profile in todo:
                    self._stored.pop(profile, None)
                    if attempt < 2:
                        # All 16 registers at once, as FireStorm does on this card: about
                        # 10 ms instead of 190, so the change lands with the other lights.
                        self._xfer(self._write, 0x20, bytes((profile, ALL_ZONES, *regs)))
                        time.sleep(0.011)
                    else:
                        for i, v in enumerate((profile, ALL_ZONES, *regs)):
                            self._put(0x20 + i, v)
                    self._put(0x17, 1)
                    if profile == 1:
                        self.shown_at = time.monotonic()
                time.sleep(0.03)
                for profile in list(todo):
                    if tuple(self.read_look(profile, ALL_ZONES)) == regs:
                        self._stored[profile] = regs
                        todo.remove(profile)
                if not todo:
                    return True
            raise OSError("the graphics card did not keep the new look")
