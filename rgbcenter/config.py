"""Config file: defaults, validation, atomic save."""
from __future__ import annotations

import copy
import json
import os
import re
import uuid
from pathlib import Path

from .effects import EFFECTS
from .msi import HEADERS
from .zotac import MODES as GPU_MODES

SCENE = {"effect": "rainbow", "colors": ["#7c3aed", "#06b6d4"], "speed": 40, "reverse": False, "flow": "all", "size": 30, "source": "gpu",
         "spread": True, "display": 0, "rainbow": False}
KINDS = ("fan", "strimer", "strip")
DEFAULT = {
    "on": True, "still": False, "brightness": 80, "setup_done": False, "scene": SCENE,
    "headers": {h: [{"id": h.lower(), "name": h, "kind": "strip", "leds": 120 if h != "JRGB1" else 1,
                     "units": 1, "reverse": False, "scene": None}] for h in HEADERS},
    "ram": {"name": "RAM", "scene": None},
    "keyboard": {"name": "Keyboard", "on": True, "boost": 60, "scene": None},
    "mouse": {"name": "Mouse", "on": True, "scene": None},
    "gpu": {"name": "Graphics card", "mode": "follow", "color": "#7c3aed", "speed": 50, "pace": 0, "sync": {}},
    "alert": {"on": True, "cpu": 95, "gpu": 84},     # limits: CPU 105, this card 88
    "saved": [],
    "games": {"on": True, "any": None, "list": []},
    "idle": {"on": False, "minutes": 10, "mode": "dim", "card": False},
    "focus": {"minutes": 25, "color": "#00c8ff", "done": "#00ff66"},
}


def _int(v, lo, hi, d):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return d


def _color(v, d="#ffffff"):
    return v.lower() if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v) else d


def _name(v, d):
    return (v.strip()[:40] or d) if isinstance(v, str) else d


def clean_scene(s):
    if not isinstance(s, dict):
        return None
    cols = s.get("colors")
    cols = [_color(c) for c in cols][:6] if isinstance(cols, list) and cols else list(SCENE["colors"])
    return {"effect": s.get("effect") if s.get("effect") in EFFECTS else "rainbow", "colors": cols,
            "speed": _int(s.get("speed"), 0, 100, 40), "reverse": bool(s.get("reverse")),
            "flow": "each" if s.get("flow") == "each" else "all",
            "size": _int(s.get("size"), 6, 240, 30),
            "source": "cpu" if s.get("source") == "cpu" else "gpu",
            "spread": bool(s.get("spread", True)), "display": _int(s.get("display"), 0, 7, 0),
            "rainbow": bool(s.get("rainbow"))}


def clean_sync(raw):
    """Measured rhythm of the card's own colour cycle, per card speed."""
    out = {}
    for k, v in raw.items() if isinstance(raw, dict) else ():
        try:
            sp, period, offset = int(k), float(v["period"]), float(v["offset"])
        except (TypeError, ValueError, KeyError):
            continue
        if 0 <= sp <= 100 and 0.5 <= period <= 600 and 0 <= offset <= 600:
            out[str(sp)] = {"period": period, "offset": offset, "reverse": bool(v.get("reverse"))}
    return out


def clean(raw):
    """Return a complete, in-range config whatever was passed in."""
    c = copy.deepcopy(DEFAULT)
    if not isinstance(raw, dict):
        return c
    c["on"] = bool(raw.get("on", True))
    c["still"] = bool(raw.get("still"))
    c["brightness"] = _int(raw.get("brightness"), 0, 100, 80)
    c["setup_done"] = bool(raw.get("setup_done"))
    c["scene"] = clean_scene(raw.get("scene")) or copy.deepcopy(SCENE)
    heads = raw.get("headers") if isinstance(raw.get("headers"), dict) else {}
    seen = set()
    for h in HEADERS:
        if not isinstance(heads.get(h), list):
            continue
        parts, room = [], HEADERS[h][4]
        for p in heads[h]:
            if not isinstance(p, dict) or room <= 0:
                continue
            pid = p.get("id") if isinstance(p.get("id"), str) and p["id"] not in seen else uuid.uuid4().hex[:8]
            seen.add(pid)
            leds = _int(p.get("leds"), 1, room, min(room, 20))
            room -= leds
            parts.append({"id": pid, "name": _name(p.get("name"), h),
                          "kind": p.get("kind") if p.get("kind") in KINDS else "strip", "leds": leds,
                          "units": _int(p.get("units"), 1, leds, 1), "reverse": bool(p.get("reverse")),
                          "scene": clean_scene(p.get("scene"))})
        c["headers"][h] = parts
    ram = raw.get("ram") if isinstance(raw.get("ram"), dict) else {}
    c["ram"] = {"name": _name(ram.get("name"), "RAM"), "scene": clean_scene(ram.get("scene"))}
    kb = raw.get("keyboard") if isinstance(raw.get("keyboard"), dict) else {}
    c["keyboard"] = {"name": _name(kb.get("name"), "Keyboard"), "on": bool(kb.get("on", True)),
                     "boost": _int(kb.get("boost"), 0, 100, 60), "scene": clean_scene(kb.get("scene"))}
    mo = raw.get("mouse") if isinstance(raw.get("mouse"), dict) else {}
    c["mouse"] = {"name": _name(mo.get("name"), "Mouse"), "on": bool(mo.get("on", True)), "scene": clean_scene(mo.get("scene"))}
    gpu = raw.get("gpu") if isinstance(raw.get("gpu"), dict) else {}
    c["gpu"] = {"name": _name(gpu.get("name"), "Graphics card"),
                "mode": gpu.get("mode") if gpu.get("mode") in GPU_MODES or gpu.get("mode") == "off" else "follow",
                "color": _color(gpu.get("color"), "#7c3aed"), "speed": _int(gpu.get("speed"), 0, 100, 50),
                "pace": _int(gpu.get("pace"), -50, 50, 0), "sync": clean_sync(gpu.get("sync"))}
    al = raw.get("alert") if isinstance(raw.get("alert"), dict) else {}
    c["alert"] = {"on": bool(al.get("on", True)), "cpu": _int(al.get("cpu"), 70, 105, 95),
                  "gpu": _int(al.get("gpu"), 60, 88, 84)}
    saved = raw.get("saved") if isinstance(raw.get("saved"), list) else []
    c["saved"] = [{"name": _name(s.get("name"), "Scene"), "scene": clean_scene(s.get("scene"))}
                  for s in saved[:40] if isinstance(s, dict) and clean_scene(s.get("scene"))]
    ga = raw.get("games") if isinstance(raw.get("games"), dict) else {}
    # A place must be a program or a folder of its own, never a whole drive. No scene: leave the lights alone.
    c["games"] = {"on": bool(ga.get("on", True)), "any": clean_scene(ga.get("any")),
                  "list": [{"name": _name(g.get("name"), "Game"), "path": g["path"][:300], "scene": clean_scene(g.get("scene"))}
                           for g in (ga["list"][:200] if isinstance(ga.get("list"), list) else [])
                           if isinstance(g, dict) and isinstance(g.get("path"), str) and g["path"].rstrip("\\").count("\\") > 1]}
    i = raw.get("idle") if isinstance(raw.get("idle"), dict) else {}
    c["idle"] = {"on": bool(i.get("on")), "minutes": _int(i.get("minutes"), 1, 120, 10),
                 "mode": "off" if i.get("mode") == "off" else "dim", "card": bool(i.get("card"))}
    f = raw.get("focus") if isinstance(raw.get("focus"), dict) else {}
    c["focus"] = {"minutes": _int(f.get("minutes"), 1, 180, 25), "color": _color(f.get("color"), "#00c8ff"),
                  "done": _color(f.get("done"), "#00ff66")}
    return c


def with_look(c, scene):
    """The same settings with one look on every part."""
    return {**c, "scene": scene, **{k: {**c[k], "scene": None} for k in ("ram", "keyboard", "mouse")},
            "headers": {h: [{**p, "scene": None} for p in ps] for h, ps in c["headers"].items()}}


def stilled(c):
    """What to show: with effects stopped, every look becomes one steady colour."""
    if not c["still"]:
        return c

    def hold(s):
        if s is None or s["effect"] == "static":
            return s
        col = next((x for x in s["colors"] if x != "#000000"), "#ffffff")
        return {**s, "effect": "static", "colors": [col]}
    gpu = c["gpu"] if c["gpu"]["mode"] in ("follow", "off") else {**c["gpu"], "mode": "static"}
    return {**c, "scene": hold(c["scene"]), "ram": {**c["ram"], "scene": hold(c["ram"]["scene"])}, "gpu": gpu,
            **{k: {**c[k], "scene": hold(c[k]["scene"])} for k in ("keyboard", "mouse")},
            "headers": {h: [{**p, "scene": hold(p["scene"])} for p in ps] for h, ps in c["headers"].items()}}


def load(path: Path):
    try:
        return clean(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return clean(None)
    except (OSError, ValueError):
        # Keep the unreadable file for inspection instead of overwriting it.
        try:
            os.replace(path, path.with_suffix(".broken.json"))
        except OSError:
            pass
        return clean(None)


def save(path: Path, cfg):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    os.replace(tmp, path)
