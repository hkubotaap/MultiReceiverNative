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
// プロファイルの道具 (stage 4i-2): the profile file requests (profile_create / open / rename / duplicate / delete / assign) of core/ui/controller.py with
// Controller._select_profile. Members of Controller; replayed against the Python (tests/test_controller_app.py).
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <map>
#include <set>

#include "controller_app.hpp"
#include "device_calibration.hpp"
#include "config_preview.hpp"
#include "profile_edit.hpp"
#include "profile_files.hpp"
#include "reception_plan.hpp"
#include "toml.hpp"
#include "u8fs.hpp"

namespace t98 {
namespace {
using json = nlohmann::json;

std::string strip(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r\n\v\f");
    return b == std::string::npos ? std::string() : s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
}

std::string signed_g(double value) { char b[64]; std::snprintf(b, sizeof b, "%+g", value); return b; }
}  // namespace

// Controller._select_profile: use `path` (a new, renamed or opened profile; "" for none) as the profile action does
void Controller::select_profile(const std::string& path) {
    const std::string old = profile_;
    profile_ = path;
    try {
        configure();
    } catch (...) {
        profile_ = old;
        configure();
        throw;
    }
    preferences_->set("profile_path", profile_);
    publish_idle();
    if (options_.follower)   // the follower keeps its own view of the profile (its status shows the preview and the presets)
        options_.follower->send(profile_.empty() ? json{{"action", "profile"}, {"value", ""}} : json{{"action", "profile_open"}, {"path", profile_}});
}

// action reception_plan: one choice of the profile's [reception] tables (core.rf.reception_plan.write)
bool Controller::reception_request(const std::string& action, const json& request) {
    if (action != "reception_plan") return false;
    if (profile_.empty()) throw std::runtime_error("プロファイルを選んでください。");
    const auto band_it = request.find("band"), field_it = request.find("field"), value_it = request.find("value");
    const std::string band = band_it == request.end() ? std::string() : (band_it->is_string() ? band_it->get<std::string>() : std::string(""));
    if (band == "" || field_it == request.end() || !field_it->is_string() || value_it == request.end() || !value_it->is_string()) throw std::runtime_error("Invalid reception setting");
    const std::string name = field_it->get<std::string>(), value = value_it->get<std::string>();
    static const std::set<std::string> switches = {"fsk", "dqpsk", "iq_channel", "iq_manual", "iq_trigger"};
    static const std::map<std::string, std::set<std::string>> fields = {{"codec", {"auto", "ambe2", "ralcwi", "tokuder"}}, {"modulation", {"auto", "4fsk", "pi4qpsk"}}};
    if (switches.count(name)) {
        if (value != "on" && value != "off" && value != "auto") throw std::runtime_error("受信方式の値が不正です。");
    } else if (!fields.count(name) || !fields.at(name).count(value)) {
        throw std::runtime_error("受信方式の値が不正です。");
    }
    if (!band.empty() && !find_band(load_bands(options_.custom_bands), band)) throw std::runtime_error("帯域 " + band + " はありません。");
    std::error_code ec;
    if (!std::filesystem::is_regular_file(P(profile_), ec)) throw std::runtime_error("プロファイルを選んでください。");
    const json stored = value == "auto" ? json(nullptr) : switches.count(name) ? json(value == "on") : json(value);
    edit_profile(profile_, {{band.empty() ? "reception" : "reception." + band, name, stored}});
    {   // the file must still parse
        std::ifstream in(P(profile_), std::ios::binary);
        json document;
        std::string error;
        if (!parse_toml(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), document, &error)) throw std::runtime_error(error);
        parse_reception(document.contains("reception") ? document["reception"] : json(nullptr));
    }
    if (state_ == "running" && supervisor_) {
        audio_->configure_backend(profile_, band_, options_.custom_bands);   // codecs apply live
        message_ = "受信方式を変更しました。コーデックは受信中のchへすぐ反映します（変調方式は次の受信開始から）。";
    } else {
        message_ = "受信方式を保存しました（次の受信開始から反映）。";
    }
    if (options_.follower) options_.follower->send(json{{"action", "profile_open"}, {"path", profile_}});   // its reception tab reads the file again
    return true;
}

void Controller::detect_start(const std::string& purpose) {
    if (sdr_detect_["running"].get<bool>()) return;
    sdr_detect_ = {{"running", true}, {"purpose", purpose}, {"devices", json::array()}, {"error", ""}, {"note", ""}};
    auto work = [this, purpose] {
        DetectResult result;
        try { result = options_.detect_hook ? options_.detect_hook() : detect_sdrs(options_.app_root); }
        catch (const std::exception& e) { result.loaded = false; result.error = e.what(); }
        std::lock_guard<std::mutex> lock(detect_mutex_);
        detect_result_ = std::make_pair(purpose, std::move(result));
    };
    if (detect_thread_.joinable()) detect_thread_.join();
    if (options_.detect_sync) { work(); detect_tick(); return; }
    detect_thread_ = std::thread(work);
}

// Controller._detect_tick: report a finished detection
void Controller::detect_tick() {
    std::optional<std::pair<std::string, DetectResult>> found;
    {
        std::lock_guard<std::mutex> lock(detect_mutex_);
        found.swap(detect_result_);
    }
    if (!found) return;
    const std::string purpose = found->first;
    const DetectResult& result = found->second;
    std::string error = result.error, note;
    json listed = json::array();
    for (const auto& d : result.devices) listed.push_back({{"driver", d.driver}, {"label", d.label}, {"serial", d.serial}});
    const std::string driver = sdr_settings_.contains("driver") && sdr_settings_["driver"].is_string() && !sdr_settings_["driver"].get<std::string>().empty() ? sdr_settings_["driver"].get<std::string>() : "rtlsdr";
    if (!result.loaded) {
        listed = json::array();
    } else if (purpose == "assign") {
        json kept = json::array();
        for (const auto& d : listed) if (d["driver"] == driver && !d["serial"].get<std::string>().empty()) kept.push_back(d);
        listed = kept;
        if (listed.empty()) error = "このプロファイルの種類（" + driver + "）で、シリアル番号を持つ機器が見つかりません。\n接続と、他のプログラムが使っていないかを確認してください。" + (error.empty() ? std::string() : "\n\n" + error);
    } else if (result.devices.empty()) {
        if (error.empty()) error = "RTL-SDR / HackRFの機器が見つかりません。";
    } else if (!profile_.empty()) {
        std::set<std::string> present;
        for (const auto& d : result.devices) present.insert(d.driver);
        std::string names;
        for (const auto& n : present) names += (names.empty() ? "" : ", ") + n;
        note = present.count(driver) ? "プロファイルの種類（" + driver + "）の機器がつながっています。" : "⚠ プロファイルの種類（" + driver + "）の機器が見つかりません（見つかった種類: " + names + "）。";
    }
    sdr_detect_ = {{"running", false}, {"purpose", purpose}, {"devices", listed}, {"error", error}, {"note", note}};
    publish_status();
}

// Controller._profile_tools
json Controller::profile_tools_status() const {
    namespace fs = std::filesystem;
    const std::string driver = sdr_settings_.contains("driver") && sdr_settings_["driver"].is_string() && !sdr_settings_["driver"].get<std::string>().empty() ? sdr_settings_["driver"].get<std::string>() : "rtlsdr";
    std::optional<std::string> serial;
    if (!profile_.empty() && sdr_settings_.contains("device_args") && sdr_settings_["device_args"].is_string()) serial = profile_files::device_serial(sdr_settings_["device_args"].get<std::string>());
    const std::string device = serial ? driver + "・シリアル " + *serial : !profile_.empty() ? driver + "（つながっている最初の1台）" : "既定の設定（機器は指定なし）";
    std::error_code ec;
    std::string stamp = "-";
    if (!profile_.empty()) { const auto t = fs::last_write_time(P(profile_), ec); if (!ec) stamp = std::to_string(t.time_since_epoch().count()); }
    const std::string key = profile_ + "|" + stamp + "|" + band_ + "|" + (freq_err_ ? python_str(json(*freq_err_)) : "None");
    if (key != preview_key_) {   // read the profile again only when something it depends on changed
        const auto result = preview::preview_config(profile_, freq_err_, band_, options_.custom_bands, calibration_path());
        preview_cache_ = result.ok ? json{{"summary", result.summary}, {"level", "ok"}, {"note", ""}} : json{{"summary", ""}, {"note", result.error}, {"level", "error"}};
        preview_key_ = key;
    }
    const std::string reception_key = profile_ + "|" + stamp + "|" + band_;
    if (reception_key != reception_key_) {
        nlohmann::json plan = parse_reception(nullptr);
        std::string error;
        if (!profile_.empty()) {
            try {
                std::ifstream in(P(profile_), std::ios::binary);
                if (!in) throw std::runtime_error("cannot read " + profile_);
                nlohmann::json document;
                std::string parse_error;
                if (!parse_toml(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), document, &parse_error)) throw std::runtime_error(parse_error);
                plan = parse_reception(document.contains("reception") ? document["reception"] : nlohmann::json(nullptr));
            } catch (const std::exception& e) { error = e.what(); plan = parse_reception(nullptr); }
        }
        reception_cache_ = json::parse(preview::overview(plan, error, !profile_.empty(), band_, load_bands(options_.custom_bands)).dump());
        reception_key_ = reception_key;
    }
    const std::string managed_key = profile_ + "|" + options_.profile_directory;
    if (managed_key != managed_key_) { managed_ = !profile_.empty() && profile_files::is_managed(profile_, options_.profile_directory); managed_key_ = managed_key; }
    json presets = json::array();
    for (const auto& p : profile_files::list_device_presets(U(P(options_.app_root) / "devices"))) presets.push_back({{"name", p.name}, {"path", p.path}, {"description", p.description}});
    const nlohmann::json backend_args = pref("backend_args", "");
    return {{"managed", managed_}, {"reception", reception_cache_}, {"device", device}, {"serial", serial ? json(*serial) : json(nullptr)}, {"presets", presets}, {"detect", sdr_detect_},
            {"preview", preview_cache_}, {"backend_args", backend_args.is_null() || (backend_args.is_string() && backend_args.get<std::string>().empty()) ? std::string() : python_str(backend_args)}};
}

bool Controller::profile_request(const std::string& action, const json& request) {
    if (action == "sdr_detect") {
        const auto it = request.find("purpose");
        const nlohmann::json purpose = it == request.end() ? nlohmann::json("list") : *it;
        if (!purpose.is_string() || (purpose != "list" && purpose != "assign")) throw std::runtime_error("Invalid detection request");
        detect_start(purpose.get<std::string>());
        return true;
    }
    if (action != "profile_create" && action != "profile_open" && action != "profile_rename" && action != "profile_duplicate" && action != "profile_delete" && action != "profile_assign") return false;
    if (state_ != "stopped") throw std::runtime_error("受信を停止してから変更してください。");
    const std::string directory = options_.profile_directory;
    auto profile_name = [&]() {
        const auto it = request.find("name");
        if (it == request.end() || !it->is_string()) throw std::runtime_error("プロファイル名を入力してください。");
        const std::string name = strip(it->get<std::string>());
        const std::string error = profile_files::name_error(name, directory);
        if (!error.empty()) throw std::runtime_error(error);
        return name;
    };
    if (action == "profile_create") {
        const auto template_it = request.find("template");
        bool known = false;
        if (template_it != request.end() && template_it->is_string()) {
            std::error_code ec;
            for (const auto& preset : profile_files::list_device_presets(U(P(options_.app_root) / "devices")))
                if (std::filesystem::equivalent(P(preset.path), P(template_it->get<std::string>()), ec) && !ec) { known = true; break; }
        }
        if (!known) throw std::runtime_error("Unknown device template");
        const auto name_it = request.find("name");
        const std::string name = name_it == request.end() ? std::string() : strip(python_str(*name_it));
        const std::filesystem::path target = P(directory) / (name + ".toml");
        std::error_code ec;
        const auto overwrite = request.find("overwrite");
        if (overwrite != request.end() && overwrite->is_boolean() && overwrite->get<bool>() && std::filesystem::exists(target, ec)) std::filesystem::remove(target, ec);
        select_profile(profile_files::create(template_it->get<std::string>(), profile_name(), directory));
        message_ = "プロファイル「" + name + "」を作りました。";
    } else if (action == "profile_open") {
        const auto path = request.find("path");
        std::error_code ec;
        std::string lowered = path != request.end() && path->is_string() ? path->get<std::string>() : std::string();
        for (auto& c : lowered) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
        if (path == request.end() || !path->is_string() || lowered.size() < 5 || lowered.compare(lowered.size() - 5, 5, ".toml") != 0 || !std::filesystem::is_regular_file(P(path->get<std::string>()), ec))
            throw std::runtime_error("プロファイル（.toml）を選んでください。");
        select_profile(path->get<std::string>());
    } else if (profile_.empty()) {
        throw std::runtime_error("プロファイルを選んでください。");
    } else if (action == "profile_duplicate") {
        select_profile(profile_files::duplicate(profile_, profile_name(), directory));
    } else if (action == "profile_assign") {
        const auto it = request.find("serial");
        std::optional<std::string> serial;
        if (it != request.end() && !it->is_null()) {
            if (!it->is_string() || strip(it->get<std::string>()).empty() || it->get<std::string>().size() > 128) throw std::runtime_error("Invalid serial");
            serial = it->get<std::string>();
        }
        const std::string args = sdr_settings_.contains("device_args") && sdr_settings_["device_args"].is_string() ? sdr_settings_["device_args"].get<std::string>() : std::string();
        const auto previous = profile_files::device_serial(args);
        profile_files::assign_device(profile_, serial);
        configure();
        message_ = serial ? "シリアル " + *serial + " の機器をプロファイルに割り当てました。" : std::string("機器の割り当てを解除しました。");
        const auto remembered = serial ? calibration::saved_offset_hz(configured_.config["sdr"], calibration_path()) : std::nullopt;
        const double current = freq_err_.value_or(0.0);
        if (remembered) message_ += "　この機器の記憶済みの周波数補正（" + signed_g(current) + " Hz）を使います。";
        else if (serial && previous && *previous != *serial && freq_err_ && *freq_err_ != 0.0)
            message_ += "　今の周波数補正（" + signed_g(current) + " Hz）は前の機器（シリアル " + *previous + "）の値です。この機器で受信して「推定値を反映」で測り直してください。";
        if (options_.follower) options_.follower->send(json{{"action", "profile_open"}, {"path", profile_}});   // the follower re-reads the profile
    } else if (!profile_files::is_managed(profile_, directory)) {
        throw std::runtime_error("プロファイルフォルダ内のプロファイルだけ変更できます。");
    } else if (action == "profile_rename") {
        select_profile(profile_files::rename(profile_, profile_name(), directory));
    } else {
        const std::string moved = profile_files::remove(profile_, directory);
        select_profile("");
        message_ = "削除しました（" + moved + " へ移動）。";
    }
    return true;
}

}  // namespace t98
