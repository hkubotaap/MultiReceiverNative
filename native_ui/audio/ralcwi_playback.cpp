/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "ralcwi_playback.hpp"

#include <algorithm>
#include <cstdlib>
#include <filesystem>

#include "recording_manager.hpp"   // trusted_voice_control

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;

namespace {
constexpr int kMaxGapPackets = 25;
constexpr double kCallGapSeconds = 2.0;
const char* const kLabel = "ニューラルボコーダv6 (RALCWI AI)";

std::string env(const char* name) {
    char* value = nullptr;
    std::size_t size = 0;
    std::string out;
    if (_dupenv_s(&value, &size, name) == 0 && value) out = value;
    free(value);
    return out;
}

// Python's value == number for a JSON number or bool (True == 1)
bool equals(const json* value, long long number) {
    if (!value) return false;
    if (value->is_boolean()) return static_cast<long long>(value->get<bool>()) == number;
    return value->is_number() && value->get<double>() == static_cast<double>(number);
}
const json* field(const json& object, const char* key) {
    if (!object.is_object()) return nullptr;
    const auto it = object.find(key);
    return it == object.end() ? nullptr : &*it;
}
bool truthy(const json* value, bool missing) {   // Python truthiness of q.get(key, default)
    if (!value) return missing;
    if (value->is_null()) return false;
    if (value->is_boolean()) return value->get<bool>();
    if (value->is_number()) return value->get<double>() != 0;
    if (value->is_string()) return !value->get<std::string>().empty();
    return !value->empty();
}
bool is_true(const json* value) { return value && value->is_boolean() && value->get<bool>(); }

// core.analysis.ralcwi_recording.privacy_control for the live packet: true for the DJ-DP10's maker 101 secondary control signature
bool secondary_secret_hint(const json& quality) {
    const json empty = json::object();
    const json* sacch = field(quality, "sacch");
    const json& control = sacch && sacch->is_object() ? *sacch : empty;
    if (!is_true(field(quality, "parity_ok")) || !equals(field(quality, "mode"), 3) || !is_true(field(quality, "crc_ok"))) return false;
    if (!equals(field(control, "MsgType"), 10) || !equals(field(control, "CallStat"), 0) || !equals(field(control, "UserCode"), 0)) return false;
    return equals(field(control, "MakerCode"), 101);
}

std::string station_of(const json& quality) {
    const json* csm = field(quality, "csm");
    if (!csm || !truthy(csm, false)) return "";
    return csm->is_string() ? csm->get<std::string>() : csm->dump();
}

std::optional<std::vector<float>> unpack_soft_bits(const std::string& hex, size_t count) {
    if (hex.size() != count * 2) return std::nullopt;
    std::vector<float> out(count);
    for (size_t i = 0; i < count; ++i) {
        const auto digit = [&](char c) { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1; };
        const int hi = digit(hex[2 * i]), lo = digit(hex[2 * i + 1]);
        if (hi < 0 || lo < 0) return std::nullopt;
        out[i] = static_cast<float>(static_cast<std::int8_t>(hi * 16 + lo)) / 16.0f;   // SOFT_BITS_SCALE
    }
    return out;
}

std::vector<std::string> mute_actions(const char* name) { return std::vector<std::string>(4, name); }
}  // namespace

RalcwiModels::RalcwiModels(const std::string& repo_root) : root_(repo_root) {}
RalcwiModels::~RalcwiModels() { if (thread_.joinable()) thread_.join(); }

std::string RalcwiModels::error() const { std::lock_guard<std::mutex> lock(mutex_); return error_; }

void RalcwiModels::start() {
    State expected = State::Idle;
    if (!state_.compare_exchange_strong(expected, State::Loading)) return;
    thread_ = std::thread([this] { load(); });
}

void RalcwiModels::load() {
    try {
        namespace fs = std::filesystem;
        const fs::path root = fs::u8path(root_);
        const std::string dll_override = env("STD_T98_ONNXRUNTIME_DLL"), dir_override = env("STD_T98_RALCWI_ONNX_DIR");
        const fs::path dll = dll_override.empty() ? root / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll" : fs::u8path(dll_override);
        const fs::path dir = dir_override.empty() ? root / "vocoders" / "ralcwi_ai" / "tmp" / "wave_release_ja_v6" : fs::u8path(dir_override);
        for (const fs::path& needed : {dll, dir / "ralcwi_packet.onnx", dir / "ralcwi_layout.json"})
            if (!fs::exists(needed)) throw std::runtime_error("missing " + needed.u8string());
        auto layout = std::make_unique<RalcwiLayout>(RalcwiLayout::load((dir / "ralcwi_layout.json").wstring()));
        auto vocoder = std::make_unique<NeuralVocoder>(dll.wstring(), (dir / "ralcwi_packet.onnx").wstring());
        layout_ = std::move(layout);
        corrector_ = std::make_unique<RalcwiCorrector>(*layout_);
        vocoder_ = std::move(vocoder);
        state_ = State::Ready;
    } catch (const std::exception& e) {
        { std::lock_guard<std::mutex> lock(mutex_); error_ = e.what(); }
        state_ = State::Failed;
    }
}

RalcwiOutput RalcwiLive::feed(const VoiceBurst& packet, const json& options, double now) {
    const json empty = json::object();
    const json& quality = packet.quality ? *packet.quality : empty;
    const std::string station = station_of(quality);
    const auto found = calls_.find(packet.channel_id);
    Call* call = found == calls_.end() ? nullptr : &found->second;
    const bool changed = call && trusted_voice_control(quality) && call->playback.secret().has_value() && *call->playback.secret() != (packet.call_stat == 1);
    bool created = false;
    if (!call || now - call->last_seen > kCallGapSeconds || changed || (!station.empty() && !call->station.empty() && station != call->station)) {
        calls_.erase(packet.channel_id);
        call = &calls_.emplace(packet.channel_id, Call(models_)).first->second;
        created = true;
    }
    call->last_seen = now;
    if (!station.empty()) call->station = station;
    RalcwiOutput out = call->playback.decode(packet, options);
    out.new_call = created;
    return out;
}

RalcwiOutput RalcwiCallPlayback::decode(const VoiceBurst& packet, const json& options) {
    const json empty = json::object();
    const json& q = packet.quality ? *packet.quality : empty;
    const bool first = seen_ == 0;
    ++seen_;
    const json* missed_value = field(q, "missed");
    long long missed = 0;
    bool valid_missed = true;
    if (missed_value) {
        if (missed_value->is_number_integer() && !missed_value->is_boolean()) { missed = missed_value->get<long long>(); valid_missed = missed >= 0; }
        else valid_missed = false;
    }
    long long gap = valid_missed && !first ? std::min<long long>(missed, kMaxGapPackets) : 0;
    const auto fill = options.find("fill_lost_frames");
    if (fill != options.end() && !truthy(&*fill, true)) gap = 0;
    if (trusted_voice_control(q)) secret_ = packet.call_stat == 1;
    secondary_secret_ = secondary_secret_ || secondary_secret_hint(q);

    // ralcwi_metadata for a packet no decoder handled (a boundary) or that failed
    const auto silent = [&](const std::string& reason, const char* action, const char* error = nullptr) {
        RalcwiOutput out{std::vector<std::int16_t>(static_cast<size_t>((1 + gap) * 640), 0), reason, mute_actions(action)};
        out.metadata = json::object();
        out.metadata["codec"] = "ralcwi";
        if (error) out.metadata["error"] = error;
        out.metadata["compatible_speech_decoder"] = false;
        out.metadata["hardware_evaluation"] = "on_hold";
        if (!error) out.metadata["reason"] = reason;
        return out;
    };
    const auto drop = [&] { decoder_.reset(); };

    const json* decode_option = field(options, "ralcwi_decode");
    const bool enabled = !(decode_option && decode_option->is_boolean()) || decode_option->get<bool>();
    const json* parity = field(q, "parity_ok");
    const json* mode = field(q, "mode");
    std::string reason;
    if (!enabled) reason = "RALCWI（再生OFF）";
    else if (secret_.value_or(false) || secondary_secret_) reason = "RALCWI（秘話未対応）";
    else if (!secret_.has_value()) reason = "RALCWI（通話識別待ち）";
    else if (truthy(parity, true) && !(mode ? equals(mode, 3) : true)) reason = equals(mode, 0) ? "Data" : "RALCWI（音声・データ混在は未対応）";
    if (!reason.empty()) {   // a privacy/data boundary: pending plaintext and concealment are discarded
        drop();
        return silent(reason, "FORCED_MUTE");
    }

    const auto unavailable = [&](const std::string& why) {
        drop();
        return silent("RALCWI（デコーダー利用不可）: " + why, "UNAVAILABLE", why.c_str());
    };
    if (!valid_missed) return unavailable("RALCWIの欠落情報が不正です");
    if (packet.payload_format != kVoiceFormatRaw3600 || packet.payload.size() != 36) return unavailable("RALCWIの受信ペイロード形式が不正です");
    const bool starting = !decoder_;
    if (starting) {
        const json* live = field(options, "ralcwi_ai_live");
        const bool live_enabled = env("DCR_RALCWI_AI_LIVE") != "0" && env("DCR_RALCWI_AI") != "0" && (!live || is_true(live));
        if (!live_enabled) return unavailable("試験合成はC++版で未対応です");
        if (!models_) return unavailable("ニューラルボコーダーを読み込めません");
        models_->start();
        if (models_->state() == RalcwiModels::State::Failed) return unavailable(models_->error());
        if (models_->state() != RalcwiModels::State::Ready) {
            RalcwiOutput out = silent("RALCWI（ニューラルボコーダー準備中）", "UNAVAILABLE");
            return out;
        }
        RalcwiLiveCall::Options o;
        const json* fec = field(options, "ralcwi_fec");
        if (!fec || is_true(fec)) o.corrector = &models_->corrector();
        const json* soft_option = field(options, "ralcwi_soft_fec");
        o.soft_fec = is_true(soft_option) && o.corrector;
        const json* gate = field(options, "ralcwi_silence_gate");
        o.gate = !(gate && gate->is_boolean() && !gate->get<bool>());
        decoder_ = std::make_unique<RalcwiLiveCall>(models_->vocoder(), models_->layout(), o);
    }
    try {
        std::optional<std::vector<float>> soft;
        const json* soft_bits = field(q, "soft_bits");
        if (truthy(field(options, "ralcwi_soft_fec"), false) && truthy(soft_bits, false) && soft_bits->is_string())
            soft = unpack_soft_bits(soft_bits->get<std::string>(), 288);
        std::vector<std::int16_t> pcm = decoder_->feed(reinterpret_cast<const std::uint8_t*>(packet.payload.data()), static_cast<int>(gap), soft ? soft->data() : nullptr);
        if (starting && gap) pcm.insert(pcm.begin(), static_cast<size_t>(gap) * 640, 0);
        RalcwiOutput out;
        const auto& all = decoder_->last_actions();
        for (size_t i = all.size() >= 4 ? all.size() - 4 : 0; i < all.size(); ++i)
            out.actions.push_back(all[i] == RalcwiNeuralCall::Action::Concealed ? "CONCEALED" : "RESEARCH_VOICE");
        out.reason = kLabel;
        if (pcm.empty()) out.reason += "・先読み中";
        out.metadata = decoder_->metadata();
        const json* agc = field(options, "speaker_agc");
        if (!agc || truthy(agc, true)) pcm = agc_.process(pcm, agc_params(options));
        out.pcm = std::move(pcm);
        return out;
    } catch (const std::exception& e) {
        return unavailable(e.what());
    }
}

void RalcwiLive::idle(double now) {
    for (auto it = calls_.begin(); it != calls_.end();) {
        if (now - it->second.last_seen > kCallGapSeconds) it = calls_.erase(it); else ++it;
    }
}

}  // namespace audio
}  // namespace t98
