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
#include "data_cleanup.hpp"

#include <windows.h>
#include <shellapi.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <ctime>
#include <filesystem>
#include <set>

#include "preferences.hpp"
#include "u8fs.hpp"

extern "C" {
#include "data_inventory.h"
}

namespace t98 {
namespace cleanup {
namespace fs = std::filesystem;
using nlohmann::json;

const std::vector<std::string> kKinds = {"recordings", "wav", "dqpsk", "monitor", "iq"};
const std::vector<std::string> kCapKinds = {"recordings", "dqpsk", "monitor", "iq"};

namespace {
constexpr double kRecentSeconds = 300;
constexpr int kBatch = 200;

std::string abspath(const std::string& value) {
    fs::path p = P(value);
    if (!p.is_absolute()) p = fs::absolute(p);
    std::string s = U(p.lexically_normal().make_preferred());
    while (s.size() > 3 && (s.back() == '\\' || s.back() == '/')) s.pop_back();
    return s;
}

double mtime_of(const fs::path& p) {
    std::error_code ec;
    const auto t = fs::last_write_time(p, ec);
    if (ec) return 0;
    return static_cast<double>(t.time_since_epoch().count()) / 1e7 - 11644473600.0;   // FILETIME ticks since 1601
}

bool in_set(const std::vector<std::string>& v, const std::string& x) { return std::find(v.begin(), v.end(), x) != v.end(); }

std::string today_text() {
    std::time_t now = std::time(nullptr);
    std::tm local{};
    localtime_s(&local, &now);
    char b[16];
    std::strftime(b, sizeof b, "%Y-%m-%d", &local);
    return b;
}

std::string day_before(const std::string& today, int days) {
    std::tm t{};
    std::sscanf(today.c_str(), "%d-%d-%d", &t.tm_year, &t.tm_mon, &t.tm_mday);
    t.tm_year -= 1900;
    t.tm_mon -= 1;
    t.tm_isdst = -1;
    std::time_t stamp = std::mktime(&t) - static_cast<std::time_t>(days) * 86400 + 12 * 3600;
    std::tm out{};
    localtime_s(&out, &stamp);
    char b[16];
    std::strftime(b, sizeof b, "%Y-%m-%d", &out);
    return b;
}

std::optional<double> py_float(const json& v) {
    if (v.is_boolean()) return v.get<bool>() ? 1.0 : 0.0;
    if (v.is_number()) return v.get<double>();
    if (v.is_string()) {
        std::string t = v.get<std::string>();
        const auto b = t.find_first_not_of(" \t\r\n\v\f");
        if (b == std::string::npos) return std::nullopt;
        t = t.substr(b, t.find_last_not_of(" \t\r\n\v\f") - b + 1);
        t.erase(std::remove(t.begin(), t.end(), '_'), t.end());
        char* end = nullptr;
        const double d = std::strtod(t.c_str(), &end);
        if (end == t.c_str() || *end) return std::nullopt;
        return d;
    }
    return std::nullopt;
}

bool bool_of(const json& v, bool fallback) {
    if (v.is_null()) return fallback;
    if (v.is_boolean()) return v.get<bool>();
    std::string t = python_str(v);
    for (auto& c : t) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return t == "true" || t == "1";
}
}  // namespace

std::string kind_label(const std::string& kind) {
    if (kind == "recordings") return "録音（raw・edu・WAV）";
    if (kind == "wav") return "WAVのみ";
    if (kind == "dqpsk") return "DQPSKデータ";
    if (kind == "monitor") return "利用監視ログ";
    return "IQ・測定記録";
}

std::string kind_short(const std::string& kind) {
    if (kind == "recordings") return "録音";
    if (kind == "wav") return "WAV";
    if (kind == "dqpsk") return "DQPSK";
    if (kind == "monitor") return "利用監視ログ";
    return "IQ・測定";
}

std::string format_bytes(long long n) {
    char b[64];
    if (n >= (1LL << 30)) { std::snprintf(b, sizeof b, "%.1f GB", static_cast<double>(n) / static_cast<double>(1LL << 30)); return b; }
    if (n >= (1LL << 20)) { std::snprintf(b, sizeof b, "%.1f MB", static_cast<double>(n) / static_cast<double>(1LL << 20)); return b; }
    if (n >= (1LL << 10)) { std::snprintf(b, sizeof b, "%.1f KB", static_cast<double>(n) / static_cast<double>(1LL << 10)); return b; }
    return std::to_string(n) + " B";
}

Layout::Layout(const std::string& data, const std::string& dqpsk_dir) {
    data_dir = abspath(data);
    raw = data_dir + "\\raw";
    edu = data_dir + "\\edu";
    rec = data_dir + "\\rec";
    monitor = data_dir + "\\monitor";
    iq_capture = data_dir + "\\iq_capture";
    gain_compare = data_dir + "\\gain_compare";
    dqpsk = dqpsk_dir.empty() ? data_dir + "\\dqpsk" : abspath(dqpsk_dir);
}

std::vector<FileInfo> Entry::files() const {
    std::vector<FileInfo> out;
    if (!folder) return out;
    std::error_code ec;
    for (fs::recursive_directory_iterator it(P(path), fs::directory_options::skip_permission_denied, ec), end; !ec && it != end; it.increment(ec)) {
        std::error_code e2;
        if (it->is_directory(e2) && !it->is_symlink(e2)) continue;
        const auto size = it->file_size(e2);
        if (e2) continue;
        out.push_back({U(it->path()), static_cast<long long>(size), mtime_of(it->path())});
    }
    return out;
}

Inventory::Inventory(const Layout& l) : layout(l) {
    int count = 0;
    DiRecord* records = di_scan(l.raw.c_str(), l.edu.c_str(), l.rec.c_str(), l.dqpsk.c_str(), l.monitor.c_str(), l.iq_capture.c_str(), l.gain_compare.c_str(), &count);
    if (!records) return;
    static const char* kinds[] = {"audio", "audio", "wav", "dqpsk", "monitor", "iq"};
    for (int i = 0; i < count; ++i) {
        const DiRecord& r = records[i];
        if (r.root == DI_RAW) audio_counts_[r.day] += r.count;
        Entry e;
        e.path = r.path;
        e.bytes = r.bytes;
        e.count = r.count;
        e.newest = r.newest;
        e.folder = r.is_folder != 0;
        entries_[{kinds[r.root], r.day}].push_back(e);
    }
    di_free(records);
}

std::vector<std::string> Inventory::days() const {
    std::set<std::string> days;
    for (const auto& [key, v] : entries_) days.insert(key.second);
    return {days.rbegin(), days.rend()};
}

std::vector<Entry> Inventory::targets(const std::string& kind, const std::string& day) const {
    auto get = [&](const char* k) { const auto it = entries_.find({k, day}); return it == entries_.end() ? std::vector<Entry>() : it->second; };
    if (kind == "recordings") { auto a = get("audio"); const auto w = get("wav"); a.insert(a.end(), w.begin(), w.end()); return a; }
    return get(kind.c_str());
}

Usage Inventory::usage(const std::string& kind, const std::string& day) const {
    const auto entries = targets(kind, day);
    long long size = 0, count = 0;
    for (const auto& e : entries) { size += e.bytes; count += e.count; }
    if (kind == "recordings") { const auto it = audio_counts_.find(day); return {it == audio_counts_.end() ? 0 : it->second, size}; }
    if (kind == "wav" || kind == "iq") return {count, size};
    return {static_cast<long long>(entries.size()), size};
}

bool Policy::active() const {
    if (cap_bytes > 0) return true;
    for (const auto& kind : kKinds) { const auto it = keep_days.find(kind); if (it != keep_days.end() && it->second > 0) return true; }
    return false;
}

std::pair<bool, Policy> policy_from(const std::function<json(const std::string&, const json&)>& get) {
    Policy policy;
    for (const auto& kind : kKinds) {
        const auto d = py_float(get("cleanup/keep_days/" + kind, 0));
        policy.keep_days[kind] = d && std::isfinite(*d) ? static_cast<long long>(std::trunc(*d)) : 0;
    }
    const auto cap = py_float(get("cleanup/cap_gb", 0.0));
    policy.cap_bytes = cap && std::isfinite(*cap) ? static_cast<long long>(std::trunc(*cap * static_cast<double>(1LL << 30))) : 0;
    policy.cap_kinds.clear();
    for (const auto& kind : kCapKinds) if (bool_of(get("cleanup/cap/" + kind, kind != "monitor"), kind != "monitor")) policy.cap_kinds.push_back(kind);
    return {bool_of(get("cleanup/auto", false), false), policy};
}

Selection plan_auto(const Inventory& inventory, const Policy& policy, const std::string& today_in) {
    const std::string today = today_in.empty() ? today_text() : today_in;
    const auto days = inventory.days();
    Selection plan;
    for (const auto& kind : kKinds) {
        const auto it = policy.keep_days.find(kind);
        const long long keep = it == policy.keep_days.end() ? 0 : it->second;
        if (keep <= 0) continue;
        const std::string oldest_kept = day_before(today, static_cast<int>(keep - 1));
        for (const auto& day : days)
            if (day < oldest_kept && day < today && !inventory.targets(kind, day).empty()) plan.emplace_back(kind, day);
    }
    if (policy.cap_bytes > 0) {
        std::vector<std::string> cap_kinds;
        for (const auto& kind : kKinds) if (in_set(policy.cap_kinds, kind)) cap_kinds.push_back(kind);
        std::set<std::pair<std::string, std::string>> planned(plan.begin(), plan.end());
        auto remaining = [&](const std::string& kind, const std::string& day) -> long long {
            if (planned.count({kind, day}) || (kind == "wav" && planned.count({"recordings", day}))) return 0;
            long long size = inventory.usage(kind, day).bytes;
            if (kind == "recordings" && planned.count({"wav", day})) size -= inventory.usage("wav", day).bytes;
            return size;
        };
        std::vector<std::string> counted;
        for (const auto& k : cap_kinds) if (!(k == "wav" && in_set(cap_kinds, "recordings"))) counted.push_back(k);
        long long total = 0;
        for (const auto& kind : counted) for (const auto& day : days) total += remaining(kind, day);
        std::vector<std::string> ascending(days.rbegin(), days.rend());
        for (const auto& day : ascending) {
            if (total <= policy.cap_bytes || day >= today) break;
            for (const auto& kind : counted) {
                if (planned.count({kind, day}) || inventory.targets(kind, day).empty()) continue;
                total -= remaining(kind, day);
                plan.emplace_back(kind, day);
                planned.insert({kind, day});
            }
        }
    }
    return plan;
}

Recycler shell_recycler() {
    return [](const std::vector<std::string>& paths) -> int {
        std::wstring from;
        for (const auto& p : paths) { from += fs::absolute(P(p)).wstring(); from.push_back(L'\0'); }
        from.push_back(L'\0');
        SHFILEOPSTRUCTW op{};
        op.wFunc = FO_DELETE;
        op.pFrom = from.c_str();
        op.fFlags = FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI | FOF_WANTNUKEWARNING;
        return SHFileOperationW(&op);
    };
}

Result clean(const Layout& layout, const Selection& selection, const Recycler& recycle, double now_in) {
    const Inventory inventory(layout);
    const double now = now_in > 0 ? now_in : static_cast<double>(std::time(nullptr));
    const double cutoff = now - kRecentSeconds;
    std::map<std::string, std::set<std::string>> kinds_by_day;
    for (const auto& [kind, day] : selection) kinds_by_day[day].insert(kind);
    struct Target { std::string path; long long bytes; long long count; };
    std::vector<Target> targets;
    long long skipped = 0;
    std::set<std::string> seen;
    for (auto& [day, kinds] : kinds_by_day) {
        if (kinds.count("recordings")) kinds.erase("wav");
        for (const auto& kind : kinds) {
            for (const auto& entry : inventory.targets(kind, day)) {
                if (!seen.insert(entry.path).second) continue;
                if (entry.newest < cutoff) {
                    const auto files = entry.files();
                    targets.push_back({entry.path, entry.bytes, files.empty() ? 1 : static_cast<long long>(files.size())});
                } else {
                    const auto files = entry.files();
                    if (!files.empty() && kind != "dqpsk") {
                        for (const auto& f : files) { if (f.mtime < cutoff) targets.push_back({f.path, f.size, 1}); else ++skipped; }
                    } else {
                        ++skipped;
                    }
                }
            }
        }
    }
    Result result;
    std::vector<std::string> pending;
    std::error_code ec;
    for (const auto& t : targets) {
        if (!fs::exists(fs::symlink_status(P(t.path), ec))) result.moved.push_back(t.path); else pending.push_back(t.path);
    }
    for (std::size_t start = 0; start < pending.size(); start += kBatch) {
        const std::vector<std::string> chunk(pending.begin() + start, pending.begin() + std::min(pending.size(), start + kBatch));
        const int code = recycle(chunk);
        for (const auto& path : chunk) {
            if (fs::exists(fs::symlink_status(P(path), ec))) result.errors.emplace_back(path, "移動できませんでした（使用中の可能性・コード " + std::to_string(code) + "）");
            else result.moved.push_back(path);
        }
    }
    std::set<std::string> days;
    for (const auto& [kind, day] : selection) days.insert(day);
    for (const auto& root : {layout.raw, layout.edu, layout.rec}) for (const auto& day : days) fs::remove(P(root) / day, ec);   // only an empty folder goes
    const std::set<std::string> done(result.moved.begin(), result.moved.end());
    for (const auto& t : targets) if (done.count(t.path)) { result.files += t.count; result.bytes += t.bytes; }
    result.skipped = skipped;
    return result;
}

std::string summary_text(const Result& r) {
    std::string files = std::to_string(r.files), grouped;
    for (std::size_t i = 0; i < files.size(); ++i) { if (i && (files.size() - i) % 3 == 0) grouped += ','; grouped += files[i]; }
    std::string text = grouped + " ファイル（" + format_bytes(r.bytes) + "）をごみ箱へ移しました";
    if (r.skipped) text += "／書き込み中の " + std::to_string(r.skipped) + " 件は残しました";
    if (!r.errors.empty()) text += "／" + std::to_string(r.errors.size()) + " 件は移せませんでした";
    return text;
}

std::string failure_detail(const Result& r) {
    std::string detail;
    for (std::size_t i = 0; i < r.errors.size() && i < 10; ++i) {
        if (i) detail += "\n";
        detail += r.errors[i].first.empty() ? r.errors[i].second : r.errors[i].first + ": " + r.errors[i].second;
    }
    if (r.errors.size() > 10) detail += "\n…ほか " + std::to_string(r.errors.size() - 10) + " 件";
    return detail;
}

std::string plan_preview(const Inventory& inventory, const Policy& policy, const Selection& plan) {
    if (!policy.active()) return "保存日数・容量の上限が未設定です";
    if (plan.empty()) return "今の設定で削除されるものはありません";
    const std::set<std::pair<std::string, std::string>> unique(plan.begin(), plan.end());
    long long size = 0;
    std::set<std::string> days;
    for (const auto& [kind, day] : plan) days.insert(day);
    for (const auto& [kind, day] : unique) {
        if (kind == "wav" && unique.count({"recordings", day})) continue;
        size += inventory.usage(kind, day).bytes;
    }
    return "今の設定で削除される分: " + std::to_string(days.size()) + " 日分 " + format_bytes(size);
}

std::vector<std::string> plan_lines(const Inventory& inventory, const Selection& selection) {
    std::vector<std::string> lines;
    for (const auto& kind : kKinds) {
        std::vector<std::string> days;
        for (const auto& [k, d] : selection) if (k == kind) days.push_back(d);
        if (days.empty()) continue;
        std::sort(days.begin(), days.end());
        long long size = 0;
        for (const auto& d : days) size += inventory.usage(kind, d).bytes;
        const std::string span = days.size() == 1 ? days.front() : days.front() + " ～ " + days.back() + "（" + std::to_string(days.size()) + "日）";
        lines.push_back("・" + kind_label(kind) + ": " + span + "  " + format_bytes(size));
    }
    return lines;
}

std::string total_text(const Inventory& inventory) {
    const auto days = inventory.days();
    std::map<std::string, long long> sizes;
    long long all = 0;
    for (const auto& kind : kCapKinds) { long long s = 0; for (const auto& d : days) s += inventory.usage(kind, d).bytes; sizes[kind] = s; all += s; }
    return "合計 " + format_bytes(all) + "（録音 " + format_bytes(sizes["recordings"]) + "・DQPSK " + format_bytes(sizes["dqpsk"]) + "・利用監視ログ " +
           format_bytes(sizes["monitor"]) + "・IQ・測定 " + format_bytes(sizes["iq"]) + "）";
}

}  // namespace cleanup
}  // namespace t98
