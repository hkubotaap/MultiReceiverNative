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
#include "occupancy_tracker.hpp"

#include <cstring>
#include <map>

#include "npz_io.hpp"

namespace t98 {
namespace {

template <typename T>
NpyArray make_array(const char* descr, std::vector<std::int64_t> shape, const std::vector<T>& values) {
    NpyArray a;
    a.descr = descr;
    a.shape = std::move(shape);
    a.bytes.assign(reinterpret_cast<const char*>(values.data()), values.size() * sizeof(T));
    return a;
}

template <typename T, typename S>
bool read_as(const NpyArray& a, const char* descr_from, std::size_t count, std::vector<T>& out) {
    if (a.descr != descr_from || a.bytes.size() != count * sizeof(S)) return false;
    std::vector<S> raw(count);
    if (count) std::memcpy(raw.data(), a.bytes.data(), count * sizeof(S));
    out.assign(raw.begin(), raw.end());
    return true;
}

}  // namespace

OccupancyTracker::OccupancyTracker() : handle_(oc_new()) {}
OccupancyTracker::~OccupancyTracker() { oc_free(handle_); }

void OccupancyTracker::reset(const std::vector<std::int64_t>& channel_ids) {
    ids_ = channel_ids;
    oc_reset(handle_, ids_.data(), static_cast<int>(ids_.size()));
}

void OccupancyTracker::update(const std::vector<std::int64_t>& open_ids, double now, const std::vector<std::int64_t>* confirmed) {
    // an empty list is "none confirmed": the C part reads a NULL pointer as "all confirmed", so an empty vector's null data() needs a stand-in
    static const std::int64_t none = 0;
    const std::int64_t* confirmed_ids = !confirmed ? nullptr : confirmed->empty() ? &none : confirmed->data();
    oc_update(handle_, open_ids.data(), static_cast<int>(open_ids.size()), confirmed_ids, confirmed ? static_cast<int>(confirmed->size()) : 0, now);
}

void OccupancyTracker::pause() { oc_pause(handle_); }

std::optional<double> OccupancyTracker::started_at() const {
    double at = 0;
    if (oc_started(handle_, &at)) return at;
    return std::nullopt;
}

std::vector<ChannelLoad> OccupancyTracker::loads(double now, int window_minutes) const {
    const std::size_t n = ids_.size();
    const int w = window_minutes;
    std::vector<OcLoad> raw(n ? n : 1);
    std::vector<double> shares(n * static_cast<std::size_t>(w > 0 ? w : 1));
    oc_loads(handle_, now, w, raw.data(), shares.data());
    std::vector<ChannelLoad> out;
    for (std::size_t row = 0; row < n; ++row) {
        ChannelLoad load;
        load.channel_id = raw[row].channel_id;
        load.now = raw[row].now;
        load.average = raw[row].average;
        load.peak = raw[row].peak;
        load.low = raw[row].low;
        load.noise = raw[row].noise;
        if (raw[row].has_peak_minute) load.peak_minute = raw[row].peak_minute;
        load.calls = raw[row].calls;
        load.minutes.assign(shares.begin() + static_cast<std::ptrdiff_t>(row * static_cast<std::size_t>(w)),
                            shares.begin() + static_cast<std::ptrdiff_t>((row + 1) * static_cast<std::size_t>(w)));
        out.push_back(std::move(load));
    }
    return out;
}

bool OccupancyTracker::save(const std::string& path) const {
    const std::size_t n = ids_.size(), m = OC_MINUTE_SLOTS;
    std::vector<double> busy(n * m), seen(m), noise(n * m);
    std::vector<std::int32_t> calls(n * m);
    std::vector<std::int64_t> stamp(m);
    oc_get(handle_, busy.data(), calls.data(), seen.data(), stamp.data(), noise.data());
    const std::int64_t rows = static_cast<std::int64_t>(n), cols = static_cast<std::int64_t>(m);
    return write_npz(path, {{"version", make_array<std::int64_t>("<i8", {}, {1})},
                            {"channel_ids", make_array("<i8", {rows}, ids_)},
                            {"min_busy", make_array("<f8", {rows, cols}, busy)},
                            {"min_calls", make_array("<i4", {rows, cols}, calls)},
                            {"min_seen", make_array("<f8", {cols}, seen)},
                            {"min_stamp", make_array("<i8", {cols}, stamp)},
                            {"min_noise", make_array("<f8", {rows, cols}, noise)}});
}

bool OccupancyTracker::load(const std::string& path) {
    std::map<std::string, NpyArray> arrays;
    if (!read_npz(path, arrays)) return false;
    const std::size_t n = ids_.size(), m = OC_MINUTE_SLOTS;
    for (const char* name : {"version", "channel_ids", "min_busy", "min_calls", "min_seen", "min_stamp", "min_noise"})
        if (!arrays.count(name)) return false;
    std::vector<std::int64_t> version, saved_ids, stamp;
    std::vector<double> busy, seen, noise;
    std::vector<std::int32_t> calls;
    if (!read_as<std::int64_t, std::int64_t>(arrays["version"], "<i8", 1, version) || version[0] != 1) return false;
    if (!read_as<std::int64_t, std::int64_t>(arrays["channel_ids"], "<i8", n, saved_ids) || saved_ids != ids_) return false;
    if (!read_as<double, double>(arrays["min_busy"], "<f8", n * m, busy) || !read_as<std::int32_t, std::int32_t>(arrays["min_calls"], "<i4", n * m, calls) ||
        !read_as<double, double>(arrays["min_seen"], "<f8", m, seen) || !read_as<std::int64_t, std::int64_t>(arrays["min_stamp"], "<i8", m, stamp) ||
        !read_as<double, double>(arrays["min_noise"], "<f8", n * m, noise))
        return false;
    oc_set(handle_, busy.data(), calls.data(), seen.data(), stamp.data(), noise.data());
    return true;
}

}  // namespace t98
