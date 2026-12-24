"""Light every header in its own colour, and time the per-LED reports."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from rgbcenter.msi import HEADERS, MsiBoard
COL = {"JARGB1": (255, 0, 0), "JARGB2": (0, 255, 0), "JARGB3": (0, 0, 255), "JAF": (255, 255, 0), "JRGB1": (255, 0, 255)}
b = MsiBoard(); b.open()
print(b.name, "| master switch reply", b.master_reply[:10].hex(" "))
for h in HEADERS: b.set_direct(h, HEADERS[h][4])
b.flush()
for h in HEADERS:
    t = []
    for _ in range(5):
        s = time.perf_counter(); b.send_leds(h, [COL[h]] * HEADERS[h][4]); t.append((time.perf_counter() - s) * 1000)
    print(f"{h:7s} {COL[h]} ms per report:", [round(x, 1) for x in t])
r = b.read_config()
for h, v in HEADERS.items():
    print(h, r[v[0] * 16 + 1: v[0] * 16 + 17].hex(" "))
b.close()
