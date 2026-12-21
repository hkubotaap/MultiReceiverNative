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
#include "perf_monitor.hpp"

#include <windows.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <ctime>
#include <fstream>
#include <regex>

#include "u8fs.hpp"

namespace t98 {
namespace perf {
namespace {

using json = nlohmann::ordered_json;

std::string fmt(const char* format, double value) {
    char buffer[96];
    std::snprintf(buffer, sizeof buffer, format, value);
    return buffer;
}

// float(report.get(key, 0)) for a JSON value (numbers and numeric text)
double number(const json& object, const char* key, double fallback = 0.0) {
    if (!object.is_object()) return fallback;
    const auto it = object.find(key);
    if (it == object.end()) return fallback;
    if (it->is_number()) return it->get<double>();
    if (it->is_boolean()) return it->get<bool>() ? 1.0 : 0.0;
    return fallback;
}

json object_of(const json& v, const char* key) {
    if (v.is_object()) {
        const auto it = v.find(key);
        if (it != v.end() && it->is_object()) return *it;
    }
    return json::object();
}

// top_blocks: the blocks themselves, without their inner stages ("rf.*")
std::vector<std::pair<std::string, json>> top_blocks(const json& blocks) {
    std::vector<std::pair<std::string, json>> out;
    if (!blocks.is_object()) return out;
    for (const auto& [name, block] : blocks.items()) if (name.find('.') == std::string::npos) out.emplace_back(name, block);
    return out;
}

// round(x, 1) as Python gives it
double round1(double x) { return std::strtod(fmt("%.1f", x).c_str(), nullptr); }

std::string strip(const std::string& s) {
    const auto b = s.find_first_not_of(" \t\r\n\v\f");
    return b == std::string::npos ? std::string() : s.substr(b, s.find_last_not_of(" \t\r\n\v\f") - b + 1);
}

std::string now_stamp() {
    std::time_t now = std::time(nullptr);
    std::tm local{};
    localtime_s(&local, &now);
    char buffer[32];
    std::strftime(buffer, sizeof buffer, "%Y-%m-%d %H:%M:%S", &local);
    return buffer;
}

// Python's repr(float): the shortest digits that read back the same, fixed notation for exponents -4..15, else d.ddde+XX
std::string float_repr(double value) {
    if (std::isnan(value) || std::isinf(value)) return value != value ? "NaN" : value > 0 ? "Infinity" : "-Infinity";
    if (value == 0) return std::signbit(value) ? "-0.0" : "0.0";
    char buffer[64];
    int precision = 0;
    for (precision = 0; precision < 17; ++precision) {
        std::snprintf(buffer, sizeof buffer, "%.*e", precision, value);
        if (std::strtod(buffer, nullptr) == value) break;
    }
    std::string text = buffer;   // d.ddde+XX
    const bool negative = text[0] == '-';
    if (negative) text.erase(0, 1);
    const auto e = text.find('e');
    const int exponent = std::atoi(text.c_str() + e + 1);
    std::string digits = text.substr(0, e);
    digits.erase(std::remove(digits.begin(), digits.end(), '.'), digits.end());
    std::string out;
    if (exponent >= -4 && exponent < 16) {
        if (exponent >= 0) {
            while (static_cast<int>(digits.size()) < exponent + 1) digits += '0';
            out = digits.substr(0, static_cast<std::size_t>(exponent) + 1) + "." + (static_cast<int>(digits.size()) > exponent + 1 ? digits.substr(static_cast<std::size_t>(exponent) + 1) : "0");
        } else {
            out = "0." + std::string(static_cast<std::size_t>(-exponent - 1), '0') + digits;
        }
    } else {
        out = digits.substr(0, 1) + (digits.size() > 1 ? "." + digits.substr(1) : "") + "e" + (exponent < 0 ? "-" : "+") + (std::abs(exponent) < 10 ? "0" : "") + std::to_string(std::abs(exponent));
    }
    return (negative ? "-" : "") + out;
}

// json.dumps(value, ensure_ascii=False, separators=(",", ":"))
std::string dumps(const json& value) {
    if (value.is_object()) {
        std::string out = "{";
        bool first = true;
        for (const auto& [k, v] : value.items()) { out += (first ? "" : ",") + json(k).dump(-1, ' ', false, json::error_handler_t::replace) + ":" + dumps(v); first = false; }
        return out + "}";
    }
    if (value.is_array()) {
        std::string out = "[";
        for (std::size_t i = 0; i < value.size(); ++i) out += (i ? "," : "") + dumps(value[i]);
        return out + "]";
    }
    if (value.is_number_float()) return float_repr(value.get<double>());
    return value.dump(-1, ' ', false, json::error_handler_t::replace);
}

}  // namespace

const char* level_name(Level level) {
    switch (level) {
        case Level::Ok: return "ok";
        case Level::Warn: return "warn";
        case Level::Bad: return "bad";
        default: return "none";
    }
}

Level Snapshot::level() const {
    Level result = Level::None;
    for (const Item* item : {&rf, &audio, &cpu, &gui}) result = std::max(result, item->level);
    if (quality) result = std::max(result, quality->level);
    if (load) result = std::max(result, load->level);
    return result;
}

// ---------------------------------------------------------------------------------------------------------- RfRate
void RfRate::reset() {
    points_.clear();
    lost_sec = 0.0;
    lost_before_ = 0.0;
    origin_.reset();
    overflows.reset();
    ovf_before_ = 0;
    ovf_origin_.reset();
    ovf_last_.reset();
    ovf_points_.clear();
}

double RfRate::run_lost() const {
    if (!origin_ || points_.empty()) return 0.0;
    const Point& p0 = *origin_;
    const Point& p1 = points_.back();
    const double shortfall = (p1.at - p0.at) - static_cast<double>(p1.count - p0.count) / p0.rate;
    return shortfall > 0.2 ? shortfall : 0.0;   // below one processing chunk = timing noise
}

void RfRate::feed(const nlohmann::json& state) {
    if (!state.is_object()) return;
    const auto count_it = state.find("count"), t_it = state.find("t"), rate_it = state.find("rate");
    if (count_it == state.end() || t_it == state.end() || rate_it == state.end() || !count_it->is_number() || !t_it->is_number() || !rate_it->is_number()) return;
    const std::int64_t count = count_it->is_number_integer() ? count_it->get<std::int64_t>() : static_cast<std::int64_t>(count_it->get<double>());
    const double at = t_it->get<double>(), rate = rate_it->get<double>();
    if (rate <= 0) return;
    if (!points_.empty()) {
        const Point last = points_.back();
        if (at <= last.at) return;
        if (count < last.count || rate != last.rate) {   // the backend restarted or changed rate
            points_.clear();
            lost_before_ += run_lost();
            origin_.reset();
            if (ovf_origin_) ovf_before_ += *ovf_last_ - *ovf_origin_;
            ovf_origin_.reset();
            ovf_last_.reset();
        }
    }
    if (!origin_) origin_ = Point{at, count, rate};
    const auto ovf = state.find("ovf");
    if (ovf != state.end() && ovf->is_number_integer() && ovf->get<std::int64_t>() >= 0) {
        const std::int64_t value = ovf->get<std::int64_t>();
        if (!ovf_origin_ || value < *ovf_last_) {
            if (ovf_origin_) ovf_before_ += *ovf_last_ - *ovf_origin_;
            ovf_origin_ = value;
        }
        ovf_last_ = value;
        overflows = ovf_before_ + value - *ovf_origin_;
        ovf_points_.emplace_back(at, *overflows);
        while (!ovf_points_.empty() && at - ovf_points_.front().first > OverflowWindowSec) ovf_points_.pop_front();
    }
    points_.push_back({at, count, rate});
    // Net shortfall since the run began (per-step sums grew by seconds a minute)
    lost_sec = lost_before_ + run_lost();
    while (!points_.empty() && at - points_.front().at > RfWindowSec) points_.pop_front();
}

std::int64_t RfRate::recent_overflows() const {
    if (ovf_points_.size() < 2) return 0;
    return std::max<std::int64_t>(0, ovf_points_.back().second - ovf_points_.front().second);
}

std::string RfRate::overflow_text() const {
    if (!overflows) return "";
    std::string text = "・SDRあふれ " + std::to_string(*overflows) + "回";
    if (lost_sec > 0 && !*overflows) text += "（あふれなしの欠落: USB・ドングル側）";
    return text;
}

std::optional<double> RfRate::ratio() const {
    if (points_.size() < 2) return std::nullopt;
    const Point& p0 = points_.front();
    const Point& p1 = points_.back();
    if (p1.at - p0.at < RfWindowSec / 2) return std::nullopt;
    return static_cast<double>(p1.count - p0.count) / ((p1.at - p0.at) * p0.rate);
}

// ---------------------------------------------------------------------------------------------------- AudioHealthTail
void AudioHealthTail::start() {
    std::error_code ec;
    const auto size = std::filesystem::file_size(path_, ec);
    offset_ = ec ? 0 : size;
}

void AudioHealthTail::poll(double now) {
    if (!offset_) start();
    std::error_code ec;
    const auto size = std::filesystem::file_size(path_, ec);
    if (!ec) {
        if (size < *offset_) offset_ = 0;   // rotated
        if (size > *offset_) {
            std::ifstream in(path_, std::ios::binary);
            if (in) {
                in.seekg(static_cast<std::streamoff>(*offset_));
                std::string chunk(static_cast<std::size_t>(size - *offset_), '\0');
                in.read(chunk.data(), static_cast<std::streamsize>(chunk.size()));
                chunk.resize(static_cast<std::size_t>(in.gcount()));
                const auto last_newline = chunk.rfind('\n');
                const std::size_t end = last_newline == std::string::npos ? 0 : last_newline + 1;
                *offset_ += end;
                static const std::regex field("(dry_late|dry_rf|late_gaps|under|trim)=(\\d+)");
                std::size_t start = 0;
                while (start < end) {
                    std::size_t stop = chunk.find_first_of("\r\n", start);
                    if (stop == std::string::npos || stop > end) stop = end;
                    const std::string line = chunk.substr(start, stop - start);
                    start = stop + (stop + 1 < end && chunk[stop] == '\r' && chunk[stop + 1] == '\n' ? 2 : 1);
                    std::map<std::string, std::int64_t> counts;
                    for (std::sregex_iterator it(line.begin(), line.end(), field), last; it != last; ++it) counts[(*it)[1]] = std::stoll((*it)[2]);
                    if (!counts.empty()) {
                        events.push_back({now, counts, strip(line)});
                        ++received;
                    }
                }
            }
        }
    }
    while (!events.empty() && now - events.front().at > HistorySec) events.pop_front();
}

std::map<std::string, std::int64_t> AudioHealthTail::totals(double now, double window) const {
    std::map<std::string, std::int64_t> totals;
    for (const auto& event : events)
        if (now - event.at <= window) for (const auto& [name, value] : event.counts) totals[name] += value;
    return totals;
}

// ------------------------------------------------------------------------------------------------------------ GuiLag
void GuiLag::tick(double now) {
    if (last) lags_.emplace_back(now, std::max(0.0, now - *last - interval_));
    last = now;
    while (!lags_.empty() && now - lags_.front().first > RfWindowSec) lags_.pop_front();
}

double GuiLag::worst() const {
    double worst = 0.0;
    for (const auto& [at, lag] : lags_) worst = std::max(worst, lag);
    return worst;
}

// -------------------------------------------------------------------------------------------------------- StallBreakdown
const char* process_label(const std::string& process) {
    if (process == "backend") return "RF受信部";
    if (process == "protocol") return "プロトコル処理";
    if (process == "audio") return "音声";
    if (process == "secret") return "秘話";
    return nullptr;
}

std::string block_label(const std::string& name) {
    static const std::map<std::string, std::string> labels = {
        {"sync_correlator", "同期検出"}, {"spectrum", "スペクトル"}, {"freq_error", "周波数ずれ監視"}, {"level_meter", "入力レベル計"},
        {"dqpsk_scan", "DQPSK全ch監視"}, {"dqpsk_rtcm", "DQPSK受信・保存"}, {"protocol_loop", "フレーム処理"}, {"audio_loop", "音声処理"}};
    const auto it = labels.find(name);
    return it == labels.end() ? name : it->second;
}

namespace {
std::string label_of(const std::string& process) {
    const char* label = process_label(process);
    return label ? label : process;
}
}  // namespace

void StallBreakdown::reset() {
    reports_.clear();
    seen_.clear();
}

void StallBreakdown::feed(double now, const Timing& timing) {
    for (const auto& [process, entry] : timing) {
        const auto& [received_at, report] = entry;
        const auto seen = seen_.find(process);
        if (seen != seen_.end() && seen->second == received_at) continue;
        seen_[process] = received_at;
        auto& entries = reports_[process];
        entries.emplace_back(now, report);
        while (!entries.empty() && now - entries.front().first > BreakdownWindowSec) entries.pop_front();
        accumulate(process, report);
        const std::string text = event_text(process, report);
        if (!text.empty()) {
            events.emplace_back(static_cast<double>(std::time(nullptr)), text);
            ++received;
            append_log(text, process, report);
            while (events.size() > 200) events.pop_front();
        }
    }
}

void StallBreakdown::accumulate(const std::string& process, const json& report) {
    if (!minute_.count(process)) minute_order_.push_back(process);
    Entry& entry = minute_[process];
    ++entry.reports;
    entry.lag = std::max(entry.lag, number(report, "lag_ms"));
    entry.gc = std::max(entry.gc, number(report, "gc_ms"));
    const json blocks = object_of(report, "blocks");
    for (const auto& [name, block] : top_blocks(blocks))
        if (number(block, "max_ms") > entry.slowest.second) entry.slowest = {name, number(block, "max_ms")};
    // every block's and stage's time, summed over the minute
    for (const auto& [name, block] : blocks.items()) {
        if (!entry.busy.count(name)) { entry.busy[name] = {0, 0.0, 0.0}; entry.busy_order.push_back(name); }
        auto& [calls, busy_ms, max_ms] = entry.busy[name];
        calls += static_cast<std::int64_t>(number(block, "calls"));
        busy_ms += number(block, "busy_ms");
        max_ms = std::max(max_ms, number(block, "max_ms"));
    }
    entry.gap = std::max(entry.gap, number(object_of(blocks, "spectrum"), "gap_ms"));
    const json extra = object_of(report, "extra");
    entry.delay = std::max(entry.delay, number(extra, "frame_delay_ms"));
    if (extra.contains("sdr_ring_ms")) {
        entry.ring = std::max(entry.ring < 0 ? 0.0 : entry.ring, number(extra, "sdr_ring_ms"));
        entry.overflows = std::max(entry.overflows, static_cast<std::int64_t>(number(extra, "sdr_overflows")));
    }
}

std::optional<std::string> StallBreakdown::summary(double now, const std::string& extra) {
    if (!summary_at_) { summary_at_ = now; return std::nullopt; }
    if (now - *summary_at_ < 60 || minute_.empty()) return std::nullopt;
    summary_at_ = now;
    std::vector<std::string> parts;
    for (const char* process : {"backend", "protocol", "audio", "secret"}) {
        const auto it = minute_.find(process);
        if (it == minute_.end()) continue;
        const Entry& entry = it->second;
        std::string text = label_of(process) + " 停止" + fmt("%.0f", entry.lag) + "ms GC" + fmt("%.0f", entry.gc) + "ms";
        if (!entry.slowest.first.empty()) text += " 最長" + block_label(entry.slowest.first) + fmt("%.0f", entry.slowest.second) + "ms";
        if (std::string(process) == "backend") {
            text += " 途切れ" + fmt("%.0f", entry.gap) + "ms";
            if (entry.ring >= 0) text += " リング待ち" + fmt("%.0f", entry.ring) + "ms あふれ累計" + std::to_string(entry.overflows);
        }
        if (std::string(process) == "protocol") text += " フレーム遅れ" + fmt("%.0f", entry.delay) + "ms";
        parts.push_back(text + "（報告" + std::to_string(entry.reports) + "）");
    }
    std::string tail;
    for (const auto& process : minute_order_) {
        const Entry& entry = minute_.at(process);
        if (entry.busy.empty()) continue;
        std::vector<std::string> order = entry.busy_order;
        std::stable_sort(order.begin(), order.end(), [&](const std::string& a, const std::string& b) { return std::get<1>(entry.busy.at(a)) > std::get<1>(entry.busy.at(b)); });
        json blocks = json::object();
        for (const auto& name : order) {
            const auto& [calls, busy_ms, max_ms] = entry.busy.at(name);
            blocks[name] = json{{"calls", calls}, {"busy_ms", round1(busy_ms)}, {"max_ms", round1(max_ms)}};
        }
        json item = json{{"reports", entry.reports}, {"blocks", blocks}};
        tail += "    " + process + " busy " + dumps(item) + "\n";
    }
    std::string line = "1分間の最大: ";
    for (std::size_t i = 0; i < parts.size(); ++i) line += (i ? " / " : "") + parts[i];
    if (!extra.empty()) line += " / " + extra;
    minute_.clear();
    minute_order_.clear();
    write(now_stamp() + " " + line + "\n" + tail);
    return line;
}

void StallBreakdown::append_log(const std::string& text, const std::string& process, const json& report) {
    write(now_stamp() + " " + text + "\n    " + process + " " + dumps(report) + "\n");
}

void StallBreakdown::write(const std::string& text) {
    if (log_path.empty()) return;
    std::error_code ec;
    if (std::filesystem::exists(log_path, ec) && std::filesystem::file_size(log_path, ec) > 5 * 1024 * 1024) {
        std::filesystem::path rotated = log_path;
        rotated += ".1";
        std::filesystem::rename(log_path, rotated, ec);
    }
    std::ofstream out(log_path, std::ios::binary | std::ios::app);
    if (out) out.write(text.data(), static_cast<std::streamsize>(text.size()));
}

std::string StallBreakdown::event_text(const std::string& process, const json& report) {
    const std::string label = label_of(process);
    const double lag = number(report, "lag_ms");
    const json blocks = object_of(report, "blocks");
    std::optional<std::pair<std::string, double>> slowest;   // max over the top blocks by max_ms (the first of equals)
    for (const auto& [name, block] : top_blocks(blocks)) {
        const double m = number(block, "max_ms");
        if (!slowest || m > slowest->second) slowest = {name, m};
    }
    std::vector<std::string> parts;
    if (lag >= StallEventMs) {
        std::string cause;
        if (slowest && slowest->second >= lag * 0.5) cause = "（1回の処理が長い: " + block_label(slowest->first) + " " + fmt("%.2f", slowest->second / 1000) + "秒）";
        else if (number(report, "gc_ms") >= lag * 0.5) cause = "（ガベージコレクション " + fmt("%.2f", number(report, "gc_ms") / 1000) + "秒）";
        else cause = "（計っている処理はどれも短い: ライブラリ内の処理・ディスク・OSによる停止の可能性）";
        parts.push_back("Pythonが " + fmt("%.2f", lag / 1000) + "秒 止まった" + cause);
    } else if (slowest && slowest->second >= StallEventMs) {
        parts.push_back(block_label(slowest->first) + " の1回の処理が " + fmt("%.2f", slowest->second / 1000) + "秒");
    }
    const double gap = number(object_of(blocks, "spectrum"), "gap_ms");
    if (process == "backend" && gap >= StreamGapMs && lag < gap * 0.5) parts.push_back("受信データの流れが " + fmt("%.2f", gap / 1000) + "秒 途切れた（Python以外: SDR・GNU Radio側）");
    const double delay = number(object_of(report, "extra"), "frame_delay_ms");
    if (delay >= FrameDelayMs) parts.push_back("RF受信部からのフレームが最大 " + fmt("%.2f", delay / 1000) + "秒 遅れて届いた");
    if (parts.empty()) return "";
    std::string text = label + ": ";
    for (std::size_t i = 0; i < parts.size(); ++i) text += (i ? "、" : "") + parts[i];
    return text;
}

std::vector<StallBreakdown::Row> StallBreakdown::rows() const {
    std::vector<Row> rows;
    for (const char* process : {"backend", "protocol", "audio", "secret"}) {
        const auto it = reports_.find(process);
        if (it == reports_.end() || it->second.empty()) continue;
        double lag = 0, gc = 0, delay = 0, gap = 0;
        std::vector<std::pair<std::string, double>> worst;   // insertion order, like the dict
        for (const auto& [at, report] : it->second) {
            lag = std::max(lag, number(report, "lag_ms"));
            gc = std::max(gc, number(report, "gc_ms"));
            for (const auto& [name, block] : top_blocks(object_of(report, "blocks"))) {
                auto found = std::find_if(worst.begin(), worst.end(), [&](const auto& w) { return w.first == name; });
                if (found == worst.end()) worst.emplace_back(name, number(block, "max_ms")); else found->second = std::max(found->second, number(block, "max_ms"));
            }
            delay = std::max(delay, number(object_of(report, "extra"), "frame_delay_ms"));
            gap = std::max(gap, number(object_of(object_of(report, "blocks"), "spectrum"), "gap_ms"));
        }
        std::optional<std::pair<std::string, double>> slowest;
        for (const auto& w : worst) if (!slowest || w.second > slowest->second) slowest = w;
        std::vector<std::string> extra;
        if (std::string(process) == "protocol") extra.push_back("フレームの遅れ 最大 " + fmt("%.0f", delay) + " ms");
        if (std::string(process) == "backend") extra.push_back("データの途切れ 最大 " + fmt("%.0f", gap) + " ms");
        std::string joined;
        for (std::size_t i = 0; i < extra.size(); ++i) joined += (i ? "・" : "") + extra[i];
        Row row{label_of(process), lag, gc, std::nullopt, joined};
        if (slowest) row.slowest = std::make_pair(block_label(slowest->first), slowest->second);
        rows.push_back(std::move(row));
    }
    return rows;
}

// ------------------------------------------------------------------------------------------------------ ReceptionLoss
void ReceptionLoss::reset() {
    last_.clear();
    points_.clear();
    primed_ = false;
}

void ReceptionLoss::feed(double now, const std::map<int, nlohmann::json>& channels) {
    std::map<int, Last> seen;
    for (const auto& [channel, snapshot] : channels) {
        if (!snapshot.is_object()) continue;
        const auto session = snapshot.find("session"), received = snapshot.find("received"), lost = snapshot.find("lost");
        if (session == snapshot.end() || !session->is_string() || received == snapshot.end() || !received->is_number_integer() || lost == snapshot.end() || !lost->is_number_integer()) continue;
        const Last current{session->get<std::string>(), received->get<std::int64_t>(), lost->get<std::int64_t>()};
        seen[channel] = current;
        const auto previous = last_.find(channel);
        if (!primed_) continue;
        std::int64_t d_received, d_lost;
        if (previous != last_.end() && previous->second.session == current.session && current.received >= previous->second.received && current.lost >= previous->second.lost) {
            d_received = current.received - previous->second.received;
            d_lost = current.lost - previous->second.lost;
        } else if (previous != last_.end() && previous->second.session == current.session) {
            continue;   // counters went backwards: ignore this sample
        } else {
            d_received = current.received;   // a call that began since the last sample
            d_lost = current.lost;
        }
        if (d_received || d_lost) points_.push_back({now, d_received, d_lost});
    }
    last_ = seen;
    primed_ = true;
    while (!points_.empty() && now - points_.front().at > QualityWindowSec) points_.pop_front();
}

std::pair<std::int64_t, std::int64_t> ReceptionLoss::totals() const {
    std::int64_t received = 0, lost = 0;
    for (const auto& p : points_) { received += p.received; lost += p.lost; }
    return {received, lost};
}

// ----------------------------------------------------------------------------------------------------------- CpuSampler
CpuSample CpuSampler::sample(const std::map<std::string, std::uint32_t>& roles) {
    auto seconds_of = [](const FILETIME& f) { return (static_cast<double>(f.dwHighDateTime) * 4294967296.0 + f.dwLowDateTime) * 1e-7; };
    LARGE_INTEGER counter, frequency;
    QueryPerformanceCounter(&counter);
    QueryPerformanceFrequency(&frequency);
    const double now = static_cast<double>(counter.QuadPart) / static_cast<double>(frequency.QuadPart);
    std::map<std::string, std::pair<std::uint32_t, std::optional<double>>> current;
    for (const auto& [role, pid] : roles) {
        std::optional<double> total;
        if (HANDLE handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid)) {
            FILETIME created, exited, kernel, user;
            if (GetProcessTimes(handle, &created, &exited, &kernel, &user)) total = seconds_of(kernel) + seconds_of(user);
            CloseHandle(handle);
        }
        current[role] = {pid, total};
    }
    std::optional<std::pair<double, double>> system;
    {
        FILETIME idle, kernel, user;
        if (GetSystemTimes(&idle, &kernel, &user)) system = std::make_pair(seconds_of(idle), seconds_of(kernel) + seconds_of(user));   // kernel time includes idle
    }
    const auto previous = last_;
    last_ = Last{now, current, system};
    CpuSample result;
    if (!previous) return result;
    const double elapsed = std::max(1e-6, now - previous->at);
    for (const auto& [role, entry] : current) {
        const auto before = previous->current.find(role);
        if (entry.second && before != previous->current.end() && before->second.first == entry.first && before->second.second)
            result.emplace_back(role, 100.0 * (*entry.second - *before->second.second) / elapsed);
    }
    if (system && previous->system) {
        const double busy = (system->second - system->first) - (previous->system->second - previous->system->first);
        const double wall = system->second - previous->system->second;
        if (wall > 0) result.emplace_back("total", 100.0 * busy / wall);
    }
    return result;
}

// ---------------------------------------------------------------------------------------------------------- PerfMonitor
PerfMonitor::PerfMonitor(double tick_interval_sec, Sampler sampler, std::filesystem::path audio_log, std::filesystem::path stall_log)
    : audio(std::move(audio_log)), gui(tick_interval_sec), breakdown(std::move(stall_log)), sampler_(std::move(sampler)) {}

void PerfMonitor::reset() {
    rf.reset();
    audio.start();
    breakdown.reset();
    gui.last.reset();
    cpu.clear();
    cpu_at_.reset();
    bad_since_.reset();
    alerted_ = false;
    loss.reset();
    quality_bad_since_.reset();
    quality_alerted_ = false;
}

std::optional<double> PerfMonitor::cpu_value(const std::string& name) const {
    for (const auto& [k, v] : cpu) if (k == name) return v;
    return std::nullopt;
}

Snapshot PerfMonitor::update(double now, const nlohmann::json& spectrum, bool running, const std::optional<std::map<std::string, std::uint32_t>>& roles,
                             const Timing& timing, const std::map<int, nlohmann::json>& channels) {
    gui.tick(now);
    if (spectrum.is_object() && !spectrum.empty()) rf.feed(spectrum);
    breakdown.feed(now, timing);
    if (running) loss.feed(now, channels);
    audio.poll(now);
    if (!cpu_at_ || now - *cpu_at_ >= CpuIntervalSec) {
        cpu_at_ = now;
        cpu = sampler_(roles);
    }
    Snapshot snapshot = make_snapshot(now, running);
    if (!timing.empty()) {
        const auto ratio = rf.ratio();
        std::string extra;
        if (ratio) extra = "RF処理 " + fmt("%.1f", *ratio * 100) + "%（取りこぼし累計 " + fmt("%.1f", rf.lost_sec) + "秒" + rf.overflow_text() + "）";
        // the result (loss) and the signs of the cause go into each minute's line too
        std::string health;
        const std::pair<const char*, const std::optional<Item>*> items[] = {{"受信品質", &snapshot.quality}, {"RF受信部", &snapshot.load}};
        for (const auto& [label, item] : items) if (*item) health += (health.empty() ? "" : " ") + std::string(label) + " " + (*item)->value;
        std::string joined = extra;
        if (!extra.empty() && !health.empty()) joined += " / ";
        joined += health;
        breakdown.summary(now, joined);
    }
    if (history.empty() || now - std::get<0>(history.back()) >= 1.0) {
        history.emplace_back(now, snapshot.rf_ratio, snapshot.cpu_total, cpu_value("backend"));
        while (!history.empty() && now - std::get<0>(history.front()) > HistorySec) history.pop_front();
    }
    return snapshot;
}

Snapshot PerfMonitor::make_snapshot(double now, bool running) {
    const auto ratio = running ? rf.ratio() : std::nullopt;
    Item rf_item;
    if (!running) rf_item = {Level::None, "停止中", "受信していません。", ""};
    else if (!ratio) rf_item = {Level::None, "測定中", "10秒ほどで表示します（スペクトルの状態が届かない接続方式では表示できません）。", ""};
    else {
        const Level level = *ratio >= RfWarn ? Level::Ok : *ratio >= RfBad ? Level::Warn : Level::Bad;
        rf_item = {level, fmt("%.1f", std::min(*ratio, 9.99) * 100) + "%",
                   "実時間に対する処理量（直近" + fmt("%.0f", RfWindowSec) + "秒）。100%未満のぶんは取りこぼし。受信開始からの取りこぼし 約" + fmt("%.1f", rf.lost_sec) + "秒" + rf.overflow_text(), ""};
    }
    const auto totals = audio.totals(now);
    auto total_of = [&](const char* name) { const auto it = totals.find(name); return it == totals.end() ? std::int64_t(0) : it->second; };
    const std::int64_t late = total_of("dry_late"), under = total_of("under"), trim = total_of("trim");
    Item audio_item;
    if (!running) audio_item = {Level::None, "停止中", "", ""};
    else {
        const Level level = late >= 3 ? Level::Bad : (late || under || trim) ? Level::Warn : Level::Ok;
        audio_item = {level, "音切れ " + std::to_string(late),
                      "直近1分: 処理遅れの音切れ " + std::to_string(late) + "・遅着 " + std::to_string(total_of("late_gaps")) + "・出力不足 " + std::to_string(under) +
                          "・キューあふれ " + std::to_string(trim) + "（電波由来の欠落 " + std::to_string(total_of("dry_rf")) + " は除く）", ""};
    }
    const auto total = cpu_value("total");
    Item cpu_item;
    std::vector<std::pair<std::string, double>> roles;
    for (const auto& [k, v] : cpu) if (k != "total") roles.emplace_back(k, v);
    if (!total) cpu_item = {Level::None, "—", "Windows でのみ測れます。", ""};
    else {
        std::vector<std::pair<std::string, double>> sorted = roles;
        std::stable_sort(sorted.begin(), sorted.end(), [](const auto& a, const auto& b) { return a.second > b.second; });
        std::string text;
        for (std::size_t i = 0; i < sorted.size(); ++i) text += (i ? "・" : "") + sorted[i].first + " " + fmt("%.0f", sorted[i].second) + "%";
        cpu_item = {*total < CpuWarn ? Level::Ok : *total < CpuBad ? Level::Warn : Level::Bad, fmt("%.0f", *total) + "%", "PC全体。プロセス別（1コア=100%）: " + text, ""};
    }
    const double lag = gui.worst();
    Item gui_item{lag < GuiWarnSec ? Level::Ok : lag < GuiBadSec ? Level::Warn : Level::Bad, fmt("%.2f", lag) + "秒", "画面の更新の遅れ（直近10秒の最大）", ""};
    const Item quality = quality_item(running);
    const Item load = load_item(running, totals);
    Snapshot snapshot;
    snapshot.rf = rf_item;
    snapshot.audio = audio_item;
    snapshot.cpu = cpu_item;
    snapshot.gui = gui_item;
    snapshot.rf_ratio = ratio;
    snapshot.cpu_total = total;
    snapshot.cpu_roles = roles;
    snapshot.quality = quality;
    snapshot.load = load;
    snapshot.diagnosis = diagnosis(running, rf_item, audio_item, quality, load);
    return snapshot;
}

Item PerfMonitor::quality_item(bool running) const {
    if (!running) return {Level::None, "停止中", "受信していません。", ""};
    const auto [received, lost] = loss.totals();
    const std::int64_t expected = received + lost;
    if (expected < QualityMinBursts)
        return {Level::None, "通話なし", "直近" + fmt("%.0f", QualityWindowSec / 60) + "分に通話が少なく、判定できません（" + std::to_string(expected) + " バースト、" + std::to_string(QualityMinBursts) + " 以上で判定）。", ""};
    const double share = static_cast<double>(lost) / static_cast<double>(expected);
    const Level level = share < QualityWarn ? Level::Ok : share < QualityBad ? Level::Warn : Level::Bad;
    const char* word = level == Level::Ok ? "良好" : level == Level::Warn ? "低下" : "不良";
    return {level, "欠落 " + fmt("%.0f", share * 100) + "%",
            "直近" + fmt("%.0f", QualityWindowSec / 60) + "分の全通話: 受信 " + std::to_string(received) + "・欠落 " + std::to_string(lost) +
                " バースト（80 ms）。結果の指標です。電波が弱くても PC が重くても増えます。原因は下の判定を見てください。", word};
}

Item PerfMonitor::load_item(bool running, const std::map<std::string, std::int64_t>& totals) const {
    if (!running) return {Level::None, "停止中", "", ""};
    const auto backend = cpu_value("backend");
    const auto late_it = totals.find("late_gaps");
    const std::int64_t late = late_it == totals.end() ? 0 : late_it->second;
    const std::int64_t overflows = rf.recent_overflows();
    Level level = Level::Ok;
    std::vector<std::string> reasons;
    auto raise_to = [&](Level next, const std::string& text) { if (next > level) level = next; reasons.push_back(text); };
    if (backend && *backend >= BackendWarn) raise_to(*backend < BackendBad ? Level::Warn : Level::Bad, "RF受信部が1コアの " + fmt("%.0f", *backend) + "% を使っている");
    if (late >= LateWarn) raise_to(late < LateBad ? Level::Warn : Level::Bad, "音声の遅着が直近1分に " + std::to_string(late) + " 件");
    if (overflows) raise_to(Level::Warn, "SDRのあふれが直近" + fmt("%.0f", OverflowWindowSec) + "秒に " + std::to_string(overflows) + " 回");
    const std::string value = !backend ? "RF受信部 —" : "RF受信部 " + fmt("%.0f", *backend) + "%";
    std::string detail;
    if (!reasons.empty()) {
        for (std::size_t i = 0; i < reasons.size(); ++i) detail += (i ? "、" : "") + reasons[i];
        detail += "。";
    } else detail = "受信の主処理に余裕があります。";
    detail += "（目安: 主処理 " + fmt("%.0f", BackendWarn) + "% で注意・" + fmt("%.0f", BackendBad) + "% で警告。PC 全体の CPU が低くても、この主処理は1コアで動くため先に詰まります）";
    const char* word = level == Level::Ok ? "余裕あり" : level == Level::Warn ? "余裕少" : level == Level::Bad ? "余裕なし" : "";
    return {level, value, detail, word};
}

std::string PerfMonitor::diagnosis(bool running, const Item& rf_item, const Item& audio_item, const Item& quality, const Item& load) {
    if (!running) return "";
    std::vector<std::string> signs;
    const std::pair<const char*, const Item*> candidates[] = {{"RF処理", &rf_item}, {"音声", &audio_item}, {"RF受信部の余裕", &load}};
    for (const auto& [name, item] : candidates) if (item->level == Level::Warn || item->level == Level::Bad) signs.push_back(name);
    std::string joined;
    for (std::size_t i = 0; i < signs.size(); ++i) joined += (i ? "・" : "") + signs[i];
    if (quality.level == Level::Warn || quality.level == Level::Bad) {
        if (!signs.empty())
            return "受信品質が下がっています。PC 側の負荷の兆候があります（" + joined + "）。AI 学習など他の重い処理を止めるか、優先度を下げて、変わるか比べてください。";
        return "受信品質が下がっていますが、PC 側の負荷の兆候は見つかりません。電波側（アンテナ・ゲイン・混信・電波状況）の可能性が高いです（測っていない要因もあります）。";
    }
    if (!signs.empty()) return "受信品質は保たれていますが、PC の余裕が少なくなっています（" + joined + "）。";
    if (quality.level == Level::Ok) return "問題の兆候は見つかりません。";
    return "";
}

std::pair<std::string, std::string> PerfMonitor::cause(const Snapshot& snapshot) {
    if (!snapshot.quality) return {"none", "—"};
    bool signs = false;
    for (const Item* item : {&snapshot.rf, &snapshot.audio}) signs = signs || item->level == Level::Warn || item->level == Level::Bad;
    if (snapshot.load) signs = signs || snapshot.load->level == Level::Warn || snapshot.load->level == Level::Bad;
    if (snapshot.quality->level == Level::Warn || snapshot.quality->level == Level::Bad) return signs ? std::make_pair("pc", "PC負荷") : std::make_pair("radio", "電波");
    if (signs) return {"pc_margin", "PC余裕少"};
    return snapshot.quality->level == Level::Ok ? std::make_pair("ok", "異常なし") : std::make_pair("none", "—");
}

std::string PerfMonitor::quality_alert(double now, const Snapshot& snapshot) {
    const Level level = snapshot.quality ? snapshot.quality->level : Level::None;
    if (level == Level::Bad) {
        if (!quality_bad_since_) quality_bad_since_ = now;
        if (!quality_alerted_ && now - *quality_bad_since_ >= QualityBadHoldSec) { quality_alerted_ = true; return "low"; }
    } else if (level == Level::Ok || level == Level::Warn) {
        quality_bad_since_.reset();
        if (quality_alerted_) { quality_alerted_ = false; return "recovered"; }
    }
    return "";
}

std::string PerfMonitor::alert(double now, const Snapshot& snapshot) {
    if (snapshot.rf.level == Level::Bad) {
        if (!bad_since_) bad_since_ = now;
        if (!alerted_ && now - *bad_since_ >= BadHoldSec) { alerted_ = true; return "bad"; }
    } else if (snapshot.rf.level == Level::Ok || snapshot.rf.level == Level::Warn) {
        bad_since_.reset();
        if (alerted_) { alerted_ = false; return "recovered"; }
    }
    return "";
}

}  // namespace perf
}  // namespace t98
