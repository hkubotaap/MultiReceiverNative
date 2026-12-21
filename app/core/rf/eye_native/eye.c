/* SPDX-License-Identifier: GPL-3.0-or-later
 * Eye-density calculation, ported from core/rf/eye_pattern.py.
 * Monitoring only: this code never owns or modifies receiver DSP samples.
 * No global workspace, so independent channels/threads may call it concurrently.
 */
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define API __declspec(dllexport)
#else
#define API __attribute__((visibility("default")))
#endif

#define COLS 96
#define ROWS 64
#define PIXELS (COLS * ROWS)
#define PHASES 32
#define POINTS 144
#define RANGE 4.5
#define MIN_GROUP 8

typedef struct {
    double opening, spread, offset_hz;
    int symbols;
} eye_result;

API int eye_abi_version(void) { return 1; }
API int eye_result_size(void) { return (int)sizeof(eye_result); }
API const char *eye_profile(void)
{
    return "eye-v1:96:64:32:144:2:4.5:0.8:315:2:8";
}

static double clip(double x, double low, double high)
{
    return x < low ? low : x > high ? high : x;
}

static int compare_double(const void *a, const void *b)
{
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

/* Small fixed-lane pairwise reduction keeps centring close to the array
 * reference even when a perfect trace falls exactly on a pixel boundary. */
static double sum_values(const double *x, int n)
{
    if (n > 128) {
        int half = (n / 2) & ~7;
        return sum_values(x, half) + sum_values(x + half, n - half);
    }
    if (n < 8) {
        double value = -0.0;
        for (int i = 0; i < n; ++i) value += x[i];
        return value;
    }
    double lanes[8];
    for (int k = 0; k < 8; ++k) lanes[k] = x[k];
    int i = 8;
    for (; i + 7 < n; i += 8)
        for (int k = 0; k < 8; ++k) lanes[k] += x[i + k];
    double value = ((lanes[0] + lanes[1]) + (lanes[2] + lanes[3]))
                 + ((lanes[4] + lanes[5]) + (lanes[6] + lanes[7]));
    for (; i < n; ++i) value += x[i];
    return value;
}

/* Positive-argument floor division, avoiding quotients rounded up to an integer. */
static int floor_div(double a, double b)
{
    double r = fmod(a, b), d = (a - r) / b, f = floor(d);
    return (int)(f + ((d - f) > 0.5));
}

static double interp(const double *x, int n, double pos)
{
    if (pos <= 0.0) return x[0];
    if (pos >= n - 1) return x[n - 1];
    int j = (int)pos;
    return x[j] + (x[j + 1] - x[j]) * (pos - j);
}

static int group(double x, double u)
{
    return x < -2.0 * u ? 0 : x < 0.0 ? 1 : x < 2.0 * u ? 2 : 3;
}

/* Linear percentile of already sorted finite values, including singleton groups. */
static double percentile(const double *x, int n, double fraction)
{
    double at = (n - 1) * fraction;
    int lo = (int)floor(at), hi = lo + 1 < n ? lo + 1 : lo;
    double f = at - lo, d = x[hi] - x[lo];
    return f < 0.5 ? x[lo] + d * f : x[hi] - d * (1.0 - f);
}

/* Returns 1 for an eye, 0 for silence/short/non-finite input, negative on error.
 * n is bounded to keep scratch sizes and interpolation work predictable.
 */
API int eye_render(const double *x, int n, double sps, uint8_t *image,
                   int capacity, eye_result *result)
{
    if (!x || !image || !result || n < 0 || n > 10000000 || capacity < PIXELS
        || !isfinite(sps) || sps <= 0.0) return -1;
    memset(image, 0, PIXELS);
    memset(result, 0, sizeof(*result));
    if (n < 64.0 * sps) return 0;
    for (int i = 0; i < n; ++i) if (!isfinite(x[i])) return 0;
    double step = sps / POINTS;
    double traces = ceil((n - 1) / step);
    if (!isfinite(traces) || traces > 10000000.0 || n / sps > 1000000.0) return -1;
    int phase_count = floor_div(n - 1 - sps, sps);
    if (phase_count <= 0) return 0;
    double *powers = (double *)malloc((size_t)phase_count * sizeof(double));
    if (!powers) return -2;
    double phase = 0.0, best_power = -1.0;
    for (int p = 0; p < PHASES; ++p) {
        double offset = p * (sps / PHASES);
        for (int i = 0; i < phase_count; ++i) {
            double value = interp(x, n, offset + i * sps);
            powers[i] = value * value;
        }
        double power = sum_values(powers, phase_count) / phase_count;
        if (power > best_power) { phase = offset; best_power = power; }
    }
    free(powers);
    int count = floor_div(n - 1 - phase, sps);
    if (count <= 0) return 0;
    double *symbols = (double *)malloc((size_t)count * sizeof(double));
    double *ordered = (double *)malloc((size_t)count * sizeof(double));
    if (!symbols || !ordered) { free(symbols); free(ordered); return -2; }
    double centre = 0.0, u = 0.0;
    for (int i = 0; i < count; ++i) {
        symbols[i] = interp(x, n, phase + i * sps);
    }
    centre = sum_values(symbols, count) / count;
    for (int i = 0; i < count; ++i) ordered[i] = fabs(symbols[i] - centre);
    u = (sum_values(ordered, count) / count) / 2.0;
    if (!isfinite(u) || u <= 0.0) { free(symbols); free(ordered); return 0; }
    int lengths[4];
    double sums[4];
    for (int iteration = 0; iteration < 3; ++iteration) {
        memset(lengths, 0, sizeof(lengths));
        memset(sums, 0, sizeof(sums));
        for (int i = 0; i < count; ++i) {
            double value = symbols[i] - centre;
            int g = group(value, u);
            ++lengths[g];
        }
        if (!lengths[0] || !lengths[1] || !lengths[2] || !lengths[3]) break;
        int starts[4] = {0}, used[4] = {0};
        for (int g = 1; g < 4; ++g) starts[g] = starts[g - 1] + lengths[g - 1];
        for (int i = 0; i < count; ++i) {
            double value = symbols[i] - centre;
            int g = group(value, u);
            ordered[starts[g] + used[g]++] = value;
        }
        double correction = 0.0;
        for (int g = 0; g < 4; ++g)
            correction += sum_values(ordered + starts[g], lengths[g]) / lengths[g];
        centre += correction / 4.0;
    }
    memset(lengths, 0, sizeof(lengths));
    for (int i = 0; i < count; ++i) {
        double value = symbols[i] - centre;
        int g = group(value, u);
        ++lengths[g];
        double error = value - (g * 2 - 3) * u;
        ordered[i] = error * error;
    }
    double squared = sum_values(ordered, count);
    double spread = fmin(1.0, sqrt(squared / count) / (2.0 * u));
    double opening = 0.0;
    if (lengths[0] >= MIN_GROUP && lengths[1] >= MIN_GROUP
        && lengths[2] >= MIN_GROUP && lengths[3] >= MIN_GROUP) {
        int starts[4], used[4] = {0};
        starts[0] = 0;
        for (int g = 1; g < 4; ++g) starts[g] = starts[g - 1] + lengths[g - 1];
        memset(sums, 0, sizeof(sums));
        for (int i = 0; i < count; ++i) {
            double value = symbols[i] - centre;
            int g = group(value, u);
            ordered[starts[g] + used[g]++] = value;
        }
        for (int g = 0; g < 4; ++g) {
            sums[g] = sum_values(ordered + starts[g], lengths[g]);
            qsort(ordered + starts[g], (size_t)lengths[g], sizeof(double), compare_double);
        }
        opening = 1.0;
        for (int g = 0; g < 3; ++g) {
            double top = percentile(ordered + starts[g], lengths[g], 0.98);
            double bottom = percentile(ordered + starts[g + 1], lengths[g + 1], 0.02);
            double spacing = sums[g + 1] / lengths[g + 1] - sums[g] / lengths[g];
            double ratio = spacing > 0.0 ? (bottom - top) / spacing : 0.0;
            opening = fmin(opening, ratio);
        }
        opening = clip(opening, 0.0, 1.0);
    }
    uint32_t histogram[PIXELS] = {0};
    uint32_t frequency[4096] = {0};
    uint8_t brightness[4096];
    double lit[PIXELS];
    int lit_count = 0, small_counts = 1;
    for (int i = 0; i < (int)traces; ++i) {
        double pos = i * step;
        double value = (interp(x, n, pos) - centre) / u;
        double ui = (pos - phase) / sps;
        double shifted = ui + 0.5;
        /* ui is bounded by the input/work limits above. Integer truncation
         * computes the same remainder without calling fmod for every point. */
        double folded = shifted - (int)(shifted / 2.0) * 2.0;
        if (folded < 0.0) folded += 2.0;
        int column = (int)(folded * (COLS / 2.0));
        double row_f = (RANGE - value) * (ROWS / (2.0 * RANGE));
        if (row_f >= 0.0 && row_f < ROWS && column >= 0 && column < COLS)
            ++histogram[(int)row_f * COLS + column];
    }
    for (int i = 0; i < PIXELS; ++i) {
        if (!histogram[i]) continue;
        lit[lit_count++] = histogram[i];
        if (histogram[i] < 4096) ++frequency[histogram[i]];
        else small_counts = 0;
    }
    if (lit_count) {
        double scale;
        if (small_counts) {
            /* Integer density bins allow an exact order statistic in linear
             * time, including the reference's linear percentile interpolation. */
            double rank = (lit_count - 1) * 0.995;
            int low_rank = (int)rank, high_rank = low_rank + 1 < lit_count ? low_rank + 1 : low_rank;
            int total = 0, low = 0, high = 0;
            for (int i = 1; i < 4096; ++i) {
                total += (int)frequency[i];
                if (!low && total > low_rank) low = i;
                if (total > high_rank) { high = i; break; }
            }
            double fraction = rank - low_rank, delta = high - low;
            scale = fraction < 0.5 ? low + delta * fraction : high - delta * (1.0 - fraction);
        } else {
            qsort(lit, (size_t)lit_count, sizeof(double), compare_double);
            scale = percentile(lit, lit_count, 0.995);
        }
        int limit = scale < 4096.0 ? (int)ceil(scale) : 0;
        for (int i = 1; i < limit; ++i) {
            double value = 255.0 * pow(i / scale, 0.8);
            int lower = (int)value;
            double fraction = value - lower;
            brightness[i] = (uint8_t)(lower + (fraction > 0.5 || (fraction == 0.5 && (lower & 1))));
        }
        for (int i = 0; i < PIXELS; ++i) {
            if (!histogram[i]) continue;
            if (histogram[i] >= scale) { image[i] = 255; continue; }
            if (limit) { image[i] = brightness[histogram[i]]; continue; }
            double value = 255.0 * pow(histogram[i] / scale, 0.8);
            int lower = (int)value;
            double fraction = value - lower;
            image[i] = (uint8_t)(lower + (fraction > 0.5 || (fraction == 0.5 && (lower & 1))));
        }
    }
    result->opening = opening;
    result->spread = spread;
    result->offset_hz = centre / u * 315.0;
    result->symbols = count;
    free(symbols); free(ordered);
    return 1;
}
