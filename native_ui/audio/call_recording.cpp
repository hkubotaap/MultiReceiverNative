/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "call_recording.hpp"

#include <windows.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <fstream>
#include <stdexcept>

extern "C" {
#include "key_store.h"
#include "listening_dsp.h"
}

#include "audio_options.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;
namespace fs = std::filesystem;

// start_args.hpp: str(float) (declared here to keep the audio library free of the controller's headers)
}  // namespace audio
std::string python_float_repr(double value);
namespace audio {

namespace {
constexpr int kHeaderSize = 52;
constexpr int kCodecOffset = 49;

void escape_into(std::string& out, const std::string& text) { out += json(text).dump(-1, ' ', false, json::error_handler_t::replace); }

void dumps_into(std::string& out, const json& value) {
    if (value.is_object()) {
        out += '{';
        bool first = true;
        for (const auto& [k, v] : value.items()) { if (!first) out += ", "; first = false; escape_into(out, k); out += ": "; dumps_into(out, v); }
        out += '}';
    } else if (value.is_array()) {
        out += '[';
        for (std::size_t i = 0; i < value.size(); ++i) { if (i) out += ", "; dumps_into(out, value[i]); }
        out += ']';
    } else if (value.is_number_float()) {
        const double d = value.get<double>();
        out += std::isnan(d) ? "NaN" : std::isinf(d) ? (d > 0 ? "Infinity" : "-Infinity") : python_float_repr(d);
    } else {
        out += value.dump(-1, ' ', false, json::error_handler_t::replace);
    }
}

bool truthy(const json& v) { return audio_options::py_truthy(v); }

json get_or(const json& object, const char* key, const json& fallback) { const auto it = object.find(key); return it == object.end() ? fallback : *it; }

// quality.get(name, default) of a plain object
const json& field(const json& quality, const char* name, const json& fallback) {
    const auto it = quality.find(name);
    return it == quality.end() ? fallback : *it;
}

// (minimum seconds as Decimal(str(seconds)) * 8000) rounded up
long long ceil_samples(double seconds) {
    if (!(seconds > 0)) return 0;
    const std::string text = python_float_repr(seconds);   // d.ddd or d.ddde-XX
    std::string digits;
    int exponent = 0;
    const auto e = text.find('e');
    const std::string mantissa = e == std::string::npos ? text : text.substr(0, e);
    if (e != std::string::npos) exponent = std::atoi(text.c_str() + e + 1);
    int fraction = 0;
    bool seen_dot = false;
    for (char c : mantissa) { if (c == '.') { seen_dot = true; continue; } digits.push_back(c); if (seen_dot) ++fraction; }
    fraction -= exponent;   // value = digits / 10^fraction
    while (digits.size() > 1 && digits[0] == '0') digits.erase(0, 1);
    if (digits.size() > 15) return static_cast<long long>(std::ceil(seconds * 8000));
    unsigned long long value = std::strtoull(digits.c_str(), nullptr, 10) * 8000ULL;
    if (fraction <= 0) { for (int i = 0; i < -fraction; ++i) value *= 10; return static_cast<long long>(value); }
    unsigned long long divisor = 1;
    for (int i = 0; i < fraction && divisor < 100000000000000000ULL; ++i) divisor *= 10;
    return static_cast<long long>((value + divisor - 1) / divisor);
}

json sync_entries(const json& value) {
    json out = json::array();
    if (!value.is_array()) return out;
    static const char* kFields[] = {"parityOK", "M", "crcOK", "errors", "csm", "age_ms", "lookback", "reserveAssumed", "combined"};
    for (std::size_t i = 0; i < value.size() && i < 8; ++i) {
        if (!value[i].is_object()) continue;
        json entry = json::object();
        for (const char* key : kFields) if (value[i].contains(key)) entry[key] = value[i][key];
        out.push_back(entry);
    }
    return out;
}

bool dict_truthy(const json& entry, const char* key) { return entry.is_object() && entry.contains(key) && truthy(entry[key]); }

const char* classify(const std::vector<json>& entries) {
    for (const auto& e : entries) if (dict_truthy(e, "parityOK") && dict_truthy(e, "crcOK")) return "csm";
    for (const auto& e : entries) if (dict_truthy(e, "parityOK")) return "crc_fail";
    return entries.empty() ? "none" : "noise";
}

std::string round_text(double value, int digits) { char b[64]; std::snprintf(b, sizeof b, "%.*f", digits, value); return b; }

bool in_control_types(const json& v) {
    if (v.is_boolean()) return true;   // True == 1, False == 0
    if (!v.is_number()) return false;
    const double d = v.get<double>();
    return d == 0 || d == 1 || d == 2;
}

bool trusted_control(const json& q) {
    if (!truthy(field(q, "crc_ok", true)) || !truthy(field(q, "parity_ok", true))) return false;
    json type = 0;
    if (const auto s = q.find("sacch"); s != q.end() && truthy(*s) && s->is_object()) type = field(*s, "MsgType", 0);
    return in_control_types(type);
}

bool valid_key(long long key) {
    int series = 0, code = 0;
    return key >= 0 && key <= static_cast<long long>((15 << 15) | 32767) && t98_key_split(key, &series, &code) == 0;
}

std::string two(int n) { char b[16]; std::snprintf(b, sizeof b, "%02d", n); return b; }
}  // namespace

bool valid_secret_key(long long key) { return valid_key(key); }

std::string py_dumps(const json& value) { std::string out; dumps_into(out, value); return out; }

struct CallRecording::Impl {
    HANDLE raw = INVALID_HANDLE_VALUE, edu = INVALID_HANDLE_VALUE, wav = INVALID_HANDLE_VALUE;
    void* raw_file = nullptr;
    void* edu_file = nullptr;
    void* wav_file = nullptr;
    bool wav_open = false, wav_finished = false;
};

CallRecording::CallRecording(const std::string& data_dir, const VoiceBurst& first, long long frequency, double now, const RecordingPolicy& policy, const std::string& id_suffix)
    : impl_(new Impl) {
    json empty = json::object();
    const json& quality = first.quality ? *first.quality : empty;
    voice_codec_ = quality.contains("codec") && quality["codec"].is_string() ? quality["codec"].get<std::string>() : "ambe2";
    // datetime.fromtimestamp(now): local time, microseconds rounded half-even
    double whole = std::floor(now);
    long long microseconds = static_cast<long long>(std::nearbyint((now - whole) * 1e6));
    std::time_t seconds = static_cast<std::time_t>(whole);
    if (microseconds >= 1000000) { ++seconds; microseconds -= 1000000; }
    std::tm local{};
    localtime_s(&local, &seconds);
    char stamp[32], day_text[16];
    std::strftime(stamp, sizeof stamp, "%Y%m%d_%H%M%S", &local);
    std::strftime(day_text, sizeof day_text, "%Y-%m-%d", &local);
    char us[16];
    std::snprintf(us, sizeof us, "%06lld", microseconds);
    std::string base = std::string(stamp) + "_" + us + "_ch" + two(first.channel_id) + "_" + std::to_string(frequency) + "_" + id_suffix;
    if (voice_codec_ == "ralcwi") base += "_ralcwi";
    else if (voice_codec_ == "tokuder") base += "_tokuder";
    root_ = P(data_dir);
    minimum_samples_ = ceil_samples(policy.min_duration_seconds);
    min_crc_percent_ = policy.min_crc_percent;
    record_frame_bits_ = policy.record_frame_bits;
    started_ = now;
    frequency_ = frequency;
    last_at_ = now;
    std::memset(header_, 0, sizeof header_);
    std::memcpy(header_, "T98RAW03", 8);
    const long long frequency_value = frequency, millis = static_cast<long long>(now * 1000);
    std::memcpy(header_ + 8, &frequency_value, 8);
    std::memcpy(header_ + 16, &millis, 8);
    const std::uint32_t four = 4, nine = 9;
    std::memcpy(header_ + 24, &four, 4);
    std::memcpy(header_ + 28, &nine, 4);
    if (voice_codec_ == "ralcwi") header_[kCodecOffset] = 1;
    else if (voice_codec_ == "tokuder") header_[kCodecOffset] = 2;
    // A RALCWI call gets a WAV only when the recording decodes it (ralcwi_decode); the test synthesis is not available here.
    has_wav_ = voice_codec_ != "ralcwi" || policy.ralcwi_decode;
    if (voice_codec_ == "ralcwi") {
        if (policy.ralcwi_decode) ralcwi_ = std::make_unique<RalcwiCallPlayback>(policy.ralcwi_models);
        else if (policy.ralcwi_audio) ralcwi_error_ = "試験合成はC++版で未対応です";
    }
    const bool filtered = minimum_samples_ || min_crc_percent_;
    if (filtered) pending_dir_ = root_ / ".pending" / P(base);
    final_paths_[0] = root_ / "raw" / day_text / P(base + ".t98raw");
    final_paths_[1] = root_ / "edu" / day_text / P(base + ".jsonl");
    final_paths_[2] = root_ / "rec" / day_text / P(base + "_live.wav");
    std::error_code ec;
    for (const char* kind : {"raw", "rec", "edu"}) fs::create_directories(root_ / kind / day_text, ec);
    if (filtered) {
        fs::create_directories(pending_dir_.parent_path(), ec);
        if (!fs::create_directory(pending_dir_, ec) || ec) throw std::runtime_error("cannot create " + U(pending_dir_));
    }
    path_ = filtered ? pending_dir_ / final_paths_[0].filename() : final_paths_[0];
    edu_path_ = filtered ? pending_dir_ / final_paths_[1].filename() : final_paths_[1];
    wav_path_ = filtered ? pending_dir_ / final_paths_[2].filename() : final_paths_[2];
    auto create = [&](const fs::path& path, HANDLE& handle, void*& native) {
        handle = CreateFileW(path.c_str(), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (handle == INVALID_HANDLE_VALUE) throw std::runtime_error("cannot create " + U(path));
        created_.push_back(path);
        native = listening_dsp_file_create(handle);
        if (!native) throw std::runtime_error("cannot wrap " + U(path));
    };
    try {
        create(path_, impl_->raw, impl_->raw_file);
        if (listening_dsp_file_write(impl_->raw_file, header_, kHeaderSize)) throw std::runtime_error("cannot write " + U(path_));
        create(edu_path_, impl_->edu, impl_->edu_file);
        if (has_wav_) { create(wav_path_, impl_->wav, impl_->wav_file); impl_->wav_open = true; }
    } catch (...) {
        close(true);
        throw;
    }
}

CallRecording::~CallRecording() {
    try { close(true); } catch (...) {}
    delete impl_;
}

json CallRecording::note_sync(const json& entries) {
    auto& target = first_row_ ? sync_first_ : sync_later_;
    for (const auto& e : entries) target.push_back(e);
    return entries;
}

void CallRecording::write(const VoiceBurst& packet, const std::vector<std::int16_t>& pcm, double now, long long key, std::optional<long long> session_id, const json* options, bool control_confirmed) {
    if (packet.payload_format != kVoiceFormatRaw3600 || packet.payload.size() != 36) return;
    json q = packet.quality ? *packet.quality : json::object();
    long long lost = 0;
    std::vector<std::int16_t> decoded;
    const std::vector<std::int16_t>* wav_pcm = &pcm;
    if (voice_codec_ == "ralcwi") {
        const auto missed = q.find("missed");
        if (frames_ && missed != q.end() && missed->is_number_integer() && missed->get<long long>() > 0) lost = std::min<long long>(missed->get<long long>(), 25);
        if (ralcwi_) {
            json native = options && options->is_object() ? *options : json::object();
            native["ralcwi_decode"] = true;
            native["speaker_agc"] = false;
            native["fill_lost_frames"] = true;
            RalcwiOutput out = ralcwi_->decode(packet, native);
            decoded = std::move(out.pcm);
            wav_pcm = &decoded;
            q["playback"] = json{{"actions", out.actions}, {"reason", out.reason}, {"scope", "packet_model"}, {"source", "ralcwi_decoder"}, {"decoder", out.metadata}};
        } else {
            // No per-subframe synthesis actions are available: the radio's independently captured WAV is not described as muted by the software decoder.
            json playback = q.contains("playback") && q["playback"].is_object() ? q["playback"] : json::object();
            playback["actions"] = json::array();
            playback["scope"] = "saved_pcm";
            playback["source"] = "none";
            if (!ralcwi_error_.empty()) playback["error"] = ralcwi_error_;
            q["playback"] = playback;
        }
    }
    if (session_id) secret_session_id_ = session_id;
    if (key && valid_key(key)) decryption_key_ = key;
    if (!frames_ && options) repair_options_ = *options;
    const auto playback = q.find("playback");
    if (playback != q.end() && playback->is_object()) {
        const json reason = get_or(*playback, "reason", nullptr);
        key_waited_ = key_waited_ || (reason.is_string() && (reason == "Key required" || reason == "Call state pending"));
    }
    std::string csm;
    if (const auto it = q.find("csm"); it != q.end()) csm = it->is_string() ? it->get<std::string>() : it->dump();
    csm = csm.substr(0, 15);
    if (!csm.empty()) { std::memset(header_ + 32, 0, 16); std::memcpy(header_ + 32, csm.data(), csm.size()); }
    if (trusted_control(q) && control_confirmed) {
        header_[48] = packet.call_stat == 1 ? 2 : 1;
        if (!user_code_) {
            const json sacch = q.contains("sacch") && q["sacch"].is_object() ? q["sacch"] : json::object();
            if (sacch.contains("UserCode") && sacch["UserCode"].is_number_integer()) user_code_ = sacch["UserCode"].get<long long>();
        }
    }
    if (listening_dsp_raw_append(impl_->raw_file, header_, kHeaderSize, reinterpret_cast<const std::uint8_t*>(packet.payload.data()), packet.payload.size())) throw std::runtime_error("cannot write " + U(path_));
    const json sacch = q.contains("sacch") && q["sacch"].is_object() ? q["sacch"] : json::object();
    json row = json::object();
    row["type"] = "frame";
    row["F"] = 1;
    row["seq"] = packet.sequence;
    {
        long long missed = 0;
        if (const auto it = q.find("missed"); it != q.end() && truthy(*it)) { const auto n = audio_options::py_int(*it); missed = n ? *n : 0; }
        row["missed"] = missed;
    }
    row["rich"] = {{"F", 1}, {"parityOK", field(q, "parity_ok", true)}, {"M", field(q, "mode", 3)}};
    json sacch_row = {{"crcOK", field(q, "crc_ok", true)}, {"userCode", get_or(sacch, "UserCode", nullptr)}, {"makerCode", get_or(sacch, "MakerCode", nullptr)}, {"callStat", get_or(sacch, "CallStat", nullptr)}};
    if (sacch.contains("MsgType")) sacch_row["msgType"] = sacch["MsgType"];
    row["sacch"] = sacch_row;
    if (voice_codec_ != "ambe2") { row["codec"] = voice_codec_; row["polarity_inverted"] = truthy(field(q, "polarity_inverted", nullptr)); }
    if (record_frame_bits_)
        for (const char* name : {"frame_rx_hex", "frame_dw_hex"}) {
            const auto it = q.find(name);
            if (it != q.end() && it->is_string() && it->get<std::string>().size() == 96 && it->get<std::string>().find_first_not_of("0123456789abcdefABCDEF") == std::string::npos) row[name] = *it;
        }
    if (const auto it = q.find("soft_fec"); it != q.end() && truthy(*it)) row["soft_fec"] = *it;
    if (const auto it = q.find("soft_bits"); it != q.end() && it->is_string() && it->get<std::string>().size() == 576) row["soft_bits"] = *it;
    {
        const json entries = sync_entries(field(q, "sync", nullptr));
        if (first_row_ || !entries.empty()) row["sync"] = note_sync(entries);
    }
    if (const auto it = q.find("playback"); it != q.end() && it->is_object()) row["playback"] = *it;
    if (const auto it = q.find("recovered"); it != q.end() && truthy(*it)) row["recovered"] = true;
    const std::string line = py_dumps(row) + "\r\n";   // text mode: "\n" becomes the platform's line separator
    if (listening_dsp_file_write(impl_->edu_file, reinterpret_cast<const std::uint8_t*>(line.data()), line.size())) throw std::runtime_error("cannot write " + U(edu_path_));
    first_row_ = false;
    if (has_wav_ && impl_->wav_file) {
        if (listening_dsp_wav_write(impl_->wav_file, reinterpret_cast<const std::uint8_t*>(wav_pcm->data()), wav_pcm->size() * 2)) throw std::runtime_error("cannot write " + U(wav_path_));
    }
    samples_written_ += voice_codec_ == "ralcwi" ? (1 + lost) * 640 : static_cast<long long>(pcm.size());
    ++frames_;
    crc_ok_frames_ += truthy(field(q, "crc_ok", true)) ? 1 : 0;
    last_at_ = now;
}

std::string CallRecording::csm_bytes() const {
    std::string csm;
    for (int i = 32; i < 48 && header_[i]; ++i) csm.push_back(static_cast<char>(header_[i]));
    return csm;
}

void CallRecording::write_sync_summary() {
    std::string csm;
    for (int i = 32; i < 48 && header_[i]; ++i) csm.push_back(static_cast<char>(header_[i]));
    std::vector<json> opening = sync_first_;
    for (const auto& e : sync_later_) if (dict_truthy(e, "lookback")) opening.push_back(e);
    json best = nullptr;
    for (const auto& e : opening) if (dict_truthy(e, "parityOK") && e.contains("errors") && e["errors"].is_number_integer()) { const auto n = e["errors"].get<long long>(); if (best.is_null() || n < best.get<long long>()) best = n; }
    long long mid = 0;
    for (const auto& e : sync_later_) if (dict_truthy(e, "parityOK")) ++mid;
    json record = json::object();
    record["t"] = std::strtod(round_text(started_, 3).c_str(), nullptr);
    record["freq"] = frequency_;
    record["csm"] = csm;
    record["kind"] = classify(opening);
    record["errors"] = best;
    record["mid"] = mid;
    record["mid_csm"] = std::string(classify(sync_later_)) == "csm";
    record["sec"] = std::strtod(round_text(static_cast<double>(samples_written_) / 8000, 2).c_str(), nullptr);
    std::time_t t = static_cast<std::time_t>(std::floor(started_));
    std::tm local{};
    localtime_s(&local, &t);
    char day[16];
    std::strftime(day, sizeof day, "%Y-%m-%d", &local);
    const fs::path log = root_ / "monitor" / (std::string("sync_") + day + ".jsonl");
    std::error_code ec;
    fs::create_directories(log.parent_path(), ec);
    std::ofstream out(log, std::ios::binary | std::ios::app);
    if (out) out << py_dumps(record) << "\r\n";   // text mode "a"
}

void CallRecording::close(bool discard) {
    if (closed_) return;
    closed_ = true;
    if (impl_->wav_file && impl_->wav_open && !impl_->wav_finished) { impl_->wav_finished = true; listening_dsp_wav_finish(impl_->wav_file); }
    for (auto* pair : {&impl_->wav_file, &impl_->edu_file, &impl_->raw_file}) if (*pair) { listening_dsp_file_destroy(*pair); *pair = nullptr; }
    for (HANDLE* h : {&impl_->wav, &impl_->edu, &impl_->raw}) if (*h != INVALID_HANDLE_VALUE) { CloseHandle(*h); *h = INVALID_HANDLE_VALUE; }
    // retention
    std::int32_t keep = 0;
    const bool decided = listening_dsp_record_keep(static_cast<std::uint64_t>(samples_written_), static_cast<std::uint64_t>(minimum_samples_), static_cast<std::uint64_t>(frames_),
                                                   static_cast<std::uint64_t>(crc_ok_frames_), static_cast<std::uint32_t>(min_crc_percent_), discard ? 1 : 0, &keep) == 0;
    kept_ = decided ? keep != 0 : !(discard || samples_written_ < minimum_samples_ || (min_crc_percent_ && crc_ok_frames_ * 100 < static_cast<long long>(min_crc_percent_) * frames_));
    // publication
    const bool publish = kept_ && !pending_dir_.empty();
    std::vector<std::wstring> sources, destinations;
    if (!kept_) { for (const auto& p : created_) sources.push_back(fs::absolute(p).wstring()); }
    else if (publish) {
        const fs::path now_paths[3] = {path_, edu_path_, wav_path_};
        for (int i = 0; i < 3; ++i) if (std::find(created_.begin(), created_.end(), now_paths[i]) != created_.end()) { sources.push_back(fs::absolute(now_paths[i]).wstring()); destinations.push_back(fs::absolute(final_paths_[i]).wstring()); }
    }
    std::vector<const wchar_t*> src, dst;
    for (const auto& s : sources) src.push_back(s.c_str());
    for (const auto& d : destinations) dst.push_back(d.c_str());
    const std::wstring pending = pending_dir_.empty() ? std::wstring() : fs::absolute(pending_dir_).wstring();
    std::uint32_t completed = 0;
    const std::uint32_t error = listening_dsp_record_finalize(src.data(), dst.data(), static_cast<std::uint32_t>(sources.size()), publish ? 1 : 0, pending_dir_.empty() ? nullptr : pending.c_str(), 20, 50, &completed);
    if (publish && completed == sources.size()) { path_ = final_paths_[0]; edu_path_ = final_paths_[1]; wav_path_ = final_paths_[2]; }
    if (error) throw std::runtime_error("finalizing " + U(path_) + " failed (Win32 " + std::to_string(error) + ")");
    if (kept_ && !first_row_) write_sync_summary();
}

}  // namespace audio
}  // namespace t98
