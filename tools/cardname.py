"""Show or set the capture card's EDID monitor name (display descriptor 0xFC). Chip memory only: a replug restores it.

    cardname.py                    show the name
    cardname.py "MR AV Adapter"    the name that makes a ModRetro M64 send its raw AV-adapter stream (restart the console after)
    cardname.py "HDMI TO USB"      our card's own name

The MS2131 keeps its EDID in two places: a copy the chip's firmware works from (at 0x1C3A on our card) and the memory the
HDMI source reads over DDC (0xF900, reachable only while 0xF062 = 0x80 and bit 3 of 0xF063 is clear). Both are written.
The name descriptor is looked for in all four descriptor slots of EDID block 0. If this card's firmware keeps its copy
somewhere else, only the DDC memory is written and the tool says so (not tested: the firmware may write its copy back)."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cardctl import Card

COPY, DDC, HEAD, SLOTS = 0x1C3A, 0xF900, bytes.fromhex("00ffffffffffff00"), (54, 72, 90, 108)
c = Card()
def poke(a, v): c.d.send_feature_report(bytes((0, 0xB6, a >> 8, a & 255, v, 0, 0, 0, 0)))    # no read-back: DDC memory is gated
def with_ddc(fn):
    o62, o63 = c.rd(0xF062), c.rd(0xF063)
    try: poke(0xF063, o63 & ~0x08); poke(0xF062, 0x80); return fn()
    finally: poke(0xF062, o62); poke(0xF063, o63)
def name_slot(e):
    for s in SLOTS:
        if e[s:s + 4] == b"\0\0\0\xfc": return s + 5
    return None
def show(label, e):
    k = name_slot(e)
    print("%s: %s, checksum %s" % (label, repr(bytes(e[k:k + 13])) if k else "no monitor-name descriptor", "ok" if sum(e) % 256 == 0 else "BAD"))
try:
    ddc = bytearray(with_ddc(lambda: c.peek(DDC, 128))); copy = bytearray(c.peek(COPY, 128))
    if ddc[:8] != HEAD: raise SystemExit("no EDID found in the DDC memory at 0xF900: not the chip layout this tool knows")
    has_copy = copy[:8] == HEAD
    if not has_copy: print("note: no EDID copy at 0x1C3A on this card; only the DDC memory is used")
    k = name_slot(ddc)
    if k is None:
        raise SystemExit("this card's EDID has no monitor-name descriptor (tags of the four slots: %s); adding one is not handled"
                         % " ".join("%02X" % ddc[s + 3] for s in SLOTS))
    if len(sys.argv) > 1:
        t = sys.argv[1].encode()
        if len(t) > 13: raise SystemExit("the name can be 13 characters at most")
        t = t if len(t) == 13 else (t + b"\n").ljust(13)          # EDID rule: shorter names end with a line feed, then spaces
        for label, base, e in (("copy", COPY, copy), ("ddc", DDC, ddc)):
            if label == "copy" and (not has_copy or name_slot(copy) is None): continue
            kk = name_slot(e); new = bytearray(e); new[kk:kk + 13] = t; new[127] = (-sum(new[:127])) % 256
            todo = [i for i in range(128) if new[i] != e[i]]
            if label == "copy":
                for i in todo: c.wr(base + i, new[i])
            else: with_ddc(lambda: [poke(base + i, new[i]) for i in todo])
        ddc = bytearray(with_ddc(lambda: c.peek(DDC, 128))); copy = bytearray(c.peek(COPY, 128))
    if has_copy: show("firmware copy", copy)
    show("served to the console", ddc)
finally: c.close()
