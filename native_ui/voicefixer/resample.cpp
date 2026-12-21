/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "resample.hpp"

#include <algorithm>
#include <cmath>

namespace t98 {
namespace voicefixer {

std::vector<float> resample(const std::vector<float>& in, double in_rate, double out_rate, int half_width) {
    if (in.empty()) return {};
    const double step = in_rate / out_rate;                    // input samples per output sample
    const double cut = std::min(1.0, out_rate / in_rate);      // the cutoff as a fraction of the input Nyquist
    const std::size_t n = static_cast<std::size_t>(std::llround(static_cast<double>(in.size()) / step));
    const double pi = 3.14159265358979323846;
    const double width = half_width / cut;                     // the window widens when the cutoff is lower: the same number of lobes
    const int reach = static_cast<int>(std::ceil(width));
    // the kernel (cut * windowed sinc) sampled finely, with linear interpolation between the samples
    constexpr int kSub = 512;
    std::vector<float> table(static_cast<std::size_t>(reach) * kSub + 2, 0.f);
    for (std::size_t i = 0; i < table.size(); ++i) {
        const double x = static_cast<double>(i) / kSub, u = x * cut;
        const double sinc = std::fabs(u) < 1e-12 ? 1.0 : std::sin(pi * u) / (pi * u);
        table[i] = static_cast<float>(x < width ? cut * sinc * (0.5 + 0.5 * std::cos(pi * x / width)) : 0.0);   // symmetric: only x >= 0 is stored
    }
    const auto kernel = [&](double x) {
        const double position = std::fabs(x) * kSub;
        const std::size_t i = static_cast<std::size_t>(position);
        if (i + 1 >= table.size()) return 0.0;
        const double fraction = position - static_cast<double>(i);
        return table[i] * (1.0 - fraction) + table[i + 1] * fraction;
    };
    std::vector<float> out(n);
    const long long size = static_cast<long long>(in.size());
    for (std::size_t k = 0; k < n; ++k) {
        const double t = static_cast<double>(k) * step;
        const long long center = static_cast<long long>(std::floor(t));
        double sum = 0, weight = 0;
        for (long long j = center - reach + 1; j <= center + reach; ++j) {
            const double h = kernel(t - static_cast<double>(j));
            weight += h;
            if (j >= 0 && j < size) sum += h * in[static_cast<std::size_t>(j)];
        }
        out[k] = static_cast<float>(weight != 0 ? sum / weight : 0.0);   // unit gain at DC, also near the ends
    }
    return out;
}

}  // namespace voicefixer
}  // namespace t98
