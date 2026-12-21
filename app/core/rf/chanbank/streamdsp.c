/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * streamdsp: the two streaming filters the DQPSK branches ran as GNU Radio blocks, in C.
 *
 *  xl  freq_xlating_fir_filter_ccc: y[m] = sum_k h[k] * x'[m*D - k], x'[n] = x[n] * exp(-j*w*n),
 *      w = 2*pi*center/rate (the band at `center` moves to 0 Hz), zero history at the start. The phase
 *      is kept in double and continues when the centre changes. (GNU Radio turns its phase in float32
 *      and drifts; the differential detector downstream does not care about a constant phase.)
 *  rs  rational_resampler_ccc: zero-stuff by I, FIR h, keep every D-th from up-sampled index I*(L-1)
 *      (L taps per polyphase arm), the same arrangement as frontend.c's first stage.
 *
 * State carries between calls, so any chunking gives the same samples.
 */
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define SD_EXPORT __declspec(dllexport)
#else
#define SD_EXPORT __attribute__((visibility("default")))
#endif

typedef struct { float re, im; } cf;

static void *grow(void *ptr, int64_t *cap, int64_t need, size_t item)
{
    if (need > *cap) {
        void *bigger = realloc(ptr, (size_t)need * item);
        if (!bigger)
            return NULL;
        *cap = need;
        return bigger;
    }
    return ptr;
}

/* ---- frequency translating decimating FIR ---------------------------------------------------- */
typedef struct {
    int decim, ntaps;
    float *taps;
    cf *hist;                /* the last ntaps-1 mixed samples */
    cf *work;  int64_t wcap;  /* history + mixed chunk */
    int64_t consumed;        /* inputs taken so far */
    double rate, rot_re, rot_im, inc_re, inc_im;
    int count;
} sd_xl;

SD_EXPORT sd_xl *sd_xl_create(int decim, const float *taps, int ntaps, double center_hz, double rate_hz)
{
    sd_xl *f = (sd_xl *)calloc(1, sizeof *f);
    double w;
    if (!f)
        return NULL;
    f->decim = decim;
    f->ntaps = ntaps;
    f->taps = (float *)malloc((size_t)ntaps * sizeof(float));
    f->hist = (cf *)calloc((size_t)(ntaps > 1 ? ntaps - 1 : 1), sizeof(cf));
    if (!f->taps || !f->hist) {
        free(f->taps); free(f->hist); free(f);
        return NULL;
    }
    memcpy(f->taps, taps, (size_t)ntaps * sizeof(float));
    f->rate = rate_hz;
    f->rot_re = 1.0;
    w = -2.0 * 3.14159265358979323846 * center_hz / rate_hz;
    f->inc_re = cos(w);
    f->inc_im = sin(w);
    return f;
}

SD_EXPORT void sd_xl_set_center(sd_xl *f, double center_hz)
{
    double w = -2.0 * 3.14159265358979323846 * center_hz / f->rate;
    f->inc_re = cos(w);
    f->inc_im = sin(w);
}

SD_EXPORT void sd_xl_destroy(sd_xl *f)
{
    if (f) { free(f->taps); free(f->hist); free(f->work); free(f); }
}

/* Returns the outputs written (<= cap), -1 when cap is too small, -2 out of memory. */
SD_EXPORT int sd_xl_process(sd_xl *f, const float *in_f, int n, float *out_f, int cap)
{
    const cf *in = (const cf *)in_f;
    cf *out = (cf *)out_f;
    int H = f->ntaps - 1, i, k, m = 0;
    int64_t first, g;
    f->work = (cf *)grow(f->work, &f->wcap, (int64_t)H + n, sizeof(cf));
    if (!f->work)
        return -2;
    memcpy(f->work, f->hist, (size_t)H * sizeof(cf));
    for (i = 0; i < n; i++) {
        double re = f->rot_re, im = f->rot_im, ir = in[i].re, ii = in[i].im, nr, ni;
        f->work[H + i].re = (float)(ir * re - ii * im);
        f->work[H + i].im = (float)(ir * im + ii * re);
        nr = re * f->inc_re - im * f->inc_im;
        ni = re * f->inc_im + im * f->inc_re;
        f->rot_re = nr;
        f->rot_im = ni;
        if (++f->count % 1024 == 0) {
            double mag = sqrt(f->rot_re * f->rot_re + f->rot_im * f->rot_im);
            f->rot_re /= mag;
            f->rot_im /= mag;
        }
    }
    /* outputs at global input indexes g = 0, D, 2D, ...: the first one of this chunk */
    first = ((f->consumed + f->decim - 1) / f->decim) * f->decim;
    for (g = first; g < f->consumed + n; g += f->decim) {
        const cf *x = f->work + H + (g - f->consumed);
        float sr = 0.0f, si = 0.0f;
        if (m >= cap)
            return -1;
        for (k = 0; k < f->ntaps; k++) {
            sr += f->taps[k] * x[-k].re;
            si += f->taps[k] * x[-k].im;
        }
        out[m].re = sr;
        out[m].im = si;
        m++;
    }
    f->consumed += n;
    memcpy(f->hist, f->work + n, (size_t)H * sizeof(cf));
    return m;
}

/* ---- rational resampler ---------------------------------------------------------------------- */
typedef struct {
    int interp, decim, len;   /* len: taps per arm */
    float *arms;              /* [I][len] */
    cf *hist;                 /* the last len-1 inputs */
    cf *work;  int64_t wcap;
    int64_t consumed, next_up;
} sd_rs;

SD_EXPORT sd_rs *sd_rs_create(int interp, int decim, const float *taps, int ntaps)
{
    sd_rs *r = (sd_rs *)calloc(1, sizeof *r);
    int p, j;
    if (!r)
        return NULL;
    r->interp = interp;
    r->decim = decim;
    r->len = (ntaps + interp - 1) / interp;
    r->arms = (float *)calloc((size_t)interp * r->len, sizeof(float));
    r->hist = (cf *)calloc((size_t)(r->len > 1 ? r->len - 1 : 1), sizeof(cf));
    if (!r->arms || !r->hist) {
        free(r->arms); free(r->hist); free(r);
        return NULL;
    }
    for (p = 0; p < interp; p++)
        for (j = 0; j < r->len; j++) {
            int index = p + j * interp;
            r->arms[(size_t)p * r->len + j] = index < ntaps ? taps[index] : 0.0f;
        }
    r->next_up = (int64_t)interp * (r->len - 1);
    return r;
}

SD_EXPORT void sd_rs_destroy(sd_rs *r)
{
    if (r) { free(r->arms); free(r->hist); free(r->work); free(r); }
}

SD_EXPORT int sd_rs_process(sd_rs *r, const float *in_f, int n, float *out_f, int cap)
{
    const cf *in = (const cf *)in_f;
    cf *out = (cf *)out_f;
    int L = r->len, I = r->interp, D = r->decim, k, m = 0;
    int64_t base = r->consumed - (L - 1), last = r->consumed + n - 1;
    r->work = (cf *)grow(r->work, &r->wcap, (int64_t)(L - 1) + n, sizeof(cf));
    if (!r->work)
        return -2;
    memcpy(r->work, r->hist, (size_t)(L - 1) * sizeof(cf));
    memcpy(r->work + (L - 1), in, (size_t)n * sizeof(cf));
    for (;;) {
        int64_t q = r->next_up / I;
        int p = (int)(r->next_up % I);
        const cf *x;
        const float *h;
        float sr = 0.0f, si = 0.0f;
        if (q > last)
            break;
        if (m >= cap)
            return -1;
        x = r->work + (q - base);
        h = r->arms + (size_t)p * L;
        for (k = 0; k < L; k++) {
            sr += h[k] * x[-k].re;
            si += h[k] * x[-k].im;
        }
        out[m].re = sr;
        out[m].im = si;
        m++;
        r->next_up += D;
    }
    r->consumed += n;
    memcpy(r->hist, r->work + n, (size_t)(L - 1) * sizeof(cf));
    return m;
}
