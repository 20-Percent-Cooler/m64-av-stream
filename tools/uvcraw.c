/* uvcraw: read the capture card's video stream straight from USB (libusb), not through the camera framework,
 * and (with --decode) decode the ModRetro M64's AV-adapter stream in it on the fly.
 *
 * The card is a UVC device with a bulk endpoint; its payloads are 15,360 bytes (4 HDMI lines of 1920 YUY2
 * pixels), so the bytes arrive in scan order a few kilobytes at a time instead of one whole frame at a time.
 *
 *   uvcraw --info                         the video formats and frames the card offers
 *   uvcraw [--card MODE] [-o FILE] ...     raw: the payload bytes (headers removed) to stdout or FILE
 *   uvcraw --decode --pipe P [--apipe A] [--mono] [-k K] [--card conv] [--stamps] [--tlog FILE]
 *                                          decode: 240p pictures (640x240 rgb24: samples 112-751 of field lines
 *                                          18-257) to P after every 1/K of an HDMI frame, sound (s16le stereo, the
 *                                          stream's own rate) to A
 *
 * Options
 *   -f FORMAT -r FRAME   UVC format / frame index (default: the uncompressed format's 1920x1080 frame)
 *   -n BYTES             stop after this many payload bytes
 *   --mark               raw mode: a 16-byte marker "UVCRAW-FRAME\0\0\0\0" before each new frame
 *   --pack               raw mode, card in conv: send only the slots in use (about one in five), in pieces of 1/K of an HDMI
 *                        frame (-k). Each piece: six u32 (little-endian): "UVPK", kind, slots in the piece, entries that
 *                        follow, empty slots that were not blank, bytes still waiting in this program; then 4 bytes an entry
 *                        (Y0 Cb Y1 Cr). Kind 0 = slots in use, 1 = every slot (while --ctl has the card in the exact mode)
 *   --all                keep frames that repeat the one before (default: dropped, as the M64 stream repeats only
 *                        when the card does; an ordinary picture, e.g. a loop test, needs them)
 *   --card MODE          set the card's registers first, over USB (works while this program holds the card):
 *                        tag  = pass-through, exact green / red / tag bytes (0xF030=02 0xF039=00)
 *                        conv = pass-through, the card converts to YUV (0xF030=00 0xF039=04): what --decode needs
 *                        plain = an ordinary picture, 1:1 and the card's processing off (the usual capture setting)
 *                        off  = what the card had after plugging in
 *   --name TEXT          set the EDID monitor name the card serves (chip memory, as cardname.py): "MR AV Adapter"
 *                        makes a ModRetro M64 send its raw stream (restart the console after). Handing the card back
 *                        to macOS resets the chip, and with it the name: use --keep while working with the M64.
 *   --serve              with --decode, or raw with -o FIFO: keep running for one reader after another (a FIFO's reader going away is not the
 *                        end: the next one gets a whole picture first), keep the card (--keep), and open the card
 *                        again when it re-connects (taking it from macOS makes it re-connect once, which also makes
 *                        the HDMI source re-connect). Stops on Ctrl-C / SIGTERM.
 *   --xfers N            transfers waiting for the card (default 96, about 6 ms of stream): too few, and a moment's delay
 *                        on the Mac makes the card drop whole frames (16: about 1 a second)
 *   --ctl FIFO           take commands from FIFO, one a line, while running: "exact" (0xF030=04 0xF039=00: header bytes
 *                        exact, no picture for --decode), "conv" (back), "setup" (all of --card's settings again), "quit".
 *                        "-" = standard input, whose end also ends the program
 *   --backlog MB         raw mode: how much may wait for a slow reader before it is skipped (default 2, at most
 *                        96; 4 MB is one HDMI frame, 16.7 ms). More = a reader that is held up loses nothing, but it
 *                        shows older data until it has caught up
 *   --keep               on exit, keep the card from macOS's camera service (default: hand it back)
 *   --rows               with --decode: each piece sends only the picture rows finished since the last one, as records
 *                        "RW" u16 first-row u16 count u16 0 (little-endian) + count x 640 x rgb24 (stream.py --rawrows)
 *   --stamps             time each decoded piece from the USB arrival of its last byte to the picture going out,
 *                        and print the figures every 5 s (off by default: no clock reads in the data path, so it
 *                        can be compared on / off)
 *   --tlog FILE          with --stamps: one line per piece (piece, arrival s, out s, backlog bytes)
 *   --flog FILE          timing study: a line per USB frame (arrival, repeat or not) and per decoded field (where it starts)
 *   --from FILE          with --decode: decode a saved grab (whole frames, as -o writes them) instead of the card;
 *                        with --pack: play it over and over at 60 frames a second, to test a reader without the card
 *   --lut FILE           the colour table for --decode (default: convlut.npy beside the program; mklut.py builds it)
 *   --conv FILE          the card's conversion numbers for --decode (default: ../data/convint.txt)
 *
 * Run as root, it writes only to FIFOs and /dev/null, so that a wrong file name can't overwrite anything.
 *
 * The card sends a few frames twice a second; those are dropped (the first 64 KB of each frame are compared with
 * the last frame's). USB is never held up by a slow reader: payloads go into a ring buffer; more than 2 MB
 * waiting (about 8 ms of stream; --backlog) is skipped.
 *
 * macOS: the camera service (UVCAssistant) holds the card's video interfaces; libusb can take the card over from
 * it only as root (sudo). After a run it gets the card back (unless --keep).
 * Build: clang -O2 -o uvcraw uvcraw.c -I$(brew --prefix libusb)/include/libusb-1.0 -L$(brew --prefix libusb)/lib -lusb-1.0
 * SPDX-License-Identifier: GPL-3.0-or-later */
#include <libusb.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <signal.h>
#include <unistd.h>
#include <fcntl.h>
#include <time.h>
#include <math.h>
#include <errno.h>
#include <pthread.h>
#include <sys/stat.h>

#define VID 0x345F
#define PID 0x2131
#define MAXXFER 512
static int gNx = 96;   /* transfers waiting for the card (--xfers): each holds one payload (15 KB, 60 us of stream) */
#define HID_IF 4
#define FB (1920 * 1080 * 2)

static libusb_device_handle *H;
static int gVsIf = -1, gVcIf = -1, gEp = -1, gMark = 0, gDecode = 0, gStamps = 0, gMono = 0, gK = 4;
static const char *gPipe, *gApipe, *gTlog;
static FILE *gOut;
static volatile int gStop;
static long long gBytes, gFrames, gErrHdr, gXfers, gXmin = 1LL << 40, gXmax;
static int gLastFid = -1;
static size_t gLag = 2u << 20;     /* --backlog */
static volatile int gCmd;           /* --ctl: 1 exact, 2 conv, 3 setup; done by the main loop */
static volatile int gExact;         /* the card is in the exact mode (--ctl exact): --pack marks its pieces with it */
static long long gLimit = -1;

/* as root (needed to take the card from macOS): FIFOs and /dev/null only, never a file that a wrong name would overwrite */
static int pathOk(const char *path) {
    struct stat st;
    if (!path || geteuid() != 0 || !strcmp(path, "/dev/null") || (!stat(path, &st) && S_ISFIFO(st.st_mode))) return 1;
    fprintf(stderr, "uvcraw: %s: running as root, only an existing FIFO or /dev/null is allowed here\n", path);
    return 0;
}

static void onsig(int s) { (void)s; gStop = 1; }
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }

/* ---------------------------------------------------------------- card registers (HID feature reports over USB)
 * The same reports cardctl.py sends through the HID driver: [op, address high, address low, value, 0, 0, 0, 0],
 * op 0xB6 write, 0xB5 read (the answer repeats the 3-byte head, then 4 bytes of memory from the address). */
static int cardWrite(int a, int v) {
    unsigned char p[8] = {0xB6, (unsigned char)(a >> 8), (unsigned char)a, (unsigned char)v};
    return libusb_control_transfer(H, 0x21, 0x09, 0x0300, HID_IF, p, 8, 500);
}
static int cardRead(int a) {      /* -1: no answer, or one to another program's question; -2: the card is not there */
    unsigned char p[8] = {0xB5, (unsigned char)(a >> 8), (unsigned char)a}, q[8];
    int r = libusb_control_transfer(H, 0x21, 0x09, 0x0300, HID_IF, p, 8, 500);
    if (r == 8) r = libusb_control_transfer(H, 0xA1, 0x01, 0x0300, HID_IF, q, 8, 500);
    if (r != 8) return r == LIBUSB_ERROR_NO_DEVICE ? -2 : -1;
    return memcmp(q, p, 3) ? -1 : q[3];
}
/* 4 bytes of chip memory from a (a read answers the 3-byte head, then 4 bytes) */
static int cardPeek4(int a, unsigned char *out) {
    unsigned char p[8] = {0xB5, (unsigned char)(a >> 8), (unsigned char)a};
    if (libusb_control_transfer(H, 0x21, 0x09, 0x0300, HID_IF, p, 8, 500) != 8) return -1;
    unsigned char q[8];
    if (libusb_control_transfer(H, 0xA1, 0x01, 0x0300, HID_IF, q, 8, 500) != 8 || memcmp(q, p, 3)) return -1;
    memcpy(out, q + 3, 4); return 0;
}
static int cardPeek(int a, unsigned char *out, int n) { for (int i = 0; i < n; i += 4) if (cardPeek4(a + i, out + i)) return -1; return 0; }
/* the EDID name: the firmware's copy (0x1C3A) and the DDC memory the HDMI source reads (0xF900, reachable only
 * while 0xF062 = 0x80 and bit 3 of 0xF063 is clear); cardname.py does the same through the HID driver */
static int nameSlot(const unsigned char *e) { static const int sl[4] = {54, 72, 90, 108}; for (int i = 0; i < 4; i++) if (!memcmp(e + sl[i], "\0\0\0\xfc", 4)) return sl[i] + 5; return -1; }
static int setName(const char *name) {
    static const unsigned char head[8] = {0, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0};
    unsigned char ddc[128], copy[128], t[13];
    size_t L = strlen(name); if (L > 13) { fprintf(stderr, "uvcraw: --name: 13 characters at most\n"); return -1; }
    memset(t, ' ', 13); memcpy(t, name, L); if (L < 13) t[L] = '\n';
    int o62 = cardRead(0xF062), o63 = cardRead(0xF063);
    if (o62 < 0 || o63 < 0) { fprintf(stderr, "uvcraw: --name: card registers not readable\n"); return -1; }
    cardWrite(0xF063, o63 & ~0x08); cardWrite(0xF062, 0x80);
    int ok = !cardPeek(0xF900, ddc, 128);
    if (ok && !memcmp(ddc, head, 8) && nameSlot(ddc) > 0) {
        unsigned char nw[128]; memcpy(nw, ddc, 128); memcpy(nw + nameSlot(ddc), t, 13);
        int sum = 0; for (int i = 0; i < 127; i++) sum += nw[i]; nw[127] = (unsigned char)(-sum);
        for (int i = 0; i < 128; i++) if (nw[i] != ddc[i]) cardWrite(0xF900 + i, nw[i]);
        cardPeek(0xF900, ddc, 128);
    } else ok = 0;
    cardWrite(0xF062, o62); cardWrite(0xF063, o63);
    if (!ok) { fprintf(stderr, "uvcraw: --name: no EDID with a name descriptor at 0xF900\n"); return -1; }
    if (!cardPeek(0x1C3A, copy, 128) && !memcmp(copy, head, 8) && nameSlot(copy) > 0) {
        unsigned char nw[128]; memcpy(nw, copy, 128); memcpy(nw + nameSlot(copy), t, 13);
        int sum = 0; for (int i = 0; i < 127; i++) sum += nw[i]; nw[127] = (unsigned char)(-sum);
        for (int i = 0; i < 128; i++) if (nw[i] != copy[i]) cardWrite(0x1C3A + i, nw[i]);
    }
    int k = nameSlot(ddc), sum = 0; for (int i = 0; i < 128; i++) sum += ddc[i];
    fprintf(stderr, "uvcraw: card now serves the name '%.*s'%s (restart the console to make it look again)\n",
            (int)(memchr(ddc + k, '\n', 13) ? (unsigned char *)memchr(ddc + k, '\n', 13) - (ddc + k) : 13), ddc + k, sum % 256 ? ", checksum BAD" : "");
    return memcmp(ddc + k, t, 13) ? -1 : 0;
}

static int setCard(const char *mode) {
    static const int on[][2] = {{0xF6B0, 0x00}, {0xF6BE, 0x11}, {0xF6BF, 0x11}, {0xF65C, 0x10}, {0xF65E, 0x10}, {0xF600, 0x80}};
    int regs[12][2], n = 0;
    gExact = 0;     /* every mode set here ends the exact mode, also when the card is set up again after a reset */
    if (!strcmp(mode, "off")) { int o[][2] = {{0xF039, 0xA4}, {0xF030, 0x10}, {0xF600, 0x01}}; for (int i = 0; i < 3; i++) { regs[n][0] = o[i][0]; regs[n++][1] = o[i][1]; } }
    else {
        for (int i = 0; i < 6; i++) { regs[n][0] = on[i][0]; regs[n++][1] = on[i][1]; }
        int conv = !strcmp(mode, "conv"), plain = !strcmp(mode, "plain");
        if (!conv && !plain && strcmp(mode, "tag")) { fprintf(stderr, "uvcraw: --card tag, conv, plain or off\n"); return -1; }
        /* plain: an ordinary picture, 1:1 and no processing (the usual capture setting), normal input */
        regs[n][0] = 0xF039; regs[n++][1] = plain ? 0xA4 : conv ? 0x04 : 0x00;
        regs[n][0] = 0xF030; regs[n++][1] = plain ? 0x10 : conv ? 0x00 : 0x02;
    }
    int bad = 0;
    for (int i = 0; i < n; i++) {
        if (cardWrite(regs[i][0], regs[i][1]) != 8) { fprintf(stderr, "uvcraw: card register %04X: write failed\n", regs[i][0]); bad++; continue; }
        int v = cardRead(regs[i][0]);
        if (v != regs[i][1] && !(regs[i][0] == 0xF600 && v == (regs[i][1] | 1)))   /* 0xF600 keeps bit 0 set on our card */
            { fprintf(stderr, "uvcraw: card register %04X reads %02X (wrote %02X)\n", regs[i][0], v, regs[i][1]); bad++; }
    }
    fprintf(stderr, "uvcraw: card set to %s%s\n", mode, bad ? " (with errors)" : "");
    return bad ? -1 : 0;
}

/* ---------------------------------------------------------------- ring buffer between USB and the consumer */
#define RING (128u << 20)
#define LAG (2u << 20)            /* more than this waiting (about 8 ms of stream): the old part is skipped */
#define NSTAMP 8192
static unsigned char *gRing;
static volatile unsigned long long gWr, gRd;
static long long gDrop, gSkip;
static pthread_mutex_t gMu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t gCv = PTHREAD_COND_INITIALIZER;
static struct { unsigned long long pos; double t; } gSt[NSTAMP];   /* --stamps: ring position -> arrival time */
static volatile unsigned gStN;

static void put(const void *p, size_t n) {
    if (gWr - gRd + n > RING) { gDrop += n; return; }
    for (size_t i = 0; i < n;) {
        size_t o = (size_t)((gWr + i) % RING), k = n - i < RING - o ? n - i : RING - o;
        memcpy(gRing + o, (const unsigned char *)p + i, k); i += k;
    }
    pthread_mutex_lock(&gMu); gWr += n;
    if (gStamps) { unsigned s = gStN % NSTAMP; gSt[s].pos = gWr; gSt[s].t = now(); gStN++; }
    pthread_cond_signal(&gCv); pthread_mutex_unlock(&gMu);
}
static double arrival(unsigned long long pos) {   /* arrival time of the byte before ring position pos */
    unsigned n = gStN; double t = 0;
    for (unsigned i = 0; i < NSTAMP && i < n; i++) { unsigned s = (n - 1 - i) % NSTAMP; if (gSt[s].pos < pos) break; t = gSt[s].t; }
    return t;
}

/* repeated frames: the first HEADN bytes of each frame are held back and compared with the last frame's */
#define HEADN 65536
static unsigned char gHead[HEADN], gPrevHead[HEADN];
static size_t gIn; static int gDropFrame; static long long gDups;
static int gAll;   /* --all: keep frames that repeat the last one (an ordinary picture repeats; the M64 stream only when the card does) */
/* --flog FILE (timing study): "F mac-time frame repeat" per USB frame, "V field frame byte-offset" per decoded field
 * start: where a field starts inside the card's frames is the source's own clock, the arrival is the card's */
static FILE *gFlog; static pthread_mutex_t gFlMu = PTHREAD_MUTEX_INITIALIZER;
#define NFS 256
static struct { unsigned long long pos; long long frame; } gFs[NFS];   /* ring position where each frame's data starts */
static volatile unsigned gFsN; static double gFrameT;
static void frameStart(void) {
    if (gIn && gIn < HEADN && !gDropFrame) put(gHead, gIn);
    gIn = 0; gDropFrame = 0;
    if (gFlog) gFrameT = now();
}
static void data(const unsigned char *p, size_t n) {
    if (gIn < HEADN) {
        size_t k = n < HEADN - gIn ? n : HEADN - gIn;
        memcpy(gHead + gIn, p, k); gIn += k; p += k; n -= k;
        if (gIn == HEADN) {
            int dup = !gAll && !memcmp(gHead, gPrevHead, HEADN);
            if (gFlog) { pthread_mutex_lock(&gFlMu); fprintf(gFlog, "F %.6f %lld %d\n", gFrameT, gFrames, dup); pthread_mutex_unlock(&gFlMu); }
            if (dup) { gDropFrame = 1; gDups++; }
            else {
                if (gFlog) { unsigned k = gFsN % NFS; gFs[k].pos = gWr; gFs[k].frame = gFrames; gFsN++; } memcpy(gPrevHead, gHead, HEADN); if (gMark && !gDecode) put("UVCRAW-FRAME\0\0\0\0", 16); put(gHead, HEADN); }
        }
    } else gIn += n;
    if (n && !gDropFrame) put(p, n);
}

/* --ctl: the commands, from a FIFO or standard input */
static void *control(void *a) {
    char l[64]; FILE *f = a;
    while (fgets(l, sizeof l, f)) {
        if (!strncmp(l, "quit", 4)) break;
        int c = !strncmp(l, "exact", 5) ? 1 : !strncmp(l, "conv", 4) ? 2 : !strncmp(l, "setup", 5) ? 3 : 0;
        if (!c) { fprintf(stderr, "uvcraw: --ctl: unknown command: %s", l); continue; }
        while (gCmd && !gStop) usleep(200);
        gCmd = c;
    }
    gStop = 1; return NULL;
}

/* raw mode consumer: the ring to stdout / the file; with --serve a FIFO, one reader after another */
static const char *gOutPath;
static int waitReader(void) {      /* --serve: wait for a reader without blocking, so that the program can still stop */
    int fd;
    while ((fd = open(gOutPath, O_WRONLY | O_NONBLOCK)) < 0) { if (gStop) return -1; usleep(20000); }
    fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) & ~O_NONBLOCK);
    gOut = fdopen(fd, "wb"); gRd = gWr;     /* start with what arrives now */
    fprintf(stderr, "uvcraw: a reader is connected\n");
    return 0;
}
static volatile unsigned long long gSent;     /* bytes the reader or the disk has taken: at the end this tells slow from stuck */
static int gWriteErr;
static int sendOut(const void *p, size_t n) {      /* in small pieces, so that gSent moves on with a slow reader too */
    for (size_t o = 0, k; o < n; o += k) {
        k = n - o < 65536 ? n - o : 65536;
        if (fwrite((const char *)p + o, 1, k, gOut) != k || fflush(gOut)) {
            if (errno != EPIPE) { perror("uvcraw: writing"); gWriteErr = 1; }
            return -1;
        }
        gSent += k;
    }
    return 0;
}
static int readerGone(void) {      /* nobody reads any more: the end, or (--serve) back to conv and wait for the next one */
    if (!gOutPath) { gStop = 1; return -1; }
    fclose(gOut); gOut = NULL; gCmd = 2;
    fprintf(stderr, "uvcraw: the reader has gone\n"); return 0;
}
/* --pack: the slots in use, a piece at a time */
static int gPack;
static void *packWriter(void *a) {
    (void)a;
    const size_t piece = (size_t)(FB / gK) & ~(size_t)3;
    unsigned char *o = malloc(piece); size_t in = 0, n = 0; unsigned odd = 0; int whole = 0;
    for (;;) {
        if (!gOut) { if (waitReader()) return NULL; in = 0; }
        pthread_mutex_lock(&gMu);
        while (gWr - gRd < 4 && !gStop) pthread_cond_wait(&gCv, &gMu);
        unsigned long long w = gWr; pthread_mutex_unlock(&gMu);
        if (gStop) return NULL;
        if (w - gRd > gLag) { unsigned long long sk = (w - gRd) & ~3ull; gSkip += sk; gRd += sk; in = 0; continue; }
        if (!in) { n = 0; odd = 0; whole = gExact; }
        size_t at = (size_t)(gRd % RING), k = (size_t)(w - gRd);
        if (k > RING - at) k = RING - at;
        if (k > piece - in) k = piece - in;
        k &= ~(size_t)3;
        const unsigned char *p = gRing + at;
        if (whole) { memcpy(o + n, p, k); n += k; }
        else for (size_t i = 0; i < k; i += 4) {
            unsigned v; memcpy(&v, p + i, 4);
            if (p[i + 2] >= 30) { memcpy(o + n, &v, 4); n += 4; }
            else if (v != 0x80008000u) odd++;            /* blank = Y 0, Cb 128, Y 0, Cr 128 */
        }
        gRd += k; in += k;
        if (in < piece) continue;
        unsigned long long wait = gWr - gRd;
        unsigned h[6] = {0x4B505655u, (unsigned)whole, (unsigned)(piece / 4), (unsigned)(n / 4), odd, (unsigned)wait};
        in = 0;
        if (sendOut(h, sizeof h) || sendOut(o, n)) if (readerGone()) return NULL;
    }
}
/* at the end: the thread that empties the ring may sit in fwrite because its reader has stopped reading (and not closed the pipe).
 * It gets as long as it needs while anything is still taken, and 2 s when nothing is; 0: it is stuck, and exit() would wait for it too */
static volatile int gRingDone;
static void *(*gRingFn)(void *);
static void *ringThread(void *a) { gRingFn(a); gRingDone = 1; return NULL; }
static int endRing(pthread_t t) {
    unsigned long long at = gRd + gSent; double t0 = now();
    while (!gRingDone) {
        pthread_mutex_lock(&gMu); pthread_cond_broadcast(&gCv); pthread_mutex_unlock(&gMu);
        usleep(10000);
        if (gRd + gSent != at) { at = gRd + gSent; t0 = now(); }
        else if (now() - t0 > 2) { fprintf(stderr, "uvcraw: the reader takes nothing any more: ending without it, the last data is lost\n"); return 0; }
    }
    pthread_join(t, NULL); return 1;
}
static void leave(int code) { if (gFlog) fflush(gFlog); _exit(code); }     /* without exit()'s flushing of the stuck output */
static void *writer(void *a) {
    (void)a;
    for (;;) {
        if (!gOut && waitReader()) return NULL;
        pthread_mutex_lock(&gMu);
        while (gWr == gRd && !gStop) pthread_cond_wait(&gCv, &gMu);
        unsigned long long w = gWr; pthread_mutex_unlock(&gMu);
        if (w == gRd && gStop) return NULL;
        if (w - gRd > gLag) { gSkip += w - gRd; gRd = w; continue; }
        size_t o = (size_t)(gRd % RING), k = (size_t)(w - gRd); if (k > RING - o) k = RING - o;
        if (k > 65536) k = 65536;
        if (sendOut(gRing + o, k)) {
            if (readerGone()) return NULL;
            continue;
        }
        gRd += k;
    }
}

/* ---------------------------------------------------------------- the M64 stream decoder (card in conv mode)
 * A port of avview4.py's sync-locked decoder (m64-av-stream docs/stream-format.md). Each 4-byte entry is
 * Y0 Cb Y1 Cr of one HDMI pixel pair; Y1 < 30: not stream data; Y1 > 110: a frame header's entry for a port with a
 * controller; Y1 >= 54: a sound entry; 50: the header's last entry; else a picture entry whose Y1 is the sync-flag level (38-49) and whose
 * Y0 Cb Cr give the colour (the card's conversion, inverted by a lookup table). A line starts where the level
 * goes from below 45 to 47 or more; a field starts at the first line whose start reads level 49.
 * The header's other entries read 47 to 49 (empty ports: 47 48 48 48, then 49), like a sync mark, and at the top of an HDMI
 * frame they come one by one between picture entries. Real marks last 29 samples and more: so the first five of a mark wait
 * until a sixth has come, and are header if none does. Entries that came inside a real mark are taken back when the 50 comes. */
#define LW 773
#define NL 263
static unsigned char *gLut;                      /* (Y0 << 16 | Cb << 8 | Cr) -> R G B, from convlut.npy */
static unsigned char gField[2][NL + 1][LW][3];   /* row NL = spare row for lines past the end */
static int dPrevL = 38, dCol, dRow, dFld, dPrev49, dInter, dLens[8], dNl;
static unsigned char dWait[5][4]; static unsigned long long dWaitAt[5]; static int dNw;      /* the first entries of what may be a sync mark */
static int dLast[5];                                   /* the levels of the last five entries, newest first */
static long long dGapFix;   /* fields cut short after data lost in the card (the rest keeps the last picture) */
static int dHold;           /* this field lost data: its remaining rows are not drawn. 2: a line only a few samples off, so perhaps no loss (see picEntry) */
static int dHdr;            /* an entry of the header was seen since the last line start */
static int dCut;            /* the header's last entry came among the first samples of a sync mark: the line that starts there may be a few samples off */
static long long dHoldAt;   /* where a hold of kind 2 began, in picture samples */
#define SPREAD (96 * 128)   /* as far apart as the header's entries can come (hdrfind.py) */
static long long dLines, dBadLines, dFields, dBadFields, dSnd, dPieces, dLastStart = -1, dPicN;
static int M[12];                                /* the card's integer conversion (data/convint.txt) */
static float Ai[9], Cc[3];
static int sLo[256], sHi[256], sL1, sL2, sR1; static float sE0 = 200, sE1 = 200;

static int loadLut(const char *path) {
    FILE *f = fopen(path, "rb"); if (!f) { perror(path); return -1; }
    unsigned char h[10]; if (fread(h, 1, 10, f) != 10 || memcmp(h, "\x93NUMPY", 6)) { fprintf(stderr, "uvcraw: %s is not a .npy file\n", path); fclose(f); return -1; }
    int hl = h[6] == 1 ? (h[8] | h[9] << 8) : -1;
    if (hl < 0) { fprintf(stderr, "uvcraw: %s: .npy version %d not read\n", path, h[6]); fclose(f); return -1; }
    fseek(f, 10 + hl, SEEK_SET);
    gLut = malloc((size_t)3 << 24);
    size_t n = fread(gLut, 1, (size_t)3 << 24, f); fclose(f);
    if (n != (size_t)3 << 24) { fprintf(stderr, "uvcraw: %s: short (%zu bytes)\n", path, n); return -1; }
    return 0;
}
static int loadConv(const char *path) {
    FILE *f = fopen(path, "r"); if (!f) { perror(path); return -1; }
    char line[512]; int n = 0;
    while (n < 12 && fgets(line, sizeof line, f)) {
        if (line[0] == '#') continue;
        char *p = line, *e;
        while (n < 12) { long v = strtol(p, &e, 10); if (e == p) break; M[n++] = (int)v; p = e; }
    }
    fclose(f);
    if (n != 12) { fprintf(stderr, "uvcraw: %s: expected 12 numbers\n", path); return -1; }
    double A[9], inv[9]; for (int i = 0; i < 9; i++) A[i] = M[i] / 4096.0;
    double det = A[0] * (A[4] * A[8] - A[5] * A[7]) - A[1] * (A[3] * A[8] - A[5] * A[6]) + A[2] * (A[3] * A[7] - A[4] * A[6]);
    inv[0] = (A[4] * A[8] - A[5] * A[7]) / det; inv[1] = (A[2] * A[7] - A[1] * A[8]) / det; inv[2] = (A[1] * A[5] - A[2] * A[4]) / det;
    inv[3] = (A[5] * A[6] - A[3] * A[8]) / det; inv[4] = (A[0] * A[8] - A[2] * A[6]) / det; inv[5] = (A[2] * A[3] - A[0] * A[5]) / det;
    inv[6] = (A[3] * A[7] - A[4] * A[6]) / det; inv[7] = (A[1] * A[6] - A[0] * A[7]) / det; inv[8] = (A[0] * A[4] - A[1] * A[3]) / det;
    for (int i = 0; i < 9; i++) Ai[i] = (float)inv[i];
    Cc[0] = M[9] / 4096.0f; Cc[1] = 128 + M[10] / 4096.0f; Cc[2] = 128 + M[11] / 4096.0f;
    for (int L = 0; L < 256; L++) { sLo[L] = 0; sHi[L] = 255; }
    for (int L = 0; L < 256; L++) {      /* the left high bytes pixel B's level allows (sounddec.py) */
        int lo = 999, hi = -1;
        for (int h = 0; h < 256; h++) if (((1225 * 192 + 467 * h + 256) >> 12) == L) { if (h < lo) lo = h; if (h > hi) hi = h; }
        if (hi >= 0) { sLo[L] = lo - 2 < 0 ? 0 : lo - 2; sHi[L] = hi + 2 > 255 ? 255 : hi + 2; }
    }
    return 0;
}

/* sound entry -> left, right (sounddec.py: right from the byte triple the card's integer conversion maps exactly
 * onto Y Cb Cr, nearest the real-valued inverse; left high byte = the allowed value continuing the waveform) */
static void sound(int ya, int cb, int cr, int y1, short *L, short *R) {
    float o0 = ya + 0.5f - Cc[0], o1 = cb + 0.5f - Cc[1], o2 = cr + 0.5f - Cc[2];
    float xr[3] = {Ai[0] * o0 + Ai[1] * o1 + Ai[2] * o2, Ai[3] * o0 + Ai[4] * o1 + Ai[5] * o2, Ai[6] * o0 + Ai[7] * o1 + Ai[8] * o2};
    int x[3] = {(int)lrintf(xr[0]), (int)lrintf(xr[1]), (int)lrintf(xr[2])};
    int best[3] = {0, 0, 0}, bestErr = 1 << 30; float bestD = 1e30f;
    for (int dr = -1; dr <= 1; dr++) for (int dg = -1; dg <= 1; dg++) for (int db = -1; db <= 1; db++) {
        int r = x[0] + dr, g = x[1] + dg, b = x[2] + db;
        r = r < 0 ? 0 : r > 255 ? 255 : r; g = g < 0 ? 0 : g > 255 ? 255 : g; b = b < 0 ? 0 : b > 255 ? 255 : b;
        int e = abs(((M[0] * r + M[1] * g + M[2] * b + M[9]) >> 12) - ya) + abs(((M[3] * r + M[4] * g + M[5] * b + M[10]) >> 12) + 128 - cb)
              + abs(((M[6] * r + M[7] * g + M[8] * b + M[11]) >> 12) + 128 - cr);
        float d = (r - xr[0]) * (r - xr[0]) + (g - xr[1]) * (g - xr[1]) + (b - xr[2]) * (b - xr[2]);
        if (e < bestErr || (e == bestErr && d < bestD)) { bestErr = e; bestD = d; best[0] = r; best[1] = g; best[2] = b; }
    }
    int rs = (short)((best[1] << 8) | best[2]), low = best[0];
    int pLin = 2 * sL1 - sL2, pSt = sL1 + rs - sR1, pl = sE1 < sE0 ? pSt : pLin;
    int u = ((pl - low + 128) >> 8) & 255, a = sLo[y1], bb = sHi[y1];
    if (!(a <= u && u <= bb)) u = (((a - u) & 255) < ((u - bb) & 255)) ? a : bb;
    int v = (short)((u << 8) | low);
    int d0 = abs(v - pLin), d1 = abs(v - pSt);
    sE0 += 0.02f * ((d0 < 2000 ? d0 : 2000) - sE0); sE1 += 0.02f * ((d1 < 2000 ? d1 : 2000) - sE1);
    sL2 = sL1; sL1 = v; sR1 = rs;
    *L = (short)v; *R = (short)rs;
}

/* outputs: each on its own thread (opening a FIFO waits for its reader); the newest picture wins */
static unsigned char gPub[240][640][3];
static int gPubReady; static pthread_mutex_t gPubMu = PTHREAD_MUTEX_INITIALIZER; static pthread_cond_t gPubCv = PTHREAD_COND_INITIALIZER;
static long long gPicOut, gPicLost, gRowsOut;
static int gServe;                      /* --serve: keep the card, outlive the readers, re-open a card that re-connects */
static int gRows;                       /* --rows: only the rows finished since the last record */
static unsigned char gDirty[240];       /* --rows: rows waiting to go out (pieces merge while the reader is busy) */
static int wall(int fd, const void *p, size_t n) {
    for (size_t o = 0; o < n;) { ssize_t w = write(fd, (const unsigned char *)p + o, n - o); if (w <= 0) return -1; o += w; }
    return 0;
}
static void *picWriter(void *a) {
    (void)a;
    int fd = open(gPipe, O_WRONLY); if (fd < 0) { perror(gPipe); return NULL; }
    static unsigned char loc[240][640][3], dl[240];
    if (gRows) for (;;) {
        /* records: "RW", u16 first row, u16 row count, u16 0 (little-endian), then count x 640 x rgb24 */
        pthread_mutex_lock(&gPubMu);
        while (!gPubReady && !gStop) pthread_cond_wait(&gPubCv, &gPubMu);
        if (gStop) { pthread_mutex_unlock(&gPubMu); break; }
        memcpy(dl, gDirty, 240); memset(gDirty, 0, 240);
        for (int y = 0; y < 240; y++) if (dl[y]) memcpy(loc[y], gPub[y], 640 * 3);
        gPubReady = 0; pthread_mutex_unlock(&gPubMu);
        for (int y = 0; y < 240;) {
            if (!dl[y]) { y++; continue; }
            int y1 = y; while (y1 < 240 && dl[y1]) y1++;
            unsigned char h[8] = {'R', 'W', (unsigned char)y, (unsigned char)(y >> 8), (unsigned char)(y1 - y), (unsigned char)((y1 - y) >> 8), 0, 0};
            if (wall(fd, h, 8) || wall(fd, loc[y], (size_t)(y1 - y) * 640 * 3)) {
                close(fd);
                if (!gServe) { gStop = 1; return NULL; }
                fd = open(gPipe, O_WRONLY); if (fd < 0) { perror(gPipe); return NULL; }    /* the next reader */
                pthread_mutex_lock(&gPubMu); memset(gDirty, 1, 240); gPubReady = 1; pthread_mutex_unlock(&gPubMu);   /* it starts from a blank picture */
                break;
            }
            gRowsOut += y1 - y; y = y1;
        }
        gPicOut++;
    }
    else for (;;) {
        pthread_mutex_lock(&gPubMu);
        while (!gPubReady && !gStop) pthread_cond_wait(&gPubCv, &gPubMu);
        if (gStop) { pthread_mutex_unlock(&gPubMu); break; }
        memcpy(loc, gPub, sizeof loc); gPubReady = 0; pthread_mutex_unlock(&gPubMu);
        if (wall(fd, loc, sizeof loc)) {
            close(fd);
            if (!gServe) { gStop = 1; return NULL; }
            fd = open(gPipe, O_WRONLY); if (fd < 0) { perror(gPipe); return NULL; }
            continue;
        }
        gPicOut++;
    }
    close(fd); return NULL;
}
#define ARING (1u << 20)
static short gAud[ARING]; static volatile unsigned long long gAw, gAr; static long long gAudLost;
static pthread_mutex_t gAMu = PTHREAD_MUTEX_INITIALIZER; static pthread_cond_t gACv = PTHREAD_COND_INITIALIZER;
static void *audWriter(void *a) {
    (void)a;
    int fd = open(gApipe, O_WRONLY); if (fd < 0) { perror(gApipe); return NULL; }
    gAr = gAw;                              /* only sound from now on */
    for (;;) {
        pthread_mutex_lock(&gAMu);
        while (gAw == gAr && !gStop) pthread_cond_wait(&gACv, &gAMu);
        unsigned long long w = gAw; pthread_mutex_unlock(&gAMu);
        if (gStop) break;
        size_t o = (size_t)(gAr % ARING), k = (size_t)(w - gAr); if (k > ARING - o) k = ARING - o;
        if (write(fd, gAud + o, k * 2) != (ssize_t)(k * 2)) {
            close(fd);
            if (!gServe) return NULL;
            fd = open(gApipe, O_WRONLY); if (fd < 0) { perror(gApipe); return NULL; }
            gAr = gAw; continue;     /* the next reader: sound from now on */
        }
        gAr += k;
    }
    close(fd); return NULL;
}
static void audPut(short l, short r) {
    if (gAw - gAr + 2 > ARING) { gAudLost++; return; }
    gAud[gAw % ARING] = l; gAud[(gAw + 1) % ARING] = r;
    pthread_mutex_lock(&gAMu); gAw += 2; pthread_cond_signal(&gACv); pthread_mutex_unlock(&gAMu);
}

static void decodeEntries(const unsigned char *p, size_t n);
/* the ring hands over chunks of any length: entries cut by a chunk end are finished from a carry */
static unsigned char dCarry[4]; static size_t dNc;
static void decodeBytes(const unsigned char *p, size_t n) {
    if (dNc) {
        while (dNc < 4 && n) { dCarry[dNc++] = *p++; n--; }
        if (dNc < 4) return;
        decodeEntries(dCarry, 4); dNc = 0;
    }
    size_t whole = n & ~(size_t)3;
    decodeEntries(p, whole);
    for (size_t i = whole; i < n; i++) dCarry[dNc++] = p[i];
}
static unsigned long long dBase;   /* ring position of decodeEntries' p (the carry: approximate) */
static void flogField(unsigned long long pos) {
    unsigned n = gFsN; long long fr = -1; unsigned long long st = 0;
    for (unsigned i = 0; i < NFS && i < n; i++) { unsigned k = (n - 1 - i) % NFS; if (gFs[k].pos <= pos) { fr = gFs[k].frame; st = gFs[k].pos; break; } }
    pthread_mutex_lock(&gFlMu); fprintf(gFlog, "V %lld %lld %llu\n", dFields, fr, pos - st); pthread_mutex_unlock(&gFlMu);
}
static void picEntry(const unsigned char *p, unsigned long long pos) {
    int ya = p[0], cb = p[1], lv = p[2], cr = p[3];
    if (lv >= 47 && dPrevL < 45) {               /* a line starts */
        int v49 = lv == 49;
        long long llen = dLastStart >= 0 ? dPicN - dLastStart : LW;
        if (dLastStart >= 0) { dLines++; if (llen != LW) dBadLines++; }
        dLastStart = dPicN;
        /* up to 6 off and part of the header in this line: its entries were taken for samples (or the other way round), nothing
         * lost. Without the header it is a loss that happens to end near a line's length, or a header in pieces of which only
         * entries that look like a sync mark have come: then the field is held until the header's last entry comes, soon after */
        int off = abs((int)(llen < 9999 ? llen : 9999) - LW), gap = off > 6 ? 1 : off && !dHdr ? 2 : 0;
        dHdr = dCut; dCut = 0;
        /* a line of the wrong length in 240p: data went missing in the card (a whole frame, about 202,690
         * samples, or part of one). How many line starts went with it is not known here, so the rows counted
         * on would sit at the wrong height (a frame lost: one line low) until the next field start. Instead
         * the rest of this field is not drawn: those rows keep the last picture's */
        if (gap && !dInter) { if (!dHold) { dGapFix++; dHoldAt = dPicN; } if (dHold != 1) dHold = gap; }
        if (llen != LW && getenv("UVCRAW_DEBUG")) fprintf(stderr, "bad line: length %lld, row %d, field %lld\n", llen, dRow, dFields);
        if (v49 && !dPrev49) {                   /* first vertical-sync line: a new field */
            int flen = dRow + 1; dFields++;
            if (gFlog) flogField(pos);
            if (flen == 262 || flen == 263) {
                dLens[dNl++ % 8] = flen;
                /* 480i = fields of 262 and 263 in turn: at least 3 of the last 8 (a lost frame makes a single
                 * 262 in 240p, which switched the output to the other field buffer for 8 fields: a freeze) */
                { int n262 = 0; for (int k = 0; k < 8 && k < dNl; k++) n262 += dLens[k] == 262; dInter = n262 >= 3; }
                dFld = dInter ? (flen == 263) : 0;
            } else { dBadFields++; if (getenv("UVCRAW_DEBUG")) fprintf(stderr, "odd field: %d lines (field %lld)\n", flen, dFields); }
            dRow = 0; dHold = 0;
        } else dRow++;
        dPrev49 = v49; dCol = 0;
    } else dCol++;
    dPicN++;
    int row = dRow < NL ? dRow : NL, col = dCol < LW ? dCol : LW - 1;
    if (!dHold) memcpy(gField[dFld][row][col], gLut + 3 * ((size_t)ya << 16 | cb << 8 | cr), 3);
    dPrevL = lv;
}
static void decodeEntries(const unsigned char *p, size_t n) {
    for (size_t i = 0; i + 4 <= n; i += 4) {
        const unsigned char *q = p + i; int y1 = q[2];
        if (y1 < 30) continue;
        if (y1 >= 54 && y1 <= 110) {
            if (gApipe) { short L, R; sound(q[0], q[1], q[3], y1, &L, &R); audPut(gMono ? R : L, R); }
            dSnd++; continue;
        }
        if (y1 >= 50 || (dNw && y1 < 47)) dHdr = 1;  /* the header: its marks, its last, or waiting ones that were no sync mark */
        if (y1 == 50) {                              /* A8, the header's last: what waits belongs to it */
            if (dHold == 2) { if (dPicN - dHoldAt < SPREAD) { dHold = 0; dGapFix--; } else dHold = 1; }
            static const int need[5] = {49, 48, 48, 48, 47}; int k = 0, back = 0;
            while (k < 5 && (dLast[k] == need[k] || (k && dLast[k] > 110))) { if (dLast[k] <= 110) back++; k++; }
            dCut = dNw > 0;                          /* some of what waits can be the header's or a real mark's: the count may be off by it */
            if (dNw >= back) dNw -= back;            /* whole or a piece: what waited before it can be the beginning of a real mark */
            else if (k < 5) dNw = 0;                 /* a piece, in a real mark: a few samples too many went through (dHdr) */
            else { dNw = 0; if (dPrevL >= 47 && dCol >= back) { dCol -= back; dPicN -= back; } }      /* whole, in a real mark: it went through as picture */
        } else if (y1 <= 49) {
            if (y1 >= 47 && dPrevL < 47) {
                if (dNw < 5) { dWaitAt[dNw] = dBase + i; memcpy(dWait[dNw++], q, 4); }
                else { for (int k = 0; k < 5; k++) picEntry(dWait[k], dWaitAt[k]); dNw = 0; picEntry(q, dBase + i); }
            } else { dNw = dCut = 0; picEntry(q, dBase + i); }
        }
        for (int k = 4; k; k--) dLast[k] = dLast[k - 1];
        dLast[0] = y1;
    }
}

static void *decoder(void *a) {
    (void)a;
    FILE *tl = gTlog ? fopen(gTlog, "w") : NULL;
    const size_t piece = (size_t)(FB / gK) & ~3u;
    size_t inPiece = 0; double sum = 0, mx = 0; long long nst = 0;
    for (;;) {
        pthread_mutex_lock(&gMu);
        while (gWr == gRd && !gStop) pthread_cond_wait(&gCv, &gMu);
        unsigned long long w = gWr; pthread_mutex_unlock(&gMu);
        if (gStop) break;
        if (w - gRd > LAG) { unsigned long long sk = (w - gRd) & ~3ull; gSkip += sk; gRd += sk; inPiece = 0; continue; }   /* whole entries only */
        size_t o = (size_t)(gRd % RING), k = (size_t)(w - gRd);
        if (k > RING - o) k = RING - o;
        if (k > piece - inPiece) k = piece - inPiece;
        dBase = gRd - dNc; decodeBytes(gRing + o, k); gRd += k; inPiece += k;
        if (inPiece >= piece) {                      /* a piece done: the picture goes out */
            inPiece = 0; dPieces++;
            pthread_mutex_lock(&gPubMu);
            if (gPubReady) gPicLost++;
            if (gRows) {     /* rows finished since the last piece: the rest of the last field, then this one's */
                static int pubRow; static long long pubFld = -1;
                int to = dHold ? pubRow : dRow;   /* field row being written: rows before it are finished (none while held) */
                if (pubFld != dFields) { for (int r = pubRow; r < 258; r++) if (r >= 18) { memcpy(gPub[r - 18], gField[0][r][112], 640 * 3); gDirty[r - 18] = 1; } pubRow = 0; pubFld = dFields; }
                for (int r = pubRow; r < to && r < 258; r++) if (r >= 18) { memcpy(gPub[r - 18], gField[0][r][112], 640 * 3); gDirty[r - 18] = 1; }
                if (to > pubRow) pubRow = to;
            } else
            for (int y = 0; y < 240; y++) memcpy(gPub[y], gField[0][18 + y][112], 640 * 3);
            gPubReady = 1; pthread_cond_signal(&gPubCv); pthread_mutex_unlock(&gPubMu);
            if (gStamps) {
                double ta = arrival(gRd), t = now(), d = t - ta;
                if (ta > 0) { sum += d; nst++; if (d > mx) mx = d; }
                if (tl) fprintf(tl, "%lld %.6f %.6f %llu\n", dPieces, ta, t, (unsigned long long)(gWr - gRd));
                if (nst >= 5 * 60 * gK) {
                    fprintf(stderr, "uvcraw: stamps: USB arrival -> picture out ms avg %.2f max %.2f (%lld pieces)\n", 1e3 * sum / nst, 1e3 * mx, nst);
                    sum = mx = 0; nst = 0;
                }
            }
        }
    }
    if (tl) fclose(tl);
    return NULL;
}

/* ---------------------------------------------------------------- USB */
static void listFormats(const struct libusb_interface_descriptor *d) {
    const unsigned char *p = d->extra; int len = d->extra_length;
    while (len > 2 && p[0] >= 3 && p[0] <= len) {
        if (p[1] == 0x24) {
            if (p[2] == 0x04) fprintf(stderr, "format %d: uncompressed %.4s, %d frames\n", p[3], (const char *)p + 5, p[4]);
            else if (p[2] == 0x06) fprintf(stderr, "format %d: MJPEG, %d frames\n", p[3], p[4]);
            else if (p[2] == 0x05 || p[2] == 0x07) {
                int w = p[5] | p[6] << 8, h = p[7] | p[8] << 8;
                unsigned ival = p[21] | p[22] << 8 | p[23] << 16 | (unsigned)p[24] << 24;
                fprintf(stderr, "   frame %d: %dx%d, default %.2f fps, offered:", p[3], w, h, ival ? 1e7 / ival : 0);
                int nt = p[25];
                if (nt == 0 && p[0] >= 38) fprintf(stderr, " continuous %.3f..%.3f", 1e7 / (p[30] | p[31] << 8 | p[32] << 16 | (unsigned)p[33] << 24), 1e7 / (p[26] | p[27] << 8 | p[28] << 16 | (unsigned)p[29] << 24));
                for (int i = 0; i < nt && 26 + 4 * i + 3 < p[0]; i++) { const unsigned char *q = p + 26 + 4 * i; unsigned v = q[0] | q[1] << 8 | q[2] << 16 | (unsigned)q[3] << 24; fprintf(stderr, " %.3f", v ? 1e7 / v : 0.0); }
                fprintf(stderr, "\n");
            } else if (p[2] == 0x01) fprintf(stderr, "input header: %d formats, endpoint 0x%02X\n", p[3], p[6]);
        }
        len -= p[0]; p += p[0];
    }
}
static int pickFormat(const struct libusb_interface_descriptor *d, int *fmt, int *frm, unsigned *ival) {
    const unsigned char *p = d->extra; int len = d->extra_length, cur = -1, found = 0;
    while (len > 2 && p[0] >= 3 && p[0] <= len) {
        if (p[1] == 0x24 && p[2] == 0x04) cur = p[3];
        if (p[1] == 0x24 && p[2] == 0x05 && cur > 0 && (*fmt == 0 || *fmt == cur)) {
            int w = p[5] | p[6] << 8, h = p[7] | p[8] << 8;
            if ((*frm && p[3] == *frm) || (!*frm && w == 1920 && h == 1080) || !found) {
                *fmt = cur; *ival = p[21] | p[22] << 8 | p[23] << 16 | (unsigned)p[24] << 24; found = 1;
                if ((*frm && p[3] == *frm) || (!*frm && w == 1920 && h == 1080)) { *frm = p[3]; return 1; }
                if (!*frm) *frm = p[3];
            }
        }
        len -= p[0]; p += p[0];
    }
    return found;
}
static int ctrl(int set, int req, int sel, unsigned char *buf, int n) {
    return libusb_control_transfer(H, (set ? 0x21 : 0xA1), req, sel << 8, gVsIf, buf, n, 1000);
}
static volatile int gLost, gInFlight;   /* the card went away (re-connected) / transfers submitted */
static void LIBUSB_CALL onXfer(struct libusb_transfer *t) {
    if (gStop || gLost || t->status == LIBUSB_TRANSFER_CANCELLED) { gInFlight--; return; }
    if (t->status == LIBUSB_TRANSFER_COMPLETED || t->status == LIBUSB_TRANSFER_TIMED_OUT) {
        if (t->actual_length >= 2) {
            gXfers++; if (t->actual_length < gXmin) gXmin = t->actual_length; if (t->actual_length > gXmax) gXmax = t->actual_length;
            unsigned char *b = t->buffer; int hl = b[0];
            if (hl >= 2 && hl <= t->actual_length) {
                int fid = b[1] & 1;
                if (fid != gLastFid) { gFrames++; gLastFid = fid; frameStart(); }
                data(b + hl, t->actual_length - hl); gBytes += t->actual_length - hl;
            } else gErrHdr++;
        }
        if (gLimit >= 0 && gBytes >= gLimit) gStop = 1;
    } else {
        fprintf(stderr, "uvcraw: transfer status %d%s\n", t->status, t->status == LIBUSB_TRANSFER_NO_DEVICE || t->status == LIBUSB_TRANSFER_ERROR ? ": the card is gone" : "");
        if (t->status == LIBUSB_TRANSFER_NO_DEVICE || t->status == LIBUSB_TRANSFER_ERROR) { gLost = 1; gInFlight--; return; }
    }
    if (gStop || libusb_submit_transfer(t)) { gInFlight--; if (!gStop) gLost = 1; }
}

/* ---------------------------------------------------------------- the card: open, stream, close (again after a re-connect) */
static unsigned char gPc[48]; static int gPl; static unsigned gMaxPay;
static int gTaken;      /* an interface was claimed: macOS's camera service has to get the card back */
static struct libusb_transfer *gX[MAXXFER]; static unsigned gXCap[MAXXFER];      /* the size of each one's buffer */
static int openCard(int info, int fmt, int frm, const char *name, const char *card) {
    gVcIf = gVsIf = gEp = -1; gTaken = 0;
    H = libusb_open_device_with_vid_pid(NULL, VID, PID);
    if (!H) { fprintf(stderr, "uvcraw: card %04X:%04X not found or not openable\n", VID, PID); return -1; }
    struct libusb_config_descriptor *cfg;
    if (libusb_get_active_config_descriptor(libusb_get_device(H), &cfg)) { fprintf(stderr, "uvcraw: no config\n"); return -1; }
    const struct libusb_interface_descriptor *vs0 = NULL;
    for (int i = 0; i < cfg->bNumInterfaces; i++) {
        const struct libusb_interface *it = &cfg->interface[i];
        for (int a = 0; a < it->num_altsetting; a++) {
            const struct libusb_interface_descriptor *d = &it->altsetting[a];
            if (d->bInterfaceClass == 14 && d->bInterfaceSubClass == 1) gVcIf = d->bInterfaceNumber;
            if (d->bInterfaceClass == 14 && d->bInterfaceSubClass == 2) {
                gVsIf = d->bInterfaceNumber;
                if (a == 0) vs0 = d;
                for (int e = 0; e < d->bNumEndpoints; e++) {
                    const struct libusb_endpoint_descriptor *ep = &d->endpoint[e];
                    if (!(ep->bEndpointAddress & 0x80)) continue;
                    int type = ep->bmAttributes & 3;
                    if (info) fprintf(stderr, "VS alt %d: endpoint 0x%02X %s, max packet %d\n", a, ep->bEndpointAddress,
                                      type == 1 ? "isochronous" : type == 2 ? "bulk" : "other", ep->wMaxPacketSize);
                    if (a == 0 && type == 2) gEp = ep->bEndpointAddress;
                }
            }
        }
    }
    if (gVsIf < 0 || !vs0) { fprintf(stderr, "uvcraw: no video streaming interface\n"); return -1; }
    if (info) { listFormats(vs0); return 2; }
    if (gEp < 0) { fprintf(stderr, "uvcraw: the card streams isochronously: not written\n"); return -1; }

    libusb_set_auto_detach_kernel_driver(H, 1);
    int r;
    if (gVcIf >= 0 && (r = libusb_claim_interface(H, gVcIf))) fprintf(stderr, "uvcraw: claim control interface %d: %s (going on)\n", gVcIf, libusb_error_name(r));
    else if (gVcIf >= 0) gTaken = 1;
    if ((r = libusb_claim_interface(H, gVsIf))) {
        fprintf(stderr, "uvcraw: claim streaming interface %d: %s\n", gVsIf, libusb_error_name(r));
        if (r == LIBUSB_ERROR_ACCESS && geteuid() != 0)
            fprintf(stderr, "uvcraw: macOS's camera service (UVCAssistant) holds the card; libusb can take the device over from it only as root: run with sudo\n");
        return -1;
    }
    gTaken = 1;
    if (name && setName(name)) fprintf(stderr, "uvcraw: the name may not be set\n");

    unsigned ival = 0;
    if (!pickFormat(vs0, &fmt, &frm, &ival)) { fprintf(stderr, "uvcraw: no uncompressed format\n"); return -1; }
    unsigned char *pc = gPc; memset(pc, 0, sizeof gPc);
    pc[0] = 1; pc[2] = fmt; pc[3] = frm; memcpy(pc + 4, &ival, 4);
    int pl = 34; gPl = 34;
    if ((r = ctrl(1, 0x01, 1, pc, pl)) < 0) { pl = gPl = 26; r = ctrl(1, 0x01, 1, pc, pl); }
    if (r < 0) { fprintf(stderr, "uvcraw: probe set: %s\n", libusb_error_name(r)); return -1; }
    if ((r = ctrl(0, 0x81, 1, pc, pl)) < 0) { fprintf(stderr, "uvcraw: probe get: %s\n", libusb_error_name(r)); return -1; }
    unsigned iv = pc[4] | pc[5] << 8 | pc[6] << 16 | (unsigned)pc[7] << 24;
    unsigned maxFrame = pc[18] | pc[19] << 8 | pc[20] << 16 | (unsigned)pc[21] << 24;
    unsigned maxPay = pc[22] | pc[23] << 8 | pc[24] << 16 | (unsigned)pc[25] << 24;
    if ((r = ctrl(1, 0x01, 2, pc, pl)) < 0) { fprintf(stderr, "uvcraw: commit: %s\n", libusb_error_name(r)); return -1; }
    /* the card settings after the commit: starting the stream can put the card's picture processing back */
    if (card && setCard(card)) fprintf(stderr, "uvcraw: going on with the card as it is\n");
    fprintf(stderr, "uvcraw: format %d frame %d, %.2f fps, frame %u bytes, payload %u bytes, bulk endpoint 0x%02X%s\n",
            fmt, frm, iv ? 1e7 / iv : 0.0, maxFrame, maxPay, gEp, gDecode ? ", decoding" : "");
    if (maxPay == 0 || maxPay > (16u << 20)) maxPay = 512 * 1024;
    gMaxPay = maxPay;
    return 0;
}
static int startXfers(void) {
    libusb_clear_halt(H, gEp);   /* a run stopped mid-transfer can leave the endpoint stalled */
    gLost = 0;
    if (gInFlight > 0) { memset(gX, 0, sizeof gX); gInFlight = 0; }     /* some never came back from the card that went away: leave them alone, take new ones */
    for (int i = 0; i < gNx; i++) {
        if (!gX[i]) { gX[i] = libusb_alloc_transfer(0); gXCap[i] = 0; if (!gX[i]) { fprintf(stderr, "uvcraw: out of memory\n"); return -1; } gX[i]->buffer = NULL; }
        if (gXCap[i] < gMaxPay) {     /* a card opened again can ask for larger pieces than before */
            unsigned char *b = realloc(gX[i]->buffer, gMaxPay); if (!b) { fprintf(stderr, "uvcraw: out of memory\n"); return -1; }
            gX[i]->buffer = b; gXCap[i] = gMaxPay;
        }
        libusb_fill_bulk_transfer(gX[i], H, gEp, gX[i]->buffer, gMaxPay, onXfer, NULL, 1000);
        int r = libusb_submit_transfer(gX[i]);
        if (r) { fprintf(stderr, "uvcraw: submit: %s\n", libusb_error_name(r)); return -1; }
        gInFlight++;
    }
    return 0;
}
static void stopXfers(void) {
    for (int i = 0; i < gNx; i++) if (gX[i]) libusb_cancel_transfer(gX[i]);
    for (int k = 0; k < 50 && gInFlight > 0; k++) { struct timeval tv = {0, 20000}; libusb_handle_events_timeout_completed(NULL, &tv, NULL); }
}
static void closeCard(int keep) {
    if (gTaken) {
        libusb_release_interface(H, gVsIf);
        if (gVcIf >= 0) libusb_release_interface(H, gVcIf);
    }
    if (gTaken && !keep) {     /* hand the card back to macOS's camera service */
        int a1 = libusb_attach_kernel_driver(H, gVsIf);
        int a0 = gVcIf >= 0 ? libusb_attach_kernel_driver(H, gVcIf) : 0;
        if (a1 && a1 != LIBUSB_ERROR_NOT_FOUND && a1 != LIBUSB_ERROR_NOT_SUPPORTED)
            fprintf(stderr, "uvcraw: hand back: %s / %s\n", libusb_error_name(a1), libusb_error_name(a0));
    }
    libusb_close(H); H = NULL; gTaken = 0;
}



static void usage(void) {
    fprintf(stderr, "usage: uvcraw [--info] [--card tag|conv|plain|off] [--name TEXT] [--keep] [-f FORMAT] [-r FRAME] [-n BYTES] [--xfers N]\n"
                    "              [--mark] [--all] [--serve] [--backlog MB] [--ctl FIFO] [--pack [-k K]] [-o FILE]     raw payload bytes\n"
                    "              --decode --pipe P [--apipe A] [--mono] [-k K] [--rows] [--serve]     decoded M64 stream\n"
                    "              [--stamps] [--tlog FILE] [--flog FILE] [--from FILE] [--lut FILE] [--conv FILE]\n"
                    "every option is explained at the top of uvcraw.c\n");
}

int main(int argc, char **argv) {
    int info = 0, fmt = 0, frm = 0, keep = 0; const char *ctl = NULL; const char *out = NULL, *card = NULL, *name = NULL, *from = NULL;
    char lutPath[1024], convPath[1024];
    { const char *s = strrchr(argv[0], '/'); int d = s ? (int)(s - argv[0]) : 1;
      snprintf(lutPath, sizeof lutPath, "%.*s/convlut.npy", d, s ? argv[0] : ".");
      snprintf(convPath, sizeof convPath, "%.*s/../data/convint.txt", d, s ? argv[0] : "."); }
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--info")) info = 1;
        else if (!strcmp(argv[i], "--mark")) gMark = 1;
        else if (!strcmp(argv[i], "--keep")) keep = 1;
        else if (!strcmp(argv[i], "--ctl") && i + 1 < argc) ctl = argv[++i];
        else if (!strcmp(argv[i], "--backlog") && i + 1 < argc) { int m = atoi(argv[++i]); if (m < 1 || m > 96) { fprintf(stderr, "uvcraw: --backlog 1..96\n"); return 2; } gLag = (size_t)m << 20; }
        else if (!strcmp(argv[i], "--decode")) gDecode = 1;
        else if (!strcmp(argv[i], "--stamps")) gStamps = 1;
        else if (!strcmp(argv[i], "--rows")) gRows = 1;
        else if (!strcmp(argv[i], "--pack")) gPack = 1;
        else if (!strcmp(argv[i], "--all")) gAll = 1;
        else if (!strcmp(argv[i], "--xfers") && i + 1 < argc) { gNx = atoi(argv[++i]); if (gNx < 1 || gNx > MAXXFER) { fprintf(stderr, "uvcraw: --xfers 1..%d\n", MAXXFER); return 2; } }
        else if (!strcmp(argv[i], "--flog") && i + 1 < argc) { if (!pathOk(argv[++i])) return 2; gFlog = fopen(argv[i], "w"); if (!gFlog) { perror(argv[i]); return 1; } }
        else if (!strcmp(argv[i], "--serve")) { gServe = 1; keep = 1; }
        else if (!strcmp(argv[i], "--mono")) gMono = 1;
        else if (!strcmp(argv[i], "--card") && i + 1 < argc) card = argv[++i];
        else if (!strcmp(argv[i], "--name") && i + 1 < argc) name = argv[++i];
        else if (!strcmp(argv[i], "--pipe") && i + 1 < argc) gPipe = argv[++i];
        else if (!strcmp(argv[i], "--apipe") && i + 1 < argc) gApipe = argv[++i];
        else if (!strcmp(argv[i], "--tlog") && i + 1 < argc) gTlog = argv[++i];
        else if (!strcmp(argv[i], "--lut") && i + 1 < argc) snprintf(lutPath, sizeof lutPath, "%s", argv[++i]);
        else if (!strcmp(argv[i], "--conv") && i + 1 < argc) snprintf(convPath, sizeof convPath, "%s", argv[++i]);
        else if (!strcmp(argv[i], "-k") && i + 1 < argc) gK = atoi(argv[++i]);
        else if (!strcmp(argv[i], "-f") && i + 1 < argc) fmt = atoi(argv[++i]);
        else if (!strcmp(argv[i], "-r") && i + 1 < argc) frm = atoi(argv[++i]);
        else if (!strcmp(argv[i], "-n") && i + 1 < argc) gLimit = atoll(argv[++i]);
        else if (!strcmp(argv[i], "-o") && i + 1 < argc) out = argv[++i];
        else if (!strcmp(argv[i], "--from") && i + 1 < argc) from = argv[++i];
        else { usage(); return 2; }
    }
    if (!pathOk(out) || !pathOk(gPipe) || !pathOk(gApipe) || !pathOk(gTlog) || (ctl && strcmp(ctl, "-") && !pathOk(ctl))) return 2;
    if (gDecode && !gPipe) { fprintf(stderr, "uvcraw: --decode needs --pipe\n"); return 2; }
    if (gTlog && !gStamps) { fprintf(stderr, "uvcraw: --tlog needs --stamps\n"); return 2; }
    if (gK < 1 || gK > 64) { fprintf(stderr, "uvcraw: -k 1..64\n"); return 2; }
    if (gDecode && (loadLut(lutPath) || loadConv(convPath))) return 1;
    if (gPack && gLag < 2 * (size_t)(FB / gK)) gLag = 2 * (size_t)(FB / gK);     /* less than a piece would never let one through */
    if (gPack && (gDecode || gMark)) { fprintf(stderr, "uvcraw: --pack goes with neither --decode nor --mark\n"); return 2; }
    if (from && gPack) {      /* test a reader offline: a saved grab at 60 frames/s, over and over, through the live path */
        FILE *f = fopen(from, "rb"); if (!f) { perror(from); return 1; }
        gRing = malloc(RING); signal(SIGPIPE, SIG_IGN); signal(SIGINT, onsig); signal(SIGTERM, onsig);
        if (gServe && out) gOutPath = out; else gOut = stdout;
        pthread_t wt, ct; gRingFn = packWriter; pthread_create(&wt, NULL, ringThread, NULL);
        if (ctl) { FILE *cf = strcmp(ctl, "-") ? fopen(ctl, "r+") : stdin; if (!cf) { perror(ctl); return 1; } pthread_create(&ct, NULL, control, cf); }
        static unsigned char b[15360]; long long n = 0, np = 0; double t0 = now();
        while (!gStop) {
            size_t k = fread(b, 1, sizeof b, f); if (k < sizeof b) { rewind(f); continue; }
            if (n % FB == 0) { gFrames++; frameStart(); }
            data(b, k); n += k; if (gCmd) { gExact = gCmd == 1; gCmd = 0; }
            double ahead = t0 + n / (60.0 * FB) - now(); if (ahead > 0.001) usleep((useconds_t)(ahead * 1e6));
            if (n / (300LL * FB) > np) { np = n / (300LL * FB); fprintf(stderr, "uvcraw: %.0f s: replay, backlog skipped %lld MB, waiting %llu KB\n", now() - t0, gSkip >> 20, (gWr - gRd) >> 10); }
        }
        if (!endRing(wt)) leave(1);
        return gWriteErr;
    }
    if (from) {      /* test the decoder offline: a saved grab (whole frames, no headers) through the live path */
        if (!gDecode) { fprintf(stderr, "uvcraw: --from needs --decode\n"); return 2; }
        FILE *f = fopen(from, "rb"); if (!f) { perror(from); return 1; }
        gRing = malloc(RING); signal(SIGPIPE, SIG_IGN);
        pthread_t wt, pt, at;
        pthread_create(&wt, NULL, decoder, NULL); pthread_create(&pt, NULL, picWriter, NULL);
        if (gApipe) pthread_create(&at, NULL, audWriter, NULL);
        static unsigned char b[15360]; size_t n, inFrame = FB; double t0 = now();
        while ((n = fread(b, 1, sizeof b, f)) > 0) {
            if (inFrame >= FB) { gFrames++; frameStart(); inFrame = 0; }
            data(b, n); gBytes += n; inFrame += n;
            while (gWr - gRd > (1 << 20)) usleep(200);
        }
        while (gWr != gRd) usleep(1000);
        double t = now() - t0; gStop = 1;
        pthread_mutex_lock(&gMu); pthread_cond_broadcast(&gCv); pthread_mutex_unlock(&gMu); pthread_join(wt, NULL);
        fprintf(stderr, "uvcraw: --from: %lld frames (repeats dropped %lld) in %.2f s = %.0f frames/s; %lld pieces, lines %lld (not 773 long: %lld), fields %lld (odd: %lld), %s, sound samples %lld\n",
                gFrames, gDups, t, gFrames / t, dPieces, dLines, dBadLines, dFields, dBadFields, dInter ? "480i" : "240p", (long long)dSnd);
        return 0;
    }
    if (!gDecode && gServe && out) gOutPath = out;     /* opened by the writer when somebody reads it */
    else if (!gDecode) { gOut = out ? fopen(out, "wb") : stdout; if (!gOut) { perror(out); return 1; } }
    if (libusb_init(NULL)) { fprintf(stderr, "uvcraw: libusb_init failed\n"); return 1; }
    FILE *cf = NULL;      /* --ctl, opened for reading and writing: a FIFO then has no end when a sender closes it */
    if (ctl && !info) { cf = strcmp(ctl, "-") ? fopen(ctl, "r+") : stdin; if (!cf) { perror(ctl); return 1; } }
    gRing = malloc(RING); if (!gRing) { fprintf(stderr, "uvcraw: out of memory\n"); return 1; }
    signal(SIGINT, onsig); signal(SIGTERM, onsig); signal(SIGPIPE, SIG_IGN);      /* before the card is taken: from here on every way out hands it back */
    int rc = openCard(info, fmt, frm, info ? NULL : name, info ? NULL : card);
    if (rc) { if (H) closeCard(keep); libusb_exit(NULL); return rc == 2 ? 0 : 1; }
    pthread_t wt, pt, at; int hasPt = 0, hasAt = 0;
    gRingFn = gDecode ? decoder : gPack ? packWriter : writer;
    pthread_create(&wt, NULL, ringThread, NULL);
    if (gDecode) {
        pthread_create(&pt, NULL, picWriter, NULL); hasPt = 1;
        if (gApipe) { pthread_create(&at, NULL, audWriter, NULL); hasAt = 1; }
    }
    if (startXfers()) { rc = 1; gStop = 1; }     /* nothing to read: straight to the end */
    if (cf && !gStop) { pthread_t ct; pthread_create(&ct, NULL, control, cf); pthread_detach(ct); }
    long long d0 = 0;
    double t0 = now(), tl = t0, tw = t0, tData = t0; long long b0 = 0, f0 = 0, p0 = 0, bw = 0, nRestart = 0, nReset = 0, nReopen = 0; int noAnswer = 0;
    while (!gStop) {
        struct timeval tv = {0, 100000};
        libusb_handle_events_timeout_completed(NULL, &tv, NULL);
        double t = now();
        if (gCmd) {
            if (gCmd == 3) { if (card) setCard(card); }
            else if (card && !strcmp(card, "conv")) { cardWrite(0xF039, gCmd == 1 ? 0x00 : 0x04); cardWrite(0xF030, gCmd == 1 ? 0x04 : 0x00); gExact = gCmd == 1; }
            gCmd = 0;
        }
        /* recovery: the card resets (a sudo takeover re-enumerates it) and the HDMI source re-connects, which stops
         * the stream and puts the card's picture processing back: checked once a second */
        if (t - tw >= 1) {
            if (gBytes != bw) tData = t;
            int sharp = card && strcmp(card, "off") ? cardRead(0xF6B0) : 0;
            /* one question can fail (a timeout, another program asking at the same moment): the card is gone after three in a row.
             * A card that is unplugged is seen at once, here or by its transfers */
            noAnswer = sharp < 0 ? noAnswer + 1 : 0;
            if (sharp == -2 || noAnswer >= 3) gLost = 1;
            if (gLost) {
                if (!gServe) { fprintf(stderr, "uvcraw: the card is gone (it re-connected): stopping (--serve re-opens it)\n"); gStop = 1; break; }
                fprintf(stderr, "uvcraw: the card is gone (it re-connected): opening it again\n");
                stopXfers(); closeCard(1); nReopen++;
                while (!gStop) {      /* it comes back as a new device: wait for it, take it, set it up */
                    { struct timeval tv = {1, 0}; select(0, NULL, NULL, NULL, &tv); }
                    if (!openCard(0, fmt, frm, name, card) && !startXfers()) break;
                    if (H) { stopXfers(); closeCard(1); }
                }
                tData = tw = now(); bw = gBytes; noAnswer = 0; continue;
            }
            if (sharp > 0) {
                nReset++; fprintf(stderr, "uvcraw: the card's settings were reset (sharpening on): setting them again\n");
                setCard(card);
            }
            if (t - tData >= 1.5) {     /* no data: the stream again (probe, commit, settings) */
                nRestart++; fprintf(stderr, "uvcraw: no data for %.1f s: restarting the stream\n", t - tData);
                ctrl(1, 0x01, 1, gPc, gPl); ctrl(0, 0x81, 1, gPc, gPl); ctrl(1, 0x01, 2, gPc, gPl);
                libusb_clear_halt(H, gEp);
                if (card) setCard(card);
                tData = t;
            }
            tw = t; bw = gBytes;
        }
        if (t - tl >= 5) {
            fprintf(stderr, "uvcraw: %.0f s: %.1f MB/s, %.2f frames/s (new %.2f/s: the source sends %s), repeats dropped %lld, dropped %lld MB, backlog skipped %lld MB, waiting %llu KB, transfers %lld (bytes min %lld avg %lld max %lld)\n",
                    t - t0, (gBytes - b0) / (t - tl) / 1e6, (gFrames - f0) / (t - tl), ((gFrames - f0) - (gDups - d0)) / (t - tl), "59.99: less = frames lost in the card", gDups, gDrop >> 20, gSkip >> 20, (gWr - gRd) >> 10, gXfers, gXmin, gXfers ? gBytes / gXfers : 0, gXmax);
            if (gDecode)
                fprintf(stderr, "uvcraw: decode: %.0f pieces/s, pictures out %lld (replaced unsent %lld, rows out %lld), lines %lld (not 773 long: %lld, fields cut short after a gap %lld), fields %lld (odd: %lld), %s, sound %.0f samples/s%s\n",
                        (dPieces - p0) / (t - tl), gPicOut, gPicLost, gRowsOut, dLines, dBadLines, dGapFix, dFields, dBadFields, dInter ? "480i" : "240p",
                        dSnd / (t - t0), gAudLost ? " (sound dropped: nobody reading)" : "");
            tl = t; b0 = gBytes; f0 = gFrames; p0 = dPieces; d0 = gDups;
        }
    }
    if (H) stopXfers();
    pthread_mutex_lock(&gPubMu); pthread_cond_broadcast(&gPubCv); pthread_mutex_unlock(&gPubMu);
    pthread_mutex_lock(&gAMu); pthread_cond_broadcast(&gACv); pthread_mutex_unlock(&gAMu);
    int ended = endRing(wt);
    (void)hasPt; (void)hasAt;     /* the output threads may sit in open() waiting for a reader: not joined */
    if (H) closeCard(keep);
    libusb_exit(NULL);
    if (nReset || nRestart || nReopen) fprintf(stderr, "uvcraw: recovered: card settings put back %lld times, stream restarted %lld times, card re-opened %lld times\n", nReset, nRestart, nReopen);
    fprintf(stderr, "uvcraw: repeats dropped %lld, dropped %lld MB, backlog skipped %lld MB; %lld bytes, %lld frames, %lld transfers (bytes min %lld avg %lld max %lld)\n",
            gDups, gDrop >> 20, gSkip >> 20, gBytes, gFrames, gXfers, gXmin, gXfers ? gBytes / gXfers : 0, gXmax);
    if (!ended) leave(1);
    return rc || gWriteErr;
}
