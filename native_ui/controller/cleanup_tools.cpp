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
// データ整理 (stage 4i-5): the cleanup status key, its requests and the automatic clean of core/ui/controller.py (_cleanup_*, cleanup_view / refresh / settings /
// delete / run_now). Members of Controller; replayed against the Python (tests/test_controller_app.py, tests/test_controller_cleanup.py).
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <thread>

#include "audio_settings.hpp"
#include "controller_app.hpp"
#include "data_cleanup.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace {
using json = nlohmann::ordered_json;
namespace dc = cleanup;

std::string round1(double value) { char b[64]; std::snprintf(b, sizeof b, "%.1f", value); return b; }
}  // namespace

dc::Layout Controller::cleanup_layout() const {
    const nlohmann::json value = pref("dqpsk/directory", "data/dqpsk");
    std::string dqpsk = value.is_null() ? "" : python_str(value);
    if (dqpsk.empty()) dqpsk = "data/dqpsk";
    return dc::Layout(audio_->data_dir(), resolve_data_dir(dqpsk, options_.app_root));
}

std::pair<bool, dc::Policy> Controller::cleanup_policy() const {
    return dc::policy_from([this](const std::string& name, const nlohmann::json& fallback) { return pref(name, fallback); });
}

bool Controller::cleanup_start(const dc::Selection& plan, bool automatic) {
    if (options_.memory_preferences) throw std::runtime_error("模擬モードではデータを削除しません。");
    if (plan.empty() || cleanup_busy_.exchange(true)) return false;
    if (cleanup_thread_.joinable()) cleanup_thread_.join();
    const dc::Layout layout = cleanup_layout();
    const dc::Recycler recycler = options_.fake_recycle ? dc::Recycler([](const std::vector<std::string>& paths) {
        std::error_code ec;
        for (const auto& p : paths) std::filesystem::remove_all(P(p), ec);
        return 0;
    }) : dc::shell_recycler();
    cleanup_message_ = "ごみ箱へ移しています…";
    cleanup_thread_ = std::thread([this, layout, plan, automatic, recycler] {
        dc::Result result;
        try {
            result = dc::clean(layout, plan, recycler);
        } catch (const std::exception& e) {   // no recycle bin, …
            result.errors.emplace_back("", e.what());
        }
        result.automatic = automatic;
        {
            std::lock_guard<std::mutex> lock(cleanup_mutex_);
            cleanup_result_ = std::move(result);
        }
        cleanup_busy_ = false;
    });
    return true;
}

void Controller::cleanup_tick() {
    std::optional<dc::Result> result;
    {
        std::lock_guard<std::mutex> lock(cleanup_mutex_);
        result.swap(cleanup_result_);
    }
    const double now = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
    if (result) {
        const std::string text = dc::summary_text(*result);
        if (result->automatic) {
            std::time_t t = std::time(nullptr);
            std::tm local{};
            localtime_s(&local, &t);
            char stamp[32];
            std::strftime(stamp, sizeof stamp, "%Y-%m-%d %H:%M", &local);
            preferences_->set("cleanup/last_run", std::string(stamp) + "\xE3\x80\x80" + text);
            message_ = "自動削除: " + text;
        }
        cleanup_message_ = text + (result->errors.empty() ? std::string() : "\n" + dc::failure_detail(*result));
        if (cleanup_open_) cleanup_refresh();
        publish_status();
    }
    if (options_.memory_preferences || now < cleanup_next_) return;
    cleanup_next_ = now + 3600;
    const auto [enabled, policy] = cleanup_policy();
    if (enabled && policy.active()) {
        const dc::Inventory inventory(cleanup_layout());
        cleanup_start(dc::plan_auto(inventory, policy), true);
    }
}

void Controller::cleanup_refresh() { cleanup_inventory_ = std::make_shared<dc::Inventory>(cleanup_layout()); }

json Controller::cleanup_status() const {
    const auto [enabled, policy] = cleanup_policy();
    json keep = json::object();
    for (const auto& kind : dc::kKinds) keep[kind] = policy.keep_days.at(kind);
    json kinds = json::array();
    for (const auto& kind : dc::kKinds) kinds.push_back(json::array({kind, dc::kind_label(kind), dc::kind_short(kind)}));
    const nlohmann::json last_run = pref("cleanup/last_run", "");
    json result = {{"open", cleanup_open_}, {"auto", enabled}, {"keep_days", keep}, {"cap_gb", std::strtod(round1(static_cast<double>(policy.cap_bytes) / static_cast<double>(1LL << 30)).c_str(), nullptr)},
                   {"cap_kinds", policy.cap_kinds}, {"last_run", last_run.is_null() || (last_run.is_string() && last_run.get<std::string>().empty()) ? std::string() : python_str(last_run)},
                   {"busy", cleanup_busy_.load()}, {"message", cleanup_message_}, {"allowed", !options_.memory_preferences}, {"kinds", kinds}};
    if (!cleanup_open_ || !cleanup_inventory_) return result;
    const dc::Inventory& inventory = *cleanup_inventory_;
    const dc::Selection plan = policy.active() ? dc::plan_auto(inventory, policy) : dc::Selection();
    json rows = json::array();
    for (const auto& day : inventory.days()) {
        json counts = json::object(), bytes = json::object(), sizes = json::object();
        long long total = 0;
        for (const auto& kind : dc::kKinds) {
            const auto u = inventory.usage(kind, day);
            counts[kind] = u.count;
            bytes[kind] = u.bytes;
            sizes[kind] = dc::format_bytes(u.bytes);
        }
        for (const auto& kind : dc::kCapKinds) total += inventory.usage(kind, day).bytes;
        rows.push_back({{"day", day}, {"counts", counts}, {"bytes", bytes}, {"sizes", sizes}, {"total", dc::format_bytes(total)}});
    }
    json plan_json = json::array();
    for (const auto& [kind, day] : plan) plan_json.push_back(json::array({kind, day}));
    result["folder"] = inventory.layout.data_dir;
    result["total"] = dc::total_text(inventory);
    result["rows"] = rows;
    result["preview"] = dc::plan_preview(inventory, policy, plan);
    result["plan"] = plan_json;
    result["plan_lines"] = dc::plan_lines(inventory, plan);
    return result;
}

bool Controller::cleanup_request(const std::string& action, const nlohmann::json& request) {
    if (action == "cleanup_view") {
        const auto it = request.find("open");
        if (it == request.end() || !it->is_boolean()) throw std::runtime_error("Invalid data cleanup request");
        cleanup_open_ = it->get<bool>();
        if (cleanup_open_) cleanup_refresh(); else cleanup_inventory_.reset();
    } else if (action == "cleanup_refresh") {
        cleanup_refresh();
    } else if (action == "cleanup_settings") {
        std::vector<std::pair<std::string, nlohmann::json>> changes;
        auto bad = [] { return std::runtime_error("Invalid data cleanup setting"); };
        if (request.contains("auto")) {
            if (!request["auto"].is_boolean()) throw bad();
            changes.emplace_back("cleanup/auto", request["auto"]);
        }
        if (request.contains("keep_days") && !request["keep_days"].is_null()) {
            const auto& keep = request["keep_days"];
            if (!keep.is_object()) {
                if (keep.is_array() || keep.is_string()) { if (!keep.empty()) throw bad(); } else if (!(keep.is_boolean() && !keep.get<bool>()) && !(keep.is_number() && keep.get<double>() == 0)) throw bad();
            } else {
                for (const auto& [kind, days] : keep.items()) {
                    if (std::find(dc::kKinds.begin(), dc::kKinds.end(), kind) == dc::kKinds.end() || !days.is_number_integer() || days.get<long long>() < 0 || days.get<long long>() > 3650) throw bad();
                    changes.emplace_back("cleanup/keep_days/" + kind, days);
                }
            }
        }
        if (request.contains("cap_gb")) {
            const auto& cap = request["cap_gb"];
            if (cap.is_boolean() || !cap.is_number() || !(cap.get<double>() >= 0 && cap.get<double>() <= 100000)) throw bad();
            changes.emplace_back("cleanup/cap_gb", std::strtod(round1(cap.get<double>()).c_str(), nullptr));
        }
        if (request.contains("cap") && !request["cap"].is_null()) {
            const auto& cap = request["cap"];
            if (!cap.is_object()) { if (!((cap.is_array() || cap.is_string()) && cap.empty()) && !(cap.is_boolean() && !cap.get<bool>()) && !(cap.is_number() && cap.get<double>() == 0)) throw bad(); }
            else for (const auto& [kind, on] : cap.items()) {
                if (std::find(dc::kCapKinds.begin(), dc::kCapKinds.end(), kind) == dc::kCapKinds.end() || !on.is_boolean()) throw bad();
                changes.emplace_back("cleanup/cap/" + kind, on);
            }
        }
        if (changes.empty()) throw bad();
        for (const auto& [name, value] : changes) preferences_->set(name, value);
    } else if (action == "cleanup_delete") {
        const auto items = request.find("items");
        auto invalid = [] { return std::runtime_error("Invalid selection"); };
        if (items == request.end() || !items->is_array() || items->size() > 100000) throw invalid();
        dc::Selection selection;
        for (const auto& item : *items) {
            if (!item.is_array() || item.size() != 2 || !item[0].is_string() || !item[1].is_string() || item[1].get_ref<const std::string&>().size() != 10 ||
                std::find(dc::kKinds.begin(), dc::kKinds.end(), item[0].get<std::string>()) == dc::kKinds.end()) throw invalid();
            if (cleanup_inventory_ && !cleanup_inventory_->targets(item[0].get<std::string>(), item[1].get<std::string>()).empty()) selection.emplace_back(item[0].get<std::string>(), item[1].get<std::string>());
        }
        if (selection.empty()) throw std::runtime_error("削除するデータがありません。");
        cleanup_start(selection, false);
    } else if (action == "cleanup_run_now") {
        const auto [enabled, policy] = cleanup_policy();
        dc::Selection plan;
        if (policy.active()) plan = dc::plan_auto(cleanup_inventory_ ? *cleanup_inventory_ : dc::Inventory(cleanup_layout()), policy);
        if (plan.empty()) throw std::runtime_error("今の設定で削除されるものはありません。");
        cleanup_start(plan, false);
    } else {
        return false;
    }
    return true;
}

}  // namespace t98
