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
#include "filters.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <filesystem>
#include <cstdio>
#include <regex>
#include <set>

#include "bands.hpp"
extern "C" {
#include "key_store.h"
}

namespace t98 {
namespace keytool {

using json = nlohmann::ordered_json;

nlohmann::ordered_json Value::to_json() const {
    switch (kind) {
        case Kind::Bool: return b;
        case Kind::Int: return i;
        case Kind::Float: return f;
        case Kind::Str: return s;
        default: return nullptr;
    }
}

std::optional<Value> Value::from_json(const json& j) {
    Value v;
    if (j.is_null()) return v;
    if (j.is_boolean()) return boolean(j.get<bool>());
    if (j.is_number_integer()) return integer(j.get<long long>());
    if (j.is_number()) { v.kind = Kind::Float; v.f = j.get<double>(); return v; }
    if (j.is_string()) return text(j.get<std::string>());
    return std::nullopt;
}

namespace {
bool numeric(const Value& v) { return v.kind == Value::Kind::Bool || v.kind == Value::Kind::Int || v.kind == Value::Kind::Float; }
double as_double(const Value& v) { return v.kind == Value::Kind::Bool ? (v.b ? 1.0 : 0.0) : v.kind == Value::Kind::Int ? static_cast<double>(v.i) : v.f; }
}  // namespace

bool operator==(const Value& a, const Value& b) {
    if (a.kind == Value::Kind::None || b.kind == Value::Kind::None) return a.kind == b.kind;
    if (a.kind == Value::Kind::Str || b.kind == Value::Kind::Str) return a.kind == b.kind && a.s == b.s;
    if (numeric(a) && numeric(b)) {
        if (a.kind != Value::Kind::Float && b.kind != Value::Kind::Float) { const long long x = a.kind == Value::Kind::Bool ? a.b : a.i, y = b.kind == Value::Kind::Bool ? b.b : b.i; return x == y; }
        return as_double(a) == as_double(b);
    }
    return false;
}

std::optional<int> parse_time_of_day(const std::string& text) {
    static const std::regex pattern(R"(\s*([0-9]{1,2}):?([0-9]{2})\s*)");
    std::smatch m;
    if (!std::regex_match(text, m, pattern)) return std::nullopt;
    const int hour = std::stoi(m[1]), minute = std::stoi(m[2]);
    return hour < 24 && minute < 60 ? std::optional<int>(hour * 60 + minute) : std::nullopt;
}

bool in_time_of_day(const std::string& name, const std::pair<std::string, std::string>& tod) {
    const std::string base = file_name(name);
    if (base.size() < 15) return false;
    for (std::size_t i = 9; i < 15; ++i) if (base[i] < '0' || base[i] > '9') return false;
    const int minute = std::stoi(base.substr(9, 2)) * 60 + std::stoi(base.substr(11, 2));
    const auto start = parse_time_of_day(tod.first), end = parse_time_of_day(tod.second);
    if (!start || !end) return true;
    return *start <= *end ? (*start <= minute && minute <= *end) : (minute >= *start || minute <= *end);
}

namespace {
bool leap(int y) { return (y % 4 == 0 && y % 100 != 0) || y % 400 == 0; }
int days_in(int y, int m) { static const int d[] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31}; return m == 2 && leap(y) ? 29 : d[m - 1]; }
}  // namespace

std::optional<std::string> parse_dt_key(const std::string& raw, bool is_end) {
    static const std::regex pattern(R"(([0-9]{4})(?:[-/]([0-9]{1,2})(?:[-/]([0-9]{1,2})(?:[ T]([0-9]{1,2})(?::([0-9]{1,2})(?::([0-9]{1,2}))?)?)?)?)?)");
    std::size_t a = 0, b = raw.size();
    while (a < b && std::isspace(static_cast<unsigned char>(raw[a]))) ++a;
    while (b > a && std::isspace(static_cast<unsigned char>(raw[b - 1]))) --b;
    const std::string text = raw.substr(a, b - a);
    std::smatch m;
    if (!std::regex_match(text, m, pattern)) return std::nullopt;
    const int year = std::stoi(m[1]);
    const int month = m[2].matched ? std::stoi(m[2]) : (is_end ? 12 : 1);
    if (year < 1 || month < 1 || month > 12) return std::nullopt;
    const int day = m[3].matched ? std::stoi(m[3]) : (is_end ? days_in(year, month) : 1);
    const int hour = m[4].matched ? std::stoi(m[4]) : (is_end ? 23 : 0);
    const int minute = m[5].matched ? std::stoi(m[5]) : (is_end ? 59 : 0);
    const int second = m[6].matched ? std::stoi(m[6]) : (is_end ? 59 : 0);
    if (day < 1 || day > days_in(year, month) || hour > 23 || minute > 59 || second > 59) return std::nullopt;
    char out[24];
    std::snprintf(out, sizeof out, "%04d%02d%02d%02d%02d%02d", year, month, day, hour, minute, second);
    return std::string(out);
}

std::string fmt_dt_key(const std::string& key) {
    if (key.size() != 14) return key;
    return key.substr(0, 4) + "-" + key.substr(4, 2) + "-" + key.substr(6, 2) + " " + key.substr(8, 2) + ":" + key.substr(10, 2) + ":" + key.substr(12, 2);
}

std::optional<Level> parse_level_filter(const json& saved) {
    if (!saved.is_array() || saved.size() != 3) return std::nullopt;
    auto number = [](const json& j, std::optional<double>& out) {
        if (j.is_null()) { out.reset(); return true; }
        if (j.is_boolean()) { out = j.get<bool>() ? 1.0 : 0.0; return true; }
        if (j.is_number()) { out = j.get<double>(); return true; }
        if (j.is_string()) { char* end = nullptr; const std::string t = j.get<std::string>(); const double v = std::strtod(t.c_str(), &end); if (!t.empty() && end == t.c_str() + t.size() && t.find_first_of("xX") == std::string::npos) { out = v; return true; } }
        return false;
    };
    Level level;
    if (!number(saved[0], level.lo) || !number(saved[1], level.hi)) return std::nullopt;
    if ((!level.lo && !level.hi) || (level.lo && !std::isfinite(*level.lo)) || (level.hi && !std::isfinite(*level.hi)) || (level.lo && level.hi && *level.lo > *level.hi)) return std::nullopt;
    const json& u = saved[2];
    level.unknown = u.is_null() ? false : u.is_boolean() ? u.get<bool>() : u.is_number() ? u.get<double>() != 0 : u.is_string() ? !u.get<std::string>().empty() : !u.empty();
    return level;
}

std::string level_filter_text(const Level& level) {
    auto g = [](double v) { char out[32]; std::snprintf(out, sizeof out, "%+g", v); return std::string(out); };
    std::string text;
    if (level.lo && level.hi) text = "受信レベル " + g(*level.lo) + "〜" + g(*level.hi) + "dB";
    else if (level.lo) text = "受信レベル≥" + g(*level.lo) + "dB";
    else text = "受信レベル≤" + g(*level.hi) + "dB";
    return text + (level.unknown ? "(不明を含む)" : "");
}

Filters deserialize_filters(const json& saved) {
    Filters out;
    try {
        if (!saved.is_object()) return {};
        if (saved.contains("loss")) out.loss = parse_level_filter(saved["loss"]);
        if (saved.contains("gap")) out.gap = parse_level_filter(saved["gap"]);
        const auto filters = saved.find("filters");
        if (filters != saved.end() && !filters->is_null() && !(filters->is_object() && filters->empty()) && !(filters->is_array() && filters->empty()) && !(filters->is_string() && filters->get<std::string>().empty())) {
            if (!filters->is_object()) return {};
            for (const auto& [field, spec] : filters->items()) {
                if (!spec.is_object()) return {};
                std::vector<Value> values;
                const auto raw = spec.find("values");
                if (raw != spec.end() && !raw->is_null()) {
                    if (!raw->is_array() && !raw->is_string()) { if (raw->is_object()) { for (const auto& item : raw->items()) { values.push_back(Value::text(item.key())); } } else if (raw->is_number() || raw->is_boolean()) return {}; }
                    else if (raw->is_string()) { for (char c : raw->get<std::string>()) values.push_back(Value::text(std::string(1, c))); }   // set("abc")
                    else for (const auto& item : *raw) { const auto v = Value::from_json(item); if (!v) return {}; if (std::find(values.begin(), values.end(), *v) == values.end()) values.push_back(*v); }
                }
                if (values.empty()) continue;
                const auto mode = spec.find("mode");
                out.fields.push_back({field, mode != spec.end() && mode->is_string() && mode->get<std::string>() == "exc" ? "exc" : "inc", values});
            }
        }
        const auto dur = saved.find("dur");
        if (dur != saved.end() && !dur->is_null()) {
            const bool truthy = dur->is_boolean() ? dur->get<bool>() : dur->is_number() ? dur->get<double>() != 0 : dur->is_string() ? !dur->get<std::string>().empty() : !dur->empty();
            if (truthy) {
                if (!dur->is_array() || dur->size() < 2) return {};
                const json& op = (*dur)[0];
                const json& sec = (*dur)[1];
                double seconds = 0;
                if (sec.is_number()) seconds = sec.get<double>();
                else if (sec.is_boolean()) seconds = sec.get<bool>() ? 1 : 0;
                else if (sec.is_string()) { char* end = nullptr; const std::string t = sec.get<std::string>(); seconds = std::strtod(t.c_str(), &end); if (t.empty() || end != t.c_str() + t.size()) return {}; }
                else return {};
                out.duration = std::make_pair(op.is_string() ? op.get<std::string>() : op.dump(), seconds);
            }
        }
    } catch (const std::exception&) { return {}; }
    return out;
}

json serialize_filters(const Filters& filters) {
    json fields = json::object();
    for (const auto& f : filters.fields) {
        json values = json::array();
        for (const auto& v : f.values) values.push_back(v.to_json());
        fields[f.field] = {{"mode", f.mode}, {"values", values}};
    }
    json out = {{"filters", fields}, {"dur", filters.duration ? json::array({filters.duration->first, filters.duration->second}) : json()}};
    for (const auto& item : {std::make_pair("loss", filters.loss), std::make_pair("gap", filters.gap)}) {
        if (item.second) out[item.first] = json::array({item.second->lo ? json(*item.second->lo) : json(), item.second->hi ? json(*item.second->hi) : json(), item.second->unknown});
    }
    return out;
}

bool passes_filters(const std::string& path, const Filters& filters, FieldSource& source) {
    if (filters.tod && !in_time_of_day(path, *filters.tod)) return false;
    if (filters.time) {
        const std::string base = file_name(path);
        std::string key;
        if (base.size() >= 15) { key = base.substr(0, 15); key.erase(std::remove(key.begin(), key.end(), '_'), key.end()); }
        if (key.empty() || !std::all_of(key.begin(), key.end(), [](unsigned char c) { return c >= '0' && c <= '9'; })) return false;
        if (!filters.time->first.empty() && key < filters.time->first) return false;
        if (!filters.time->second.empty() && key > filters.time->second) return false;
    }
    if (filters.duration) {
        const auto d = source.duration(path);
        if (!d) return false;
        const auto& [op, seconds] = *filters.duration;
        if (op == ">=" && !(*d >= seconds)) return false;
        if (op == "<=" && !(*d <= seconds)) return false;
        if (op == "==" && std::fabs(*d - seconds) > 0.5) return false;
    }
    for (const auto& item : {std::make_pair("loss", filters.loss), std::make_pair("gap", filters.gap)}) {
        if (!item.second) continue;
        const auto& range = *item.second;
        const auto value = source.field(path, item.first);
        if (value.kind == Value::Kind::None) { if (!range.unknown) return false; continue; }
        const double number = value.kind == Value::Kind::Float ? value.f : static_cast<double>(value.i);
        if ((range.lo && number < *range.lo) || (range.hi && number > *range.hi)) return false;
    }
    for (const auto& f : filters.fields) {
        const Value v = source.field(path, f.field);
        const bool inside = std::find(f.values.begin(), f.values.end(), v) != f.values.end();
        if (f.mode == "inc" && !inside) return false;
        if (f.mode == "exc" && inside) return false;
    }
    if (filters.level) {
        const auto db = source.level_db(path);
        if (!db) return filters.level->unknown;
        if (filters.level->lo && *db < *filters.level->lo) return false;
        if (filters.level->hi && *db > *filters.level->hi) return false;
    }
    return true;
}

std::string py_str(const Value& v) {
    switch (v.kind) {
        case Value::Kind::Bool: return v.b ? "True" : "False";
        case Value::Kind::Int: return std::to_string(v.i);
        case Value::Kind::Float: { char out[40]; std::snprintf(out, sizeof out, "%.17g", v.f); std::string t = out; if (t.find_first_of(".eEn") == std::string::npos) t += ".0"; return t; }
        case Value::Kind::Str: return v.s;
        default: return "None";
    }
}

std::string field_label(const std::string& field) {
    static const std::map<std::string, std::string> labels = {{"date", "日付"}, {"freq", "周波数"}, {"csm", "CSM"}, {"user", "ユーザコード(UC)"}, {"maker", "メーカ"}, {"secret", "秘話"}, {"secret_type", "秘話方式"},
                                                               {"group", "chグループ"}, {"alias", "別名"}, {"key", "鍵"}, {"codec", "音声方式"}};
    const auto it = labels.find(field);
    return it == labels.end() ? field : it->second;
}

std::string fval_text(const std::string& field, const Value& v, const ValueTexts& texts) {
    if (v.kind == Value::Kind::None || (v.kind == Value::Kind::Str && v.s.empty())) return field == "csm" ? "CSMなし" : "不明";
    if (field == "group" || field == "alias" || field == "key" || field == "secret_type" || field == "codec") return py_str(v);
    if (field == "date") return v.kind == Value::Kind::Str && v.s.size() == 8 ? v.s.substr(0, 4) + "-" + v.s.substr(4, 2) + "-" + v.s.substr(6, 2) : py_str(v);
    if (field == "freq") { char out[48]; std::snprintf(out, sizeof out, "%.5fMHz", static_cast<double>(v.kind == Value::Kind::Float ? v.f : v.kind == Value::Kind::Bool ? (v.b ? 1 : 0) : v.i) / 1e6); return out; }
    if (field == "user") {
        if (v.kind != Value::Kind::Int) return py_str(v);
        const auto it = texts.user_alias.find(v.i);
        if (it != texts.user_alias.end() && !it->second.empty()) return std::to_string(v.i) + "(" + it->second + ")";
        return v.i == 0 ? "0(一斉)" : std::to_string(v.i);
    }
    if (field == "maker") {
        if (v.kind != Value::Kind::Int) return py_str(v);
        const auto it = texts.makers.find(v.i);
        return it != texts.makers.end() && !it->second.empty() ? std::to_string(v.i) + "(" + it->second + ")" : std::to_string(v.i);
    }
    if (field == "secret") {   // SECRET_LABEL.get(v): False == 0 and True == 1 are the same dictionary key
        if (v == Value::boolean(true)) return "秘話";
        if (v == Value::boolean(false)) return "平文";
        return py_str(v);
    }
    return py_str(v);
}

std::vector<std::pair<std::string, std::string>> filter_conditions(const Filters& filters, const ValueTexts& texts, bool hide_low, int crc_min, int crc_max, bool keep_unknown) {
    std::vector<std::pair<std::string, std::string>> parts;
    for (const auto& f : filters.fields) {
        std::vector<Value> ordered = f.values;
        std::stable_sort(ordered.begin(), ordered.end(), [](const Value& a, const Value& b) {
            const bool ea = a.kind == Value::Kind::None || (a.kind == Value::Kind::Str && a.s.empty()), eb = b.kind == Value::Kind::None || (b.kind == Value::Kind::Str && b.s.empty());
            return ea != eb ? !ea : py_str(a) < py_str(b);
        });
        std::string joined;
        for (std::size_t i = 0; i < ordered.size(); ++i) joined += (i ? "・" : "") + fval_text(f.field, ordered[i], texts);
        parts.emplace_back("field:" + f.field, field_label(f.field) + (f.mode == "inc" ? "=" : "≠") + joined);
    }
    if (filters.time) parts.emplace_back("time", "日時 " + (filters.time->first.empty() ? std::string("…") : fmt_dt_key(filters.time->first)) + "〜" + (filters.time->second.empty() ? std::string("…") : fmt_dt_key(filters.time->second)));
    if (filters.tod) parts.emplace_back("tod", "時間帯 " + filters.tod->first + "〜" + filters.tod->second);
    if (filters.duration) { char out[48]; std::snprintf(out, sizeof out, "%g", filters.duration->second); parts.emplace_back("dur", "長さ" + filters.duration->first + out + "s"); }
    if (filters.level) parts.emplace_back("level", level_filter_text(*filters.level));
    for (const auto& item : {std::make_pair("loss", filters.loss), std::make_pair("gap", filters.gap)}) {
        if (!item.second) continue;
        std::string text = level_filter_text(*item.second);
        text.replace(0, std::string("受信レベル").size(), std::string(item.first) == "loss" ? "欠落" : "最長欠落");
        const auto unit = text.find("dB");
        if (unit != std::string::npos) text.replace(unit, 2, std::string(item.first) == "loss" ? "%" : "ms");
        parts.emplace_back(item.first, text);
    }
    if (hide_low) {
        std::string text = crc_max >= 100 ? "CRC≥" + std::to_string(crc_min) + "%" : "CRC " + std::to_string(crc_min) + "〜" + std::to_string(crc_max) + "%";
        if (!keep_unknown) text += "(不明を除く)";
        parts.emplace_back("crc", text);
    }
    return parts;
}

RecordingFields::RecordingFields(Layout layout, CsmAlias alias, ManualKeys keys, const std::string& custom_bands_path, std::function<std::optional<double>(const std::string&)> level)
    : layout_(std::move(layout)), detail_index_(layout_.data), alias_(std::move(alias)), keys_(std::move(keys)), level_(std::move(level)) {
    for (const auto& band : load_bands(custom_bands_path))   // PLAN_BY_FREQUENCY.setdefault: the first band that holds the frequency
        for (const auto& channel : band.channels) plan_.emplace(channel.frequency_hz, PlanChannel{channel.group, channel.channel_number});
}

std::string RecordingFields::channel_group(long long frequency) const {
    if (!frequency) return "";
    const auto it = plan_.find(frequency);
    return it != plan_.end() ? it->second.group : "その他";
}

const RecordingFields::PlanChannel* RecordingFields::plan_channel(long long frequency) const {
    const auto it = plan_.find(frequency);
    return it == plan_.end() ? nullptr : &it->second;
}

HeaderInfo RecordingFields::header(const std::string& path) {
    const auto it = headers_.find(path);
    if (it != headers_.end()) return it->second;
    const auto known=raw_stamps_.find(path);
    const auto stamp=known==raw_stamps_.end()?detail_stamp(path):std::optional<DetailStamp>({known->second.first,known->second.second});
    if(stamp)if(auto cached=detail_index_.get(0,path,*stamp))try{
        const auto j=nlohmann::ordered_json::parse(*cached);
        if(j.at("ok")!=true||!j.at("freq").is_number_integer()||!j.at("csm").is_string()||!(j.at("secret").is_null()||j.at("secret").is_boolean()))throw std::runtime_error("invalid cached header");
        HeaderInfo h;h.ok=true;h.freq_hz=j["freq"].get<int64_t>();h.csm=j["csm"].get<std::string>();if(!j["secret"].is_null())h.secret=j["secret"].get<bool>();return headers_[path]=h;
    }catch(const std::exception&){} // A bad cache row is rebuilt from the recording.
    ++header_reads_;auto h=read_header_info(path);
    if(stamp&&h.ok&&detail_stamp(path)==stamp){nlohmann::ordered_json j={{"ok",true},{"freq",*h.freq_hz},{"csm",*h.csm},{"secret",h.secret?nlohmann::ordered_json(*h.secret):nlohmann::ordered_json(nullptr)}};detail_index_.put(0,path,*stamp,j.dump());}
    return headers_[path]=h;
}

const std::optional<EduSummary>& RecordingFields::summary(const std::string& path) {
    const auto it = summaries_.find(path);
    if (it != summaries_.end()) return it->second;
    std::string ep;
    if(inventory_known_){
        const auto base=recording_base(path),day=day_folder(base);
        const auto nested=(std::filesystem::u8path(layout_.edu)/std::filesystem::u8path(day)/std::filesystem::u8path(base+".jsonl")).u8string();
        const auto flat=(std::filesystem::u8path(layout_.edu)/std::filesystem::u8path(base+".jsonl")).u8string();
        if(!day.empty()&&edu_stamps_.count(nested))ep=nested;else if(edu_stamps_.count(flat))ep=flat;
    }else ep=edu_path(layout_,recording_base(path));
    if(ep.empty())return summaries_[path]=std::nullopt;
    const auto known=edu_stamps_.find(ep);
    const auto stamp=known==edu_stamps_.end()?detail_stamp(ep):std::optional<DetailStamp>({known->second.first,known->second.second});
    if(stamp)if(auto cached=detail_index_.get(1,ep,*stamp))try{
        const auto j=nlohmann::ordered_json::parse(*cached);EduSummary s;
        auto count=[&](const char* name){const auto& v=j.at(name);if(!v.is_number_integer()||v.get<long long>()<0)throw std::runtime_error("invalid cached count");return v.get<long long>();};
        s.tot=count("tot");s.okc=count("okc");s.okp=count("okp");s.voice=count("voice");s.traffic=count("traffic");
        s.bursts=count("bursts");s.lost=count("lost");s.max_missed=count("max_missed");s.missed_unknown=count("missed_unknown");s.malformed=count("malformed");
        auto integer=[&](const char* name)->std::optional<long long>{const auto& v=j.at(name);if(v.is_null())return {};if(!v.is_number_integer())throw std::runtime_error("invalid cached integer");return v.get<long long>();};
        auto flag=[&](const char* name)->std::optional<bool>{const auto& v=j.at(name);if(v.is_null())return {};if(!v.is_boolean())throw std::runtime_error("invalid cached flag");return v.get<bool>();};
        s.uc=integer("uc");s.mk=integer("mk");s.sec=flag("sec");s.rsec=flag("rsec");s.ext=j.at("ext").get<bool>();
        if(!j.at("crc_pct").is_null()){if(!j["crc_pct"].is_number())throw std::runtime_error("invalid cached CRC");s.crc_pct=j["crc_pct"].get<double>();if(*s.crc_pct<0||*s.crc_pct>100)throw std::runtime_error("invalid cached CRC");}
        return summaries_[path]=s;
    }catch(const std::exception&){}
    ++summary_reads_;auto summary=parse_summary(ep);
    if(stamp&&summary&&detail_stamp(ep)==stamp)detail_index_.put(1,ep,*stamp,summary->to_json().dump());
    return summaries_[path]=std::move(summary);
}

void RecordingFields::refresh_recordings(const std::vector<FileEntry>& raw, const std::vector<FileEntry>& edu) {
    FileStamps raw_now, edu_now;
    for (const auto& file : raw) raw_now[file.path] = {file.size, file.mtime_ns};
    for (const auto& file : edu) edu_now[file.path] = {file.size, file.mtime_ns};
    std::set<std::string> changed_edu;
    for (const auto& file : edu_now) {
        const auto old = edu_stamps_.find(file.first);
        if (old == edu_stamps_.end() || old->second != file.second) changed_edu.insert(recording_base(file.first));
    }
    for (const auto& file : edu_stamps_) if (!edu_now.count(file.first)) changed_edu.insert(recording_base(file.first));
    for (const auto& file : raw_stamps_) {
        const auto now = raw_now.find(file.first);
        if (now == raw_now.end() || now->second != file.second) forget(file.first);
    }
    for (auto it = summaries_.begin(); it != summaries_.end();) {
        if (changed_edu.count(recording_base(it->first))) it = summaries_.erase(it); else ++it;
    }
    raw_stamps_ = std::move(raw_now);
    edu_stamps_ = std::move(edu_now);
    inventory_known_=true;
    detail_index_.prune(raw,edu);
    raw_sizes_.clear();
    for (const auto& file : raw) raw_sizes_[file.path] = file.size;
}

std::optional<double> RecordingFields::duration(const std::string& path) {
    const auto known = raw_sizes_.find(path);
    if (known != raw_sizes_.end()) return raw_duration_from_size(known->second);
    std::error_code ec;
    const auto size = std::filesystem::file_size(std::filesystem::u8path(path), ec);
    return ec ? std::nullopt : raw_duration_from_size(static_cast<std::int64_t>(size));
}

std::optional<double> RecordingFields::level_db(const std::string& path) { return level_ ? level_(path) : std::nullopt; }

Value RecordingFields::field(const std::string& path, const std::string& name) {
    if (name == "loss" || name == "gap") {
        const auto d = duration(path);
        const auto expected = d ? std::optional<long long>(static_cast<long long>(std::nearbyint(*d / .08))) : std::nullopt;
        const auto values = gap_values(summary(path), expected);
        if (name == "gap") return values.second ? Value::integer(*values.second) : Value::none();
        if (!values.first) return Value::none();
        Value value; value.kind = Value::Kind::Float; value.f = *values.first; return value;
    }
    if (name == "date") return Value::text(name_date(path));
    const HeaderInfo h = header(path);
    if (name == "freq") return h.ok ? Value::integer(*h.freq_hz) : Value::none();
    if (name == "csm") return Value::text(h.ok ? *h.csm : "");
    auto codec = [&] {
        std::string lowered = file_name(path);
        for (auto& c : lowered) if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
        const std::string tail = "_ralcwi.t98raw";
        return lowered.size() >= tail.size() && lowered.compare(lowered.size() - tail.size(), tail.size(), tail) == 0 ? std::string("RALCWI") : std::string("AMBE");
    };
    if (name == "codec") return Value::text(codec());
    if (name == "secret") {
        std::optional<bool> secret = h.ok ? h.secret : std::nullopt;
        if (codec() == "RALCWI") {   // older RALCWI headers say plain CallStat: repeated valid secondary-control evidence decides
            const auto& s = summary(path);
            const std::optional<bool> ralcwi = s ? s->rsec : std::nullopt;
            if ((ralcwi && *ralcwi) || (!secret && ralcwi && !*ralcwi)) secret = ralcwi;
        }
        if (!secret) { const auto& s = summary(path); secret = s ? s->sec : std::nullopt; }
        return secret ? Value::boolean(*secret) : Value::none();
    }
    if (name == "group") {
        if (!h.ok || !h.freq_hz || !*h.freq_hz) return Value::none();
        return Value::text(channel_group(*h.freq_hz));
    }
    if (name == "alias") return Value::text(h.ok && h.csm && !h.csm->empty() && alias_.count(*h.csm) ? "別名あり" : "別名なし");
    if (name == "key" || name == "secret_type") {
        const Value secret = field(path, "secret");
        if (!(secret.kind == Value::Kind::Bool && secret.b)) return name == "key" ? Value::text("平文・不明") : Value::none();
        const auto& s = summary(path);
        std::optional<int> key;
        if (h.ok && h.csm && !h.csm->empty()) { const auto it = keys_.by_csm.find(*h.csm); if (it != keys_.by_csm.end()) key = it->second; }   // the playback's order: CSM, UC, frequency
        if (!key && s && s->uc) { const auto it = keys_.by_user.find(*s->uc); if (it != keys_.by_user.end()) key = it->second; }
        if (!key && h.ok && h.freq_hz) { const auto it = keys_.by_freq.find(*h.freq_hz); if (it != keys_.by_freq.end()) key = it->second; }
        if (name == "key") return Value::text(key ? "鍵確定" : "鍵未確定(秘話)");
        if (!key) return Value::text(s && s->ext ? "強化秘話" : "方式未判定(秘話)");
        int series = 0, code = 0;
        t98_key_split(*key, &series, &code);
        return Value::text(series ? "強化秘話" : "通常秘話");
    }
    const auto& s = summary(path);
    if (name == "user") return s && s->uc ? Value::integer(*s->uc) : Value::none();
    if (name == "maker") return s && s->mk ? Value::integer(*s->mk) : Value::none();
    return Value::none();
}

}  // namespace keytool
}  // namespace t98
