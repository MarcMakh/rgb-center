"""Corsair Vengeance RGB DDR5, through a private OpenRGB server.

RAM lighting sits on the SMBus, which Windows only opens to administrators, so
OpenRGB runs elevated from a scheduled task (see tools/install_ram.ps1). It is
bound to 127.0.0.1 and configured to look at Corsair RAM only.
"""
from __future__ import annotations

import socket
import threading

HOST, PORT = "127.0.0.1", 6743


class Ram:
    def __init__(self):
        self.lock = threading.RLock()
        self.client = None
        self.sticks = []

    def server_up(self):
        with socket.socket() as s:
            s.settimeout(0.3)
            return s.connect_ex((HOST, PORT)) == 0

    def open(self):
        with self.lock:
            self.close()
            if not self.server_up():
                raise OSError("RAM control is not enabled")
            from openrgb import OpenRGBClient
            self.client = OpenRGBClient(HOST, PORT, "RGB Center")
            self.sticks = [d for d in self.client.devices if "Corsair" in d.name]
            if not self.sticks:
                self.close()
                raise OSError("OpenRGB is running but found no Corsair RAM")
            for d in self.sticks:
                names = [m.name.lower() for m in d.modes]
                if "direct" in names:
                    d.set_mode(names.index("direct"))

    def close(self):
        with self.lock:
            if self.client:
                try:
                    self.client.disconnect()
                except Exception:
                    pass
            self.client, self.sticks = None, []

    @property
    def connected(self):
        return bool(self.sticks)

    def leds(self):
        return [len(d.leds) for d in self.sticks]

    def send(self, i, colors):
        from openrgb.utils import RGBColor
        with self.lock:
            self.sticks[i].set_colors([RGBColor(*c) for c in colors], fast=True)
