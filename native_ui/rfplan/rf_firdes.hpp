/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The receiver's filter designs in C++: core/rf/native_firdes.py (GNU Radio's firdes low-pass designs and the rational resampler's default taps) and
// app/firdes.py make_rx_taps (the matched filter). float32 results as numpy gives them. Tests: tests/test_rfplan_firdes.py.
#pragma once
#include <vector>

namespace t98 {
namespace rfplan {

enum class Window { Hamming = 0, Hann = 1, Blackman = 2, Rectangular = 3, Kaiser = 4, BlackmanHarris = 5 };

std::vector<float> window(Window kind, int ntaps, double beta = 6.76);               // gr::fft::window::build as float32
std::vector<float> low_pass(double gain, double sampling_freq, double cutoff_freq, double transition_width, Window kind = Window::Hamming, double beta = 6.76);
std::vector<float> low_pass_2(double gain, double sampling_freq, double cutoff_freq, double transition_width, double attenuation_db, Window kind = Window::Hamming, double beta = 6.76);
std::vector<float> pad_to_multiple(const std::vector<float>& taps, int interpolation);
std::vector<float> design_resampler_filter(int interpolation, int decimation, double fractional_bw);
std::vector<float> make_rx_taps(double fs, double sym_rate, double alpha, int ntaps);   // firdes.py _design_taps(which="rx"): FFT design, Kaiser(8), unit DC gain
std::vector<double> kaiser(int n, double beta);                                          // numpy.kaiser

}  // namespace rfplan
}  // namespace t98
