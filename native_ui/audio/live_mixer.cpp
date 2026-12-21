/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "live_mixer.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

extern "C" {
#include "listening_dsp.h"
}

namespace t98 {
namespace audio {

namespace {
template <class Table>
typename Table::iterator find_entry(Table& table, int channel) {
    return std::find_if(table.begin(), table.end(), [&](const auto& e) { return e.first == channel; });
}
bool contains(const std::set<int>& s, int channel) { return s.count(channel) > 0; }
}  // namespace

bool LiveMixer::in_buffer(int channel, const std::set<int>& prepared, const std::set<int>& writing) const {
    for (const auto& [ch, state] : channels_) if (ch == channel && state.pending_bytes > 0) return true;
    return contains(writing, channel) || contains(prepared, channel);
}

LiveMixer::ChannelQueue* LiveMixer::find(int channel) {
    for (auto& [c, q] : channels_) if (c == channel) return &q;
    return nullptr;
}

std::optional<EnqueueStats> LiveMixer::enqueue(int channel, const std::string& pcm_in, bool preview, double now) {
    if (pcm_in.empty()) return std::nullopt;
    const long long max_bytes = std::max<long long>(kQueueMaxBytes, (prefill_frames + kQueueHeadroomFrames) * kBurstBytes);
    if (preview) preview_channels_.insert(channel); else preview_channels_.erase(channel);
    bool history = false;   // a stored call of this channel still plays out after a switch back to simultaneous playback
    for (const auto& [c, list] : calls_) if (c == channel) for (const auto& call : list) history = history || !call->is_secret();
    if (playback_mode == "sequential" || history) return enqueue_stored(channel, pcm_in, now);
    std::string pcm = pcm_in;
    if (static_cast<long long>(pcm.size()) > max_bytes) pcm = pcm.substr(pcm.size() - static_cast<std::size_t>(max_bytes));
    ChannelQueue* state = find(channel);
    if (!state) { channels_.emplace_back(channel, ChannelQueue()); state = &channels_.back().second; state->first_enqueue_at = now; }
    state->chunks.push_back(pcm);
    state->pending_bytes += static_cast<long long>(pcm.size());
    state->last_enqueue_at = now;
    EnqueueStats stats;
    while (!state->chunks.empty() && state->pending_bytes > max_bytes) {   // _trim_audio_backlog_with_stats
        const auto dropped = state->chunks.front().size();
        state->chunks.pop_front();
        state->pending_bytes -= static_cast<long long>(dropped);
        stats.dropped_bytes += static_cast<long long>(dropped);
        ++stats.dropped_chunks;
    }
    trim_events_ += static_cast<std::size_t>(stats.dropped_chunks);
    stats.pending_bytes = state->pending_bytes;
    stats.total_pending_bytes = pending_bytes();
    return stats;
}

long long LiveMixer::stored_bytes() const { long long total = 0; for (const auto& [c, list] : calls_) for (const auto& call : list) if (!call->is_secret()) total += call->pending_bytes; return total; }

std::optional<EnqueueStats> LiveMixer::enqueue_stored(int channel, const std::string& pcm, double now) {
    constexpr long long kSequentialMaxBytes = 512LL * 1024 * 1024;
    if (stored_bytes() + static_cast<long long>(pcm.size()) > kSequentialMaxBytes) { sequential_error = "順次再生の保存上限に達しました"; return std::nullopt; }
    CallPtr call;
    if (const auto it = current_.find(channel); it != current_.end()) call = it->second;
    if (!call || call->finished || now - call->last_append_at > kPlaybackCallEndSeconds) {
        if (call) call->finished = true;
        call = std::make_shared<StoredCall>();
        call->channel = channel;
        call->order = call_order_++;
        current_[channel] = call;
        auto it = std::find_if(calls_.begin(), calls_.end(), [&](const auto& e) { return e.first == channel; });
        if (it == calls_.end()) { calls_.emplace_back(channel, std::vector<CallPtr>()); it = std::prev(calls_.end()); }
        it->second.push_back(call);
    }
    if (!call->finished) { call->chunks.push_back(pcm); call->pending_bytes += static_cast<long long>(pcm.size()); call->last_append_at = now; }
    EnqueueStats stats;
    stats.pending_bytes = call->pending_bytes;
    stats.total_pending_bytes = pending_bytes();
    return stats;
}

void LiveMixer::enqueue_secret(const std::shared_ptr<SecretReplayCall>& call) {
    auto it = std::find_if(calls_.begin(), calls_.end(), [&](const auto& e) { return e.first == call->channel_id; });
    if (it == calls_.end()) { calls_.emplace_back(call->channel_id, std::vector<CallPtr>()); it = std::prev(calls_.end()); }
    for (const auto& existing : it->second) if (existing->secret == call) return;
    auto stored = std::make_shared<StoredCall>();
    stored->channel = call->channel_id;
    stored->order = call_order_++;
    stored->secret = call;
    it->second.push_back(stored);
}

void LiveMixer::finish_channel(int channel) { if (const auto it = current_.find(channel); it != current_.end()) it->second->finished = true; }

void LiveMixer::set_playback_mode(const std::string& mode, double now) {
    if (mode == playback_mode) return;
    if (mode == "sequential") {
        long long live = 0;
        for (const auto& [c, q] : channels_) live += q.pending_bytes;
        if (stored_bytes() + live > 512LL * 1024 * 1024) { sequential_error = "順次再生の保存上限に達しました"; return; }
        playback_mode = mode;
        auto moved = std::move(channels_);
        channels_.clear();
        std::stable_sort(moved.begin(), moved.end(), [](const auto& a, const auto& b) { return a.second.first_enqueue_at < b.second.first_enqueue_at; });
        for (auto& [channel, q] : moved) for (const auto& chunk : q.chunks) enqueue(channel, chunk, contains(preview_channels_, channel), now);
    } else {
        playback_mode = mode;
    }
}

void LiveMixer::prune(double now) {
    for (auto it = calls_.begin(); it != calls_.end();) {
        auto& list = it->second;
        for (auto& call : list) if (!call->is_secret() && now - call->last_append_at > kPlaybackCallEndSeconds) call->finished = true;
        list.erase(std::remove_if(list.begin(), list.end(), [&](const CallPtr& call) { return call->expired(); }), list.end());
        it = list.empty() ? calls_.erase(it) : std::next(it);
    }
    for (auto it = current_.begin(); it != current_.end();) {
        bool alive = false;
        for (const auto& [c, list] : calls_) for (const auto& call : list) alive = alive || call == it->second;
        it = alive ? std::next(it) : current_.erase(it);
    }
}

std::vector<LiveMixer::CallPtr> LiveMixer::selected(double now) {
    std::vector<CallPtr> candidates;
    for (auto& [channel, list] : calls_)
        for (auto& call : list) {
            if (call->playable(now, prefill_frames, kLiveFlushSeconds)) { candidates.push_back(call); break; }
            if (call->ready() || call->has_output()) break;
        }
    if (playback_mode != "sequential") { active_.reset(); return candidates; }
    candidates.erase(std::remove_if(candidates.begin(), candidates.end(), [&](const CallPtr& c) { return contains(mute, c->channel) || (!solo.empty() && !contains(solo, c->channel)); }), candidates.end());
    if (active_ && (contains(mute, active_->channel) || (!solo.empty() && !contains(solo, active_->channel)))) active_.reset();
    if (active_ && !(active_->is_closed() || (active_->is_finished() && !active_->queued() && !active_->has_output()))) {
        return std::find(candidates.begin(), candidates.end(), active_) != candidates.end() ? std::vector<CallPtr>{active_} : std::vector<CallPtr>{};
    }
    active_.reset();
    for (const auto& c : candidates) if (!active_ || c->order < active_->order) active_ = c;
    return active_ ? std::vector<CallPtr>{active_} : std::vector<CallPtr>{};
}

long long LiveMixer::fill_room(int channel, const std::set<int>& prepared, const std::set<int>& writing) {
    const ChannelQueue* state = find(channel);
    long long ahead = (contains(prepared, channel) ? 1 : 0) + (contains(writing, channel) ? 1 : 0);
    ahead += state ? static_cast<long long>(state->chunks.size()) : 0;
    return std::max<long long>(0, prefill_frames - 1 - ahead);
}

long long LiveMixer::pending_bytes() const {
    long long total = stored_bytes();
    for (const auto& [c, list] : calls_) for (const auto& call : list) if (call->is_secret() && call->ready()) total += call->queued() * kBurstBytes; for (const auto& [c, q] : channels_) total += q.pending_bytes; return total; }
bool LiveMixer::has_pending() const {
    for (const auto& [c, q] : channels_) if (q.pending_bytes > 0) return true;
    for (const auto& [c, list] : calls_) for (const auto& call : list) if (call->ready() || call->has_output()) return true;
    return false;
}

std::set<int> LiveMixer::ready_channels(double now, const std::set<int>& prepared, const std::set<int>& writing) {
    std::set<int> ready;
    for (auto& [channel, state] : channels_) {
        if (state.pending_bytes <= 0) continue;
        if (!state.primed && (static_cast<int>(state.chunks.size()) >= prefill_frames || contains(writing, channel) || contains(prepared, channel) || now - state.last_enqueue_at >= kLiveFlushSeconds)) state.primed = true;
        if (state.primed) ready.insert(channel);
    }
    return ready;
}

LiveMixer::Popped LiveMixer::pop(const std::set<int>& ready, double now) {
    Popped out;
    std::vector<int> empty;
    for (auto& [channel, state] : channels_) {
        if (state.pending_bytes <= 0) { empty.push_back(channel); continue; }
        if (!contains(ready, channel)) continue;   // still filling its jitter buffer
        std::string chunk = std::move(state.chunks.front());
        state.chunks.pop_front();
        const auto* samples = reinterpret_cast<const std::int16_t*>(chunk.data());
        for (std::size_t i = 0; i < chunk.size() / 2; ++i) if (samples[i]) { out.audible.insert(channel); break; }
        state.pending_bytes -= static_cast<long long>(chunk.size());
        if (state.pending_bytes <= 0) empty.push_back(channel);
        out.chunks.emplace_back(channel, std::move(chunk));
    }
    for (int channel : empty) {
        auto it = find_entry(channels_, channel);
        if (it != channels_.end() && it->second.pending_bytes <= 0) { channels_.erase(it); if (on_ran_dry) on_ran_dry(channel, now); }   // ran dry: the next burst refills the buffer before playing
    }
    return out;
}

void LiveMixer::apply_playback_limit(const std::vector<int>& candidates, std::map<int, double>& weights, double now) {
    for (auto* table : {&admitted_, &refused_})
        for (auto it = table->begin(); it != table->end();) it = now - it->second > kPlaybackCallEndSeconds ? table->erase(it) : std::next(it);   // the call ended: its slot / refusal is released
    for (int channel : candidates)
        for (auto* table : {&admitted_, &refused_}) { const auto it = find_entry(*table, channel); if (it != table->end()) it->second = now; }
    std::vector<int> unique;
    for (int c : candidates) if (std::find(unique.begin(), unique.end(), c) == unique.end()) unique.push_back(c);
    for (int channel : unique) {
        if (contains(priority, channel) || find_entry(admitted_, channel) != admitted_.end() || find_entry(refused_, channel) != refused_.end()) continue;
        long long used = 0;
        for (const auto& [admitted, at] : admitted_) if (!contains(priority, admitted)) ++used;
        if (!max_playback || used < max_playback) admitted_.emplace_back(channel, now); else refused_.emplace_back(channel, now);
    }
    for (int channel : candidates) if (find_entry(refused_, channel) != refused_.end() && !contains(priority, channel)) weights[channel] = 0.0;
}

std::map<int, double> LiveMixer::weights(const std::vector<int>& channels, const std::set<int>& audible, double now) {
    std::map<int, double> weights;
    for (int channel : channels) if (contains(mute, channel)) weights[channel] = 0.0;
    if (!solo.empty()) for (int channel : channels) if (!contains(solo, channel)) weights[channel] = 0.0;
    std::vector<int> candidates;
    for (int channel : channels) if (!weights.count(channel)) candidates.push_back(channel);
    if (playback_mode != "sequential") apply_playback_limit(candidates, weights, now);
    for (int channel : audible) if (contains(priority, channel) && !weights.count(channel)) { priority_active_until_ = now + kPriorityHoldSeconds; break; }
    if (!priority.empty() && now < priority_active_until_)
        for (int channel : channels) if (!contains(priority, channel) && !weights.count(channel)) weights[channel] = duck_gain;
    return weights;
}

std::string LiveMixer::mix(const std::vector<std::string>& chunks, double gain_value, const std::vector<double>& coefficient) const {
    std::vector<std::string> valid;
    std::vector<float> weights;
    for (std::size_t i = 0; i < chunks.size(); ++i) {
        if (chunks[i].empty()) continue;
        valid.push_back(chunks[i].substr(0, chunks[i].size() - chunks[i].size() % 2));
        weights.push_back(static_cast<float>(coefficient[i]));
    }
    if (valid.empty()) return {};
    std::vector<const std::int16_t*> sources;
    std::vector<std::uint64_t> lengths;
    std::uint64_t longest = 0;
    for (const auto& chunk : valid) { sources.push_back(reinterpret_cast<const std::int16_t*>(chunk.data())); lengths.push_back(chunk.size() / 2); longest = std::max<std::uint64_t>(longest, chunk.size() / 2); }
    std::vector<std::int16_t> output(longest);
    std::vector<float> scratch(longest);
    if (listening_dsp_mix(sources.data(), lengths.data(), weights.data(), static_cast<std::uint32_t>(valid.size()), static_cast<float>(gain_value), scratch.data(), output.data(), longest) != 0) return {};
    return std::string(reinterpret_cast<const char*>(output.data()), output.size() * 2);
}

std::pair<std::string, bool> LiveMixer::speaker_chunk(const std::vector<std::pair<int, std::string>>& chunks, const std::map<int, double>& w) {
    auto weight_of = [&](int ch) { const auto it = w.find(ch); return it == w.end() ? 1.0 : it->second; };
    auto chain = [&](const std::string& pcm) { return denoise ? denoise(pcm) : pcm; };
    std::vector<std::pair<int, std::string>> ordinary, preview;
    for (const auto& item : chunks) (contains(preview_channels_, item.first) ? preview : ordinary).push_back(item);
    auto pack = [&](const std::vector<std::pair<int, std::string>>& group, std::vector<std::string>& pcms, std::vector<double>& weights) {
        for (const auto& [ch, pcm] : group) { pcms.push_back(pcm); weights.push_back(weight_of(ch)); }
    };
    if (preview.empty()) {
        std::vector<std::string> pcms;
        std::vector<double> weights;
        pack(ordinary, pcms, weights);
        const std::string mixed = mix(pcms, gain, weights);
        if (mixed.empty()) return {std::string(), false};
        return {chain(mixed), true};
    }
    long long total = 0;
    for (const auto& [ch, pcm] : chunks) if (weight_of(ch) > 0) ++total;
    std::vector<std::string> buses;
    for (int pass = 0; pass < 2; ++pass) {
        const auto& group = pass == 0 ? ordinary : preview;
        long long count = 0;
        for (const auto& [ch, pcm] : group) if (weight_of(ch) > 0) ++count;
        const double bus_gain = gain * (total > 1 && count ? std::sqrt(static_cast<double>(count) / static_cast<double>(total)) : 1.0);
        std::vector<std::string> pcms;
        std::vector<double> weights;
        pack(group, pcms, weights);
        std::string pcm = mix(pcms, bus_gain, weights);
        if (pass == 0 && !pcm.empty()) pcm = chain(pcm);
        if (!pcm.empty()) buses.push_back(pcm);
    }
    return {mix(buses, buses.empty() ? 1.0 : std::sqrt(static_cast<double>(buses.size())), std::vector<double>(buses.size(), 1.0)), !ordinary.empty()};
}

std::optional<Rendered> LiveMixer::render(double now, const std::set<int>& prepared, const std::set<int>& writing) {
    prune(now);
    const auto ready = ready_channels(now, prepared, writing);
    const auto picks = selected(now);
    if (ready.empty() && picks.empty()) return std::nullopt;
    auto popped = pop(ready, now);
    for (const auto& call : picks) {   // one stored piece of each selected call
        if (!call->playable(now, prefill_frames, kLiveFlushSeconds)) continue;   // still filling its jitter buffer
        std::string chunk;
        if (call->is_secret()) {
            chunk = call->secret->next_piece();
            if (call->secret->buffered() && !call->secret->queued() && !call->secret->finished) { call->secret->primed = false; if (on_ran_dry) on_ran_dry(call->channel, now); }   // refill the jitter buffer before the next burst
        } else {
            if (call->chunks.empty()) continue;
            chunk = std::move(call->chunks.front());
            call->chunks.pop_front();
            call->pending_bytes -= static_cast<long long>(chunk.size());
            if (!call->pending_bytes && !call->finished) { call->primed = false; if (on_ran_dry) on_ran_dry(call->channel, now); }   // its last piece is playing: refill the jitter buffer before the next one, as live calls do
        }
        const auto* samples = reinterpret_cast<const std::int16_t*>(chunk.data());
        for (std::size_t i = 0; i < chunk.size() / 2; ++i) if (samples[i]) { popped.audible.insert(call->channel); break; }
        popped.chunks.emplace_back(call->channel, std::move(chunk));
    }
    std::vector<int> channels;
    for (const auto& [ch, pcm] : popped.chunks) channels.push_back(ch);
    const auto w = weights(channels, popped.audible, now);
    Rendered out;
    for (int channel : popped.audible) { const auto it = w.find(channel); if ((it == w.end() ? 1.0 : it->second) > 0) out.channels.insert(channel); }
    const auto mixed = speaker_chunk(popped.chunks, w);
    out.pcm = mixed.first;
    out.denoised = mixed.second;
    return out;
}

}  // namespace audio
}  // namespace t98
