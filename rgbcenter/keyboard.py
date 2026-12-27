"""Razer keyboard, through the lighting service that comes with Razer Synapse.

The service runs on this PC and only answers to the name "localhost". Colours are
live and nothing is saved: once the session ends, the keyboard goes back to the
look chosen in Synapse. Docs: https://assets.razerzone.com/dev_portal/REST/html/
"""
from __future__ import annotations

import http.client
import json
from urllib.parse import urlsplit

ROWS, COLS = 6, 22
RAZER = 0x1532


def find():
    """Name of the connected Razer keyboard, or ""."""
    import hid
    for d in hid.enumerate(RAZER):
        if (d["usage_page"], d["usage"]) == (1, 6) and d["product_string"]:
            return d["product_string"]
    return ""


class Keyboard:
    warmup = 1      # seconds it ignores colours after connecting

    def __init__(self, host="localhost", port=54235, finder=find):
        self.host, self.port, self.finder = host, port, finder
        self.http, self.path, self.name = None, "", ""

    @property
    def connected(self):
        return self.http is not None

    def _call(self, conn, method, path, body=None):
        try:
            conn.request(method, path, None if body is None else json.dumps(body), {"Content-Type": "application/json"})
            r = conn.getresponse()
            data = r.read()
            if r.status != 200:
                raise OSError(f"Razer's lighting service said {r.status}")
            return json.loads(data or b"{}")
        except (http.client.HTTPException, ValueError) as e:
            raise OSError(f"Razer's lighting service gave an unexpected answer ({type(e).__name__})") from e

    def open(self):
        self.close()
        self.name = self.finder()
        if not self.name:
            raise OSError("no Razer keyboard found")
        first = http.client.HTTPConnection(self.host, self.port, timeout=3)
        try:
            s = self._call(first, "POST", "/razer/chromasdk", {
                "title": "RGB Center", "description": "Matches the keyboard to the rest of the PC's lights",
                "author": {"name": "RGB Center", "contact": "https://github.com/MarcMakh/rgb-center"},
                "device_supported": ["keyboard"], "category": "application"})
        except ConnectionError as e:
            raise OSError("Razer's lighting service isn't running. Open Razer Synapse") from e
        finally:
            first.close()
        u = urlsplit(str(s.get("uri", "")))
        if u.hostname not in ("localhost", "127.0.0.1") or not u.port:
            raise OSError("Razer's lighting service refused the connection")
        self.path = u.path
        self.http = http.client.HTTPConnection(self.host, u.port, timeout=3)

    def beat(self):
        """Needed about once a second: the service drops a silent app after 15."""
        self._call(self.http, "PUT", self.path + "/heartbeat")

    def send(self, colors):
        """ROWS x COLS colours, row by row."""
        v = [r | g << 8 | b << 16 for r, g, b in colors]
        a = self._call(self.http, "PUT", self.path + "/keyboard",
                       {"effect": "CHROMA_CUSTOM", "param": [v[i:i + COLS] for i in range(0, ROWS * COLS, COLS)]})
        if a.get("result") != 0:
            raise OSError(f"the keyboard refused the colours ({a.get('result')})")

    def close(self):
        """Hand the keyboard back to Synapse."""
        if self.http:
            try:
                self._call(self.http, "DELETE", self.path)
            except OSError:
                pass            # it lets go by itself after 15 seconds
            self.http.close()
        self.http = None
