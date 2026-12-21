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
#include "perf_session.hpp"

#include <windows.h>

#include <algorithm>
#include <cmath>
#include <ctime>

#include "u8fs.hpp"

namespace t98 {
namespace {

using json = nlohmann::ordered_json;

bool truthy(const nlohmann::json& value) {
    std::string t = python_str(value);
    for (auto& c : t) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return t == "true" || t == "1";
}

double round1(double x) { char b[64]; std::snprintf(b, sizeof b, "%.1f", x); return std::strtod(b, nullptr); }

std::filesystem::path temp_dir() {
    wchar_t buffer[MAX_PATH + 2];
    const DWORD n = GetTempPathW(MAX_PATH + 1, buffer);
    std::filesystem::path p(std::wstring(buffer, n));
    while (!p.empty() && (p.native().back() == L'\\' || p.native().back() == L'/')) { auto s = p.native(); s.pop_back(); p = s; }
    return p;
}

json item_json(const perf::Item& item) { return {{"level", perf::level_name(item.level)}, {"value", item.value}, {"detail", item.detail}, {"word", item.word}}; }
json item_json(const std::optional<perf::Item>& item) { return item ? item_json(*item) : json(nullptr); }
json optional_json(const std::optional<double>& v) { return v ? json(*v) : json(nullptr); }

}  // namespace

std::filesystem::path default_audio_health_log() { return temp_dir() / "std-t98-audio-health.log"; }
std::filesystem::path default_stall_log() { return temp_dir() / "std-t98-stalls.log"; }

PerfSession::PerfSession(Preferences& preferences, perf::Sampler sampler, std::filesystem::path audio_log, std::filesystem::path stall_log)
    : monitor(IntervalSec, std::move(sampler), std::move(audio_log), std::move(stall_log)), preferences_(preferences) {}

bool PerfSession::enabled() const { return truthy(preferences_.get("perf_monitor/on", false)); }
bool PerfSession::notify_enabled() const { return truthy(preferences_.get("perf_monitor/notify", true)); }

bool PerfSession::tick(double now, const nlohmann::json& spectrum, const perf::Timing& timing, const std::map<int, nlohmann::json>& channels,
                       const std::map<std::string, std::uint32_t>& roles, const Notify& notify) {
    if (!enabled() || now - perf_at_ < IntervalSec) return false;
    perf_at_ = now;
    snapshot_ = monitor.update(now, spectrum, true, roles, timing, channels);
    const perf::Snapshot& snapshot = *snapshot_;
    const std::string quality_alert = monitor.quality_alert(now, snapshot);
    if (!quality_alert.empty() && notify_enabled()) {
        if (quality_alert == "low") notify("受信品質が下がっています", snapshot.quality->value + "（直近5分）。" + snapshot.diagnosis, "quality");
        else notify("受信品質が戻りました", snapshot.quality->value, "quality");
    }
    const std::string alert = monitor.alert(now, snapshot);
    if (!alert.empty() && notify_enabled()) {
        if (alert == "bad") notify("処理落ちしています", "RF処理が実時間の " + snapshot.rf.value + " です（取りこぼしあり）。処理状況モニタで原因を確かめてください。", "perf");
        else notify("処理落ちが解消しました", "RF処理 " + snapshot.rf.value, "perf");
    }
    return true;
}

json PerfSession::status(double now, bool running) const {
    json result = {{"enabled", enabled()}, {"notify", notify_enabled()}, {"measuring", measuring}, {"log_path", monitor.audio.path().string()},
                   {"gui_warn", perf::GuiWarnSec}, {"gui_bad", perf::GuiBadSec}};
    if (!enabled() || !running || !snapshot_) return result;
    const perf::Snapshot& s = *snapshot_;
    json cpu = item_json(s.cpu);
    if (!s.cpu_roles.empty()) {   // readable process names instead of the role keys (backend, gui, ...)
        auto label = [](const std::string& name) -> std::string {
            if (name == "gui") return "画面";
            if (name == "controller") return "管理";
            const char* l = perf::process_label(name);
            return l ? l : name;
        };
        auto sorted = s.cpu_roles;
        std::stable_sort(sorted.begin(), sorted.end(), [](const auto& a, const auto& b) { return a.second > b.second; });
        std::string text;
        char number[32];
        for (std::size_t i = 0; i < sorted.size(); ++i) { std::snprintf(number, sizeof number, "%.0f", sorted[i].second); text += (i ? "・" : "") + label(sorted[i].first) + " " + number + "%"; }
        cpu["detail"] = "PC全体。プロセス別（1コア=100%）: " + text;
    }
    const auto cause = perf::PerfMonitor::cause(s);
    json history = json::array();
    for (const auto& [at, rf, cpu_total, backend] : monitor.history) {
        history.push_back(json::array({round1(now - at), rf ? json(round1(*rf * 100)) : json(nullptr), cpu_total ? json(round1(*cpu_total)) : json(nullptr),
                                       backend ? json(round1(*backend)) : json(nullptr)}));
    }
    json breakdown = json::array();
    for (const auto& r : monitor.breakdown.rows())
        breakdown.push_back(json::array({r.label, static_cast<long long>(std::nearbyint(r.lag)), static_cast<long long>(std::nearbyint(r.gc)),
                                         r.slowest ? json::array({r.slowest->first, static_cast<long long>(std::nearbyint(r.slowest->second))}) : json(nullptr), r.extra}));
    json stalls = json::array();
    const auto& events = monitor.breakdown.events;
    for (std::size_t i = events.size() > LogLines ? events.size() - LogLines : 0; i < events.size(); ++i) {
        std::time_t moment = static_cast<std::time_t>(std::floor(events[i].first));
        std::tm local{};
        localtime_s(&local, &moment);
        char buffer[16];
        std::strftime(buffer, sizeof buffer, "%H:%M:%S", &local);
        stalls.push_back(json::array({buffer, events[i].second}));
    }
    json audio_log = json::array();
    const auto& audio = monitor.audio.events;
    for (std::size_t i = audio.size() > LogLines ? audio.size() - LogLines : 0; i < audio.size(); ++i) audio_log.push_back(audio[i].line);
    result["rf"] = item_json(s.rf);
    result["audio"] = item_json(s.audio);
    result["cpu"] = cpu;
    result["quality"] = item_json(s.quality);
    result["load"] = item_json(s.load);
    result["diagnosis"] = s.diagnosis;
    result["cause"] = {{"kind", cause.first}, {"word", cause.second}};
    result["rf_ratio"] = optional_json(s.rf_ratio);
    result["cpu_total"] = optional_json(s.cpu_total);
    result["history"] = history;
    result["breakdown"] = breakdown;
    result["stall_warn_ms"] = perf::StallEventMs;
    result["stalls"] = stalls;
    result["audio_log"] = audio_log;
    return result;
}

void PerfSession::apply(const nlohmann::json& request) {
    bool changed = false;
    for (const auto& [key, name] : {std::make_pair("enabled", "perf_monitor/on"), std::make_pair("notify", "perf_monitor/notify")}) {
        const auto it = request.find(key);
        if (it == request.end()) continue;
        if (!it->is_boolean()) throw std::runtime_error("Invalid monitor option");
        preferences_.set(name, it->get<bool>());
        changed = true;
    }
    if (!changed) throw std::runtime_error("Invalid monitor option");
    const auto enabled_it = request.find("enabled");
    if (enabled_it != request.end() && enabled_it->is_boolean() && enabled_it->get<bool>()) {
        monitor.reset();
        snapshot_.reset();
        perf_at_ = 0.0;
    }
}

void PerfSession::session_started() {
    monitor.reset();
    snapshot_.reset();
}

void PerfSession::session_stopped() {
    snapshot_.reset();
    measuring = false;
}

}  // namespace t98
