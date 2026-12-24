"""Test helper: set_test.py off | white [brightness] | restore   (talks to the running app)"""
import json, sys, time, urllib.request
from pathlib import Path
B = "http://127.0.0.1:8145/api/"
def get(p): return json.load(urllib.request.urlopen(B + p, timeout=5))
def post(p, b): return json.load(urllib.request.urlopen(urllib.request.Request(B + p, json.dumps(b).encode(), {"Content-Type": "application/json"}), timeout=5))
c, what = get("state")["config"], sys.argv[1]
if what == "restore": c = json.loads((Path(__file__).parent.parent / "data" / "config_before_power_test.json").read_text())
elif what == "off": c["on"] = False
else:
    c["on"], c["brightness"] = True, int(sys.argv[2]) if len(sys.argv) > 2 else 10
    c["scene"] = {**c["scene"], "effect": "static", "colors": ["#ffffff"]}
post("config", c); time.sleep(.6); l = get("live")
print({k: v[:12] for k, v in l["frames"].items()}, l["status"]["msi"])
