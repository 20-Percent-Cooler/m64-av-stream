"""The "USB3.0 Capture" card (MacroSilicon MS2131, USB 345F:2131) over its HID interface: the HDMI input timing
(the true frame rate of what the N64 / UltraHDMI sends) and the card's picture processing.

    cardctl.py timing          the HDMI input: size, totals, pixel clock, frame rate (averaged over 40 reads)
    cardctl.py native on|off   on: the N64's 640 pixels land 1:1 in capture columns 0-639 (640-719 padding);
                               off: the card's own 640 -> 720 stretch (its default)
    cardctl.py processing on|off   off: the card's colour processing bypassed (its default is on: it bends levels
                               and saturation; off = straight BT.709 limited range, cardcal.py)
    cardctl.py regs            the processing registers

Only chip RAM is written (no flash): unplugging the card restores its own settings. The setting stays across
capture streams. Feature reports 0xB5 (read) / 0xB6 (write) with a 16-bit big-endian address. Register addresses:
the processing / scaler ones from steve-m/hsdaoh (libhsdaoh.c, the MS2130 transparent mode, GPL-2.0-or-later), the
timing ones as used by rhgndf/ms2130-video-analyzer. The code here is our own (HID and timing parts rewritten 2026-12-20).
Measured 2026-12-10 on this card: sharpening (0xF6B0) is already off (0x01 turns it on); the horizontal scaler
(0xF65C) is 0x0E = 640 -> 720, 0x10 = 1:1; luma processing (0xF6BE) on adds ~3 % gain at the top (235 -> 229 off).
The card's clock reads ~150 ppm fast (2026-11, against the GBS-C): the N64 rate is the rate shown / 1.00015.
"""
import sys

import hid

VID, PIDS = 0x345F, (0x2130, 0x2131)
REGS = {0xF6B0: "sharpening (0 off)", 0xF6BE: "luma processing (0x11 off)", 0xF6BF: "chroma processing (0x11 off)",
        0xF65C: "horizontal scaler (0x10 1:1)", 0xF65E: "vertical scaler (0x10 1:1)",
        0xF600: "chroma interpolation (0x80 off)"}
HSCALE, HS_NATIVE, HS_CARD = 0xF65C, 0x10, 0x0E
CARD_PPM = 150

OP_READ, OP_WRITE = 0xB5, 0xB6      # feature report: [report id 0, op, address high, address low, value, 0, 0, 0, 0]
REPORT_LEN, CHUNK = 9, 4            # a read answers with the same 4-byte head, then 4 bytes of memory from the address
TICK_HZ = 384e6                     # the chip times one HDMI line in ticks of this clock
# timing registers, each two little-endian 16-bit words
T_ACTIVE_H, T_ACTIVE_V = 0xE184, 0xE18C     # (active width, horizontal blanking), (active height, vertical blanking)
T_LINE, T_HTOTAL, T_VTOTAL = 0xE148, 0xE14C, 0xE170   # line period in ticks (2nd word); total width (2nd); total height (1st)
T_HDMI = 0x23DC                             # bit 0 of the 1st word: the source signals HDMI (not DVI)


class Card:
    def __init__(self):
        found = [info["path"] for info in hid.enumerate(VID) if info["product_id"] in PIDS]
        if not found: raise OSError("no MS2130/MS2131 capture card found")
        self.d = hid.device()
        self.d.open_path(found[0])

    def close(self): self.d.close()

    def _send(self, op, addr, value=0):
        packet = bytearray(REPORT_LEN)
        packet[1] = op
        packet[2:4] = addr.to_bytes(2, "big")
        packet[4] = value
        if self.d.send_feature_report(bytes(packet)) != REPORT_LEN: raise OSError("card did not accept the feature report")
        return packet

    def peek(self, addr, count=CHUNK):
        """count bytes of chip memory starting at addr"""
        data = bytearray()
        while len(data) < count:
            asked = self._send(OP_READ, addr + len(data))
            answer = bytes(self.d.get_feature_report(0, REPORT_LEN))
            if len(answer) != REPORT_LEN or answer[1:4] != bytes(asked[1:4]):
                raise OSError(f"no valid answer from the card for address {addr + len(data):#06x}")
            data += answer[4:4 + CHUNK]
        return bytes(data[:count])

    def read4(self, a): return self.peek(a, 4)

    def rd(self, a): return self.peek(a, 1)[0]

    def wr(self, a, v):
        self._send(OP_WRITE, a, v)
        if self.rd(a) != v: raise OSError(f"register {a:#06x} didn't take {v:#04x}")

    def w16(self, a):
        raw = self.peek(a, 4)
        return raw[0] | raw[1] << 8, raw[2] | raw[3] << 8

    def timing(self, n=40):
        """the HDMI input timing; hz averaged over n line-period reads (each in 384 MHz ticks); None: no signal"""
        (width, hblank), (height, vblank) = self.w16(T_ACTIVE_H), self.w16(T_ACTIVE_V)
        htotal, vtotal = width + hblank, height + vblank
        if width == 0 or height == 0: return None
        if self.w16(T_HTOTAL)[1] != htotal or self.w16(T_VTOTAL)[0] != vtotal: return None   # the chip's own totals must agree
        ticks = 0
        for _ in range(n): ticks += self.w16(T_LINE)[1]
        if ticks == 0: return None
        line_hz = TICK_HZ * n / ticks
        hz = line_hz / vtotal
        return dict(width=width, height=height, htotal=htotal, vtotal=vtotal, clock_mhz=line_hz * htotal / 1e6, hz=hz,
                    n64_hz=hz / (1 + CARD_PPM * 1e-6), hdmi=bool(self.w16(T_HDMI)[0] & 1))

    def native(self, on): self.wr(HSCALE, HS_NATIVE if on else HS_CARD)

    def processing(self, off):
        """off: the card's luma + chroma processing bypassed (straight BT.709 limited range: cardcal.py)"""
        for r in (0xF6BE, 0xF6BF): self.wr(r, 0x11 if off else 0x00)


def fmt(t):
    if t is None: return "HDMI input: no signal"
    return (f"HDMI input: {t['width']}x{t['height']} ({t['htotal']}x{t['vtotal']}) @ {t['hz']:.3f} Hz on the card's clock, "
            f"{t['clock_mhz']:.3f} MHz -> source ~{t['n64_hz']:.3f} Hz (card +{CARD_PPM} ppm taken off)")


def main():
    c = Card()
    try:
        cmd = sys.argv[1] if len(sys.argv) > 1 else "timing"
        if cmd == "timing": print(fmt(c.timing()))
        elif cmd == "native": c.native(sys.argv[2] == "on"); print(f"horizontal scaler {c.rd(HSCALE):#04x}")
        elif cmd == "processing": c.processing(sys.argv[2] == "off"); print(f"luma/chroma processing {c.rd(0xF6BE):#04x} {c.rd(0xF6BF):#04x}")
        elif cmd == "regs":
            for a, what in REGS.items(): print(f"{a:#06x} = {c.rd(a):#04x}  {what}")
        else: raise SystemExit(__doc__)
    finally:
        c.close()


if __name__ == "__main__":
    main()
