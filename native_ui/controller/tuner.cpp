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
// チューナー (stage 4i-1): the tuner tab of the status and its requests, the frequency estimate and the correction saved with the profile and per unit
// (core/ui/controller.py _tuner_status, _estimate_text, _freq_scale, _remember_calibration, _save_auto_correction and the antenna / bias_tee / auto_gain_options /
// demod / freq_err / apply_estimate / freq_auto requests). Members of Controller; replayed against the Python (tests/test_controller_app.py, test_controller_tuner.py).
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <set>

#include "controller_app.hpp"
#include "device_calibration.hpp"
#include "profile_edit.hpp"
#include "start_args.hpp"

namespace t98 {
namespace {

using json = nlohmann::ordered_json;

const char* const kDefaultAntenna = "（機器の既定）";
const char* const kOptionKeys[][2] = {{"call_hold", "gain/call_hold"}, {"gain_max", "gain/max_db"}, {"weak_demod", "demod/weak"}, {"dual_demod", "demod/dual"}};

std::string fmt(const char* format, double value) {
    char buffer[96];
    std::snprintf(buffer, sizeof buffer, format, value);
    return buffer;
}

std::string strip(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r\n\v\f");
    return b == std::string::npos ? std::string() : s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
}

const char* option_key(const std::string& name) {
    for (const auto& pair : kOptionKeys) if (name == pair[0]) return pair[1];
    return "";
}

bool truthy_text(const std::string& text) {
    std::string t = text;
    for (auto& c : t) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return t == "true" || t == "1";
}

double as_number(const nlohmann::json& v) { return v.is_number() ? v.get<double>() : v.is_boolean() ? (v.get<bool>() ? 1.0 : 0.0) : 0.0; }

// "%+d" of int(round(x)) with Python's half-to-even rounding
std::string signed_int(double x) { char b[32]; std::snprintf(b, sizeof b, "%+d", static_cast<int>(std::nearbyint(x))); return b; }

}  // namespace

std::string Controller::calibration_path() const { return (std::filesystem::u8path(options_.distribution_root) / "config" / "device_calibration.json").u8string(); }

void Controller::require_profile(bool stopped) const {
    if (profile_.empty()) throw std::runtime_error("プロファイルを選んでから設定してください（機器ごとの値はプロファイルに保存します）。");
    if (stopped && state_ != "stopped") throw std::runtime_error("受信を停止してから変更してください。");
}

// _option: an OPTION_PREFERENCES value as QSettings reads it
json Controller::tuner_option(const std::string& name) const {
    const nlohmann::json value = pref(option_key(name), name == "gain_max" ? nlohmann::json(0) : nlohmann::json(false));
    if (name == "gain_max") {
        const std::string text = python_str(value);
        char* end = nullptr;
        const long long n = std::strtoll(strip(text).c_str(), &end, 10);
        if (strip(text).empty() || *end != 0) return 0;
        return std::min(std::max(n, 0LL), 100LL);
    }
    return truthy_text(python_str(value));
}

// Controller._freq_scale: band Hz per profile Hz of calibration
double Controller::freq_scale(const std::string& band) const {
    const nlohmann::json config = configured_.profile_config.is_null() ? default_config() : configured_.profile_config;   // without a profile: BackendConfig()
    const double reference = as_number(config["sdr"]["center_freq"]) + as_number(config["sdr"]["freq_offset"]);
    if (band.empty() || reference <= 0) return 1.0;
    const auto bands = load_bands(options_.custom_bands);
    const Band* found = find_band(bands, band);
    if (!found) return 1.0;
    return (static_cast<double>(found->center_hz()) + as_number(config["sdr"]["freq_offset"])) / reference;
}

std::string Controller::estimate_text() const {
    const nlohmann::json& state = freq_estimate_;
    if (state.is_null() || state.empty()) return "推定ずれ: 受信中の交信から測定します";
    const int channels = static_cast<int>(as_number(state["channels"]));
    const std::string note = channels >= 3 ? "" : "（局が少ないため送信機自体のずれを含みます）";
    std::string automatic;
    if (state.contains("auto") && state["auto"].is_boolean() ? state["auto"].get<bool>() : state.contains("auto") && !state["auto"].is_null() && as_number(state["auto"]) != 0)
        automatic = "\n自動補正中: 適用 " + fmt("%+.0f", as_number(state["applied_hz"])) + " Hz・補正 " + std::to_string(static_cast<int>(as_number(state.contains("corrections") ? state["corrections"] : nlohmann::json(0)))) + " 回";
    const std::string suggested = signed_int(as_number(state["suggested_hz"]) / freq_scale(estimate_band_));
    return "推定ずれ " + fmt("%+.0f", as_number(state["estimate_hz"])) + " Hz（" + std::to_string(channels) + "ch・" + std::to_string(static_cast<int>(as_number(state["samples"]))) +
           "回・ch間の幅 " + fmt("%.0f", as_number(state["spread_hz"])) + " Hz）→ 補正値 " + suggested + " Hz" + note + automatic;
}

json Controller::tuner_status() const {
    const std::string driver = configured_.config["sdr"]["driver"].is_string() && !configured_.config["sdr"]["driver"].get<std::string>().empty() ? configured_.config["sdr"]["driver"].get<std::string>() : "rtlsdr";
    json antennas = json::array({kDefaultAntenna});
    if (driver == "rtlsdr") antennas.push_back("RX");
    else if (driver == "hackrf") { antennas.push_back("TX/RX"); antennas.push_back("RX"); }
    const nlohmann::json antenna = sdr_settings_.contains("antenna") ? sdr_settings_["antenna"] : nlohmann::json(nullptr);
    if (antenna.is_string() && std::find(antennas.begin(), antennas.end(), json(antenna.get<std::string>())) == antennas.end()) antennas.push_back(antenna.get<std::string>());
    auto flag = [&](const char* key) { return sdr_settings_.contains(key) && !sdr_settings_[key].is_null() && (sdr_settings_[key].is_boolean() ? sdr_settings_[key].get<bool>() : as_number(sdr_settings_[key]) != 0); };
    return {{"antenna", antenna.is_string() ? json(antenna.get<std::string>()) : json(kDefaultAntenna)}, {"antennas", antennas}, {"bias_tee", flag("bias_tee")},
            {"call_hold", tuner_option("call_hold")}, {"gain_max", tuner_option("gain_max")}, {"weak_demod", tuner_option("weak_demod")}, {"dual_demod", tuner_option("dual_demod")},
            {"freq_err", freq_err_ ? json(fmt("%g", *freq_err_)) : json("")}, {"freq_auto", flag("freq_auto")}, {"estimate", estimate_text()},
            {"can_apply_estimate", !freq_estimate_.is_null() && !freq_estimate_.empty() && !profile_.empty()}};
}

// _remember_calibration: also keep the correction for the unit the profile names; a sentence for the status message ('' when it names no unit)
std::string Controller::remember_calibration(const nlohmann::json& value) const {
    try {
        if (configured_.profile_config.is_null()) return {};   // load_config_file('') fails: nothing to remember
        const nlohmann::json& sdr = configured_.profile_config["sdr"];
        if (calibration::save_offset_hz(sdr, value, calibration_path()))
            return "（シリアル " + calibration::device_serial(sdr["device_args"].is_string() ? sdr["device_args"].get<std::string>() : std::string()) + " の機器の補正値としても記憶しました）";
    } catch (const std::exception&) {}
    return {};
}

// On stop: keep the last automatically applied correction for next time (MainWindow._save_auto_correction)
void Controller::save_auto_correction() {
    const nlohmann::json& state = freq_estimate_;
    if (state.is_null() || state.empty() || profile_.empty() || !state.contains("auto")) return;
    const auto& automatic = state["auto"];
    if (!(automatic.is_boolean() ? automatic.get<bool>() : !automatic.is_null() && as_number(automatic) != 0)) return;
    const double applied_value = as_number(state["applied_hz"]) / freq_scale(estimate_band_);
    const long long applied = static_cast<long long>(std::nearbyint(applied_value));
    if (freq_err_ && *freq_err_ == static_cast<double>(applied)) return;
    try {
        edit_profile(profile_, {{"sdr", "freq_err_offset", static_cast<long long>(applied)}});
    } catch (const std::exception&) {
        return;
    }
    freq_err_ = static_cast<double>(applied);
    message_ = "自動補正の値 " + signed_int(static_cast<double>(applied)) + " Hz をプロファイルに保存しました。" + remember_calibration(static_cast<long long>(applied));
}

bool Controller::tuner_request(const std::string& action, const nlohmann::json& request) {
    if (state_ != "stopped" && python_str(pref("rf_mode", "local")) == "client" &&
        (action == "antenna" || action == "bias_tee" || action == "auto_gain_options" || action == "demod" ||
         action == "freq_err" || action == "apply_estimate" || action == "freq_auto"))
        throw std::runtime_error("RFクライアントの受信中はSDR設定を変更できません。");
    auto get = [&](const char* key) -> nlohmann::json { const auto it = request.find(key); return it == request.end() ? nlohmann::json(nullptr) : *it; };
    if (action == "antenna") {
        require_profile(true);
        const nlohmann::json value = get("value");
        if (!value.is_string() || value.get_ref<const std::string&>().size() > 64) throw std::runtime_error("Invalid antenna");
        std::string text = strip(value.get<std::string>());
        const nlohmann::json stored = (text.empty() || text == kDefaultAntenna) ? nlohmann::json(nullptr) : nlohmann::json(text);
        const nlohmann::json current = sdr_settings_.contains("antenna") ? sdr_settings_["antenna"] : nlohmann::json(nullptr);
        if (current != stored) {
            edit_profile(profile_, {{"sdr", "antenna", stored}});
            configure();
        }
        return true;
    }
    if (action == "bias_tee") {
        require_profile(true);
        const nlohmann::json value = get("value");
        if (!value.is_boolean()) throw std::runtime_error("Invalid bias tee option");
        edit_profile(profile_, {{"sdr", "bias_tee", value.get<bool>() ? nlohmann::json(true) : nlohmann::json(nullptr)}});
        configure();
        return true;
    }
    if (action == "auto_gain_options") {
        const nlohmann::json call_hold = get("call_hold"), gain_max = get("gain_max");
        if (!call_hold.is_boolean() || !gain_max.is_number_integer() || gain_max.get<long long>() < 0 || gain_max.get<long long>() > 100) throw std::runtime_error("Invalid auto gain option");
        preferences_->set(option_key("call_hold"), call_hold);
        preferences_->set(option_key("gain_max"), gain_max);
        if (state_ == "running" && supervisor_ && hackrf_.is_null()) supervisor_->set_auto_gain_options(call_hold.get<bool>(), static_cast<double>(gain_max.get<long long>()));
        return true;
    }
    if (action == "demod") {
        const nlohmann::json weak = get("weak_demod"), dual = get("dual_demod");
        if (!weak.is_boolean() || !dual.is_boolean()) throw std::runtime_error("Invalid demodulation option");
        std::vector<std::string> changed;
        if (weak.get<bool>() != tuner_option("weak_demod").get<bool>()) changed.push_back("weak_demod");
        if (dual.get<bool>() != tuner_option("dual_demod").get<bool>()) changed.push_back("dual_demod");
        for (const auto& name : changed) preferences_->set(option_key(name), name == "weak_demod" ? weak : dual);
        if (!changed.empty() && state_ == "running") {
            const std::string label = changed.size() == 1 ? (changed[0] == "weak_demod" ? "弱い局向けの復調" : "両方式で復調") : "復調方式";
            message_ = label + "は、受信を停止して開始し直すと切り替わります。";
        }
        return true;
    }
    if (action == "freq_err") {
        require_profile(true);   // as Qt: the next start reads it
        const nlohmann::json value = get("value");
        if (!value.is_string()) throw std::runtime_error("Invalid frequency correction");
        const std::string text = value.get<std::string>();
        std::optional<double> number;
        if (!strip(text).empty()) {
            char* end = nullptr;
            const std::string s = strip(text);
            const double n = std::strtod(s.c_str(), &end);
            if (end == s.c_str() || *end != 0) throw std::runtime_error("周波数補正は数値（Hz）か空欄にしてください。");
            number = n;
        }
        if (number && (!std::isfinite(*number) || std::fabs(*number) > 1e6)) throw std::runtime_error("周波数補正は ±1000000 Hz 以内にしてください。");
        const nlohmann::json stored = number ? nlohmann::json(*number) : nlohmann::json(nullptr);
        edit_profile(profile_, {{"sdr", "freq_err_offset", stored}});
        freq_err_ = number;
        message_ = "周波数補正を保存しました。次回の受信開始から反映されます。" + remember_calibration(stored);
        return true;
    }
    if (action == "apply_estimate") {
        require_profile();
        if (freq_estimate_.is_null() || freq_estimate_.empty()) throw std::runtime_error("推定値がまだありません（受信中の交信から測定します）。");
        const long long suggested = static_cast<long long>(std::nearbyint(as_number(freq_estimate_["suggested_hz"]) / freq_scale(estimate_band_)));
        edit_profile(profile_, {{"sdr", "freq_err_offset", suggested}});
        freq_err_ = static_cast<double>(suggested);
        message_ = "周波数補正を " + std::to_string(suggested) + " Hz に保存しました。次回の受信開始から反映されます。" + remember_calibration(suggested);
        return true;
    }
    if (action == "freq_auto") {
        require_profile();
        const nlohmann::json value = get("value");
        if (!value.is_boolean()) throw std::runtime_error("Invalid automatic correction option");
        edit_profile(profile_, {{"sdr", "freq_auto", value.get<bool>() ? nlohmann::json(true) : nlohmann::json(nullptr)}});
        sdr_settings_["freq_auto"] = value;
        if (state_ == "running" && supervisor_) supervisor_->set_freq_auto(value.get<bool>());
        return true;
    }
    return false;
}

}  // namespace t98
