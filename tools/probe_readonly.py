"""Read-only hardware probe. Sends no lighting changes."""
import ctypes as C
import hid

def hexd(b, n=16):
    for i in range(0, len(b), n):
        print(f"  {i:03d}: " + " ".join(f"{x:02X}" for x in b[i:i+n]))

print("== MSI lighting interface")
for d in hid.enumerate(0x0DB0):
    print({k: d[k] for k in ("product_id", "usage_page", "usage", "manufacturer_string", "product_string", "serial_number")})
    h = hid.device()
    try:
        h.open_path(d["path"])
    except OSError as e:
        print("  open failed", e); continue
    for rid, size in ((0x50, 290), (0x51, 761), (0x52, 185)):
        try:
            r = h.get_feature_report(rid, size)
            print(f" feature 0x{rid:02X}: {len(r)} bytes")
            if rid == 0x50:
                print("  first", f"{r[0]:02X}")
                hexd(r[1:])
            else:
                hexd(r[:32])
        except (OSError, ValueError) as e:
            print(f" feature 0x{rid:02X}: {e}")
    try:
        print(" report descriptor", bytes(h.get_report_descriptor()).hex())
    except Exception as e:
        print(" descriptor:", e)
    h.close()

print("== NVIDIA I2C")
class Info(C.Structure):
    _fields_ = [("version", C.c_uint32), ("display_mask", C.c_uint32), ("is_ddc", C.c_uint8), ("addr", C.c_uint8),
                ("reg", C.POINTER(C.c_uint8)), ("reg_size", C.c_uint32), ("data", C.POINTER(C.c_uint8)), ("size", C.c_uint32),
                ("speed", C.c_uint32), ("speed_khz", C.c_uint32), ("port", C.c_uint8), ("port_set", C.c_uint32)]
nv = C.WinDLL("nvapi64.dll")
qi = nv.nvapi_QueryInterface; qi.restype = C.c_void_p; qi.argtypes = [C.c_uint32]
def fn(i, *a): return C.CFUNCTYPE(C.c_int, *a)(qi(i))
print("init", fn(0x0150E828)())
hs = (C.c_void_p * 64)(); n = C.c_int()
print("enum", fn(0xE5AC921F, C.c_void_p, C.c_void_p)(hs, C.byref(n)), "gpus", n.value)
readex = fn(0x4D7B0709, C.c_void_p, C.c_void_p, C.c_void_p)
def rd(addr, reg, size, khz=0, ddc=0):
    buf = (C.c_uint8 * 64)(); r = (C.c_uint8 * 1)(reg); unk = C.c_uint32()
    i = Info(C.sizeof(Info) | 3 << 16, 0, ddc, addr << 1, r, 1, buf, size, 0xFFFF, khz, 1, 1)
    return readex(hs[0], C.byref(i), C.byref(unk)), bytes(buf[:size])
for a in (0x49, 0x4A, 0x4B):
    for khz in (0, 2):
        for reg, size in ((0x10, 1), (0xF0, 32)):
            st, b = rd(a, reg, size, khz)
            print(f" 0x{a:02X} speed={khz} reg 0x{reg:02X}: status {st} {b.hex(' ') if st == 0 else ''} {b if st == 0 and size > 1 else ''}")
