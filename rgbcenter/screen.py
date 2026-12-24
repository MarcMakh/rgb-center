"""Tiny live thumbnail of a screen, for the Match the screen effect.

Uses Desktop Duplication: Windows hands over the finished picture on the graphics
card, the card shrinks it, and only about 50 x 20 pixels ever reach the CPU.
Nothing is stored or sent anywhere.
"""
from __future__ import annotations

import ctypes as C
import struct
import uuid
from ctypes import wintypes as W

import numpy as np

WAIT_TIMEOUT = 0x887A0027
BGRA8, BGRA8_SRGB = 87, 91      # sRGB so the card averages real light, not coded values
HDR16 = 10                      # what an HDR screen shows: half floats, already real light


def _guid(s):
    return (C.c_ubyte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)


FACTORY1 = _guid("770aae78-f26f-4dba-a829-253c83d1b387")
OUTPUT1 = _guid("00cddea8-939b-4b83-a340-a685226666cc")
OUTPUT5 = _guid("80a07424-ab52-42eb-833c-0c42fd282d98")
TEXTURE2D = _guid("6f15aaf2-d208-4e89-9ab4-489535d34f9c")


class _OutputDesc(C.Structure):
    _fields_ = [("name", W.WCHAR * 32), ("rect", W.RECT), ("attached", W.BOOL), ("rotation", C.c_uint),
                ("monitor", C.c_void_p)]


class _TexDesc(C.Structure):
    _fields_ = [(n, C.c_uint) for n in ("w", "h", "mips", "array", "format", "samples", "quality", "usage", "bind",
                                        "cpu", "misc")]


class _FrameInfo(C.Structure):
    _fields_ = [("present", C.c_longlong), ("mouse", C.c_longlong), ("frames", C.c_uint), ("rects", C.c_int),
                ("protected", C.c_int), ("pointer", C.c_int * 3), ("meta", C.c_uint), ("shape", C.c_uint)]


class _Mapped(C.Structure):
    _fields_ = [("data", C.c_void_p), ("row", C.c_uint), ("depth", C.c_uint)]


class ScreenError(OSError):
    def __init__(self, what, hr):
        self.hr = hr & 0xFFFFFFFF
        super().__init__(f"{what} failed (0x{self.hr:08X})")


def _call(obj, index, *args, ret=C.c_long):
    """Call method `index` of a COM object. Arguments must already be ctypes values."""
    table = C.cast(obj, C.POINTER(C.POINTER(C.c_void_p)))[0]
    return C.WINFUNCTYPE(ret, C.c_void_p, *[type(a) for a in args])(table[index])(obj, *args)


def _ok(what, hr):
    if hr < 0:
        raise ScreenError(what, hr)


def _ref(x):
    return C.cast(C.byref(x), C.c_void_p)


def monitors():
    """{Windows' name for a screen: (model, brightness of white in HDR)}."""
    u, paths, modes = C.WinDLL("user32"), C.c_uint(), C.c_uint()
    if u.GetDisplayConfigBufferSizes(2, C.byref(paths), C.byref(modes)):
        return {}
    ps, ms = (C.c_ubyte * (72 * paths.value))(), (C.c_ubyte * (64 * modes.value))()
    if u.QueryDisplayConfig(2, C.byref(paths), ps, C.byref(modes), ms, None):
        return {}

    def ask(kind, size, where):
        buf = C.create_string_buffer(struct.pack("<II", kind, size) + where, size)
        return bytes(size) if u.DisplayConfigGetDeviceInfo(buf) else buf.raw

    def text(b):
        return b.decode("utf-16-le", "replace").split("\0")[0]

    out = {}
    for i in range(paths.value):
        p = bytes(ps[72 * i:72 * i + 72])
        white = struct.unpack_from("<I", ask(11, 24, p[20:32]), 20)[0] / 1000
        out[text(ask(1, 84, p[:12])[20:])] = (text(ask(2, 420, p[20:32])[36:164]), white or 1.0)
    return out


def hdr_to_picture(light, white):
    """HDR light to the 0..1 values of a normal picture. Highlights above white keep their colour."""
    light = np.nan_to_num(np.asarray(light, np.float32), posinf=0, neginf=0).clip(0) / white
    return np.sqrt(light / np.maximum(light.max(2, keepdims=True), 1))


class Screen:
    def __init__(self):
        self._keep, self.display, self.dup = [], None, None
        self.ctx = self.small = self.mips = self.view = None

    # -- finding screens --------------------------------------------------
    @staticmethod
    def _release(o):
        if o:
            _call(o, 2, ret=C.c_ulong)

    def _outputs(self):
        """[(adapter, output, desc)], main screen first. The caller releases them."""
        f = C.c_void_p()
        _ok("CreateDXGIFactory1", C.WinDLL("dxgi").CreateDXGIFactory1(_ref(FACTORY1), C.byref(f)))
        found, i = [], 0
        while True:
            a = C.c_void_p()
            if _call(f, 7, C.c_uint(i), _ref(a)) < 0:
                break
            i, j = i + 1, 0
            while True:
                o, d = C.c_void_p(), _OutputDesc()
                if _call(a, 7, C.c_uint(j), _ref(o)) < 0:
                    break
                j += 1
                _ok("GetDesc", _call(o, 7, _ref(d)))
                if d.attached:
                    _call(a, 1, ret=C.c_ulong)
                    found.append((a, o, d))
                else:
                    self._release(o)
            self._release(a)
        self._release(f)
        found.sort(key=lambda x: (x[2].rect.left, x[2].rect.top) != (0, 0))
        return found

    def displays(self):
        out, known = [], monitors()
        for a, o, d in self._outputs():
            r = d.rect
            out.append(f"{known.get(d.name, ('',))[0] or 'Screen'} ({r.right - r.left} x {r.bottom - r.top})")
            self._release(o)
            self._release(a)
        return out

    # -- capturing --------------------------------------------------------
    def open(self, display=0):
        self.close()
        outs = self._outputs()
        try:
            if not outs:
                raise OSError("no screen found")
            a, o, d = outs[display if display < len(outs) else 0]
            dev, ctx, o1, dup = (C.c_void_p() for _ in range(4))
            _ok("D3D11CreateDevice", C.WinDLL("d3d11").D3D11CreateDevice(
                a, 0, None, 0, None, 0, 7, C.byref(dev), None, C.byref(ctx)))
            self._keep += [dev, ctx]
            # Ask for the real HDR picture: the one Windows converts to normal colour is too bright and pale.
            if _call(o, 0, _ref(OUTPUT5), _ref(o1)) >= 0:
                self._keep.append(o1)
                formats = (C.c_uint * 2)(HDR16, BGRA8)
                _ok("DuplicateOutput1", _call(o1, 26, dev, C.c_uint(0), C.c_uint(2), _ref(formats), _ref(dup)))
            else:
                _ok("IDXGIOutput1", _call(o, 0, _ref(OUTPUT1), _ref(o1)))
                self._keep.append(o1)
                _ok("DuplicateOutput", _call(o1, 22, dev, _ref(dup)))
            self._keep.append(dup)
            self.dev, self.ctx, self.dup, self.rotation, self.display = dev, ctx, dup, d.rotation, display
            self.white = monitors().get(d.name, ("", 1.0))[1]
        except OSError:
            self.close()
            raise
        finally:
            for a, o, _ in outs:
                self._release(o)
                self._release(a)

    def close(self):
        for o in reversed(self._keep):
            self._release(o)
        self._keep, self.display, self.dup = [], None, None
        self.ctx = self.small = self.mips = self.view = None

    def _texture(self, **k):
        d, t = _TexDesc(array=1, samples=1, **k), C.c_void_p()
        _ok("CreateTexture2D", _call(self.dev, 5, _ref(d), C.c_void_p(), _ref(t)))
        self._keep.append(t)
        return t

    def _prepare(self, tex):
        d = _TexDesc()
        _call(tex, 10, _ref(d), ret=None)
        if d.format not in (BGRA8, HDR16):
            raise OSError(f"this screen's colour format ({d.format}) isn't supported yet")
        self.hdr = d.format == HDR16
        fmt = HDR16 if self.hdr else BGRA8_SRGB
        self.level = 0
        while max(d.w, d.h) >> self.level > 64:
            self.level += 1
        self.w, self.h = max(1, d.w >> self.level), max(1, d.h >> self.level)
        self.mips = self._texture(w=d.w, h=d.h, mips=self.level + 1, format=fmt, usage=0, bind=0x28, misc=1)
        self.small = self._texture(w=self.w, h=self.h, mips=1, format=fmt, usage=3, cpu=0x20000)
        self.view = C.c_void_p()
        _ok("CreateShaderResourceView", _call(self.dev, 7, self.mips, C.c_void_p(), _ref(self.view)))
        self._keep.append(self.view)

    def grab(self, timeout_ms=100):
        """Small RGB picture (rows, columns, 3) of 0..1, or None if nothing changed."""
        info, res, tex = _FrameInfo(), C.c_void_p(), C.c_void_p()
        hr = _call(self.dup, 8, C.c_uint(timeout_ms), _ref(info), _ref(res))
        if hr & 0xFFFFFFFF == WAIT_TIMEOUT:
            return None
        _ok("AcquireNextFrame", hr)
        try:
            # Only the mouse moved, or the empty placeholder that can come first, whose format can differ.
            if not info.present:
                return None
            _ok("ID3D11Texture2D", _call(res, 0, _ref(TEXTURE2D), _ref(tex)))
            if not self.mips:
                self._prepare(tex)
            zero, none = C.c_uint(0), C.c_void_p()
            _call(self.ctx, 46, self.mips, zero, zero, zero, zero, tex, zero, none, ret=None)
        finally:
            self._release(tex)
            self._release(res)
            _call(self.dup, 14)
        _call(self.ctx, 54, self.view, ret=None)
        _call(self.ctx, 46, self.small, zero, zero, zero, zero, self.mips, C.c_uint(self.level), none, ret=None)
        m = _Mapped()
        _ok("Map", _call(self.ctx, 14, self.small, zero, C.c_uint(1), zero, _ref(m)))
        try:
            raw = np.ctypeslib.as_array(C.cast(m.data, C.POINTER(C.c_ubyte)), (self.h, m.row))
            if self.hdr:
                half = raw[:, :self.w * 8].copy().view(np.float16).reshape(self.h, self.w, 4)
                img = hdr_to_picture(half[:, :, :3], self.white)
            else:
                img = raw[:, :self.w * 4].reshape(self.h, self.w, 4)[:, :, 2::-1] / 255.0
        finally:
            _call(self.ctx, 15, self.small, zero, ret=None)
        return np.rot90(img, {2: -1, 3: 2, 4: 1}.get(self.rotation, 0))     # screens turned on their side


def columns(img, n=12):
    """The picture's main colour in n strips from left to right, as squared (light) values.

    Colourful pixels count for more, so a grey background does not wash everything out.
    """
    light = np.asarray(img, float) ** 2
    hi, lo = light.max(2), light.min(2)
    weight = 0.03 + (hi - lo)
    edges = np.linspace(0, light.shape[1], n + 1).round().astype(int)
    out = np.empty((n, 3))
    for i in range(n):
        a, b = edges[i], max(edges[i] + 1, edges[i + 1])
        w = weight[:, a:b, None]
        out[i] = (light[:, a:b] * w).sum((0, 1)) / w.sum()
    # Deepen the colours a little: LEDs look paler than a screen does.
    top = out.max(1, keepdims=True)
    deep = out - 0.5 * out.min(1, keepdims=True)
    deep *= top / np.maximum(deep.max(1, keepdims=True), 1e-6)
    # Same cap as white in other looks, so a white page is not a floodlight.
    return deep * np.minimum(1, 1.2 / np.maximum(deep.sum(1, keepdims=True), 1e-6))
