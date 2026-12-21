/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Sync-word scan of the RF correlator (core/rf/sync_word_correlator.py), SSE mode.
 *
 * The same values as the NumPy code it replaces, bit for bit:
 *   - a window's metric is min(sum((w - s)^2), sum((w + s)^2)) in float32, each sum in NumPy's
 *     pairwise order (8 accumulators; np.sum of a float32 row);
 *   - np.minimum propagates NaN; the all-channel pass takes np.nanmin of the metrics, the
 *     per-channel pass np.min (NaN if any is NaN);
 *   - thresholds are compared in float32 (a Python float or a float32 array against a float32
 *     array under NumPy 2's promotion rules), the gain multiply is float32.
 * No contraction to FMA: a fused multiply-add would round differently from NumPy.
 */
#include <immintrin.h>
#include <math.h>
#include <stdint.h>
#include <stdlib.h>

#pragma fp_contract(off)

#ifdef _WIN32
#define SS_EXPORT __declspec(dllexport)
#else
#define SS_EXPORT __attribute__((visibility("default")))
#endif

#define SS_MAX_WORD 64

/* NumPy's FLOAT_pairwise_sum (numpy/_core/src/umath/loops_utils.h.src). */
static float pairwise_sum(const float *a, int n)
{
    if (n < 8) {
        float res = 0.0f;
        for (int i = 0; i < n; i++) {
            res += a[i];
        }
        return res;
    }
    if (n <= 128) {
        float r[8];
        int i;
        for (int j = 0; j < 8; j++) {
            r[j] = a[j];
        }
        for (i = 8; i < n - (n % 8); i += 8) {
            for (int j = 0; j < 8; j++) {
                r[j] += a[i + j];
            }
        }
        float res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        for (; i < n; i++) {
            res += a[i];
        }
        return res;
    }
    int n2 = n / 2;
    n2 -= n2 % 8;
    return pairwise_sum(a, n2) + pairwise_sum(a + n2, n - n2);
}

/* np.sum(x, axis=-1) of one float32 row: the identity 0 plus the pairwise sum. */
static float row_sum(const float *a, int n)
{
    float zero = 0.0f;
    return zero + pairwise_sum(a, n);
}

static float minimum(float a, float b)       /* np.minimum: NaN wins */
{
    if (a != a) {
        return a;
    }
    if (b != b) {
        return b;
    }
    return b < a ? b : a;
}

static float window_metric(const float *w, const float *word, int length)
{
    float minus[SS_MAX_WORD], plus[SS_MAX_WORD];
    for (int j = 0; j < length; j++) {
        float d = w[j] - word[j];
        float e = w[j] + word[j];
        minus[j] = d * d;
        plus[j] = e * e;
    }
    return minimum(row_sum(minus, length), row_sum(plus, length));
}

/* Metrics of windows 0..count-1 over joined (window k = joined[k .. k + length - 1]).
 * For 8 <= length <= 15 NumPy's pairwise sum is r[0..7] = a[0..7], ((r0+r1)+(r2+r3))+((r4+r5)+(r6+r7)),
 * then a[8..] added one by one: eight windows at a time in AVX2 lanes, the same float32 operations
 * in the same order as the scalar code (lane arithmetic is exact IEEE float32). */
static void window_metrics(const float *joined, int count, const float *word, int length, float *out)
{
    int k = 0;
    if (length >= 8 && length <= 15) {
        __m256 s[SS_MAX_WORD];
        for (int j = 0; j < length; j++) {
            s[j] = _mm256_set1_ps(word[j]);
        }
        const __m256 zero = _mm256_setzero_ps();
        for (; k + 8 <= count; k += 8) {
            __m256 dm[15], dp[15];
            for (int j = 0; j < length; j++) {
                __m256 x = _mm256_loadu_ps(joined + k + j);
                __m256 d = _mm256_sub_ps(x, s[j]);
                __m256 e = _mm256_add_ps(x, s[j]);
                dm[j] = _mm256_mul_ps(d, d);
                dp[j] = _mm256_mul_ps(e, e);
            }
            __m256 rm = _mm256_add_ps(_mm256_add_ps(_mm256_add_ps(dm[0], dm[1]), _mm256_add_ps(dm[2], dm[3])),
                                      _mm256_add_ps(_mm256_add_ps(dm[4], dm[5]), _mm256_add_ps(dm[6], dm[7])));
            __m256 rp = _mm256_add_ps(_mm256_add_ps(_mm256_add_ps(dp[0], dp[1]), _mm256_add_ps(dp[2], dp[3])),
                                      _mm256_add_ps(_mm256_add_ps(dp[4], dp[5]), _mm256_add_ps(dp[6], dp[7])));
            for (int j = 8; j < length; j++) {
                rm = _mm256_add_ps(rm, dm[j]);
                rp = _mm256_add_ps(rp, dp[j]);
            }
            float sm[8], sp[8];
            _mm256_storeu_ps(sm, _mm256_add_ps(zero, rm));
            _mm256_storeu_ps(sp, _mm256_add_ps(zero, rp));
            for (int lane = 0; lane < 8; lane++) {
                out[k + lane] = minimum(sm[lane], sp[lane]);
            }
        }
    }
    for (; k < count; k++) {
        out[k] = window_metric(joined + k, word, length);
    }
}

#define SS_STACK 4096

/* The all-channel pass (_scan_all_channels) over the channels that are scanning.
 *
 * Row r is channel channels[r] with counts[r] > 0 new symbols at data[r]. Its windows run over
 * shift[channel][1:] followed by the symbols (times gain when use_gain). matched[r] = 1 when a
 * window's metric <= thresholds[r]; best[r] = the smallest metric that is not NaN (NaN if none);
 * last[r] = the last window's metric. A row without a match gets its last window as its shift
 * register; a matched row is left untouched (the per-channel scan takes it).
 * Returns 0, -1 for a sync word longer than SS_MAX_WORD, -2 when out of memory.
 */
SS_EXPORT int ss_scan_rows(int rows, int length, const float *word, float gain, int use_gain,
                           float *shift, const int *channels, const float *const *data, const int *counts,
                           const float *thresholds, unsigned char *matched, float *best, float *last)
{
    if (length < 1 || length > SS_MAX_WORD) {
        return -1;
    }
    float stack_joined[SS_STACK + SS_MAX_WORD], stack_metrics[SS_STACK];
    for (int r = 0; r < rows; r++) {
        float *reg = shift + (int64_t)channels[r] * length;
        const float *in = data[r];
        int n = counts[r];
        float *joined = stack_joined, *metrics = stack_metrics;
        if (n > SS_STACK) {
            joined = (float *)malloc(sizeof(float) * ((size_t)n + length));
            metrics = (float *)malloc(sizeof(float) * (size_t)n);
            if (joined == NULL || metrics == NULL) {
                free(joined);
                free(metrics);
                return -2;
            }
        }
        for (int j = 0; j < length - 1; j++) {
            joined[j] = reg[j + 1];
        }
        for (int k = 0; k < n; k++) {
            joined[length - 1 + k] = use_gain ? in[k] * gain : in[k];
        }
        window_metrics(joined, n, word, length, metrics);
        float threshold = thresholds[r];
        int hit = 0;
        float lowest = NAN;
        for (int k = 0; k < n; k++) {
            float metric = metrics[k];
            if (metric <= threshold) {
                hit = 1;
            }
            if (metric == metric && (lowest != lowest || metric < lowest)) {
                lowest = metric;
            }
        }
        matched[r] = (unsigned char)hit;
        best[r] = lowest;
        last[r] = n > 0 ? metrics[n - 1] : NAN;
        if (!hit && n > 0) {
            for (int j = 0; j < length; j++) {
                reg[j] = joined[n - 1 + j];
            }
        }
        if (joined != stack_joined) {
            free(joined);
            free(metrics);
        }
    }
    return 0;
}

#define SS_BLOCK 64

/* The per-channel scan's window step (_scan_channel): windows over reg[1:] + symbols[0:n]
 * (already scaled). Stops at the first window whose metric <= threshold. result[0] = that window
 * (or n - 1), result[1] = whether one matched; values[0] = np.min of the metrics up to result[0]
 * (NaN if any is NaN), values[1] = the metric of window result[0]; reg becomes window result[0].
 * Returns 0, or -1 (n < 1 or a sync word longer than SS_MAX_WORD).
 */
SS_EXPORT int ss_scan_channel(float *reg, int length, const float *word, const float *symbols, int n,
                              float threshold, int *result, float *values)
{
    if (n < 1 || length < 1 || length > SS_MAX_WORD) {
        return -1;
    }
    float joined[SS_BLOCK + SS_MAX_WORD], metrics[SS_BLOCK];
    float lowest = 0.0f, metric = 0.0f;
    int nan_seen = 0, found = 0, index = n - 1;
    /* joined holds the block's windows: the length - 1 values before it, then its symbols */
    for (int j = 0; j < length - 1; j++) {
        joined[j] = reg[j + 1];
    }
    for (int base = 0; base < n && !found; base += SS_BLOCK) {
        int count = n - base < SS_BLOCK ? n - base : SS_BLOCK;
        if (base > 0) {
            for (int j = 0; j < length - 1; j++) {
                joined[j] = joined[SS_BLOCK + j];
            }
        }
        for (int k = 0; k < count; k++) {
            joined[length - 1 + k] = symbols[base + k];
        }
        window_metrics(joined, count, word, length, metrics);
        for (int k = 0; k < count; k++) {
            metric = metrics[k];
            if (metric != metric) {
                nan_seen = 1;
            } else if (base + k == 0 || metric < lowest) {
                lowest = metric;
            }
            if (metric <= threshold) {
                found = 1;
                index = base + k;
                for (int j = 0; j < length; j++) {
                    reg[j] = joined[k + j];
                }
                break;
            }
        }
        if (!found && base + count == n) {
            for (int j = 0; j < length; j++) {
                reg[j] = joined[count - 1 + j];
            }
        }
    }
    result[0] = index;
    result[1] = found;
    values[0] = nan_seen ? NAN : lowest;
    values[1] = metric;
    return 0;
}
