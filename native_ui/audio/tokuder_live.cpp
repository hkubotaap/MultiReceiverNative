/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 *
 * Based on tokuder-neurodec (https://github.com/tallcat4/tokuder-neurodec, commit fcd92e9, GPL-3.0-or-later,
 * Copyright (C) the tokuder-neurodec authors). Modified in 2026 for MultiReceiverNative:
 *   connection of the model to the receiver (live playback).
 * Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
 */
#include "tokuder_live.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <filesystem>

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;

namespace {
constexpr double kCallGapSeconds = 2.0;      // a new call after this much silence
constexpr double kFlushAfterSeconds = 0.3;   // an interval without frames is flushed after this
constexpr int kMaxFillFrames = 25;           // lost RF frames filled inside an interval (2 s); more starts a new one
constexpr double kEndWaitSeconds = 0.25;     // how long a call's end waits for its tail (so the recording keeps it)
constexpr double kRetrySeconds = 30.0;
const char* const kEmergencyLabels[4] = {"", "緊急1（応答前）", "緊急2（応答後・継続）", "緊急応答"};
std::atomic<long long> g_call_ids{1};

double monotonic() { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); }

std::string env(const char* name) {
    char* value = nullptr;
    std::size_t size = 0;
    std::string out;
    if (_dupenv_s(&value, &size, name) == 0 && value) out = value;
    free(value);
    return out;
}

// the first `count` characters of UTF-8 text (Python's text[:count])
std::string first_characters(const std::string& text, std::size_t count) {
    std::size_t i = 0;
    while (i < text.size() && count) {
        ++i;
        while (i < text.size() && (static_cast<unsigned char>(text[i]) & 0xC0) == 0x80) ++i;
        --count;
    }
    return text.substr(0, i);
}

// t99.frame_bits: the 384 dewhitened bits of a 96-digit hex string, or empty
std::vector<std::uint8_t> frame_bits(const json& quality) {
    const auto it = quality.find("frame_dw_hex");
    if (it == quality.end() || !it->is_string()) return {};
    const std::string& hex = it->get<std::string>();
    if (hex.size() != 96) return {};
    std::vector<std::uint8_t> bits;
    bits.reserve(384);
    for (char c : hex) {
        const int v = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
        if (v < 0) return {};
        for (int b = 3; b >= 0; --b) bits.push_back(static_cast<std::uint8_t>((v >> b) & 1));
    }
    return bits;
}
}  // namespace

void TokuderDecoder::Event::signal() { { std::lock_guard<std::mutex> lock(mutex); set = true; } wake.notify_all(); }
void TokuderDecoder::Event::wait(double seconds) {
    std::unique_lock<std::mutex> lock(mutex);
    wake.wait_for(lock, std::chrono::duration<double>(seconds), [&] { return set; });
}

TokuderDecoder::TokuderDecoder(std::string weights) : weights_(std::move(weights)) {}

TokuderDecoder::~TokuderDecoder() {
    if (thread_.joinable()) {
        { std::lock_guard<std::mutex> lock(mutex_); jobs_.push_back({Job::Quit, 0, 0, {}, false}); }
        jobs_wake_.notify_one();
        thread_.join();
    }
    close_worker();
}

void TokuderDecoder::start() {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!thread_.joinable()) thread_ = std::thread([this] { run(); });
}

std::shared_ptr<TokuderDecoder::Event> TokuderDecoder::submit(int channel, long long call, std::vector<std::uint8_t> rows, bool final) {
    start();
    std::shared_ptr<Event> event;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (final) { auto& slot = finished_[call]; if (!slot) slot = std::make_shared<Event>(); event = slot; }
        jobs_.push_back({Job::Push, channel, call, std::move(rows), final});
    }
    jobs_wake_.notify_one();
    return event;
}

void TokuderDecoder::drop(long long call) {
    start();
    { std::lock_guard<std::mutex> lock(mutex_); jobs_.push_back({Job::Drop, 0, call, {}, false}); }
    jobs_wake_.notify_one();
}

void TokuderDecoder::prepare() {
    start();
    { std::lock_guard<std::mutex> lock(mutex_); jobs_.push_back({Job::Prepare, 0, 0, {}, false}); }
    jobs_wake_.notify_one();
}

std::vector<std::int16_t> TokuderDecoder::take(int channel) {
    std::vector<std::vector<std::int16_t>> parts;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        const auto it = ready_.find(channel);
        if (it != ready_.end()) { parts = std::move(it->second); ready_.erase(it); }
    }
    std::vector<std::int16_t> out;
    for (const auto& part : parts) out.insert(out.end(), part.begin(), part.end());
    return out;
}

std::vector<int> TokuderDecoder::channels_ready() {
    std::lock_guard<std::mutex> lock(mutex_);
    std::vector<int> out;
    for (const auto& entry : ready_) out.push_back(entry.first);
    return out;
}

std::string TokuderDecoder::error() const { std::lock_guard<std::mutex> lock(mutex_); return error_; }

bool TokuderDecoder::ensure_worker() {
    if (model_) return true;
    if (failed_at_ >= 0 && monotonic() - failed_at_ < kRetrySeconds) return false;
    starting_ = true;
    std::string problem;
    if (env("DCR_TOKUDER_NATIVE") == "0") problem = "DCR_TOKUDER_NATIVE=0";
    else if (weights_.empty()) problem = "重み tokuder48_causal_v1.tkw がありません";
    else {
        model_ = tk_model_load(weights_.c_str());
        if (!model_) problem = "TOKUDERの重みを読み込めません: " + weights_;
    }
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (model_) { error_.clear(); failed_at_ = -1; }
        else { error_ = problem; failed_at_ = monotonic(); }
    }
    starting_ = false;
    return model_ != nullptr;
}

void TokuderDecoder::forget_stream(long long call) {
    const auto it = streams_.find(call);
    if (it == streams_.end()) return;
    tk_stream_free(it->second);
    streams_.erase(it);
}

void TokuderDecoder::close_worker() {
    while (!streams_.empty()) forget_stream(streams_.begin()->first);
    if (model_) { tk_model_free(model_); model_ = nullptr; }
}

// NativeWorker.push
std::vector<std::int16_t> TokuderDecoder::push(long long call, const std::vector<std::uint8_t>& rows, bool final) {
    auto& stream = streams_[call];
    if (!stream) stream = tk_stream_new(model_, static_cast<std::uint64_t>(call) & 0xFFFFFFFFull);
    const int frames = static_cast<int>(rows.size() / 48);
    std::vector<float> buffer(static_cast<std::size_t>(160) * frames + 512 + (final ? 160 * 4 : 0));
    static const std::uint8_t kNone[1] = {0};   // the C side refuses a null pointer, also for zero frames (a call's end flushes with none)
    const int count = tk_stream_push(stream, rows.empty() ? kNone : rows.data(), frames, buffer.data(), static_cast<int>(buffer.size()));
    if (count < 0) throw std::runtime_error("TOKUDERの出力バッファーが足りません。");
    std::vector<float> pcm(buffer.begin(), buffer.begin() + count);
    if (final) {
        std::vector<float> tail(160 * 4);
        const int more = tk_stream_flush(stream, tail.data(), static_cast<int>(tail.size()));
        if (more < 0) throw std::runtime_error("TOKUDERの出力バッファーが足りません。");
        pcm.insert(pcm.end(), tail.begin(), tail.begin() + more);
        forget_stream(call);
    }
    std::vector<std::int16_t> out(pcm.size());
    for (std::size_t i = 0; i < pcm.size(); ++i) out[i] = static_cast<std::int16_t>(std::nearbyintf(pcm[i] * 32767.0f));
    return out;
}

void TokuderDecoder::run() {
    for (;;) {
        std::vector<Job> batch;
        {
            std::unique_lock<std::mutex> lock(mutex_);
            jobs_wake_.wait(lock, [&] { return !jobs_.empty(); });
            while (!jobs_.empty()) {   // the first job plus everything queued behind it, consecutive pushes of a call merged
                Job job = std::move(jobs_.front());
                jobs_.pop_front();
                if (!batch.empty() && job.kind == Job::Push && batch.back().kind == Job::Push && job.call == batch.back().call && !batch.back().final) {
                    Job& last = batch.back();
                    last.rows.insert(last.rows.end(), job.rows.begin(), job.rows.end());
                    last.channel = job.channel;
                    last.final = job.final;
                } else batch.push_back(std::move(job));
            }
        }
        for (const Job& job : batch) {
            if (job.kind == Job::Quit) return;
            const bool worker = ensure_worker();
            try {
                if (job.kind == Job::Drop) { if (worker) forget_stream(job.call); }
                else if (job.kind == Job::Push && worker) {
                    std::vector<std::int16_t> pcm = push(job.call, job.rows, job.final);
                    if (!pcm.empty()) { std::lock_guard<std::mutex> lock(mutex_); ready_[job.channel].push_back(std::move(pcm)); }
                }
            } catch (const std::exception& e) {
                { std::lock_guard<std::mutex> lock(mutex_); error_ = e.what(); }
                close_worker();
            }
            if (job.final) {
                std::shared_ptr<Event> event;
                { std::lock_guard<std::mutex> lock(mutex_); const auto it = finished_.find(job.call); if (it != finished_.end()) { event = it->second; finished_.erase(it); } }
                if (event) event->signal();
            }
        }
    }
}

std::string LiveTokuder::weights_path(const std::string& repo_root) {
    namespace fs = std::filesystem;
    const std::string chosen = env("TOKUDER_WEIGHTS");
    std::vector<fs::path> candidates;
    if (!chosen.empty()) candidates.push_back(fs::u8path(chosen));
    candidates.push_back(fs::u8path(repo_root) / "vocoders" / "tokuder" / "tokuder48_causal_v1.tkw");
    for (const auto& path : candidates) if (fs::is_regular_file(path)) return path.u8string();
    return "";
}

LiveTokuder::LiveTokuder(const std::string& repo_root) : decoder_(weights_path(repo_root)) {}

void LiveTokuder::open(Channel& state) {
    state.call = g_call_ids++;
    state.previous.fill(0);
}

void LiveTokuder::close(int channel, Channel& state, bool wait) {
    if (!state.call) return;
    const auto event = decoder_.submit(channel, *state.call, {}, true);
    state.call.reset();
    if (wait && event) event->wait(kEndWaitSeconds);
}

void LiveTokuder::push(int channel, Channel& state, const std::array<const std::uint8_t*, 4>& slots) {
    std::vector<std::uint8_t> rows(slots.size() * 48);
    std::vector<int> known;
    std::vector<std::uint8_t> bits;
    for (std::size_t i = 0; i < slots.size(); ++i)
        if (slots[i]) { known.push_back(static_cast<int>(i)); bits.insert(bits.end(), slots[i], slots[i] + T99_TCH_BITS); }
    std::vector<std::uint8_t> decoded(known.size() * 48);
    if (!known.empty()) t99_tch_info48(bits.data(), static_cast<int>(known.size()), decoded.data(), nullptr);
    std::size_t next = 0;
    for (std::size_t i = 0; i < slots.size(); ++i) {
        if (next < known.size() && known[next] == static_cast<int>(i)) {
            std::copy(decoded.begin() + next * 48, decoded.begin() + (next + 1) * 48, state.previous.begin());
            ++next;
        } else ++state.erased;
        std::copy(state.previous.begin(), state.previous.end(), rows.begin() + i * 48);
    }
    state.frames += static_cast<long long>(slots.size());
    decoder_.submit(channel, *state.call, std::move(rows));
}

LiveTokuder::Fed LiveTokuder::feed(const VoiceBurst& packet, double now) {
    const int channel = packet.channel_id;
    const json empty = json::object();
    const json& quality = packet.quality ? *packet.quality : empty;
    auto found = channels_.find(channel);
    if (found == channels_.end() || now - found->second.last_seen > kCallGapSeconds) {
        if (found != channels_.end()) close(channel, found->second);
        channels_.erase(channel);
        found = channels_.emplace(channel, Channel{}).first;
    }
    Channel& state = found->second;
    state.last_seen = now;
    const std::array<const std::uint8_t*, 4> erased = {nullptr, nullptr, nullptr, nullptr};
    const std::vector<std::uint8_t> bits = frame_bits(quality);
    if (bits.empty()) {
        if (state.call) push(channel, state, erased);
        return {decoder_.take(channel), status(channel, "フレーム情報なし")};
    }
    T99Frame frame;
    t99_parse(bits.data(), &frame);
    T99Info info;
    t99_call_info(state.info.get(), &info);
    const std::string source = info.source;
    t99_call_frame(state.info.get(), &frame, now);
    t99_call_info(state.info.get(), &info);
    if (!source.empty() && info.source[0] && source != info.source) close(channel, state);   // another station: a new call
    if (frame.voice) {
        long long missed = 0;
        if (const auto it = quality.find("missed"); it != quality.end() && it->is_number_integer() && it->get<long long>() > 0) missed = it->get<long long>();
        if (state.call && missed > kMaxFillFrames) close(channel, state);
        if (!state.call) { open(state); t99_call_set_ended(state.info.get(), 0); }
        else for (long long i = 0; i < missed; ++i) push(channel, state, erased);
        t99_call_info(state.info.get(), &info);
        if (info.codec != -1 && info.codec != 0) push(channel, state, erased);   // another voice format: the TOKUDER model must not render it
        else {
            std::array<const std::uint8_t*, 4> slots{};
            for (int s = 0; s < T99_SLOTS; ++s) slots[s] = (frame.tch_mask >> s & 1) ? frame.tch[s] : nullptr;
            push(channel, state, slots);
        }
    } else if (frame.control_only) {
        close(channel, state, true);   // end of call / data: the recording gets the tail
    } else if (state.call) {
        push(channel, state, erased);   // RICH unreadable inside a call
    }
    return {decoder_.take(channel), status(channel)};
}

std::string LiveTokuder::status(int channel, const std::string& extra) const {
    const auto it = channels_.find(channel);
    if (it == channels_.end()) return "TOKUDER";
    const std::string error = decoder_.error();
    if (!error.empty()) return "TOKUDER（復号不可: " + first_characters(error, 120) + "）";
    T99Info info;
    t99_call_info(it->second.info.get(), &info);
    std::string text = std::string("TOKUDER ") + (info.source[0] ? info.source : "発信者未取得");
    if (info.destination[0]) text += std::string(" → ") + info.destination;
    if (info.name[0]) text += std::string(" 「") + info.name + "」";
    if (info.emergency > 0 && info.emergency < 4) text += std::string(" ") + kEmergencyLabels[info.emergency];
    while (text.size() > 240) {   // the display's 256-byte detail field: whole characters
        std::size_t cut = text.size() - 1;
        while (cut > 0 && (static_cast<unsigned char>(text[cut]) & 0xC0) == 0x80) --cut;
        text.resize(cut);
    }
    if (info.codec != -1 && info.codec != 0) text += "（音声方式 " + std::to_string(info.codec) + ": 未対応）";
    else if (decoder_.starting()) text += "（デコーダー起動中）";
    if (!extra.empty()) text += "（" + extra + "）";
    return text;
}

json LiveTokuder::call_quality(int channel) const {
    const auto it = channels_.find(channel);
    if (it == channels_.end()) return json::object();
    T99Info info;
    t99_call_info(it->second.info.get(), &info);
    json t99 = json::object();
    if (info.source[0]) t99["source"] = info.source;
    if (info.destination[0]) t99["destination"] = info.destination;
    if (info.name[0]) t99["name"] = info.name;
    t99["emergency"] = info.emergency;
    if (info.group >= 0) t99["group"] = info.group;
    if (info.codec >= 0) t99["codec"] = info.codec;
    return json{{"t99", t99}};
}

std::vector<std::pair<int, std::vector<std::int16_t>>> LiveTokuder::idle(double now) {
    for (auto& entry : channels_)
        if (entry.second.call && now - entry.second.last_seen > kFlushAfterSeconds) close(entry.first, entry.second);
    std::vector<std::pair<int, std::vector<std::int16_t>>> out;
    for (int channel : decoder_.channels_ready()) {
        std::vector<std::int16_t> pcm = decoder_.take(channel);
        if (!pcm.empty()) out.emplace_back(channel, std::move(pcm));
    }
    for (auto it = channels_.begin(); it != channels_.end();) {
        if (!it->second.call && now - it->second.last_seen > kCallGapSeconds) it = channels_.erase(it); else ++it;
    }
    return out;
}

std::vector<std::int16_t> LiveTokuder::upsample(int channel, const std::vector<std::int16_t>& pcm, bool hq) {
    const auto it = channels_.find(channel);
    if (it == channels_.end()) { Upsampler once; return once.upsample(pcm, hq); }
    if (!it->second.converter) it->second.converter = std::make_unique<Upsampler>();
    return it->second.converter->upsample(pcm, hq);
}

void LiveTokuder::forget(int channel) {
    const auto it = channels_.find(channel);
    if (it == channels_.end()) return;
    if (it->second.call) decoder_.drop(*it->second.call);
    channels_.erase(it);
}

void LiveTokuder::forget_all() {
    while (!channels_.empty()) forget(channels_.begin()->first);
}

}  // namespace audio
}  // namespace t98
