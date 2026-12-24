"""Tells Windows the window is RGB Center, not Python, so pinning it works."""
from __future__ import annotations

import ctypes
import uuid
from ctypes import wintypes

APP_ID = "RGBCenter.Lights"      # "RGBCenter" was taken by an old pin that opens plain Python
_APP_MODEL = uuid.UUID("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3")
_STORE = uuid.UUID("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")
RELAUNCH, ICON, NAME, ID = 2, 3, 4, 5           # System.AppUserModel.* property numbers


class _Key(ctypes.Structure):
    _fields_ = [("fmt", ctypes.c_byte * 16), ("pid", wintypes.DWORD)]


class _Variant(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("pad", ctypes.c_ushort * 3), ("text", ctypes.c_wchar_p), ("pad2", ctypes.c_void_p)]


def _guid(u):
    return (ctypes.c_byte * 16).from_buffer_copy(u.bytes_le)


def _write(open_store, values):
    ctypes.windll.ole32.CoInitialize(None)
    store = ctypes.c_void_p()
    iid = _guid(_STORE)
    if open_store(ctypes.byref(iid), ctypes.byref(store)) or not store:
        raise OSError("Windows would not open the taskbar properties")
    table = ctypes.cast(ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])
    set_value = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_Key), ctypes.POINTER(_Variant))(table[6])
    commit = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(table[7])
    try:
        for pid, text in values:
            if set_value(store, _Key(_guid(_APP_MODEL), pid), _Variant(vt=31, text=text)) < 0:
                raise OSError(f"Windows refused taskbar property {pid}")
        if commit(store) < 0:
            raise OSError("Windows did not save the taskbar properties")
    finally:
        release(store)


def brand_window(hwnd, command, icon, name):
    """What a pin made from the open window will run, show and be called."""
    f = ctypes.windll.shell32.SHGetPropertyStoreForWindow
    f.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p]
    _write(lambda iid, out: f(hwnd, iid, out), [(RELAUNCH, command), (ICON, icon), (NAME, name), (ID, APP_ID)])


def brand_shortcut(path):
    """Same ID as the window, so a pinned shortcut and the open window share one button."""
    f = ctypes.windll.shell32.SHGetPropertyStoreFromParsingName
    f.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
    _write(lambda iid, out: f(str(path), None, 2, iid, out), [(ID, APP_ID)])
