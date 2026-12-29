import json, sys, time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
from rgbcenter import config, effects, engine, msi, zotac


class FakeHid:
    def __init__(self): self.sent, self.cmds, self.cfg = [], [], bytes([0x50]) + bytes(289)
    def send_feature_report(self, d):
        self.sent.append(d)
        if d[0] == 0x50: self.cfg = d
        return len(d)
    def write(self, d): self.cmds.append(d); return len(d)
    def read(self, n, t): return [1, 0x5A, 0, 0, 0, 0, 1]
    def get_feature_report(self, r, n): return list(self.cfg)
    def close(self): pass


class Board(msi.MsiBoard):
    def open(self):
        self.dev = getattr(self, "fake", None) or FakeHid(); self.fake = self.dev
        self.setup = bytearray(self.dev.cfg); self.ready_ports.clear()


class Gpu:
    connected, version = False, ""
    def __init__(self): self.calls = []
    def open(self): self.connected = True
    def set_look(self, **k): self.calls.append(k)


class NoRam:
    connected = False
    def open(self): raise OSError("off")
    def close(self): pass
    def leds(self): return []


class Temp:
    def read(self): return 50


def make(tmp_path):
    return engine.Engine(tmp_path / "config.json", Board(), Gpu(), NoRam(), Temp())


def test_led_packet_layout():
    b = Board(); b.open(); b.set_direct("JARGB2", 60); b.flush()
    cfg = b.fake.sent[-1]
    assert len(cfg) == 290 and cfg[0] == 0x50 and cfg[-1] == 0
    assert cfg[17] == 9 and cfg[16 + 15] == 0x15 and cfg[32] == 60
    b.send_leds("JARGB2", [(1, 2, 3)] * 60)
    p = b.fake.sent[-1]
    assert len(p) == 727 and p[:10] == bytes([0x51, 9, 4, 1, 0, 0, 60, 1, 2, 3])


def test_board_wide_sync_is_switched_off():
    b = Board(); b.fake = FakeHid(); cfg = bytearray(290); cfg[0] = 0x50; cfg[273], cfg[287] = 1, 0x95
    b.fake.cfg = bytes(cfg); b.open(); b.set_effect("JAF", "static", [(9, 8, 7)]); b.flush()
    assert b.fake.sent[-1][273] == 0 and b.fake.sent[-1][287] == 0x15


def test_never_saves_to_flash_by_default():
    b = Board(); b.open()
    for h in msi.HEADERS: b.set_effect(h, "wave", rainbow=True)
    b.flush()
    assert all(d[-1] == 0 for d in b.fake.sent if d[0] == 0x50)


def test_effect_touches_only_its_own_row():
    b = Board(); b.open(); b.set_effect("JAF", "static", [(9, 8, 7)], leds=30); b.flush()
    c = b.fake.sent[-1]
    assert c[48 + 1:48 + 5] == bytes([2, 9, 8, 7]) and c[64] == 30
    assert not any(c[1:49]) and not any(c[65:])


@pytest.mark.parametrize("name", effects.EFFECTS)
def test_effects_in_range(name):
    for t in (0, .5, 13.7, 9999):
        r = effects.render(name, np.linspace(0, 1, 240), np.arange(240.), t, [(1, 0, 0), (0, 0, 1)], .5, {"temp": 60})
        assert r.shape == (240, 3) and r.dtype == np.uint8 and r.max() <= 128


def test_effects_single_led_no_temp():
    for n in effects.EFFECTS:
        assert effects.render(n, np.array([0.]), np.array([0.]), 1, [(1, 1, 1)]).shape == (1, 3)


@pytest.mark.parametrize("raw", [None, [], "x", {"headers": 5}, {"headers": {"JARGB1": [None, {"leds": 9999, "units": -4}]}},
                                 {"scene": {"effect": "nope", "colors": ["red", 5], "speed": "x"}, "saved": [1, {}]}])
def test_config_survives_junk(raw):
    c = config.clean(raw)
    assert config.clean(json.loads(json.dumps(c))) == c
    assert all(sum(p["leds"] for p in ps) <= msi.HEADERS[h][4] for h, ps in c["headers"].items())


def test_broken_file_is_kept(tmp_path):
    p = tmp_path / "config.json"; p.write_text("{oops")
    assert config.load(p)["on"] and (tmp_path / "config.broken.json").read_text() == "{oops"


def test_coords():
    u = engine.coords(40, 2, False, "each", 0, 30)
    assert u[0] == 0 == u[20] and u.max() < 1
    assert np.allclose(engine.coords(40, 2, True, "each", 0, 30)[:20], u[:20][::-1])
    a, b = engine.coords(10, 1, False, "all", 0, 30), engine.coords(10, 1, False, "all", 10, 30)
    assert np.isclose(b[0] - a[-1], 1 / 30)      # flows on from one part to the next


@pytest.mark.parametrize("flow", ["all", "each"])
@pytest.mark.parametrize("leds,units", [(240, 1), (130, 9), (16, 1)])
@pytest.mark.parametrize("effect", ["gradient", "rainbow", "comet", "comet_rainbow", "meteors", "scanner", "plasma"])
def test_pattern_visible_on_one_fan(tmp_path, flow, leds, units, effect):
    """16 real LEDs must show a pattern even when Setup has the wrong count."""
    e = make(tmp_path); c = config.clean({"scene": {"effect": effect, "colors": ["#00e5a8", "#a020f0"], "flow": flow}, "brightness": 100})
    seen = []
    for t in np.arange(0, 10, .25):
        e._phase["main"] = t
        f = e._part(c, "x", None, leds, units, False, 0)[:16].astype(int)
        seen.append((f.max(0) - f.min(0)).max())
    assert np.mean(seen) > 60


def test_off_is_black_and_identify(tmp_path):
    e = make(tmp_path); c = config.clean({"on": False})
    assert not any(f.any() for f in e._header_frames(c).values())
    c = config.clean({"headers": {"JARGB1": [{"id": "a", "leds": 12}]}}); e.set_identify("JARGB1")
    f = e._header_frames(c)
    assert tuple(f["JARGB1"][11]) == (255, 0, 0) and not f["JARGB1"][12:].any() and not f["JAF"].any()


def test_engine_end_to_end(tmp_path):
    e = make(tmp_path); e.start(); time.sleep(.3)
    assert len(e.gpu.calls) == 1                 # brings the card in line once
    c = json.loads(json.dumps(e.cfg)); c["scene"] = {"effect": "static", "colors": ["#111111"]}
    e.update(c); time.sleep(.25)
    assert len(e.gpu.calls) == 2                 # a new effect reaches the card at once
    e.gpu.calls.clear(); time.sleep(.4)
    for i in range(10):
        c = json.loads(json.dumps(e.cfg)); c["scene"] = {"effect": "static", "colors": [f"#0{i}0000"]}; e.update(c); time.sleep(.02)
    time.sleep(1.4)
    assert len(e.gpu.calls) == 2                 # ten slider moves -> the first at once, then the last
    assert e.gpu.calls[-1]["c1"] == (9, 0, 0)
    assert json.loads((tmp_path / "config.json").read_text())["scene"]["colors"] == ["#090000"]
    e.msi.fake.cfg = bytes([0x50]) + bytes(289)  # board reset, as after sleep
    time.sleep(5.2)
    assert e.msi.fake.cfg[1] == 9
    e.stop()
    assert e.msi.fake.cfg[1] == msi.MODES["static"] and e.msi.fake.cfg[-1] == 0


class FakeCard(zotac.ZotacGpu):
    """Stores looks per (profile, zone) on commit, like the real chip."""
    def __init__(self, drop=0, blocks=True):
        self.blocks = blocks
        super().__init__(); self.gpu, self._write, self._read = 1, "w", "r"
        self.regs, self.saved, self.log, self.drop = {}, {}, [], drop
    def _xfer(self, f, reg, data):
        key = (self.regs.get(0x20), self.regs.get(0x21))
        if f == "r":
            return bytes([self.saved.get(key, {}).get(reg, 0)])
        if len(data) > 1 and not self.blocks:
            return data
        for i, v in enumerate(data):
            self.log.append((reg + i, v)); self.regs[reg + i] = v
        if reg == 0x17:
            if self.drop: self.drop -= 1
            else: self.saved[key] = dict(self.regs)
        return data


LOOK = {"mode": "glide", "c1": (0, 255, 255), "c2": (0, 0, 0), "brightness": 100, "speed": 20}


def test_gpu_matches_firestorm_capture():
    g = FakeCard()
    assert g.set_look(**LOOK)
    # Active-profile block from capture 001, bar 0x2C (FireStorm's colour-swatch number).
    cap = {0x20: 1, 0x21: 3, 0x22: 8, 0x23: 0, 0x24: 255, 0x25: 255, 0x26: 0, 0x27: 0, 0x28: 0, 0x29: 0x64, 0x2A: 0x14,
           0x2B: 1, 0x2C: 0, 0x2D: 1, 0x2E: 1, 0x2F: 1}
    assert (0x16, 1) in g.log and set(g.saved) == {(0, 3), (1, 3)}
    assert all(g.saved[1, 3][k] == v for k, v in cap.items())
    n = len(g.log)
    assert not g.set_look(**LOOK) and len(g.log) == n
    g._stored = {}                               # app restarted: card already matches, so no commit
    g.set_look(**LOOK)
    assert 0x17 not in [r for r, _ in g.log[n:]]


def test_gpu_falls_back_to_single_writes():
    g = FakeCard(blocks=False)
    assert g.set_look(**LOOK) and set(g.saved) >= {(0, 3), (1, 3)}
    assert g.saved[1, 3][0x22] == 8 and g.saved[0, 3][0x22] == 8


def test_gpu_retries_then_reports():
    g = FakeCard(drop=1)
    assert g.set_look(**LOOK) and set(g.saved) == {(0, 3), (1, 3)}
    with pytest.raises(OSError):
        FakeCard(drop=99).set_look(**LOOK)


def test_http_blocks_other_sites(tmp_path):
    import threading, urllib.error, urllib.request
    from http.server import ThreadingHTTPServer
    import app
    e = make(tmp_path); srv = ThreadingHTTPServer(("127.0.0.1", 0), object)
    port = srv.server_address[1]; srv.RequestHandlerClass = app.make_handler(e, port, lambda: None)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    def go(headers, data=None, path="/api/state"):
        try:
            return urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", data, headers), timeout=3).status
        except urllib.error.HTTPError as x:
            return x.code
    J = {"Content-Type": "application/json"}
    assert go({}) == 200 and go({"Host": "evil.example"}) == 403
    assert go({**J, "Origin": "https://evil.example"}, b"{}", "/api/config") == 403
    assert go({"Content-Type": "text/plain"}, b"{}", "/api/config") == 403
    assert go({**J, "Origin": f"http://127.0.0.1:{port}"}, b"{}", "/api/config") == 200
    assert go(J, b"[]", "/api/config") == 400
    srv.shutdown(); srv.server_close()


def test_shortcut_gets_the_app_id(tmp_path):
    import subprocess

    from rgbcenter import taskbar
    lnk = tmp_path / "x.lnk"
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');$s.TargetPath='C:\\Windows\\notepad.exe';$s.Save()"], check=True)
    taskbar.brand_shortcut(lnk)
    assert taskbar.APP_ID.encode("utf-16-le") in lnk.read_bytes()
    with pytest.raises(OSError):
        taskbar.brand_shortcut(tmp_path / "missing.lnk")


def frames(name, cols, seconds=60, u=.1, fps=40, **ctx):
    c = [tuple(int(x[i:i + 2], 16) / 255 for i in (1, 3, 5)) for x in cols]
    return np.array([effects.render(name, np.array([u]), np.array([3.]), t, c, 1.0, ctx)[0].astype(int)
                     for t in np.arange(0, seconds, 1 / fps)])


@pytest.mark.parametrize("name", ["gradient", "cycle", "rainbow"])
def test_no_dip_when_colours_change(name):
    light = frames(name, ["#ff0000", "#0000ff"]).sum(1)
    assert light.min() > 0.97 * light.max()


def test_comet_changes_colour_only_as_the_head_passes():
    f = frames("comet", ["#ff0000", "#0000ff"], fps=200)
    lit = f.max(1) > 20
    same_tail = lit[1:] & lit[:-1]
    assert not (same_tail & (f[1:].argmax(1) != f[:-1].argmax(1))).any()
    assert {0, 2} == set(f[lit].argmax(1))


def test_rainbow_comet_has_a_bright_head_and_a_rainbow_tail():
    u = np.arange(90) / 90
    f = effects.render("comet_rainbow", u, np.arange(90), 1.0, [], 1).astype(int); light = f.sum(1)
    head = light.argmax(); tail = np.roll(f, -head - 1, 0)[::-1]            # from the head backwards
    lit = tail[tail.sum(1) > 20]
    assert {0, 1, 2} == set(lit.argmax(1)) and len(lit) > 55                # every colour shows before it fades
    assert (np.diff(tail.sum(1)) <= 4).all() and tail[-5:].sum() == 0       # only ever fades, then a dark gap


NEW = ["wipe", "meteors", "collide", "scanner", "spin", "aurora", "ocean", "lava", "ripple", "plasma", "load", "daytime",
       "rain", "helix", "snake", "fireworks"]


def fans(tmp_path, effect, t, flow="each", leds=64, units=4, load=None, fan=True, **scene):
    e = make(tmp_path); e._phase["main"] = t; e.ctx["load_gpu"] = load
    c = config.clean({"brightness": 100, "scene": {"effect": effect, "colors": ["#0066ff", "#ff0040"], "flow": flow, **scene}})
    return e._part(c, "x", None, leds, units, False, 0, fan).astype(int)


def test_every_effect_is_known_to_every_device():
    assert set(engine.GPU_MAP) == set(engine.MSI_MAP) == set(effects.EFFECTS) and set(NEW) < set(effects.EFFECTS)
    assert set(engine.GPU_MAP.values()) <= set(zotac.MODES) and set(engine.MSI_MAP.values()) <= set(msi.MODES)
    assert set(effects.RAINBOW_OK) < set(effects.EFFECTS)


@pytest.mark.parametrize("flow", ["all", "each"])
@pytest.mark.parametrize("name", [n for n in NEW if n not in ("load", "daytime")])
def test_new_patterns_move_without_flashing(tmp_path, name, flow):
    f = np.array([fans(tmp_path, name, 30 + k * .022, flow, 270, 3, size=90) for k in range(500)])      # 12 s at half speed
    assert (f.max(0) - f.min(0)).max(1).mean() > 60                         # every LED takes part
    light = f.sum((1, 2)) / f[0].size / 255
    assert light.max() > .04 and np.abs(np.diff(light)).max() < .03         # the case never jumps in brightness


@pytest.mark.parametrize("name", ["aurora", "ocean", "lava", "plasma", "ripple", "helix"])
def test_smooth_patterns_join_up_around_a_fan(tmp_path, name):
    for t in np.arange(5, 25, 1.7):
        ring = fans(tmp_path, name, t, leds=60, units=1, size=60)
        steps = np.abs(np.diff(np.vstack([ring, ring[:1]]), axis=0)).max(1)
        assert steps[-1] <= steps[:-1].max() + 8


def test_neighbouring_fans_spin_opposite_ways(tmp_path):
    def head(t, unit):
        ring = fans(tmp_path, "spin", t, colors=["#ff0000", "#0000ff"])[unit * 16:unit * 16 + 16]
        return ring[:, 0].argmax()                                          # where the red arm starts
    way = [((head(1.15, u) - head(1.0, u) + 8) % 16) - 8 for u in range(4)]
    assert way[0] > 0 > way[1] and way[2] > 0 > way[3]


def test_load_meter_fills_each_fan(tmp_path):
    lit = lambda v, **k: (fans(tmp_path, "load", 0, load=v, **k).max(1) > 100).reshape(4, 16).sum(1).tolist()
    assert lit(0) == [0] * 4 and lit(50) == [8] * 4 and lit(100) == [16] * 4
    assert lit(50, reverse=True) == [8] * 4 and fans(tmp_path, "load", 0, load=50, reverse=True)[0].max() > 100
    quiet, flat_out = (fans(tmp_path, "load", 0, load=v, leds=1, units=1)[0] for v in (0, 100))
    assert quiet.argmax() == 1 and flat_out.argmax() == 0                   # a single light shows it by colour
    c = engine.CpuLoad(); c.read(); time.sleep(.1); assert 0 <= c.read() <= 100


def test_time_of_day(tmp_path, monkeypatch):
    at = lambda h: effects.render("daytime", np.zeros(1), np.zeros(1), 0, [], 1, {"hour": h})[0].astype(int)
    assert at(13).min() > 170 and at(7)[0] > 2 * at(7)[2] and at(19.5)[1] < 60 and at(2).sum() < 60
    day = np.array([at(h) for h in np.arange(0, 24.01, .05)])
    assert np.abs(np.diff(day, axis=0)).max() < 12 and (day[0] == day[-1]).all()
    e = make(tmp_path); e.cfg = config.clean({"scene": {"effect": "daytime"}}); looks = []
    for h in np.arange(0, 24, .1):
        monkeypatch.setattr(engine, "hour_now", lambda h=h: h)
        e._gpu_due = 0; e._track_day(1.0)
        if e._gpu_due:
            looks.append(e.gpu_settings(e.live)["c1"])
    assert len(looks) == 6 == len(set(looks))                               # the card is written six times a day


def test_rainbow_switch(tmp_path):
    hues = lambda **k: {tuple(np.round(p / p.max(), 1)) for p in fans(tmp_path, "twinkle", 3, leds=240, units=1, **k) if p.max() > 60}
    assert len(hues()) <= 2 < 8 < len(hues(rainbow=True))
    e = make(tmp_path); g = lambda fx: e.gpu_settings(config.clean({"scene": {"effect": fx, "rainbow": True}}))["mode"]
    assert g("twinkle") == "prism" and g("aurora") == "glide" and g("static") == "static"


class Keys:
    name, warmup = "Test Keyboard", 1
    def __init__(self): self.connected, self.sent, self.beats, self.closed, self.fail = False, [], 0, 0, False
    def open(self): self.connected = True
    def beat(self): self.beats += 1
    def close(self): self.closed += self.connected; self.connected = False
    def send(self, f):
        if self.fail: self.fail = False; raise OSError("gone")
        self.sent.append(f)


def board(tmp_path, effect, t=1.0, **scene):
    e = make(tmp_path); e._phase["main"] = t; e.ctx["load_gpu"] = 50
    c = config.clean({"brightness": 100, "scene": {"effect": effect, "colors": ["#0066ff", "#ff0040"], **scene}})
    return e, e._keys(c).reshape(6, 22, 3).astype(int)


def test_patterns_cross_the_keyboard(tmp_path):
    for n in effects.EFFECTS:
        assert board(tmp_path, n)[1].shape == (6, 22, 3)
    lit = (board(tmp_path, "load")[1].max(2) > 100).sum(1)
    assert lit.tolist() == [11] * 6                                         # half busy: the left half of every row
    r, back = board(tmp_path, "rainbow", size=100)[1], board(tmp_path, "rainbow", size=100, reverse=True)[1]
    assert np.abs(r[0] - back[0][::-1]).max() <= 1 and len({tuple(x) for x in r[0]}) == 22
    e, _ = board(tmp_path, "screen")
    e._shown = np.zeros((24, 3)); e._shown[:12, 0] = 1; e._shown[12:, 2] = 1    # red on the left of the screen, blue on the right
    k = e._keys(config.clean({"brightness": 100, "scene": {"effect": "screen", "reverse": True}})).reshape(6, 22, 3)
    assert (k[:, :10, 0] > 250).all() and (k[:, 12:, 2] > 250).all() and not k[:, :10, 2].any()


def test_ripple_makes_rings_on_the_keyboard(tmp_path):
    rows_differ = [np.abs(np.diff(board(tmp_path, "ripple", t, colors=["#ffffff"])[1][:, :, 0], axis=0)).max() for t in np.arange(0, 8, .5)]
    assert np.mean(rows_differ) > 25


def test_key_brightness_lifts_only_the_dimmer_keys():
    f = np.array([[0, 0, 0], [40, 10, 0], [128, 64, 0], [255, 0, 0]], np.uint8)
    up = engine.lift(f, 100, 60).astype(int)
    assert (engine.lift(f, 100, 0) == f).all() and not up[0].any() and tuple(up[3]) == (255, 0, 0)
    assert up[1][0] > 80 and abs(up[1][0] / up[1][1] - 4) < .2              # brighter, same colour
    assert engine.lift(np.array([[127, 60, 0]], np.uint8), 50, 100).max() <= 128        # still obeys the main slider


def test_keyboard_follows_and_is_handed_back(tmp_path):
    k = Keys(); e = engine.Engine(tmp_path / "config.json", Board(), Gpu(), NoRam(), Temp(), keyboard=k)
    e.update({"brightness": 100, "scene": {"effect": "static", "colors": ["#ff0000"]}})
    t = __import__("threading").Thread(daemon=True, target=e._gear_loop, args=("keyboard", k, e._keys, 25)); t.start(); time.sleep(1.5)
    assert len(k.sent[-1]) == 132 and k.sent[-1][0] == [255, 0, 0] and len(k.sent) < 4 and k.beats      # still picture: hardly any traffic
    e.update({**e.cfg, "keyboard": {"scene": {"effect": "static", "colors": ["#0000ff"]}}}); time.sleep(.5)
    assert k.sent[-1][0] == [0, 0, 255] and e.snapshot()["keyboard"].startswith("0000ff")
    e.update({**e.cfg, "keyboard": {"on": False}}); time.sleep(.6)
    assert not k.connected and k.closed == 1 and "keyboard" not in e.snapshot()
    e.update({**e.cfg, "keyboard": {"on": True}}); time.sleep(1.6); assert k.connected
    k.fail = True; time.sleep(2.2)
    assert e.status()["keyboard"] == {"ok": False, "error": "gone", "name": "Test Keyboard", "shared": False}
    e.stop_evt.set(); t.join(6); assert not t.is_alive()


class FakeMouse:
    """Answers like the G502 HERO, with G HUB's own traffic mixed in."""
    def __init__(self): self.control, self.effect, self.out, self.sets, self.gone, self.closed = [1, 0], {}, [], [], False, False
    def write(self, m):
        if self.gone: return -1
        assert len(m) == 20 and m[:2] == b"\x11\xff"
        f, fn, d = m[2], m[3] & 0xF0, list(m[4:]); r = [0] * 16
        if f == 0: r[0] = 2 if (d[0], d[1]) == (0x80, 0x70) else 0
        elif fn == 0x00: r[0] = 2
        elif fn == 0x70: r[:2] = self.control
        elif fn == 0x80: self.control = d[:2]
        elif fn == 0x30: self.effect[d[0]] = d[:6]; self.sets.append(d)
        elif fn == 0xE0: r[:6] = self.effect.get(d[0], [d[0], 1, 0, 95, 168, 2])
        self.out += [bytes([0x11, 0xFF, f, fn | 1]) + bytes(16), bytes([0x11, 0xFF, f, m[3]]) + bytes(r)]
        return 20
    def read(self, n, ms): return list(self.out.pop(0)) if self.out else []
    def close(self): self.closed = True


def test_mouse_survives_lost_replies_and_notices_a_rival():
    from rgbcenter.mouse import Mouse
    class Busy(FakeMouse):
        n = 0
        def write(self, m):
            self.n += 1
            if self.n % 3 == 0:                                             # two programs at once: this one is lost
                self.out.append(bytes([0x11, 0xFF, 2, 0x3C]) + bytes(16)); return 20
            return super().write(m)
    raw = Busy(); m = Mouse(lambda: ("p", "Test Mouse"), lambda p: raw); m.open()
    for i in range(12): m.send([(i, 0, 0), (0, i, 0)])
    assert m.connected and m.shared and raw.effect[0][2] == 11 and raw.effect[1][3] == 11
    m.close(); assert not m.shared
    raw = FakeMouse(); m = Mouse(lambda: ("p", "Test Mouse"), lambda p: raw); m.open(); m.send([(1, 2, 3)] * 2)
    assert not m.shared                                                     # G HUB's ordinary questions don't count
    real, raw.write = raw.write, lambda d: 20                               # gone quiet
    m.send([(9, 9, 9)] * 2); assert m.beat() and m.connected                # for a moment: carry on, and send the colours again
    raw.write = real; m.send([(7, 7, 7)] * 2); assert raw.effect[1][2] == 7
    raw.write, m.patience = lambda d: 20, 0
    with pytest.raises(OSError, match="didn't answer"): m.beat()
    with pytest.raises(OSError, match="didn't answer"): m.send([(1, 1, 1)] * 2)


def test_mouse_is_never_saved_to_and_is_handed_back():
    from rgbcenter.mouse import Mouse
    raw = FakeMouse(); m = Mouse(lambda: ("path", "Test Mouse"), lambda p: raw)
    m.open(); assert m.connected and m.name == "Test Mouse" and raw.control == [1, 1]
    m.send([(255, 0, 0), (0, 255, 0)])
    assert raw.effect == {0: [0, 1, 255, 0, 0, 2], 1: [1, 1, 0, 255, 0, 2]}
    assert not m.beat(); raw.control = [1, 0]                               # G HUB takes over: noticed and taken back
    assert m.beat() and raw.control == [1, 1]
    m.close()
    assert raw.effect[0] == [0, 1, 0, 95, 168, 2] and raw.control == [1, 0] and raw.closed and not m.connected
    assert all(d[12] == 0 for d in raw.sets)                                # every colour marked temporary
    raw = FakeMouse(); m.open(); raw.gone = True
    with pytest.raises(OSError, match="unplugged"):
        m.beat()
    m.close(); assert not m.connected
    with pytest.raises(OSError, match="no supported mouse"):
        Mouse(lambda: None).open()


def test_mouse_shows_every_effect_as_one_spot(tmp_path):
    e = make(tmp_path); e.ctx["load_gpu"] = 100; e._shown = np.zeros((24, 3)); e._shown[:, 2] = 1
    for n in effects.EFFECTS:
        f = e._mouse(config.clean({"brightness": 100, "scene": {"effect": n, "colors": ["#ff0000"]}}))
        assert f.shape == (2, 3)
        if n == "load": assert f[0].argmax() == 0 and f[0][1] < 5           # flat out: red
        if n == "screen": assert f[0].tolist() == f[1].tolist() == [0, 0, 255]
    c = config.clean({"still": True, "mouse": {"scene": {"effect": "comet", "colors": ["#00ff00"]}}})
    assert config.stilled(c)["mouse"]["scene"]["effect"] == "static"


def test_keyboard_talks_to_razers_service():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from rgbcenter.keyboard import Keyboard
    seen, answer = [], {"result": 0}

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def do(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
            seen.append((self.command, self.path, body))
            out = json.dumps({"uri": f"http://localhost:{srv.server_address[1]}/chromasdk"} if self.command == "POST" else answer).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
        do_POST = do_PUT = do_DELETE = do
        def log_message(self, *a): pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    k = Keyboard("127.0.0.1", srv.server_address[1], lambda: "Test"); k.open(); k.beat(); k.send([(1, 2, 3)] * 131 + [(255, 0, 0)])
    m, path, body = seen[-1]
    assert (m, path) == ("PUT", "/chromasdk/keyboard") and body["effect"] == "CHROMA_CUSTOM"
    assert [len(r) for r in body["param"]] == [22] * 6 and body["param"][0][0] == 0x030201 and body["param"][5][21] == 0x0000FF
    answer["result"] = 5
    with pytest.raises(OSError):
        k.send([(0, 0, 0)] * 132)
    k.close(); assert seen[-1][:2] == ("DELETE", "/chromasdk") and not k.connected
    srv.shutdown(); srv.server_close()
    with pytest.raises(OSError, match="no Razer keyboard"):
        Keyboard(finder=lambda: "").open()
    with pytest.raises(OSError, match="Synapse"):
        Keyboard("127.0.0.1", srv.server_address[1], lambda: "Test").open()


def test_looks_cross_fade(tmp_path):
    e = make(tmp_path); a = config.clean({"scene": {"effect": "static", "colors": ["#ff0000"]}, "brightness": 100})
    b = config.clean({"scene": {"effect": "static", "colors": ["#0000ff"]}, "brightness": 100})
    assert tuple(e._header_frames(a)["JARGB1"][0]) == (255, 0, 0)
    assert tuple(e._header_frames(b)["JARGB1"][0])[0] > 200      # starts from the old look
    time.sleep(engine.FADE / 2); r, _, bl = e._header_frames(b)["JARGB1"][0]; assert 60 < r < 200 and 60 < bl < 200
    time.sleep(engine.FADE / 2 + .05); assert tuple(e._header_frames(b)["JARGB1"][0]) == (0, 0, 255)


def test_gpu_temperature_bands(tmp_path):
    e = make(tmp_path); e.cfg = config.clean({"scene": {"effect": "temperature"}, "brightness": 100})
    def at(now, temp): e.ctx["gpu_temp"] = temp; e._gpu_due = 0; e._track_band(now); return e._gpu_due
    assert at(1000, 40); cool = e.gpu_settings(e.cfg)["c1"]; assert cool != (255, 255, 255)
    assert not at(1010, 70) and not at(1040, 40) and not at(1050, 70) and not at(1090, 70)     # short spikes are ignored
    assert at(1121, 70) and e.gpu_settings(e.cfg)["c1"] != cool
    e._advance(1, e.cfg); before = e.ctx["temp"]; e.ctx["gpu_temp"] = None; e._advance(1, e.cfg); assert e.ctx["temp"] == before


def test_gpu_pace(tmp_path):
    e = make(tmp_path); c = config.clean({"scene": {"effect": "cycle", "speed": 40}, "gpu": {"pace": 20}})
    assert e.gpu_settings(c)["speed"] == 80


@pytest.mark.parametrize("other", ["#ff0000", "#0000ff", "#00ff00"])
def test_white_does_not_flash_between_colours(other):
    light = frames("gradient", ["#ffffff", other]).sum(1)
    assert light.max() < 1.25 * light.min()
    assert frames("static", ["#ffffff"], seconds=1).min() == 255        # solid white keeps full power


def test_gpu_white_is_levelled_only_when_alternating(tmp_path):
    e = make(tmp_path); g = lambda **s: e.gpu_settings(config.clean({"scene": s}))["c1"]
    assert g(effect="gradient", colors=["#ffffff", "#a21111"])[0] < 170
    assert g(effect="static", colors=["#ffffff"]) == (255, 255, 255)


def test_gpu_stays_steady_on_a_one_colour_gradient(tmp_path):
    e = make(tmp_path); g = lambda cols: e.gpu_settings(config.clean({"scene": {"effect": "gradient", "colors": cols}}))
    assert g(["#fff1dc"])["mode"] == "static" and g(["#fff1dc", "#a21111"])["mode"] == "glide"


def test_gpu_bus_clash_is_retried():
    g = zotac.ZotacGpu(); g.gpu = 1; replies = [-1, -1, 0]
    assert g._xfer(lambda *a: replies.pop(0), 0x22, bytes([5])) == bytes([5]) and not replies
    with pytest.raises(OSError):
        g._xfer(lambda *a: -1, 0x22, bytes([5]))


def synced(tmp_path):
    e = make(tmp_path); e.gpu.shown_at = 100.0
    e.cfg = config.clean({"scene": {"effect": "cycle", "speed": 40}})
    return e


def test_taps_lock_everything_to_the_card(tmp_path):
    e = synced(tmp_path)                                    # the card is red at 103, 115, 127...
    assert e.tap(now=103.1)["period"] is None and e._card_hue(e.cfg, 104) is None
    for t in (114.9, 127.1, 150.9, 163.0):                  # 139 was missed
        s = e.tap(now=t)
    assert abs(s["period"] - 12) < 0.1 and s["taps"] == 5
    for t, hue in ((223.0, 0), (226.0, .25), (229.0, .5)):
        assert abs((e._card_hue(e.cfg, t) - hue + .5) % 1 - .5) < 0.03
    e.tap("reverse"); assert abs((e._card_hue(e.cfg, 226.0) + .25 + .5) % 1 - .5) < 0.03
    # A window holding older settings must not wipe it; it survives a save, and only fits this speed.
    raw = {"scene": {"effect": "cycle", "speed": 40}}
    e.update(raw); assert e.sync_status()["period"]
    assert config.clean(json.loads(json.dumps(e.cfg)))["gpu"]["sync"] == e.cfg["gpu"]["sync"]
    e.update({"scene": {"effect": "cycle", "speed": 41}}); assert e.sync_status()["period"] is None
    e.update(raw); assert e.tap("reset")["period"] is None


def test_one_tap_realigns_a_known_rhythm(tmp_path):
    e = synced(tmp_path); e.tap(now=103); e.tap(now=115)
    e.gpu.shown_at = 500.0
    s = e.tap(now=507)
    assert s == {"taps": 1, "period": 12.0, "reverse": False} and abs(e._card_hue(e.cfg, 519) % 1) < 1e-6


def test_tap_needs_a_colour_cycle(tmp_path):
    e = synced(tmp_path); e.cfg = config.clean({"scene": {"effect": "comet"}})
    with pytest.raises(ValueError):
        e.tap()


def test_gpu_restart_only_touches_the_look_on_show():
    g = FakeCard(); g.set_look(**LOOK); first, g.log = g.shown_at, []
    assert first and not g.set_look(**LOOK) and g.shown_at == first
    assert g.set_look(**LOOK, restart=True) and [r for r, _ in g.log].count(0x17) == 1 and g.shown_at >= first


def test_stop_effects_holds_everything_steady_and_keeps_the_looks(tmp_path):
    e = make(tmp_path)
    raw = json.loads(json.dumps(config.DEFAULT)); raw["still"] = True; raw["brightness"] = 100
    raw["scene"] = {"effect": "comet", "colors": ["#00ff00", "#ff0000"]}
    raw["headers"]["JAF"][0]["scene"] = {"effect": "cycle", "colors": ["#0000ff"]}
    raw["headers"]["JRGB1"][0]["scene"] = {"effect": "static", "colors": ["#000000"]}      # this part is off
    raw["gpu"]["mode"] = "prism"; raw["gpu"]["color"] = "#123456"
    e.update(raw); seen = []
    for t in (0, .5, 1.7):
        e._phase = {"main": t, "jaf": t}; e._looks = {}; seen.append(e._header_frames(e.live))
    for f in seen:
        assert (f["JARGB1"][:120] == (0, 255, 0)).all() and (f["JAF"][:120] == (0, 0, 255)).all() and not f["JRGB1"].any()
    assert e.gpu_settings(e.live)["mode"] == "static" and e.gpu_settings(e.live)["c1"] == (0x12, 0x34, 0x56)
    assert e.cfg["scene"]["effect"] == "comet" and e.cfg["gpu"]["mode"] == "prism"         # what gets saved
    e.update({**e.cfg, "still": False}); assert e.live["scene"]["effect"] == "comet" and e._gpu_due


def test_temperature_can_follow_the_cpu(tmp_path):
    e = make(tmp_path); e.ctx.update(gpu_temp=35, cpu_temp=105)
    show = lambda src: e._part(e.live, "x", config.clean_scene({"effect": "temperature", "source": src}), 3, 1, False, 0)[0]
    e.update({"brightness": 100, "scene": {"effect": "temperature", "source": "gpu"}}); e._advance(1, e.live)
    assert show("cpu")[0] == 255 and show("cpu")[2] == 0 and show("gpu")[2] > show("gpu")[0]
    cool = e.gpu_settings(e.live)["c1"]
    e.update({**e.cfg, "scene": {"effect": "temperature", "source": "cpu"}}); hot = e.gpu_settings(e.live)["c1"]
    assert hot != cool and hot[0] > hot[2]
    e2 = make(tmp_path); assert (e2._part(e2.live, "x", config.clean_scene({"effect": "temperature", "source": "cpu"}), 3, 1, False, 0) < 20).all()
    assert config.clean_scene({"source": "nonsense"})["source"] == "gpu"


def test_cpu_helper_replies():
    import socket, threading
    from rgbcenter.cputemp import CpuTemp
    s = socket.create_server(("127.0.0.1", 0)); c = CpuTemp(s.getsockname()[1])
    def serve():
        for reply in (b"57\n", b"error: driver refused\n"):
            k, _ = s.accept(); k.sendall(reply); k.close()
        s.close()
    t = threading.Thread(target=serve); t.start()
    assert c.read() == 57 and c.error == ""
    assert c.read() is None and c.error == "driver refused"
    t.join(); assert c.read() is None and c.error == "not enabled"


def test_overheat_alert_starts_and_ends_calmly(tmp_path):
    e = make(tmp_path); e.update({"brightness": 20, "still": True, "scene": {"effect": "static", "colors": ["#0000ff"]}})
    def at(now, cpu, gpu=40): e.ctx.update(cpu_temp=cpu, gpu_temp=gpu); e._gpu_due = 0; e._track_alert(now); return e.alert
    assert not at(100, 97) and not at(102, 80) and not at(104, 97) and not at(108, 97)      # a short spike
    assert at(110, 98)["source"] == "cpu" and e._gpu_due and e.alert["temp"] == 98
    at(112, 99); assert not e._gpu_due                                                      # card written once, not per reading
    peak = max(int(e._header_frames(e.live)["JARGB1"][0][0]) for _ in range(8) if not time.sleep(.2))
    assert peak > 100 and not e._part(e.live, "x", None, 5, 1, False, 0)[:, 1:].any()       # red, even when dimmed
    assert e.gpu_settings(e.live)["c1"] == (255, 0, 0)
    assert at(114, 93) and at(130, 92) and at(132, 90) and at(136, 90)                      # not until 5 degrees cooler for 10 s
    assert at(141, 90) is None and e._gpu_due and e.gpu_settings(e.live)["c1"] == (0, 0, 255)
    assert e.cfg["scene"]["colors"] == ["#0000ff"]


def test_overheat_alert_settings(tmp_path):
    e = make(tmp_path)
    def at(now, cpu, gpu): e.ctx.update(cpu_temp=cpu, gpu_temp=gpu); e._track_alert(now); return e.alert
    at(0, None, 86); assert at(6, None, 86)["source"] == "gpu"                              # works without the CPU helper
    e.update({**e.cfg, "on": False}); assert not e._part(e.live, "x", None, 5, 1, False, 0).any() and e.gpu_settings(e.live)["brightness"] == 0
    e.update({**e.cfg, "alert": {"on": False}}); assert at(8, 104, 87) is None and at(20, 104, 87) is None
    assert config.clean({"alert": {"cpu": 300, "gpu": 5}})["alert"] == {"on": True, "cpu": 105, "gpu": 60}
    e.test_alert(); assert e.alert["test"]; e._track_alert(e._test_until + 1); assert e.alert is None


def halves(left, right):
    img = np.zeros((20, 48, 3)); img[:, :24] = left; img[:, 24:] = right
    return img


def test_screen_colours_follow_the_picture():
    from rgbcenter.screen import columns
    c = columns(halves((1, 0, 0), (0, 0, 1)))
    assert c[0].argmax() == 0 and c[-1].argmax() == 2 and c.shape == (12, 3)
    grey = np.full((20, 48, 3), .3); grey[:4] = (0, 1, 0)           # a little green on a grey page still reads as green
    assert (columns(grey).argmax(1) == 1).all() and columns(grey)[0][1] > 3 * columns(grey)[0][0]
    assert columns(np.ones((20, 48, 3))).sum(1).max() <= 1.2001      # a white page is not a floodlight
    assert not columns(np.zeros((20, 48, 3))).any()
    u = np.linspace(0, 1, 60, endpoint=False)
    ring = effects.render("screen", u, u, 0, [], 1, {"screen": c})
    assert ring[0].argmax() == 0 and ring[30].argmax() == 2 and abs(ring[0].astype(int) - ring[-1]).max() < 40    # joins up
    one = effects.render("screen", u, u, 0, [], 1, {"screen": c, "spread": False}); assert (one == one[0]).all()


def test_empty_first_picture_is_skipped(monkeypatch):
    """An HDR screen starts with an empty placeholder in another format; locking on to it left the lights dark."""
    from rgbcenter import screen as S
    calls = []
    monkeypatch.setattr(S, "_call", lambda obj, i, *a, **k: calls.append(i) or 0)     # a frame, but present stays 0
    monkeypatch.setattr(S.Screen, "_prepare", lambda *a: pytest.fail("read the placeholder"))
    s = S.Screen(); s.dup = object()
    assert s.grab() is None and s.mips is None and calls[-1] == 14      # and it was handed back


def test_hdr_light_becomes_a_normal_picture():
    from rgbcenter.screen import hdr_to_picture
    px = np.array([[[3, 3, 3], [12, 3, 0], [.75, 0, -.2], [np.nan, 0, np.inf]]], np.float16)      # white is 3 on this screen
    got = hdr_to_picture(px, 3.0)[0]
    assert np.allclose(got[0], 1) and np.allclose(got[1], (1, .5, 0)) and np.allclose(got[2], (.5, 0, 0)) and not got[3].any()


class FakeScreen:
    def __init__(self): self.display, self.opened, self.fail = None, [], False
    def displays(self): return ["3440 x 1440", "1440 x 2560"]
    def open(self, d): self.display = d; self.opened.append(d)
    def close(self): self.display = None
    def grab(self, *a):
        if self.fail: raise OSError("locked")
        time.sleep(.01); return halves((0, 1, 0), (0, 1, 0))


def test_screen_is_only_read_while_it_is_used(tmp_path):
    import threading
    e = make(tmp_path); e.screen = s = FakeScreen(); t = threading.Thread(target=e._screen_loop); t.start()
    try:
        time.sleep(.3); assert s.opened == []
        e.update({"brightness": 100, "scene": {"effect": "screen", "colors": ["#0000ff"], "display": 1}}); time.sleep(.5)
        e._advance(.02, e.live); assert s.opened == [1] and e._header_frames(e.live)["JARGB1"][3].argmax() == 1
        n = len(e.gpu.calls); assert e.gpu_settings(e.live) ["mode"] == "static" and e.gpu_settings(e.live)["c1"] == (0, 0, 255)
        s.fail = True; time.sleep(.3); assert e.status()["screen_error"] == "locked" and e._seen is not None and len(e.gpu.calls) == n
        s.fail = False; time.sleep(1.1); assert e.status()["screen_error"] == ""
        e.update({**e.cfg, "still": True}); time.sleep(.5); assert s.display is None
        e.update({**e.cfg, "still": False, "on": False}); time.sleep(.4); assert s.display is None
    finally:
        e.stop_evt.set(); t.join(3)
    assert not t.is_alive()


# -- eleven additions: patterns, key presses, games, being away, focus timer ----
class FakeWatch:
    def __init__(self): self.keys, self.clicks, self.away, self.video, self.open, self.looks = [], 0, 0.0, False, [], 0
    def presses(self):
        self.looks += 1; k, c = self.keys, self.clicks; self.keys, self.clicks = [], 0
        return k, c
    def idle(self): return self.away
    def busy(self): return self.video
    def windows(self): return [{"name": "x", "path": p} for p in self.open]
    def library(self): return [{"name": "Halo", "path": "D:\\Games\\Halo"}]


def watched(tmp_path, **cfg):
    e = make(tmp_path); e.watch = FakeWatch(); e.cfg = config.clean({"brightness": 100, **cfg})
    return e


def test_heartbeat_and_candle_are_gentle():
    beat = frames("heartbeat", ["#ff0030"], 8)[:, 0]                        # 40 frames for one unit of time
    peaks = [i for i in range(1, len(beat) - 1) if beat[i - 1] < beat[i] >= beat[i + 1] and beat[i] > 60]
    assert len(peaks) == 12 and beat.min() > 0 and np.abs(np.diff(beat)).max() < 60      # two soft pulses each time, never dark
    flame = frames("candle", [], 60)
    assert (flame[:, 0] > 2 * flame[:, 1]).all() and (flame[:, 1] > flame[:, 2]).all() and flame[:, 0].min() > 40
    assert np.abs(np.diff(flame[:, 0])).max() < 12                          # calmer than fire
    assert np.abs(np.diff(frames("fire", [], 60)[:, 0])).max() > 24


def test_helix_strands_pass_without_turning_white(tmp_path):
    for t in np.arange(0, 6, .1):
        f = fans(tmp_path, "helix", t, "all", 180, 1, size=90, colors=["#ff0000", "#0000ff"])
        assert (f[:, 0] + f[:, 2]).max() < 290
    k = board(tmp_path, "helix", 2.0, colors=["#ff0000", "#0000ff"])[1]
    assert (k[:, :, 0].argmax(0) != k[:, :, 2].argmax(0)).mean() > .6       # two separate strands on the keys


def test_the_snake_plays_by_the_rules():
    game = effects._snake_game()
    for (body, dot), (after, _) in zip(game, game[1:]):
        assert len(set(body)) == len(body) and dot not in body[1:]
        assert abs(after[0][0] - body[0][0]) + abs(after[0][1] - body[0][1]) == 1 and after[0] not in body[:-1]
        assert all(0 <= r < 6 and 0 <= c < 22 for r, c in body)
    assert max(len(b) for b, _ in game) > 12 and len({d for _, d in game}) > 25


def test_rain_falls_and_fireworks_climb(tmp_path):
    def middle(k): return (k.max(2) * np.arange(6)[:, None]).sum(0) / np.maximum(k.max(2).sum(0), 1)
    a, b = (board(tmp_path, "rain", t)[1] for t in (4.0, 4.1))
    both = (a.max(2).max(0) > 90) & (b.max(2).max(0) > 90)
    assert both.sum() > 4 and np.median((middle(b) - middle(a))[both]) > .1
    e = make(tmp_path); c = config.clean({"brightness": 100, "scene": {"effect": "rain", "size": 20}}); drops = []
    for t in (4.0, 4.1):
        e._phase["main"] = t; drops.append(e._part(c, "ram", None, 10, 1, False, 0, True).max(1).astype(int))
    shift = lambda n: np.abs(np.roll(drops[0], n) - drops[1]).sum()
    assert min(shift(-1), shift(-2)) < min(shift(1), shift(2))              # sticks are numbered from the bottom
    lit = np.array([board(tmp_path, "fireworks", t)[1].max(2) for t in np.arange(0, 30, .05)])
    assert (lit[:, 5].max(1) > 60).any() and lit[:, :4].max() > 150 and (lit.max(0) > 40).mean() > .8


def test_typing_sends_a_ring_from_the_key(tmp_path, monkeypatch):
    clock = [100.0]; monkeypatch.setattr(engine.time, "monotonic", lambda: clock[0])
    e = watched(tmp_path, scene={"effect": "typing", "colors": ["#0000ff", "#ff0000"], "speed": 50})
    look = lambda: e._keys(e.live).reshape(6, 22, 3).astype(int)[:, :, 0]
    assert look().max() == 0; e._presses.append((100.0, 2, 10, 1)); rings = []
    for clock[0] in (100.1, 100.4, 100.7):
        red = look(); r, c = np.unravel_index(red.argmax(), red.shape); rings.append(np.hypot(r - 2, c - 10))
    assert rings[0] < 2 < rings[1] < rings[2]
    clock[0] = 103; assert look().max() == 0                                # gone again
    calm = e._mouse(e.live)[0].astype(int); e._clicks.append((103.0, 1)); clock[0] = 103.08
    assert e._mouse(e.live)[0][0] > 80 and calm[0] == 0 and calm[2] > 10
    assert e.gpu_settings(e.live)["mode"] == "static"                       # the card is not written for each key


def test_keys_are_only_read_for_typing_ripples(tmp_path):
    e = watched(tmp_path, scene={"effect": "plasma"}); t = __import__("threading").Thread(daemon=True, target=e._press_loop); t.start()
    time.sleep(.4); before = e.watch.looks
    e.cfg = config.clean({"keyboard": {"scene": {"effect": "typing"}}}); time.sleep(.5); e.watch.keys, e.watch.clicks = [(3, 4)], 1; time.sleep(.2)
    during, seen = e.watch.looks, list(e._presses); e.cfg = config.clean({"on": False, "scene": {"effect": "typing"}}); time.sleep(.4)
    e.stop_evt.set(); t.join()
    assert before == 0 < during and seen[0][1:3] == (3, 4) and not e._presses and not e._clicks     # and nothing is kept


def test_key_places_and_finding_games(tmp_path):
    from rgbcenter import watch as w
    at = w.CELLS; row = lambda text: [at[ord(x)] for x in text]
    assert row("QWERTYUIOP") == [(2, c) for c in range(2, 12)] and row("ZXCVBNM") == [(4, c) for c in range(3, 10)]
    assert at[0x20] == (5, 7) and at[0x0D] == (3, 14) and at[0x70] == (0, 3) and at[0x7B] == (0, 14) and at[0x65] == (3, 19)
    assert len(set(at.values())) == len(at) and not set(at) & set(w.BUTTONS)
    run = lambda *ps: [{"name": "", "path": p} for p in ps]; lib = [{"name": "All of D", "path": "D:\\Games\\Riot"}]
    mine = [{"name": "Outer", "path": "D:\\Games\\A"}, {"name": "Inner", "path": "d:\\games\\a\\Two\\"}, {"name": "Exact", "path": "C:\\x\\launcher.exe"}]
    assert w.find_game(run("D:\\GAMES\\A\\two\\play.exe"), mine)["name"] == "Inner"
    assert w.find_game(run("D:\\Games\\AB\\play.exe"), mine) is None and w.find_game(run("C:\\x\\Launcher.exe"), mine)["name"] == "Exact"
    assert w.find_game(run("D:\\Games\\Riot\\RiotClientUx.exe"), [], lib) is None and w.find_game(run("D:\\Games\\Riot\\bin\\VAL.exe"), [], lib)
    f = tmp_path / "library.json"; x = w.Watch(f); assert x.library() == []
    f.write_text(json.dumps({"games": {"1": {"name": "B", "folder": "D:\\G\\B"}, "2": {"name": "a", "folder": "D:\\G\\a"}, "3": {"name": "gone", "folder": "D:\\G\\c", "missing": True},
                                        "4": {"name": "whole drive", "folder": "D:\\"}}}))
    assert [g["name"] for g in x.library()] == ["a", "B"]; f.write_text("{broken"); assert len(x.library()) == 2
    assert x.idle() >= 0 and x.busy() in (True, False) and all(p["path"].count("\\") > 1 for p in x.windows())


def test_a_game_brings_its_own_look_and_gives_it_back(tmp_path):
    e = watched(tmp_path, scene={"effect": "ocean"}, ram={"scene": {"effect": "fire"}},
                games={"any": {"effect": "screen"}, "list": [{"name": "Doom", "path": "D:\\Games\\Doom", "scene": {"effect": "fire"}},
                                                              {"name": "Chess", "path": "D:\\Games\\Chess", "scene": None}]})
    e._track_game(); assert not e.playing and e.live["scene"]["effect"] == "ocean" and not e._gpu_due
    e.watch.open = ["D:\\Games\\Doom\\doom.exe"]; e._track_game()
    assert e.live["scene"]["effect"] == "fire" and e.live["ram"]["scene"] is None and e._gpu_due and e.cfg["scene"]["effect"] == "ocean"
    assert e.status()["playing"] == {"name": "Doom", "effect": "fire"}
    e.update({**e.cfg, "brightness": 50}); assert e.live["scene"]["effect"] == "fire" and e.live["brightness"] == 50
    e.watch.open = []; e._track_game(); assert e.playing                    # one miss: it may be restarting
    e._track_game(); assert not e.playing and e.live["scene"]["effect"] == "ocean" and e.live["ram"]["scene"]["effect"] == "fire"
    e.watch.open = ["D:\\Games\\Halo\\halo.exe"]; e._track_game(); assert e.live["scene"]["effect"] == "screen"
    e.watch.open = ["D:\\Games\\Chess\\c.exe"]; e._track_game(); assert e.live["scene"]["effect"] == "ocean"
    e.watch.open = ["D:\\Games\\Doom\\doom.exe"]; e._track_game(); e.update({**e.cfg, "games": {**e.cfg["games"], "on": False}}); e._track_game()
    assert e.live["scene"]["effect"] == "ocean"
    assert config.clean({"games": {"list": [{"path": "D:\\"}, {"path": "D:\\Games"}, {"path": 5}, 7, {"path": "D:\\Games\\X"}]}})["games"]["list"] == [
        {"name": "Game", "path": "D:\\Games\\X", "scene": None}]


def test_lights_rest_while_nobody_is_there(tmp_path):
    e = watched(tmp_path, scene={"effect": "static", "colors": ["#ffffff"]}, idle={"on": True, "minutes": 10})
    shown = lambda: int(e._part(e.live, "x", None, 4, 1, False, 0)[0][0])
    e._track_idle(5000); assert e._dim_to == 1 and shown() == 255
    e.watch.away = 601; e._track_idle(5601); assert e._dim_to == engine.IDLE_DIM and not e._gpu_due     # the card is spared
    e._advance(.25, e.live); assert 220 < shown() < 255                     # gently
    for _ in range(20): e._advance(.25, e.live)
    assert shown() == 51 and e.status()["away"]
    e.watch.away = 0; e._track_idle(5700); e._advance(.25, e.live); e._advance(.25, e.live); assert shown() == 255
    e.watch.away, e.watch.video = 5000, True; e._track_idle(6000); assert e._dim_to == 1
    e.watch.video = False; e._track_idle(6300); assert e._dim_to == 1       # ten minutes from the end of the film
    e._track_idle(6601); assert e._dim_to < 1
    e.update({**e.cfg, "idle": {"on": True, "minutes": 10, "mode": "off", "card": True}}); e._gpu_due = 0; e._track_idle(6602)
    assert e._dim_to == 0 and e._gpu_due and e.gpu_settings(e.live)["brightness"] == 0
    e.watch.away = 0; e._gpu_due = 0; e._track_idle(6603); assert e._gpu_due and e.gpu_settings(e.live)["brightness"] == 100


def test_focus_timer_fills_the_keyboard(tmp_path, monkeypatch):
    clock = [1000.0]; monkeypatch.setattr(engine.time, "monotonic", lambda: clock[0])
    e = watched(tmp_path, scene={"effect": "static", "colors": ["#ff0000"]}, keyboard={"boost": 0}); e.keyboard = k = Keys(); k.connected = True
    look = lambda: e._keys(e.live).reshape(6, 22, 3).astype(int)
    assert look()[0, 0, 0] == 255; e.set_focus(25)
    lit = lambda: int((look().max(2) > 200).sum())
    assert lit() == 0 and look().max() > 5; clock[0] += 750; assert lit() == 66 and (look()[:, :11].max(2) > 200).all()
    assert e.status()["focus"]["left"] == 750 and e._part(e.live, "x", None, 4, 1, False, 0)[0][0] == 255    # the case keeps its look
    clock[0] += 750; assert e.status()["focus"]["left"] == 0 and (look()[:, :, 1] > look()[:, :, 2]).all()    # time is up: green
    k.connected = False; assert (e._part(e.live, "x", None, 4, 1, False, 0)[:, 0] == 0).all()                  # no keyboard: the case shows it
    e.set_focus(None); assert look()[0, 0, 0] == 255 and e.status()["focus"] is None
