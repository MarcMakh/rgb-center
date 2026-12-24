"""How long does the graphics card take to show a change? Ask the eye.

Everything goes dark, then the card is told a colour and the motherboard lights
follow later: RED at once, GREEN 0.25 s, BLUE 0.5 s, YELLOW 1 s after the card.
The colour where both light up together is the card's own delay.
Stop the light engine first. Ends by itself after a minute.
"""
import sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from rgbcenter.msi import MsiBoard
from rgbcenter.zotac import ZotacGpu
H, V = ("JARGB1", "JARGB2", "JARGB3", "JAF"), 90
STEPS = [((V, 0, 0), 0), ((0, V, 0), .25), ((0, 0, V), .5), ((V, V, 0), 1.0)]
b, g = MsiBoard(), ZotacGpu(); b.open(); g.open()
for h in H: b.set_direct(h, 240)
b.flush()
def case(c):
    for h in H: b.send_leds(h, [c] * 240)
def card(c): g.set_look("static", c1=tuple(255 if x else 0 for x in c), brightness=100 if any(c) else 0)
end = time.time() + float(sys.argv[1] if len(sys.argv) > 1 else 60)
print("running", flush=True)
while time.time() < end:
    for col, wait in STEPS:
        card((0, 0, 0)); case((0, 0, 0)); time.sleep(1.6)
        t = threading.Thread(target=card, args=(col,)); t0 = time.perf_counter(); t.start()
        time.sleep(max(0, t0 + wait - time.perf_counter())); case(col); t.join(); time.sleep(1.6)
b.close()
