/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * chanbank: every channel's chain behind the PFB channelizer in one call.
 *
 *   simple_squelch_cc -> rational_resampler_ccc (xL) -> quadrature_demod_cf
 *   -> dc_blocker_ff (long form) -> fft_filter_fff -> symbol_sync_ff
 *      (Gardner TED, MMSE 8-tap interpolator, osps 1)
 *
 * Each stage follows the GNU Radio 3.10.12 implementation (same state, same
 * order of operations, fast_atan2f and the MMSE tables copied verbatim) so the
 * symbols match the per-block flowgraph to float rounding. Replacing ~7 blocks
 * x 97 channels (one thread each) with this removes the scheduler cost that
 * dominated the RF backend; channels are spread over a small worker pool.
 */
#include <immintrin.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <fftw3.h>

#include "chanbank_tables.h"

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#define CB_EXPORT __declspec(dllexport)
#else
#include <pthread.h>
#define CB_EXPORT __attribute__((visibility("default")))
#endif

#pragma fp_contract(off)
#define CB_MAX_THREADS 32
#ifdef _MSC_VER
#define CB_RESTRICT __restrict
#else
#define CB_RESTRICT restrict
#endif
#define CB_MAX_INTERP 64

/* ------------------------------------------------------------------ */
/* GNU Radio fast_atan2f (gnuradio-runtime/lib/math/fast_atan2f.cc)     */

static float fast_atan2f(float y, float x)
{
    float x_abs, y_abs, z;
    float alpha, angle, base_angle;
    int index;

    y_abs = fabsf(y);
    x_abs = fabsf(x);
    if (!((y_abs > 0.0f) || (x_abs > 0.0f)))
        return 0.0f;

    if (y_abs < x_abs)
        z = y_abs / x_abs;
    else
        z = x_abs / y_abs;

    if (z < TAN_MAP_RES)
        base_angle = z;
    else {
        alpha = z * (float)TAN_MAP_SIZE;
        index = ((int)alpha) & 0xff;
        alpha -= (float)index;
        base_angle = fast_atan_table[index];
        base_angle += (fast_atan_table[index + 1] - fast_atan_table[index]) * alpha;
    }

    if (x_abs > y_abs) {
        if (x >= 0.0) {
            if (y >= 0.0)
                angle = base_angle;
            else
                angle = -base_angle;
        } else {
            angle = (float)3.14159265358979323846;
            if (y >= 0.0)
                angle -= base_angle;
            else
                angle = base_angle - angle;
        }
    } else {
        if (y >= 0.0) {
            angle = (float)1.57079632679489661923;
            if (x >= 0.0)
                angle -= base_angle;
            else
                angle += base_angle;
        } else {
            angle = (float)-1.57079632679489661923;
            if (x >= 0.0)
                angle += base_angle;
            else
                angle -= base_angle;
        }
    }
    return angle;
}

/* fast_atan2f for eight (y, x) pairs: the same float operations, each branch as a blend (an
 * ordered compare is false for NaN in C and in AVX alike). TAN_MAP_RES is a double: z < it is
 * z < its float or z <= its float, whichever gives the double compare's answer for every float. */
static __m256 fast_atan2f_8(__m256 y, __m256 x)
{
    const __m256 sign = _mm256_set1_ps(-0.0f), zero = _mm256_setzero_ps();
    const __m256 y_abs = _mm256_andnot_ps(sign, y), x_abs = _mm256_andnot_ps(sign, x);
    const __m256 nonzero = _mm256_or_ps(_mm256_cmp_ps(y_abs, zero, _CMP_GT_OQ), _mm256_cmp_ps(x_abs, zero, _CMP_GT_OQ));
    const __m256 y_small = _mm256_cmp_ps(y_abs, x_abs, _CMP_LT_OQ);
    const __m256 z = _mm256_blendv_ps(_mm256_div_ps(x_abs, y_abs), _mm256_div_ps(y_abs, x_abs), y_small);
    const float res_f = (float)TAN_MAP_RES;
    const __m256 res = _mm256_set1_ps(res_f);
    const __m256 tiny = (double)res_f < TAN_MAP_RES ? _mm256_cmp_ps(z, res, _CMP_LE_OQ)
                                                    : _mm256_cmp_ps(z, res, _CMP_LT_OQ);
    __m256 alpha = _mm256_mul_ps(z, _mm256_set1_ps((float)TAN_MAP_SIZE));
    __m256i index = _mm256_and_si256(_mm256_cvttps_epi32(alpha), _mm256_set1_epi32(0xff));
    /* lanes taking z itself may hold anything here (NaN, huge): keep their gather in the table */
    index = _mm256_andnot_si256(_mm256_castps_si256(tiny), index);
    alpha = _mm256_sub_ps(alpha, _mm256_cvtepi32_ps(index));
    const __m256 t0 = _mm256_i32gather_ps(fast_atan_table, index, 4);
    const __m256 t1 = _mm256_i32gather_ps(fast_atan_table, _mm256_add_epi32(index, _mm256_set1_epi32(1)), 4);
    const __m256 table = _mm256_add_ps(t0, _mm256_mul_ps(_mm256_sub_ps(t1, t0), alpha));
    const __m256 base = _mm256_blendv_ps(table, z, tiny);
    const __m256 neg_base = _mm256_xor_ps(base, sign);
    const __m256 x_pos = _mm256_cmp_ps(x, zero, _CMP_GE_OQ), y_pos = _mm256_cmp_ps(y, zero, _CMP_GE_OQ);
    const __m256 pi = _mm256_set1_ps((float)3.14159265358979323846);
    const __m256 hp = _mm256_set1_ps((float)1.57079632679489661923);
    const __m256 nhp = _mm256_set1_ps((float)-1.57079632679489661923);
    /* x_abs > y_abs */
    const __m256 wide_pos = _mm256_blendv_ps(neg_base, base, y_pos);
    const __m256 wide_neg = _mm256_blendv_ps(_mm256_sub_ps(base, pi), _mm256_sub_ps(pi, base), y_pos);
    const __m256 wide = _mm256_blendv_ps(wide_neg, wide_pos, x_pos);
    /* otherwise */
    const __m256 tall_up = _mm256_blendv_ps(_mm256_add_ps(hp, base), _mm256_sub_ps(hp, base), x_pos);
    const __m256 tall_down = _mm256_blendv_ps(_mm256_sub_ps(nhp, base), _mm256_add_ps(nhp, base), x_pos);
    const __m256 tall = _mm256_blendv_ps(tall_down, tall_up, y_pos);
    const __m256 angle = _mm256_blendv_ps(tall, wide, _mm256_cmp_ps(x_abs, y_abs, _CMP_GT_OQ));
    return _mm256_and_ps(angle, nonzero);
}

/* out[i] = gain * fast_atan2f(y[i], x[i]): eight at a time, the rest as before. */
static void atan2_gain(const float *y, const float *x, int n, float gain, float *out)
{
    int i = 0;
    const __m256 g = _mm256_set1_ps(gain);
    for (; i + 8 <= n; i += 8)
        _mm256_storeu_ps(out + i, _mm256_mul_ps(g, fast_atan2f_8(_mm256_loadu_ps(y + i), _mm256_loadu_ps(x + i))));
    for (; i < n; i++)
        out[i] = gain * fast_atan2f(y[i], x[i]);
}

/* Tests: both versions over the same pairs (scalar into a, AVX2 into b). */
CB_EXPORT void cb_test_atan2(const float *y, const float *x, int n, float gain, float *a, float *b)
{
    for (int i = 0; i < n; i++)
        a[i] = gain * fast_atan2f(y[i], x[i]);
    atan2_gain(y, x, n, gain, b);
}

/* ------------------------------------------------------------------ */
/* Per-channel state                                                    */

typedef struct {
    /* moving_averager_f: d_delay_line holds D-1 values; d_out is the oldest. */
    float *ring;
    int pos;
    float out, out_d1, out_d2;
} moving_avg;

typedef struct {
    int enabled;
    double power;           /* mean |x|^2 of the last call's input (ghost check) */

    /* simple_squelch_cc: single_pole_iir<double,double,double> */
    double sq_prev;
    struct cb_bank *alternate;  /* borrowed compact bank for a selected frequency */
    int alternate_index;

    /* rational_resampler: the last nt-1 inputs (history) then this call's input */
    float *rs_buf;          /* the squelch output: real parts [nt - 1 + cap_in], then imaginary parts */
    int rs_skip;            /* first inputs still filling the history (no output) */
    int last_produced;      /* resampler outputs of the last call (tests) */

    /* quadrature_demod_cf: history(2) starts with a zero sample */
    float qd_prev_re, qd_prev_im;

    /* dc_blocker_ff long form */
    moving_avg ma[4];
    float *dc_ring;         /* d_delay_line (D-1) */
    int dc_pos;

    /* fft_filter_fff (overlap-add, same block size as GNU Radio) */
    float *ff_in;           /* nsamples pending input (fftw-aligned, fftsize) */
    int ff_fill;
    float *ff_tail;         /* ntaps - 1 */
    fftwf_complex *ff_spec; /* fftsize / 2 + 1 */
    float *ff_out;          /* fftsize */

    /* symbol_sync_ff input buffer (filter output not consumed yet) */
    float *ss_buf;
    int ss_len, ss_cap;

    /* lookback ring: the last lb_len filter outputs (symbol sync input), so a
     * call's opening sync burst can be searched again once the call is seen */
    float *lb_ring;
    int lb_pos, lb_fill;
    /* the same for the channel's input IQ (interleaved floats; lookback diagnostics) */
    float *iq_ring;
    int iq_pos, iq_fill;

    /* symbol_sync_ff state */
    int interp_clock;       /* 0..interps_per_symbol-1 (2 for Gardner, osps 1) */
    float inst_clock_period, avg_clock_period, inst_interp_period, inst_output_period;
    /* timing_error_detector (Gardner): d_input[0] newest */
    float ted_in[3];
    float ted_error, ted_prev_error;
    int ted_input_clock;
    /* clock_tracking_loop */
    float cl_avg, cl_inst, cl_phase, cl_prev_avg, cl_prev_inst, cl_prev_phase;
    /* interpolating_resampler */
    float ip_phase, ip_wrapped, ip_prev_phase, ip_prev_wrapped;
    int ip_n, ip_prev_n;

    /* scratch for one call */
    float *work_c;          /* resampled complex, cap_in * L */
    float *work_f;          /* demodulated / dc-blocked floats, cap_in * L */
    int cap_in;
} channel;

typedef struct cb_bank {
    int nch;
    int delegated;
    int interp;
    int rs_nt;              /* taps per polyphase branch */
    float *rs_taps;         /* [phase][k] real taps, k = 0..nt-1 (taps[k * L + phase]) */
    float *rs_taps_kp;      /* the same taps as [k][phase] */
    double sq_alpha, sq_one_minus_alpha, sq_threshold;
    float demod_gain;
    int dc_len;
    int ff_ntaps, ff_fftsize, ff_nsamples;
    fftwf_complex *ff_xtaps;
    fftwf_plan ff_fwd, ff_inv;
    float sps, max_dev;
    float cl_alpha, cl_beta, cl_min, cl_max, cl_nom;
    int lb_len;             /* lookback ring length per channel (0 = off) */
    int iq_len;             /* input IQ ring length per channel, in floats (0 = off) */
    channel *ch;

    /* worker pool */
    int nthreads;
    volatile long next_ch;
    volatile long remaining;
    const float *const *job_in;
    int job_n;
    float *const *job_out;
    int job_cap;
    int *job_count;
    volatile int quit;
#ifdef _WIN32
    HANDLE threads[CB_MAX_THREADS];
    HANDLE start_sem;
    HANDLE done_event;
#else
    pthread_t threads[CB_MAX_THREADS];
    pthread_mutex_t mu;
    pthread_cond_t start_cv, done_cv;
    unsigned long generation;
#endif
} cb_bank;

/* ------------------------------------------------------------------ */
/* Stages                                                               */

/* moving_avg_filter's 1/len: a multiply by the reciprocal when len is a power of two (the same
 * correctly rounded result as the division, which costs several times more), else the division. */
static float ma_scale(float y, int len)
{
    return (len & (len - 1)) == 0 ? y * (1.0f / (float)len) : y / (float)len;
}

static float moving_avg_filter(moving_avg *m, int len, float x)
{
    m->out_d1 = m->out;
    if (len > 1) {
        m->out = m->ring[m->pos];       /* oldest of the D-1 delayed values */
        m->ring[m->pos] = x;
        if (++m->pos == len - 1)
            m->pos = 0;
    } else {
        m->out = x;
    }
    float y = x - m->out_d1 + m->out_d2;
    m->out_d2 = y;
    return ma_scale(y, len);
}

/* demod_dc's DC blocker over out[0..n) in place, with the state in locals: the four moving
 * averages and the delay line share one position (they advance together from the reset), so
 * the rings and the state no longer alias each other through the channel struct. Same float
 * operations in the same order as moving_avg_filter. Needs D > 1 and equal positions. */
static void dc_block_fast(cb_bank *b, channel *c, float *out, int n)
{
    const int D = b->dc_len, wrap = D - 1;
    float *CB_RESTRICT r0 = c->ma[0].ring, *CB_RESTRICT r1 = c->ma[1].ring;
    float *CB_RESTRICT r2 = c->ma[2].ring, *CB_RESTRICT r3 = c->ma[3].ring, *CB_RESTRICT rd = c->dc_ring;
    int pos = c->dc_pos;
    float o0 = c->ma[0].out, o1 = c->ma[1].out, o2 = c->ma[2].out, o3 = c->ma[3].out;
    float s0 = c->ma[0].out_d2, s1 = c->ma[1].out_d2, s2 = c->ma[2].out_d2, s3 = c->ma[3].out_d2;
    float p0 = c->ma[0].out_d1, p1 = c->ma[1].out_d1, p2 = c->ma[2].out_d1, p3 = c->ma[3].out_d1;
    const int pow2 = (D & (D - 1)) == 0;
    const float inv = 1.0f / (float)D, fd = (float)D;
    for (int i = 0; i < n; i++) {
        const float v = out[i];
        p0 = o0; o0 = r0[pos]; r0[pos] = v;
        s0 = v - p0 + s0;
        const float y1 = pow2 ? s0 * inv : s0 / fd;
        p1 = o1; o1 = r1[pos]; r1[pos] = y1;
        s1 = y1 - p1 + s1;
        const float y2 = pow2 ? s1 * inv : s1 / fd;
        p2 = o2; o2 = r2[pos]; r2[pos] = y2;
        s2 = y2 - p2 + s2;
        const float y3 = pow2 ? s2 * inv : s2 / fd;
        p3 = o3; o3 = r3[pos]; r3[pos] = y3;
        s3 = y3 - p3 + s3;
        const float y4 = pow2 ? s3 * inv : s3 / fd;
        const float d = rd[pos];
        rd[pos] = o0;
        if (++pos == wrap)
            pos = 0;
        out[i] = d - y4;
    }
    c->ma[0].out = o0; c->ma[1].out = o1; c->ma[2].out = o2; c->ma[3].out = o3;
    c->ma[0].out_d1 = p0; c->ma[1].out_d1 = p1; c->ma[2].out_d1 = p2; c->ma[3].out_d1 = p3;
    c->ma[0].out_d2 = s0; c->ma[1].out_d2 = s1; c->ma[2].out_d2 = s2; c->ma[3].out_d2 = s3;
    for (int k = 0; k < 4; k++)
        c->ma[k].pos = pos;
    c->dc_pos = pos;
}

static void demod_dc(cb_bank *b, channel *c, int n)
{
    const float *in = c->work_c;
    float *out = c->work_f;
    const int D = b->dc_len;
    float pr = c->qd_prev_re, pi = c->qd_prev_im;
    if (D > 1 && c->ma[0].pos == c->dc_pos && c->ma[1].pos == c->dc_pos && c->ma[2].pos == c->dc_pos
            && c->ma[3].pos == c->dc_pos) {
        /* the quadrature demodulator first (its products as before, the angles eight at a time),
         * then the DC blocker: the same values, in passes */
        float res[256], ims[256];
        for (int start = 0; start < n; start += 256) {
            const int count = n - start < 256 ? n - start : 256;
            for (int i = 0; i < count; i++) {
                const float xr = in[2 * (start + i)], xi = in[2 * (start + i) + 1];
                res[i] = xr * pr + xi * pi;
                ims[i] = xi * pr - xr * pi;
                pr = xr;
                pi = xi;
            }
            atan2_gain(ims, res, count, b->demod_gain, out + start);
        }
        c->qd_prev_re = pr;
        c->qd_prev_im = pi;
        dc_block_fast(b, c, out, n);
        return;
    }
    for (int i = 0; i < n; i++) {
        const float xr = in[2 * i], xi = in[2 * i + 1];
        /* in[i] * conj(in[i-1]) */
        const float re = xr * pr + xi * pi;
        const float im = xi * pr - xr * pi;
        pr = xr;
        pi = xi;
        const float v = b->demod_gain * fast_atan2f(im, re);

        const float y1 = moving_avg_filter(&c->ma[0], D, v);
        const float y2 = moving_avg_filter(&c->ma[1], D, y1);
        const float y3 = moving_avg_filter(&c->ma[2], D, y2);
        const float y4 = moving_avg_filter(&c->ma[3], D, y3);
        float d;
        if (D > 1) {
            d = c->dc_ring[c->dc_pos];
            c->dc_ring[c->dc_pos] = c->ma[0].out;
            if (++c->dc_pos == D - 1)
                c->dc_pos = 0;
        } else {
            d = c->ma[0].out;
        }
        out[i] = d - y4;
    }
    c->qd_prev_re = pr;
    c->qd_prev_im = pi;
}

static void ss_reserve(channel *c, int extra)
{
    if (c->ss_len + extra <= c->ss_cap)
        return;
    int cap = c->ss_cap ? c->ss_cap : 4096;
    while (cap < c->ss_len + extra)
        cap *= 2;
    c->ss_buf = (float *)realloc(c->ss_buf, sizeof(float) * cap);
    c->ss_cap = cap;
}

static void ring_write(float *ring, int L, int *pos, int *fill, const float *x, int n)
{
    if (L <= 0 || !ring)
        return;
    if (n >= L) {
        x += n - L;
        n = L;
    }
    const int first = L - *pos < n ? L - *pos : n;
    memcpy(ring + *pos, x, sizeof(float) * first);
    memcpy(ring, x + first, sizeof(float) * (n - first));
    *pos = (*pos + n) % L;
    *fill = *fill + n < L ? *fill + n : L;
}

/* The most recent (at most cap) floats of a ring, oldest first. */
static int ring_read(const float *ring, int L, int pos, int fill, float *out, int cap)
{
    if (L <= 0 || !ring || cap <= 0)
        return 0;
    const int n = fill < cap ? fill : cap;
    const int start = ((pos - n) % L + L) % L;
    const int first = L - start < n ? L - start : n;
    memcpy(out, ring + start, sizeof(float) * first);
    memcpy(out + first, ring, sizeof(float) * (n - first));
    return n;
}

static void lookback_write(const cb_bank *b, channel *c, const float *x, int n)
{
    ring_write(c->lb_ring, b->lb_len, &c->lb_pos, &c->lb_fill, x, n);
}

static void fft_filter(cb_bank *b, channel *c, const float *in, int n)
{
    const int ns = b->ff_nsamples, fs = b->ff_fftsize, tail = b->ff_ntaps - 1;
    while (n > 0) {
        int take = ns - c->ff_fill;
        if (take > n)
            take = n;
        memcpy(c->ff_in + c->ff_fill, in, sizeof(float) * take);
        c->ff_fill += take;
        in += take;
        n -= take;
        if (c->ff_fill < ns)
            break;
        memset(c->ff_in + ns, 0, sizeof(float) * (fs - ns));
        fftwf_execute_dft_r2c(b->ff_fwd, c->ff_in, c->ff_spec);
        const int nbins = fs / 2 + 1;
        for (int j = 0; j < nbins; j++) {
            const float ar = c->ff_spec[j][0], ai = c->ff_spec[j][1];
            const float br = b->ff_xtaps[j][0], bi = b->ff_xtaps[j][1];
            c->ff_spec[j][0] = ar * br - ai * bi;
            c->ff_spec[j][1] = ar * bi + ai * br;
        }
        fftwf_execute_dft_c2r(b->ff_inv, c->ff_spec, c->ff_out);
        for (int j = 0; j < tail; j++)
            c->ff_out[j] += c->ff_tail[j];
        ss_reserve(c, ns);
        memcpy(c->ss_buf + c->ss_len, c->ff_out, sizeof(float) * ns);
        c->ss_len += ns;
        lookback_write(b, c, c->ff_out, ns);
        memcpy(c->ff_tail, c->ff_out + ns, sizeof(float) * tail);
        c->ff_fill = 0;
    }
}

/* interpolating_resampler::next_phase */
static void next_phase(const channel *c, float increment, float *phase, int *phase_n, float *wrapped)
{
    float p = c->ip_wrapped + increment;
    float nf = floorf(p);
    *phase = p;
    *wrapped = p - nf;
    *phase_n = (int)nf;
}

static float mmse_interpolate(const float *in, float mu)
{
    int imu = (int)rintf(mu * MMSE_NSTEPS);
    if (imu < 0)
        imu = 0;
    else if (imu > MMSE_NSTEPS)
        imu = MMSE_NSTEPS;
    /* fir_filter reverses its taps: sum taps[7 - j] * in[j] */
    const float *t = mmse_taps[imu];
    float r = 0.0f;
    for (int j = 0; j < MMSE_NTAPS; j++)
        r += t[MMSE_NTAPS - 1 - j] * in[j];
    return r;
}

/* symbol_sync_ff::general_work for TED_GARDNER, osps 1, IR_MMSE_8TAP, no tags. */
static int symbol_sync(cb_bank *b, channel *c, float *out, int cap)
{
    const int ni = c->ss_len - MMSE_NTAPS;
    if (ni <= 0)
        return 0;
    const float *in = c->ss_buf;
    int ii = 0, oo = 0;
    while (oo < cap) {
        /* advance_internal_clocks (interps per symbol 2, per TED input 1, per output 2) */
        c->interp_clock = (c->interp_clock + 1) % 2;
        const int symbol_clock = c->interp_clock == 0;

        float interp_output = mmse_interpolate(&in[ii], c->ip_wrapped);
        if (symbol_clock)
            out[oo] = interp_output;

        /* d_ted->input(): Gardner needs no lookahead or derivative */
        c->ted_in[2] = c->ted_in[1];
        c->ted_in[1] = c->ted_in[0];
        c->ted_in[0] = interp_output;
        c->ted_input_clock = (c->ted_input_clock + 1) % 2;
        if (c->ted_input_clock == 0) {
            c->ted_prev_error = c->ted_error;
            c->ted_error = (c->ted_in[2] - c->ted_in[0]) * c->ted_in[1];
        }
        const float error = c->ted_error;

        if (symbol_clock) {
            /* clock_tracking_loop::advance_loop */
            c->cl_prev_avg = c->cl_avg;
            c->cl_prev_inst = c->cl_inst;
            c->cl_prev_phase = c->cl_phase;
            c->cl_avg = c->cl_avg + b->cl_beta * error;
            if (c->cl_avg > b->cl_max)
                c->cl_avg = b->cl_max;
            else if (c->cl_avg < b->cl_min)
                c->cl_avg = b->cl_min;
            c->cl_inst = c->cl_avg + b->cl_alpha * error;
            if (c->cl_inst <= 0.f)
                c->cl_inst = c->cl_avg;
            c->cl_phase = c->cl_phase + c->cl_inst;

            c->inst_clock_period = c->cl_inst;
            c->avg_clock_period = c->cl_avg;
            /* phase_wrap */
            {
                const float period = c->cl_avg;
                const float limit = period / 2.0f;
                while (c->cl_phase > limit)
                    c->cl_phase -= period;
                while (c->cl_phase <= -limit)
                    c->cl_phase += period;
            }
            c->inst_interp_period = c->inst_clock_period / 2.0f;
            c->inst_output_period = c->inst_clock_period / 1.0f;

            float la_phase, la_wrapped;
            int la_n;
            next_phase(c, c->inst_clock_period, &la_phase, &la_n, &la_wrapped);
            if (ii + la_n >= ni) {
                /* revert_loop, d_ted->revert(false), revert_internal_clocks */
                c->cl_avg = c->cl_prev_avg;
                c->cl_inst = c->cl_prev_inst;
                c->cl_phase = c->cl_prev_phase;
                if (c->ted_input_clock == 0)
                    c->ted_error = c->ted_prev_error;
                c->ted_input_clock = c->ted_input_clock == 0 ? 1 : c->ted_input_clock - 1;
                c->ted_in[0] = c->ted_in[1];   /* push_back(back), pop_front */
                c->ted_in[1] = c->ted_in[2];
                c->interp_clock = c->interp_clock == 0 ? 1 : c->interp_clock - 1;
                break;
            }
        }

        /* interpolating_resampler::advance_phase */
        c->ip_prev_phase = c->ip_phase;
        c->ip_prev_wrapped = c->ip_wrapped;
        c->ip_prev_n = c->ip_n;
        next_phase(c, c->inst_interp_period, &c->ip_phase, &c->ip_n, &c->ip_wrapped);

        if (symbol_clock)
            oo++;
        ii += c->ip_n;
    }
    if (ii > 0) {
        memmove(c->ss_buf, c->ss_buf + ii, sizeof(float) * (c->ss_len - ii));
        c->ss_len -= ii;
    }
    return oo;
}

static void reset_channel(cb_bank *b, channel *c)
{
    c->sq_prev = 0.0;
    memset(c->rs_buf, 0, sizeof(float) * (b->rs_nt - 1));
    memset(c->rs_buf + (b->rs_nt - 1) + c->cap_in, 0, sizeof(float) * (b->rs_nt - 1));
    /* GNU Radio fills a block's history from the stream itself: the resampler's
     * first nt-1 inputs only become history and produce no output. */
    c->rs_skip = b->rs_nt - 1;
    c->qd_prev_re = c->qd_prev_im = 0.0f;
    for (int k = 0; k < 4; k++) {
        if (b->dc_len > 1)
            memset(c->ma[k].ring, 0, sizeof(float) * (b->dc_len - 1));
        c->ma[k].pos = 0;
        c->ma[k].out = c->ma[k].out_d1 = c->ma[k].out_d2 = 0.0f;
    }
    if (b->dc_len > 1)
        memset(c->dc_ring, 0, sizeof(float) * (b->dc_len - 1));
    c->dc_pos = 0;
    c->ff_fill = 0;
    memset(c->ff_tail, 0, sizeof(float) * (b->ff_ntaps - 1));
    c->ss_len = 0;
    c->lb_pos = c->lb_fill = 0;
    c->iq_pos = c->iq_fill = 0;

    /* symbol_sync_ff constructor */
    c->interp_clock = 1;                     /* sync_reset_internal_clocks */
    c->inst_clock_period = b->sps;
    c->avg_clock_period = b->sps;
    c->inst_output_period = b->sps;
    c->inst_interp_period = b->sps / 2.0f;
    c->ted_in[0] = c->ted_in[1] = c->ted_in[2] = 0.0f;
    c->ted_error = c->ted_prev_error = 0.0f;
    c->ted_input_clock = 1;                  /* inputs per symbol - 1 */
    c->cl_avg = c->cl_prev_avg = b->cl_nom;
    c->cl_inst = c->cl_prev_inst = b->cl_nom;
    c->cl_phase = c->cl_prev_phase = 0.0f;
    /* interpolating_resampler::sync_reset(sps) */
    c->ip_phase = b->sps;
    {
        const float nf = floorf(c->ip_phase);
        c->ip_wrapped = c->ip_phase - nf;
        c->ip_n = (int)nf;
    }
    c->ip_prev_phase = c->ip_phase;
    c->ip_prev_wrapped = c->ip_wrapped;
    c->ip_prev_n = c->ip_n;
}

static int ensure_scratch(cb_bank *b, channel *c, int n)
{
    if (n <= c->cap_in)
        return 1;
    int cap = c->cap_in ? c->cap_in : 1024;
    while (cap < n)
        cap *= 2;
    const int hist = b->rs_nt - 1;
    float *rs = (float *)realloc(c->rs_buf, sizeof(float) * 2 * (hist + cap));
    if (!rs)
        return 0;
    if (c->cap_in)          /* the imaginary history moves with the larger real part */
        memmove(rs + hist + cap, rs + hist + c->cap_in, sizeof(float) * hist);
    c->rs_buf = rs;
    float *wc = (float *)realloc(c->work_c, sizeof(float) * 2 * cap * b->interp);
    if (!wc)
        return 0;
    c->work_c = wc;
    float *wf = (float *)realloc(c->work_f, sizeof(float) * cap * b->interp);
    if (!wf)
        return 0;
    c->work_f = wf;
    c->cap_in = cap;
    return 1;
}

/* rational_resampler_ccc (decimation 1) over inputs first..n-1: out[(m-first)*L+p] (complex,
 * interleaved) = sum over k = 0, 1, ... nt-1, in that order, of taps[k*L+p] * x[m-k], each product
 * rounded and then added (no FMA), from 0. xr/xi point at input 0; the nt-1 values before it are
 * the history. Eight consecutive inputs per AVX2 vector, the rest one by one: the same sums. */
static void resample(const cb_bank *b, const float *xr, const float *xi, int first, int n, float *o)
{
    const int L = b->interp, nt = b->rs_nt;
    const float *taps = b->rs_taps_kp;            /* [k][phase] */
    int m = first;
    for (; m + 8 <= n; m += 8) {
        float *dst = o + 2 * (m - first) * L;
        for (int p = 0; p < L; p++) {
            __m256 ar = _mm256_setzero_ps(), ai = _mm256_setzero_ps();
            for (int k = 0; k < nt; k++) {
                const __m256 t = _mm256_set1_ps(taps[k * L + p]);
                ar = _mm256_add_ps(ar, _mm256_mul_ps(t, _mm256_loadu_ps(xr + m - k)));
                ai = _mm256_add_ps(ai, _mm256_mul_ps(t, _mm256_loadu_ps(xi + m - k)));
            }
            float vr[8], vi[8];
            _mm256_storeu_ps(vr, ar);
            _mm256_storeu_ps(vi, ai);
            for (int j = 0; j < 8; j++) {
                dst[2 * (j * L + p)] = vr[j];
                dst[2 * (j * L + p) + 1] = vi[j];
            }
        }
    }
    for (; m < n; m++) {
        float *dst = o + 2 * (m - first) * L;
        for (int p = 0; p < L; p++) {
            float ar = 0.0f, ai = 0.0f;
            for (int k = 0; k < nt; k++) {
                const float t = taps[k * L + p];
                const float pr = t * xr[m - k], pi = t * xi[m - k];
                ar = ar + pr;
                ai = ai + pi;
            }
            dst[2 * p] = ar;
            dst[2 * p + 1] = ai;
        }
    }
}

static int process_channel(cb_bank *b, int index, const float *in, int n, float *out, int cap)
{
    channel *c = &b->ch[index];
    if (c->alternate) return process_channel(c->alternate, c->alternate_index, in, n, out, cap);
    if (!c->enabled || n <= 0) {
        c->power = 0.0;
        return 0;
    }
    if (!ensure_scratch(b, c, n))
        return 0;
    {
        double acc = 0.0;
        for (int i = 0; i < 2 * n; i++)
            acc += (double)in[i] * in[i];
        c->power = acc / n;
    }
    ring_write(c->iq_ring, b->iq_len, &c->iq_pos, &c->iq_fill, in, 2 * n);

    /* simple_squelch_cc into the resampler's input area (real and imaginary parts apart) */
    float *sq_re = c->rs_buf + (b->rs_nt - 1);
    float *sq_im = c->rs_buf + 2 * (b->rs_nt - 1) + c->cap_in;
    double prev = c->sq_prev;
    const double alpha = b->sq_alpha, one_minus = b->sq_one_minus_alpha, thr = b->sq_threshold;
    for (int i = 0; i < n; i++) {
        const float re = in[2 * i], im = in[2 * i + 1];
        const double mag = re * re + im * im;   /* float products, as in GNU Radio */
        prev = alpha * mag + one_minus * prev;
        if (prev >= thr) {
            sq_re[i] = re;
            sq_im[i] = im;
        } else {
            sq_re[i] = 0.0f;
            sq_im[i] = 0.0f;
        }
    }
    c->sq_prev = prev;

    /* rational_resampler_ccc (decimation 1): out[m*L+p] = sum_k taps[k*L+p] x[m-k];
     * the squelch wrote this call's input right behind the nt-1 history samples. */
    int produced;
    {
        const int L = b->interp, nt = b->rs_nt, hist = nt - 1;
        const int first = c->rs_skip < n ? c->rs_skip : n;
        c->rs_skip -= first;
        float *re_hist = c->rs_buf, *im_hist = c->rs_buf + hist + c->cap_in;
        resample(b, re_hist + hist, im_hist + hist, first, n, c->work_c);
        memmove(re_hist, re_hist + n, sizeof(float) * hist);
        memmove(im_hist, im_hist + n, sizeof(float) * hist);
        produced = (n - first) * L;
    }
    c->last_produced = produced;
    if (produced > 0) {
        demod_dc(b, c, produced);
        fft_filter(b, c, c->work_f, produced);
    }
    return symbol_sync(b, c, out, cap);
}

/* ------------------------------------------------------------------ */
/* Worker pool                                                          */

static void run_jobs(cb_bank *b)
{
    for (;;) {
#ifdef _WIN32
        long i = InterlockedIncrement(&b->next_ch) - 1;
#else
        long i = __sync_fetch_and_add(&b->next_ch, 1);
#endif
        if (i >= b->nch)
            break;
        b->job_count[i] = process_channel(b, (int)i, b->job_in[i], b->job_n, b->job_out[i], b->job_cap);
#ifdef _WIN32
        if (InterlockedDecrement(&b->remaining) == 0)
            SetEvent(b->done_event);
#else
        if (__sync_sub_and_fetch(&b->remaining, 1) == 0) {
            pthread_mutex_lock(&b->mu);
            pthread_cond_broadcast(&b->done_cv);
            pthread_mutex_unlock(&b->mu);
        }
#endif
    }
}

#ifdef _WIN32
static DWORD WINAPI worker_main(LPVOID arg)
{
    cb_bank *b = (cb_bank *)arg;
    for (;;) {
        WaitForSingleObject(b->start_sem, INFINITE);
        if (b->quit)
            return 0;
        run_jobs(b);
    }
}
#else
static void *worker_main(void *arg)
{
    cb_bank *b = (cb_bank *)arg;
    unsigned long seen = 0;
    for (;;) {
        pthread_mutex_lock(&b->mu);
        while (b->generation == seen && !b->quit)
            pthread_cond_wait(&b->start_cv, &b->mu);
        seen = b->generation;
        int quit = b->quit;
        pthread_mutex_unlock(&b->mu);
        if (quit)
            return NULL;
        run_jobs(b);
    }
}
#endif

/* ------------------------------------------------------------------ */
/* API                                                                  */

CB_EXPORT void cb_destroy(cb_bank *b);

CB_EXPORT cb_bank *cb_create(int nch,
                             int interp,
                             const float *rs_taps,
                             int rs_ntaps,
                             double squelch_db,
                             double squelch_alpha,
                             float demod_gain,
                             int dc_len,
                             const float *rx_taps,
                             int rx_ntaps,
                             float sps,
                             float loop_bw,
                             float damping,
                             float ted_gain,
                             float max_dev,
                             int nthreads)
{
    if (nch <= 0 || interp <= 0 || interp > CB_MAX_INTERP || rs_ntaps <= 0 || rx_ntaps <= 0 || dc_len <= 0 || sps <= 1.0f)
        return NULL;
    cb_bank *b = (cb_bank *)calloc(1, sizeof(cb_bank));
    if (!b)
        return NULL;
    b->nch = nch;
    b->interp = interp;

    /* rational_resampler::set_taps pads to a multiple of L; branch p gets taps[k*L+p]. */
    b->rs_nt = (rs_ntaps + interp - 1) / interp;
    b->rs_taps = (float *)calloc((size_t)b->rs_nt * interp, sizeof(float));
    b->rs_taps_kp = (float *)calloc((size_t)b->rs_nt * interp, sizeof(float));
    for (int i = 0; i < rs_ntaps; i++) {
        b->rs_taps[(i % interp) * b->rs_nt + i / interp] = rs_taps[i];
        b->rs_taps_kp[i] = rs_taps[i];
    }

    b->sq_alpha = squelch_alpha;
    b->sq_one_minus_alpha = 1.0 - squelch_alpha;
    b->sq_threshold = pow(10.0, squelch_db / 10);
    b->demod_gain = demod_gain;
    b->dc_len = dc_len;

    /* fft_filter::compute_sizes */
    b->ff_ntaps = rx_ntaps;
    b->ff_fftsize = (int)(2 * pow(2.0, ceil(log((double)rx_ntaps) / log(2.0))));
    b->ff_nsamples = b->ff_fftsize - rx_ntaps + 1;
    {
        const int fs = b->ff_fftsize;
        float *t = (float *)fftwf_malloc(sizeof(float) * fs);
        b->ff_xtaps = (fftwf_complex *)fftwf_malloc(sizeof(fftwf_complex) * (fs / 2 + 1));
        float *scratch = (float *)fftwf_malloc(sizeof(float) * fs);
        fftwf_complex *spec = (fftwf_complex *)fftwf_malloc(sizeof(fftwf_complex) * (fs / 2 + 1));
        const float scale = 1.0f / fs;
        for (int i = 0; i < fs; i++)
            t[i] = i < rx_ntaps ? rx_taps[i] * scale : 0.0f;
        fftwf_plan p = fftwf_plan_dft_r2c_1d(fs, t, b->ff_xtaps, FFTW_ESTIMATE);
        fftwf_execute(p);
        fftwf_destroy_plan(p);
        b->ff_fwd = fftwf_plan_dft_r2c_1d(fs, scratch, spec, FFTW_ESTIMATE);
        b->ff_inv = fftwf_plan_dft_c2r_1d(fs, spec, scratch, FFTW_ESTIMATE);
        fftwf_free(t);
        fftwf_free(scratch);
        fftwf_free(spec);
    }

    /* symbol_sync_ff / clock_tracking_loop constructors */
    b->sps = sps;
    b->max_dev = max_dev;
    b->cl_max = sps + max_dev;
    b->cl_min = sps - max_dev;
    b->cl_nom = (sps < b->cl_min || sps > b->cl_max) ? (b->cl_max + b->cl_min) / 2.0f : sps;
    {
        /* clock_tracking_loop::update_gains */
        float omega_n_T = loop_bw, zeta = damping;
        float zeta_omega_n_T = zeta * omega_n_T;
        float k0 = 2.0f / ted_gain;
        float k1 = expf(-zeta_omega_n_T);
        float sinh_zeta_omega_n_T = sinhf(zeta_omega_n_T);
        float omega_d_T, cosx_omega_d_T;
        if (zeta > 1.0f) {
            omega_d_T = omega_n_T * sqrtf(zeta * zeta - 1.0f);
            cosx_omega_d_T = coshf(omega_d_T);
        } else if (zeta == 1.0f) {
            omega_d_T = 0.0f;
            cosx_omega_d_T = 1.0f;
        } else {
            omega_d_T = omega_n_T * sqrtf((float)(1.0 - zeta * zeta));
            cosx_omega_d_T = cosf(omega_d_T);
        }
        b->cl_alpha = k0 * k1 * sinh_zeta_omega_n_T;
        b->cl_beta = k0 * (1 - k1 * (sinh_zeta_omega_n_T + cosx_omega_d_T));
    }

    b->ch = (channel *)calloc(nch, sizeof(channel));
    for (int i = 0; i < nch; i++) {
        channel *c = &b->ch[i];
        c->enabled = 1;
        for (int k = 0; k < 4; k++)
            c->ma[k].ring = dc_len > 1 ? (float *)calloc(dc_len - 1, sizeof(float)) : NULL;
        c->dc_ring = dc_len > 1 ? (float *)calloc(dc_len - 1, sizeof(float)) : NULL;
        c->ff_in = (float *)fftwf_malloc(sizeof(float) * b->ff_fftsize);
        c->ff_out = (float *)fftwf_malloc(sizeof(float) * b->ff_fftsize);
        c->ff_spec = (fftwf_complex *)fftwf_malloc(sizeof(fftwf_complex) * (b->ff_fftsize / 2 + 1));
        c->ff_tail = (float *)calloc(rx_ntaps, sizeof(float));
        if (!ensure_scratch(b, c, 1024)) {
            cb_destroy(b);
            return NULL;
        }
        reset_channel(b, c);
    }

    if (nthreads < 1)
        nthreads = 1;
    if (nthreads > CB_MAX_THREADS)
        nthreads = CB_MAX_THREADS;
    b->nthreads = nthreads;
#ifdef _WIN32
    b->start_sem = CreateSemaphore(NULL, 0, CB_MAX_THREADS, NULL);
    b->done_event = CreateEvent(NULL, FALSE, FALSE, NULL);
    for (int i = 0; i < nthreads - 1; i++)
        b->threads[i] = CreateThread(NULL, 0, worker_main, b, 0, NULL);
#else
    pthread_mutex_init(&b->mu, NULL);
    pthread_cond_init(&b->start_cv, NULL);
    pthread_cond_init(&b->done_cv, NULL);
    for (int i = 0; i < nthreads - 1; i++)
        pthread_create(&b->threads[i], NULL, worker_main, b);
#endif
    return b;
}

CB_EXPORT void cb_destroy(cb_bank *b)
{
    if (!b)
        return;
    b->quit = 1;
#ifdef _WIN32
    if (b->start_sem) {
        ReleaseSemaphore(b->start_sem, b->nthreads, NULL);
        for (int i = 0; i < b->nthreads - 1; i++) {
            if (b->threads[i]) {
                WaitForSingleObject(b->threads[i], INFINITE);
                CloseHandle(b->threads[i]);
            }
        }
        CloseHandle(b->start_sem);
        CloseHandle(b->done_event);
    }
#else
    if (b->nthreads) {
        pthread_mutex_lock(&b->mu);
        pthread_cond_broadcast(&b->start_cv);
        pthread_mutex_unlock(&b->mu);
        for (int i = 0; i < b->nthreads - 1; i++)
            pthread_join(b->threads[i], NULL);
        pthread_mutex_destroy(&b->mu);
        pthread_cond_destroy(&b->start_cv);
        pthread_cond_destroy(&b->done_cv);
    }
#endif
    if (b->ch) {
        for (int i = 0; i < b->nch; i++) {
            channel *c = &b->ch[i];
            for (int k = 0; k < 4; k++)
                free(c->ma[k].ring);
            free(c->dc_ring);
            if (c->ff_in)
                fftwf_free(c->ff_in);
            if (c->ff_out)
                fftwf_free(c->ff_out);
            if (c->ff_spec)
                fftwf_free(c->ff_spec);
            free(c->ff_tail);
            free(c->ss_buf);
            free(c->lb_ring);
            free(c->iq_ring);
            free(c->rs_buf);
            free(c->work_c);
            free(c->work_f);
        }
        free(b->ch);
    }
    if (b->ff_fwd)
        fftwf_destroy_plan(b->ff_fwd);
    if (b->ff_inv)
        fftwf_destroy_plan(b->ff_inv);
    if (b->ff_xtaps)
        fftwf_free(b->ff_xtaps);
    free(b->rs_taps);
    free(b->rs_taps_kp);
    free(b);
}

/* simple_squelch_cc::set_threshold; safe between process calls (a double store). */
CB_EXPORT void cb_set_threshold(cb_bank *b, double squelch_db)
{
    b->sq_threshold = pow(10.0, squelch_db / 10);
    for (int i=0;i<b->nch;++i) if(b->ch[i].alternate) b->ch[i].alternate->sq_threshold=b->sq_threshold;
}
CB_EXPORT void cb_copy_threshold(cb_bank *target,const cb_bank *source) { if(target&&source)target->sq_threshold=source->sq_threshold; }

/* Install only between process calls. The owner keeps the compact bank alive. */
CB_EXPORT int cb_set_alternate(cb_bank *b, int index, cb_bank *other, int local)
{
    if(!b||index<0||index>=b->nch||b->delegated||(other&&(other==b||local<0||local>=other->nch||other->ch[local].alternate)))return -1;
    b->ch[index].alternate=other;b->ch[index].alternate_index=local;
    if(other){other->delegated=1;other->ch[local].enabled=b->ch[index].enabled;other->sq_threshold=b->sq_threshold;}
    return 0;
}

/* A disabled channel drops its input like a disabled blocks.copy gate. */
CB_EXPORT void cb_set_enabled(cb_bank *b, int index, int enabled)
{
    if (index >= 0 && index < b->nch)
    {
        b->ch[index].enabled = enabled ? 1 : 0;
        if(b->ch[index].alternate) b->ch[index].alternate->ch[b->ch[index].alternate_index].enabled=enabled?1:0;
    }
}

CB_EXPORT int cb_threads(const cb_bank *b) { return b->nthreads; }

/* Each channel's mean input power (|x|^2) over the last process call. */
CB_EXPORT void cb_powers(const cb_bank *b, double *out)
{
    for (int i = 0; i < b->nch; i++)
        out[i] = b->ch[i].alternate ? b->ch[i].alternate->ch[b->ch[i].alternate_index].power : b->ch[i].power;
}

/* Keep each channel's last `samples` matched-filter outputs (0 = off). Call
 * between process calls; the rings start empty. Returns 0, or -1 when out of memory. */
CB_EXPORT int cb_set_lookback(cb_bank *b, int samples)
{
    if (samples < 0)
        samples = 0;
    for (int i = 0; i < b->nch; i++) {
        channel *c = &b->ch[i];
        free(c->lb_ring);
        c->lb_ring = NULL;
        c->lb_pos = c->lb_fill = 0;
    }
    b->lb_len = 0;
    if (!samples)
        return 0;
    for (int i = 0; i < b->nch; i++) {
        b->ch[i].lb_ring = (float *)malloc(sizeof(float) * samples);
        if (!b->ch[i].lb_ring) {
            cb_set_lookback(b, 0);
            return -1;
        }
    }
    b->lb_len = samples;
    return 0;
}

/* The most recent (at most cap) lookback samples of one channel, oldest
 * first. Call between process calls. Returns the number copied. */
CB_EXPORT int cb_lookback(const cb_bank *b, int index, float *out, int cap)
{
    if (index < 0 || index >= b->nch)
        return 0;
    if(b->ch[index].alternate)return cb_lookback(b->ch[index].alternate,b->ch[index].alternate_index,out,cap);
    const channel *c = &b->ch[index];
    return ring_read(c->lb_ring, b->lb_len, c->lb_pos, c->lb_fill, out, cap);
}

/* Matched-filter outputs of one channel the symbol sync has not consumed yet: the
 * newest end of the lookback ring, after the last symbol it output. Call between
 * process calls (core/rf/frame_refine.py maps symbol indexes to ring samples with it). */
CB_EXPORT int cb_pending(const cb_bank *b, int index)
{
    if (index < 0 || index >= b->nch)
        return 0;
    if(b->ch[index].alternate)return cb_pending(b->ch[index].alternate,b->ch[index].alternate_index);
    return b->ch[index].ss_len;
}

/* Demodulated samples (demodulator rate) of every channel not turned into symbols
 * yet: the matched filter's unfiltered block plus the symbol sync's unconsumed input.
 * A batch's last symbol lies about (backlog + sps - 3.5) / interp input samples before
 * the batch's end; the FFT block alone moves that by up to one block (0.3 frame), so
 * frame times between receivers (core/rf/diversity.py) take it into account. */
CB_EXPORT void cb_backlogs(const cb_bank *b, int *out)
{
    for (int i = 0; i < b->nch; i++)
    {
        const channel *c=b->ch[i].alternate ? &b->ch[i].alternate->ch[b->ch[i].alternate_index] : &b->ch[i];
        out[i] = c->ff_fill + c->ss_len;
    }
}

/* Keep each channel's last `samples` input IQ samples (lookback diagnostics; 0 = off).
 * Call between process calls. Returns 0, or -1 when out of memory. */
CB_EXPORT int cb_set_iq_lookback(cb_bank *b, int samples)
{
    if (samples < 0)
        samples = 0;
    for (int i = 0; i < b->nch; i++) {
        channel *c = &b->ch[i];
        free(c->iq_ring);
        c->iq_ring = NULL;
        c->iq_pos = c->iq_fill = 0;
    }
    b->iq_len = 0;
    if (!samples)
        return 0;
    for (int i = 0; i < b->nch; i++) {
        b->ch[i].iq_ring = (float *)malloc(sizeof(float) * 2 * (size_t)samples);
        if (!b->ch[i].iq_ring) {
            cb_set_iq_lookback(b, 0);
            return -1;
        }
    }
    b->iq_len = 2 * samples;
    return 0;
}

/* The most recent (at most cap) input IQ samples of one channel, oldest first,
 * interleaved (2 floats each). Call between process calls. Returns the samples copied. */
CB_EXPORT int cb_iq_lookback(const cb_bank *b, int index, float *out, int cap)
{
    if (index < 0 || index >= b->nch)
        return 0;
    if(b->ch[index].alternate)return cb_iq_lookback(b->ch[index].alternate,b->ch[index].alternate_index,out,cap);
    const channel *c = &b->ch[index];
    return ring_read(c->iq_ring, b->iq_len, c->iq_pos, c->iq_fill, out, 2 * cap) / 2;
}

/* Tests: the last call's intermediate signal of one channel.
 * stage 0: resampler output (complex, 2 floats per sample), 1: after the DC blocker.
 * Returns the number of floats copied. */
CB_EXPORT int cb_debug_stage(const cb_bank *b, int index, int stage, float *out, int cap)
{
    if (index < 0 || index >= b->nch)
        return 0;
    if(b->ch[index].alternate)return cb_debug_stage(b->ch[index].alternate,b->ch[index].alternate_index,stage,out,cap);
    const channel *c = &b->ch[index];
    int count = stage == 0 ? 2 * c->last_produced : c->last_produced;
    if (count > cap)
        count = cap;
    memcpy(out, stage == 0 ? c->work_c : c->work_f, sizeof(float) * count);
    return count;
}

/*
 * in[ch]: n complex samples (interleaved float32) per channel.
 * out[ch]: room for cap symbols; count[ch] receives how many were written.
 * Samples a full output buffer could not take stay queued for the next call.
 */
CB_EXPORT int cb_process(cb_bank *b, const float *const *in, int n, float *const *out, int cap, int *count)
{
    if (n < 0 || cap <= 0)
        return -1;
    b->job_in = in;
    b->job_n = n;
    b->job_out = out;
    b->job_cap = cap;
    b->job_count = count;
#ifdef _WIN32
    /* Job fields first, then the counters: a worker still in run_jobs from the
     * previous call may pick up a channel as soon as next_ch drops to 0. */
    InterlockedExchange(&b->remaining, b->nch);
    InterlockedExchange(&b->next_ch, 0);
    if (b->nthreads > 1)
        ReleaseSemaphore(b->start_sem, b->nthreads - 1, NULL);
    run_jobs(b);
    if (b->nthreads > 1) {
        while (b->remaining > 0)
            WaitForSingleObject(b->done_event, INFINITE);
    }
#else
    __sync_lock_test_and_set(&b->remaining, b->nch);
    __sync_lock_test_and_set(&b->next_ch, 0);
    __sync_synchronize();
    if (b->nthreads > 1) {
        pthread_mutex_lock(&b->mu);
        b->generation++;
        pthread_cond_broadcast(&b->start_cv);
        pthread_mutex_unlock(&b->mu);
    }
    run_jobs(b);
    if (b->nthreads > 1) {
        pthread_mutex_lock(&b->mu);
        while (b->remaining > 0)
            pthread_cond_wait(&b->done_cv, &b->mu);
        pthread_mutex_unlock(&b->mu);
    }
#endif
    return 0;
}
