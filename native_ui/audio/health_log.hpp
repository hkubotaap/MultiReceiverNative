/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// core/audio/health_log.py in C++: the audio dropout log with a CPU snapshot (%TEMP%/std-t98-audio-health.log).
// Every `interval` seconds one line is due when anything went wrong in that interval, and a heartbeat line once a minute otherwise.
// Time is passed in, so a test can drive it (tests/test_audio_health_native.py compares the lines with AudioHealthLog).
#pragma once
#include <functional>
#include <map>
#include <optional>
#include <string>
#include <vector>

namespace t98 {
namespace audio {

constexpr double kHealthBurstSeconds = 0.08;
constexpr double kHealthLateGapSeconds = 3 * kHealthBurstSeconds;
constexpr double kHealthCallGapSeconds = 2.0;    // a longer silence is a new transmission, not a gap
constexpr double kHealthDryWindowSeconds = 2.0;
constexpr double kHealthDeliverLateSeconds = 0.24;

// percent of one CPU per supervised process (from the PID file the supervisor writes) and of all CPUs for the machine, since the previous sample
class CpuSampler {
public:
    explicit CpuSampler(std::string pid_file = "");
    std::map<std::string, double> sample();   // empty on the first call
private:
    struct Snapshot { double at = 0, system_busy = 0, system_total = 0; bool system_ok = false; std::map<std::string, std::pair<unsigned long, double>> processes; };
    std::map<std::string, unsigned long> roles() const;
    std::string pid_file_;
    std::optional<Snapshot> last_;
};

std::string format_cpu(const std::map<std::string, double>& cpu);

class HealthLog {
public:
    using Sampler = std::function<std::map<std::string, double>()>;
    HealthLog(std::string path = "", double interval = 10.0, double heartbeat = 60.0, Sampler sampler = nullptr);
    void delivery(double seconds);   // a voice burst reached the audio service `seconds` after the RF backend built it
    void ran_dry(int channel, double now);
    void arrival(int channel, long long missed, bool in_buffer, double now, std::optional<double> rf_gap = std::nullopt);
    // the line due for this interval; the counters restart
    std::optional<std::string> collect(double now, long long underflows, long long trims);
    void append(const std::string& line);
    const std::string& path() const { return path_; }
private:
    void reset_counts();
    void forget_stale(double now);
    std::string path_;
    double interval_, heartbeat_;
    Sampler sampler_;
    CpuSampler cpu_;
    std::map<int, double> dry_at_, last_arrival_;
    std::vector<double> dry_late_;
    long long dry_rf_ = 0, late_gaps_ = 0, deliver_late_ = 0;
    double max_late_ = 0, deliver_max_ = 0;
    std::optional<double> next_at_;
    double heartbeat_at_ = 0;
    long long last_underflows_ = 0, last_trims_ = 0;
};

std::string default_health_log_path();

}  // namespace audio
}  // namespace t98
