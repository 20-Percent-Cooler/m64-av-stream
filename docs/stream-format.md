# The stream format

Measured 2026-12-19/20 on a ModRetro M64, firmware 1.27.4 (beta), NTSC, through an MS2131 capture card in
pass-through. "Measured" below means counted in captured data; the checks are listed at the end.

## Carrier

An ordinary HDMI signal: 1920x1080 active, 2200x1125 total, 148.5 MHz pixel clock, 60 Hz (we read 59.99-60.00 Hz
from the card's timing registers with the console's Low Latency setting off). The N64 inside runs at its own rate
(about 59.82 Hz in 240p), so the amount of N64 data per HDMI frame varies slightly from frame to frame.

## Entries

Pixels are used in pairs: the pixel at an even column (A) and its right neighbour (B) form one **entry**. A frame
has 960 x 1080 = 1,036,800 entry slots.

| byte | holds |
|---|---|
| A green, A blue, A red | the entry's data |
| B red | the **tag** |
| B blue | sync flags (picture entries) or data (sound entries) |
| B green | 0, except 0x80 in the first header entry |

| tag (B red) | entry |
|---|---|
| 0x00 | nothing (all six bytes are 0) |
| 0x80 | picture sample |
| 0xC0 | sound sample |
| 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA8 | frame header: six entries in a row, once per N64 frame (per field in 480i) |

### One entry, byte by byte

    HDMI pixel A (even column)            HDMI pixel B (odd column)
    +---------+---------+---------+       +---------+---------+---------+
    |  red    |  green  |  blue   |       |  red    |  green  |  blue   |
    +---------+---------+---------+       +---------+---------+---------+
      data      data      data              TAG       0 *       flags / data

    picture:  A = red, green, blue of one N64 sample (7 bits each)      B red = 0x80, B blue = sync flags
    sound:    A green:A blue = right sample, A red = left low byte      B red = 0xC0, B blue = left high byte
    header:   A = 00 00 00 (last of the six: green 0C, red 04)          B red = 0xA0..0xA8   (* B green = 0x80 in the first)
    nothing:  all six bytes 00

## How entries are packed into the HDMI frame

Entries are written into the active picture in raster order: left to right along a row of 960 slots, then the next
row. The HDMI rows and columns mean nothing to the N64 picture; an N64 line of 773 samples is spread over about six
bursts on several HDMI rows.

- **Bursts.** Entries come in unbroken runs of **127 or 128** slots (in one frame: 752 runs of 127, 751 of 128),
  with empty slots between runs. About 1,535 runs per HDMI frame. From the start of one run to the start of the
  next is 623 to 652 slots through most of the frame (median 643), so roughly one slot in five is used.
- **What is in a run.** A run is **128 picture entries, or 126 picture entries and one sound entry** (127 slots).
  In one frame, below the top rows: 737 runs of 128 with no sound entry, 740 runs of 127 with one, and 18
  exceptions (9 runs of 127 with none, 9 runs of 128 with one). The run that carries the header was 134 slots:
  the six header entries and 128 picture entries.
- **When a run is sent.** Counting blanking too (1,100 slot-times a row), the time from one run's start to the
  next clusters at 768-769 and at 781-782 slot-times. A picture sample arrives every 6.105 slot-times, so those
  are the times 126 and 128 samples take: a run goes out when its samples have arrived. A run that would start
  during HDMI horizontal blanking starts early in the next row instead: the first tenth of a row holds 324 of
  1,496 run starts, each other tenth about 130.
- **Rows are no boundary.** A run that reaches the end of an HDMI row continues at the start of the next row
  (181 of 1,535 runs in one frame).
- **Sound entries sit inside the runs.** A sound entry takes one slot of a run, at any position in it (offsets 0 to
  126 seen); the picture entries before and after it are consecutive N64 samples. There is one about every 1,270
  or 1,410 slots.
- **Top of the frame.** The first dozen rows hold longer runs (255, 510, 765, 1,020 and up to about 1,900 slots):
  what the N64 produced during the HDMI vertical blanking, sent in one go. About 11,700 of a frame's 202,690
  picture entries are in the first 20 rows.
- **The header** is six consecutive slots at the start of a run.
- **Order is time order.** Reading the tagged entries in raster order, frame after frame, gives the N64's samples
  in the order it produced them; nothing is repeated or reordered. (While a header sits in the top rows its
  position against the picture samples jumps about; we did not work out why, and do not rely on headers.)
- **Per HDMI frame:** about 202,690 picture entries, 799 or 800 sound entries, 6 header entries: 19.6 % of the
  slots. The picture count varies by a few hundred from frame to frame, because the N64 runs at its own rate.

Why a sound entry costs two picture entries of its run we do not know. How the data queued during HDMI vertical
blanking is shared out over the top rows we did not work out either.

Example from a grab in the card's tag mode, which shows four of the six bytes: (A green, A red, B green, tag).
These picture samples were black, so their data bytes are 00:

    start of a run:   [00 00 00 00] [00 00 00 00] [00 00 00 80] [00 00 00 80] [00 00 00 80] [00 00 00 80]
    a sound entry:    [00 00 00 80] [00 00 00 80] [00 00 00 80] [F1 F1 00 C0] [00 00 00 80] [00 00 00 80] [00 00 00 80]

## Picture sample (tag 0x80)

| byte | holds |
|---|---|
| A red, A green, A blue | 7-bit colour in the upper bits (values are always even) |
| B blue | sync flags |

| flag bit | meaning | how it shows |
|---|---|---|
| 0 | field | never set in 240p; in 480i set for one whole field, clear for the next |
| 1 | vertical blanking | set on whole lines; clear on lines 30-245 after vertical sync starts: a fixed window of the console, not the program's (see "Where the flags come from") |
| 2 | horizontal blanking | set on the 133 samples of a line outside a fixed 640 (samples 114-753), not the program's window |
| 3 | vertical sync | three lines |
| 4 | horizontal sync | 58 samples a line |
| 5 | burst gate (or clamp) | 34 samples, starting 4 after horizontal sync ends; absent in the 12 lines around vertical sync (240p: lines 259-262 and 0-7) |
| 6 | composite sync | with horizontal sync; in vertical sync lines the whole line except a 58-sample serration |
| 7 | never seen set | |

This is the Nintendo 64's digital video bus (7-bit RGB plus sync signals) passed on sample by sample.

### Where the flags come from

We changed the N64's video registers from a test program while watching the flags (240p, one console). Lines are
counted from the start of vertical sync, samples from the start of horizontal sync.

| register changed | picture | sync and burst gate flags | blanking flags |
|---|---|---|---|
| none (V_VIDEO 0x023-0x203, V_BURST 0x00E-0x204, V_SYNC 0x20D, H_VIDEO 0x06C-0x2EC, BURST 0x03E52239) | lines 18-257 | horizontal sync 58 samples, burst gate 34 samples from sample 62, on lines 8-258 | vertical clear on lines 30-245; horizontal clear on 640 samples |
| V_VIDEO = 0x050-0x190 | moves to lines 41-200 (content 23 lines lower) | unchanged | unchanged |
| V_BURST = 0x040-0x180 | unchanged | burst gate on lines 33-192 | unchanged |
| V_SYNC = 0x271 (313 lines a field) | unchanged | unchanged | unchanged |
| V_SYNC = 0x1F3 (250 lines a field) | unchanged | burst gate on lines 8-248 | unchanged |
| H_VIDEO = 0x0C8-0x280 | the test screen's content, on samples 146-717 before, is cut to 228-621 | unchanged | unchanged: flag value 04 counted 8,815 times a frame before and after |
| BURST = 0x03E53050 (sync width 0x50, burst width 0x30) | unchanged | horizontal sync 81 samples, burst gate 48 samples from sample 62 (the two overlap for 19) | unchanged in position |

So the sync and burst gate flags are the N64's own signals: they follow the program's registers as on a real
console. The two blanking flags are not: vertical blanking is clear on lines 30-245 and horizontal blanking on 640
samples of each line whatever the program sets and however long the field is. That fixed window is 640 x 216
samples, and 640 x 3 = 1920, 216 x 5 = 1080, so our guess is that the blanking flags mark the area the console's
own 1080p output shows. We have not tested that guess. Not tried: the console's menu settings, a PAL console.

### A line: 773 samples

Counted from the start of horizontal sync, in the picture area of a 240p frame (flag values in hex):

| samples | flags | what |
|---|---|---|
| 58 | 54 | horizontal sync |
| 4 | 04 | |
| 34 | 24 | burst gate |
| 18 | 04 | |
| 640 | 00 | visible picture |
| 19 | 04 | |

### A 240p frame: 263 lines, 203,299 samples

Lines counted from the first vertical sync line. The vertical blanking flag is clear on lines 30-245 whatever the
program does (see "Where the flags come from"); the burst gate lines are those of our test program's V_BURST
setting, which is the usual NTSC one.

| lines | what | flags along the line |
|---|---|---|
| 0-2 | vertical sync | 5E x58, 4E x56, 4A x601, 0A/0E x58 (the serration) |
| 3-7 | blanking, no burst gate | 56 x58, 06 x56, 02 x640, 06 x19 |
| 8-29 | blanking | 56 x58, 06 x4, 26 x34, 06 x18, 02 x640, 06 x19 |
| 30-245 | picture | 54 x58, 04 x4, 24 x34, 04 x18, 00 x640, 04 x19 |
| 246-258 | blanking | as 8-29 |
| 259-262 | blanking, no burst gate | as 3-7 |

263 x 773 = 203,299 picture samples per N64 frame. At 12.16 million samples a second that is the N64's video
clock divided by four.

### 480i

A field is 262.5 lines: the gaps between vertical sync starts alternate between 263 and 262 lines of 773 samples
(202,912.5 samples a field on average). In the three lines before and after vertical sync, composite sync has
29-sample equalising pulses at half-line spacing, and the vertical sync lines are serrated at half lines. On one
field vertical sync starts in the middle of a line. Flag bit 0 tells the fields apart. 240p has none of this.

In its 640x480 mode our test program draws picture on 240 lines of each field (lines 18-257 after the start of
vertical sync; 17-256 in the other field), but the vertical blanking flag is clear only on lines 30-245 (29-244),
as in 240p. So 12 lines at each end of a field carry picture samples with the vertical blanking flag set. The
flag-coloured screenshot below shows them: picture between the teal porches at the top and bottom.

#### 480i line by line

Measured on both fields of a converting-mode grab of the 640x480 test picture (`tools/linemap.py`). Lines are
counted from a vertical sync that starts at the start of a line; a frame is 525 lines and then repeats. Sample
numbers count from the start of horizontal sync. "Normal line" = 58 samples of horizontal sync with composite
sync, then the 34-sample burst gate 4 samples later.

| lines | what they carry |
|---|---|
| 0-2 | vertical sync. Composite sync stays on for the whole line except two 58-sample serrations: samples 328-385 and 715-772 (the last 58 samples of each half line). Horizontal sync flag on samples 0-57 as always |
| 3-5 | equalising: composite sync only on samples 0-28 and 386-414 (29 samples each); the horizontal sync flag still lasts 58 samples. No burst gate |
| 6-7 | normal sync, no burst gate |
| 8-29 | normal lines, vertical blanking flag set |
| 30-245 | normal lines, vertical blanking flag clear: 216 picture lines |
| 246-258 | normal lines, vertical blanking flag set |
| 259 | normal sync, no burst gate, plus the first equalising pulse at samples 386-414 |
| 260-261 | equalising, as lines 3-5 |
| 262 | first half equalising; **vertical sync starts at sample 386**, with its serration on samples 715-772 |
| 263-264 | vertical sync, as lines 0-2 |
| 265 | vertical sync until sample 386 (serration on 328-385), then an equalising pulse on 386-414 |
| 266-267 | equalising |
| 268 | equalising pulse at the line start only |
| 269 | normal sync, no burst gate |
| 270-291 | normal lines, vertical blanking flag set |
| 292-507 | normal lines, vertical blanking flag clear: 216 picture lines |
| 508-520 | normal lines, vertical blanking flag set |
| 521 | normal sync, no burst gate |
| 522-524 | equalising |

So each vertical sync is 6 half lines long, with 6 equalising half lines before it and 6 after; one field's
vertical sync starts at a line start and the other's half a line later, which puts the second field's picture
lines 262.5 lines after the first's. The field flag (bit 0) changes at the start of vertical sync and is set
during the field whose vertical sync starts at a line start. In 240p the same structure has no equalising pulses
and one serration per line (the last 58 samples).

Limits: one console, one program, NTSC, firmware 1.27.4. The grab was in converting mode, where each flags byte is
seen as one of about a dozen levels, not bit by bit; the flag names above come from matching those levels to
exact pass-through grabs of the same picture, not from an exact grab of every line.

### Which picture columns the console shows

With a ruler pattern (each column carrying its own number) in a 640-wide framebuffer at the usual 640-sample
window: framebuffer column p arrives at sample p + 112, and the stream carries picture only for columns
**10-634**; the first 10 and last 5 columns are black, although the horizontal blanking flag is clear for all
640. A real Nintendo 64 running the same program, read through an HDMI mod's 640-wide output, showed columns up
to **635** (last 4 black); its left edge could not be read there (the mod's window starts at column 7). So
neither console shows all 640 columns, and the two differ by a column on the right.

## Screenshots

Made with `tools/avview4.py` from half-second grabs of a colour test pattern (bars, a diagonal ramp, noise patches;
the 480i one also has a block of one-line black and white stripes). The text in the top left corner is our test
program's time display; the two traces at the bottom are the sound channels.

| | 240p | 480i |
|---|---|---|
| decoded picture | ![240p decoded](img/colors240-decoded.png) | ![480i decoded](img/colors480i-decoded.png) |
| whole 773-sample line, all 263 lines of a field, coloured by sync flags (`--flags`) | ![240p flags](img/colors240-full-line-flags.png) | ![480i flags](img/colors480i-full-line-flags.png) |

Flag colours: blue = horizontal sync, yellow = burst gate, grey = horizontal blanking, dark teal = vertical
blanking, lighter teal = both blankings, red = vertical sync, magenta = vertical and horizontal sync together,
light blue = the half-line pulses of 480i. The viewer works in the card's converting mode, where the flags byte
arrives only coarsely (see `capture-card.md`), so neighbouring values share a colour: horizontal sync covers 54,
56 and 4E; "both blankings" covers 06 and, in the vertical sync lines, 0A / 0E. The exact values are in the tables
above, measured in pass-through.

The 240p pattern sits in a letterbox because the film player was streaming a 640x240 picture in its wide layout.

![raw HDMI detail](img/raw-hdmi-detail-240p.png)

A 160x90-pixel piece of one raw HDMI frame (240p pattern), enlarged 8 times. Each lit pixel is pixel A of an
entry, in its true colour: runs of picture samples in the bar colours (the dark runs with orange pixels are most
likely the time display), with single odd-coloured pixels inside them that are sound entries. Black stretches inside
a run are black picture samples (blanking). Pixel B of each pair shows only its green byte, because the
card mode used for this grab does not deliver B's red and blue; in a picture entry B's green is 0, so B looks
black here. On a real display B would show its tag and flags as red and blue.

## Sound sample (tag 0xC0)

One 16-bit two's-complement stereo sample per entry:

| channel | high byte | low byte |
|---|---|---|
| right | A green | A blue |
| left | B blue | A red |

About 799.4 entries per HDMI frame with our test program, i.e. about 47,962 samples a second. With a silent or
stalled sound output we saw fewer entries, so entries seem to be sent only when the N64 puts out sound; that was
not studied.

## Frame header

Six entries in a row, tags A0 A1 A2 A3 A4 A8. Data bytes are 0 in the first five (the first also has B green =
0x80); the last has A green = 0x0C and A red = 0x04. Identical in 240p and 480i, so the video mode is not announced
here. The header is not an exact frame mark: it is sent at the start of the first burst after the N64 frame begins,
0 to 127 samples late, in a pattern that repeats every 5 frames in 240p (gaps between headers of 203,324 four
times, then 203,198). The sync flags are the exact reference.

## How each statement was checked

| statement | check |
|---|---|
| tags and empty slots | white, black and colour-bar test pictures, uncompressed capture: every byte outside entries is exactly 0 |
| 773 samples a line | 7,384 of 7,386 gaps between horizontal sync starts in a 30-frame grab; live, 935,789 of 935,867 lines over 60 s in 480i (the rest are where the capture lost a frame) |
| 263 lines, 203,299 samples | 27 of 27 gaps between vertical sync starts = 263 lines; mean of 35 header gaps in a row = 203,299.03 +- 3.6 |
| flag values | exact bytes in card mode 6 (only B blue delivered), positions from the converting mode |
| sound layout | one channel at a time: a 30 Hz triangle at 0.9 full scale reads +-29,490 with steps of 73 or 74; a 400 Hz sine fits to the rounding limit |
| 480i | a 60-field film: field lengths 263 / 262, weave order chosen by the smoother picture |
