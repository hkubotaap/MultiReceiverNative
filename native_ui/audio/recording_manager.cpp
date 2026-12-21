/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "recording_manager.hpp"

#include <algorithm>
#include <chrono>
#include <random>

#include "audio_options.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;
namespace fs = std::filesystem;

namespace {
bool same_path(const fs::path& a, const fs::path& b) {
    auto key = [](const fs::path& p) { std::string t = U(p.lexically_normal().make_preferred()); for (auto& c : t) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c))); while (t.size() > 3 && t.back() == '\\') t.pop_back(); return t; };
    return key(a) == key(b);
}

std::string random_suffix() {
    static std::mt19937_64 engine{std::random_device{}()};
    static const char* digits = "0123456789abcdef";
    std::string out;
    for (int i = 0; i < 12; ++i) out.push_back(digits[engine() & 15]);
    return out;
}

bool truthy(const json& v) { return audio_options::py_truthy(v); }
json get(const json& o, const char* key, const json& fallback) { const auto it = o.find(key); return it == o.end() ? fallback : *it; }

}  // namespace
bool trusted_voice_control(const json& q) {
    if (!truthy(get(q, "crc_ok", true)) || !truthy(get(q, "parity_ok", true))) return false;
    json type = 0;
    if (const auto s = q.find("sacch"); s != q.end() && truthy(*s) && s->is_object()) type = get(*s, "MsgType", 0);
    if (type.is_boolean()) return true;
    return type.is_number() && (type.get<double>() == 0 || type.get<double>() == 1 || type.get<double>() == 2);
}

std::optional<long long> trusted_user_code(const json& q, bool trusted) {
    if (!trusted) return std::nullopt;
    if (const auto s = q.find("sacch"); s != q.end() && s->is_object() && s->contains("UserCode") && (*s)["UserCode"].is_number_integer()) return (*s)["UserCode"].get<long long>();
    return std::nullopt;
}

namespace {
std::string voice_codec_of(const json& q) { const auto it = q.find("codec"); return it != q.end() && it->is_string() ? it->get<std::string>() : "ambe2"; }
}  // namespace

bool ChangeConfirm::observe(const std::pair<int, std::string>& key, const std::optional<json>& current, const std::optional<json>& value) {
    if (!value) return false;
    if (!current || *value == *current) { pending_.erase(key); return false; }
    const auto it = pending_.find(key);
    const int count = it != pending_.end() && it->second.first == *value ? it->second.second + 1 : 1;
    if (count >= 2) { pending_.erase(key); return true; }
    pending_[key] = {*value, count};
    return false;
}

void ChangeConfirm::reset(int channel) {
    for (auto it = pending_.begin(); it != pending_.end();) it = it->first.first == channel ? pending_.erase(it) : std::next(it);
}

RecordingManager::RecordingManager(std::function<std::string()> suffix, std::function<void(const std::string&)> on_error, std::function<bool(const RepairJob&)> repair)
    : suffix_(suffix ? std::move(suffix) : random_suffix), on_error_(on_error), repairs_(on_error, std::move(repair)) {}   // (repairs_ is declared before on_error_: use the argument)
RecordingManager::~RecordingManager() { try { close_all(); } catch (...) {} }

void RecordingManager::close_session(int channel, std::unique_ptr<CallRecording> recording, bool discard) {
    (void)channel;
    recording->close(discard);
    closed_.emplace_back(U(recording->raw_path()), recording->kept());
    route_repair(channel, *recording);
}

namespace {
double monotonic_seconds() { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); }
}  // namespace

// _close_recording's repair_route: a kept, secret AMBE+2 call that waited for its key is repaired at once when the key is known, else when it arrives
void RecordingManager::route_repair(int channel, const CallRecording& recording) {
    if (recording.voice_codec() != "ambe2" || !recording.kept() || !recording.key_waited() || recording.call_flag() != 2) return;
    RepairJob job{recording.raw_path(), recording.edu_path(), recording.wav_path(), recording.decryption_key(), recording.repair_options()};
    if (recording.decryption_key()) { repairs_.submit(job); return; }
    if (!recording.secret_session()) return;
    const std::pair<int, long long> identity{channel, *recording.secret_session()};
    for (auto& group : waiting_) if (group.identity == identity) { group.jobs.push_back({monotonic_seconds(), std::move(job)}); return; }
    waiting_.push_back({identity, {{monotonic_seconds(), std::move(job)}}});
}

// RepairWait.expire(now - 120, 256)
void RecordingManager::expire_waiting() {
    if (waiting_.empty()) return;
    const double cutoff = monotonic_seconds() - 120;
    std::vector<std::vector<bool>> drop(waiting_.size());
    std::vector<size_t> survivors;
    for (size_t g = 0; g < waiting_.size(); ++g) {
        bool alive = false;
        for (const auto& w : waiting_[g].jobs) { drop[g].push_back(w.at < cutoff); alive = alive || w.at >= cutoff; }
        if (alive) survivors.push_back(g);
    }
    const size_t limit = 256;
    if (survivors.size() > limit)
        for (size_t i = 0; i < survivors.size() - limit; ++i)
            for (size_t k = 0; k < waiting_[survivors[i]].jobs.size(); ++k) if (waiting_[survivors[i]].jobs[k].at >= cutoff) drop[survivors[i]][k] = true;
    std::vector<WaitGroup> kept;
    for (size_t g = 0; g < waiting_.size(); ++g) {
        WaitGroup group{waiting_[g].identity, {}};
        for (size_t k = 0; k < waiting_[g].jobs.size(); ++k) if (!drop[g][k]) group.jobs.push_back(std::move(waiting_[g].jobs[k]));
        if (!group.jobs.empty()) kept.push_back(std::move(group));
    }
    waiting_ = std::move(kept);
}

CallRecording* RecordingManager::find(int channel) const {
    for (const auto& [c, recording] : sessions_) if (c == channel) return recording.get();
    return nullptr;
}

std::unique_ptr<CallRecording> RecordingManager::take(int channel) {
    for (auto it = sessions_.begin(); it != sessions_.end(); ++it) if (it->first == channel) { auto recording = std::move(it->second); sessions_.erase(it); return recording; }
    return nullptr;
}

void RecordingManager::expire(double now) {
    std::vector<int> due;
    for (const auto& [channel, recording] : sessions_) if (now - recording->last_at() > 2) due.push_back(channel);
    for (int channel : due) close_session(channel, take(channel));
}

void RecordingManager::close_all() {
    auto sessions = std::move(sessions_);
    sessions_.clear();
    for (auto& [channel, recording] : sessions) close_session(channel, std::move(recording));
}

void RecordingManager::note_key(int channel, long long session_id, long long key) {
    if (!key || !valid_secret_key(key)) return;
    CallRecording* current = find(channel);
    if (current && current->secret_session() && *current->secret_session() == session_id) current->set_decryption_key(key);
    for (auto it = waiting_.begin(); it != waiting_.end(); ++it)
        if (it->identity == std::make_pair(channel, session_id)) {
            for (auto& w : it->jobs) { w.job.key = key; repairs_.submit(w.job); }
            waiting_.erase(it);
            break;
        }
}

void RecordingManager::handle(const RecordingItem& item) {
    expire_waiting();
    if (item.key_notice) {
        if (item.session_id) note_key(item.packet.channel_id, *item.session_id, item.key);
        return;
    }
    const VoiceBurst& packet = item.packet;
    const json& options = item.options;
    if (!truthy(get(options, "recording", true))) { close_all(); return; }
    if (packet.payload_format != kVoiceFormatRaw3600 || packet.payload.size() != 36) return;
    const int channel = packet.channel_id;
    expire(item.now);
    CallRecording* previous = find(channel);
    json frequencies = get(options, "frequencies", json::object());
    long long frequency = 0;
    if (const auto it = frequencies.find(std::to_string(channel)); frequencies.is_object() && it != frequencies.end() && it->is_number()) frequency = static_cast<long long>(it->get<double>());
    json empty = json::object();
    const json& quality = packet.quality ? *packet.quality : empty;
    const bool trusted = trusted_voice_control(quality);
    const std::string codec = voice_codec_of(quality);
    bool codec_changed = false, user_changed = false;
    const auto user = trusted_user_code(quality, trusted);
    if (previous) {
        codec_changed = changes_.observe({channel, "codec"}, json(previous->voice_codec()), json(codec));
        user_changed = changes_.observe({channel, "uc"}, previous->user_code() ? std::optional<json>(*previous->user_code()) : std::nullopt, user ? std::optional<json>(*user) : std::nullopt);
    }
    std::string csm;
    if (const auto it = quality.find("csm"); it != quality.end()) csm = it->is_string() ? it->get<std::string>() : it->dump();
    csm = csm.substr(0, 15);
    const bool station_changed = previous && !csm.empty() && !previous->csm_bytes().empty() && previous->csm_bytes() != csm;
    const int flag = packet.call_stat == 1 ? 2 : 1;
    const std::pair<std::string, std::optional<int>> identity{csm, trusted ? std::optional<int>(flag) : std::nullopt};
    if (const auto rejected = rejected_.find(channel); rejected != rejected_.end()) {
        const auto& [at, was] = rejected->second;
        if (item.now - at <= 2 && (csm.empty() || was.first.empty() || csm == was.first) && (!identity.second || !was.second || *identity.second == *was.second)) {
            rejected->second = {item.now, identity};
            return;
        }
    }
    rejected_.erase(channel);
    bool mode_changed = false;
    if (previous) {
        const std::optional<json> current = previous->call_flag() ? std::optional<json>(previous->call_flag()) : std::nullopt;
        mode_changed = changes_.observe({channel, "mode"}, current, trusted ? std::optional<json>(flag) : std::nullopt);
    }
    const bool session_changed = previous && previous->call_flag() != 0 && item.session_id && previous->secret_session() && *previous->secret_session() != *item.session_id;
    const std::string data_dir = options.value("data_dir", std::string());
    if (previous && (item.now - previous->last_at() > 2 || station_changed || mode_changed || codec_changed || user_changed || session_changed || !same_path(previous->data_dir(), P(data_dir)) || previous->frequency() != frequency)) {
        close_session(channel, take(channel));
        changes_.reset(channel);
        previous = nullptr;
    }
    if (!find(channel)) {
        const long long limit = audio_options::field_value(json{{"max_recordings", get(options, "max_recordings", 0)}}, "max_recordings").get<long long>();
        if (limit && static_cast<long long>(sessions_.size()) >= limit) {
            rejected_[channel] = {item.now, identity};
            ++skipped_;
            return;
        }
        RecordingPolicy policy;
        policy.min_duration_seconds = audio_options::field_value(json{{"min_recording_seconds", get(options, "min_recording_seconds", 0.0)}}, "min_recording_seconds").get<double>();
        policy.min_crc_percent = static_cast<int>(audio_options::field_value(json{{"record_crc_min_percent", get(options, "record_crc_min_percent", 0)}}, "record_crc_min_percent").get<long long>());
        const json bits = get(options, "record_frame_bits", false);
        policy.record_frame_bits = bits.is_boolean() && bits.get<bool>();
        const json decode = get(options, "ralcwi_decode", true), synth = get(options, "ralcwi_synth", false);
        policy.ralcwi_decode = decode.is_boolean() && decode.get<bool>();   // CallRecording's `ralcwi_decode is True`
        policy.ralcwi_audio = synth.is_boolean() && synth.get<bool>();
        policy.ralcwi_models = ralcwi_models_;
        sessions_.emplace_back(channel, std::make_unique<CallRecording>(data_dir, packet, frequency, item.now, policy, suffix_()));
    }
    const bool confirmed = !(changes_.deviating({channel, "mode"}) || changes_.deviating({channel, "uc"}));
    find(channel)->write(packet, item.pcm, item.now, item.key, item.session_id, &options, confirmed);
}

}  // namespace audio
}  // namespace t98
