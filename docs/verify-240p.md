# Checking the 240p timings yourself

What we measured and want confirmed, for an NTSC console showing a 240p picture:

| quantity | our value |
|---|---|
| samples per line (start of horizontal sync to the next) | 773 |
| lines per frame (start of vertical sync to the next) | 263 |
| picture samples per N64 frame | 203,299 (= 263 x 773) |
| visible samples per line | 640, starting 114 samples after horizontal sync begins |
| horizontal sync | 58 samples |
| burst gate | 34 samples, starting 4 after horizontal sync ends |
| vertical sync | 3 lines |
| frame header | 6 entries per N64 frame: tags A0 A1 A2 A3 A4 A8, last one with data 0C 04 |
| sound entries per HDMI frame | 799-800 (program dependent) |

The lines with the vertical blanking flag clear differ: 30-245 in the output below, others in later recordings
(19-255 with GoldenEye) ([stream-format.md](stream-format.md), "Where the flags come from"). The line and frame lengths were the same in every 240p NTSC program we recorded; other programs are worth checking.

## Before you start

- **Console:** ModRetro M64, firmware 1.27.4 (beta channel) in our case; 1.27.5 gave the same lengths. Our settings: Low Latency **off** (HDMI at
  a fixed 60 Hz), overclocking on its "extreme" setting. We have not tried other settings; if your numbers differ,
  these are the first things to compare.
- **Card:** MS2130 / MS2131 chip, on a USB 3 port, HDMI straight from the console (no splitter or scaler between).
- **Card name:** the grabber looks for a capture device with "USB3.0 Capture" in its name. For another card set
  `CAPTURE_NAME="part of its name"` in the environment; run the grabber once to see the names it finds.
- **Camera permission:** macOS asks for it the first time the grabber runs (System Settings > Privacy & Security >
  Camera, for the terminal you use). Without it no device is found.
- **EDID layout:** `cardname.py` looks for the monitor-name descriptor in all four slots of the card's EDID and
  says so if the card has none, or keeps its EDID copy somewhere else than ours.
- **A quiet computer:** uncompressed 1080p60 is 249 MB a second. Close video players and other heavy programs,
  or frames are lost (the check script tolerates a few, the live viewer shows them as glitches).
- **Python:** 3.11 with `pip install -r requirements.txt`.

## Steps (macOS)

1. Connect console HDMI -> capture card -> USB 3 port. Install the Python packages (`numpy`, `hidapi`, `Pillow`)
   and build the grabber: `swiftc -O tools/rawgrab.swift -o tools/rawgrab`.
2. Name the card and restart the console with a 240p program running:

       python3 tools/cardname.py "MR AV Adapter"
       python3 tools/cardctl.py timing      # expect 1920x1080 (2200x1125) at 60 Hz

   If the timing shows a signal but the grabs below show no tags, the console did not see the name: run
   `python3 tools/cardname.py` (no argument) to print what the card serves, set the name again and restart the
   console (see `capture-card.md`).

3. Pass-through, and check the registers took. Do this **after** the console restart, and again after every later
   restart or replug: the card drops these settings when the HDMI signal comes back.

       python3 tools/rawmode.py on

4. Three short grabs, one per card mode (run from `tools/`, each puts the card back in tag mode):

       python3 modegrab.py tag.raw   120 02 00     # exact bytes + tags
       python3 modegrab.py conv.raw   60 00 04     # card converts: sync flags visible with positions
       python3 modegrab.py flags.raw  40 06 00     # exact sync flag bytes only

   A grab is 4.1 MB a frame. Close other heavy programs: a busy computer loses frames.
5. Print the numbers:

       python3 verify240p.py --tag tag.raw --conv conv.raw --flags flags.raw

## What the output should look like

From our own grabs (shortened):

    tag bytes seen: 00 80 A0 A1 A2 A3 A4 A8 C0
    frame headers: 116 | header entries: [00 00 80 A0] [00 00 00 A1] [00 00 00 A2] [00 00 00 A3] [00 00 00 A4] [0C 04 00 A8]
    N64 frame length: mean of 35 gaps in a row = 203299.03 +- 3.6 picture samples
    sound: 799.4 entries per HDMI frame -> 47962 samples/s at 60.00 frames/s

    samples between starts of horizontal sync: {324: 1, 728: 1, 773: 7384}
    lines between starts of vertical sync: {263: 27}
    mode: 240p (263 lines every field)
    line layout as level x samples, from the start of horizontal sync, for one field:
      lines   0-  2: 49x58 47x56 46x601 39x58
      lines   3-  7: 48x58 39x56 38x640 39x19
      lines   8- 29: 48x58 39x4 42x34 39x18 38x640 39x19
      lines  30-245: 47x58 38x4 42x34 38x677
      lines 246-258: 48x58 39x4 42x34 39x18 38x640 39x19
      lines 259-262: 48x58 39x56 38x640 39x19

    flag values:
      02:   27982 per frame   vertical blank
      04:    8842 per frame   horizontal blank
      24:    7333 per frame   horizontal blank, burst gate
      54:   12507 per frame   horizontal blank, horizontal sync, composite sync
      ...

Notes for reading it:

- Single gaps between frame headers vary (203,198 / 203,324 / 203,326) because the header is sent up to 127 samples
  late; the mean over many gaps in a row is the frame length. A gap far from 203,299 marks a frame the capture lost.
- If the header entries read `[00 00 BA A0] ... [11 04 00 A8]` instead of `80` and `0C`, the card is not in
  pass-through (its settings were dropped when the signal came back): run `tools/rawmode.py on` and grab again.
- Versions of the script before 2026-12-23 showed one line of 772 a frame when a second controller was plugged in: the
  script took a picture sample for part of the header. The next version could still do so now and then, when the header came in
  pieces (`tools/hdrfind.py` has the rule used now). The stream has 773.
- The two odd line lengths (324, 728) are the cut line at the start of the grab and one lost frame.
- In the converting mode the flags show as levels: 38 = no flags or blanking only, 39 = vertical + horizontal
  blanking, 42 = burst gate, 47-49 = horizontal sync (49 on vertical sync lines), 46 = composite sync held through
  a vertical sync line. `--flags` gives the exact bytes.
- In 480i expect `lines between starts of vertical sync: {262: n, 263: n}` and a frame length near 202,912.5.

## Looking at it live

    python3 tools/mklut.py        # once
    python3 tools/avview4.py      # picture + sound; restores the card's mode when it exits

When done: `python3 tools/cardname.py "HDMI TO USB"` (or unplug the card) and restart the console.
