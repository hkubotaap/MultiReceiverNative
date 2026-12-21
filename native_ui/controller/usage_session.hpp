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
// The usage monitor as the window sees it: the C++ twin of the usage part of core/ui/controller.py (_feed_usage, _usage_status, _usage_row,
// _permit_status, _bulk_status, _rules_view, _congestion_status, _permit_change, _bulk_apply, _save_rules and the usage_* requests).
// Replayed against a Python Controller (tests/test_controller_usage_status.py).
#pragma once
#include <functional>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

#include <memory>

#include "bands.hpp"
#include "json.hpp"
#include "usage_rules.hpp"

extern "C" {
#include "quality_view.h"
#include "usage_report.h"
}

namespace t98 {

struct UsageView {
    std::string filter = "all", tab = "calls", sort = "average", group = "csm", metric = "loss", search;
    int range = 60, days = 7, sync_days = 7, min_calls = 0;
    bool active_only = true, measured_only = false, shared_axis = true, shared_level = true;
    std::optional<std::string> selected;
};

// A request the monitor refuses (Python's ValueError): the controller shows the message
struct UsageError : std::invalid_argument { using std::invalid_argument::invalid_argument; };

class UsageSession {
public:
    static constexpr int UsageRows = 500, CongestionBins = 180;
    static constexpr double UsageRefreshSec = 1.0, CongestionRefreshSec = 2.0, QualityRefreshSec = 5.0, RulesRefreshSec = 5.0;

    explicit UsageSession(UsageRecorder& recorder);
    UsageRecorder& usage;
    // the waterfall columns of the running raster (Controller._usage_columns)
    std::function<std::vector<UsageColumn>()> columns;

    // the built-in and user bands (the channel names of the 通話の頭 tab); read once, when the tab is first shown
    std::function<std::vector<Band>()> bands;
    // the controller's hooks: a preference changed, a file to show (the printable report), a recording to open in the 記録確認ツール
    std::function<void(const std::string& key, const nlohmann::json& value)> set_preference;
    std::function<void(const std::string& path)> open_file, open_recording;
    std::string message;   // the status line the request left (Controller.message)
    bool mock = false;     // the demo mode: its recordings and tools do not exist

    std::optional<UsageView> view;
    std::int64_t rules_version = 1, rules_saves = 0;
    nlohmann::ordered_json rules_status;     // {text, error}
    nlohmann::ordered_json permit_status = {{"text", ""}, {"error", false}, {"saves", 0}, {"dialog", ""}};
    nlohmann::ordered_json rule_merge = {{"saves", 0}, {"cells", nullptr}};

    // Controller._feed_usage after the timeline is built: true when the status must be published again
    bool after_feed(const std::vector<CallRecord>& alerts, double monotonic_now);
    // the rules file was changed by another tool
    void reload_rules(const std::string& note);
    // the `usage` status value
    nlohmann::ordered_json status(double now, double monotonic_now);
    // The usage_* requests that need nothing outside the monitor; throws UsageError. Returns false when `action` is not one of them.
    bool apply(const std::string& action, const nlohmann::json& request);

    std::vector<CallRecord> selected_calls() const;
    // the raw recording of a call (usage_monitor.find_recording): a path, or empty
    static std::string find_recording(const std::string& data_dir, const CallRecord& call);

private:
    nlohmann::ordered_json usage_row(const CallRecord& call, double now);
    nlohmann::ordered_json permit_status_panel();
    nlohmann::ordered_json bulk_status() const;
    nlohmann::ordered_json rules_view() const;
    nlohmann::ordered_json congestion_status(const UsageView& v, double now) const;
    nlohmann::ordered_json rules_loaded_text(const std::vector<std::string>& errors) const;
    void permit_answer(bool ok, const std::string& message, const std::vector<int>& changed, const std::string& dialog);
    std::vector<int> rules_file_changed();
    void permit_change(const std::string& action, const nlohmann::json& request);
    void bulk_apply(const nlohmann::json& request);
    bool save_rules(const nlohmann::json& rows);

    nlohmann::ordered_json quality_status(const UsageView& v, double now);
    nlohmann::ordered_json sync_status(int days, double now);
    static bool one_of_presets(const std::string& value);
    nlohmann::ordered_json report_status();
    void report_open(const nlohmann::json& request);
    void report_export(const nlohmann::json& request);
    struct Day { int year = 0, month = 0, day = 0; };
    struct Report { std::string preset; Day first, last; };
    std::optional<Report> report_;
    struct QualityDeleter { void operator()(QualityLogC* q) const { qv_free(q); } };
    std::unique_ptr<QualityLogC, QualityDeleter> quality_;
    std::vector<std::pair<std::int64_t, std::string>> plan_labels_;   // PLAN_BY_FREQUENCY: frequency -> label
    bool plan_ready_ = false;
    double published_ = 0.0;
    std::vector<std::pair<std::int64_t, CallRecord>> shown_;    // row id -> call, in display order (for 録音を再生 and the selection)
    std::vector<std::int64_t> selected_;
    std::vector<PrRule> permit_rules_;                           // the rules of the first selected call's CSM, as last shown
    std::optional<std::pair<std::vector<BulkProposal>, int>> bulk_;
};

}  // namespace t98
