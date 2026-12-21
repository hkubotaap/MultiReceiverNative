/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Symbol-timing search of core/analysis/dqpsk_rtcm.demodulate in C.
 *
 * For each trial phase the matched-filter output is sampled every `sps`
 * samples (linear interpolation, as np.interp), the differential phases
 * are taken (np.angle of v[k] * conj(v[k-1])) and their 4th-power moment
 * mean(exp(4j * delta)) is formed. The phase with the largest |moment|
 * wins (first one on ties, like the Python loop). This loop was ~85 % of
 * the DQPSK branch's CPU on noise, where every 10 s acquisition runs it.
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define DQ_EXPORT __declspec(dllexport)
#else
#define DQ_EXPORT __attribute__((visibility("default")))
#endif

/* np.interp on the integer grid 0..n-1 (x within range). */
static double interp_grid(const double *y, int n, double x)
{
    double jf = floor(x);
    int j = (int)jf;
    if (j >= n - 1)
        return y[n - 1];
    if (x == jf)
        return y[j];
    double slope = (y[j + 1] - y[j]) / 1.0;
    return slope * (x - jf) + y[j];
}

/*
 * re/im: matched filter output (n samples). Positions start + k * sps for
 * start = margin + phase, k while position < n - margin (np.arange).
 * delta_out: room for `cap` values; receives the best phase's deltas.
 * Returns the number of deltas, or -1 if cap is too small / nothing to do.
 */
DQ_EXPORT int dq_phase_search(const double *re, const double *im, int n, double margin, double sps,
                              double phase_step, int phases, double *delta_out, int cap,
                              double *best_score, double *best_re, double *best_im, double *best_phase)
{
    if (n <= 0 || phases <= 0)
        return -1;
    double *delta = (double *)malloc(sizeof(double) * (size_t)(cap > 0 ? cap : 1));
    if (!delta)
        return -1;
    int best_count = -1;
    double best = -1.0;
    for (int p = 0; p < phases; p++) {
        const double phase = p * phase_step;
        const double start = margin + phase, stop = n - margin;
        const double span = ceil((stop - start) / sps);
        const int count = span > 0 ? (int)span : 0;
        if (count < 2)
            continue;
        if (count - 1 > cap) {
            free(delta);
            return -1;
        }
        double pr = interp_grid(re, n, start), pi = interp_grid(im, n, start);
        double sum_re = 0.0, sum_im = 0.0;
        for (int k = 1; k < count; k++) {
            const double x = start + k * sps;
            const double vr = interp_grid(re, n, x), vi = interp_grid(im, n, x);
            /* v[k] * conj(v[k-1]) the way numpy multiplies complex numbers */
            const double zr = vr * pr - vi * (-pi);
            const double zi = vr * (-pi) + vi * pr;
            const double d = atan2(zi, zr);
            delta[k - 1] = d;
            sum_re += cos(4.0 * d);
            sum_im += sin(4.0 * d);
            pr = vr;
            pi = vi;
        }
        const double m_re = sum_re / (count - 1), m_im = sum_im / (count - 1);
        const double score = hypot(m_re, m_im);
        if (best_count < 0 || score > best) {
            best = score;
            best_count = count - 1;
            *best_re = m_re;
            *best_im = m_im;
            *best_phase = phase;
            memcpy(delta_out, delta, sizeof(double) * (size_t)best_count);
        }
    }
    free(delta);
    *best_score = best;
    return best_count;
}

/*
 * scipy.signal.sosfilt(sos, x, zi=zi) in place: second-order sections in
 * transposed direct form II, the same operations in the same order as
 * scipy's _sosfilt, so the burst gate of BurstReceiver needs no scipy
 * (importing scipy.signal cost ~0.8 s of every receiver start).
 * sos: nsec rows of b0 b1 b2 a0 a1 a2 (a0 == 1); zi: nsec rows of 2, updated.
 */
DQ_EXPORT void dq_sosfilt(const double *sos, int nsec, double *x, int n, double *zi)
{
    for (int i = 0; i < n; i++) {
        double x_cur = x[i];
        for (int s = 0; s < nsec; s++) {
            const double *c = sos + 6 * s;
            double *z = zi + 2 * s;
            const double x_new = c[0] * x_cur + z[0];
            z[0] = c[1] * x_cur - c[4] * x_new + z[1];
            z[1] = c[2] * x_cur - c[5] * x_new;
            x_cur = x_new;
        }
        x[i] = x_cur;
    }
}
