/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "rf_firdes.hpp"

#include <algorithm>
#include <cmath>
#include <complex>
#include <stdexcept>
#include <string>

namespace t98 {
namespace rfplan {

namespace {

constexpr double kPi = 3.14159265358979323846;

// the zeroth-order modified Bessel function (numpy.i0): the power series, to full double precision
double bessel_i0(double x) {
    const double q = x * x / 4.0;
    double term = 1.0, sum = 1.0;
    for (int k = 1; k < 500; ++k) {
        term *= q / (static_cast<double>(k) * static_cast<double>(k));
        sum += term;
        if (term < sum * 1e-18) break;
    }
    return sum;
}

// radix-2 in-place complex FFT (forward or inverse without the 1/n)
void fft(std::vector<std::complex<double>>& a, bool inverse) {
    const std::size_t n = a.size();
    for (std::size_t i = 1, j = 0; i < n; ++i) {
        std::size_t bit = n >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) std::swap(a[i], a[j]);
    }
    for (std::size_t length = 2; length <= n; length <<= 1) {
        const double angle = 2 * kPi / static_cast<double>(length) * (inverse ? 1 : -1);
        const std::complex<double> step(std::cos(angle), std::sin(angle));
        for (std::size_t start = 0; start < n; start += length) {
            std::complex<double> w(1, 0);
            for (std::size_t k = 0; k < length / 2; ++k) {
                const auto u = a[start + k], v = a[start + k + length / 2] * w;
                a[start + k] = u + v;
                a[start + k + length / 2] = u - v;
                w *= step;
            }
        }
    }
}

double max_attenuation(Window kind, double beta) {
    if (kind == Window::Kaiser) return beta / 0.1102 + 8.7;
    if (kind == Window::Hamming) return 53.0;
    if (kind == Window::Blackman) return 74.0;
    throw std::runtime_error("firdes low_pass with this window type is not reproduced here");
}

std::vector<float> sinc_taps(double gain, double sampling_freq, double cutoff_freq, int ntaps, const std::vector<float>& w) {
    const int m = (ntaps - 1) / 2;
    const double w0t = 2 * kPi * cutoff_freq / sampling_freq;
    std::vector<double> taps(static_cast<std::size_t>(ntaps));
    for (int i = 0; i < ntaps; ++i) {
        const int n = i - m;
        const double ideal = n == 0 ? w0t / kPi : std::sin(n * w0t) / (n * kPi);
        taps[static_cast<std::size_t>(i)] = ideal * static_cast<double>(w[static_cast<std::size_t>(i)]);
    }
    double fmax = taps[static_cast<std::size_t>(m)];
    for (int i = m + 1; i < ntaps; ++i) fmax += 2.0 * taps[static_cast<std::size_t>(i)];   // the gain at zero frequency (numpy sums pairwise: the last bits may differ)
    std::vector<float> out(taps.size());
    for (std::size_t i = 0; i < taps.size(); ++i) out[i] = static_cast<float>(taps[i] * (gain / fmax));
    return out;
}

}  // namespace

std::vector<double> kaiser(int n, double beta) {
    std::vector<double> w(static_cast<std::size_t>(std::max(n, 0)), 1.0);
    if (n <= 1) return w;
    const double alpha = (n - 1) / 2.0, denominator = bessel_i0(beta);
    for (int i = 0; i < n; ++i) {
        const double r = (i - alpha) / alpha;
        w[static_cast<std::size_t>(i)] = bessel_i0(beta * std::sqrt(std::max(0.0, 1.0 - r * r))) / denominator;
    }
    return w;
}

std::vector<float> window(Window kind, int ntaps, double beta) {
    std::vector<float> out(static_cast<std::size_t>(ntaps));
    const int m = ntaps - 1;
    if (m == 0) { out[0] = 1.f; return out; }
    const std::vector<double> kw = kind == Window::Kaiser ? kaiser(ntaps, beta) : std::vector<double>();
    for (int i = 0; i < ntaps; ++i) {
        const double c1 = std::cos(2 * kPi * i / m), c2 = std::cos(4 * kPi * i / m), c3 = std::cos(6 * kPi * i / m);
        double w = 1.0;
        switch (kind) {
            case Window::Hamming: w = 0.54 - 0.46 * c1; break;
            case Window::Hann: w = 0.5 - 0.5 * c1; break;
            case Window::Blackman: w = 0.42 - 0.5 * c1 + 0.08 * c2; break;
            case Window::BlackmanHarris: w = 0.35875 - 0.48829 * c1 + 0.14128 * c2 - 0.01168 * c3; break;
            case Window::Kaiser: w = kw[static_cast<std::size_t>(i)]; break;
            case Window::Rectangular: w = 1.0; break;
        }
        out[static_cast<std::size_t>(i)] = static_cast<float>(w);
    }
    return out;
}

std::vector<float> low_pass(double gain, double sampling_freq, double cutoff_freq, double transition_width, Window kind, double beta) {
    const double delta_f = transition_width / sampling_freq;
    int ntaps = static_cast<int>(max_attenuation(kind, beta) / (22.0 * delta_f) + 1);
    if (ntaps % 2 == 0) ++ntaps;
    return sinc_taps(gain, sampling_freq, cutoff_freq, ntaps, window(kind, ntaps, beta));
}

std::vector<float> low_pass_2(double gain, double sampling_freq, double cutoff_freq, double transition_width, double attenuation_db, Window kind, double beta) {
    int ntaps = static_cast<int>(attenuation_db * sampling_freq / (22.0 * transition_width));
    if (ntaps % 2 == 0) ++ntaps;
    return sinc_taps(gain, sampling_freq, cutoff_freq, ntaps, window(kind, ntaps, beta));
}

std::vector<float> pad_to_multiple(const std::vector<float>& taps, int interpolation) {
    std::vector<float> out = taps;
    const int extra = static_cast<int>((interpolation - static_cast<int>(taps.size()) % interpolation) % interpolation);
    out.insert(out.end(), static_cast<std::size_t>(extra), 0.f);
    return out;
}

std::vector<float> design_resampler_filter(int interpolation, int decimation, double fractional_bw) {
    if (fractional_bw >= 0.5 || fractional_bw <= 0) fractional_bw = 0.4;
    const double halfband = 0.5, rate = static_cast<double>(interpolation) / static_cast<double>(decimation);
    double trans_width, mid;
    if (rate >= 1.0) { trans_width = halfband - fractional_bw; mid = halfband - trans_width / 2.0; }
    else { trans_width = rate * (halfband - fractional_bw); mid = rate * halfband - trans_width / 2.0; }
    return pad_to_multiple(low_pass(interpolation, interpolation, mid, trans_width, Window::Kaiser, 7.0), interpolation);
}

std::vector<float> make_rx_taps(double fs, double sym_rate, double alpha, int ntaps) {
    const double T = 1.0 / sym_rate;
    int p = static_cast<int>(std::ceil(std::log2(static_cast<double>(std::max(2048, 8 * ntaps)))));
    const std::size_t n = static_cast<std::size_t>(1) << p;
    std::vector<std::complex<double>> spectrum(n);
    for (std::size_t i = 0; i < n; ++i) {
        const double f = (static_cast<double>(i) - static_cast<double>(n) / 2) * fs / static_cast<double>(n);   // fftshift(fftfreq)
        const double af = std::fabs(f), f0 = (1.0 - alpha) / (2.0 * T), f1 = (1.0 + alpha) / (2.0 * T);
        double h = 0;
        if (af < f0) h = 1.0;
        else if (af <= f1) h = std::cos((T / (4.0 * alpha)) * (2.0 * kPi * af - kPi * (1.0 - alpha) / T));
        const double x = f * T;
        const double sinc = x == 0 ? 1.0 : std::sin(kPi * x) / (kPi * x);   // np.sinc
        const double d = 1.0 / std::max(std::fabs(sinc), 1e-8);
        spectrum[i] = h * d;
    }
    std::rotate(spectrum.begin(), spectrum.begin() + static_cast<std::ptrdiff_t>(n / 2), spectrum.end());   // ifftshift (an even length)
    fft(spectrum, true);
    std::vector<double> centered(n);
    for (std::size_t i = 0; i < n; ++i) centered[(i + n / 2) % n] = spectrum[i].real() / static_cast<double>(n);   // fftshift of the real part (ifft divides by n)
    const std::size_t mid = n / 2, half = static_cast<std::size_t>(ntaps) / 2;
    std::vector<double> taps;
    const std::size_t from = mid - half, to = ntaps % 2 == 1 ? mid + half + 1 : mid + half;
    for (std::size_t i = from; i < to; ++i) taps.push_back(centered[i]);
    const std::vector<double> w = kaiser(static_cast<int>(taps.size()), 8.0);
    double g = 0;
    for (std::size_t i = 0; i < taps.size(); ++i) { taps[i] *= w[i]; g += taps[i]; }
    std::vector<float> out(taps.size());
    for (std::size_t i = 0; i < taps.size(); ++i) out[i] = static_cast<float>(g != 0 ? taps[i] / g : taps[i]);
    return out;
}

}  // namespace rfplan
}  // namespace t98
