// Plays sound from stdin (48 kHz, 16-bit, stereo) on the Mac's sound output with little delay: 24 ms are kept waiting, 8 more after each time that wasn't enough.
// ffmpeg's audiotoolbox output, used before, held about 370 ms. avview4.py uses this one if it is built.
// More than 160 ms waiting (a sender that caught up, or clocks that differ): back to that, blended over 5 ms. Runs dry: silence until it is there again.
// build: clang -O2 -o tools/sndplay tools/sndplay.c -framework AudioToolbox -framework CoreAudio
// SPDX-License-Identifier: GPL-3.0-or-later
#include <AudioToolbox/AudioToolbox.h>
#include <stdatomic.h>
#include <stdio.h>
#include <unistd.h>
#define N 65536u                      // frames in the ring, a power of two
#define MOST 7680u                    // 160 ms
#define FADE 240u                     // 5 ms
static int16_t ring[N][2];
static _Atomic unsigned head, tail;   // frames written, frames played
static _Atomic int over;
static _Atomic unsigned keep = 1152;  // 24 ms
static unsigned dry, ran;             // frames of silence since it ran dry; frames since the start: the first 8 s don't count
static int playing;
static OSStatus play(void *u, AudioUnitRenderActionFlags *f, const AudioTimeStamp *t, UInt32 b, UInt32 n, AudioBufferList *l) {
    int16_t (*o)[2] = l->mBuffers[0].mData; unsigned h = atomic_load_explicit(&head, memory_order_acquire), r = atomic_load_explicit(&tail, memory_order_relaxed), i = 0;
    unsigned KEEP = atomic_load_explicit(&keep, memory_order_relaxed);
    if (ran < 384000) ran += n;
    if (!playing && h != r && dry && dry < 4800 && ran >= 384000 && KEEP < 2880) { KEEP += 384; atomic_store_explicit(&keep, KEEP, memory_order_relaxed); dry = 0; }      // a sender that was late, not one that stopped
    if (!playing && (h - r >= KEEP || (over && h != r))) { playing = 1; dry = 0; }
    if (playing) {
        unsigned skip = h - r > MOST ? h - r - KEEP : 0;
        for (; i < n && r + skip != h; i++, r++) {
            for (int c = 0; c < 2; c++) {
                int v = ring[r & (N - 1)][c];
                if (skip) v += (ring[(r + skip) & (N - 1)][c] - v) * (int)(i < FADE ? i : FADE) / (int)FADE;
                o[i][c] = v;
            }
            if (skip && i + 1 >= FADE) { r += skip; skip = 0; }
        }
        if (skip) r += skip;
        if (i < n) { playing = 0; dry = 1; }
    } else if (dry && h == r) dry += n;
    for (; i < n; i++) o[i][0] = o[i][1] = 0;
    atomic_store_explicit(&tail, r, memory_order_release); return noErr;
}
int main(void) {
    AudioComponentDescription d = {kAudioUnitType_Output, kAudioUnitSubType_DefaultOutput, kAudioUnitManufacturer_Apple, 0, 0};
    AudioStreamBasicDescription a = {48000, kAudioFormatLinearPCM, kAudioFormatFlagIsSignedInteger | kAudioFormatFlagIsPacked, 4, 1, 4, 2, 16, 0};
    AURenderCallbackStruct cb = {play, NULL}; AudioUnit u; AudioComponent c = AudioComponentFindNext(NULL, &d);
    if (!c || AudioComponentInstanceNew(c, &u) || AudioUnitSetProperty(u, kAudioUnitProperty_StreamFormat, kAudioUnitScope_Input, 0, &a, sizeof a)
        || AudioUnitSetProperty(u, kAudioUnitProperty_SetRenderCallback, kAudioUnitScope_Input, 0, &cb, sizeof cb) || AudioUnitInitialize(u) || AudioOutputUnitStart(u)) {
        fprintf(stderr, "sndplay: no sound output\n"); return 1;
    }
    unsigned told = keep; static uint8_t in[16384]; size_t have = 0; ssize_t g;
    while ((g = read(0, in + have, sizeof in - have)) > 0) {
        have += g; unsigned n = have / 4, h = atomic_load(&head);
        while (h + n - atomic_load_explicit(&tail, memory_order_acquire) > N) usleep(2000);      // full: only if the output stands still
        for (unsigned i = 0; i < n; i++) { int16_t *s = (int16_t *)(in + 4 * i), *o = ring[(h + i) & (N - 1)]; o[0] = s[0]; o[1] = s[1]; }
        atomic_store_explicit(&head, h + n, memory_order_release);
        for (size_t i = 4 * n; i < have; i++) in[i - 4 * n] = in[i];
        have -= 4 * n;
        if (keep != told) { told = keep; fprintf(stderr, "sndplay: ran dry, now keeping %u ms\n", told / 48); }
    }
    over = 1; while (atomic_load(&tail) != atomic_load(&head)) usleep(1000);
    return 0;
}
