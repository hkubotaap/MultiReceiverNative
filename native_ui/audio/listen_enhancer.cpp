/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "listen_enhancer.hpp"

#include <algorithm>
#include <cmath>

extern "C" {
#include "listening_dsp.h"
}

constexpr double kPi = 3.14159265358979323846;

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;

namespace {
struct Range { const char* name; int low, high, fallback; };
constexpr Range kChain[6] = {{"listen_gain_db", -12, 24, 0}, {"listen_noise_percent", 0, 100, 0}, {"listen_low_cut_hz", 0, 800, 0},
                             {"listen_high_cut_hz", 1500, 4000, 4000}, {"listen_clarity_db", 0, 12, 0}, {"listen_compression", 0, 100, 0}};

// clean_value: a stored number clamped into its range; anything unusable gives the default (round() is Python's, to the even)
int clean_value(const Range& range, const json* raw) {
    if (!raw || !raw->is_number() || raw->is_boolean()) return range.fallback;
    const double value = raw->get<double>();
    if (!std::isfinite(value)) return range.fallback;
    const double rounded = std::nearbyint(value);   // FE_TONEAREST: ties to even
    return static_cast<int>(std::min<double>(range.high, std::max<double>(range.low, rounded)));
}

enum class Kind { High, Low, Peak };
void design(Kind kind, double rate, double frequency, double q, double gain_db, double* b, double* a) {
    const double w0 = 2 * kPi * frequency / rate;
    const double cosine = std::cos(w0), alpha = std::sin(w0) / (2 * q);
    double bb[3], aa[3];
    if (kind == Kind::High) {
        bb[0] = (1 + cosine) / 2; bb[1] = -(1 + cosine); bb[2] = (1 + cosine) / 2;
        aa[0] = 1 + alpha; aa[1] = -2 * cosine; aa[2] = 1 - alpha;
    } else if (kind == Kind::Low) {
        bb[0] = (1 - cosine) / 2; bb[1] = 1 - cosine; bb[2] = (1 - cosine) / 2;
        aa[0] = 1 + alpha; aa[1] = -2 * cosine; aa[2] = 1 - alpha;
    } else {
        const double amp = std::pow(10.0, gain_db / 40);
        bb[0] = 1 + alpha * amp; bb[1] = -2 * cosine; bb[2] = 1 - alpha * amp;
        aa[0] = 1 + alpha / amp; aa[1] = -2 * cosine; aa[2] = 1 - alpha / amp;
    }
    for (int i = 0; i < 3; ++i) { b[i] = bb[i] / aa[0]; a[i] = aa[i] / aa[0]; }
}

// numpy.hanning(count)
std::vector<double> hanning(int count) {
    std::vector<double> out(static_cast<std::size_t>(count));
    if (count == 1) { out[0] = 1; return out; }
    for (int n = 0; n < count; ++n) out[static_cast<std::size_t>(n)] = 0.5 - 0.5 * std::cos(2.0 * kPi * n / (count - 1));
    return out;
}
}  // namespace

ListenEnhancer::ListenEnhancer(unsigned rate) : rate_(rate) {
    window_ = hanning(1024);
    const auto full = hanning(129 + 2);
    taper_.assign(full.begin() + 1, full.end() - 1);
    twiddles_.resize(1024);
    for (int i = 0; i < 512; ++i) {
        const double angle = 2 * kPi * i / 1024;   // np.arange(512) * 2pi / 1024: (2*pi*i)/1024
        twiddles_[static_cast<std::size_t>(i)] = std::cos(angle);
        twiddles_[static_cast<std::size_t>(512 + i)] = std::sin(angle);
    }
}

void ListenEnhancer::configure(const json& values) {
    std::array<int, 6> next{};
    for (int i = 0; i < 6; ++i) {
        const json* raw = nullptr;
        if (values.is_object()) if (const auto it = values.find(kChain[i].name); it != values.end()) raw = &*it;
        next[static_cast<std::size_t>(i)] = clean_value(kChain[i], raw);
    }
    if (settings_ && *settings_ == next) return;
    settings_ = next;
    const double gain_db = next[0];
    const int noise = next[1], low = next[2], high = next[3], clarity = next[4], compression = next[5];
    gain_ = std::pow(10.0, gain_db / 20);
    noise_.reset();
    if (noise) {
        Noise n;
        const double strength = noise;
        n.alpha = 1 + 2.5 * strength / 100;
        n.floor = std::pow(10.0, -(8 + 16 * strength / 100) / 20);
        n.history.assign(1024, 0.0);
        n.tail.assign(128, 0.0);
        noise_ = std::move(n);
    }
    stages_.clear();
    auto add = [&](Kind kind, double frequency, double q, double gain) { Biquad s; design(kind, rate_, frequency, q, gain, s.b, s.a); stages_.push_back(s); };
    if (low) { add(Kind::High, low, .5412, 0); add(Kind::High, low, 1.3066, 0); }
    if (high < 4000) { add(Kind::Low, high, .5412, 0); add(Kind::Low, high, 1.3066, 0); }
    if (clarity) add(Kind::Peak, 2500, .9, clarity);
    compressor_.reset();
    if (compression) {
        Compressor c;
        c.block = rate_ / 200;
        c.ratio = .7 * compression / 100;
        c.level = -26.0;
        c.gain = 1.0;
        c.attack = 1 - std::exp(-.005 / .010);
        c.release = 1 - std::exp(-.005 / .200);
        compressor_ = c;
    }
}

bool ListenEnhancer::active() const { return noise_ || !stages_.empty() || compressor_ || std::fabs(gain_ - 1) > 1e-6; }

void ListenEnhancer::reset() {
    for (auto& stage : stages_) stage.state[0] = stage.state[1] = 0;
    if (noise_) { std::fill(noise_->history.begin(), noise_->history.end(), 0.0); std::fill(noise_->tail.begin(), noise_->tail.end(), 0.0); }
    if (compressor_) { compressor_->gain = 1.0; compressor_->level = -26.0; }
}

std::string ListenEnhancer::process(const std::string& pcm) {
    if (!active() || pcm.empty()) return pcm;
    const std::size_t count = pcm.size() / 2;
    std::vector<double> samples(count);
    const auto* in = reinterpret_cast<const std::int16_t*>(pcm.data());
    for (std::size_t i = 0; i < count; ++i) samples[i] = in[i];
    if (noise_ && count) {
        std::vector<double> state(2691, 0.0), output(count);
        std::copy(noise_->history.begin(), noise_->history.end(), state.begin());
        std::copy(noise_->tail.begin(), noise_->tail.end(), state.begin() + 1024);
        if (noise_->initialized) {
            std::copy(noise_->noise.begin(), noise_->noise.end(), state.begin() + 1152);
            std::copy(noise_->power.begin(), noise_->power.end(), state.begin() + 1665);
            std::copy(noise_->gain.begin(), noise_->gain.end(), state.begin() + 2178);
        }
        std::uint32_t initialized = noise_->initialized ? 1 : 0;
        if (listening_dsp_noise(rate_, noise_->alpha, noise_->floor, state.data(), &initialized, window_.data(), taper_.data(), twiddles_.data(), samples.data(), count, output.data()) != 0) return pcm;
        noise_->history.assign(state.begin(), state.begin() + 1024);
        noise_->tail.assign(state.begin() + 1024, state.begin() + 1152);
        noise_->noise.assign(state.begin() + 1152, state.begin() + 1665);
        noise_->power.assign(state.begin() + 1665, state.begin() + 2178);
        noise_->gain.assign(state.begin() + 2178, state.end());
        noise_->initialized = true;
        samples = std::move(output);
    }
    std::vector<double> stages(std::max<std::size_t>(1, stages_.size()) * 7, 0.0);
    for (std::size_t i = 0; i < stages_.size(); ++i) {
        double* row = &stages[i * 7];
        row[0] = stages_[i].b[0]; row[1] = stages_[i].b[1]; row[2] = stages_[i].b[2];
        row[3] = stages_[i].a[1]; row[4] = stages_[i].a[2];
        row[5] = stages_[i].state[0]; row[6] = stages_[i].state[1];
    }
    double comp[5] = {0, 0, 0, 0, 0};
    if (compressor_) { comp[0] = compressor_->ratio; comp[1] = compressor_->level; comp[2] = compressor_->gain; comp[3] = compressor_->attack; comp[4] = compressor_->release; }
    std::vector<std::int16_t> output(count);
    if (listening_dsp_chain(stages.data(), static_cast<std::uint32_t>(stages_.size()), comp, compressor_ ? compressor_->block : 0, gain_, samples.data(), count, output.data()) != 0) return pcm;
    for (std::size_t i = 0; i < stages_.size(); ++i) { stages_[i].state[0] = stages[i * 7 + 5]; stages_[i].state[1] = stages[i * 7 + 6]; }
    if (compressor_) { compressor_->level = comp[1]; compressor_->gain = comp[2]; }
    return std::string(reinterpret_cast<const char*>(output.data()), count * 2);
}

}  // namespace audio
}  // namespace t98
