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
// The usage monitor's call tracking and recording: the C++ twin of app/usage_monitor.py (CallRecord, UsageMonitor, RadioStats, call_log
// writing) and app/usage_recorder.py (UsageRecorder: rule files, the daily logs, the alert cooldown). The permit rules, the call-log rows and
// the log reader are the C parts (native_ui/src/permit_rules.c, call_log.c). Replayed against the Python (tests/test_controller_usage.py).
#pragma once
#include <array>
#include <cstdint>
#include <deque>
#include <functional>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

#include "aggregator.hpp"
#include "occupancy_tracker.hpp"
#include "json.hpp"

extern "C" {
#include "permit_rules.h"
}

namespace t98 {

// A waterfall column (app/channel_column.Column): the channel's slot, number, group and frequency.
struct UsageColumn {
    int channel_id = 0, number = 0;
    std::string group = "CH";
    std::optional<double> frequency_hz;
    std::string label() const;
};

enum Verdict { VPending = 0, VOk = 1, VViolation = 2, VUnregistered = 3, VUnverified = 4, VNoCsm = 5 };
const char* verdict_name(int verdict);    // "OK" "VIOLATION" ...
const char* verdict_label(int verdict);   // 適合 違反 ...

// The verdict of `call` against `rules` (the rules of its CSM): usage_monitor.evaluate. reasons / note are filled when given.
int evaluate_call(const struct CallRecord& call, const std::vector<PrRule>& rules, std::vector<std::string>* reasons = nullptr,
                  std::string* note = nullptr);

// One validated reception_quality snapshot (reception_quality.validated_snapshot)
struct ReceptionSnapshot {
    std::string session, csm;
    std::int64_t counts[7] = {0, 0, 0, 0, 0, 0, 0};   // received lost loss_unknown voice fec_bad unknown fec_unknown
    std::int64_t max_gap_ms = 0;
    double started = 0.0, updated = 0.0;
};
std::optional<ReceptionSnapshot> validated_reception(const nlohmann::json& value);

struct CallRecord {
    std::int64_t uid = 0;   // stable while the call is kept (the Python rows use id(call))
    int channel_id = 0;
    std::string channel_label;
    std::optional<double> frequency_hz;
    double started = 0.0, last_open = 0.0;
    std::optional<std::string> csm;
    std::optional<std::int64_t> user_code;
    std::optional<bool> encrypted;
    std::optional<std::int64_t> key;
    int verdict = VPending;
    std::vector<std::string> reasons;
    std::string rule_note;
    bool ended = false, alerted = false, key_estimated = false, data = false;
    std::vector<PrChannel> channel_keys;
    double level_sum = 0.0, crc_sum = 0.0;
    int level_count = 0, crc_count = 0;
    std::optional<std::array<std::int64_t, 8>> reception;   // received lost loss_unknown voice fec_bad unknown fec_unknown max_gap_ms
    std::map<std::string, ReceptionSnapshot> reception_sessions;

    double duration() const { return last_open - started > 0.0 ? last_open - started : 0.0; }
    void add_reception(const nlohmann::json& snapshot, bool allow_new = true);
    void add_quality(const nlohmann::json& level_db, const nlohmann::json& crc_percent);
};

class UsageMonitor {
public:
    std::vector<PrRule> rules;
    std::size_t history_size = 5000, noise_history_size = 500;
    std::vector<CallRecord> calls;              // live calls in the order they began (Python dict order)
    std::deque<CallRecord> finished, noise;     // newest first
    std::int64_t noise_total = 0;

    UsageMonitor() { set_rules({}); }
    // Replace the rules and judge the live and kept calls again; returns the new verdicts of the calls that changed (live calls first)
    std::vector<int> set_rules(std::vector<PrRule> new_rules);
    std::vector<PrRule> rules_for(const std::string& csm) const;
    std::map<int, std::int64_t> counts() const;            // verdict -> finished calls (CSM不明: all since start)
    std::vector<const CallRecord*> history() const;        // every kept finished call, newest first
    std::vector<const CallRecord*> live() const;           // newest first
    // One poll: fold the channels in. alerts = calls that newly failed (copies), ended = calls that just finished (copies).
    void update(const std::map<int, ChannelView>& channels, const std::vector<UsageColumn>& columns, double now,
                std::vector<CallRecord>& alerts, std::vector<CallRecord>& ended);
    std::vector<CallRecord> finish_all();
    void restore(std::vector<CallRecord> calls);           // ended calls, oldest first
    void reset_counts();
    void judge(CallRecord& call) const;

private:
    CallRecord finish(int channel_id);
    void keep(const CallRecord& call);
    std::map<std::string, std::vector<PrRule>> by_csm_;
};

// monitor/radio_stats.json: all-time call count and last call per CSM
class RadioStats {
public:
    std::map<std::string, std::pair<std::int64_t, double>> calls;   // csm -> (count, last call end)
    void add(const CallRecord& call);
    std::pair<std::int64_t, std::optional<double>> get(const std::string& csm) const;
    static RadioStats from_logs(const std::string& log_dir);
    static RadioStats load(const std::string& path, const std::string& log_dir, bool build = true);
    bool save(const std::string& path) const;
};

// the daily log (usage_YYYY-MM-DD.csv)
std::string call_log_path(const std::string& directory, double wall_time);
bool append_call_log(const std::string& directory, const CallRecord& call, double wall_start, const std::map<std::string, std::string>& aliases);
std::vector<CallRecord> read_call_log(const std::string& path);
// The permit rules and the CSM aliases of a data folder (load_rules / load_csm_aliases)
std::vector<PrRule> load_rules(const std::string& path, std::vector<std::string>* errors = nullptr);
std::map<std::string, std::string> load_csm_aliases(const std::string& path);

class UsageRecorder {
public:
    using Notify = std::function<void(const std::string& title, const std::string& body)>;
    static constexpr double RulesCheckSec = 2.0;
    static constexpr int DefaultCooldownMin = 10;
    static constexpr double StateSaveSec = 300.0;   // the congestion history is written this often (and on stop / close)

    UsageRecorder(std::function<std::string()> data_dir_of, Notify notify, bool enabled = true, bool notify_alerts = true,
                  int cooldown_minutes = DefaultCooldownMin);
    bool enabled = true, notify_alerts = true;
    int cooldown_minutes = DefaultCooldownMin;
    UsageMonitor monitor;
    RadioStats stats;
    OccupancyTracker tracker;
    std::map<std::string, std::string> aliases;
    std::vector<std::int64_t> channel_ids;
    std::vector<UsageColumn> columns;
    std::map<int, std::string> labels;   // channel id -> the column label without " CH"
    std::set<int> open_ids;

    std::string log_dir() const;
    std::string stats_path() const;
    std::string occupancy_path() const;
    std::string rules_path() const;
    std::string data_dir_of_public() const { return data_dir_of_(); }   // the data folder (recordings live in its raw/ folders)
    void note_rules_saved() { rules_stamp_ = file_stamp(); }   // the monitor already follows the file it just wrote
    // (rules, errors, calls whose verdict changed): read the permit list and the aliases into the monitor
    std::size_t load_rules(std::vector<std::string>* errors = nullptr, std::vector<int>* changed = nullptr);
    bool rules_file_changed(double now);          // at most every RulesCheckSec
    void restore_history();                       // today's finished calls from the daily log
    void log_calls(const std::vector<CallRecord>& calls);
    // One poll. receiving == false (the stack stopped) pauses the congestion clock. monotonic: the monotonic clock in seconds (the save timer).
    // Returns the calls that newly failed their permit (already notified when notify_alerts).
    std::vector<CallRecord> feed(const std::map<int, ChannelView>& channels, const std::vector<UsageColumn>& columns, double now,
                                 bool receiving = true, double monotonic = 0.0);
    void set_columns(const std::vector<UsageColumn>& columns);
    void save_state(double monotonic = 0.0);   // write the congestion history (periodically, and when receiving stops or the window closes)
    bool alert(const CallRecord& call, double now);
    bool set_enabled(bool enabled);
    std::vector<CallRecord> finish_live_calls();

private:
    using StampPair = std::pair<std::optional<std::pair<long long, long long>>, std::optional<std::pair<long long, long long>>>;
    StampPair file_stamp() const;
    std::function<std::string()> data_dir_of_;
    Notify notify_;
    std::map<std::tuple<std::string, int, std::vector<std::string>>, double> alert_last_;
    std::map<std::tuple<std::string, int, std::vector<std::string>>, int> alert_suppressed_;
    std::optional<StampPair> rules_stamp_;
    double rules_checked_ = 0.0, saved_at_ = 0.0;
};

}  // namespace t98
