# The ModRetro M64's "AV adapter" HDMI stream, decoded

When a ModRetro M64 believes its AV adapter is plugged into the HDMI port, it stops sending a normal picture and
sends the Nintendo 64's raw digital video and sound instead, packed into the pixels of an ordinary 1080p60 HDMI
signal. This repository describes that stream as we measured it, and holds the tools to capture and decode it with
a cheap USB capture card, so that someone else can check our numbers, the 240p timings above all.

Unless the text says otherwise, everything here was measured on one console (firmware 1.27.4, beta channel, NTSC)
on 2026-12-19/20 with one capture card. Later additions (to 2026-12-23, partly with firmware 1.27.5) carry their date. No ModRetro source or firmware is included; where we are not sure, the text says so.

![The 480i test pattern decoded, with the whole line shown and coloured by sync flags](docs/img/colors480i-full-line-flags.png)

*A 480i colour test pattern decoded from the stream, whole line shown: horizontal sync (blue), burst gate
(yellow), blanking (grey and teal), vertical sync (red). More in [docs/stream-format.md](docs/stream-format.md#screenshots).*

## What we found, in short

- **Trigger.** The console treats a sink as its AV adapter when the EDID's monitor name (descriptor 0xFC) is exactly
  `MR AV Adapter`. Nothing else in the EDID is checked. A capture card whose EDID name is changed to that gets the raw
  stream. ([docs/capture-card.md](docs/capture-card.md))
- **Carrier.** Standard 1920x1080 at 60 Hz (2200x1125 total, 148.5 MHz). The pixel values are data, not a picture.
- **Entries.** Two neighbouring HDMI pixels form one entry: pixel A holds three data bytes, pixel B a tag byte (in
  red) and a flags byte (in blue). Tags: picture sample, sound sample, frame header, or nothing.
- **Picture sample.** Red, green and blue plus seven sync flags: the N64's digital video bus. 7 bits a colour with the
  M64's 7-Bit Color setting on, 8 with it off. 773 samples a line.
- **PAL.** 794 samples a line, 313 lines a field (measured with two European games on the same console).
- **240p.** 263 lines x 773 samples = **203,299 picture samples per N64 frame**, 640 of each line visible.
- **480i.** Fields of 263 and 262 lines in turn (262.5 x 773 = 202,912.5 samples a field), with half-line
  equalising pulses in the flags and a field flag. Every line of a 480i frame is listed in
  [docs/stream-format.md](docs/stream-format.md) ("480i line by line"), with the picture columns the console shows.
- **Sound sample.** One 16-bit stereo sample per entry, spread over four bytes; about 47,962 a second with the test
  program we ran, 22,038 and 31,985 with games. A sample equal to the one before it is not sent, so silence sends nothing.
- **Use of the link.** About 203,500 of the 1,036,800 entry slots of an HDMI frame carry something (19.6 %).

The full description is in [docs/stream-format.md](docs/stream-format.md). How each finding was reached, and what you would need to repeat the ones beyond timing, is in
[docs/how-we-measured.md](docs/how-we-measured.md). How to repeat the 240p measurement step
by step is in [docs/verify-240p.md](docs/verify-240p.md).

## What you need

- A ModRetro M64 (we used firmware 1.27.4) and a cartridge that shows a 240p picture.
- A USB capture card with a MacroSilicon **MS2130 or MS2131** chip (USB ID 345F:2130 / 345F:2131; ours is an MS2131
  sold as "USB3.0 Capture"), on a USB 3 port. Its registers are reachable over USB HID, which is what makes this work.
- macOS for the grabber (`tools/rawgrab.swift`, AVFoundation). The Python tools are not tied to macOS.
- Python 3.11 with `numpy`, `hidapi` (imported as `hid`) and `Pillow`; `ffplay` (from ffmpeg) for the live viewers.

## Which M64 video settings to use

Several switches in the M64's video menu change the raw stream too, at once and without a reset. Our suggestions:

| setting | like a real N64 | raw picture, for measuring | what it does to the stream |
|---|---|---|---|
| Dithering | on | off | smooths the N64's dither pattern, only in programs that ask for it (Super Mario 64 and GoldenEye do; Episode I Racer and the 240p Test Suite don't) |
| Force Dithering | off | off | the same smoothing in every program we tried |
| Anti-Aliasing | on | off | softens the edges of 3D shapes, and blends the first and last picture line with the border |
| Divot | on | off | small corrections on those same edges |
| 7-Bit Color | on | on | on: the lowest bit of each colour is cut off. Off: 8-bit colour, which shows when something smooths the picture or the program draws in 32-bit colour |
| Forced Progressive | off | off | 480i only. On: both fields carry the same lines. Episode I Racer lost half its vertical detail; other games may not (below) |
| Bilinear, Noise Filter, Deblur | either | either | not one pixel changed in our test scene |

For the smoothest colour, turn Force Dithering on and 7-Bit Color off; `avview4.py` notices and shows all 8 bits. A
program that draws in 32-bit colour (our film player does) has 8 bits by itself: there 7-Bit Color off is enough, and
Force Dithering is better left off. If
480i combing bothers you, leave Forced Progressive off and use the viewer's Film Mode (programs that draw 30 or 24 whole
pictures a second) or No Weave (60) instead.

What Forced Progressive costs should depend on how a 480i game draws. One that keeps a full 480-line picture in memory
loses every second line. One that only ever draws 240 lines at a time has little to lose. We tested one game, Episode I
Racer, which sends 480 different lines with the setting off. 240p games have no second set of lines to lose.

The effects were measured on 2026-12-23 with firmware 1.27.5 (beta, NTSC): the filters mostly in one still scene of
Super Mario 64, Forced Progressive in Episode I Racer. "Like a real N64" is our reasoning (the N64 does this smoothing
itself when a game asks for it, and its video bus is 7-bit), not a comparison with a console. We have not tested how a
real AV adapter handles these settings, nor what they do to the normal HDMI picture.

## The tools

| file | what it does |
|---|---|
| `tools/cardctl.py` | the card's registers over HID: read / write, and the HDMI input timing the card measures |
| `tools/cardname.py` | set the card's EDID monitor name (`MR AV Adapter`), in the chip's memory only |
| `tools/srcinfo.py` | **checks the setup**: card, USB link, monitor name, card mode, scaling, processing and HDMI signal, with what to do when something is wrong; `avview4.py` shows it in its window together with the stream's own numbers. It only reads |
| `tools/rawmode.py` | switch the card to pass-through (no scaling, no colour processing) |
| `tools/rawgrab.swift` | grab the card's uncompressed 4:2:2 format to a file or a pipe (ffmpeg on macOS cannot select it) |
| `tools/modegrab.py` | grab N frames in a given card mode, then put the card back |
| `tools/verify240p.py` | **print the timings from grabs**: samples per line, lines per frame, frame length, header, flags, sound rate |
| `tools/avview4.py` | live viewer locked on the stream's sync flags: 240p and 480i, NTSC and PAL (it changes over by itself), full colour, sound; `--full` shows the whole line, `--flags` colours it by sync flags; `--file` / `--png` make a still from a grab |
| `tools/avview5.py` | live viewer for the card's exact full-colour mode (0xF030 = 0x04): exact picture, exact right sound channel in both ears. 240p NTSC only; `avview4.py` does 480i |
| `tools/exactlock.py` | what `avview5.py` uses to place every sample by counting, as that mode has no tags or sync flags |
| `tools/sounddec.py` | the quick sound decoder for the card's converting mode, used by `avview4.py` when `soundlive` isn't built and with `--file`. Both channels are approximate: against a clean soundtrack put through the card's formula about 13 % of the right samples and 31 % of the left were wrong, mostly by one step of 256 or a few, heard as static (`avview4.py --mono` plays the right in both ears) |
| `tools/padview.py` | reads the four controllers' buttons from the header for `avview4.py` and draws them |
| `tools/headrec.py` | records the exact header bytes over time, e.g. while buttons are pressed |
| `tools/viewwin.swift` | plain video window for `avview4.py` that ignores plain keys; its menu Picture switches a CRT look on and off, drawn on the graphics chip (`avview4.py --crt` starts with it; recordings stay unfiltered) and No Weave (`--noweave`: 480i without combing, only the newest field with each line twice; made for the M64's Forced Progressive, where both fields carry the same lines), or Film Mode (`--film`: for programs that draw 30 or 24 whole pictures a second; two fields are shown together only when both come from the same picture, so all 480 lines without combing), its menu Sound switches the left side, the right side, the sound repair and its mono trick on and off; Full Screen (command-F, Esc to leave) shows only the game's picture, enlarged a whole number of times; its menu Source (command-I) shows live what the card gets and how it is set up; its menu Help (command-?) says what every setting does (build: see its first lines; without it ffplay is used) |
| `tools/hdrfind.py` | finds the frame header's six entries, whole or in pieces, with or without controllers; used by the viewer (`avview4.py`), the check tools and `m64rec.py` |
| `tools/hdrdump.py` | reads all six bytes of the frame-header entries, live |
| `tools/exactmono.py` | exact sound of a game set to mono, for `avview4.py --exact` (card mode 0x06; tried in 240p only): both sides then carry the same sample, so every byte of it can be read. No red in the picture (green stands in), some lines come out wrong, no buttons shown. A few samples that look like picture data are told apart by their place and the samples around them |
| `tools/exactsound.py` | sound from the card's exact mode 0x06: right channel complete, left channel's high byte |
| `tools/soundlive.c`, `tools/soundlive.py` | takes most of the static out of the live sound in `avview4.py`: the card's converting mode blurs the sound bytes. Best with a game set to mono: both sides then carry the same sample, which it notices and uses (build: see the first lines of the `.c`; without it the static stays) |
| `tools/sndplay.c` | plays the sound for `avview4.py` with about 0.03 s of delay; without it ffmpeg does, which held 0.17 to 0.37 s here (build: see its first lines) |
| `tools/soundrate.py` | measures the sound rate from the stream (the game sets it), resamples to 48 kHz for `avview4.py` and keeps the sound waiting no longer than needed (20 to 100 ms) |
| `tools/avview2.py` | live viewer on exact bytes (red and green only, one sound channel): the reference for measurements |
| `tools/mklut.py` | builds the colour tables `avview4.py` needs, for 7-bit and 8-bit colour (once, about a minute) |
| `tools/hdrbytes.py`, `tools/hdrlog.py`, `tools/syncmap.py`, `tools/gainprobe.py` | smaller probes used along the way |
| `tools/linemap.py`, `tools/lines.py`, `tools/cols.py` | from a converting-mode grab: the flag levels of every line (grouped), which lines carry the blanking flag, burst gate and picture, and which samples of a line carry picture |
| `tools/fit/` | how the card-side facts were found: `modeprobe.py` (what each card mode delivers), `fitconv.py` (the card's colour conversion), `checklut.py` (scores the colour table), `soundbytes.py` (the sound entry's bytes) |
| `data/card-registers-F000-FFFF.hex` | the card's whole register page in the working setup |
| `data/convint.txt` | the card's colour conversion as integers (used by `mklut.py`) |

All writes to the card go to the chip's memory, never its flash: unplugging the card restores it.

## What is not known or not tested

- PAL consoles. We ran two PAL games on one console and looked at the line and field lengths, the sound rate and the header's
  last entry only. `avview5.py`, `avview4.py --exact` and `m64rec.py` are for NTSC.
- Where the analog stick is, if it is sent at all: the header carries every button of all four controllers, but not the stick.
- What sets the vertical blanking flag. On 2026-12-20 it was clear on lines 30-245 whatever the program did; on 2026-12-23,
  with the same firmware at first, the lines differed by program and look like its own picture lines (docs/stream-format.md, "Where the flags come from").
- Whether a real AV adapter does more than carry the name (for example, answer the console over DDC). With a
  capture card the name alone is enough.
- The card's colour conversion is fitted, not read from the chip: 98.8 % of measured samples follow the formula
  exactly, the rest are one off in one byte. See [docs/capture-card.md](docs/capture-card.md).
- The N64's NTSC line is usually given as 773.5 samples (3,094 clocks, four a sample); we count exactly 773 between sync
  starts in every program we recorded, and 794 instead of 794.5 in PAL. The line still lasts all its clocks
  (docs/stream-format.md, "A line"). Whether a real N64's bus has the same 773 we have not measured.
- Other MS2130 / MS2131 cards may ship with other firmware; the register addresses are the chip's, the defaults may differ.

## Licence

GPL-3.0-or-later: see [LICENSE](LICENSE). Our own measurements and code; no ModRetro firmware or source is included.

## Credits

The card's register addresses and its pass-through mode come from
[steve-m/hsdaoh](https://github.com/steve-m/hsdaoh) and
[rhgndf/ms2130-video-analyzer](https://github.com/rhgndf/ms2130-video-analyzer).
