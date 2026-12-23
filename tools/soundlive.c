// The repair of soundfix.py for live sound (used by avview4.py through soundlive.py): the same idea, a short piece at a time.
// In the card's converting mode a sound entry's bytes come back only to about one step: a step in the right high byte is 256 in the sample
// (static), and the left high byte is known only to a range. For each sample all values that fit are kept; first the choice with the smoothest curve
// (Viterbi on second differences), then changes that make the sound easier to predict from its own past (linear prediction).
// A game set to mono sends the same sample on both sides: the values that fit are far fewer then. Seen from the entries themselves, piece by piece.
// Works on HOP samples at a time and looks LOOK samples ahead, so the sound comes at most HOP + LOOK samples later.
// build: cc -O3 -shared -fPIC -o tools/soundlive.dylib tools/soundlive.c
// SPDX-License-Identifier: GPL-3.0-or-later
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define HOP 256
#define LOOK 192
#define ACT (HOP + LOOK)
#define CTX 1600
#define N (CTX + ACT)
#define K 14
#define P 24
typedef struct { double c[K], w[K], v[K]; int lo[K], n; } Cand;      // values, cost while predicting, cost while smoothing
typedef struct {
    int m[12]; double inv[9], off[3]; int lev0[256], lev1[256];
    uint8_t in[ACT * 4]; int have, mono, nomono;
    double past[2][CTX];
} State;
static int wrap(int v) { return ((v + 32768) & 65535) - 32768; }

void *sl_new(const int *m) {
    State *s = calloc(1, sizeof *s); if (!s) return 0;
    memcpy(s->m, m, sizeof s->m); double a[9], *v = s->inv;
    for (int i = 0; i < 9; i++) a[i] = m[i] / 4096.0;
    double d = a[0] * (a[4] * a[8] - a[5] * a[7]) - a[1] * (a[3] * a[8] - a[5] * a[6]) + a[2] * (a[3] * a[7] - a[4] * a[6]);
    if (d == 0) { free(s); return 0; }
    v[0] = (a[4] * a[8] - a[5] * a[7]) / d; v[1] = (a[2] * a[7] - a[1] * a[8]) / d; v[2] = (a[1] * a[5] - a[2] * a[4]) / d;
    v[3] = (a[5] * a[6] - a[3] * a[8]) / d; v[4] = (a[0] * a[8] - a[2] * a[6]) / d; v[5] = (a[2] * a[3] - a[0] * a[5]) / d;
    v[6] = (a[3] * a[7] - a[4] * a[6]) / d; v[7] = (a[1] * a[6] - a[0] * a[7]) / d; v[8] = (a[0] * a[4] - a[1] * a[3]) / d;
    s->off[0] = m[9] / 4096.0; s->off[1] = 128 + m[10] / 4096.0; s->off[2] = 128 + m[11] / 4096.0;
    for (int l = 0; l < 256; l++) { s->lev0[l] = 0; s->lev1[l] = 255; }
    for (int h = 255; h >= 0; h--) s->lev0[(1225 * 192 + 467 * h + 256) >> 12] = h - 1;           // one more either way: the card rounds its own way
    for (int h = 0; h < 256; h++) s->lev1[(1225 * 192 + 467 * h + 256) >> 12] = h + 1;
    return s;
}
void sl_free(void *s) { free(s); }

static void right(const State *s, const uint8_t *g, Cand *o) {
    int y = g[0], cb = g[1], cr = g[3], x[3]; const int *m = s->m; double q[3] = { y + .5 - s->off[0], cb + .5 - s->off[1], cr + .5 - s->off[2] }, xr[3];
    for (int i = 0; i < 3; i++) { xr[i] = s->inv[3 * i] * q[0] + s->inv[3 * i + 1] * q[1] + s->inv[3 * i + 2] * q[2]; x[i] = (int)lrint(xr[i]); }
    o->n = 0;
    for (int dg = -1; dg <= 1; dg++) {
        double best = 1e6; int e0 = 0, br = 0, val = 0, G = x[1] + dg; if (G < 0 || G > 255) continue;
        for (int r = x[0] - 1; r <= x[0] + 1; r++) for (int b = x[2] - 1; b <= x[2] + 1; b++) {
            if (r < 0 || r > 255 || b < 0 || b > 255) continue;
            int e = abs(((m[0] * r + m[1] * G + m[2] * b + m[9]) >> 12) - y) + abs(((m[3] * r + m[4] * G + m[5] * b + m[10]) >> 12) + 128 - cb) + abs(((m[6] * r + m[7] * G + m[8] * b + m[11]) >> 12) + 128 - cr);
            double c = e + .02 * ((r - xr[0]) * (r - xr[0]) + (b - xr[2]) * (b - xr[2]));
            if (c < best) { best = c; e0 = e; br = r; val = wrap(G << 8 | b); }
        }
        if (best < 1e6) { int k = o->n++; o->c[k] = val; o->lo[k] = br; o->w[k] = 3.0 * e0; o->v[k] = 3600.0 * e0 * e0; }
    }
    if (!o->n) { o->n = 1; o->c[0] = 0; o->lo[0] = 0; o->w[0] = o->v[0] = 0; }                       // outside every colour: not a sound entry at all
}
static void left(const State *s, const uint8_t *g, int lo, Cand *o) {
    int a = s->lev0[g[2]], z = s->lev1[g[2]]; o->n = 0;
    for (int h = a; h <= z && o->n < K; h++) {
        if (h < 0 || h > 255) continue;
        int k = o->n++, edge = h == a || h == z; o->c[k] = wrap(h << 8 | (lo & 255)); o->w[k] = edge ? 3 : 0; o->v[k] = edge ? 3600 : 0; o->lo[k] = 0;
    }
}
// the values that fit if left and right are the same sample; returns how far the best one is off the card's own formula (99: none fits)
static int both(const State *s, const uint8_t *g, Cand *o) {
    int y = g[0], cb = g[1], cr = g[3], x[3], low = 99; const int *m = s->m; double q[3] = { y + .5 - s->off[0], cb + .5 - s->off[1], cr + .5 - s->off[2] };
    for (int i = 0; i < 3; i++) x[i] = (int)lrint(s->inv[3 * i] * q[0] + s->inv[3 * i + 1] * q[1] + s->inv[3 * i + 2] * q[2]);
    int b0 = (x[0] < x[2] ? x[0] : x[2]) - 1, b1 = (x[0] > x[2] ? x[0] : x[2]) + 1; o->n = 0;
    if (b1 - b0 > 6) return 99;                                                                    // the two low bytes are too far apart
    for (int G = x[1] - 1; G <= x[1] + 1; G++) {
        int e0 = 99, v = 0; if (G < 0 || G > 255 || G < s->lev0[g[2]] || G > s->lev1[g[2]]) continue;
        for (int b = b0; b <= b1; b++) {
            if (b < 0 || b > 255) continue;
            int e = abs(((m[0] * b + m[1] * G + m[2] * b + m[9]) >> 12) - y) + abs(((m[3] * b + m[4] * G + m[5] * b + m[10]) >> 12) + 128 - cb) + abs(((m[6] * b + m[7] * G + m[8] * b + m[11]) >> 12) + 128 - cr);
            if (e < e0) { e0 = e; v = wrap(G << 8 | b); }
        }
        if (e0 < 99) { int k = o->n++; o->c[k] = v; o->lo[k] = v & 255; o->w[k] = 40.0 * e0; o->v[k] = 1e5 * e0 * e0; if (e0 < low) low = e0; }
    }
    return low;
}
// one value for each sample so that the curve goes on smoothly from the two before (p2, p1)
static void smooth(const Cand *c, int n, double p2, double p1, int *k) {
    static _Thread_local double best[K][K], next[K][K]; static _Thread_local int8_t back[ACT][K][K]; double a[K], b[K]; int na = 1, nb = 1; a[0] = p2; b[0] = p1; best[0][0] = 0;
    for (int t = 0; t < n; t++) {
        double low = 1e300;
        for (int j = 0; j < nb; j++) for (int l = 0; l < c[t].n; l++) {
            double v = 1e300; int w = 0, e = c[t].c[l] - 2 * b[j];
            for (int i = 0; i < na; i++) { double d = a[i] + e; d = d * d + best[i][j]; if (d < v) { v = d; w = i; } }
            next[j][l] = v + c[t].v[l]; back[t][j][l] = (int8_t)w; if (next[j][l] < low) low = next[j][l];
        }
        na = nb; memcpy(a, b, sizeof a); nb = c[t].n; memcpy(b, c[t].c, sizeof b);
        for (int i = 0; i < na; i++) for (int j = 0; j < nb; j++) best[i][j] = next[i][j] - low;
    }
    int i = 0, j = 0; double v = 1e300;
    for (int x = 0; x < na; x++) for (int y = 0; y < nb; y++) if (best[x][y] < v) { v = best[x][y]; i = x; j = y; }
    for (int t = n - 1; t >= 0; t--) { k[t] = j; int x = back[t][i][j]; j = i; i = x; }
}
static void lpc(const double *y, int n, double *a) {
    static _Thread_local double x[N], win[N]; static _Thread_local int wn; double r[P + 1], t[P + 1];
    if (wn != n) { for (int i = 0; i < n; i++) win[i] = .5 - .5 * cos(2 * M_PI * i / (n - 1)); wn = n; }
    for (int i = 0; i < n; i++) x[i] = y[i] * win[i];
    for (int l = 0; l <= P; l++) { double q = 0; for (int i = l; i < n; i++) q += x[i] * x[i - l]; r[l] = q; }
    r[0] = r[0] * (1 + 1e-6) + 1; memset(a, 0, (P + 1) * sizeof *a); a[0] = 1; double e = r[0];
    for (int i = 1; i <= P; i++) {
        double q = r[i]; for (int j = 1; j < i; j++) q += a[j] * r[i - j];
        q = -q / e; memcpy(t, a, sizeof t); for (int j = 1; j < i; j++) a[j] = t[j] + q * t[i - j];
        a[i] = q; e *= 1 - q * q;
    }
}
static int cmp(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return (x > y) - (x < y); }
// y: CTX settled samples, then n open ones (choices k). Change the open ones whose change leaves less over after prediction.
static void refine(double *y, const Cand *c, int n, int *k) {
    int M = CTX + n; double top = 0; static _Thread_local double e[N + P], ab[N], g[ACT], v[ACT]; int pick[ACT];
    for (int i = 0; i < M; i++) if (fabs(y[i]) > top) top = fabs(y[i]);
    if (top < 200) return;
    for (int round = 0; round < 4; round++) {
        double a[P + 1], aa[P + 4] = { 0 }; int changed = 0; lpc(y, M, a);
        for (int l = 0; l <= P; l++) for (int i = l; i <= P; i++) aa[l] += a[i] * a[i - l];
        for (int t = P; t < M + P; t++) { double q = 0; for (int i = 0; i <= P; i++) if (t - i < M) q += a[i] * y[t - i]; e[t] = q; }
        for (int t = P; t < M; t++) ab[t - P] = fabs(e[t]);
        qsort(ab, M - P, sizeof *ab, cmp); double s2 = ab[(M - P) / 2]; s2 = s2 * s2 * 2.2; if (s2 < 25) s2 = 25;
        for (int i = 0; i < n; i++) { double q = 0; for (int j = 0; j <= P; j++) q += a[j] * e[CTX + i + j]; g[i] = q; }        // half the slope at each open sample
        #define MOVE(i, to) do { double d_ = c[i].c[to] - y[CTX + (i)]; y[CTX + (i)] = c[i].c[to]; k[i] = (to); \
            for (int l_ = -P; l_ <= P; l_++) if ((i) + l_ >= 0 && (i) + l_ < n) g[(i) + l_] += d_ * aa[abs(l_)]; } while (0)
        #define GAIN(i, j, d) (2 * (d) * g[i] + (d) * (d) * aa[0] + s2 * (c[i].w[j] - c[i].w[k[i]]))
        for (int it = 0; it < 40; it++) {
            int any = 0;
            for (int i = 0; i < n; i++) { v[i] = 0; for (int j = 0; j < c[i].n; j++) { double d = c[i].c[j] - y[CTX + i], q = GAIN(i, j, d); if (q < v[i]) { v[i] = q; pick[i] = j; } } if (v[i] >= -1e-6 * aa[0] - 1) v[i] = 0; }
            for (int i = 0; i < n; i++) {
                if (v[i] == 0) continue;
                int ok = 1; for (int l = i - P < 0 ? 0 : i - P; l <= i + P && l < n; l++) if (v[l] < v[i] || (v[l] == v[i] && l < i)) { ok = 0; break; }
                if (ok) { MOVE(i, pick[i]); any++; }
            }
            changed += any; if (!any) break;
        }
        for (int it = 0; it < 12; it++) {              // two samples up to 3 apart that only help together
            int done = 0;
            for (int q = 1; q <= 3 && !done; q++) for (int i = 0; i + q < n; i++) {
                double G1[K], G2[K], d1[K], d2[K], b = -1 - 1e-6 * aa[0]; int x = -1, z = -1, i2 = i + q;
                for (int j = 0; j < c[i].n; j++) { d1[j] = c[i].c[j] - y[CTX + i]; G1[j] = GAIN(i, j, d1[j]); }
                for (int j = 0; j < c[i2].n; j++) { d2[j] = c[i2].c[j] - y[CTX + i2]; G2[j] = GAIN(i2, j, d2[j]); }
                for (int j = 0; j < c[i].n; j++) for (int l = 0; l < c[i2].n; l++) { double t = G1[j] + G2[l] + 2 * aa[q] * d1[j] * d2[l]; if (t < b) { b = t; x = j; z = l; } }
                if (x >= 0) { MOVE(i, x); MOVE(i2, z); done++; }
            }
            changed += done; if (!done) break;
        }
        if (!changed) break;
    }
}
static int step(State *s, int n, int out, int16_t *o) {
    static _Thread_local Cand c[ACT]; static _Thread_local double y[N]; int k[ACT], lo[ACT], hit = 0, off = 0;
    for (int i = 0; i < n; i++) { int e = both(s, s->in + 4 * i, c + i); hit += e == 0; off += e > 1; }      // mono: 96 % fit exactly and all within one step; stereo: about 1 %
    s->mono = !s->nomono && hit >= .85 * n && off <= .01 * n;
    if (s->mono) for (int i = 0; i < n; i++) if (!c[i].n) right(s, s->in + 4 * i, c + i);
    for (int ch = 1; ch >= 0; ch--) {                 // the right side first: its choice says which left low byte goes with it
        if (!s->mono) for (int i = 0; i < n; i++) { if (ch) right(s, s->in + 4 * i, c + i); else left(s, s->in + 4 * i, lo[i], c + i); }
        double *p = s->past[ch]; smooth(c, n, p[CTX - 2], p[CTX - 1], k);
        memcpy(y, p, CTX * sizeof *y); for (int i = 0; i < n; i++) y[CTX + i] = c[i].c[k[i]];
        refine(y, c, n, k);
        if (ch) for (int i = 0; i < n; i++) lo[i] = c[i].lo[k[i]];
        for (int i = 0; i < out; i++) o[2 * i + ch] = (int16_t)y[CTX + i];
        memmove(p, y + out, CTX * sizeof *p);
        if (s->mono) { memcpy(s->past[0], p, CTX * sizeof *p); for (int i = 0; i < out; i++) o[2 * i] = o[2 * i + 1]; break; }
    }
    memmove(s->in, s->in + 4 * out, 4 * (n - out)); s->have = n - out; return out;
}
int sl_mono(void *s) { return ((State *)s)->mono; }      // 1: the last piece was mono
void sl_usemono(void *s, int on) { ((State *)s)->nomono = !on; }      // 0: repair mono sound like stereo
// in: n entries of 4 bytes (Y0 Cb Y1 Cr). out: left, right, ...; room for n + ACT samples. end: no more is coming for now, give out everything. Returns the samples given out.
int sl_push(void *h, const uint8_t *in, int n, int end, int16_t *out) {
    State *s = h; int got = 0;
    while (n > 0) {
        int t = ACT - s->have; if (t > n) t = n;
        memcpy(s->in + 4 * s->have, in, 4 * t); s->have += t; in += 4 * t; n -= t;
        if (s->have == ACT) got += step(s, ACT, HOP, out + 2 * got);
    }
    if (end && s->have) got += step(s, s->have, s->have, out + 2 * got);
    return got;
}
