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
// 処理状況モニタ (stage 4g): the C++ twin of app/perf_monitor.py (RfRate, AudioHealthTail, GuiLag, StallBreakdown, ReceptionLoss, PerfMonitor) and
// core.audio.health_log.CpuSampler. Replayed against the Python with injected CPU samples (tests/test_controller_perf.py).
#pragma once
#include <cstdint>
#include <deque>
#include <filesystem>
#include <functional>
#include <map>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace perf {

constexpr double RfWindowSec = 10.0, RfWarn = 0.98, RfBad = 0.95, AudioWindowSec = 60.0, CpuIntervalSec = 2.0, CpuWarn = 85.0, CpuBad = 95.0;
constexpr double GuiWarnSec = 0.5, GuiBadSec = 2.0, HistorySec = 600, BadHoldSec = 10.0;
constexpr double QualityWindowSec = 300.0, QualityWarn = 0.20, QualityBad = 0.35, QualityBadHoldSec = 60.0;
constexpr int QualityMinBursts = 100;
constexpr double BackendWarn = 70.0, BackendBad = 90.0, OverflowWindowSec = 60.0;
constexpr int LateWarn = 10, LateBad = 30;
constexpr double StallEventMs = 300.0, StreamGapMs = 500.0, FrameDelayMs = 500.0, BreakdownWindowSec = 10.0;

enum class Level { None = 0, Ok = 1, Warn = 2, Bad = 3 };
const char* level_name(Level level);   // "none" "ok" "warn" "bad"

struct Item {
    Level level = Level::None;
    std::string value, detail, word;
};

struct Snapshot {
    Item rf, audio, cpu, gui;
    std::optional<double> rf_ratio, cpu_total;
    std::vector<std::pair<std::string, double>> cpu_roles;   // in the order the sampler gave them
    std::optional<Item> quality, load;
    std::string diagnosis;
    Level level() const;
};

class RfRate {
public:
    RfRate() { reset(); }
    void reset();
    void feed(const nlohmann::json& state);
    std::int64_t recent_overflows() const;
    std::string overflow_text() const;
    std::optional<double> ratio() const;
    double lost_sec = 0.0;
    std::optional<std::int64_t> overflows;

private:
    double run_lost() const;
    struct Point { double at; std::int64_t count; double rate; };
    std::deque<Point> points_;
    std::optional<Point> origin_;
    double lost_before_ = 0.0;
    std::int64_t ovf_before_ = 0;
    std::optional<std::int64_t> ovf_origin_, ovf_last_;
    std::deque<std::pair<double, std::int64_t>> ovf_points_;
};

class AudioHealthTail {
public:
    explicit AudioHealthTail(std::filesystem::path path) : path_(std::move(path)) {}
    void start();
    void poll(double now);
    const std::filesystem::path& path() const { return path_; }
    std::map<std::string, std::int64_t> totals(double now, double window = AudioWindowSec) const;
    struct Event { double at; std::map<std::string, std::int64_t> counts; std::string line; };
    std::deque<Event> events;
    std::int64_t received = 0;

private:
    std::filesystem::path path_;
    std::optional<std::uintmax_t> offset_;
};

class GuiLag {
public:
    explicit GuiLag(double interval) : interval_(interval) {}
    void tick(double now);
    double worst() const;
    std::optional<double> last;

private:
    double interval_;
    std::deque<std::pair<double, double>> lags_;
};

std::string block_label(const std::string& name);
const char* process_label(const std::string& process);

// process -> (received time, stall_probe report), in the order the aggregator holds them
using Timing = std::vector<std::pair<std::string, std::pair<double, nlohmann::ordered_json>>>;

class StallBreakdown {
public:
    explicit StallBreakdown(std::filesystem::path log_path = {}) : log_path(std::move(log_path)) {}
    void reset();
    // timing: process -> (received time, stall_probe report)
    void feed(double now, const Timing& timing);
    std::optional<std::string> summary(double now, const std::string& extra);
    struct Row { std::string label; double lag, gc; std::optional<std::pair<std::string, double>> slowest; std::string extra; };
    std::vector<Row> rows() const;
    std::filesystem::path log_path;
    std::deque<std::pair<double, std::string>> events;   // (wall time, text)
    std::int64_t received = 0;

private:
    struct Entry {
        double lag = 0, gc = 0, delay = 0, gap = 0, ring = -1;
        std::pair<std::string, double> slowest{"", 0.0};
        std::int64_t reports = 0, overflows = 0;
        std::map<std::string, std::tuple<std::int64_t, double, double>> busy;
        std::vector<std::string> busy_order;
    };
    void accumulate(const std::string& process, const nlohmann::ordered_json& report);
    static std::string event_text(const std::string& process, const nlohmann::ordered_json& report);
    void append_log(const std::string& text, const std::string& process, const nlohmann::ordered_json& report);
    void write(const std::string& text);
    std::map<std::string, std::deque<std::pair<double, nlohmann::ordered_json>>> reports_;
    std::map<std::string, double> seen_;
    std::map<std::string, Entry> minute_;
    std::vector<std::string> minute_order_;   // the processes in the order they first reported (dict order)
    std::optional<double> summary_at_;
};

class ReceptionLoss {
public:
    void reset();
    // channels: channel -> reception_quality snapshot (anything else is ignored)
    void feed(double now, const std::map<int, nlohmann::json>& channels);
    std::pair<std::int64_t, std::int64_t> totals() const;

private:
    struct Last { std::string session; std::int64_t received, lost; };
    std::map<int, Last> last_;
    struct Point { double at; std::int64_t received, lost; };
    std::deque<Point> points_;
    bool primed_ = false;
};

// {role: percent of one CPU, "total": percent of all CPUs} in insertion order; empty on the first call
using CpuSample = std::vector<std::pair<std::string, double>>;
using Sampler = std::function<CpuSample(const std::optional<std::map<std::string, std::uint32_t>>& roles)>;

// core.audio.health_log.CpuSampler (Windows): per process and for the machine since the previous sample
class CpuSampler {
public:
    CpuSample sample(const std::map<std::string, std::uint32_t>& roles);

private:
    struct Last { double at; std::map<std::string, std::pair<std::uint32_t, std::optional<double>>> current; std::optional<std::pair<double, double>> system; };
    std::optional<Last> last_;
};

class PerfMonitor {
public:
    PerfMonitor(double tick_interval_sec, Sampler sampler, std::filesystem::path audio_log, std::filesystem::path stall_log);
    void reset();
    Snapshot update(double now, const nlohmann::json& spectrum, bool running, const std::optional<std::map<std::string, std::uint32_t>>& roles,
                    const Timing& timing, const std::map<int, nlohmann::json>& channels);
    static std::pair<std::string, std::string> cause(const Snapshot& snapshot);
    std::string quality_alert(double now, const Snapshot& snapshot);   // "low" / "recovered" / ""
    std::string alert(double now, const Snapshot& snapshot);           // "bad" / "recovered" / ""

    RfRate rf;
    AudioHealthTail audio;
    GuiLag gui;
    StallBreakdown breakdown;
    ReceptionLoss loss;
    CpuSample cpu;
    std::deque<std::tuple<double, std::optional<double>, std::optional<double>, std::optional<double>>> history;   // (monotonic, rf ratio, cpu total, backend cpu)

private:
    Snapshot make_snapshot(double now, bool running);
    Item quality_item(bool running) const;
    Item load_item(bool running, const std::map<std::string, std::int64_t>& totals) const;
    static std::string diagnosis(bool running, const Item& rf, const Item& audio, const Item& quality, const Item& load);
    std::optional<double> cpu_value(const std::string& name) const;
    Sampler sampler_;
    std::optional<double> cpu_at_;
    std::optional<double> bad_since_, quality_bad_since_;
    bool alerted_ = false, quality_alerted_ = false;
};

}  // namespace perf
}  // namespace t98
