"""What is happening on the PC: key presses, being away, and which game is running.

Everything here only looks; it needs no administrator rights and changes nothing. Key
presses are turned into a place on the keyboard straight away. Which key it was is not
kept, saved or sent, and nothing is read at all unless Typing ripples is in use.
"""
from __future__ import annotations

import ctypes
import json
import re
from ctypes import wintypes
from pathlib import Path


def _row(row, first, *codes):
    return {vk: (row, first + i) for i, vk in enumerate(codes) if vk}


# Windows key code -> row and column in Razer's 6 x 22 layout.
CELLS = {
    **_row(0, 1, 0x1B, 0, *range(0x70, 0x7C), 0x2C, 0x91, 0x13),
    **_row(1, 1, 0xC0, *b"1234567890", 0xBD, 0xBB, 0x08, 0x2D, 0x24, 0x21, 0x90, 0x6F, 0x6A, 0x6D),
    **_row(2, 1, 0x09, *b"QWERTYUIOP", 0xDB, 0xDD, 0xDC, 0x2E, 0x23, 0x22, 0x67, 0x68, 0x69, 0x6B),
    **_row(3, 1, 0x14, *b"ASDFGHJKL", 0xBA, 0xDE, 0, 0x0D, 0, 0, 0, 0x64, 0x65, 0x66),
    **_row(4, 1, 0xA0, 0, *b"ZXCVBNM", 0xBC, 0xBE, 0xBF, 0, 0xA1, 0, 0x26, 0, 0x61, 0x62, 0x63),
    **_row(5, 1, 0xA2, 0x5B, 0xA4, 0, 0, 0, 0x20, 0, 0, 0, 0xA5, 0, 0x5D, 0xA3, 0x25, 0x28, 0x27, 0, 0x60, 0x6E),
}
BUTTONS = (1, 2, 4, 5, 6)       # mouse buttons


class _LastInput(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("tick", wintypes.DWORD)]


# Things that sit in a game's folder and stay open without the game.
NOT_THE_GAME = re.compile(r"launcher|client|service|crash|updat|tray|helper|setup|install|overlay|webview|cef", re.I)


def inside(program, place):
    """Is this program the chosen one, or a game somewhere in the chosen folder?"""
    a, b = program.casefold(), place.casefold().rstrip("\\")
    return a == b or a.startswith(b + "\\") and not NOT_THE_GAME.search(Path(program).stem)


def find_game(open_programs, chosen, library=()):
    """The first match among the chosen games (most exact place first), then the library."""
    for g in (*sorted(chosen, key=lambda g: -len(g["path"])), *library):
        if any(inside(p["path"], g["path"]) for p in open_programs):
            return g
    return None


class Watch:
    def __init__(self, library=None):
        self.library_file = library             # Game Center's list of games, if that app is here
        self._library, self._stamp = [], None
        self._down = set()
        self.user, self.kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        self.power = ctypes.WinDLL("powrprof")
        self.user.GetAsyncKeyState.restype = ctypes.c_short
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]

    def presses(self):
        """Places of the keys that went down since the last look, and how many mouse clicks."""
        down = {vk for vk in (*CELLS, *BUTTONS) if self.user.GetAsyncKeyState(vk) & 0x8000}
        new, self._down = down - self._down, down
        return [CELLS[vk] for vk in new if vk in CELLS], sum(vk in BUTTONS for vk in new)

    def idle(self):
        """Seconds since the keyboard or mouse was last used."""
        i = _LastInput(ctypes.sizeof(_LastInput), 0)
        if not self.user.GetLastInputInfo(ctypes.byref(i)):
            return 0.0
        return ((self.kernel.GetTickCount() - i.tick) & 0xFFFFFFFF) / 1000

    def busy(self):
        """A film, call or game is keeping the screen awake."""
        state = ctypes.c_ulong()
        return self.power.CallNtPowerInformation(16, None, 0, ctypes.byref(state), 4) == 0 and bool(state.value & 2)

    def _path(self, pid):
        h = self.kernel.OpenProcess(0x1000, False, pid)     # may only ask for its name
        if not h:
            return ""
        name, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        ok = self.kernel.QueryFullProcessImageNameW(h, 0, name, ctypes.byref(size))
        self.kernel.CloseHandle(h)
        return name.value if ok else ""

    def windows(self):
        """Programs with a window open, to pick from: [{"name", "path"}]."""
        pids = set()

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def each(hwnd, _):
            if self.user.IsWindowVisible(hwnd) and self.user.GetWindowTextLengthW(hwnd):
                pid = wintypes.DWORD()
                self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                pids.add(pid.value)
            return True
        self.user.EnumWindows(each, 0)
        out = {p.casefold(): {"name": Path(p).stem, "path": p} for p in map(self._path, pids)
               if p and "\\windows\\" not in p.casefold()}
        return sorted(out.values(), key=lambda x: x["name"].casefold())

    def library(self):
        """Games known to Game Center: [{"name", "path"}]. Read only."""
        try:
            stamp = self.library_file.stat().st_mtime_ns if self.library_file else None
            if stamp != self._stamp:
                games = json.loads(self.library_file.read_text(encoding="utf-8"))["games"].values()
                self._library = sorted(({"name": str(g["name"]), "path": str(g["folder"])} for g in games
                                        if g.get("name") and str(g.get("folder", "")).count("\\") > 1 and not g.get("missing")),
                                       key=lambda x: x["name"].casefold())
                self._stamp = stamp
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            pass                                # being written, moved or not installed: keep the last list
        return self._library
