/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "health_log.hpp"

#include <winsock2.h>
#include <windows.h>
#include <tlhelp32.h>

#include <algorithm>
#include <cstdio>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <set>

#include "json.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace audio {

namespace {

constexpr long long kLogMaxBytes = 20LL * 1024 * 1024;

double filetime_seconds(const FILETIME& t) { return static_cast<double>((static_cast<unsigned long long>(t.dwHighDateTime) << 32) | t.dwLowDateTime) / 1e7; }

std::string temp_dir() {
    wchar_t buffer[MAX_PATH + 2] = {0};
    const DWORD n = GetTempPathW(MAX_PATH + 1, buffer);
    std::wstring text(buffer, n);
    while (text.size() > 1 && (text.back() == L'\\' || text.back() == L'/')) text.pop_back();
    return std::filesystem::path(text).u8string();
}

std::string format(const char* pattern, double value) {
    char text[64];
    std::snprintf(text, sizeof(text), pattern, value);
    return text;
}

unsigned long parent_pid() {
    const unsigned long self = GetCurrentProcessId();
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot == INVALID_HANDLE_VALUE) return 0;
    PROCESSENTRY32W entry{};
    entry.dwSize = sizeof(entry);
    unsigned long parent = 0;
    if (Process32FirstW(snapshot, &entry)) do { if (entry.th32ProcessID == self) { parent = entry.th32ParentProcessID; break; } } while (Process32NextW(snapshot, &entry));
    CloseHandle(snapshot);
    return parent;
}

}  // namespace

std::string default_health_log_path() { return (std::filesystem::path(P(temp_dir())) / "std-t98-audio-health.log").u8string(); }

CpuSampler::CpuSampler(std::string pid_file) : pid_file_(pid_file.empty() ? (std::filesystem::path(P(temp_dir())) / "std-t98-pids.json").u8string() : std::move(pid_file)) {}

std::map<std::string, unsigned long> CpuSampler::roles() const {
    std::map<std::string, unsigned long> out;
    try {
        std::ifstream in(P(pid_file_), std::ios::binary);
        const auto text = std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        const auto data = nlohmann::ordered_json::parse(text);
        if (data.is_object()) for (const auto& [name, pid] : data.items()) if (pid.is_number()) out[name] = static_cast<unsigned long>(pid.get<double>());
    } catch (const std::exception&) { out.clear(); }
    out.emplace("audio", GetCurrentProcessId());
    out.emplace("gui", parent_pid());
    return out;
}

std::map<std::string, double> CpuSampler::sample() {
    LARGE_INTEGER frequency, counter;
    QueryPerformanceFrequency(&frequency);
    QueryPerformanceCounter(&counter);
    Snapshot now;
    now.at = static_cast<double>(counter.QuadPart) / static_cast<double>(frequency.QuadPart);
    for (const auto& [role, pid] : roles()) {
        HANDLE handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
        if (!handle) continue;
        FILETIME created, exited, kernel, user;
        if (GetProcessTimes(handle, &created, &exited, &kernel, &user)) now.processes[role] = {pid, filetime_seconds(kernel) + filetime_seconds(user)};
        CloseHandle(handle);
    }
    FILETIME idle, kernel, user;
    if (GetSystemTimes(&idle, &kernel, &user)) { now.system_ok = true; now.system_busy = filetime_seconds(idle); now.system_total = filetime_seconds(kernel) + filetime_seconds(user); }   // kernel time includes idle
    std::optional<Snapshot> previous = std::move(last_);
    last_ = now;
    std::map<std::string, double> out;
    if (!previous) return out;
    const double elapsed = std::max(1e-6, now.at - previous->at);
    for (const auto& [role, current] : now.processes) {
        const auto before = previous->processes.find(role);
        if (before != previous->processes.end() && before->second.first == current.first) out[role] = 100.0 * (current.second - before->second.second) / elapsed;
    }
    if (now.system_ok && previous->system_ok) {
        const double busy = (now.system_total - now.system_busy) - (previous->system_total - previous->system_busy);
        const double wall = now.system_total - previous->system_total;
        if (wall > 0) out["total"] = 100.0 * busy / wall;
    }
    return out;
}

std::string format_cpu(const std::map<std::string, double>& cpu) {
    if (cpu.empty()) return "";
    static const char* order[] = {"backend", "audio", "protocol", "secret", "gui"};
    std::string text = " | cpu";
    const auto total = cpu.find("total");
    if (total != cpu.end()) text += " total=" + format("%.0f", total->second) + "%";
    std::set<std::string> listed;
    for (const char* role : order) { const auto it = cpu.find(role); if (it != cpu.end()) { text += std::string(" ") + role + "=" + format("%.0f", it->second) + "%"; listed.insert(role); } }
    for (const auto& [role, value] : cpu) if (role != "total" && !listed.count(role)) text += " " + role + "=" + format("%.0f", value) + "%";   // std::map is sorted
    return text;
}

HealthLog::HealthLog(std::string path, double interval, double heartbeat, Sampler sampler)
    : path_(path.empty() ? default_health_log_path() : std::move(path)), interval_(interval), heartbeat_(heartbeat), sampler_(sampler ? std::move(sampler) : [this] { return cpu_.sample(); }) {}

void HealthLog::reset_counts() { dry_late_.clear(); dry_rf_ = 0; late_gaps_ = 0; max_late_ = 0; deliver_max_ = 0; deliver_late_ = 0; }

void HealthLog::delivery(double seconds) {
    deliver_max_ = std::max(deliver_max_, seconds);
    if (seconds > kHealthDeliverLateSeconds) ++deliver_late_;
}

void HealthLog::ran_dry(int channel, double now) { dry_at_[channel] = now; }

void HealthLog::arrival(int channel, long long missed, bool in_buffer, double now, std::optional<double> rf_gap) {
    std::optional<double> previous;
    if (const auto it = last_arrival_.find(channel); it != last_arrival_.end()) previous = it->second;
    last_arrival_[channel] = now;
    std::optional<double> dry;
    if (const auto it = dry_at_.find(channel); it != dry_at_.end()) { dry = it->second; dry_at_.erase(it); }
    std::optional<double> gap;
    if (previous) gap = now - *previous;
    const bool lost = missed != 0 || (rf_gap && gap && *rf_gap >= std::max(*gap * 0.7, kHealthLateGapSeconds));
    if (gap && *gap < kHealthCallGapSeconds && !lost && *gap > kHealthLateGapSeconds) { ++late_gaps_; max_late_ = std::max(max_late_, *gap); }
    if (!in_buffer && dry && now - *dry < kHealthDryWindowSeconds) {
        if (lost) ++dry_rf_; else dry_late_.push_back(gap ? *gap : now - *dry);
    }
}

std::optional<std::string> HealthLog::collect(double now, long long underflows, long long trims) {
    if (!next_at_) {
        next_at_ = now + interval_;
        last_underflows_ = underflows;
        last_trims_ = trims;
        sampler_();   // baseline
        return std::nullopt;
    }
    if (now < *next_at_) return std::nullopt;
    next_at_ = now + interval_;
    const long long under = underflows - last_underflows_, trim = trims - last_trims_;
    last_underflows_ = underflows;
    last_trims_ = trims;
    const auto cpu = sampler_();
    const bool eventful = !dry_late_.empty() || dry_rf_ || late_gaps_ || deliver_late_ || under || trim;
    if (!eventful && now < heartbeat_at_) { reset_counts(); return std::nullopt; }
    heartbeat_at_ = now + heartbeat_;
    const std::string late = dry_late_.empty() ? "dry_late=0" : "dry_late=" + std::to_string(dry_late_.size()) + "(" + format("%.2f", *std::max_element(dry_late_.begin(), dry_late_.end())) + "s)";
    const std::time_t t = std::time(nullptr);
    std::tm local{};
    localtime_s(&local, &t);
    char stamp[32];
    std::strftime(stamp, sizeof(stamp), "%Y-%m-%d %H:%M:%S", &local);
    std::string line = std::string(stamp) + " " + late + " dry_rf=" + std::to_string(dry_rf_) + " late_gaps=" + std::to_string(late_gaps_) + " max_late=" + format("%.2f", max_late_) + "s deliver_max=" +
                       format("%.0f", 1000 * deliver_max_) + "ms deliver_late=" + std::to_string(deliver_late_) + " under=" + std::to_string(under) + " trim=" + std::to_string(trim) + format_cpu(cpu);
    reset_counts();
    forget_stale(now);
    return line;
}

void HealthLog::forget_stale(double now) {
    for (auto it = dry_at_.begin(); it != dry_at_.end();) it = now - it->second < kHealthDryWindowSeconds ? std::next(it) : dry_at_.erase(it);
    for (auto it = last_arrival_.begin(); it != last_arrival_.end();) it = now - it->second < kHealthCallGapSeconds ? std::next(it) : last_arrival_.erase(it);
}

void HealthLog::append(const std::string& line) {
    try {
        const auto path = std::filesystem::path(P(path_));
        std::error_code ec;
        if (std::filesystem::exists(path, ec) && static_cast<long long>(std::filesystem::file_size(path, ec)) > kLogMaxBytes) std::filesystem::rename(path, std::filesystem::path(path.string() + ".1"), ec);
        std::ofstream out(path, std::ios::binary | std::ios::app);
        out << line << "\r\n";   // Python appends in text mode: CRLF on Windows
    } catch (const std::exception&) {}
}

}  // namespace audio
}  // namespace t98
