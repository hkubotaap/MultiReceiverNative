/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Wideband input level for the software gain control (the RF backend's _InputLevelMeter).
 *
 * Every stride-th complex sample of a chunk, starting at its first one (samples[::stride] of the
 * chunk, as the Python meter took it): the sum of |x|^2 in double, the number of samples with
 * |re| or |im| at or above clip (compared in float32, as NumPy compares a float32 array with a
 * Python float) and the number measured.
 *
 * |x|^2 is re*re + im*im in double, not NumPy's float32 hypot squared (CPU-dependent SIMD
 * rounding); the two differ by float32 rounding only, far below what the dB decisions resolve.
 */
#include <math.h>
#include <stdint.h>

#ifdef _WIN32
#define LM_EXPORT __declspec(dllexport)
#else
#define LM_EXPORT __attribute__((visibility("default")))
#endif

/* iq: n complex64 samples (re, im pairs). out_power += the sum; out_counts[0] += clipped,
 * out_counts[1] += measured. Returns the number measured. */
LM_EXPORT int lm_measure(const float *iq, int n, int stride, float clip, double *out_power, int64_t *out_counts)
{
    double power = 0.0;
    int64_t clipped = 0, measured = 0;
    if (stride < 1) {
        stride = 1;
    }
    for (int64_t i = 0; i < n; i += stride) {
        float re = iq[2 * i], im = iq[2 * i + 1];
        power += (double)re * (double)re + (double)im * (double)im;
        clipped += (fabsf(re) >= clip) | (fabsf(im) >= clip);
        measured++;
    }
    *out_power += power;
    out_counts[0] += clipped;
    out_counts[1] += measured;
    return (int)measured;
}
