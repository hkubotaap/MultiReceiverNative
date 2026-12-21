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
// 音声・録音の設定 (stage 4j-1): the audio status key and the audio_* / notify / data_dir requests of core/ui/controller.py (_audio_status, audio_check,
// audio_playback_mode, audio_speaker, audio_field, audio_choice, audio_listen_reset, notify, data_dir). The vocoder catalog comes from vocoder_catalog.cpp.
// Members of Controller; replayed against the Python (tests/test_controller_app.py).
#include <algorithm>
#include <cstdio>
#include <filesystem>

#include "audio_options.hpp"
#include "audio_settings.hpp"
#include "controller_app.hpp"
#include "u8fs.hpp"
#include "watchers.hpp"

namespace t98 {
namespace {
using json = nlohmann::ordered_json;
namespace ao = audio_options;

const std::pair<const char*, const char*> kRoleTitles[] = {{"exclude", "除外"}, {"mute", "聞かない"}, {"solo", "ソロ"}, {"priority", "優先"}, {"notify", "通知"}};

std::string megahertz(std::int64_t hz) { char b[64]; std::snprintf(b, sizeof b, "%.5f", static_cast<double>(hz) / 1e6); return b; }

std::string strip(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r\n\v\f");
    return b == std::string::npos ? std::string() : s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
}

json as_ordered(const nlohmann::json& value) { return json::parse(value.dump()); }
}  // namespace

json Controller::audio_status() const {
    const json& values = audio_->values();
    // PLAN_BY_FREQUENCY: the first band with a frequency names it
    std::error_code ec;
    const std::string key = options_.custom_bands + "|" + std::to_string(options_.custom_bands.empty() ? 0 : std::filesystem::last_write_time(P(options_.custom_bands), ec).time_since_epoch().count());
    if (key != plan_info_key_) {
        plan_info_.clear();
        for (const auto& band : load_bands(options_.custom_bands))
            for (const auto& c : band.channels) {
                if (plan_info_.count(c.frequency_hz)) continue;
                char number[16];
                std::snprintf(number, sizeof number, "%02d", c.channel_number);
                const std::string label = (c.group != "" && c.group != "CH") ? c.group + " CH" + number : std::string("CH") + number;
                plan_info_[c.frequency_hz] = {c.note.empty() ? label : label + "（" + c.note + "）", [&] {
                    std::string block;
                    for (const std::string& part : {c.usage, c.era}) if (!part.empty()) block += (block.empty() ? "" : "・") + part;
                    return block;
                }()};
            }
        plan_info_key_ = key;
    }
    std::map<std::string, std::set<std::int64_t>> roles;
    for (const auto& [name, title] : kRoleTitles) roles[name] = audio_->role(name);
    std::vector<std::pair<int, std::int64_t>> raster = slot_frequency_;
    std::sort(raster.begin(), raster.end());
    json rows = json::array();
    std::set<std::int64_t> known;
    for (const auto& [slot, frequency] : raster) {
        known.insert(frequency);
        const auto label = labels_.find(slot);
        rows.push_back({{"label", (label == labels_.end() ? std::string("CH") : label->second) + "  " + megahertz(frequency) + " MHz"}, {"frequency", frequency}});
    }
    std::set<std::int64_t> all;
    for (const auto& [name, set] : roles) all.insert(set.begin(), set.end());
    for (const auto frequency : all) {
        if (known.count(frequency)) continue;
        const auto info = plan_info_.find(frequency);
        rows.push_back({{"label", (info == plan_info_.end() ? std::string() : info->second.first + "  ") + megahertz(frequency) + " MHz（現在の受信範囲外）"}, {"frequency", frequency}});
    }
    for (auto& row : rows) {
        const auto info = plan_info_.find(row["frequency"].get<std::int64_t>());
        if (info != plan_info_.end() && !info->second.second.empty()) row["tip"] = info->second.first + "  " + info->second.second;
    }
    std::string summary;
    json roles_json = json::object();
    for (const auto& [name, title] : kRoleTitles) {
        if (!roles[name].empty()) summary += (summary.empty() ? "" : "  ·  ") + std::string(title) + " " + std::to_string(roles[name].size());
        roles_json[name] = json::array();
        for (auto f : roles[name]) roles_json[name].push_back(f);
    }
    json checks = json::object(), fields = json::object();
    for (const auto& name : ao::check_names()) checks[name] = ao::check_value(values, name);
    for (const auto& name : ao::field_names()) fields[name] = ao::field_value(values, name);
    const auto [csms, codes] = ao::notify_lists(values);
    const auto sound = ao::notification_sound(values);
    auto get_or = [&](const char* name, const json& fallback) { const auto it = values.find(name); return it == values.end() ? fallback : *it; };
    const json speaker = get_or("speaker_device", "");
    const auto health = values.find("health_stall");
    json result = {{"playback_mode", get_or("playback_mode", "simultaneous")}, {"speaker_device", speaker.is_string() ? speaker : json("")},
                   {"playback_engine", get_or("playback_engine", "auto")}, {"ralcwi_playback_engine", get_or("ralcwi_playback_engine", "auto")},
                   {"checks", checks}, {"enabled", ao::check_enabled(values)}, {"fields", fields}, {"listen", ao::listen_extras(values)},
                   {"notify_desktop", ao::py_truthy(get_or("notify_desktop", true))}, {"notify_sound", ao::py_truthy(get_or("notify_sound", true))},
                   {"notify_sound_kind", sound.first}, {"notify_sound_file", sound.second}, {"notify_sound_overrides", ao::notification_sound_overrides(values)},
                   {"notify_entries", ao::notification_entries(values)}, {"notify_csms", csms}, {"notify_user_codes", codes},
                   {"health_stall", !(health != values.end() && health->is_boolean() && !health->get<bool>())},
                   {"buffer_text", ao::playback_buffer_text(fields["playback_buffer_frames"].get<long long>())}, {"channels", rows}, {"roles", roles_json},
                   {"summary", summary.empty() ? std::string("設定なし") : summary}, {"data_dir", data_dir_setting(audio_->data_dir(), options_.app_root)},
                   {"data_dir_path", audio_->data_dir()}};
    {   // the engine catalog (read by tools/vocoder_catalog.py)
        std::lock_guard<std::mutex> lock(vocoder_mutex_);
        result["vocoders"] = vocoders_;
        result["vocoders_loading"] = vocoders_loading_;
        result["vocoders_error"] = vocoders_error_;
    }
    return result;
}

void Controller::notify(const Notice& notice) {
    const json& values = audio_->values();
    const auto sound = ao::notification_sound(values, notice.category, notice.entries);
    auto flag = [&](const char* name) { const auto it = values.find(name); return it == values.end() ? true : ao::py_truthy(*it); };
    json item = {{"id", ++notice_id_}, {"title", notice.title}, {"body", notice.body}, {"slot", notice.slot ? json(*notice.slot) : json(nullptr)},
                 {"desktop", flag("notify_desktop")}, {"sound", flag("notify_sound")}, {"sound_kind", sound.first}, {"sound_file", sound.second}};
    notices_.push_back(item);
    while (notices_.size() > 20) notices_.erase(notices_.begin());   // NOTICE_KEEP
}

bool Controller::notice_request(const std::string& action, const nlohmann::json& request) {
    if (action != "test_notification") return false;
    static const std::pair<const char*, const char*> categories[] = {{"call", "通話開始"}, {"health", "RF受信の異常・復帰"}, {"quality", "受信品質"}, {"perf", "処理落ち"}, {"stopped", "受信停止"}};
    const auto category_it = request.find("category");
    const nlohmann::json category_json = category_it == request.end() ? nlohmann::json("call") : *category_it;
    std::string label;
    bool known = false;
    if (category_json.is_string())
        for (const auto& [id, name] : categories) if (category_json == id) { known = true; label = name; }
    if (!known) throw std::runtime_error("Invalid notification category");
    const std::string category = category_json.get<std::string>();
    Notice notice;
    notice.category = category;
    const auto entry_it = request.find("entry");
    const bool has_entry = entry_it != request.end() && !entry_it->is_null();
    if (has_entry) {
        const json rows = ao::notification_entries(audio_->values());
        const auto row = std::find_if(rows.begin(), rows.end(), [&](const json& r) { return entry_it->is_string() && r["key"] == entry_it->get<std::string>(); });
        if (row == rows.end()) throw std::runtime_error("Invalid notification entry");
        label = (*row)["label"].get<std::string>();
        notice.entries.push_back(entry_it->get<std::string>());
    }
    notice.title = category == "call" && !has_entry ? "テスト通知" : "テスト通知（" + label + "）";
    notice.body = "通知の表示と通知音を確認しています。";
    notify(notice);
    return true;
}

bool Controller::audio_request(const std::string& action, const nlohmann::json& request) {
    auto field = [&](const char* name) -> const nlohmann::json* { const auto it = request.find(name); return it == request.end() ? nullptr : &*it; };
    if (action == "audio_check") {
        const auto* name = field("name");
        const auto* value = field("value");
        const auto& names = ao::check_names();
        if (!name || !name->is_string() || std::find(names.begin(), names.end(), name->get<std::string>()) == names.end() || !value || !value->is_boolean()) throw std::runtime_error("Invalid audio option");
        audio_->update(json{{name->get<std::string>(), value->get<bool>()}});
    } else if (action == "audio_playback_mode") {
        const auto* value = field("value");
        if (!value || !value->is_string() || (*value != "simultaneous" && *value != "sequential")) throw std::runtime_error("Invalid playback mode");
        audio_->update(json{{"playback_mode", value->get<std::string>()}});
    } else if (action == "audio_speaker") {
        const auto* value = field("value");
        if (!value || !value->is_string() || value->get_ref<const std::string&>().size() > 512) throw std::runtime_error("Invalid speaker");   // len() counts characters
        audio_->update(json{{"speaker_device", value->get<std::string>()}});
    } else if (action == "audio_field") {
        const auto* name = field("name");
        if (!name || !name->is_string() || !ao::is_field(name->get<std::string>())) throw std::runtime_error("Invalid audio option");
        const auto* value = field("value");
        const json parsed = ao::parse_field(name->get<std::string>(), value ? as_ordered(*value) : json(nullptr));
        std::vector<std::string> remove;
        if (name->get<std::string>() == "playback_quality_min_percent") remove.push_back("crc_min_percent");
        audio_->update(json{{name->get<std::string>(), parsed}}, remove);
    } else if (action == "audio_choice") {
        const auto* name = field("name");
        const auto* value = field("value");
        if (!name || *name != "agc_speed" || !value || !value->is_string() || (*value != "slow" && *value != "normal" && *value != "fast")) throw std::runtime_error("Invalid audio option");
        audio_->update(json{{"agc_speed", value->get<std::string>()}});
    } else if (action == "audio_listen_reset") {
        audio_->update(json::object(), ao::tone_keys());
    } else if (action == "notify") {
        json changes = json::object();
        for (const char* key : {"notify_desktop", "notify_sound", "health_stall"}) {
            if (const auto* v = field(key)) {
                if (!v->is_boolean()) throw std::runtime_error("Invalid notification option");
                changes[key] = v->get<bool>();
            }
        }
        for (const char* key : {"notify_csms", "notify_user_codes"}) {
            if (const auto* v = field(key)) {
                if (!v->is_string() || v->get<std::string>().size() > 4096) throw std::runtime_error("Invalid notification list");
                if (std::string(key) == "notify_csms") { changes[key] = json::array(); for (const auto& item : parse_csm_list(v->get<std::string>())) changes[key].push_back(item); }
                else { changes[key] = json::array(); for (auto item : parse_user_codes(v->get<std::string>())) changes[key].push_back(item); }
            }
        }
        if (field("notify_sound_kind") || field("notify_sound_file")) {
            const json& values = audio_->values();
            const auto* entry = field("entry");
            const auto* category_raw = field("category");
            const nlohmann::json category_json = category_raw ? *category_raw : nlohmann::json("call");
            if (entry && !entry->is_null()) {
                const json rows = ao::notification_entries(values);
                const auto row = std::find_if(rows.begin(), rows.end(), [&](const json& r) { return entry->is_string() && r["key"] == entry->get<std::string>(); });
                if (row == rows.end()) throw std::runtime_error("Invalid notification entry");
                const auto* kind_in = field("notify_sound_kind");
                const auto* file_in = field("notify_sound_file");
                const auto parsed = ao::parse_notification_sound(kind_in ? as_ordered(*kind_in) : (*row)["kind"], file_in ? as_ordered(*file_in) : (*row)["file"], true);
                json saved = values.contains("notify_entry_sounds") && values["notify_entry_sounds"].is_object() ? values["notify_entry_sounds"] : json::object();
                saved[entry->get<std::string>()] = {{"kind", parsed.first}, {"file", parsed.second}};
                changes["notify_entry_sounds"] = saved;
            } else {
                if (!category_json.is_string()) throw std::runtime_error("Invalid notification category");
                const std::string category = category_json.get<std::string>();
                const auto keys = ao::sound_keys(category);
                std::pair<std::string, std::string> current;
                if (category == "call") current = ao::notification_sound(values);
                else {
                    const json overrides = ao::notification_sound_overrides(values);
                    current = {overrides[category]["kind"].get<std::string>(), overrides[category]["file"].get<std::string>()};
                    const auto raw = values.find(keys.second);
                    if (current.second.empty() && raw != values.end() && raw->is_string() && raw->get<std::string>().find('\0') == std::string::npos) current.second = raw->get<std::string>();
                }
                const auto* kind_in = field("notify_sound_kind");
                const auto* file_in = field("notify_sound_file");
                const auto parsed = ao::parse_notification_sound(kind_in ? as_ordered(*kind_in) : json(current.first), file_in ? as_ordered(*file_in) : json(current.second), category != "call");
                changes[keys.first] = parsed.first;
                changes[keys.second] = parsed.second;
            }
        }
        if (changes.empty()) throw std::runtime_error("Invalid notification option");
        audio_->update(changes);
    } else if (action == "data_dir") {
        const auto* value = field("value");
        if (!value || !value->is_string() || strip(value->get<std::string>()).empty()) throw std::runtime_error("Invalid folder");
        const std::string directory = resolve_data_dir(value->get<std::string>(), options_.app_root);
        const std::string stored = data_dir_setting(directory, options_.app_root);
        const std::string mode = std::filesystem::path(P(stored)).is_absolute() ? "absolute" : "relative";
        audio_->update(json{{"data_dir", stored}, {"data_dir_mode", mode}});
        audio_->set_data_dir(directory);
        preferences_->set("record_dir", stored);
        preferences_->set("record_dir_mode", mode);
        message_ = "録音の保存先を " + stored + " にしました。" + (state_ == "running" ? "（受信中の録音は次の受信開始から）" : "");
    } else {
        return false;
    }
    return true;
}

}  // namespace t98
