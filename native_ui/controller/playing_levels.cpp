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
#include "playing_levels.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>

namespace t98 {
using nlohmann::ordered_json;

namespace {

std::string two_digits(int n) {
    char buffer[16];
    std::snprintf(buffer, sizeof buffer, "%02d", n);
    return buffer;
}

// ChannelInfo.display: the label plus the published note
std::string display_of(const ChannelInfo& info) {
    const std::string label = (info.group.empty() || info.group == "CH") ? "CH" + two_digits(info.channel_number)
                                                                          : info.group + " CH" + two_digits(info.channel_number);
    return info.note.empty() ? label : label + "（" + info.note + "）";
}

// core.rf.spectrum.channel_levels: the mean power (dB) of each frequency's central band of a DC-centred spectrum
std::vector<double> band_levels(const std::vector<float>& db, double center, double rate, const std::vector<double>& frequencies) {
    constexpr double kHalfWidthHz = 2400.0;
    const long size = static_cast<long>(db.size());
    std::vector<double> cumulative(db.size() + 1, 0.0);
    for (long i = 0; i < size; ++i) cumulative[i + 1] = cumulative[i] + std::pow(10.0, static_cast<double>(db[i]) / 10.0);
    const double start = center - rate / 2;
    // np.round is half-to-even, as nearbyint in the default rounding mode; the +1 of ``hi`` is added after rounding
    const auto clip = [&](long v) { return std::min(std::max(v, 0L), size); };
    std::vector<double> out;
    for (const double f : frequencies) {
        const long lo = clip(static_cast<long>(std::nearbyint((f - kHalfWidthHz - start) / rate * static_cast<double>(size))));
        const long hi = clip(static_cast<long>(std::nearbyint((f + kHalfWidthHz - start) / rate * static_cast<double>(size))) + 1);
        const long count = std::max(hi - lo, 1L);
        out.push_back(10.0 * std::log10(std::max((cumulative[hi] - cumulative[lo]) / static_cast<double>(count), 1e-20)));
    }
    return out;
}

double median(std::vector<double> values) {
    std::sort(values.begin(), values.end());
    const std::size_t n = values.size();
    return n % 2 ? values[n / 2] : (values[n / 2 - 1] + values[n / 2]) / 2.0;
}

}  // namespace

std::map<int, std::string> channel_labels(const std::vector<Band>& bands, const std::vector<std::pair<int, std::int64_t>>& slot_frequency) {
    std::map<int, std::int64_t> slots;
    for (const auto& [slot, frequency] : slot_frequency) slots[slot] = frequency;
    for (const auto& band : bands) {
        if (static_cast<std::size_t>(band.count()) != slots.size()) continue;
        bool same = true;
        for (const auto& info : band.channels) {
            const auto found = slots.find(info.slot_id);
            if (found == slots.end() || found->second != info.frequency_hz) { same = false; break; }
        }
        if (!same) continue;
        std::map<int, std::string> out;
        for (const auto& info : band.channels) out[info.slot_id] = display_of(info);
        return out;
    }
    std::map<int, std::string> out;
    for (const auto& [slot, frequency] : slots) { (void)frequency; out[slot] = "CH" + two_digits(slot); }
    return out;
}

std::map<int, double> ChannelLevels::levels(const nlohmann::json& spectrum, const std::vector<DisplayChannel>& columns) {
    if (spectrum.is_null() || !spectrum.is_object() || spectrum.empty() || columns.empty()) return {};
    const nlohmann::json sequence = spectrum.contains("seq") ? spectrum["seq"] : nlohmann::json(nullptr);
    if (sequence == sequence_ && !levels_.empty()) return levels_;
    std::vector<float> db;
    double center = 0, rate = 0;
    if (!decode_spectrum(spectrum, db, center, rate)) return {};
    std::vector<const DisplayChannel*> used;
    std::vector<double> frequencies;
    for (const auto& column : columns) {
        if (column.frequency == 0.0) continue;   // ``if col.frequency_hz``
        used.push_back(&column);
        frequencies.push_back(column.frequency);
    }
    if (used.empty()) return {};
    const std::vector<double> values = band_levels(db, center, rate, frequencies);
    const double floor = median(values);
    sequence_ = sequence;
    levels_.clear();
    for (std::size_t i = 0; i < used.size(); ++i) levels_[used[i]->slot] = values[i] - floor;
    return levels_;
}

bool PlayingLevels::tick(const std::vector<DisplayChannel>& channels, const std::vector<DisplayCell>& cells, const nlohmann::json& spectrum,
                         const std::map<int, std::string>& labels, double now) {
    const std::size_t count = std::min(channels.size(), cells.size());
    std::vector<std::size_t> playing;
    bool any_receiving = false;
    for (std::size_t i = 0; i < count; ++i) {
        if (cells[i].playing) playing.push_back(i);
        if (cells[i].receiving) any_receiving = true;
    }
    std::map<int, double> levels;
    if (!playing.empty() || any_receiving) levels = channel_levels_.levels(spectrum, channels);
    const auto level_of = [&](int slot) -> const double* { const auto found = levels.find(slot); return found == levels.end() ? nullptr : &found->second; };
    for (std::size_t i = 0; i < count; ++i) {     // the call's mean level while it is received
        const int slot = channels[i].slot;
        auto stat = call_levels_.find(slot);
        if (cells[i].receiving) {
            if (!was_receiving_[slot] || stat == call_levels_.end()) stat = call_levels_.insert_or_assign(slot, std::make_pair(0.0, 0L)).first;
            const double* level = level_of(slot);
            if (level && std::isfinite(*level)) { stat->second.first += *level; ++stat->second.second; }
        }
        was_receiving_[slot] = cells[i].receiving;
    }
    ordered_json items = ordered_json::array();
    for (std::size_t n = 0; n < playing.size() && n < 4; ++n) {
        const DisplayChannel& channel = channels[playing[n]];
        const auto stat = call_levels_.find(channel.slot);
        bool replay = false;
        std::optional<double> level;
        if (cells[playing[n]].receiving || stat == call_levels_.end() || !stat->second.second) {
            if (const double* l = level_of(channel.slot)) level = *l;
        } else {
            level = stat->second.first / static_cast<double>(stat->second.second);
            replay = true;
        }
        const auto label = labels.find(channel.slot);
        ordered_json item;
        item["label"] = label != labels.end() ? label->second : "CH" + two_digits(channel.number);
        item["replay"] = replay;
        item["db"] = (!level || !std::isfinite(*level)) ? ordered_json(nullptr) : ordered_json(static_cast<long long>(std::nearbyint(*level)));
        items.push_back(item);
    }
    if (items != items_ && now - published_ >= 0.4) {
        items_ = items;
        published_ = now;
        return true;
    }
    return false;
}

}  // namespace t98
