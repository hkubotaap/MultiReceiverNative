/* Copyright (C) 2026 AMBE+2 PC reference codec contributors
 * SPDX-License-Identifier: GPL-3.0-only
 * See LICENSE and NOTICE.md at the project root.
 */

/*
 * ambe2.c — C port of ambe2/decoder.py + ambe2/bitio.py (AMBE2_DECODER_SPEC.md v0.13,
 * profile HR-PUBLIC-ALLFRAMES-v1). Section numbers refer to the spec.
 *
 * Integers (bits, FEC, PN, LCGs, tau, tone phase) are exact and identical to the
 * Python reference. Signal values are IEEE754 double with the same formulas; the
 * FFT and summation order differ from numpy, so floats agree to ~1e-12 relative
 * and PCM16 to the rounding boundary (see tests/test_c_port.py).
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "ambe2.h"
#include "ambe2_tables.h"

#define N 160
#define MAXL 56
#define PI 3.14159265358979323846

/* ------------------------------------------------------------------ state */
typedef ambe2_state state_t;

struct ambe2_decoder { state_t st; double shelf; };

typedef struct {
    double f;
    int L;
    double v[MAXL + 1], vbar[MAXL + 1], M[MAXL + 1], E[MAXL + 1];
} model_t;

/* ------------------------------------------------------------- constants */
static int g_init;
static void init_idct(void);
static uint32_t g_syndrome[2048];
static double g_gamma_w, g_ws_n[N], g_ws_nmn[N], g_ola_den[N], g_ws_support[209];
static double g_prba_basis[8][8];
static double g_tw_re[128], g_tw_im[128];
static int g_rev[256];

static double ws(double n)
{
    double a = fabs(n);
    return a <= 55 ? 1.0 : (a <= 105 ? (105 - a) / 50 : 0.0);
}

static uint32_t g23_encode(uint32_t u)
{
    uint32_t w = 0;
    for (int bit = 0; bit < 12; bit++)
        if ((u >> bit) & 1) w ^= G23_ROWS[bit];
    return w;
}

static int popcount32(uint32_t x)
{
    int c = 0;
    while (x) { x &= x - 1; c++; }
    return c;
}

static void add_pattern(uint32_t p)
{
    uint32_t s = (p & 0x7FF) ^ (g23_encode(p >> 11) & 0x7FF);
    g_syndrome[s] = p;
}

static void init_constants(void)
{
    if (g_init) return;
    add_pattern(0);
    for (int a = 0; a < 23; a++) {
        add_pattern(1u << a);
        for (int b = a + 1; b < 23; b++) {
            add_pattern((1u << a) | (1u << b));
            for (int c = b + 1; c < 23; c++) add_pattern((1u << a) | (1u << b) | (1u << c));
        }
    }
    double swr = 0, swr2 = 0, sws2 = 0;
    for (int i = 0; i < 221; i++) { swr += WR[i]; swr2 += WR[i] * WR[i]; }
    for (int i = 0; i < 209; i++) {
        g_ws_support[i] = ws(i - 104);
        sws2 += g_ws_support[i] * g_ws_support[i];
    }
    g_gamma_w = swr * sqrt(sws2 / swr2);
    for (int n = 0; n < N; n++) {
        g_ws_n[n] = ws(n);
        g_ws_nmn[n] = ws(n - N);
        g_ola_den[n] = g_ws_n[n] * g_ws_n[n] + g_ws_nmn[n] * g_ws_nmn[n];
    }
    for (int k = 0; k < 8; k++)
        for (int i = 0; i < 8; i++) g_prba_basis[k][i] = cos(PI * k * (i + 1 - 0.5) / 8);
    for (int k = 0; k < 128; k++) {
        g_tw_re[k] = cos(2 * PI * k / 256);
        g_tw_im[k] = -sin(2 * PI * k / 256);
    }
    for (int i = 0; i < 256; i++) {
        int r = 0;
        for (int b = 0; b < 8; b++) r |= ((i >> b) & 1) << (7 - b);
        g_rev[i] = r;
    }
    init_idct();
    g_init = 1;
}

/* in-place forward DFT X[m] = sum x[n] exp(-2 pi i m n / 256) */
static void fft256(double *re, double *im)
{
    for (int i = 0; i < 256; i++) {
        int j = g_rev[i];
        if (j > i) {
            double t = re[i]; re[i] = re[j]; re[j] = t;
            t = im[i]; im[i] = im[j]; im[j] = t;
        }
    }
    for (int size = 2; size <= 256; size <<= 1) {
        int half = size >> 1, step = 256 / size;
        for (int start = 0; start < 256; start += size)
            for (int k = 0; k < half; k++) {
                double wr = g_tw_re[k * step], wi = g_tw_im[k * step];
                int a = start + k, b = a + half;
                double tr = re[b] * wr - im[b] * wi, ti = re[b] * wi + im[b] * wr;
                re[b] = re[a] - tr; im[b] = im[a] - ti;
                re[a] += tr; im[a] += ti;
            }
    }
}

/* ------------------------------------------------------------- bit I/O */
static int get_bit(const uint8_t *data, int i) { return (data[i >> 3] >> (7 - (i & 7))) & 1; }

static void split_bits(const int *bits, const int *widths, int nw, uint32_t *words)
{
    int pos = 0;
    for (int w = 0; w < nw; w++) {
        uint32_t v = 0;
        for (int k = 0; k < widths[w]; k++) v = (v << 1) | (uint32_t)bits[pos++];
        words[w] = v;
    }
}

static const int U_WIDTHS[4] = {12, 12, 11, 14};
static const int C_WIDTHS[4] = {24, 23, 11, 14};

static int import_c(const uint8_t *data, int len, int format, uint32_t c[4])
{
    if (len != 9) return AMBE2_INPUT_INVALID;
    int bits[72];
    for (int i = 0; i < 72; i++) bits[i] = get_bit(data, i);
    if (format == AMBE2_CODE72) { split_bits(bits, C_WIDTHS, 4, c); return AMBE2_OK; }
    c[0] = c[1] = c[2] = c[3] = 0;
    for (int s = 0; s < 36; s++)
        for (int k = 0; k < 2; k++) c[INTERLEAVE[s][k][0]] |= (uint32_t)bits[2 * s + k] << INTERLEAVE[s][k][1];
    return AMBE2_OK;
}

static int import_u49(const uint8_t *data, int len, int format, uint32_t u[4])
{
    if (len != 7 || (data[6] & 0x7F)) return AMBE2_INPUT_INVALID;
    int t[49], p[49];
    for (int i = 0; i < 49; i++) t[i] = get_bit(data, i);
    if (format == AMBE2_T49) {
        for (int j = 0; j < 49; j++) p[T49_Q[j]] = t[j];     /* DATASET-T49-COL18-v1 */
    } else {
        memcpy(p, t, sizeof p);
    }
    split_bits(p, U_WIDTHS, 4, u);
    return AMBE2_OK;
}

static void u_to_b(const uint32_t u[4], int b[9])
{
    for (int i = 0; i < 9; i++) b[i] = 0;
    for (int p = 0; p < 49; p++) {
        const uint8_t *m = BITMAP[p];
        b[m[2]] |= (int)((u[m[0]] >> m[1]) & 1) << m[3];
    }
}

static uint32_t pn_mask(uint32_t u0)
{
    uint32_t pr = 16 * u0, mask = 0;
    for (int n = 1; n < 24; n++) {
        pr = (173 * pr + 13849) % 65536;
        mask |= (pr >> 15) << (23 - n);
    }
    return mask;
}

static void g23_decode(uint32_t y, uint32_t *u, int *dist)
{
    uint32_t s = (y & 0x7FF) ^ (g23_encode(y >> 11) & 0x7FF);
    uint32_t e = g_syndrome[s];
    *u = (y ^ e) >> 11;
    *dist = popcount32(e);
}

/* FEC-HARD-P23-v1 (§4.1.1) */
static void fec_decode(const uint32_t c[4], uint32_t u[4], int *e0, int *e1, int *failure)
{
    int d23, d1;
    g23_decode(c[0] >> 1, &u[0], &d23);
    int delta = (int)(c[0] & 1) ^ (popcount32(g23_encode(u[0])) & 1);
    *e0 = d23 + delta;
    g23_decode(c[1] ^ pn_mask(u[0]), &u[1], &d1);
    *e1 = d1;
    u[2] = c[2];
    u[3] = c[3];
    *failure = (*e0 == 4);
}

/* ------------------------------------------------------------- parameters */
static int classify(const uint32_t u[4], int b[9])
{
    if ((u[0] >> 6) == 63) return -1;                    /* TONE_MARKER */
    u_to_b(u, b);
    if (b[0] <= 119) return AMBE2_WIRE_VOICE;
    if (b[0] <= 123) return AMBE2_WIRE_ERASURE;
    if (b[0] <= 125) return AMBE2_WIRE_SILENCE;
    return AMBE2_WIRE_INVALID_TONE_MARKER;
}

/* inverse DCT bases cos(pi (k)(j-1/2)/J) for J = 1..17, computed once */
static double g_idct[18][17][17];

static void init_idct(void)
{
    for (int J = 1; J <= 17; J++)
        for (int k = 0; k < J; k++)
            for (int j = 1; j <= J; j++) g_idct[J][k][j - 1] = cos(PI * (double)(k * (j - 0.5)) / J);
}

static void idct(const double *coefs, int n, int length, double *out)
{
    for (int j = 0; j < length; j++) {
        double s = 0;
        for (int k = 0; k < n; k++) s += (k == 0 ? 1.0 : 2.0) * coefs[k] * g_idct[length][k][j];
        out[j] = s;
    }
}

/* PRBA + HOC -> T[0..L-1] (§7.2/7.3) */
static void spectral_T(const int b[9], int L, double *T)
{
    double G[8] = {0}, R[8];
    for (int i = 0; i < 3; i++) G[1 + i] = PRBA24[b[3]][i];
    for (int i = 0; i < 4; i++) G[4 + i] = PRBA58[b[4]][i];
    for (int i = 0; i < 8; i++) {
        double s = 0;
        for (int k = 0; k < 8; k++) s += (k == 0 ? 1.0 : 2.0) * G[k] * g_prba_basis[k][i];
        R[i] = s;
    }
    const uint8_t *J = BLOCKS[L - 9];
    int pos = 0;
    for (int blk = 0; blk < 4; blk++) {
        int Ji = J[blk];
        double C[17] = {0};
        C[0] = (R[2 * blk] + R[2 * blk + 1]) / 2;
        C[1] = (R[2 * blk] - R[2 * blk + 1]) / (2 * sqrt(2.0));
        const double *H = HOC[blk][b[5 + blk]];
        for (int k = 3; k <= (Ji < 6 ? Ji : 6); k++) C[k - 1] = H[k - 3];
        idct(C, Ji, Ji, T + pos);
        pos += Ji;
    }
}

/* (§6, §7) -> f, L, v[1..L], gamma, lam[1..L], M[1..L] */
static void reconstruct(const int b[9], int voice, const state_t *st, double *f, int *L, double *v,
                        double *gamma, double *lam, double *M)
{
    if (voice) {
        *f = PITCH_F[b[0]];
        *L = PITCH_L[b[0]];
        for (int l = 1; l <= *L; l++)
            v[l] = VUV[b[1]][(16 * l * (int64_t)PITCH_FMICRO[b[0]]) / 1000000];   /* M500-CENTER-v1 */
    } else {
        *f = 1.0 / 32;
        *L = 14;
        for (int l = 1; l <= *L; l++) v[l] = 0;
    }
    int n = *L;
    double omega = 2 * PI * *f;
    *gamma = GAIN[b[2]] + 0.5 * st->last_gamma;
    double T[MAXL];
    spectral_T(b, n, T);
    int lastL = st->last_L;
    double ext[2 * MAXL + 4];
    for (int k = 0; k <= lastL; k++) ext[k] = k == 0 ? st->last_lambda[1] : st->last_lambda[k];
    for (int k = lastL + 1; k < 2 * MAXL + 4; k++) ext[k] = st->last_lambda[lastL];
    double P[MAXL + 1], sumP = 0, sumT = 0;
    for (int l = 1; l <= n; l++) {
        double x = ((double)lastL / n) * l;
        int q = (int)floor(x);
        double d = x - q;
        P[l] = (1 - d) * ext[q] + d * ext[q + 1];
        sumP += P[l];
        sumT += T[l - 1];
    }
    double Gamma = *gamma - 0.5 * log2((double)n) - sumT / n;
    double uv = 0.2046 / sqrt(omega);
    for (int l = 1; l <= n; l++) {
        lam[l] = T[l - 1] + 0.65 * P[l] - 0.65 * sumP / n + Gamma;
        double m = exp(0.693 * lam[l]);
        M[l] = v[l] == 1 ? m : uv * m;
    }
}

/* HR-HIGHBAND-SHELF-v1: optional amplitude shelf after energy renormalisation. */
static double high_band_shelf(double hz, double gain)
{
    double t = (hz - 2500.0) / 500.0;
    double down = (3800.0 - hz) / 200.0;
    if (down < t) t = down;
    if (t <= 0.0) return 1.0;
    if (t > 1.0) t = 1.0;
    return 1.0 + (gain - 1.0) * t;
}

static void enhance(const double *M, double omega, int L, double SEprev, double shelf,
                    double *E, double *SE, double *RM0o)
{
    double RM0 = 0, RM1 = 0, sumEp2 = 0, Ep[MAXL + 1];
    for (int l = 1; l <= L; l++) {
        double m2 = M[l] * M[l];
        RM0 += m2;
        RM1 += m2 * cos(omega * l);
    }
    for (int l = 1; l <= L; l++) {
        if (8 * l <= L) {
            Ep[l] = M[l];
        } else {
            double W = sqrt(M[l]) * pow(0.96 * (RM0 * RM0 + RM1 * RM1 - 2 * RM0 * RM1 * cos(omega * l))
                                        / (omega * RM0 * (RM0 * RM0 - RM1 * RM1)), 0.25);
            double w = W > 0.5 ? W : 0.5;
            Ep[l] = M[l] * (w < 1.2 ? w : 1.2);
        }
        sumEp2 += Ep[l] * Ep[l];
    }
    double a = sqrt(RM0 / sumEp2);
    for (int l = 1; l <= L; l++) E[l] = a * Ep[l];
    if (shelf != 1.0) {
        double hz_per_harmonic = omega * (8000.0 / (2 * PI));
        for (int l = 1; l <= L; l++) E[l] *= high_band_shelf(hz_per_harmonic * l, shelf);
    }
    double se = 0.95 * SEprev + 0.05 * RM0;
    *SE = se > 10000.0 ? se : 10000.0;
    *RM0o = RM0;
}

/* ------------------------------------------------------------- synthesis */
#ifdef AMBE2_EXPERIMENTAL_PHASE
/* Optional synthesis experiment, separate from HR-PUBLIC-ALLFRAMES-v1.
 * US5701390A Eqs. 7-9: log2 spectral envelope, even extension below DC,
 * a 0.72/harmonic high-band tail and an odd 0.44/m edge kernel, D=19.
 * Implemented here from those equations; no external decoder is called.
 * Prediction, FEC, voicing, amplitudes, noise, timing and mute policy are held.
 */
static void envelope_phase(const double E[MAXL + 1], int L, double phase[MAXL + 1])
{
    double logenv[MAXL + 20];
    logenv[0] = 0.0;
    for (int h = 1; h <= L; ++h) logenv[h] = log2(fmax(E[h], 1e-6));
    for (int h = L + 1; h < MAXL + 20; ++h) logenv[h] = logenv[L] - 0.72 * (h - L);
    phase[0] = 0.0;
    for (int h = 1; h <= MAXL; ++h) {
        double edge = 0.0;
        for (int distance = 1; distance <= 19; distance += 2) {
            int lower = h - distance;
            if (lower < 0) lower = -lower;
            edge += (logenv[h + distance] - logenv[lower]) / distance;
        }
        phase[h] = 0.44 * edge;
    }
}
#endif

static void synthesize(state_t *st, const model_t *m, double *s, int *luv_out, double *imag_out)
{
    double f = m->f, omega = 2 * PI * m->f;
    int L = m->L, Lprev = st->prev_L;
    double wprev = 2 * PI * st->prev_f;
    double vbar[MAXL + 1] = {0}, E[MAXL + 1] = {0};
    for (int l = 1; l <= L; l++) { vbar[l] = m->vbar[l]; E[l] = m->E[l]; }

    /* noise window u(n), n = -104..104 (Eq117) */
    double noise[209];
    uint32_t u = st->noise_seed;
    for (int i = 0; i < 209; i++) { u = (171 * u + 11213) % 53125; noise[i] = u; }
    uint32_t next_seed = (uint32_t)noise[159];

    /* unvoiced (S29 Eq119/120/125) */
    double Ure[256] = {0}, Uim[256] = {0}, P[256], Wre[256] = {0}, Wim[256] = {0};
    for (int i = 0; i < 209; i++) Ure[(i - 104 + 256) % 256] = noise[i] * g_ws_support[i];
    fft256(Ure, Uim);
    for (int k = 0; k < 256; k++) { double a = hypot(Ure[k], Uim[k]); P[k] = a * a; }
    for (int l = 1; l <= L; l++) {
        if (vbar[l] != 0) continue;
        int ca = (int)ceil(256 * (l - 0.5) * f), cb = (int)ceil(256 * (l + 0.5) * f);
        double sum = 0;
        for (int k = ca; k < cb; k++) sum += P[k];
        double g = g_gamma_w * E[l] / sqrt(sum / (cb - ca));
        for (int k = ca; k < cb; k++) {
            Wre[k] = g * Ure[k]; Wim[k] = g * Uim[k];
            Wre[256 - k] = g * Ure[256 - k]; Wim[256 - k] = g * Uim[256 - k];
        }
    }
    for (int k = 0; k < 256; k++) Wim[k] = -Wim[k];            /* ifft via conj/fft/conj */
    fft256(Wre, Wim);
    double uw[256], imag = 0;
    for (int k = 0; k < 256; k++) {
        uw[k] = Wre[k] / 256;
        double im = fabs(-Wim[k] / 256);
        if (im > imag) imag = im;
    }
    double s_uv[N];
    for (int n = 0; n < N; n++) {
        double prev = n <= 127 ? st->uw_prev[n] : 0.0;
        int nm = n - N;
        double cur = nm >= -128 ? uw[(nm + 256) % 256] : 0.0;
        s_uv[n] = (g_ws_n[n] * prev + g_ws_nmn[n] * cur) / g_ola_den[n];
    }

    /* phase (§9.2) */
    double psi[MAXL + 1], phi[MAXL + 1];
    psi[0] = phi[0] = 0;
    int luv = 0;
    for (int l = 1; l <= L; l++) luv += vbar[l] == 0;
    int lmax = Lprev > L ? Lprev : L;
#ifdef AMBE2_EXPERIMENTAL_PHASE
    double regenerated[MAXL + 1];
    envelope_phase(E, L, regenerated);
#endif
    for (int l = 1; l <= MAXL; l++) {
#ifdef AMBE2_EXPERIMENTAL_PHASE
        /* Bound the pulse-position phase for long-running streams. */
        psi[l] = fmod(st->psi[l], 2 * PI) + (wprev + omega) * l * N / 2;
        phi[l] = psi[l] + regenerated[l];
#else
        psi[l] = st->psi[l] + (wprev + omega) * l * N / 2;
        double rho = 2 * PI * noise[l + 104] / 53125 - PI;
        phi[l] = (l > L / 4 && l <= lmax) ? psi[l] + ((double)luv / L) * rho : psi[l];
#endif
    }

    /* voiced (§9.3). Each harmonic's cosine is generated by rotating a phasor
     * (2 trig calls per harmonic instead of one per sample); over 160 samples the
     * rounding drift is ~1e-14, inside the port's 1e-9 agreement tolerance. */
    double s_v[N] = {0};
    int small_dw = fabs(omega - wprev) < 0.1 * omega;
    for (int l = 1; l <= lmax; l++) {
        int pv = st->prev_vbar[l] != 0 && l <= Lprev, cv = vbar[l] != 0;
        if (!pv && !cv) continue;
        if (pv && cv && l < 8 && small_dw) {
            /* theta(n) = phi_prev + b n + c n^2 (S29 Eq136) */
            double dphi = phi[l] - st->phi[l] - (wprev + omega) * l * N / 2;
            double dw = (dphi - 2 * PI * floor((dphi + PI) / (2 * PI))) / N;
            double b = wprev * l + dw, c = (l * (omega - wprev)) / (2 * N);
            double zr = cos(st->phi[l]), zi = sin(st->phi[l]);          /* exp(i theta(n)) */
            double rr = cos(b + c), ri = sin(b + c);                      /* exp(i (theta(n+1)-theta(n))) */
            double qr = cos(2 * c), qi = sin(2 * c);                      /* its per-step change */
            for (int n = 0; n < N; n++) {
                double A = st->prev_E[l] + ((double)n / N) * (E[l] - st->prev_E[l]);
                s_v[n] += A * zr;
                double t = zr * rr - zi * ri; zi = zr * ri + zi * rr; zr = t;
                t = rr * qr - ri * qi; ri = rr * qi + ri * qr; rr = t;
            }
            continue;
        }
        if (pv) {
            double amp = st->prev_E[l], step = wprev * l;
            double zr = cos(st->phi[l]), zi = sin(st->phi[l]), cr = cos(step), ci = sin(step);
            for (int n = 0; n < N; n++) {
                s_v[n] += (g_ws_n[n] * amp) * zr;
                double t = zr * cr - zi * ci; zi = zr * ci + zi * cr; zr = t;
            }
        }
        if (cv) {
            double amp = E[l], step = omega * l, start = omega * (-N) * l + phi[l];
            double zr = cos(start), zi = sin(start), cr = cos(step), ci = sin(step);
            for (int n = 0; n < N; n++) {
                s_v[n] += (g_ws_nmn[n] * amp) * zr;
                double t = zr * cr - zi * ci; zi = zr * ci + zi * cr; zr = t;
            }
        }
    }
    for (int n = 0; n < N; n++) s[n] = 2 * s_v[n] + s_uv[n];

    memcpy(st->phi, phi, sizeof phi);
    memcpy(st->psi, psi, sizeof psi);
    memcpy(st->uw_prev, uw, sizeof uw);
    st->noise_seed = next_seed;
    *luv_out = luv;
    *imag_out = imag;
}

static void store_model(state_t *st, const model_t *m)
{
    st->prev_f = m->f;
    st->prev_L = m->L;
    for (int l = 0; l <= MAXL; l++) {
        int in = l >= 1 && l <= m->L;
        st->prev_v[l] = in ? m->v[l] : 0;
        st->prev_vbar[l] = in ? m->vbar[l] : 0;
        st->prev_M[l] = in ? m->M[l] : 0;
        st->prev_E[l] = in ? m->E[l] : 0;
    }
}

static void cached_model(const state_t *st, model_t *m)
{
    m->f = st->prev_f;
    m->L = st->prev_L;
    memcpy(m->v, st->prev_v, sizeof m->v);
    memcpy(m->vbar, st->prev_vbar, sizeof m->vbar);
    memcpy(m->M, st->prev_M, sizeof m->M);
    memcpy(m->E, st->prev_E, sizeof m->E);
}

static void comfort_noise(state_t *st, double *out)
{
    uint64_t q = st->comfort_q;
    for (int i = 0; i < N; i++) {
        q = (q * 0x5DEECE66DULL + 0xBULL) & ((1ULL << 48) - 1);
        out[i] = 10 * (double)(q >> 24) / (double)(1 << 24) - 5;
    }
    st->comfort_q = q;
}

static void render_tone(state_t *st, int id, int ad, double *out)
{
    double A = 32768 * pow(10.0, 0.03555 * (ad - 127));
    if (id >= 128 && id <= 163) {
        uint32_t s1 = 4u * DUAL_TONES[id - 128][0], s2 = 4u * DUAL_TONES[id - 128][1];
        uint32_t p1 = st->tone_p1, p2 = st->tone_p2;
        for (int i = 0; i < N; i++) {
            out[i] = (A / 2) * (sin(2 * PI * p1 / 32000) + sin(2 * PI * p2 / 32000));
            p1 = (p1 + s1) % 32000;
            p2 = (p2 + s2) % 32000;
        }
        st->tone_p1 = p1;
        st->tone_p2 = p2;
    } else {
        uint32_t step = 125u * (uint32_t)id, p1 = st->tone_p1;
        for (int i = 0; i < N; i++) {
            out[i] = A * sin(2 * PI * p1 / 32000);
            p1 = (p1 + step) % 32000;
        }
        st->tone_p1 = p1;
    }
}

static int16_t to_pcm16(double x)
{
    double r = x == 0 ? 0 : (x > 0 ? 1 : -1) * floor(fabs(x) + 0.5);
    if (r > 32767) r = 32767;
    if (r < -32768) r = -32768;
    return (int16_t)r;
}

/* VOICE/SILENCE (§12.6 E4ZERO-v1) */
static int normal_frame(state_t *w, const int b[9], int voice, double R, int Tq, double shelf,
                        double *pcm, ambe2_meta *meta)
{
    model_t m;
    double gamma, lam[MAXL + 1], E[MAXL + 1], SE, RM0;
    memset(&m, 0, sizeof m);
    reconstruct(b, voice, w, &m.f, &m.L, m.v, &gamma, lam, m.M);
    int L = m.L;
    double omega = 2 * PI * m.f;
    enhance(m.M, omega, L, w->SE, shelf, E, &SE, &RM0);
    double VM;
    if (R <= 0.005 && Tq <= 4) VM = INFINITY;
    else if (R <= 0.0125) VM = 45.255 * pow(SE, 0.375) / exp(277.26 * R);
    else VM = 1.414 * pow(SE, 0.375);
    uint64_t tau;
    if (R <= 0.005) {
        tau = 20480;
    } else {
        if (w->tau > UINT64_MAX - 6000) return AMBE2_NUMERIC_INVALID;
        tau = w->tau + 6000 - 300 * (uint64_t)Tq;
    }
    double AM = 0;
    for (int l = 1; l <= L; l++) {
        m.vbar[l] = (m.v[l] == 1 || E[l] > VM) ? 1.0 : 0.0;
        AM += E[l];
    }
    double scale = AM > (double)tau ? (double)tau / AM : 1.0;
    for (int l = 1; l <= L; l++) {
        m.E[l] = E[l] * scale;
        if (!isfinite(lam[l]) || !isfinite(m.M[l]) || !isfinite(m.E[l])) return AMBE2_NUMERIC_INVALID;
    }
    if (!isfinite(gamma) || !isfinite(SE) || !isfinite(RM0) || !isfinite(AM)) return AMBE2_NUMERIC_INVALID;
    int luv;
    double imag;
    synthesize(w, &m, pcm, &luv, &imag);
    store_model(w, &m);
    w->SE = SE;
    w->tau = tau;
    if (voice) {
        w->last_gamma = gamma;
        w->last_L = L;
        for (int l = 0; l <= MAXL; l++) w->last_lambda[l] = (l >= 1 && l <= L) ? lam[l] : 0;
    }
    if (meta) {
        meta->has_model = 1;
        meta->f = m.f; meta->L = L; meta->gamma = gamma; meta->SE = SE; meta->tau = tau;
        meta->VM = VM; meta->AM = AM; meta->aM = scale;
        for (int l = 1; l <= L; l++) { meta->v[l - 1] = (uint8_t)m.v[l]; meta->vbar[l - 1] = (uint8_t)m.vbar[l]; }
        meta->has_synth = 1; meta->luv = luv; meta->uw_imag_max = imag;
    }
    return AMBE2_OK;
}

static void init_state(state_t *s)
{
    memset(s, 0, sizeof *s);
    s->last_L = 15;
    for (int l = 1; l <= 15; l++) s->last_lambda[l] = 1;
    s->prev_f = 0.02985 / 2;
    s->prev_L = 30;
    s->prev_K = 10;
    for (int l = 1; l <= 30; l++) s->prev_M[l] = 1;
    s->noise_seed = 3147;
    s->SE = 75000.0;
    s->tau = 20480;
    s->comfort_q = 1ULL ^ 0x5DEECE66DULL;
}

/* §12.8 dispatcher. missing: data == NULL. */
static int decode_event(ambe2_decoder *d, int missing, const uint8_t *data, const uint8_t *soft,
                        int len, int format, int qmode, int e0, int e1, int failure, int16_t *pcm16,
                        double *pcm_float, ambe2_meta *meta)
{
    state_t w = d->st;                                  /* work copy, atomic commit */
    ambe2_meta mt;
    memset(&mt, 0, sizeof mt);
    mt.frame_index = w.frame_index;
    int wire, invalid, Tq = -1, b[9] = {0}, tone_id = 0, tone_ad = 0;
    double Rnew;
    if (missing) {
        wire = AMBE2_WIRE_MISSING; invalid = 1; Rnew = w.R;
        mt.origin = AMBE2_ORIGIN_NOT_OBSERVED; mt.e0 = mt.e1 = mt.T = -1;
    } else {
        uint32_t u[4];
        if (!data) return AMBE2_INPUT_INVALID;
        if (format == AMBE2_DIBIT36 || format == AMBE2_CODE72) {
            uint32_t c[4];
            if (qmode != AMBE2_Q_FROM_FEC || import_c(data, len, format, c) != AMBE2_OK) return AMBE2_INPUT_INVALID;
            if (soft) {
                /* FEC-SOFT-ML-CODEWORD-v1 */
                uint32_t cs[4];
                int s0, s1, sf;
                if (import_c(soft, len, format, cs) != AMBE2_OK) return AMBE2_INPUT_INVALID;
                fec_decode(cs, u, &s0, &s1, &sf);
                if (s0 || s1 || cs[2] != c[2] || cs[3] != c[3]) return AMBE2_INPUT_INVALID;
                int d0 = popcount32(c[0] ^ cs[0]), d1 = popcount32(c[1] ^ cs[1]);
                e0 = d0 < 4 ? d0 : 4;
                e1 = d1 < 3 ? d1 : 3;
                failure = e0 == 4;
                mt.origin = AMBE2_ORIGIN_SOFT_REPORT;
                mt.soft = 1; mt.soft_d0 = d0; mt.soft_d1 = d1;
            } else {
                fec_decode(c, u, &e0, &e1, &failure);
                mt.origin = AMBE2_ORIGIN_HARD_REPORT;
            }
        } else if ((format == AMBE2_INFO49 || format == AMBE2_T49) && !soft) {
            if (import_u49(data, len, format, u) != AMBE2_OK) return AMBE2_INPUT_INVALID;
            if (qmode == AMBE2_Q_DECLARED_CLEAN) {
                e0 = e1 = failure = 0;
                mt.origin = AMBE2_ORIGIN_DECLARED_CLEAN;
            } else if (qmode == AMBE2_Q_REPORTED) {
                if (e0 < 0 || e0 > 4 || e1 < 0 || e1 > 3 || (!!failure) != (e0 == 4)) return AMBE2_INPUT_INVALID;
                failure = !!failure;
                mt.origin = AMBE2_ORIGIN_HARD_REPORT;
            } else {
                return AMBE2_INPUT_INVALID;
            }
        } else {
            return AMBE2_INPUT_INVALID;
        }
        Tq = e0 + e1;
        Rnew = 0.95 * w.R + 0.001064 * Tq;
        mt.e0 = e0; mt.e1 = e1; mt.T = Tq;
        memcpy(mt.u, u, sizeof mt.u);
        if (failure || e0 >= 4 || (e0 >= 2 && Tq >= 6)) {
            wire = AMBE2_WIRE_UNTRUSTED_FEC;
        } else {
            wire = classify(u, b);
            if (wire == -1) {
                int ids[4] = {(int)((u[1] >> 4) & 255), (int)(((u[1] & 15) << 4) | ((u[2] >> 7) & 15)),
                              (int)(((u[2] & 127) << 1) | ((u[3] >> 13) & 1)), (int)((u[3] >> 5) & 255)};
                tone_ad = (int)(((u[0] & 63) << 1) | ((u[3] >> 4) & 1));
                tone_id = ids[0];                       /* TONE-PROTECTED-ID1-v1 */
                mt.has_tone = 1; mt.tone_ad = tone_ad;
                memcpy(mt.tone_ids, ids, sizeof ids);
                mt.tone_copy_mismatch = !(ids[0] == ids[1] && ids[1] == ids[2] && ids[2] == ids[3]);
                if (u[3] & 15) wire = AMBE2_WIRE_INVALID_TONE_SYNTAX;
                else if ((tone_id >= 5 && tone_id <= 122) || (tone_id >= 128 && tone_id <= 163)) wire = AMBE2_WIRE_TONE;
                else if (tone_id == 255) wire = AMBE2_WIRE_ZERO_TONE;
                else wire = AMBE2_WIRE_INVALID_TONE_ID;
            } else if (wire == AMBE2_WIRE_VOICE || wire == AMBE2_WIRE_SILENCE) {
                mt.has_b = 1;
                memcpy(mt.b, b, sizeof mt.b);
            }
        }
        invalid = !(wire == AMBE2_WIRE_VOICE || wire == AMBE2_WIRE_SILENCE ||
                    wire == AMBE2_WIRE_TONE || wire == AMBE2_WIRE_ZERO_TONE);
    }
    int run = invalid ? (w.invalid_run + 1 < 4 ? w.invalid_run + 1 : 4) : 0;
    double pcm[N];
    int action;
    if (Rnew > 0.096 || run == 4) {
        action = AMBE2_ACT_MUTED;
        mt.mute_reason = Rnew > 0.096 ? AMBE2_MUTE_R : AMBE2_MUTE_INVALID_RUN;
        comfort_noise(&w, pcm);
    } else if (invalid) {
        model_t m;
        action = AMBE2_ACT_REPEAT;
        cached_model(&w, &m);
        synthesize(&w, &m, pcm, &mt.luv, &mt.uw_imag_max);
        mt.has_synth = 1;
    } else if (wire == AMBE2_WIRE_VOICE || wire == AMBE2_WIRE_SILENCE) {
        action = wire == AMBE2_WIRE_VOICE ? AMBE2_ACT_VOICE : AMBE2_ACT_SILENCE;
        int rc = normal_frame(&w, b, wire == AMBE2_WIRE_VOICE, Rnew, Tq, d->shelf, pcm, &mt);
        if (rc != AMBE2_OK) return rc;
    } else if (wire == AMBE2_WIRE_TONE) {
        action = AMBE2_ACT_TONE;
        render_tone(&w, tone_id, tone_ad, pcm);
    } else {
        action = AMBE2_ACT_ZERO_TONE;
        for (int n = 0; n < N; n++) pcm[n] = 0;
    }
    for (int n = 0; n < N; n++)
        if (!isfinite(pcm[n])) return AMBE2_NUMERIC_INVALID;
    w.R = Rnew;
    w.invalid_run = run;
    w.frame_index += 1;
    w.sample_position += N;
    d->st = w;                                          /* commit */
    for (int n = 0; n < N; n++) {
        pcm16[n] = to_pcm16(pcm[n]);
        if (pcm_float) pcm_float[n] = pcm[n];
    }
    if (meta) {
        mt.action = action; mt.wire = wire; mt.R = Rnew; mt.invalid_run = run;
        *meta = mt;
    }
    return AMBE2_OK;
}

/* ------------------------------------------------------------- API */
const char *ambe2_synthesis_profile(void)
{
#ifdef AMBE2_EXPERIMENTAL_PHASE
    return "HR-EXPERIMENTAL-REGENERATED-PHASE-v1";
#else
    return "HR-PUBLIC-ALLFRAMES-v1";
#endif
}

ambe2_decoder *ambe2_create(void)
{
    return ambe2_create_shelf(1.0);
}

ambe2_decoder *ambe2_create_shelf(double gain)
{
    if (!(gain >= 1.0) || !(gain <= AMBE2_SHELF_MAX_GAIN)) return NULL;
    init_constants();
    ambe2_decoder *d = (ambe2_decoder *)malloc(sizeof *d);
    if (d) {
        init_state(&d->st);
        d->shelf = gain;
    }
    return d;
}

double ambe2_high_band_gain(void) { return AMBE2_HIGH_BAND_GAIN; }

void ambe2_destroy(ambe2_decoder *d) { free(d); }

void ambe2_reset(ambe2_decoder *d) { init_state(&d->st); }

int ambe2_decode(ambe2_decoder *d, const uint8_t *data, int len, int format, int quality_mode,
                 int e0, int e1, int failure, int16_t pcm[160], double *pcm_float, ambe2_meta *meta)
{
    return decode_event(d, 0, data, NULL, len, format, quality_mode, e0, e1, failure, pcm, pcm_float, meta);
}

int ambe2_decode_missing(ambe2_decoder *d, int16_t pcm[160], double *pcm_float, ambe2_meta *meta)
{
    return decode_event(d, 1, NULL, NULL, 0, 0, 0, 0, 0, 0, pcm, pcm_float, meta);
}

int ambe2_decode_soft(ambe2_decoder *d, const uint8_t *hard, const uint8_t *soft, int len, int format,
                      int16_t pcm[160], double *pcm_float, ambe2_meta *meta)
{
    if (!soft || (format != AMBE2_DIBIT36 && format != AMBE2_CODE72)) return AMBE2_INPUT_INVALID;
    return decode_event(d, 0, hard, soft, len, format, AMBE2_Q_FROM_FEC, 0, 0, 0, pcm, pcm_float, meta);
}

int ambe2_fec(const uint8_t *data, int len, int format, uint32_t u[4], int *e0, int *e1, int *failure)
{
    uint32_t c[4];
    init_constants();
    if ((format != AMBE2_DIBIT36 && format != AMBE2_CODE72) || import_c(data, len, format, c) != AMBE2_OK)
        return AMBE2_INPUT_INVALID;
    fec_decode(c, u, e0, e1, failure);
    return AMBE2_OK;
}

void ambe2_get_state(const ambe2_decoder *d, ambe2_state *out) { *out = d->st; }

void ambe2_set_state(ambe2_decoder *d, const ambe2_state *in) { d->st = *in; }

const char *ambe2_spec_sha256(void) { return AMBE2_SPEC_SHA256; }

int ambe2_state_size(void) { return (int)sizeof(state_t); }
