"""RGB Center: control case fans, Strimers, RAM and GPU lighting from one window.

  app.py               open the window (starts the light engine if needed)
  app.py --background  run only the light engine
  app.py --port N --data DIR   separate instance, for development
"""
from __future__ import annotations

import argparse
import ctypes
import getpass
import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAM_SCRIPT, CPU_SCRIPT = (ROOT / "tools" / f"install_{x}.ps1" for x in ("ram", "cputemp"))
STARTUP = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup/RGB Center.lnk"
ICON = ROOT / "rgb-fan.ico"
NO_WINDOW = 0x08000000


def pythonw():
    p = Path(sys.executable).with_name("pythonw.exe")
    return str(p if p.exists() else sys.executable)


def set_autostart(on):
    if not on:
        STARTUP.unlink(missing_ok=True)
        return
    env = dict(os.environ, RC_LNK=str(STARTUP), RC_EXE=pythonw(), RC_APP=str(ROOT / "app.py"), RC_DIR=str(ROOT))
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:RC_LNK);$s.TargetPath=$env:RC_EXE;"
                    "$s.Arguments='\"'+$env:RC_APP+'\" --background';$s.WorkingDirectory=$env:RC_DIR;$s.Save()")],
                   env=env, check=True, creationflags=NO_WINDOW, timeout=30)


def admin_setup(script, remove=False):
    """Opens the Windows admin prompt; returns False if it was declined."""
    user = f"{os.environ.get('USERDOMAIN', '.')}\\{getpass.getuser()}"
    args = f'-NoProfile -ExecutionPolicy Bypass -File "{script}" -User "{user}"' + (" -Remove" if remove else "")
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", args, str(ROOT), 0) > 32


def make_handler(engine, port, shutdown):
    from rgbcenter.effects import EFFECTS, RAINBOW_OK
    from rgbcenter.msi import HEADERS
    from rgbcenter.zotac import MODES
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, body, code=200, ctype="application/json"):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def allowed(self):
            # Stops other websites from driving the lights through the browser.
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in hosts and (not origin or origin.split("://")[-1] in hosts)

        def do_GET(self):
            if not self.allowed():
                return self.reply({"error": "forbidden"}, 403)
            path = self.path.split("?")[0]
            if path == "/":
                return self.reply((ROOT / "web" / "index.html").read_bytes(), ctype="text/html; charset=utf-8")
            if path == "/api/state":
                return self.reply({
                    "app": "rgbcenter", "config": engine.cfg, "status": engine.status(), "autostart": STARTUP.exists(),
                    "effects": [{"id": k, "name": v[1], "colors": v[2], "max": v[3], "animated": v[4],
                                 "group": v[5], "rainbow": k in RAINBOW_OK}
                                for k, v in EFFECTS.items()],
                    "headers": {h: v[4] for h, v in HEADERS.items()}, "gpu_modes": list(MODES)})
            if path == "/api/games":        # to pick from
                w = engine.watch
                return self.reply({"library": w.library() if w else [], "open": w.windows() if w else []})
            if path == "/api/live":
                return self.reply({"frames": engine.snapshot(), "status": engine.status(),
                                   "page": (ROOT / "web" / "index.html").stat().st_mtime_ns // 10**6})
            self.reply({"error": "not found"}, 404)

        def do_POST(self):
            if not self.allowed() or "application/json" not in self.headers.get("Content-Type", ""):
                return self.reply({"error": "forbidden"}, 403)
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 1_000_000:
                    return self.reply({"error": "too large"}, 413)
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("expected an object")
                if self.path == "/api/config":
                    return self.reply({"config": engine.update(body)})
                if self.path == "/api/identify":
                    engine.set_identify(body.get("header"), body.get("part"))
                    return self.reply({"ok": True})
                if self.path == "/api/tap":
                    return self.reply(engine.tap(body.get("action", "red")))
                if self.path == "/api/ram":
                    ok = admin_setup(RAM_SCRIPT, bool(body.get("remove")))
                    return self.reply({"ok": ok, "error": "" if ok else "Windows permission was declined"})
                if self.path == "/api/alert_test":
                    engine.test_alert()
                    return self.reply({"ok": True})
                if self.path == "/api/focus":
                    engine.set_focus(float(body["minutes"]) if body.get("minutes") else None)
                    return self.reply({"ok": True})
                if self.path == "/api/windows_lighting":
                    os.startfile("ms-settings:personalization-lighting")
                    return self.reply({"ok": True})
                if self.path == "/api/cputemp":
                    ok = admin_setup(CPU_SCRIPT, bool(body.get("remove")))
                    return self.reply({"ok": ok, "error": "" if ok else "Windows permission was declined"})
                if self.path == "/api/autostart":
                    set_autostart(bool(body.get("on")))
                    return self.reply({"on": STARTUP.exists()})
                if self.path == "/api/quit":
                    self.reply({"ok": True})
                    return shutdown()
                self.reply({"error": "not found"}, 404)
            except (ValueError, TypeError, OSError, subprocess.SubprocessError) as e:
                self.reply({"error": str(e)}, 400)

    return Handler


def serve(port, data):
    from rgbcenter.cputemp import CpuTemp
    from rgbcenter.engine import Engine
    from rgbcenter.keyboard import Keyboard
    from rgbcenter.mouse import Mouse
    from rgbcenter.msi import MsiBoard
    from rgbcenter.ram import Ram
    from rgbcenter.screen import Screen
    from rgbcenter.watch import Watch
    from rgbcenter.zotac import ZotacGpu
    data.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[RotatingFileHandler(data / "rgbcenter.log", maxBytes=300_000, backupCount=1)])
    engine = Engine(data / "config.json", MsiBoard(), ZotacGpu(), Ram(), cpu=CpuTemp(), screen=Screen(), keyboard=Keyboard(),
                    mouse=Mouse(), watch=Watch(ROOT.parent / "GameCenter" / "library.json"))

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = False         # a second engine must fail, not share the port

    holder = {}
    srv = Server(("127.0.0.1", port),
                 make_handler(engine, port, lambda: threading.Thread(target=holder["s"].shutdown).start()))
    holder["s"] = srv
    engine.start()
    logging.info("engine running on port %s", port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        engine.stop()
        logging.info("engine stopped")


def running(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2) as r:
            return json.load(r).get("app") == "rgbcenter"
    except (OSError, ValueError):
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--background", action="store_true")
    ap.add_argument("--port", type=int, default=8145)
    ap.add_argument("--data", type=Path, default=ROOT / "data")
    a = ap.parse_args()
    if a.background:
        return serve(a.port, a.data)
    if not running(a.port):
        subprocess.Popen([pythonw(), str(ROOT / "app.py"), "--background", "--port", str(a.port), "--data", str(a.data)],
                         cwd=ROOT, creationflags=0x00000008 | 0x00000200, close_fds=True)
        for _ in range(60):
            if running(a.port):
                break
            time.sleep(0.25)
        else:
            ctypes.windll.user32.MessageBoxW(None, f"The light engine did not start.\nSee {a.data}\\rgbcenter.log",
                                             "RGB Center", 0x10)
            return 1
    # Own taskbar entry instead of sharing Python's.
    from rgbcenter import taskbar
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(taskbar.APP_ID)
    import webview
    win = webview.create_window("RGB Center", f"http://127.0.0.1:{a.port}/", width=1240, height=860, min_size=(860, 620),
                          background_color="#0d0f14")

    def brand():
        try:
            taskbar.brand_window(win.native.Handle.ToInt64(), f'"{pythonw()}" "{ROOT / "app.py"}"', f"{ICON},0", "RGB Center")
        except (OSError, AttributeError) as e:      # only affects pinning
            print("taskbar:", e, file=sys.stderr or open(os.devnull, "w"))
    win.events.shown += brand
    webview.start(icon=str(ICON))


if __name__ == "__main__":
    sys.exit(main())
