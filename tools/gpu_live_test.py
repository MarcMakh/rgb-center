"""Does the graphics card show a colour that was sent without the save command?

RED is written and saved. GREEN is only written. If the card turns green with
the other lights, it could be animated live without wearing its memory.
Stop the light engine first. Ends by itself.
"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from rgbcenter.msi import MsiBoard
from rgbcenter.zotac import ALL_ZONES, MODES, ZotacGpu
H, V = ("JARGB1", "JARGB2", "JARGB3", "JAF"), 90
b, g = MsiBoard(), ZotacGpu(); b.open(); g.open()
for h in H: b.set_direct(h, 240)
b.flush()
def case(c):
    for h in H: b.send_leds(h, [c] * 240)
end = time.time() + float(sys.argv[1] if len(sys.argv) > 1 else 60)
print("running", flush=True)
g.set_look("static", c1=(255, 0, 0))                     # the only save: once, at the start
while time.time() < end:
    for col, lit in (((255, 0, 0), (V, 0, 0)), ((0, 255, 0), (0, V, 0))):
        for profile in (0, 1):
            g._xfer(g._write, 0x20, bytes((profile, ALL_ZONES, MODES["static"], *col, 0, 0, 0, 100, 50, 1, 0, 1, 1, 1)))
            time.sleep(0.011)
        case(lit); time.sleep(3)
g._stored = {}; b.close()
