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
#include "compare_session.hpp"

#include <chrono>
#include <cmath>
#include <ctime>
#include <filesystem>

#include "u8fs.hpp"

namespace t98 {
namespace {
using json = nlohmann::ordered_json;
}

CompareSession::~CompareSession() {
    for (auto& worker : workers_) if (worker.joinable()) worker.join();
}

json CompareSession::status(bool can_run) const {
    json out = view_;
    out["running"] = run_.has_value();
    out["form"] = form_;
    out["total"] = gain_compare::total_text(form_["candidates"].get<std::string>(), form_["dwell_min"].get<int>(), form_["rounds"].get<int>());
    out["can_run"] = can_run;
    out["intro"] = gain_compare::kIntro;
    json headers = json::array();
    for (const char* h : gain_compare::kHeaders) headers.push_back(h);
    out["headers"] = headers;
    out["table_tip"] = gain_compare::kTableTip;
    out["candidates_tip"] = gain_compare::kCandidatesTip;
    out["dwell_tip"] = gain_compare::kDwellTip;
    out["rounds_tip"] = gain_compare::kRoundsTip;
    out["dwell_range"] = json::array({1, 60});
    out["rounds_range"] = json::array({1, 10});
    return out;
}

void CompareSession::start(CompareEnv& env, double now, double wall, std::optional<double> floor) {
    if (run_) throw std::runtime_error("比較は既に実行中です。");
    if (!env.can_run) throw std::runtime_error("受信を開始してから実行してください。");
    try { settings_ = gain_compare::check_start(form_["candidates"].get<std::string>()); }
    catch (const std::invalid_argument& e) { throw std::runtime_error(e.what()); }
    run_.emplace(settings_, form_["dwell_min"].get<int>() * 60.0, form_["rounds"].get<int>());
    view_ = {{"status", ""}, {"rows", json::array()}, {"best", nullptr}, {"summary", ""}, {"analysing", false}, {"labels", json::array()}};
    next_ = 0.0;
    tick(now, wall, floor, env);
}

void CompareSession::finish(const std::string& message, CompareEnv& env) {
    std::optional<gain_compare::Run> run = std::move(run_);
    run_.reset();
    if (env.running) env.restore_gain();
    if (env.message().compare(0, std::string("ゲイン比較:").size(), "ゲイン比較:") == 0) env.set_message("");
    view_["status"] = message + " 元のゲイン設定に戻しました。集計しています…";
    view_["analysing"] = true;
    if (!run) return;
    std::vector<gain_compare::Window> windows = run->windows;
    const std::string data_dir = env.data_dir;
    workers_.emplace_back([this, message, windows, data_dir] {
        Done done;
        done.message = message;
        try {
            done.results = gain_compare::analyze(data_dir, windows);
            done.path = gain_compare::save_results((std::filesystem::path(P(data_dir)) / "gain_compare").u8string(), windows, done.results);
        } catch (const std::exception& e) {
            done.failed = true;
            done.error = e.what();
        }
        std::lock_guard<std::mutex> lock(mutex_);
        done_ = std::move(done);
    });
}

bool CompareSession::tick(double now, double wall, std::optional<double> floor, CompareEnv& env) {
    bool changed = false;
    std::optional<Done> done;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        done = std::move(done_);
        done_.reset();
    }
    if (done) {
        if (done->failed) {
            view_["status"] = done->message + " 集計できませんでした: " + done->error;
            view_["analysing"] = false;
        } else {
            json labels = json::array(), rows = json::array();
            for (const auto& r : done->results) labels.push_back(r.label);
            for (const auto& row : gain_compare::result_rows(done->results)) rows.push_back(row);
            const auto best = gain_compare::best_index(done->results);
            view_ = {{"status", done->message + " 元のゲイン設定に戻しました。"}, {"rows", rows}, {"best", best ? json(*best) : json(nullptr)},
                     {"summary", gain_compare::summary_text(done->message, done->results, done->path)}, {"analysing", false}, {"labels", labels}};
        }
        changed = true;
    }
    if (!run_ || now < next_) return changed;
    next_ = now + 1.0;
    if (!env.can_run) { finish("受信が止まったため中止しました。", env); return true; }
    if (const auto setting = run_->tick(now, wall, floor)) env.apply_gain(*setting);
    if (run_->finished()) { finish("比較が終わりました。", env); return true; }
    view_["status"] = gain_compare::progress_text(*run_, now);
    return true;
}

bool CompareSession::apply(const std::string& action, const nlohmann::json& request, CompareEnv& env, double now, std::optional<double> floor, bool& publish) {
    publish = false;
    const double wall = std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
    if (action == "gain_compare_form") {
        json form = form_;
        const struct { const char* key; int low, high; } ranges[] = {{"dwell_min", 1, 60}, {"rounds", 1, 10}};
        for (const auto& r : ranges) {
            const auto it = request.find(r.key);
            if (it == request.end()) continue;
            if (!it->is_number_integer() || it->get<long long>() < r.low || it->get<long long>() > r.high) throw std::runtime_error("Invalid gain comparison setting");
            form[r.key] = it->get<long long>();
        }
        if (const auto it = request.find("candidates"); it != request.end()) {
            if (!it->is_string() || it->get_ref<const std::string&>().size() > 200) throw std::runtime_error("Invalid gain comparison setting");
            form["candidates"] = it->get<std::string>();
        }
        if (run_) throw std::runtime_error("比較中は変更できません。");
        form_ = form;
        return true;
    }
    if (action == "gain_compare_start") { start(env, now, wall, floor); publish = true; return true; }
    if (action == "gain_compare_stop") {
        if (run_ && !run_->finished()) {
            run_->stop(wall);
            finish("中止しました。ここまでの結果を表示します。", env);
            publish = true;
        }
        return true;
    }
    if (action == "gain_compare_use") {
        const auto row = request.find("row");
        const auto& labels = view_["labels"];
        if (row == request.end() || !row->is_number_integer() || row->get<long long>() < 0 || row->get<long long>() >= static_cast<long long>(labels.size()))
            throw std::runtime_error("表で使う設定の行を選んでください。");
        const std::string label = labels[static_cast<std::size_t>(row->get<long long>())].get<std::string>();
        const auto setting = std::find_if(settings_.begin(), settings_.end(), [&](const gain_compare::GainSetting& s) { return s.label() == label; });
        if (setting == settings_.end()) throw std::runtime_error("その設定は見つかりません。");
        env.use_gain(*setting);
        view_["status"] = "ゲインを「" + setting->label() + "」にしました（プロファイルにも保存しました）。";
        return true;
    }
    if (action == "gain_compare_folder") {
        const std::string folder = (std::filesystem::path(P(env.data_dir)) / "gain_compare").u8string();
        std::error_code ec;
        std::filesystem::create_directories(P(folder), ec);
        env.open_folder(folder);
        return true;
    }
    return false;
}

}  // namespace t98
