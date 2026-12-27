# The stream format

Measured 2026-12-19/20 on a ModRetro M64, firmware 1.27.4 (beta), NTSC, through an MS2131 capture card in
pass-through. "Measured" below means counted in captured data; the checks are listed at the end. Later findings carry their
date; those of 2026-12-23 after 15:00 are from firmware 1.27.5 (beta).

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
| B green | 0, except 0x80 in a header entry A0-A3 whose controller port is in use |

| tag (B red) | entry |
|---|---|
| 0x00 | nothing (all six bytes are 0) |
| 0x80 | picture sample |
| 0xC0 | sound sample |
| 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA8 | frame header: six entries, once per N64 frame (per field in 480i) |

### One entry, byte by byte

    HDMI pixel A (even column)            HDMI pixel B (odd column)
    +---------+---------+---------+       +---------+---------+---------+
    |  red    |  green  |  blue   |       |  red    |  green  |  blue   |
    +---------+---------+---------+       +---------+---------+---------+
      data      data      data              TAG       0 *       flags / data

    picture:  A = red, green, blue of one N64 sample (7 or 8 bits each) B red = 0x80, B blue = sync flags
    sound:    A green:A blue = right sample, A red = left low byte      B red = 0xC0, B blue = left high byte
    header:   A = 00 00 00 (first four: red = buttons; last: green 0C, blue 16, red 04)  B red = 0xA0..0xA8, B blue = buttons   (* B green = 0x80: controller connected)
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
- **The header** is six entries in consecutive slots at the end of a run, after its 128 units (300 of 300 headers in three recordings), except in
  the top rows of the HDMI frame, where they come in pieces with picture entries between them (see "Frame header").
- **Order is time order.** Reading the tagged entries in raster order, frame after frame, gives the N64's samples
  in the order it produced them; nothing is repeated or reordered. (The header is no exact mark in that order: see
  "Frame header".)
- **Per HDMI frame:** about 202,690 picture entries, 799 or 800 sound entries, 6 header entries: 19.6 % of the
  slots. The picture count varies by a few hundred from frame to frame, because the N64 runs at its own rate.

### The rule behind the runs (240p, worked out 2026-12-22)

With these rules `tools/exactlock.py` predicts every entry's slot from the clock alone:

- **Units.** Count a picture sample as 1 unit, a sound sample as 2 (though it takes one slot), a header entry as 0, in
  one count that never restarts. A run is always 128 units. A sound that would start on a run's last unit goes after the
  next picture sample instead, so it is never split over two runs. This explains the 126 / 128 split above.
- **When.** A run goes out when 1,536 more units (12 runs) have come in behind it, and starts 67 slots later.
- **End of the HDMI frame.** Slots carry on from row 1,079 into row 0 of the next frame, so a run can be cut in two
  there. What comes due in the blank rows waits and goes out in the top dozen rows, run after run with 0 to 21 empty
  slots between them.
- **Sound's place.** Sound sample k comes after floor(k x R + phase) picture samples. R is the picture rate divided by the
  sound rate: N x 773 / 3,094, with N the game's divider of the video clock (1,522 in the game used here).
- **A sound sample equal to the one before is left out.** In one paused game the stream lacked about 0.2 to 0.9 % of them, at times 20 to 60
  in a frame; on another game screen none of 30,920. Everything after a missing one moves up by two units. The picture
  samples are complete. The ones left out are those equal to the sample before: in a recording of a game set to mono, no two
  neighbours among 44,260 pairs were the same, where chance would give about 250, and at the holes the value a smooth curve
  predicts lies a median of 1.5 from the sample before (43.7 at other places). So repeat the last sample to fill a hole:
  nothing is lost. That count was made in mono, where both sides carry the same value; more under "Sound sample".
- **Header.** It sits at picture sample 1 to 128 of an N64 frame (173 of 173 frames).

Checked against the tags of three recordings: 98.2 %, 97.2 % and 92.6 % of the visible picture samples on exactly the
predicted slot. The last recording has many missing sounds and a capture frame lost; most misses are by a sample or two.

Example from a grab in the card's tag mode, which shows four of the six bytes: (A green, A red, B green, tag).
These picture samples were black, so their data bytes are 00:

    start of a run:   [00 00 00 00] [00 00 00 00] [00 00 00 80] [00 00 00 80] [00 00 00 80] [00 00 00 80]
    a sound entry:    [00 00 00 80] [00 00 00 80] [00 00 00 80] [F1 F1 00 C0] [00 00 00 80] [00 00 00 80] [00 00 00 80]

## Picture sample (tag 0x80)

| byte | holds |
|---|---|
| A red, A green, A blue | colour. With the M64's 7-Bit Color setting on: 7 bits, in the upper bits (values are always even). With it off: 8 bits (see below) |
| B blue | sync flags |

| flag bit | meaning | how it shows |
|---|---|---|
| 0 | field | never set in 240p; in 480i set for one whole field, clear for the next |
| 1 | vertical blanking | set on whole lines; clear on lines 30-245 after vertical sync starts in the recordings of 2026-12-20, on lines that differ by program in those of 2026-12-23 (see "Where the flags come from") |
| 2 | horizontal blanking | set on the 133 samples of a line outside 640 (samples 114-753), whatever the program's window |
| 3 | vertical sync | three lines |
| 4 | horizontal sync | 58 samples a line |
| 5 | burst gate (or clamp) | 34 samples, starting 4 after horizontal sync ends; absent in the 12 lines around vertical sync (240p: lines 259-262 and 0-7) |
| 6 | composite sync | with horizontal sync; in vertical sync lines the whole line except a 58-sample serration |
| 7 | never seen set | |

With 7-Bit Color on, this is the Nintendo 64's digital video bus (7-bit RGB plus sync signals) passed on sample by
sample. With it off, the M64 sends one more bit per colour than that bus has: in a smoothed picture (Dithering or Force
Dithering on) red and green took every value from 0 to 248, odd ones included; blue had odd values too, but we could
not read it as exactly. Without smoothing it depends on the program: Episode I Racer keeps to 32 levels per colour,
5 bits, while a film player that draws in 32-bit colour sent about 180 green and 220 red values a frame, half of them
odd. (Measured 2026-12-23, firmware 1.27.5.)

### Where the flags come from

We changed the N64's video registers from a test program while watching the flags (240p, one console, 2026-12-20). Lines are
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
samples of each line whatever the program sets and however long the field is.

**The vertical window is not always that one** (found 2026-12-23, going through all recordings again). Every recording of
2026-12-20 has it on lines 30-245 (29-244 in the other 480i field). The NTSC recordings of 2026-12-23 have it on other lines, which differ by program.
For our film player they are the picture lines the program sets; for the others we take them to be that:

| program, 2026-12-23 | vertical blanking flag clear on lines |
|---|---|
| Episode I Racer, 480i (at 00:46 still with firmware 1.27.4, and later with 1.27.5) | 17-256 of the field measured, 240 lines |
| our film player, 480i (V_VIDEO 0x023-0x203, as on 2026-12-20) | 17-256 of the field measured |
| GoldenEye, 240p | 19-255 |
| 240p Test Suite, 240p | 18-257 |

The same film player shows both, and Racer's first recording was made before the firmware update, so neither the program nor
that update explains it. A setting in the console's menu may be the cause; we did not note which ones differed.
216 lines x 5 = 1080, so the window of 2026-12-20 may be the area the console's own 1080p output showed at that setting (a guess).
A decoder should not take the picture area from this flag; the sync flags were the same in both.
The horizontal flag was clear on the same 640 samples on both days.

### A line: 773 samples

773 samples between sync starts in every NTSC program we recorded: in 85 frames of Racer in 480i, all 22,289 lines.
The N64's line is 3,094 video clocks, which at four clocks a sample would be 773.5. The line does last all 3,094: the sound shows
it. Counted in picture samples, sounds come every 253.586 samples (our test program) and 551.892 (Racer, GoldenEye); at 3,094 / 773 clocks a sample
that is 1,015.00 and 2,209.00 clocks, whole numbers as the console's sound divider needs, while four clocks a sample would give 1,014.34 and
2,207.57. So the last two clocks of each line bring no sample.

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

Lines counted from the first vertical sync line, in a recording of 2026-12-20. The vertical blanking flag is clear on lines
30-245 there, on other lines in later recordings (see "Where the flags come from"); the burst gate lines are those of our test program's V_BURST
setting, which is the usual NTSC one.

| lines | what | flags along the line |
|---|---|---|
| 0-2 | vertical sync | 5E x58, 4E x56, 4A x601, 0A/0E x58 (the serration) |
| 3-7 | blanking, no burst gate | 56 x58, 06 x56, 02 x640, 06 x19 |
| 8-29 | blanking | 56 x58, 06 x4, 26 x34, 06 x18, 02 x640, 06 x19 |
| 30-245 | picture | 54 x58, 04 x4, 24 x34, 04 x18, 00 x640, 04 x19 |
| 246-258 | blanking | as 8-29 |
| 259-262 | blanking, no burst gate | as 3-7 |

263 x 773 = 203,299 picture samples per N64 frame, 59.826 frames and 12.163 million samples a second (48.681812 MHz x 773 / 3,094).

### 480i

A field is 262.5 lines: the gaps between vertical sync starts alternate between 263 and 262 lines of 773 samples
(202,912.5 samples a field on average). In the three lines before and after vertical sync, composite sync has
29-sample equalising pulses at half-line spacing, and the vertical sync lines are serrated at half lines. On one
field vertical sync starts in the middle of a line. Flag bit 0 tells the fields apart. 240p has none of this.

In its 640x480 mode our test program draws picture on 240 lines of each field (lines 18-257 after the start of
vertical sync; 17-256 in the other field), but on 2026-12-20 the vertical blanking flag was clear only on lines 30-245
(29-244), as in 240p. So in these recordings 12 lines at each end of a field carry picture samples with the vertical blanking flag set. The
flag-coloured screenshot below shows them: picture between the teal porches at the top and bottom.

#### 480i line by line

Measured on both fields of a converting-mode grab of the 640x480 test picture (`tools/linemap.py`, 2026-12-20; on
2026-12-23 the vertical blanking flag was clear on all 240 picture lines of a field). Lines are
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

### PAL

Two European games on the same console, 2026-12-23: **794 samples a line, 313 lines** a field in a progressive picture (14,749 lines of a
60-frame recording; one line start a field, in vertical sync, does not show in the card's converting mode), so 248,522 samples a
field. Entries, tags, sound layout and flag levels are as in NTSC. The line is 3,178 clocks of the PAL video clock
(49.656530 MHz), again two short of a whole number of four-clock samples (794.5). The rate this gives is 49.92 fields a second.
Sounds came every 2,253.00 clocks, 22,040 a second. We did not map the lines one by one.

### Scene changes

A game can change its video timing between scenes. Episode I Racer sends, for 0.2 to 1.6 s at a scene change, a
repeating pattern of vertical syncs 2, 2, 2, 2 and 260 lines apart, then normal 480i again. It is in the stream itself, not a capture fault: a
decoder should wait for whole fields.

### A known picture compared dot by dot

The monoscope of the 240p Test Suite (240p, 320 wide), with the console's Dithering and Force Dithering off, was compared
with the picture file it is made from (2026-12-23, red and green): **0 of 153,600 samples differ**. Two things have to be allowed
for. The first 8 and last 7 of the 640 samples are blank on every line. And sample s shows picture column (s x 513) >> 10, not
s / 2, because the program sets its horizontal scale to 0x201 instead of 0x200.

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

About 799.4 entries per HDMI frame with our test program, i.e. about 47,962 samples a second.
**A sample equal to the one before it is not sent** (2026-12-23), so silence sends nothing at all. It isn't about zero: a test
sound that stood at 5000, -3000, 257 and 0 for one second each sent every value once and then nothing for 1.001 s. "No
sound entry" means "unchanged", so a decoder has to hold the last value, not go to 0. In a 10 s recording of a silent screen (600 captured frames, 566 of them different) there was no sound
entry, no unknown tag and no empty slot with data in it, only picture entries and the frame header; two shorter
recordings in the card modes that show the other bytes had nothing else that came and went either. So there is no
"still here" mark for the sound, and silence is not a lost signal. What does prove the signal is the picture entries: every line brings its sync and
blanking marks, even when the screen is black. In quiet passages the gaps between sound entries are whole multiples of the normal
spacing (551.9 picture samples at 22 kHz), so the sound's beat runs on unsent. With a sound that moved only every 60 samples, all
entries were 60 spacings apart: that is not a new sound rate. A decoder gets the length of a pause by
counting picture samples, which never stop, and repeats the last value for that long. HDMI info packets are not
covered by this: the capture card may not pass them all on.

## Frame header

Six entries, tags A0 A1 A2 A3 A4 A8 (all six bytes read with `tools/hdrdump.py`, 2026-12-22, a game in 240p):

| tag | A green | A blue | A red | B green | B blue |
|---|---|---|---|---|---|
| A0 | 00 | 00 | **buttons 2** | **80 or 00** | **buttons 1** |
| A1, A2, A3 | 00 | 00 | **buttons 2** | **80 or 00** | **buttons 1** |
| A4 | 00 | **00 or 01** | 00 | 00 | 00 |
| A8 | **0C** | **16** | **04** | 00 | 00 |

- **A0 carries the buttons of controller 1**, live, in the N64 controller's own bit order (2026-12-22, one button at a time,
  `tools/headrec.py`). B blue: A 80, B 40, Z 20, Start 10, D-pad up 08, down 04, left 02, right 01. A red: L 20, R 10, C-up 08,
  C-down 04, C-left 02, C-right 01, and 80 with
  L + R + Start, which an N64 controller reports in place of Start. **A1 is controller 2**, with the
  same bits: all 14 buttons checked one at a time on port 2. **A2 is controller 3 and A3 controller 4**: a wired
  controller moved from port 2 to 3 to 4 showed up in A1, A2 and A3 in turn, with the same bits; on ports
  3 and 4 every button was seen, the D-pad direction only for up on port 3.
- **The stick is not in the entries.** On port 2 it was held in all four directions and half way right while all six bytes of the
  entries were read in three card modes (6 captured frames per position and mode): no header byte, tag, flag or empty slot
  differed from the stick at rest. No sound entries were being sent at the time. The two HDMI info
  packets the capture card keeps (picture format, audio format) did not change with that stick either. The card may ignore packets of
  other kinds, so those are not ruled out.
- **A4's A blue = 01 while the controls are handed over.** Holding L + R + Z + Start for about 1 second turns it on, and holding
  them for 1 second again turns it off. It changes while they are still held, 1.01 to 1.02 s after the press (five holds, read frame by frame),
  and only once per hold (tried up to 3.5 s). While it is on, neither the game nor the console's own
  menu reacts to the buttons, but A0 still carries them: presumably for the AV adapter to use. Opening the console's own menu (Start + Z)
  does not set it.
  It works from a wired and from a wireless controller in port 1. From port 2 (wired) it
  did not, in four tries of 0.7 to 1.3 s. The buttons keep
  their bits in this state, and the stick is not sent either: with a still picture, no value anywhere in the frame, picture entries
  included, followed it (port 2, four directions; on port 1 the header and everything outside the picture). In the card's converting mode 01 and 00 read the same here, so the mark needs one of the exact modes.
- **A8 is the N64's line length.** A green and A blue as one 16-bit number (the order the right sound
  sample uses) are 0x0C16 = 3,094: the video clocks in an NTSC line (the N64's horizontal sync register holds 3,093,
  one less). A red = 4 is then the clocks per picture sample. 3,094 / 4 = 773.5, and the stream carries 773 samples a
  line. With 48.681812 MHz / 3,094 / 263 the frame rate is 59.826 Hz (measured: 59.82). A PAL
  game confirms it: all 25 of its headers checked read what 0C 6A = 3,178, the clocks of a PAL line, must give in the card's converting mode
  (that mode can't tell 6A from 6B). Whether it follows the program's register or just the TV system is not known.
- **B green = 80 means "a controller is connected"** in A0 to A3: when a wired controller was moved from port 2 to 3 to 4,
  the 80 went from A1 to A2 to A3, and it went off when the controller was unplugged.
- **The header has room to spare.** All six bytes of every entry are readable, and 14 of the 36 have never been anything but 00, among them
  A green and A blue of A0 to A3: two free bytes for each controller.
- The zeros are not sound: they stay 0 while sound entries carry loud and quiet sound.
- A blue and B blue were not read in 480i.

The six are not always next to each other: in the top rows of an HDMI frame, where the console catches up after
vertical blanking, they come one by one or a few at a time with picture entries between them. None went missing in 1,790 headers.
Each piece still sits where a run ends, so the distance between two pieces is a whole number of runs of 128 units (picture 1, sound 2,
header 0). In 64 headers recorded around the start of a field in 480i, one was spread over 3,461 picture entries, 27 runs. `tools/hdrfind.py`
finds the entries that way, from the last one back, with or without controllers plugged in: every line in those recordings then has 773 samples.

A decoder that expects them in one piece can take a lone one for a sync mark. In 480i that happens at regular times: the N64 sends 59.94
fields a second and HDMI 60 frames, so every 16.7 s the start of a field passes through those top rows. Our viewer broke a few fields each time until
2026-12-23; with that fixed, three long stretches of 480i play (795 s) and about 270 s of a 240p game had none.

The header is not an exact frame mark: it is sent at the end of the run in which the N64 frame begins,
0 to 127 samples late, in a pattern that repeats every 5 frames in 240p (gaps between headers of 203,324 four
times, then 203,198). The sync flags are the exact reference.

## How each statement was checked

| statement | check |
|---|---|
| tags and empty slots | white, black and colour-bar test pictures, uncompressed capture: every byte outside entries is exactly 0 |
| 773 samples a line | all 22,289 lines of a 480i game (85 frames, 2026-12-23); 7,384 of 7,386 gaps between horizontal sync starts in a 30-frame grab; live, 935,789 of 935,867 lines over 60 s in 480i (the rest are where the capture lost a frame) |
| 263 lines, 203,299 samples | 27 of 27 gaps between vertical sync starts = 263 lines; mean of 35 header gaps in a row = 203,299.03 +- 3.6 |
| flag values | exact bytes in card mode 6 (only B blue delivered), positions from the converting mode |
| sound layout | one channel at a time: a 30 Hz triangle at 0.9 full scale reads +-29,490 with steps of 73 or 74; a 400 Hz sine fits to the rounding limit |
| 480i | a 60-field film: field lengths 263 / 262, weave order chosen by the smoother picture |
