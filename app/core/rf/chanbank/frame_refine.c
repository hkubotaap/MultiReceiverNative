/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Frame re-extraction: core/rf/frame_refine.refine_frame in C.
 *
 * Every detected frame (and flywheel slot) is re-read from the matched-filter
 * ring: the sync word's fit at +-3 symbols x 16 phases around the loop's
 * sampling, then the best 8 starts read as whole frames with their level
 * (plus a linear drift) and gain refined by least squares on the decided
 * levels. The NumPy version cost ~1 ms a frame in per-call overhead (~0.5
 * core at 20 active stations on both demod chains); the arithmetic is ~20 k
 * flops. Same steps and order as the Python, sums pairwise like NumPy, so the
 * result matches it to float rounding.
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define FR_EXPORT __declspec(dllexport)
#else
#define FR_EXPORT __attribute__((visibility("default")))
#endif

#define FR_FRAME 192
#define FR_SYNC 10
#define FR_WINDOW_SYMBOLS 3
#define FR_PHASES 16
#define FR_STARTS (2 * FR_WINDOW_SYMBOLS * FR_PHASES + 1)
#define FR_TOP 8
#define FR_DD_ITERATIONS 2
#define FR_GAIN_MIN 0.4
#define FR_GAIN_MAX 1.8

static const double SYNC_WORD[FR_SYNC] = {-3, 1, -3, 3, -3, -3, 3, 3, -1, 3};
static const double SYNC_ENERGY = 9 + 1 + 9 + 9 + 9 + 9 + 9 + 9 + 1 + 9;
static const double LEVELS[4] = {-3, -1, 1, 3};

/* np.interp on the integer grid 0..n-1 (x within range, as the callers keep it). */
static double interp_grid(const float *y, int n, double gain, double x)
{
    double jf = floor(x);
    int j = (int)jf;
    if (j >= n - 1)
        return (double)y[n - 1] * gain;
    if (x == jf)
        return (double)y[j] * gain;
    {
        double a = (double)y[j] * gain, b = (double)y[j + 1] * gain;
        return (b - a) * (x - jf) + a;
    }
}

/* NumPy's pairwise summation (numpy/_core/src/umath/loops_utils.h.src). */
static double pairwise_sum(const double *a, int n)
{
    if (n < 8) {
        double s = 0.0;
        for (int i = 0; i < n; i++)
            s += a[i];
        return s;
    }
    if (n <= 128) {
        double r[8], s;
        int i;
        for (i = 0; i < 8; i++)
            r[i] = a[i];
        for (i = 8; i < n - (n % 8); i += 8)
            for (int k = 0; k < 8; k++)
                r[k] += a[i + k];
        s = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        for (; i < n; i++)
            s += a[i];
        return s;
    }
    {
        int n2 = n / 2;
        n2 -= n2 % 8;
        return pairwise_sum(a, n2) + pairwise_sum(a + n2, n - n2);
    }
}

/* 3x3 solve with partial pivoting (LAPACK gesv's LU). 0 when singular. */
static int solve3(double m[3][3], double v[3], double out[3])
{
    for (int col = 0; col < 3; col++) {
        int pivot = col;
        for (int row = col + 1; row < 3; row++)
            if (fabs(m[row][col]) > fabs(m[pivot][col]))
                pivot = row;
        if (m[pivot][col] == 0.0 || !isfinite(m[pivot][col]))
            return 0;
        if (pivot != col) {
            for (int k = 0; k < 3; k++) {
                double t = m[col][k]; m[col][k] = m[pivot][k]; m[pivot][k] = t;
            }
            { double t = v[col]; v[col] = v[pivot]; v[pivot] = t; }
        }
        for (int row = col + 1; row < 3; row++) {
            double f = m[row][col] / m[col][col];
            for (int k = col; k < 3; k++)
                m[row][k] -= f * m[col][k];
            v[row] -= f * v[col];
        }
    }
    for (int row = 2; row >= 0; row--) {
        double s = v[row];
        for (int k = row + 1; k < 3; k++)
            s -= m[row][k] * out[k];
        out[row] = s / m[row][row];
    }
    return 1;
}

/*
 * tail: n matched-filter outputs, oldest first. start: the sync symbol's sample
 * position in tail (frame_refine.ring_position). Writes 192 symbols to out.
 * Returns 1, 0 when there is no usable start (Python: None), -1 when a least
 * squares system is singular (Python: numpy.linalg.LinAlgError).
 */
FR_EXPORT int fr_refine(const float *tail, int n, double start, double sps, double symbol_gain,
                        int inverted, float *out)
{
    double word[FR_SYNC], starts[FR_STARTS], dc[FR_STARTS], gain[FR_STARTS], fit[FR_STARTS];
    double ramp[FR_FRAME], buf[FR_FRAME];
    double values[FR_TOP][FR_FRAME], level[FR_TOP][FR_FRAME], scale[FR_TOP], residual[FR_TOP];
    signed char decided[FR_TOP][FR_FRAME];
    int ok[FR_STARTS], best[FR_TOP];
    int count = 0, nok = 0, ntop, pick;

    if (n < FR_FRAME * sps)
        return 0;
    for (int i = 0; i < FR_SYNC; i++)
        word[i] = inverted ? -SYNC_WORD[i] : SYNC_WORD[i];
    for (int k = -FR_WINDOW_SYMBOLS * FR_PHASES; k <= FR_WINDOW_SYMBOLS * FR_PHASES; k++) {
        double s = start + (double)k * (sps / FR_PHASES);
        if (s >= 0 && s + (FR_FRAME - 1) * sps <= n - 1)
            starts[count++] = s;
    }
    if (!count)
        return 0;

    /* 1. sync-word fit of every start */
    for (int c = 0; c < count; c++) {
        double sync[FR_SYNC], centred[FR_SYNC], err[FR_SYNC], dot = 0.0;
        for (int i = 0; i < FR_SYNC; i++)
            sync[i] = interp_grid(tail, n, symbol_gain, starts[c] + (double)i * sps);
        dc[c] = pairwise_sum(sync, FR_SYNC) / FR_SYNC;
        for (int i = 0; i < FR_SYNC; i++) {
            centred[i] = sync[i] - dc[c];
            dot += centred[i] * word[i];
        }
        gain[c] = dot / SYNC_ENERGY;
        for (int i = 0; i < FR_SYNC; i++) {
            double e = centred[i] - gain[c] * word[i];
            err[i] = e * e;
        }
        fit[c] = pairwise_sum(err, FR_SYNC) / (gain[c] * gain[c]);
        if (gain[c] >= FR_GAIN_MIN && gain[c] <= FR_GAIN_MAX && isfinite(fit[c]))
            ok[nok++] = c;
    }
    if (!nok)
        return 0;
    /* the TOP smallest fits, ascending (ties: lower start first) */
    ntop = nok < FR_TOP ? nok : FR_TOP;
    for (int t = 0; t < ntop; t++) {
        int sel = -1;
        for (int i = 0; i < nok; i++) {
            int c = ok[i], taken = 0;
            for (int u = 0; u < t; u++)
                if (best[u] == c) { taken = 1; break; }
            if (!taken && (sel < 0 || fit[c] < fit[sel]))
                sel = c;
        }
        best[t] = sel;
    }

    /* 2. whole frames: level with a linear drift and gain by least squares */
    for (int i = 0; i < FR_FRAME; i++)
        ramp[i] = ((double)i - (FR_FRAME - 1) / 2.0) / FR_FRAME;
    for (int t = 0; t < ntop; t++) {
        int c = best[t];
        for (int i = 0; i < FR_FRAME; i++) {
            values[t][i] = interp_grid(tail, n, symbol_gain, starts[c] + (double)i * sps);
            level[t][i] = dc[c];
        }
        scale[t] = gain[c];
    }
    for (int it = 0; it < FR_DD_ITERATIONS; it++) {
        for (int t = 0; t < ntop; t++) {
            double m[3][3] = {{0}}, v[3] = {0}, coef[3];
            for (int i = 0; i < FR_FRAME; i++) {
                double d;
                if (i < FR_SYNC) {
                    d = word[i];
                } else {
                    double x = (values[t][i] - level[t][i]) / scale[t];
                    int k = 0;
                    double bestd = fabs(x - LEVELS[0]);
                    for (int l = 1; l < 4; l++)
                        if (fabs(x - LEVELS[l]) < bestd) { bestd = fabs(x - LEVELS[l]); k = l; }
                    d = LEVELS[k];
                }
                decided[t][i] = (signed char)d;
                {
                    double row[3] = {1.0, ramp[i], d};
                    for (int a = 0; a < 3; a++) {
                        for (int b = 0; b < 3; b++)
                            m[a][b] += row[a] * row[b];
                        v[a] += row[a] * values[t][i];
                    }
                }
            }
            if (!solve3(m, v, coef))
                return -1;
            for (int i = 0; i < FR_FRAME; i++)
                level[t][i] = coef[0] + coef[1] * ramp[i];
            scale[t] = coef[2];
        }
    }
    pick = -1;
    for (int t = 0; t < ntop; t++) {
        if (!(scale[t] >= FR_GAIN_MIN && scale[t] <= FR_GAIN_MAX)) {
            residual[t] = INFINITY;
            continue;
        }
        for (int i = 0; i < FR_FRAME; i++) {
            double e = values[t][i] - level[t][i] - scale[t] * (double)decided[t][i];
            buf[i] = e * e;
        }
        residual[t] = pairwise_sum(buf, FR_FRAME) / FR_FRAME / (scale[t] * scale[t]);
        if (pick < 0 || residual[t] < residual[pick])
            pick = t;
    }
    if (pick < 0)
        return 0;

    /* 3. the best fitting one */
    for (int i = 0; i < FR_FRAME; i++)
        out[i] = (float)((values[pick][i] - level[pick][i]) / scale[pick]);
    return 1;
}
