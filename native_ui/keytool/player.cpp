/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 *
 * Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
 * Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
 * Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
 */
#include "player.hpp"

#include "listening_follow.hpp"
#include "listen_enhancer.hpp"

#include <cstring>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <complex>

#include "library_postprocess.h"
#include "wave_out.hpp"
#include "playback_engines.hpp"

namespace t98 {
namespace keytool {

using json = nlohmann::ordered_json;

namespace {

constexpr std::size_t kChunk = 3840;               // 80 ms at 48 kHz
constexpr std::size_t kDeviceLead = 3 * kChunk;    // what waveOut may hold ahead of the reported position
constexpr int kFft = 1024, kBins = 171;            // 0-8 kHz of a 1024-point FFT at 48 kHz

void fft(std::vector<std::complex<float>>& a) {
    const std::size_t n = a.size();
    for (std::size_t i = 1, j = 0; i < n; ++i) {
        std::size_t bit = n >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) std::swap(a[i], a[j]);
    }
    for (std::size_t len = 2; len <= n; len <<= 1) {
        const float angle = -6.28318530718f / static_cast<float>(len);
        const std::complex<float> step(std::cos(angle), std::sin(angle));
        for (std::size_t i = 0; i < n; i += len) {
            std::complex<float> w(1, 0);
            for (std::size_t k = 0; k < len / 2; ++k) {
                const auto u = a[i + k], v = a[i + k + len / 2] * w;
                a[i + k] = u + v;
                a[i + k + len / 2] = u - v;
                w *= step;
            }
        }
    }
}

std::uint32_t magma(float t) {   // a few stops of the magma colour map
    static const float stops[][3] = {{0, 0, 4}, {40, 11, 84}, {101, 21, 110}, {159, 42, 99}, {212, 72, 66}, {245, 125, 21}, {250, 193, 39}, {252, 255, 164}};
    t = std::clamp(t, 0.f, 1.f) * 7.f;
    const int i = std::min(6, static_cast<int>(t));
    const float f = t - static_cast<float>(i);
    auto channel = [&](int c) { return static_cast<std::uint32_t>(stops[i][c] + (stops[i + 1][c] - stops[i][c]) * f); };
    return 0xff000000u | (channel(2) << 16) | (channel(1) << 8) | channel(0);   // ABGR: R in the low byte, as DXGI R8G8B8A8
}

}  // namespace

Spectrogram::Spectrogram() : pixels_(static_cast<std::size_t>(kSpectrogramWidth) * kSpectrogramHeight, 0xff000000u), window_(kFft) {
    for (int i = 0; i < kFft; ++i) window_[static_cast<std::size_t>(i)] = 0.5f - 0.5f * std::cos(6.28318530718f * static_cast<float>(i) / kFft);
}

void Spectrogram::reset() { std::fill(pixels_.begin(), pixels_.end(), 0xff000000u); columns_ = 0; total_ = 0; }

int Spectrogram::update(const std::vector<std::int16_t>& pcm, std::size_t decoded, std::size_t total) {
    if (total == 0) return columns_;
    if (total != total_) { total_ = total; columns_ = 0; }   // the time axis changed: draw again from the left
    const double per_column = static_cast<double>(total) / kSpectrogramWidth;
    std::vector<std::complex<float>> buffer(kFft);
    while (columns_ < kSpectrogramWidth) {
        const std::size_t start = static_cast<std::size_t>(columns_ * per_column), end = static_cast<std::size_t>((columns_ + 1) * per_column);
        if (end > decoded) break;
        const std::size_t centre = (start + end) / 2;
        const std::size_t from = centre > kFft / 2 ? centre - kFft / 2 : 0;
        for (int i = 0; i < kFft; ++i) {
            const std::size_t at = from + static_cast<std::size_t>(i);
            buffer[static_cast<std::size_t>(i)] = {at < decoded && at < pcm.size() ? static_cast<float>(pcm[at]) / 32768.f * window_[static_cast<std::size_t>(i)] : 0.f, 0.f};
        }
        fft(buffer);
        for (int row = 0; row < kSpectrogramHeight; ++row) {
            const int bin = std::min(kBins - 1, row * kBins / kSpectrogramHeight);
            const float power = std::norm(buffer[static_cast<std::size_t>(bin)]) / (kFft * 0.375f * kFft * 0.375f);
            const float db = 10.f * std::log10(power + 1e-12f);
            pixels_[static_cast<std::size_t>(kSpectrogramHeight - 1 - row) * kSpectrogramWidth + static_cast<std::size_t>(columns_)] = magma((db + 90.f) / 70.f);
        }
        ++columns_;
    }
    return columns_;
}

Player::Player() { output_ = std::thread([this] { output(); }); }

Player::~Player() {
    { std::lock_guard<std::mutex> g(lock_); stopping_ = true; ++latest_; }
    wake_.notify_all();
    if (decoder_.joinable()) decoder_.join();
    if (output_.joinable()) output_.join();
}

Player::State Player::state() const {
    std::lock_guard<std::mutex> g(lock_);
    State s = state_;
    s.position = reported_position_locked();
    s.spectrogram_columns = spectrogram_.columns();
    return s;
}

std::size_t Player::reported_position_locked() const {
    if (!state_.playing) return std::min(position_, std::max(state_.decoded, state_.expected));
    const std::size_t played = written_ > kDeviceLead ? written_ - kDeviceLead : 0;
    return std::max(position_, std::min(played, written_));
}

std::vector<std::uint32_t> Player::spectrogram_pixels(int& columns) const { std::lock_guard<std::mutex> g(lock_); columns = spectrogram_.columns(); return spectrogram_.pixels(); }

std::vector<std::int16_t> Player::audio(std::size_t from, std::size_t count) const {
    std::lock_guard<std::mutex> g(lock_);
    if (from >= pcm_.size()) return {};
    return std::vector<std::int16_t>(pcm_.begin() + static_cast<std::ptrdiff_t>(from), pcm_.begin() + static_cast<std::ptrdiff_t>(std::min(pcm_.size(), from + count)));
}

void Player::load(const Source& source, bool autoplay) {
    std::uint64_t generation;
    {
        std::lock_guard<std::mutex> g(lock_);
        generation = ++latest_;
        state_ = State{};
        state_.generation = generation;
        state_.decoding = true;
        state_.playing = autoplay;
        pcm_.clear();
        raw_pcm_.clear();
        spectrogram_.reset();
        position_ = written_ = 0;
        restart_device_ = true;
    }
    wake_.notify_all();
    if (decoder_.joinable()) decoder_.join();
    decoder_ = std::thread([this, generation, source] { decode(generation, source); });
}

namespace {
// the listening volume (fixed mode: the gain of the whole recording so far, or the follower) and the tone values of the tool, in the order the speaker gets them
struct Listening {
    struct FixedVolume {   // library_postprocess_fixed
        void* handle = library_postprocess_fixed_create(48000, 0.3, 0.05);
        ~FixedVolume() { if (handle) library_postprocess_fixed_destroy(handle); }
    } volume;
    ListeningFollower follower{48000};
    audio::ListenEnhancer enhancer{48000};
    bool normalize, follow;
    explicit Listening(const Player::Source& source) : normalize(source.normalize), follow(source.follow) { enhancer.configure(source.tuning); }
    void apply(std::vector<std::int16_t>& pcm) {
        if (pcm.empty()) return;
        if (normalize && follow) {
            pcm = follower.process(pcm.data(), pcm.size());
        } else if (normalize && volume.handle) {
            std::vector<std::int16_t> shaped(pcm.size());
            double gain = 1.0;
            if (library_postprocess_fixed(volume.handle, pcm.data(), pcm.size(), 1.0, shaped.data(), &gain) == 0) pcm = std::move(shaped);
        }
        if (enhancer.active()) {
            const std::string shaped = enhancer.process(std::string(reinterpret_cast<const char*>(pcm.data()), pcm.size() * 2));
            if (shaped.size() == pcm.size() * 2) std::memcpy(pcm.data(), shaped.data(), shaped.size());
        }
    }
};
}  // namespace

std::vector<std::int16_t> Player::raw_audio() const {
    std::lock_guard<std::mutex> g(lock_);
    return state_.decoding ? std::vector<std::int16_t>() : raw_pcm_;
}

void Player::load_pcm(std::vector<std::int16_t> raw48, const Source& settings, const std::string& note, bool autoplay) {
    std::uint64_t generation;
    {
        std::lock_guard<std::mutex> g(lock_);
        generation = ++latest_;   // the decoder of the recording stops
    }
    wake_.notify_all();
    if (decoder_.joinable()) decoder_.join();
    Listening listening(settings);
    std::vector<std::int16_t> shaped = raw48;
    listening.apply(shaped);
    std::lock_guard<std::mutex> g(lock_);
    state_ = State{};
    state_.generation = generation;
    state_.loaded = true;
    state_.decoded = state_.expected = shaped.size();
    state_.note = note;
    state_.playing = autoplay;
    raw_pcm_ = std::move(raw48);
    pcm_ = std::move(shaped);
    spectrogram_.reset();
    spectrogram_.update(pcm_, pcm_.size(), pcm_.size());
    position_ = written_ = 0;
    restart_device_ = true;
    wake_.notify_all();
}

void Player::decode(std::uint64_t generation, Source source) {
    auto current = [&] { return generation == latest_.load(); };
    try {
        RawRecording raw = read_raw(source.raw);
        if (!raw.error.empty()) { std::lock_guard<std::mutex> g(lock_); if (current()) { state_.error = raw.error; state_.decoding = false; state_.playing = false; } return; }
        std::optional<std::vector<json>> rows;
        if (!source.edu.empty()) rows = load_edu_rows(source.edu);
        const std::size_t expected = static_cast<std::size_t>(max_frames(raw.frames.size(), rows)) * kChunk;
        { std::lock_guard<std::mutex> g(lock_); if (!current()) return; state_.expected = expected; state_.loaded = true; }
        if(engine_worker_required(raw.codec,source.options)) {
            Listening listening(source);
            {std::lock_guard<std::mutex> g(lock_);if(current()){
                const auto engine=source.options.value("playback_engine",std::string("auto"));
                state_.note=raw.codec=="ambe2"&&(engine=="neural-gpu-v2"||engine=="ambe2-neurodec")?
                    "録音をまとめて復号中… 完了後に再生します":"選択した再生エンジンを準備中…";
            }}
            render_engine_worker(source.repo_root,source.raw,source.edu,source.key,source.options,
                source.secret_override?source.secret_override:source.use_header_secret?raw.secret:std::nullopt,current,
                [&](std::vector<int16_t> pcm){
                    auto original=pcm;listening.apply(pcm);std::lock_guard<std::mutex> g(lock_);if(!current())return;
                    raw_pcm_.insert(raw_pcm_.end(),original.begin(),original.end());pcm_.insert(pcm_.end(),pcm.begin(),pcm.end());
                    state_.decoded=pcm_.size();spectrogram_.update(pcm_,pcm_.size(),std::max(expected,pcm_.size()));wake_.notify_all();
                });
            std::lock_guard<std::mutex> g(lock_);if(!current())return;
            state_.decoding=false;state_.expected=pcm_.size();state_.note=source.options.value(raw.codec=="ralcwi"?"ralcwi_playback_engine":"playback_engine",std::string("auto"));
            spectrogram_.update(pcm_,pcm_.size(),pcm_.size());wake_.notify_all();return;
        }
        audio::RalcwiModels* models = nullptr;
        if (raw.codec == "ralcwi") {   // the neural vocoder loads in a thread of its own: wait for it (the recording cannot be played without it)
            { std::lock_guard<std::mutex> g(lock_); if (!ralcwi_models_) ralcwi_models_ = std::make_unique<audio::RalcwiModels>(source.repo_root); models = ralcwi_models_.get(); state_.note = "RALCWI（ニューラルボコーダー）を準備中…"; }
            models->start();
            for (int i = 0; i < 600 && current() && models->state() == audio::RalcwiModels::State::Loading; ++i) std::this_thread::sleep_for(std::chrono::milliseconds(50));
            if (!current()) return;
            if (models->state() != audio::RalcwiModels::State::Ready) { std::lock_guard<std::mutex> g(lock_); if (current()) { state_.error = "RALCWIのニューラルボコーダーを読み込めません: " + models->error(); state_.decoding = false; state_.playing = false; } return; }
            std::lock_guard<std::mutex> g(lock_);
            if (current()) state_.note = "RALCWI（ニューラルボコーダー）";
        }
        OfflineRender render(raw.frames, rows, source.key, source.options, source.secret_override ? source.secret_override : source.use_header_secret ? raw.secret : std::nullopt, models, raw.codec == "ralcwi");
        Listening listening(source);
        Piece piece;
        std::string error;
        std::size_t pieces = 0;
        while (current() && render.next(pieces == 0 ? 2 : 25, piece, &error)) {
            ++pieces;
            const std::vector<std::int16_t> raw_piece = piece.pcm48;
            listening.apply(piece.pcm48);
            std::lock_guard<std::mutex> g(lock_);
            if (!current()) return;
            raw_pcm_.insert(raw_pcm_.end(), raw_piece.begin(), raw_piece.end());
            pcm_.insert(pcm_.end(), piece.pcm48.begin(), piece.pcm48.end());
            state_.decoded = pcm_.size();
            spectrogram_.update(pcm_, pcm_.size(), std::max(expected, pcm_.size()));
            wake_.notify_all();
        }
        std::lock_guard<std::mutex> g(lock_);
        if (!current()) return;
        state_.decoding = false;
        state_.error = error;
        state_.expected = pcm_.size();   // the real length now
        spectrogram_.update(pcm_, pcm_.size(), pcm_.size());   // draw again on the real time axis
        wake_.notify_all();
    } catch (const std::exception& e) {
        std::lock_guard<std::mutex> g(lock_);
        if (current()) { state_.error = e.what(); state_.decoding = false; state_.playing = false; }
    }
}

void Player::play() {
    { std::lock_guard<std::mutex> g(lock_); if (state_.finished || (state_.expected && position_ >= state_.expected && !state_.decoding)) { position_ = 0; written_ = 0; state_.finished = false; } state_.playing = true; restart_device_ = true; }
    wake_.notify_all();
}

void Player::pause() {
    std::lock_guard<std::mutex> g(lock_);
    if (!state_.playing) return;
    position_ = reported_position_locked();
    written_ = position_;
    state_.playing = false;
    restart_device_ = true;
}

void Player::stop() {
    std::lock_guard<std::mutex> g(lock_);
    state_.playing = false;
    state_.finished = false;
    position_ = written_ = 0;
    restart_device_ = true;
}

void Player::seek(double fraction) {
    std::lock_guard<std::mutex> g(lock_);
    const std::size_t total = std::max(state_.expected, state_.decoded);
    position_ = written_ = static_cast<std::size_t>(std::clamp(fraction, 0.0, 1.0) * static_cast<double>(total));
    state_.finished = false;
    restart_device_ = true;   // what the device holds is from the old position
    wake_.notify_all();
}

void Player::set_volume(float volume) { std::lock_guard<std::mutex> g(lock_); volume_ = std::clamp(volume, 0.f, 2.f); }
void Player::set_device(int device) { std::lock_guard<std::mutex> g(lock_); device_ = device; restart_device_ = true; }

void Player::output() {
    audio::WaveOut out;
    while (true) {
        std::string chunk;
        {
            std::unique_lock<std::mutex> g(lock_);
            while (true) {
                if (stopping_) { g.unlock(); out.close(); return; }
                if (restart_device_) { restart_device_ = false; g.unlock(); out.close(); g.lock(); }
                if (state_.playing && written_ < pcm_.size()) break;
                if (state_.playing && !state_.decoding && written_ >= pcm_.size() && !pcm_.empty()) {   // everything has been given to the device
                    g.unlock(); out.drain(); g.lock();
                    if (state_.playing && !state_.decoding && written_ >= pcm_.size()) { state_.playing = false; state_.finished = true; position_ = pcm_.size(); written_ = pcm_.size(); }
                    continue;
                }
                wake_.wait_for(g, std::chrono::milliseconds(30));
            }
            const std::size_t n = std::min(kChunk, pcm_.size() - written_);
            chunk.resize(n * 2);
            const float volume = volume_;
            for (std::size_t i = 0; i < n; ++i) {
                const float v = std::clamp(static_cast<float>(pcm_[written_ + i]) * volume, -32768.f, 32767.f);
                const std::int16_t s = static_cast<std::int16_t>(std::lrint(v));
                chunk[i * 2] = static_cast<char>(s & 0xff);
                chunk[i * 2 + 1] = static_cast<char>((s >> 8) & 0xff);
            }
        }
        if (!out.is_open()) {
            std::string why;
            int device;
            { std::lock_guard<std::mutex> g(lock_); device = device_; }
            if (!out.open(device, 48000, &why)) { std::lock_guard<std::mutex> g(lock_); state_.error = "スピーカーを開けません: " + why; state_.playing = false; continue; }
        }
        out.write(chunk);
        std::lock_guard<std::mutex> g(lock_);
        if (!restart_device_) written_ += chunk.size() / 2;
    }
}

}  // namespace keytool
}  // namespace t98
