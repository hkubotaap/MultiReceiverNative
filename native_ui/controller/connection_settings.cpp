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
// RF接続 and データ受信 (stage 4i-3): the rf and dqpsk status keys and the rf_settings / dqpsk_settings requests of core/ui/controller.py (_rf_values, _rf_status,
// _dqpsk_values), on top of the C settings logic (native_ui/src/settings_logic.c). Members of Controller; replayed against the Python (tests/test_controller_app.py).
#include <algorithm>
#include <cmath>
#include <cstring>
#include <set>

#include "controller_app.hpp"
#include "start_args.hpp"

extern "C" {
#include "settings_logic.h"
}

namespace t98 {
namespace {

using json = nlohmann::ordered_json;

const char* const kModeTip = "ローカル受信：このPCにつないだSDRで受信します。\n"
                             "IPクライアント：別のPCのRFデータ配信サーバからデータを受けて復号します。\n"
                             "RFデータ配信サーバ：このPCのSDRのデータを、ネットワーク越しに別のPCへ配信します。";
const char* const kCorrectTip = "中心周波数付近のDCスパイクを自動で除去します。受信中も切り替えられます。\n"
                                "反射によるマルチパスやアンテナの電波不足は、この補正の対象外です。";
const char* const kFormatTip = "16bitは97chの受信範囲を維持して転送量を約半分にします。\nブロックごとのレベル調整でクリッピングを避けますが、量子化誤差が生じます。\n"
                               "8bitは16bitのさらに半分です。記録した受信信号10本では、正しく読めたフレーム数が\n"
                               "32bitと変わりませんでした（±0.1%）。DQPSK（データ通信）の解析は未検証です。\n"
                               "32bitは従来のIQ精度をそのまま送ります。\n"
                               "復調済みフレームはこのPCで全chを復調し、同期の取れたフレームだけを送ります。\n"
                               "クライアントは復調しないため軽くなりますが、このPCに97ch復調分のCPUが必要です。\n"
                               "スケルチはこのPCで設定します。配信停止中に変更できます。";

const std::pair<const char*, const char*> kModes[] = {{"ローカル受信", "local"}, {"IPクライアント", "client"}, {"RFデータ配信サーバ", "server"}};
const std::pair<const char*, const char*> kFormats[] = {{"IQ 16bit（軽量・標準）", "cs16"}, {"IQ 8bit（16bitの半分の転送量）", "cs8"},
                                                        {"IQ 32bit float（従来）", "cf32"}, {"復調済みフレーム（サーバで復調・最軽量）", "frames"}};
const char* const kRfKeys[8] = {"rf_mode", "correct_iq", "rf_client_host", "rf_listen_host", "rf_port", "rf_max_clients", "rf_iq_format", "rf_token"};
const char* const kRfNames[8] = {"mode", "correct_iq", "client_host", "listen_host", "port", "max_clients", "iq_format", "token"};
const char* const kDqpskNames[6] = {"enabled", "frequencies", "scan", "directory", "save_data", "save_iq"};

SlRaw raw_of(const nlohmann::json& value, bool present) {
    SlRaw item;
    std::memset(&item, 0, sizeof item);
    if (!present || value.is_null()) { item.tag = 0; return item; }
    const std::string text = python_str(value);
    if (value.is_boolean()) { item.tag = 1; item.flag = value.get<bool>(); }
    else item.tag = 2;
    std::snprintf(item.text, sizeof item.text, "%s", text.substr(0, 319).c_str());
    return item;
}

std::string strip(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r\n\v\f");
    return b == std::string::npos ? std::string() : s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
}

// core.rf.dqpsk_options.parse_frequencies (only its refusals matter here)
void check_frequencies(const std::string& text) {
    std::vector<double> values;
    std::size_t start = 0;
    while (true) {
        const auto comma = text.find(',', start);
        const std::string part = strip(text.substr(start, comma == std::string::npos ? std::string::npos : comma - start));
        if (!part.empty()) {
            char* end = nullptr;
            const double v = std::strtod(part.c_str(), &end) * 1e6;
            if (end == part.c_str() || *end != 0) throw std::runtime_error("could not convert string to float: '" + part + "'");
            if (std::find(values.begin(), values.end(), v) == values.end()) values.push_back(v);
        }
        if (comma == std::string::npos) break;
        start = comma + 1;
    }
    if (values.empty() || values.size() > 8 || std::any_of(values.begin(), values.end(), [](double x) { return !std::isfinite(x) || x <= 0; }))
        throw std::runtime_error("対象周波数をMHzで1～8件指定してください（カンマ区切り）。");
}

}  // namespace

json Controller::rf_values() const {
    SlRaw raw[8];
    const json defaults[8] = {"local", true, "127.0.0.1", "0.0.0.0", 9850, 4, "cs16", ""};
    for (int i = 0; i < 8; ++i) raw[i] = raw_of(preferences_->get(kRfKeys[i], nlohmann::json::parse(defaults[i].dump())), true);
    SlRf out;
    sl_rf_read(raw, &out);
    return {{"mode", out.mode}, {"correct_iq", out.correct_iq != 0}, {"client_host", out.client_host}, {"listen_host", out.listen_host}, {"port", out.port},
            {"max_clients", out.max_clients}, {"iq_format", out.iq_format}, {"token", out.token}};
}

json Controller::rf_status() const {
    json values = rf_values();
    char hint[2048], tip[512];
    const int hint_length = sl_rf_hint(values["mode"].get<std::string>().c_str(), values["iq_format"].get<std::string>().c_str(), hint, sizeof hint);
    const int tip_length = sl_rf_host_tip(values["mode"].get<std::string>().c_str(), tip, sizeof tip);
    json modes = json::array(), formats = json::array();
    for (const auto& [label, key] : kModes) modes.push_back(json::array({label, key}));
    for (const auto& [label, key] : kFormats) formats.push_back(json::array({label, key}));
    nlohmann::json network = nullptr;
    if (supervisor_) if (const Aggregator* aggregator = supervisor_->aggregator()) if (aggregator->rf_network.is_object()) network = aggregator->rf_network;
    values["hint"] = std::string(hint, static_cast<std::size_t>(std::max(hint_length, 0)));
    values["host_tip"] = std::string(tip, static_cast<std::size_t>(std::max(tip_length, 0)));
    values["modes"] = modes;
    values["formats"] = formats;
    values["mode_tip"] = kModeTip;
    values["correct_tip"] = kCorrectTip;
    values["format_tip"] = kFormatTip;
    values["network"] = json::parse(network.dump());
    values["remote_format"] = remote_format_.empty() ? json(nullptr) : json(remote_format_);
    return values;
}

json Controller::dqpsk_values() const {
    SlRaw raw[6];
    const json defaults[6] = {false, "351.200", false, "data/dqpsk", true, true};
    for (int i = 0; i < 6; ++i) raw[i] = raw_of(preferences_->get(std::string("dqpsk/") + kDqpskNames[i], nlohmann::json::parse(defaults[i].dump())), true);
    SlDqpsk out;
    sl_dqpsk_read(raw, &out);
    return {{"enabled", out.enabled != 0}, {"frequencies", out.frequencies}, {"scan", out.scan != 0}, {"directory", out.directory}, {"save_data", out.save_data != 0}, {"save_iq", out.save_iq != 0}};
}

bool Controller::connection_request(const std::string& action, const nlohmann::json& request) {
    if (action == "rf_settings") {
        if (state_ != "stopped" && remote_format_ == "frames-v1" && request.contains("correct_iq"))
            throw std::runtime_error("復調済みフレーム配信には補正するIQがありません。");
        std::vector<std::pair<std::string, nlohmann::json>> changes;
        for (const char* name : kRfNames) if (request.contains(name)) changes.emplace_back(name, request[name]);
        auto valid = [](const std::string& key, const nlohmann::json& v) {
            if (key == "mode") return v.is_string() && std::any_of(std::begin(kModes), std::end(kModes), [&](const auto& m) { return v == m.second; });
            if (key == "iq_format") return v.is_string() && std::any_of(std::begin(kFormats), std::end(kFormats), [&](const auto& m) { return v == m.second; });
            if (key == "correct_iq") return v.is_boolean();
            if (key == "port") return v.is_number_integer() && v.get<long long>() >= 1 && v.get<long long>() <= 65535;
            if (key == "max_clients") return v.is_number_integer() && v.get<long long>() >= 1 && v.get<long long>() <= 16;
            return v.is_string() && v.get_ref<const std::string&>().size() <= 256;
        };
        if (changes.empty() || !std::all_of(changes.begin(), changes.end(), [&](const auto& c) { return valid(c.first, c.second); })) throw std::runtime_error("Invalid RF connection setting");
        if (std::any_of(changes.begin(), changes.end(), [](const auto& c) { return c.first != "correct_iq"; }) && state_ != "stopped") throw std::runtime_error("受信を停止してから変更してください。");
        for (const auto& [key, value] : changes) {
            const char* stored_key = kRfKeys[std::find(std::begin(kRfNames), std::end(kRfNames), key) - std::begin(kRfNames)];
            preferences_->set(stored_key, value.is_string() && key != "token" ? nlohmann::json(strip(value.get<std::string>())) : value);
        }
        for (const auto& [key, value] : changes)
            if (key == "correct_iq" && supervisor_ && !supervisor_->set_correct_iq(value.get<bool>())) message_ = "Correct IQ：バックエンドの接続待ちです。設定は次の起動にも反映します。";
        return true;
    }
    if (action == "backend_args") {
        const auto it = request.find("value");
        if (it == request.end() || !it->is_string() || it->get_ref<const std::string&>().size() > 2000) throw std::runtime_error("Invalid backend arguments");
        shlex_split(it->get<std::string>());   // refuse what the start could not parse
        preferences_->set("backend_args", strip(it->get<std::string>()));
        return true;
    }
    if (action == "dqpsk_settings") {
        std::vector<std::pair<std::string, nlohmann::json>> changes;
        for (const char* name : kDqpskNames) if (request.contains(name)) changes.emplace_back(name, request[name]);
        auto flag = [](const std::string& k) { return k == "enabled" || k == "scan" || k == "save_data" || k == "save_iq"; };
        if (changes.empty() || std::any_of(changes.begin(), changes.end(), [&](const auto& c) {
                return flag(c.first) ? !c.second.is_boolean() : !(c.second.is_string() && c.second.get_ref<const std::string&>().size() <= 512); }))
            throw std::runtime_error("Invalid data reception setting");
        for (const auto& [key, value] : changes) if (key == "enabled" && state_ != "stopped") throw std::runtime_error("受信を停止してから変更してください。");
        for (const auto& [key, value] : changes) if (key == "frequencies" && !strip(value.get<std::string>()).empty()) check_frequencies(value.get<std::string>());   // refuse what the start could not use
        for (const auto& [key, value] : changes) preferences_->set("dqpsk/" + key, value.is_string() ? nlohmann::json(strip(value.get<std::string>())) : value);
        return true;
    }
    return false;
}

}  // namespace t98
