"""Save the motherboard's and GPU's current lighting registers (read-only)."""
import ctypes as C, json, sys, time
from pathlib import Path
import hid
out = Path(__file__).parent.parent / "data" / "factory_state.json"
if out.exists(): sys.exit(f"{out} already exists; not overwriting")
h = hid.device(); h.open(0x0DB0, 0x0076)
msi = bytes(h.get_feature_report(0x50, 290)); h.close()
class Info(C.Structure):
    _fields_ = [("version", C.c_uint32), ("display_mask", C.c_uint32), ("is_ddc", C.c_uint8), ("addr", C.c_uint8),
                ("reg", C.POINTER(C.c_uint8)), ("reg_size", C.c_uint32), ("data", C.POINTER(C.c_uint8)), ("size", C.c_uint32),
                ("speed", C.c_uint32), ("speed_khz", C.c_uint32), ("port", C.c_uint8), ("port_set", C.c_uint32)]
qi = C.WinDLL("nvapi64.dll").nvapi_QueryInterface; qi.restype = C.c_void_p; qi.argtypes = [C.c_uint32]
def fn(i, *a): return C.CFUNCTYPE(C.c_int, *a)(qi(i))
fn(0x0150E828)(); hs = (C.c_void_p * 64)(); n = C.c_int(); fn(0xE5AC921F, C.c_void_p, C.c_void_p)(hs, C.byref(n))
readex = fn(0x4D7B0709, C.c_void_p, C.c_void_p, C.c_void_p)
def rd(reg):
    b = (C.c_uint8 * 64)(); r = (C.c_uint8 * 1)(reg); u = C.c_uint32()
    i = Info(C.sizeof(Info) | 3 << 16, 0, 0, 0x4B << 1, r, 1, b, 1, 0xFFFF, 0, 1, 1)
    st = readex(hs[0], C.byref(i), C.byref(u)); time.sleep(.003)
    return b[0] if st == 0 else None
gpu = {f"{r:02X}": rd(r) for r in list(range(0x10, 0x30))}
out.write_text(json.dumps({"msi_0x50": msi.hex(), "gpu_4B_regs": gpu}, indent=1))
print(len(msi), msi[:20].hex(" ")); print(gpu)
