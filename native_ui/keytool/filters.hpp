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
// The recording list's filters (key_tool.py: _passes_filters, in_time_of_day, parse_dt_key, the level and duration conditions, deserialize_filters) and the field values they test
// (KeyTool._file_field: date, frequency, CSM, secret, codec, channel group, alias, key and secret type, user and maker codes). tests/test_keytool_filters_native.py.
#pragma once
#include <functional>
#include <map>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "edu_summary.hpp"
#include "detail_index.hpp"
#include "json.hpp"
#include "recording_files.hpp"
#include "tables.hpp"

namespace t98 {
namespace keytool {

// a field value as Python holds it: None, bool, int, float or str; True == 1 and 1 == 1.0
struct Value {
    enum class Kind { None, Bool, Int, Float, Str } kind = Kind::None;
    bool b = false;
    long long i = 0;
    double f = 0;
    std::string s;
    static Value none() { return {}; }
    static Value boolean(bool v) { Value x; x.kind = Kind::Bool; x.b = v; return x; }
    static Value integer(long long v) { Value x; x.kind = Kind::Int; x.i = v; return x; }
    static Value text(std::string v) { Value x; x.kind = Kind::Str; x.s = std::move(v); return x; }
    nlohmann::ordered_json to_json() const;
    static std::optional<Value> from_json(const nlohmann::ordered_json& j);   // nullopt: a list or an object (unhashable in Python)
};
bool operator==(const Value& a, const Value& b);

struct FieldFilter { std::string field, mode; std::vector<Value> values; };   // mode "inc" / "exc"
struct Level { std::optional<double> lo, hi; bool unknown = false; };
struct Filters {
    std::vector<FieldFilter> fields;
    std::optional<std::pair<std::string, std::string>> time;     // "yyyyMMddHHmmss" lower and upper keys; "" = open
    std::optional<std::pair<std::string, std::string>> tod;      // "HH:MM" start and end of the day
    std::optional<std::pair<std::string, double>> duration;      // (">=", "<=", "==", seconds)
    std::optional<Level> level;
    std::optional<Level> loss, gap;  // loss percent / longest gap in milliseconds, inclusive bounds
};

std::optional<int> parse_time_of_day(const std::string& text);                       // minutes since 0:00
bool in_time_of_day(const std::string& name, const std::pair<std::string, std::string>& tod);
std::optional<std::string> parse_dt_key(const std::string& text, bool is_end);       // "yyyyMMddHHmmss"
std::string fmt_dt_key(const std::string& key);
std::optional<Level> parse_level_filter(const nlohmann::ordered_json& saved);
std::string level_filter_text(const Level& level);
// deserialize_filters: nullopt fields / duration on a broken value (the Python gives empty filters then)
Filters deserialize_filters(const nlohmann::ordered_json& saved);
// serialize_filters: {"filters": {field: {"mode", "values"}}, "dur": [op, seconds] | null}; the other conditions are saved by the caller (time_range, time_of_day, level)
nlohmann::ordered_json serialize_filters(const Filters& filters);

// the texts of the filter chips and of a value in a menu (KeyTool._fval_text, _FIELD_LABEL, _filter_conditions, _value_label)
struct ValueTexts { NumberAlias user_alias, makers; };
std::string py_str(const Value& v);                                                             // str(v) of the Python value
std::string field_label(const std::string& field);                                              // "日付", "周波数", "CSM", ...
std::string fval_text(const std::string& field, const Value& v, const ValueTexts& texts);
std::vector<std::pair<std::string, std::string>> filter_conditions(const Filters& filters, const ValueTexts& texts, bool hide_low, int crc_min, int crc_max, bool keep_unknown);   // (key to remove it, chip text)

// where a recording's field values come from
class FieldSource {
public:
    virtual ~FieldSource() = default;
    virtual Value field(const std::string& path, const std::string& name) = 0;
    virtual std::optional<double> duration(const std::string& path) = 0;
    virtual std::optional<double> level_db(const std::string& path) = 0;
};
bool passes_filters(const std::string& path, const Filters& filters, FieldSource& source);

// the field values of KeyTool._file_field over the files of a data folder
class RecordingFields : public FieldSource {
public:
    RecordingFields(Layout layout, CsmAlias alias, ManualKeys keys, const std::string& custom_bands_path, std::function<std::optional<double>(const std::string&)> level = nullptr);
    Value field(const std::string& path, const std::string& name) override;
    std::optional<double> duration(const std::string& path) override;
    std::optional<double> level_db(const std::string& path) override;
    const std::optional<EduSummary>& summary(const std::string& path);
    HeaderInfo header(const std::string& path);
    void forget(const std::string& path) { headers_.erase(path); summaries_.erase(path); raw_sizes_.erase(path); }   // the file changed: read it again at the next lookup
    void refresh_recordings(const std::vector<FileEntry>& raw, const std::vector<FileEntry>& edu);
    void flush_index() { detail_index_.flush(); }
    nlohmann::ordered_json index_stats() const { return {{"enabled",detail_index_.enabled()},{"hits",detail_index_.hits},{"misses",detail_index_.misses},{"writes",detail_index_.writes},{"header_reads",header_reads_},{"summary_reads",summary_reads_}}; }
    void update_tables(CsmAlias alias, ManualKeys keys) { alias_ = std::move(alias); keys_ = std::move(keys); }
    std::string channel_group(long long frequency) const;   // "" when there is no frequency
    struct PlanChannel { std::string group; int number = 0; };
    const PlanChannel* plan_channel(long long frequency) const;   // PLAN_BY_FREQUENCY.get(frequency)
private:
    Layout layout_;
    DetailIndex detail_index_;
    uint64_t header_reads_=0,summary_reads_=0;
    bool inventory_known_=false;
    CsmAlias alias_;
    ManualKeys keys_;
    std::map<long long, PlanChannel> plan_;
    std::function<std::optional<double>(const std::string&)> level_;
    std::map<std::string, HeaderInfo> headers_;
    std::map<std::string, std::optional<EduSummary>> summaries_;
    using FileStamps = std::map<std::string, std::pair<std::int64_t, std::int64_t>>;
    FileStamps raw_stamps_, edu_stamps_;
    std::map<std::string, std::int64_t> raw_sizes_;
};

}  // namespace keytool
}  // namespace t98
