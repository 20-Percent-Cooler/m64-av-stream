/* uvcraw: read the capture card's video stream straight from USB (libusb), not through the camera framework.
 * The card is a UVC device; this negotiates the format and streams the payload bytes to stdout as they arrive,
 * with the UVC payload headers removed, so a reader sees the HDMI picture's bytes in scan order a few
 * kilobytes at a time instead of one whole frame at a time.
 *
 *   uvcraw --info                      list the video formats and frames the card offers
 *   uvcraw [-f FORMAT] [-r FRAME] [-n BYTES] [-o FILE]   stream (default: the YUY2 / 'yuvs' 1920x1080 format)
 *
 * Each frame starts where the payload header's frame-ID bit flips; with --mark, a 16-byte marker
 * "UVCRAW-FRAME\0\0\0\0" is written before each new frame so a reader can resynchronise.
 * Build: clang -O2 -o uvcraw uvcraw.c $(pkg-config --cflags --libs libusb-1.0)
 * SPDX-License-Identifier: GPL-3.0-or-later */
#include <libusb.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <signal.h>
#include <unistd.h>
#include <time.h>
#include <pthread.h>

#define VID 0x345F
#define PID 0x2131
#define NXFER 16

static libusb_device_handle *H;
static int gVsIf = -1, gVcIf = -1, gEp = -1, gIsoc = 0, gMaxPkt = 0, gMark = 0;
static FILE *gOut;
static volatile int gStop;
static long long gBytes, gFrames, gErrHdr, gXfers, gXmin = 1LL << 40, gXmax;
static int gLastFid = -1;
static long long gLimit = -1;

static void onsig(int s) { (void)s; gStop = 1; }

/* USB is never held up by the reader of stdout: payloads go into a ring buffer that a writer thread drains; if
 * the ring is full the payload is dropped (counted) instead of stalling the transfers (a stalled bulk stream
 * makes the card drop data anyway, and then the reader loses sync for a while) */
#define RING (64u << 20)
static unsigned char *gRing;
static volatile unsigned long long gWr, gRd;
static long long gDrop, gSkip;
#define LAG (2u << 20)   /* more than this waiting (about 8 ms of stream): the old part is thrown away */
static pthread_mutex_t gMu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t gCv = PTHREAD_COND_INITIALIZER;
static void put(const void *p, size_t n) {
    if (gWr - gRd + n > RING) { gDrop += n; return; }
    for (size_t i = 0; i < n;) {
        size_t o = (size_t)((gWr + i) % RING), k = n - i < RING - o ? n - i : RING - o;
        memcpy(gRing + o, (const unsigned char *)p + i, k); i += k;
    }
    pthread_mutex_lock(&gMu); gWr += n; pthread_cond_signal(&gCv); pthread_mutex_unlock(&gMu);
}
/* frames the card sends twice (it does a few times a second): the first HEADN bytes of each frame are held back
 * and compared with the last frame's; a repeat is dropped whole */
#define HEADN 65536
static unsigned char gHead[HEADN], gPrevHead[HEADN];
static size_t gIn; static int gDropFrame; static long long gDups;
static void frameStart(void) {
    if (gIn && gIn < HEADN && !gDropFrame) put(gHead, gIn);   /* a short frame: pass what was held */
    gIn = 0; gDropFrame = 0;
}
static void data(const unsigned char *p, size_t n) {
    if (gIn < HEADN) {
        size_t k = n < HEADN - gIn ? n : HEADN - gIn;
        memcpy(gHead + gIn, p, k); gIn += k; p += k; n -= k;
        if (gIn == HEADN) {
            if (!memcmp(gHead, gPrevHead, HEADN)) { gDropFrame = 1; gDups++; }
            else { memcpy(gPrevHead, gHead, HEADN); if (gMark) put("UVCRAW-FRAME\0\0\0\0", 16); put(gHead, HEADN); }
        }
    } else gIn += n;
    if (n && !gDropFrame) put(p, n);
}
static void *writer(void *a) {
    (void)a;
    for (;;) {
        pthread_mutex_lock(&gMu);
        while (gWr == gRd && !gStop) pthread_cond_wait(&gCv, &gMu);
        unsigned long long w = gWr; pthread_mutex_unlock(&gMu);
        if (w == gRd && gStop) return NULL;
        if (w - gRd > LAG) { gSkip += w - gRd; gRd = w; continue; }   /* behind: skip to the newest (all puts are whole entries) */
        size_t o = (size_t)(gRd % RING), k = (size_t)(w - gRd); if (k > RING - o) k = RING - o;
        if (fwrite(gRing + o, 1, k, gOut) != k) { gStop = 1; return NULL; }
        fflush(gOut); gRd += k;
    }
}

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }

/* the VS interface's class-specific descriptors: formats (subtype 4 uncompressed, 6 MJPEG) and frames (5, 7) */
static void listFormats(const struct libusb_interface_descriptor *d) {
    const unsigned char *p = d->extra; int len = d->extra_length;
    while (len > 2 && p[0] >= 3 && p[0] <= len) {
        if (p[1] == 0x24) {
            if (p[2] == 0x04) fprintf(stderr, "format %d: uncompressed %.4s, %d frames\n", p[3], (const char *)p + 5, p[4]);
            else if (p[2] == 0x06) fprintf(stderr, "format %d: MJPEG, %d frames\n", p[3], p[4]);
            else if (p[2] == 0x05 || p[2] == 0x07) {
                int w = p[5] | p[6] << 8, h = p[7] | p[8] << 8;
                unsigned ival = p[21] | p[22] << 8 | p[23] << 16 | (unsigned)p[24] << 24;
                fprintf(stderr, "   frame %d: %dx%d, default %.2f fps\n", p[3], w, h, ival ? 1e7 / ival : 0);
            } else if (p[2] == 0x01) fprintf(stderr, "input header: %d formats, endpoint 0x%02X\n", p[3], p[6]);
        }
        len -= p[0]; p += p[0];
    }
}

/* first uncompressed format and its 1920x1080 frame (or the first frame) */
static int pickFormat(const struct libusb_interface_descriptor *d, int *fmt, int *frm, unsigned *ival) {
    const unsigned char *p = d->extra; int len = d->extra_length, cur = -1, found = 0;
    while (len > 2 && p[0] >= 3 && p[0] <= len) {
        if (p[1] == 0x24 && p[2] == 0x04) cur = p[3];
        if (p[1] == 0x24 && p[2] == 0x05 && cur > 0 && (*fmt == 0 || *fmt == cur)) {
            int w = p[5] | p[6] << 8, h = p[7] | p[8] << 8;
            if ((*frm && p[3] == *frm) || (!*frm && w == 1920 && h == 1080) || !found) {
                *fmt = cur; *frm = p[3]; *ival = p[21] | p[22] << 8 | p[23] << 16 | (unsigned)p[24] << 24; found = 1;
                if (*frm == p[3] && (w == 1920 && h == 1080)) return 1;
            }
        }
        len -= p[0]; p += p[0];
    }
    return found;
}

static int ctrl(int set, int req, int sel, unsigned char *buf, int n) {
    return libusb_control_transfer(H, (set ? 0x21 : 0xA1), req, sel << 8, gVsIf, buf, n, 1000);
}

static void LIBUSB_CALL onXfer(struct libusb_transfer *t) {
    if (gStop) return;
    if (t->status == LIBUSB_TRANSFER_COMPLETED || t->status == LIBUSB_TRANSFER_TIMED_OUT) {
        if (gIsoc) {
            for (int i = 0; i < t->num_iso_packets; i++) {
                struct libusb_iso_packet_descriptor *pk = &t->iso_packet_desc[i];
                if (pk->status || pk->actual_length < 2) continue;
                unsigned char *b = libusb_get_iso_packet_buffer_simple(t, i);
                int hl = b[0];
                if (hl < 2 || hl > (int)pk->actual_length) { gErrHdr++; continue; }
                int fid = b[1] & 1;
                if (fid != gLastFid) { gFrames++; gLastFid = fid; frameStart(); }
                data(b + hl, pk->actual_length - hl); gBytes += pk->actual_length - hl;
            }
        } else if (t->actual_length >= 2) {
            gXfers++; if (t->actual_length < gXmin) gXmin = t->actual_length; if (t->actual_length > gXmax) gXmax = t->actual_length;
            unsigned char *b = t->buffer; int hl = b[0];
            if (hl >= 2 && hl <= t->actual_length) {
                int fid = b[1] & 1;
                if (fid != gLastFid) { gFrames++; gLastFid = fid; frameStart(); }
                data(b + hl, t->actual_length - hl); gBytes += t->actual_length - hl;
            } else gErrHdr++;
        }
        if (gLimit >= 0 && gBytes >= gLimit) gStop = 1;
    } else if (t->status != LIBUSB_TRANSFER_CANCELLED) {
        fprintf(stderr, "uvcraw: transfer status %d\n", t->status);
        if (t->status == LIBUSB_TRANSFER_NO_DEVICE) gStop = 1;
    }
    if (!gStop) libusb_submit_transfer(t);
}

int main(int argc, char **argv) {
    int info = 0, fmt = 0, frm = 0; const char *out = NULL;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--info")) info = 1;
        else if (!strcmp(argv[i], "--mark")) gMark = 1;
        else if (!strcmp(argv[i], "-f") && i + 1 < argc) fmt = atoi(argv[++i]);
        else if (!strcmp(argv[i], "-r") && i + 1 < argc) frm = atoi(argv[++i]);
        else if (!strcmp(argv[i], "-n") && i + 1 < argc) gLimit = atoll(argv[++i]);
        else if (!strcmp(argv[i], "-o") && i + 1 < argc) out = argv[++i];
        else { fprintf(stderr, "usage: uvcraw [--info] [--mark] [-f FORMAT] [-r FRAME] [-n BYTES] [-o FILE]\n"); return 2; }
    }
    gOut = out ? fopen(out, "wb") : stdout;
    if (!gOut) { perror(out); return 1; }
    if (libusb_init(NULL)) { fprintf(stderr, "uvcraw: libusb_init failed\n"); return 1; }
    H = libusb_open_device_with_vid_pid(NULL, VID, PID);
    if (!H) { fprintf(stderr, "uvcraw: card %04X:%04X not found or not openable\n", VID, PID); return 1; }
    struct libusb_config_descriptor *cfg;
    if (libusb_get_active_config_descriptor(libusb_get_device(H), &cfg)) { fprintf(stderr, "uvcraw: no config\n"); return 1; }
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
                    if (a == 0 && type == 2) { gEp = ep->bEndpointAddress; gIsoc = 0; gMaxPkt = ep->wMaxPacketSize; }
                }
            }
        }
    }
    if (gVsIf < 0 || !vs0) { fprintf(stderr, "uvcraw: no video streaming interface\n"); return 1; }
    if (info) { listFormats(vs0); return 0; }
    if (gEp < 0) { fprintf(stderr, "uvcraw: the card streams isochronously: not written yet\n"); return 1; }

    libusb_set_auto_detach_kernel_driver(H, 1);
    int r;
    if (gVcIf >= 0 && (r = libusb_claim_interface(H, gVcIf))) fprintf(stderr, "uvcraw: claim control interface %d: %s (going on)\n", gVcIf, libusb_error_name(r));
    if ((r = libusb_claim_interface(H, gVsIf))) {
        fprintf(stderr, "uvcraw: claim streaming interface %d: %s\n", gVsIf, libusb_error_name(r));
        if (r == LIBUSB_ERROR_ACCESS && geteuid() != 0)
            fprintf(stderr, "uvcraw: macOS's camera service (UVCAssistant) holds the card; libusb can take the device over from it only as root: run with sudo\n");
        return 1;
    }

    unsigned ival = 0;
    if (!pickFormat(vs0, &fmt, &frm, &ival)) { fprintf(stderr, "uvcraw: no uncompressed format\n"); return 1; }
    unsigned char pc[48]; memset(pc, 0, sizeof pc);
    pc[0] = 1; pc[2] = fmt; pc[3] = frm; memcpy(pc + 4, &ival, 4);          /* bmHint: frame interval fixed */
    int pl = 34;                                                            /* UVC 1.1 probe length; 1.5 is 48 */
    if ((r = ctrl(1, 0x01, 1, pc, pl)) < 0) { pl = 26; r = ctrl(1, 0x01, 1, pc, pl); }   /* SET_CUR PROBE */
    if (r < 0) { fprintf(stderr, "uvcraw: probe set: %s\n", libusb_error_name(r)); return 1; }
    if ((r = ctrl(0, 0x81, 1, pc, pl)) < 0) { fprintf(stderr, "uvcraw: probe get: %s\n", libusb_error_name(r)); return 1; }
    unsigned maxFrame = pc[18] | pc[19] << 8 | pc[20] << 16 | (unsigned)pc[21] << 24;
    unsigned maxPay = pc[22] | pc[23] << 8 | pc[24] << 16 | (unsigned)pc[25] << 24;
    if ((r = ctrl(1, 0x01, 2, pc, pl)) < 0) { fprintf(stderr, "uvcraw: commit: %s\n", libusb_error_name(r)); return 1; }  /* SET_CUR COMMIT */
    fprintf(stderr, "uvcraw: format %d frame %d, %.2f fps, frame %u bytes, payload %u bytes, bulk endpoint 0x%02X\n",
            fmt, frm, (pc[4] | pc[5] << 8 | pc[6] << 16) ? 1e7 / (pc[4] | pc[5] << 8 | pc[6] << 16 | (unsigned)pc[7] << 24) : 0.0, maxFrame, maxPay, gEp);
    if (maxPay == 0 || maxPay > (16u << 20)) maxPay = 512 * 1024;

    gRing = malloc(RING); pthread_t wt; pthread_create(&wt, NULL, writer, NULL);
    libusb_clear_halt(H, gEp);   /* a run stopped mid-transfer can leave the endpoint stalled */
    signal(SIGINT, onsig); signal(SIGTERM, onsig); signal(SIGPIPE, onsig);
    struct libusb_transfer *x[NXFER];
    for (int i = 0; i < NXFER; i++) {
        x[i] = libusb_alloc_transfer(0);
        unsigned char *buf = malloc(maxPay);
        libusb_fill_bulk_transfer(x[i], H, gEp, buf, maxPay, onXfer, NULL, 1000);
        if ((r = libusb_submit_transfer(x[i]))) { fprintf(stderr, "uvcraw: submit: %s\n", libusb_error_name(r)); return 1; }
    }
    double t0 = now(), tl = t0; long long b0 = 0, f0 = 0;
    while (!gStop) {
        struct timeval tv = {0, 100000};
        libusb_handle_events_timeout_completed(NULL, &tv, NULL);
        double t = now();
        if (t - tl >= 5) {
            fprintf(stderr, "uvcraw: %.0f s: %.1f MB/s, %.2f frames/s, bad headers %lld, repeats dropped %lld, dropped %lld MB, backlog skipped %lld MB, transfers %lld (bytes min %lld avg %lld max %lld)\n", t - t0, (gBytes - b0) / (t - tl) / 1e6, (gFrames - f0) / (t - tl), gErrHdr, gDups, gDrop >> 20, gSkip >> 20,
                    gXfers, gXmin, gXfers ? gBytes / gXfers : 0, gXmax);
            tl = t; b0 = gBytes; f0 = gFrames;
        }
    }
    for (int i = 0; i < NXFER; i++) libusb_cancel_transfer(x[i]);
    struct timeval tv = {0, 200000};
    libusb_handle_events_timeout_completed(NULL, &tv, NULL);
    libusb_set_interface_alt_setting(H, gVsIf, 0);
    libusb_release_interface(H, gVsIf);
    if (gVcIf >= 0) libusb_release_interface(H, gVcIf);
    pthread_mutex_lock(&gMu); pthread_cond_signal(&gCv); pthread_mutex_unlock(&gMu); pthread_join(wt, NULL);
    libusb_close(H); libusb_exit(NULL);
    fprintf(stderr, "uvcraw: dropped %lld MB; %lld bytes, %lld frames, %lld transfers (bytes min %lld avg %lld max %lld)\n", gDrop >> 20, gBytes, gFrames, gXfers, gXmin, gXfers ? gBytes / gXfers : 0, gXmax);
    return 0;
}
