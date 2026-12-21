/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Call-head search candidates: the first half of core/rf/sync_lookback.find_sync_burst in C.
 *
 * For each of `phases` sampling phases the matched-filter ring is sampled every `sps`
 * samples (linear interpolation, as np.interp on the integer grid), and every 10-symbol
 * window of that row is scored by its sync-word fit after removing its own DC and gain
 * (sync_lookback._sync_fits). The NumPy version spends ~50 ms of a 70 ms search on this,
 * 20 searches a second at peak; the arithmetic is ~10 M flops. The candidates come out in
 * the order the Python loop builds them (phase, then position) so the caller's stable sort
 * breaks ties the same way. Sums run in NumPy's order; the gain's dot product is a BLAS
 * call in NumPy, so fits and gains agree to ~1e-15, not bit for bit.
 */
#include <math.h>

#ifdef _WIN32
#define SL_EXPORT __declspec(dllexport)
#else
#define SL_EXPORT __attribute__((visibility("default")))
#endif

#define SL_FRAME 192
#define SL_SYNC 10

static const double WORD[SL_SYNC] = {-3, 1, -3, 3, -3, -3, 3, 3, -1, 3};
static const double WORD_ENERGY = 74.0;

/* np.interp on the integer grid 0..n-1 (x within range). */
static double interp_grid(const double *y, int n, double x)
{
    double jf = floor(x);
    int j = (int)jf;
    if (j >= n - 1)
        return y[n - 1];
    if (x == jf)
        return y[j];
    return (y[j + 1] - y[j]) * (x - jf) + y[j];
}

/*
 * x: n samples (the symbol gain already applied). span: n - 1 - 8, as in find_sync_burst.
 * rows: phases x row_stride doubles; row i gets the interpolated symbols of phase i, whose
 * length goes to counts[i]. Candidates (fit <= fit_max, gain within [gain_lo, gain_hi]) are
 * written to the cand_* arrays while there is room. Returns how many there are in all,
 * which the caller compares with cap (call again with a larger cap when it is exceeded).
 */
SL_EXPORT int sl_candidates(const double *x, int n, int span, double sps, int phases,
                            double *rows, int row_stride, int *counts,
                            double fit_max, double gain_lo, double gain_hi, int cap,
                            int *cand_phase, int *cand_pos, double *cand_dc, double *cand_gain,
                            double *cand_fit)
{
    int total = 0;
    for (int ph = 0; ph < phases; ph++) {
        double phase = (double)ph * (sps / phases);
        int count = (int)(((double)span - phase) / sps);
        double *row = rows + (long)ph * row_stride;
        if (count < 0)
            count = 0;
        if (count > row_stride)
            count = row_stride;
        counts[ph] = count;
        for (int k = 0; k < count; k++)
            row[k] = interp_grid(x, n, phase + (double)k * sps);
        for (int p = 0; p + SL_FRAME <= count; p++) {
            const double *s = row + p;
            double dc, gain, fit, dot = 0.0, sq = 0.0, c[SL_SYNC];
            /* numpy's add.reduce over 10 values: eight lanes, then the last two */
            dc = (((s[0] + s[1]) + (s[2] + s[3])) + ((s[4] + s[5]) + (s[6] + s[7]))) + s[8];
            dc = (dc + s[9]) / SL_SYNC;
            for (int i = 0; i < SL_SYNC; i++) {
                c[i] = s[i] - dc;
                dot += c[i] * WORD[i];
            }
            gain = dot / WORD_ENERGY;
            if (!(gain >= gain_lo && gain <= gain_hi))
                continue;
            for (int i = 0; i < SL_SYNC; i++) {
                double e = c[i] - gain * WORD[i];
                sq += e * e;
            }
            fit = sq / (gain * gain);
            if (!(fit <= fit_max))
                continue;
            if (total < cap) {
                cand_phase[total] = ph;
                cand_pos[total] = p;
                cand_dc[total] = dc;
                cand_gain[total] = gain;
                cand_fit[total] = fit;
            }
            total++;
        }
    }
    return total;
}
