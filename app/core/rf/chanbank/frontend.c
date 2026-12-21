/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * frontend: the wideband half of the receiver in C -- LO rotator, rational resampler,
 * IQ DC correction and the PFB channelizer -- which the flowgraph ran as ~10 GNU Radio
 * blocks (about half a core at 2 MS/s). The behaviour was measured on the GNU Radio blocks
 * and is reproduced here (core/rf/frontend.py checks it against them):
 *
 *  rotator   out[n] = in[n] * exp(+j * inc * n)       (blocks.rotator_cc, set_phase_inc live)
 *  resampler zero-stuff by I, FIR h, keep every D-th starting at up-sampled index I*(L-1)
 *            (L taps per polyphase arm); h are the taps the GNU Radio block designed
 *  correctiq avg += 1e-5 * (x - avg); out = x - avg      (the average keeps running when the
 *            correction is switched off, which then passes x unchanged)
 *  pfb       inbuf[m][t] = sum_k arm_m[k] * x[N*(t-k) + (N-1-m)], arm_m[k] = taps[m + k*N];
 *            out[bin][t] = sum_m inbuf[m][t] * exp(+j*2*pi*m*bin/N)   (unnormalised inverse FFT);
 *            output port nn is bin map[nn]
 *
 * Everything is streaming: state carries over between fe_process calls, so any chunking gives
 * the same samples. Single threaded: 2 MS/s in costs a few percent of a core.
 */
#include <immintrin.h>
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <fftw3.h>

#ifdef _WIN32
#define FE_EXPORT __declspec(dllexport)
#else
#define FE_EXPORT __attribute__((visibility("default")))
#endif

#pragma fp_contract(off)

#define FE_CORRECT_ALPHA 1e-5f
#define FE_ROTATOR_RENORM 512

typedef struct { float re, im; } cf;

typedef struct fe {
    int nfft, nout;
    int arm_len;              /* L: taps per PFB arm */
    float *arm;               /* [L][N]: arm[k*N + jj] = taps[(N-1-jj) + k*N] (zero padded) */
    int *map;                 /* nout bins */

    int interp, decim, rs_len;/* rs_len: taps per resampler arm; interp = decim = 1: no resampler */
    float *rs;                /* [I][rs_len]: rs[p*rs_len + j] = h[p + j*I] */
    cf *xhist;                /* last rs_len-1 inputs of the resampler */
    int64_t consumed;         /* inputs taken so far */
    int64_t next_up;          /* up-sampled index of the next output */

    int rotate;
    double rot_re, rot_im, inc_re, inc_im;
    int rot_count;

    int correct;
    float avg_re, avg_im;

    cf *pbuf;                 /* [history (L-1)*N][pending < N][new] */
    int64_t pbuf_cap;
    int pend;
    fftwf_complex *fin, *fout;
    fftwf_plan plan;

    cf *wbuf;  int64_t wcap;  /* rotated copy of the input */
    cf *rbuf;  int64_t rcap;  /* resampler input: history + chunk */
    int group, stride_in;     /* outputs of one phase recur every group outputs, stride_in inputs apart */
    float *res;  int64_t rescap; /* rbuf split by index mod stride_in, real then imaginary parts */
    float *acc;               /* [2*N] accumulators */
} fe_t;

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

/*
 * pfb_taps: the channelizer's prototype filter (n_pfb_taps). rs_taps: the resampler's taps
 * (n_rs_taps; ignored when interp = decim = 1). map: nout FFT bins. inc: rotator phase
 * increment in radians per sample (rotate = 0: no rotator).
 */
FE_EXPORT fe_t *fe_create(int nfft, const float *pfb_taps, int n_pfb_taps,
                          int interp, int decim, const float *rs_taps, int n_rs_taps,
                          int rotate, double inc, int nout, const int *map, int correct)
{
    fe_t *f = (fe_t *)calloc(1, sizeof *f);
    int k, jj, p, j;
    if (!f)
        return NULL;
    f->nfft = nfft;
    f->nout = nout;
    f->arm_len = (n_pfb_taps + nfft - 1) / nfft;
    f->arm = (float *)calloc((size_t)f->arm_len * nfft, sizeof(float));
    f->map = (int *)malloc((size_t)nout * sizeof(int));
    f->acc = (float *)malloc((size_t)nfft * 2 * sizeof(float));
    if (!f->arm || !f->map || !f->acc)
        goto fail;
    for (k = 0; k < f->arm_len; k++)
        for (jj = 0; jj < nfft; jj++) {
            int index = (nfft - 1 - jj) + k * nfft;
            f->arm[(size_t)k * nfft + jj] = index < n_pfb_taps ? pfb_taps[index] : 0.0f;
        }
    memcpy(f->map, map, (size_t)nout * sizeof(int));

    f->interp = interp;
    f->decim = decim;
    if (interp != 1 || decim != 1) {
        f->rs_len = (n_rs_taps + interp - 1) / interp;
        f->rs = (float *)calloc((size_t)interp * f->rs_len, sizeof(float));
        f->xhist = (cf *)calloc((size_t)(f->rs_len > 1 ? f->rs_len - 1 : 1), sizeof(cf));
        if (!f->rs || !f->xhist)
            goto fail;
        for (p = 0; p < interp; p++)
            for (j = 0; j < f->rs_len; j++) {
                int index = p + j * interp;
                f->rs[(size_t)p * f->rs_len + j] = index < n_rs_taps ? rs_taps[index] : 0.0f;
            }
        f->next_up = (int64_t)interp * (f->rs_len - 1);
        {
            int a = interp, b = decim;
            while (b) { int t = a % b; a = b; b = t; }
            f->group = interp / a;       /* outputs i and i + group have the same phase ... */
            f->stride_in = decim / a;    /* ... and inputs stride_in apart */
        }
    }
    f->rotate = rotate;
    f->rot_re = 1.0;
    f->inc_re = cos(inc);
    f->inc_im = sin(inc);
    f->correct = correct;

    f->pbuf_cap = 0;
    f->pbuf = NULL;
    f->fin = (fftwf_complex *)fftwf_malloc(sizeof(fftwf_complex) * (size_t)nfft);
    f->fout = (fftwf_complex *)fftwf_malloc(sizeof(fftwf_complex) * (size_t)nfft);
    if (!f->fin || !f->fout)
        goto fail;
    f->plan = fftwf_plan_dft_1d(nfft, f->fin, f->fout, FFTW_BACKWARD, FFTW_ESTIMATE);
    if (!f->plan)
        goto fail;
    f->pend = 0;
    /* the history before the first sample is zeros */
    {
        int64_t history = (int64_t)(f->arm_len - 1) * nfft;
        f->pbuf = (cf *)grow(NULL, &f->pbuf_cap, history + 2 * (int64_t)nfft, sizeof(cf));
        if (!f->pbuf)
            goto fail;
        memset(f->pbuf, 0, (size_t)history * sizeof(cf));
    }
    return f;

fail:
    free(f->arm); free(f->map); free(f->acc); free(f->rs); free(f->xhist); free(f->pbuf);
    if (f->fin) fftwf_free(f->fin);
    if (f->fout) fftwf_free(f->fout);
    free(f);
    return NULL;
}

FE_EXPORT void fe_destroy(fe_t *f)
{
    if (!f)
        return;
    if (f->plan)
        fftwf_destroy_plan(f->plan);
    if (f->fin) fftwf_free(f->fin);
    if (f->fout) fftwf_free(f->fout);
    free(f->arm); free(f->map); free(f->acc); free(f->rs); free(f->xhist);
    free(f->pbuf); free(f->wbuf); free(f->rbuf); free(f->res);
    free(f);
}

FE_EXPORT void fe_set_phase_inc(fe_t *f, double inc)
{
    f->inc_re = cos(inc);
    f->inc_im = sin(inc);
}

FE_EXPORT void fe_set_correct(fe_t *f, int enabled) { f->correct = enabled ? 1 : 0; }

FE_EXPORT void fe_set_map(fe_t *f, const int *map, int n)
{
    if (n > f->nout)
        n = f->nout;
    memcpy(f->map, map, (size_t)n * sizeof(int));
}

/* Largest input chunk whose output is certain to fit in out_cap samples. */
FE_EXPORT int fe_max_input(const fe_t *f, int out_cap)
{
    if (f->interp == 1 && f->decim == 1)
        return out_cap;
    if (out_cap < 3)
        return 0;
    return (int)(((int64_t)(out_cap - 2) * f->decim) / f->interp);
}

/*
 * The resampler's outputs u = next_up + i*D (i = 0..count-1) into pre: out = sum over k = 0, 1, ...
 * Lr-1, in that order, of h_p[k] * x[q - k] (q = u / I, p = u % I), each product rounded and then
 * added, from 0. Outputs i, i + group, i + 2*group ... share p and read inputs stride_in apart, so
 * with rbuf split by index mod stride_in eight of them sit in consecutive floats: eight outputs per
 * AVX2 vector, each lane the scalar sum; the rest one by one. Returns count, or -1 out of memory.
 */
static int64_t resample(fe_t *f, const cf *rbuf, int64_t T, int64_t base, int64_t count, cf *pre)
{
    const int Lr = f->rs_len, I = f->interp, D = f->decim, P = f->group, S = f->stride_in;
    int64_t i = 0;
    if (count >= 8 * (int64_t)P) {
        const int64_t row = T / S + 1;
        f->res = (float *)grow(f->res, &f->rescap, 2 * (int64_t)S * row, sizeof(float));
        if (!f->res)
            return -1;
        float *re = f->res, *im = f->res + (int64_t)S * row;
        for (int r = 0; r < S; r++) {
            float *rr = re + (int64_t)r * row, *ri = im + (int64_t)r * row;
            for (int64_t t = r, q = 0; t < T; t += S, q++) {
                rr[q] = rbuf[t].re;
                ri[q] = rbuf[t].im;
            }
        }
        for (; i + 8 * (int64_t)P <= count; i += 8 * (int64_t)P) {
            for (int c = 0; c < P; c++) {
                const int64_t u = f->next_up + (i + c) * D;
                const int64_t t0 = u / I - base;
                const float *h = f->rs + (size_t)(u % I) * Lr;
                __m256 ar = _mm256_setzero_ps(), ai = _mm256_setzero_ps();
                int64_t r = t0 % S, q = t0 / S;      /* t = t0 - k is element q of residue row r */
                for (int k = 0; k < Lr; k++) {
                    const int64_t at = r * row + q;
                    const __m256 hk = _mm256_set1_ps(h[k]);
                    ar = _mm256_add_ps(ar, _mm256_mul_ps(hk, _mm256_loadu_ps(re + at)));
                    ai = _mm256_add_ps(ai, _mm256_mul_ps(hk, _mm256_loadu_ps(im + at)));
                    if (--r < 0) {
                        r = S - 1;
                        q--;
                    }
                }
                float vr[8], vi[8];
                _mm256_storeu_ps(vr, ar);
                _mm256_storeu_ps(vi, ai);
                for (int j = 0; j < 8; j++) {
                    pre[i + c + (int64_t)P * j].re = vr[j];
                    pre[i + c + (int64_t)P * j].im = vi[j];
                }
            }
        }
    }
    for (; i < count; i++) {
        const int64_t u = f->next_up + i * D;
        const cf *x = rbuf + (u / I - base);
        const float *h = f->rs + (size_t)(u % I) * Lr;
        float sr = 0.0f, si = 0.0f;
        for (int k = 0; k < Lr; k++) {
            const float pr = h[k] * x[-k].re, pi = h[k] * x[-k].im;
            sr = sr + pr;
            si = si + pi;
        }
        pre[i].re = sr;
        pre[i].im = si;
    }
    return count;
}

/*
 * One chunk. in: n_in complex floats. out_pre / out_cor: room for out_cap samples each
 * (resampled, and resampled then DC-corrected). chan_out: nout rows of chan_cap complex floats;
 * the channelizer's steps of this chunk go to columns 0..*nt-1. Returns the samples written to
 * out_pre / out_cor, or -1 when out_cap or chan_cap is too small (call fe_max_input /
 * fe_max_steps for sizes that always fit), -2 on out of memory.
 */
FE_EXPORT int fe_process(fe_t *f, const float *in_f, int n_in, float *pre_f, float *cor_f, int out_cap,
                         float *chan_f, int chan_cap, int *nt)
{
    const cf *in = (const cf *)in_f;
    cf *pre = (cf *)pre_f, *cor = (cf *)cor_f, *chan = (cf *)chan_f;
    const cf *src = in;
    int64_t m = 0;
    int N = f->nfft, L = f->arm_len, t, i, k, jj;
    int64_t history = (int64_t)(L - 1) * N;
    int steps;

    *nt = 0;
    if (n_in <= 0)
        return 0;

    /* 1. rotator */
    if (f->rotate) {
        f->wbuf = (cf *)grow(f->wbuf, &f->wcap, n_in, sizeof(cf));
        if (!f->wbuf)
            return -2;
        for (i = 0; i < n_in; i++) {
            double re = f->rot_re, im = f->rot_im;
            double ir = in[i].re, ii = in[i].im;
            double nr, ni;
            f->wbuf[i].re = (float)(ir * re - ii * im);
            f->wbuf[i].im = (float)(ir * im + ii * re);
            nr = re * f->inc_re - im * f->inc_im;
            ni = re * f->inc_im + im * f->inc_re;
            f->rot_re = nr;
            f->rot_im = ni;
            if (++f->rot_count % FE_ROTATOR_RENORM == 0) {
                double mag = sqrt(f->rot_re * f->rot_re + f->rot_im * f->rot_im);
                f->rot_re /= mag;
                f->rot_im /= mag;
            }
        }
        src = f->wbuf;
    }

    /* 2. resampler */
    if (f->interp == 1 && f->decim == 1) {
        if (n_in > out_cap)
            return -1;
        memcpy(pre, src, (size_t)n_in * sizeof(cf));
        m = n_in;
    } else {
        int Lr = f->rs_len, I = f->interp, D = f->decim;
        int64_t base = f->consumed - (Lr - 1);     /* global index of rbuf[0] */
        int64_t last = f->consumed + n_in - 1;
        f->rbuf = (cf *)grow(f->rbuf, &f->rcap, (int64_t)(Lr - 1) + n_in, sizeof(cf));
        if (!f->rbuf)
            return -2;
        memcpy(f->rbuf, f->xhist, (size_t)(Lr - 1) * sizeof(cf));
        memcpy(f->rbuf + (Lr - 1), src, (size_t)n_in * sizeof(cf));
        {
            /* outputs u = next_up + i*D, i = 0..count-1, while u / I <= last */
            const int64_t top = last * I + I - 1;
            const int64_t count = f->next_up <= top ? (top - f->next_up) / D + 1 : 0;
            if (count > out_cap)
                return -1;
            m = resample(f, f->rbuf, (Lr - 1) + n_in, base, count, pre);
            if (m < 0)
                return -2;
            f->next_up += count * D;
        }
        f->consumed += n_in;
        memcpy(f->xhist, f->rbuf + n_in, (size_t)(Lr - 1) * sizeof(cf));
    }

    /* 3. DC correction */
    {
        float ar = f->avg_re, ai = f->avg_im;
        int on = f->correct;
        for (i = 0; i < m; i++) {
            float xr = pre[i].re, xi = pre[i].im;
            ar += FE_CORRECT_ALPHA * (xr - ar);
            ai += FE_CORRECT_ALPHA * (xi - ai);
            cor[i].re = on ? xr - ar : xr;
            cor[i].im = on ? xi - ai : xi;
        }
        f->avg_re = ar;
        f->avg_im = ai;
    }

    /* 4. channelizer: history | pending | new */
    steps = (f->pend + (int)m) / N;
    if (steps > chan_cap)
        return -1;
    f->pbuf = (cf *)grow(f->pbuf, &f->pbuf_cap, history + f->pend + m + N, sizeof(cf));
    if (!f->pbuf)
        return -2;
    memcpy(f->pbuf + history + f->pend, cor, (size_t)m * sizeof(cf));
    for (t = 0; t < steps; t++) {
        const cf *group = f->pbuf + history + (int64_t)t * N;
        float *acc = f->acc;
        fftwf_complex *fin = f->fin;
        memset(acc, 0, (size_t)N * 2 * sizeof(float));
        jj = 0;
        /* eight bins per vector: each bin still sums its arms k = 0, 1, ... in order */
        for (; jj + 8 <= N; jj += 8) {
            __m256 sr = _mm256_setzero_ps(), si = _mm256_setzero_ps();
            for (k = 0; k < L; k++) {
                const __m256 a = _mm256_loadu_ps(f->arm + (size_t)k * N + jj);
                const float *x = (const float *)(group - (int64_t)k * N + jj);
                /* x: re0 im0 re1 im1 ... re7 im7 -> real and imaginary parts in bin order */
                const __m256 lo = _mm256_loadu_ps(x), hi = _mm256_loadu_ps(x + 8);
                const __m256 re = _mm256_castpd_ps(_mm256_permute4x64_pd(
                    _mm256_castps_pd(_mm256_shuffle_ps(lo, hi, _MM_SHUFFLE(2, 0, 2, 0))), _MM_SHUFFLE(3, 1, 2, 0)));
                const __m256 im = _mm256_castpd_ps(_mm256_permute4x64_pd(
                    _mm256_castps_pd(_mm256_shuffle_ps(lo, hi, _MM_SHUFFLE(3, 1, 3, 1))), _MM_SHUFFLE(3, 1, 2, 0)));
                sr = _mm256_add_ps(sr, _mm256_mul_ps(a, re));
                si = _mm256_add_ps(si, _mm256_mul_ps(a, im));
            }
            float vr[8], vi[8];
            _mm256_storeu_ps(vr, sr);
            _mm256_storeu_ps(vi, si);
            for (i = 0; i < 8; i++) {
                acc[2 * (jj + i)] = vr[i];
                acc[2 * (jj + i) + 1] = vi[i];
            }
        }
        for (k = 0; k < L; k++) {
            const float *a = f->arm + (size_t)k * N;
            const cf *x = group - (int64_t)k * N;
            for (int b = jj; b < N; b++) {
                acc[2 * b] += a[b] * x[b].re;
                acc[2 * b + 1] += a[b] * x[b].im;
            }
        }
        for (jj = 0; jj < N; jj++) {
            fin[N - 1 - jj][0] = acc[2 * jj];
            fin[N - 1 - jj][1] = acc[2 * jj + 1];
        }
        fftwf_execute(f->plan);
        for (i = 0; i < f->nout; i++) {
            chan[(size_t)i * chan_cap + t].re = f->fout[f->map[i]][0];
            chan[(size_t)i * chan_cap + t].im = f->fout[f->map[i]][1];
        }
    }
    {
        int64_t used = (int64_t)steps * N;
        int64_t keep = history + f->pend + m - used;   /* history + the new pending samples */
        memmove(f->pbuf, f->pbuf + used, (size_t)keep * sizeof(cf));
        f->pend = f->pend + (int)m - (int)used;
    }
    *nt = steps;
    return (int)m;
}

/* Channelizer steps one chunk can produce at most, for sizing chan_out. */
FE_EXPORT int fe_max_steps(const fe_t *f, int max_samples) { return (f->nfft - 1 + max_samples) / f->nfft + 1; }
