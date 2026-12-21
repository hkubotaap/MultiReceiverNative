/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "channel_pipeline.hpp"

#include <windows.h>

#include <algorithm>
#include <filesystem>

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;

namespace {
constexpr double kInitialSpeechAgcGain = 3.2;
constexpr double kRecoveredSameCallSeconds = 1.1;
constexpr long long kMaxFilledFrames = 12;
constexpr double kCallGapSeconds = 2.0;

bool truthy_option(const json& options, const char* key, bool fallback) {
    const auto it = options.find(key);
    if (it == options.end()) return fallback;
    if (it->is_boolean()) return it->get<bool>();
    if (it->is_number()) return it->get<double>() != 0;
    if (it->is_string()) return !it->get<std::string>().empty();
    if (it->is_null()) return false;
    return !it->empty();
}

// is_excluded_channel: the channel's frequency is on the excluded list
bool excluded_channel(const json& options, int channel) {
    const auto excluded = options.find("excluded_frequencies");
    if (excluded == options.end() || !excluded->is_array() || excluded->empty()) return false;
    const auto freqs = options.value("frequencies", json::object());
    const auto f = freqs.find(std::to_string(channel));
    if (!freqs.is_object() || f == freqs.end() || !f->is_number()) return false;
    const long long value = static_cast<long long>(f->get<double>());
    for (const auto& e : *excluded) if (e.is_number() && static_cast<long long>(e.get<double>()) == value) return true;
    return false;
}

std::string codec_of(const json& quality) { const auto it = quality.find("codec"); return it != quality.end() && it->is_string() ? it->get<std::string>() : "ambe2"; }
long long missed_of(const json& quality) {
    const auto it = quality.find("missed");
    if (it == quality.end() || it->is_null()) return 0;
    if (it->is_number()) return static_cast<long long>(it->get<double>());
    if (it->is_boolean()) return it->get<bool>() ? 1 : 0;
    return 0;
}

// the RF backend's time stamp is Python's time.monotonic_ns (GetTickCount64 in nanoseconds)
void note_delivery(const ChannelPipelineSinks& sinks, const json& quality) {
    if (!sinks.delivery) return;
    const auto it = quality.find("rf_ns");
    if (it == quality.end() || !it->is_number_integer()) return;
    sinks.delivery((static_cast<double>(GetTickCount64()) * 1e6 - it->get<double>()) / 1e9);
}
std::optional<double> rf_gap_of(const json& quality) {
    const auto it = quality.find("rf_gap_ms");
    return it != quality.end() && it->is_number() ? std::optional<double>(it->get<double>() / 1000) : std::nullopt;
}
}  // namespace

namespace {
std::string repo_root_of(const std::string& app_root) { return std::filesystem::u8path(app_root).parent_path().u8string(); }
}  // namespace

ChannelPipeline::ChannelPipeline(LiveMixer& mixer, const ServiceSettings& settings, ChannelPipelineSinks sinks)
    : mixer_(mixer), settings_(settings), sinks_(std::move(sinks)), ralcwi_models_(repo_root_of(settings.app_root())), ralcwi_(ralcwi_models_), tokuder_(repo_root_of(settings.app_root())) {}

// core/audio/recovery.gate_recovered
bool ChannelPipeline::gate_recovered(VoiceBurst& packet, const json& options, double now) {
    const int channel = packet.channel_id;
    json empty = json::object();
    json quality = packet.quality ? *packet.quality : empty;
    const auto recovered = quality.find("recovered");
    if (recovered != quality.end() && recovered->is_boolean() ? recovered->get<bool>() : (recovered != quality.end() && recovered->is_number() && recovered->get<double>() != 0)) {
        if (truthy_option(options, "flywheel_recovery", true)) return true;
        auto& entry = unplayed_[channel];
        entry = {entry.first + 1 + missed_of(quality), now};
        return false;
    }
    const auto it = unplayed_.find(channel);
    if (it != unplayed_.end()) {
        const auto [slots, at] = it->second;
        unplayed_.erase(it);
        if (now - at <= kRecoveredSameCallSeconds) {
            quality["missed"] = std::min<long long>(kMaxFilledFrames, missed_of(quality) + slots);
            packet.quality = quality;
        }
    }
    return true;
}

void ChannelPipeline::publish_every_second(int channel, double now, const json& payload) {
    double& last = last_publish_[channel];
    if (now - last < 1.0) return;
    if (sinks_.status) sinks_.status(channel, payload);
    last = now;
}

void ChannelPipeline::unsupported(const VoiceBurst& packet, const json& options, double now, const std::string& reason) {
    if (sinks_.record) {
        RecordingItem item;
        item.packet = packet;
        json quality = packet.quality ? *packet.quality : json::object();
        quality["playback"] = json{{"actions", json::array({"UNAVAILABLE", "UNAVAILABLE", "UNAVAILABLE", "UNAVAILABLE"})}, {"reason", reason}};
        item.packet.quality = quality;
        item.pcm.assign(640, 0);
        item.options = options;
        item.now = now;
        sinks_.record(item);
    }
    publish_every_second(packet.channel_id, now, json{{"event", "channel_state"}, {"audio_status", reason}, {"secret_status", "Idle"}, {"secret_key", 0}});
}

void ChannelPipeline::secret_result(const SecretResult& result) {
    if (sinks_.note_key) sinks_.note_key(result.channel_id, result.session_id, result.resolved_key);
    if (const auto replay = replay_sessions_.find({result.channel_id, result.session_id}); replay != replay_sessions_.end()) {
        replay->second->pending_search = false;
        if (result.resolved_key > 0) { replay->second->set_key(result.resolved_key); mixer_.enqueue_secret(replay->second); }
    }
    const auto found = secret_states_.find(result.channel_id);
    if (found == secret_states_.end() || found->second.session_id != result.session_id) return;
    SecretChannelState& state = found->second;
    state.pending_request = false;
    if (result.resolved_key > 0) state.active_key = result.resolved_key;
    if (sinks_.status)
        sinks_.status(result.channel_id, json{{"event", "channel_state"}, {"audio_status", result.resolved_key > 0 ? "Replaying from start" : "Key required"},
                                              {"secret_status", secret_result_label(result.result_source)}, {"secret_key", state.active_key}});
}

void ChannelPipeline::idle(double now) {
    ralcwi_.idle(now);
    for (auto& [channel, replay] : secret_replays_) {   // a call silent for 2 s has ended: its history plays out
        const auto call = calls_.find(channel);
        if (call != calls_.end() && now - call->second.last_burst > kCallGapSeconds) replay->finish();
    }
    for (auto it = replay_sessions_.begin(); it != replay_sessions_.end();) it = it->second->closed ? replay_sessions_.erase(it) : std::next(it);
    const json& options = settings_.values();
    for (auto& [channel, pcm] : tokuder_.idle(now)) {
        if (!truthy_option(options, "voice_output", true) || excluded_channel(options, channel)) continue;
        const auto out = tokuder_.upsample(channel, pcm, truthy_option(options, "hq_resampler", true));
        if (!out.empty()) mixer_.enqueue(channel, std::string(reinterpret_cast<const char*>(out.data()), out.size() * 2), false, now);
    }
}

// LiveTokuder.feed and the service loop's TOKUDER branch: STD-T99 frames never see the AMBE FEC, the key search or the descrambling
void ChannelPipeline::tokuder_burst(const VoiceBurst& incoming, const json& options, double now) {
    const int channel = incoming.channel_id;
    VoiceBurst packet = incoming;
    json quality = packet.quality ? *packet.quality : json::object();
    quality["codec"] = "tokuder";
    packet.quality = quality;
    calls_.erase(channel);
    ralcwi_.forget(channel);
    ralcwi_upsamplers_.erase(channel);
    const LiveTokuder::Fed fed = tokuder_.feed(packet, now);
    for (const auto& item : tokuder_.call_quality(channel).items()) quality[item.key()] = item.value();
    packet.quality = quality;
    if (!fed.pcm.empty() && truthy_option(options, "voice_output", true)) {
        if (sinks_.arrival) sinks_.arrival(channel, missed_of(quality), mixer_.in_buffer(channel), std::nullopt);
        const auto out = tokuder_.upsample(channel, fed.pcm, truthy_option(options, "hq_resampler", true));
        if (!out.empty()) mixer_.enqueue(channel, std::string(reinterpret_cast<const char*>(out.data()), out.size() * 2), false, now);
    }
    if (sinks_.record) {
        RecordingItem item;
        item.packet = packet;
        json q = quality;
        q["playback"] = json{{"actions", json::array({"VOICE", "VOICE", "VOICE", "VOICE"})}, {"reason", fed.status}};
        item.packet.quality = q;
        item.pcm = fed.pcm;
        item.options = options;
        item.now = now;
        sinks_.record(item);
    }
    publish_every_second(channel, now, json{{"event", "channel_state"}, {"audio_status", fed.pcm.empty() ? fed.status : std::string("Playing")}, {"secret_status", "Idle"}, {"secret_key", 0}});
}

// LiveRalcwi.feed and the service loop's RALCWI branch: decode, record, play (a RALCWI burst never enters the AMBE path)
void ChannelPipeline::ralcwi_burst(const VoiceBurst& packet, const json& options, double now) {
    const int channel = packet.channel_id;
    calls_.erase(channel);
    const auto decode = options.find("ralcwi_decode");
    if (decode != options.end() && decode->is_boolean() && !decode->get<bool>()) { ralcwi_.forget(channel); ralcwi_upsamplers_.erase(channel); unsupported(packet, options, now, "RALCWI（再生OFF）"); return; }
    RalcwiOutput out = ralcwi_.feed(packet, options, now);
    if (out.new_call) ralcwi_upsamplers_.erase(channel);
    if (sinks_.record) {
        RecordingItem item;
        item.packet = packet;
        json quality = packet.quality ? *packet.quality : json::object();
        quality["playback"] = json{{"actions", out.actions}, {"reason", out.reason}};
        item.packet.quality = quality;
        item.pcm = out.pcm;
        item.options = options;
        item.now = now;
        sinks_.record(item);
    }
    if (!out.pcm.empty() && truthy_option(options, "voice_output", true)) {
        if (sinks_.arrival) sinks_.arrival(channel, missed_of(packet.quality ? *packet.quality : json::object()), mixer_.in_buffer(channel), std::nullopt);
        const auto pcm_out = ralcwi_upsamplers_[channel].upsample(out.pcm, truthy_option(options, "hq_resampler", true));
        if (!pcm_out.empty()) mixer_.enqueue(channel, std::string(reinterpret_cast<const char*>(pcm_out.data()), pcm_out.size() * 2), false, now);
    }
    publish_every_second(channel, now, json{{"event", "channel_state"}, {"audio_status", out.reason}, {"secret_status", "Idle"}, {"secret_key", 0}});
}

void ChannelPipeline::burst(const VoiceBurst& incoming, const json& options, double now) {
    VoiceBurst packet = incoming;
    const json empty = json::object();
    note_delivery(sinks_, packet.quality ? *packet.quality : empty);
    if (!gate_recovered(packet, options, now)) return;
    const int channel = packet.channel_id;
    // excluded frequencies are neither played, recorded nor sent for key search
    if (excluded_channel(options, channel)) {
        ralcwi_.forget(channel); ralcwi_upsamplers_.erase(channel); tokuder_.forget(channel);
        publish_every_second(channel, now, json{{"event", "channel_state"}, {"audio_status", "Excluded"}});
        return;
    }
    const json& quality = packet.quality ? *packet.quality : empty;
    const std::string codec = codec_of(quality);
    const auto channel_codecs = options.find("channel_codecs");
    const bool tokuder = channel_codecs != options.end() && channel_codecs->is_object() && channel_codecs->contains(std::to_string(channel)) && (*channel_codecs)[std::to_string(channel)] == "tokuder";
    if (tokuder) { tokuder_burst(packet, options, now); return; }
    tokuder_.forget(channel);
    auto existing = calls_.find(channel);
    if (codec != "ambe2" && existing != calls_.end() && now - existing->second.last_burst <= kCallGapSeconds && !changes_.observe({channel, "codec"}, json("ambe2"), json(codec))) return;   // one burst of another codec inside a call
    if (codec == "ralcwi") { ralcwi_burst(packet, options, now); return; }
    if (codec != "ambe2") { calls_.erase(channel); ralcwi_.forget(channel); ralcwi_upsamplers_.erase(channel); unsupported(packet, options, now, "未対応のコーデック"); return; }
    ralcwi_.forget(channel); ralcwi_upsamplers_.erase(channel);
    changes_.observe({channel, "codec"}, json("ambe2"), json("ambe2"));   // an AMBE+2 burst ends a codec doubt

    // the call: a new decoder after a gap, a change of station, mode or user
    const std::string station = [&] { const auto it = quality.find("csm"); std::string s = it == quality.end() ? "" : (it->is_string() ? it->get<std::string>() : it->dump()); return s; }();
    const bool trusted = trusted_voice_control(quality);
    SecretChannelState& secret_state = secret_states_[channel];
    Call* call = existing == calls_.end() ? nullptr : &existing->second;
    const bool station_changed = call && !station.empty() && !call->station.empty() && station != call->station;
    const auto user = trusted_user_code(quality, trusted);
    bool mode_changed = false, user_changed = false;
    if (call) {
        const auto secret = call->decoder->secret();
        mode_changed = changes_.observe({channel, "mode"}, secret ? std::optional<json>(json(*secret)) : std::nullopt, trusted ? std::optional<json>(json(packet.call_stat == 1)) : std::nullopt);
        user_changed = changes_.observe({channel, "uc"}, call->user ? std::optional<json>(json(*call->user)) : std::nullopt, user ? std::optional<json>(json(*user)) : std::nullopt);
    }
    if (!call || now - call->last_burst > kCallGapSeconds || station_changed || mode_changed || user_changed) {
        mixer_.finish_channel(channel);
        double agc_gain = kInitialSpeechAgcGain;
        if (call) { double gain = 0, env = 0, fast = 0; call->decoder->agc(gain, env, fast); agc_gain = gain; call->decoder->close_codec(); }
        changes_.reset(channel);
        Call fresh;
        fresh.decoder = std::make_unique<AmbeCall>(agc_gain);
        fresh.last_burst = now;
        fresh.station = station;
        calls_[channel] = std::move(fresh);
        call = &calls_[channel];
        secret_state.stop();
        ++secret_state.session_id;
        secret_state.active_key = 0;
        if (const auto previous_replay = secret_replays_.find(channel); previous_replay != secret_replays_.end()) previous_replay->second->finish();
        secret_replays_[channel] = std::make_shared<SecretReplayCall>(channel, secret_state.session_id, agc_gain);
        if (sinks_.status) sinks_.status(channel, json{{"event", "channel_state"}, {"audio_status", "Decoder Ready"}});
    }
    if (!station.empty()) call->station = station;
    if (user && !call->user) call->user = user;
    if (now - call->last_burst > 0.3) call->decoder->new_segment();
    call->last_burst = now;
    if (trusted && !changes_.deviating({channel, "mode"})) call->decoder->set_secret(packet.call_stat == 1);
    const bool is_secret = call->decoder->secret().value_or(false);
    const int manual_key = settings_.key_for(quality, channel);

    // the call's history for the speaker: kept from its start while it is secret or not yet known, played once its key is known
    std::shared_ptr<SecretReplayCall> replay = secret_replays_[channel];
    const bool voice_output = truthy_option(options, "voice_output", true);
    if (!replay) {   // a call that began before the replay existed cannot happen here; keep the invariant
        replay = secret_replays_[channel] = std::make_shared<SecretReplayCall>(channel, secret_state.session_id, 1.0);
    }
    if (replay->closed && is_secret && voice_output) {
        double gain = 0, env = 0, fast = 0;
        call->decoder->agc(gain, env, fast);
        replay = secret_replays_[channel] = std::make_shared<SecretReplayCall>(channel, secret_state.session_id, gain);
        replay_sessions_[{channel, secret_state.session_id}] = replay;
    }
    if (call->decoder->secret() == std::optional<bool>(false)) replay->close();
    else if (voice_output) {
        replay->secret = is_secret;
        replay->append(packet, options, now);
        mixer_.enqueue_secret(replay);
    } else replay->close();

    // the secret key search: a session while the call is secret, the window of its good bursts, a request when one is due
    if (is_secret) {
        if (!secret_state.secret_active) {
            secret_state.start();
            replay->session_id = secret_state.session_id;
            replay_sessions_[{channel, secret_state.session_id}] = replay;
            if (sinks_.status) sinks_.status(channel, json{{"event", "channel_state"}, {"audio_status", "Key required"}, {"secret_status", "Collecting"}, {"secret_key", secret_state.active_key}});
        }
        std::string payloads_2450;
        bool fec_good = true;
        const bool have_fec = call->decoder->fec(packet, payloads_2450, fec_good);
        const auto mode = quality.find("mode");
        const bool mode_three = mode == quality.end() || (mode->is_number() && mode->get<double>() == 3);
        const auto missed = quality.find("missed");
        const bool lost = missed != quality.end() && truthy_option(quality, "missed", false);
        const bool search_good = trusted && mode_three && have_fec && fec_good;
        if (!search_good || lost) secret_state.burst_window.clear();
        if (search_good) secret_state.push(payloads_2450);
        if (!manual_key && sinks_.secret_request) {
            if (const auto request = secret_state.request_due(packet, secret_sequence_); request && sinks_.secret_request(*request)) {
                ++secret_sequence_;
                secret_state.sent(packet);
                replay->pending_search = true;
                if (sinks_.status) sinks_.status(channel, json{{"event", "channel_state"}, {"audio_status", secret_state.active_key ? "Replaying from start" : "Key required"}, {"secret_status", "Search Pending"}, {"secret_key", secret_state.active_key}});
            }
        }
    } else if (secret_state.secret_active) {
        secret_state.stop();
        if (sinks_.status) sinks_.status(channel, json{{"event", "channel_state"}, {"audio_status", "Playing"}, {"secret_status", "Idle"}, {"secret_key", secret_state.active_key}});
    }
    const long long key = is_secret ? (manual_key ? manual_key : secret_state.active_key) : 0;
    if (is_secret && key) { replay->set_key(key); mixer_.enqueue_secret(replay); }

    DecodedBurst decoded;
    std::string error;
    if (!call->decoder->takes(packet) || !call->decoder->decode(packet, key, options, decoded, &error)) { unsupported(packet, options, now, "未対応の通話（C++版）"); return; }
    if (sinks_.record) {
        RecordingItem item;
        item.packet = packet;
        json q = packet.quality ? *packet.quality : json::object();
        q["playback"] = json{{"actions", call->decoder->recording_actions()}, {"reason", call->decoder->last_reason()}};
        item.packet.quality = q;
        item.pcm = decoded.pcm;
        item.options = options;
        item.now = now;
        item.key = is_secret ? key : 0;
        item.session_id = secret_state.session_id;
        sinks_.record(item);
    }
    if (is_secret || !call->decoder->secret().has_value()) {
        if (is_secret && replay->ready() && replay->buffered() && sinks_.arrival)   // a key-resolved call's live buffer (without it every burst empties the queue and would read as a dropout)
            sinks_.arrival(channel, missed_of(quality), replay->queued() > 1 || replay->has_output() || mixer_.in_buffer(channel), rf_gap_of(quality));
        // the speaker replay of secret calls is a later step: muted, with the reason on the channel
        json state = {{"event", "channel_state"}, {"audio_status", replay->ready() ? std::string("Replaying from start") : call->decoder->last_reason()}};
        if (is_secret && manual_key) { state["secret_status"] = "Manual Key"; state["secret_key"] = manual_key; }
        publish_every_second(channel, now, state);
        return;
    }
    if (call->decoder->last_reason() == "Data") return;   // data-channel silence must not attenuate the speech mix
    const bool hq = truthy_option(options, "hq_resampler", true);
    if (sinks_.arrival) sinks_.arrival(channel, missed_of(quality), mixer_.in_buffer(channel), rf_gap_of(quality));
    const auto fills = lost_frame_fill(*call->decoder, call->upsampler, quality, options, mixer_.fill_room(channel));
    const auto pcm_out = call->upsampler.upsample(decoded.pcm, hq);
    if (!truthy_option(options, "voice_output", true) || pcm_out.empty()) return;
    const auto bytes = [](const std::vector<std::int16_t>& v) { return std::string(reinterpret_cast<const char*>(v.data()), v.size() * 2); };
    for (const auto& chunk : fills) mixer_.enqueue(channel, bytes(chunk), false, now);
    mixer_.enqueue(channel, bytes(pcm_out), false, now);
    publish_every_second(channel, now, json{{"event", "channel_state"}, {"audio_status", call->decoder->last_reason()}});
}

}  // namespace audio
}  // namespace t98
