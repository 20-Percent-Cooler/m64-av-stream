# The capture card: MS2130 / MS2131 and its registers

The card we used is sold as "USB3.0 Capture" and holds a MacroSilicon **MS2131** (USB ID 345F:2131). The MS2130
is the same family. The chip's memory and registers can be read and written over its USB HID interface, with no
special driver: that is what lets a 10-dollar card deliver the HDMI bytes untouched.

## Talking to the chip

HID feature reports of 9 bytes, 16-bit big-endian address (`tools/cardctl.py`):

| report | bytes | does |
|---|---|---|
| read | `00 B5 hi lo 00 00 00 00 00`, then get the feature report | returns 4 bytes from the address |
| write | `00 B6 hi lo value 00 00 00 00` | writes one byte |

Everything below is written to the chip's memory only. Unplugging the card restores its own settings; nothing here
touches its flash.

## Step 1: make the console send the raw stream

The console decides from the sink's EDID: block 0 must contain a display descriptor with tag 0xFC (monitor name)
whose 13 text bytes are exactly `MR AV Adapter`. Manufacturer, product code and the rest are not checked. This was
found while studying the console's behaviour and confirmed with this card: only the name is changed, the card's own
EDID is otherwise left as it is.

The card keeps its EDID in two places: a copy at 0x1C3A (name text at 0x1C99) and the memory the HDMI source
actually reads, at 0xF900, which is only reachable while 0xF062 = 0x80 and bit 3 of 0xF063 is clear.
`tools/cardname.py "MR AV Adapter"` writes the name and the EDID checksum to both. Then restart the console with
the cable connected. `tools/cardname.py "HDMI TO USB"` (or a replug) puts the old name back.

**Check the name before each console start.** Run `tools/cardname.py` with no argument: it prints both copies. With
a monitor on the card's HDMI loop-out we found the memory the console reads holding the monitor's own name again
some minutes after we had set ours (the copy at 0x1C3A still had ours), and the console started in its normal HDMI
mode with a picture on the monitor. Setting the name again and restarting the console worked. We did not find out
what makes the card reload it; if it keeps happening, start the console with the loop-out monitor off or unplugged
(not tried).

With a capture card the name alone is enough: the card answers nothing beyond its EDID, and the console sends the
stream.

**Don't ask the card much while it captures.** Reading its registers over HID every two seconds cost lines: 78 wrong lines and 23
broken fields in 20 s, against 29 and 1 without (2026-12-23).

`tools/cardctl.py timing` shows what the card receives. Expect 1920x1080 (2200x1125), about 148.5 MHz, 60 Hz.

## Step 2: pass-through

`tools/rawmode.py on` writes these and prints what each reads back. **Run it again every time the HDMI signal
comes back** (console restart, cable replug): the card then returns to its own scaler and processing settings. Seen
on our card after a console restart: 0xF6BE/0xF6BF = 0x00, 0xF65C = 0x00, 0xF65E = 0x01, 0xF600 = 0x00. In that
state the tags still read correctly but the data bytes do not (the frame header's 0x80 and 0x0C read 0xBA and 0x11),
and a grab in the converting mode does not decode at all.

| register | value | effect |
|---|---|---|
| 0xF039 | 0x00 | colour conversion off |
| 0xF030 | 0x02 | input taken as YCbCr 4:2:2 (see the table below) |
| 0xF6B0 | 0x00 | "sharpening" off. **Check this one:** with 0x01 every Y byte comes out as min(255, value x 186 / 128) |
| 0xF6BE, 0xF6BF | 0x11 | luma and chroma processing off |
| 0xF65C, 0xF65E | 0x10 | horizontal and vertical scaler 1:1 |
| 0xF600 | 0x80 | chroma interpolation off. On our card it reads back 0x81 (bit 0 stays set); the bytes are exact all the same |

`data/card-registers-F000-FFFF.hex` is the whole page 0xF000-0xFFFF as it was in our working setup, read with the
stream running. Twenty-one of its bytes are live counters and differ from read to read (F0C1 F130 F138 F139 F17E
F17F F1AC F30A F30B F30E F30F F3B4 F3B5 F3C6 F536 F538 F539 F582 F58E FC17 FC19). We have not tried writing the
dump back onto a fresh card.

## Step 3: capture the uncompressed format

The card offers two formats at every size: uncompressed 4:2:2 (`yuvs` / YUY2) and 4:2:0 (`420v` / NV12). Only the
first carries the bytes untouched; in 4:2:0 bytes are mixed with their neighbours and across row pairs.

- **macOS:** ffmpeg's avfoundation input ends up on the 4:2:0 format even with `-pixel_format uyvy422`.
  `tools/rawgrab.swift` selects `yuvs` explicitly:
  `swiftc -O tools/rawgrab.swift -o tools/rawgrab`, then `tools/rawgrab out.raw 120` (120 frames, 4,147,200 bytes
  each, byte order Y0 C0 Y1 C1 per pixel pair) or `tools/rawgrab - 0` for a pipe.
  For a quick look only (not exact):
  `ffmpeg -f avfoundation -pixel_format uyvy422 -video_size 1920x1080 -framerate 60 -i "USB3.0 Capture" -t 5 -fps_mode passthrough -c:v rawvideo out.nut`
- **Linux (not tested by us):** v4l2 lets ffmpeg choose the format, so this should give the same bytes as rawgrab:
  `ffmpeg -f v4l2 -input_format yuyv422 -video_size 1920x1080 -framerate 60 -i /dev/video0 -c:v copy -f rawvideo out.raw`
- The card must be on a USB 3 port (1080p60 uncompressed is 249 MB a second).
- A few times a second the capture hands over an exact repeat of the previous frame, and when the computer is busy
  frames are lost. The tools drop repeats (same CRC as the frame before).

## What the card delivers per pixel pair

A 4:2:2 capture has four bytes per pixel pair; the stream has six. Register 0xF030 chooses (0xF039 = 0x00):

| 0xF030 | Y0 | C0 | Y1 | C1 | use |
|---|---|---|---|---|---|
| 0x02 | A green | A red | B green | B red (tag) | exact bytes with tags: counting, timing, right sound high byte |
| 0x00, 0x04 | A green | A blue | B green | A red | exact full colour and the right sound channel, but no tags or flags (`tools/avview5.py` places the samples by counting) |
| 0x06 | A green | A blue | B green | B blue | exact green, blue and sync flags; **right sound complete, left sound's high byte** (no red, no tags) |
| 0x01, 0x03, 0x05, 0x07 | pairs doubled, values scaled | | | | not useful |

(The 0x06 row said "0, 0, 0, B blue" until 2026-12-22: wrong. The header's last entry reads 0C 16 00 00 in that mode.)

No setting we found gives all six bytes (every value of 0xF039 was tried with all eight of 0xF030). One setting gives all of them approximately: **0xF030 = 0x00 with 0xF039 = 0x04**
turns on the card's RGB to YCbCr conversion (BT.601 full range). Then Y0, C0, C1 are Y, Cb, Cr of pixel A's three
bytes and Y1 is the Y of pixel B, which mixes tag and flags:

    Y  = (1225 R + 2405 G + 467 B + 256) >> 12
    Cb = ((-690 R - 1356 G + 2049 B + 64) >> 12) + 128
    Cr = ((2048 R - 1713 G - 331 B) >> 12) + 128

(R, G, B = the red, green and blue bytes of the HDMI pixel.) For pixel B that makes Y1 = 0 for an empty slot, 38-49
for a picture entry (the value tells the sync flags apart well enough to find sync), 57-86 for a sound entry and
123 or more for a header entry whose controller port is in use (the others read 48, 49 and, for the last, always 50: find the header by that one).

The formula is fitted, not read from the chip. Against an exact full-colour grab of the same still picture it
predicts the card's bytes exactly for 98.84 % of samples; the rest are one off in one byte. With 7-bit
colours (the M64's 7-Bit Color setting on), a table (`tools/mklut.py`) can turn Y, Cb, Cr back into R, G, B: 98.3 % of
samples matched an exact grab in all three colours (about two thirds of the misses were sound entries counted as colours by that
check). 1.9 % of the possible colours share their converted value with another colour and cannot be told apart.

With 7-Bit Color off the colours have 8 bits, and about four of them share each converted value. `mklut.py 8` makes a
second table with their mean: 98-99 % of samples were within one step of an exact grab in red and green (blue not
checked), against 86-88 % with the 7-bit table. `avview4.py` picks the table by itself.

Sound bytes use all 8 bits, so sound through this mode is approximate; `tools/exactsound.py` takes it from mode 0x06
instead, finding the sound entries without tags.
