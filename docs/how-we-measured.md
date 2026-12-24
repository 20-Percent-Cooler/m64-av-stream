# How each finding was reached

The timing check in [verify-240p.md](verify-240p.md) needs only a console, a card and any 240p program. The other
findings used test pictures and test sounds that we played through our own N64 film-player ROM, which is not part
of this repository. Any way of putting a known still picture and known tones on the N64 will do (a test ROM, a
homebrew player). This page says what each test needs.

## The name that triggers the stream

The name `MR AV Adapter` (the 13 bytes of the EDID monitor name) was found while studying the console's behaviour
and confirmed with a capture card. It is easy to confirm: name the card with `tools/cardname.py`, restart the
console, and `tools/cardctl.py timing` plus a grab show the raw stream; with the card's own name the console sends a
normal picture. Only the name is changed; the card's own manufacturer, product code and the rest of its EDID stay
as they were.

## Uncompressed capture

First grabs went through ffmpeg on macOS and every data byte carried about +-15 of noise, with patterns four
samples wide. Cause: ffmpeg had the card's 4:2:0 format. With `tools/rawgrab` (4:2:2, `yuvs`) a white test picture
gave 75,263 white samples all exactly 255 and every empty slot exactly 0. If your grabs are noisy, check the format
first.

## What each card mode delivers (0xF030)

`tools/fit/modeprobe.py F030=00 F030=02 F030=04 F030=06 ...` on a still picture of flat colour bars: the most common
byte quadruples show which HDMI byte lands where. Needs: a still picture with a few known flat colours.

## The Y gain of 0xF6B0

With 0xF6B0 = 0x01 the header's constant byte 0x80 read 186 and bright values clipped; `tools/gainprobe.py F6B0=00`
shows it return to 128. Found because the right sound channel's high byte only fitted "value x 186 / 128, capped".

## Sound layout

Black picture, one channel at a time, a 30 Hz triangle at 0.9 of full scale (slow enough that the high byte moves
by at most 1 between samples): `tools/fit/soundbytes.py 500 out.npy` collects A green, A blue, A red of every sound
entry. Right = A green : A blue read +-29,490 with steps of 73 or 74. The left high byte is pixel B's blue: a grab
in card mode 06 00 (`modegrab.py x.raw 40 06 00`) shows it as isolated bytes moving by at most 1 (range -116..115).
Then a 400 Hz sine at half scale fitted a pure sine to the rounding limit. Needs: a way to play those tones.

## Sync flags

`modegrab.py flags.raw 40 06 00` gives the exact flag bytes without positions; `modegrab.py conv.raw 60 00 04` gives
positions with the flags as levels; `tools/syncmap.py conv.raw` and `tools/verify240p.py` print the line layouts.
For 480i, the same on a 480i picture (`syncmap.py conv.raw 525`). Needs: nothing special.

## The card's colour conversion and the colour table

A still picture with many colours, grabbed twice: `modegrab.py exact.raw 30 00 00` and
`modegrab.py conv.raw 30 00 04`. `tools/fit/fitconv.py exact.raw conv.raw` searches the integer formula;
`tools/mklut.py` builds the table from it; `tools/fit/checklut.py exact.raw conv.raw` scores the table. The search
is local: another starting point ends one unit away in a few numbers with a slightly lower score, so the last unit
of each coefficient is not pinned. Green and red were also checked sample by sample against a tag-mode grab
(green 100 %, red 99.6 % exact with an earlier table). Needs: a still, colourful picture.

## Frame length and the header

`tools/hdrbytes.py tag.raw` and `tools/verify240p.py --tag tag.raw` on a tag-mode grab. `tools/hdrlog.py 1200
out.npz` logs header positions live; it showed that the capture repeats a frame a few times a second (each repeat
moves the header by -609 samples, one HDMI frame's worth against the N64 frame) and that headers in the top rows
of an HDMI frame are erratic: there the six entries come one by one, with picture entries between them.
