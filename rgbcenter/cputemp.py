"""CPU temperature from the small elevated helper (tools/cputemp.cs)."""
from __future__ import annotations

import socket

HOST, PORT = "127.0.0.1", 6744


class CpuTemp:
    def __init__(self, port=PORT):
        self.port, self.error = port, ""

    def read(self):
        try:
            with socket.create_connection((HOST, self.port), timeout=0.5) as s:
                s.settimeout(2)
                text = s.makefile("r", encoding="ascii", errors="replace").readline(200).strip()
        except OSError:
            self.error = "not enabled"
            return None
        try:
            t = int(text)
        except ValueError:
            self.error = text.removeprefix("error: ") or "no answer"
            return None
        self.error = ""
        return t
