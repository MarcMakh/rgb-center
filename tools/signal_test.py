"""Loops four ways of driving the ARGB headers, one colour each, 8 s apiece.

RED     per-LED data, 240 LEDs (how the app works)
GREEN   per-LED data, 40 LEDs
BLUE    the board's own solid effect, 40 LEDs
YELLOW  the board's own solid effect, 240 LEDs
Stop the light engine first. Ends by itself after 10 minutes.
"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from rgbcenter.msi import MsiBoard
H = ("JARGB1", "JARGB2", "JARGB3", "JAF"); V = 100
PH = [("RED", (V, 0, 0), "direct", 240), ("GREEN", (0, V, 0), "direct", 40),
      ("BLUE", (0, 0, V), "board", 40), ("YELLOW", (V, V, 0), "board", 240)]
b = MsiBoard(); b.open(); end = time.time() + 600
print("running", flush=True)
while time.time() < end:
    for name, col, how, n in PH:
        for h in H:
            b.send_leds(h, [(0, 0, 0)] * 240)
            b.set_direct(h, n) if how == "direct" else b.set_effect(h, "static", [col], brightness=5, leds=n)
        b.flush()
        for _ in range(4):
            if how == "direct":
                for h in H: b.send_leds(h, [col] * n)
            time.sleep(2)
b.close()
