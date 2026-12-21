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
#include "iq_capture.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <ctime>
#include <filesystem>

#include "u8fs.hpp"

extern "C" {
#include "watch_logic.h"
}

namespace t98 {
namespace {

using json = nlohmann::ordered_json;

const char* const kLabel = "受信信号の記録（解析用）";
const char* const kTip = "受信を続けたまま、SDRから受けた信号（全ch分）をそのままファイルに記録します。\n"
                         "弱い局の復調の改善を、同じ信号で何度も試すために使います（約6.4 MB/秒・800 kS/sのとき）。\n"
                         "交信の多い時間帯、特に弱い局が話しているときに記録してください。";
const char* const kIdleText = "受信中（ローカル受信）に記録できます";
const char* const kStartingText = "記録を始めています…";
const char* const kNotReady = "ローカル受信で受信を開始してから記録してください。";
const char* const kSendFailed = "受信部に指示を送れませんでした（受信の開始直後は数秒待ってください）。";
const int kSecondsLow = 10, kSecondsHigh = 600, kDefaultSeconds = 60, kKeepLow = 1, kKeepHigh = 200, kDefaultKeep = 20;
const double kTriggerCooldownSec = 60.0;

// int(text) as Python reads it (a sign, digits, single underscores between digits; white space around)
std::optional<long long> parse_int(const std::string& original) {
    const auto b = original.find_first_not_of(" \t\r\n\v\f");
    if (b == std::string::npos) return std::nullopt;
    std::string s = original.substr(b, original.find_last_not_of(" \t\r\n\v\f") - b + 1);
    std::size_t i = 0;
    bool negative = false;
    if (s[i] == '+' || s[i] == '-') { negative = s[i] == '-'; ++i; }
    if (i >= s.size()) return std::nullopt;
    long long n = 0;
    bool digit_before = false;
    for (; i < s.size(); ++i) {
        if (s[i] == '_' && digit_before && i + 1 < s.size() && std::isdigit(static_cast<unsigned char>(s[i + 1]))) { digit_before = false; continue; }
        if (!std::isdigit(static_cast<unsigned char>(s[i]))) return std::nullopt;
        digit_before = true;
        if (n > 900000000000000000LL) return std::nullopt;
        n = n * 10 + (s[i] - '0');
    }
    return negative ? -n : n;
}

std::string fmt(const char* format, double value) {
    char buffer[96];
    std::snprintf(buffer, sizeof buffer, format, value);
    return buffer;
}

// f"{value:,.0f}"
std::string grouped(double value) {
    std::string digits = fmt("%.0f", std::fabs(value));
    std::string out;
    for (std::size_t i = 0; i < digits.size(); ++i) {
        out += digits[i];
        const std::size_t left = digits.size() - i - 1;
        if (left && left % 3 == 0) out += ',';
    }
    return (value < 0 && out != "0" ? "-" : "") + out;
}

std::string two_digits(int n) { char b[16]; std::snprintf(b, sizeof b, "%02d", n); return b; }

struct Targets { std::vector<int> slots; std::vector<std::int64_t> hertz; };

Targets parse_targets(const std::string& text) {
    int slots[256], slot_count = 0, hz_count = 0;
    std::int64_t hz[256];
    wl_parse_targets(text.c_str(), slots, 256, &slot_count, hz, 256, &hz_count);
    return {std::vector<int>(slots, slots + slot_count), std::vector<std::int64_t>(hz, hz + hz_count)};
}

std::string format_targets(const std::string& text) {
    char out[4096];
    wl_format_targets(text.c_str(), out, sizeof out);
    return out;
}

std::vector<std::int64_t> wl_user_codes(const std::string& text) {
    std::int64_t codes[512];
    const int n = wl_parse_user_codes(text.c_str(), codes, 512);
    return std::vector<std::int64_t>(codes, codes + n);
}

std::string join_codes(const std::vector<std::int64_t>& codes) {
    std::string out;
    for (std::size_t i = 0; i < codes.size(); ++i) out += (i ? "," : "") + std::to_string(codes[i]);
    return out;
}

// ' '.join([f'CH{n}' ...] + [str(hz) ...]) formatted as the canonical list
std::string targets_text(const std::vector<int>& slots, const std::vector<std::int64_t>& hertz) {
    std::string joined;
    for (int slot : slots) joined += (joined.empty() ? "" : " ") + std::string("CH") + std::to_string(slot);
    for (auto hz : hertz) joined += (joined.empty() ? "" : " ") + std::to_string(hz);
    return format_targets(joined);
}

std::string pref_text(const Preferences& p, const char* key, const json& fallback) { return python_str(p.get(key, fallback)); }

bool is_slot(const IqEnv& env, long long slot) {
    return std::any_of(env.slot_frequency.begin(), env.slot_frequency.end(), [&](const auto& pair) { return pair.first == slot; });
}

std::string stem_name(const std::string& path) {
    const auto at = path.find_last_of("\\/");
    return at == std::string::npos ? path : path.substr(at + 1);
}

std::string selection_tag(std::vector<std::int64_t> hz) {
    std::sort(hz.begin(), hz.end());
    hz.erase(std::unique(hz.begin(), hz.end()), hz.end());
    if (hz.size() <= 3) {
        std::string tag = "sel_";
        for (std::size_t i = 0; i < hz.size(); ++i) tag += (i ? "_" : "") + fmt("%.4f", static_cast<double>(hz[i]) / 1e6) + "MHz";
        return tag;
    }
    return "sel_" + std::to_string(hz.size()) + "ch_" + fmt("%.4f", static_cast<double>(hz.front()) / 1e6) + "-" + fmt("%.4f", static_cast<double>(hz.back()) / 1e6) + "MHz";
}

}  // namespace

IqCapture::IqCapture() : notifier_(wl_notifier_new()) {}
IqCapture::~IqCapture() { wl_notifier_free(notifier_); }

int IqCapture::seconds(const IqEnv& env) const {
    int value = kDefaultSeconds;
    if (const auto parsed = parse_int(pref_text(*env.preferences, "capture_seconds", kDefaultSeconds))) value = static_cast<int>(std::max<long long>(-1000000, std::min<long long>(1000000, *parsed)));
    return std::min(kSecondsHigh, std::max(kSecondsLow, value));
}

IqCapture::Settings IqCapture::trigger_settings(const IqEnv& env) const {
    const Preferences& p = *env.preferences;
    int keep = kDefaultKeep;
    if (const auto parsed = parse_int(pref_text(p, "capture_trigger_keep", kDefaultKeep))) keep = static_cast<int>(std::max<long long>(-1000000, std::min<long long>(1000000, *parsed)));
    std::string on = pref_text(p, "capture_trigger", "false");
    for (auto& c : on) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    Settings s;
    s.on = on == "true" || on == "1";
    s.user_codes = wl_user_codes(pref_text(p, "capture_trigger_uc", ""));
    // parse_frequencies: the listed frequencies plus the frequency of each listed channel the raster has
    const Targets targets = parse_targets(pref_text(p, "capture_trigger_freq", ""));
    std::set<std::int64_t> found(targets.hertz.begin(), targets.hertz.end());
    for (int slot : targets.slots)
        for (const auto& [s2, hz] : env.slot_frequency) if (s2 == slot && hz) found.insert(hz);
    s.frequencies.assign(found.begin(), found.end());
    s.keep = std::min(kKeepHigh, std::max(kKeepLow, keep));
    return s;
}

bool IqCapture::note_candidates(const std::map<int, ChannelView>& channels) {
    std::set<int> open;
    const std::set<int> before_open = open_slots_;
    std::vector<std::int64_t> before_keys;
    for (const auto& [code, slot] : seen_user_codes_) before_keys.push_back(code);
    for (const auto& [slot, view] : channels) {
        if (!(view.rx_status.is_string() && view.rx_status == "OPEN")) continue;
        open.insert(slot);
        if (view.sacch.is_object()) {
            const auto code = view.sacch.find("UserCode");
            if (code != view.sacch.end() && code->is_number_integer()) {
                const std::int64_t value = code->get<std::int64_t>();
                seen_user_codes_.erase(std::remove_if(seen_user_codes_.begin(), seen_user_codes_.end(), [&](const auto& p) { return p.first == value; }), seen_user_codes_.end());
                seen_user_codes_.emplace_back(value, slot);
            }
        }
    }
    while (seen_user_codes_.size() > 60) seen_user_codes_.erase(seen_user_codes_.begin());
    open_slots_ = open;
    std::vector<std::int64_t> after_keys;
    for (const auto& [code, slot] : seen_user_codes_) after_keys.push_back(code);
    return before_open != open_slots_ || before_keys != after_keys;
}

std::string IqCapture::new_path(const std::string& data_dir, const std::string& tag) {
    std::time_t now = std::time(nullptr);
    std::tm local{};
    localtime_s(&local, &now);
    char stamp[32];
    std::strftime(stamp, sizeof stamp, "%Y%m%d_%H%M%S", &local);
    return U((P(data_dir) / "iq_capture" / (std::string(stamp) + (tag.empty() ? "" : "_" + tag) + ".cf32")).make_preferred());
}

int IqCapture::prune(const std::string& folder, int keep) {
    std::vector<std::filesystem::path> files;
    std::error_code ec;
    for (std::filesystem::directory_iterator it(P(folder), ec), end; !ec && it != end; it.increment(ec)) {
        const std::string name = it->path().filename().string();
        const auto at = name.find("_trig_");
        if (name.size() >= 5 && name.compare(name.size() - 5, 5, ".cf32") == 0 && at != std::string::npos && at + 6 + 5 <= name.size()) files.push_back(it->path());
    }
    std::sort(files.begin(), files.end(), [](const auto& a, const auto& b) { return a.string() < b.string(); });
    int removed = 0;
    const std::size_t drop = files.size() > static_cast<std::size_t>(std::max(0, keep)) ? files.size() - static_cast<std::size_t>(std::max(0, keep)) : 0;
    for (std::size_t i = 0; i < drop; ++i) {
        for (const auto& target : {files[i], std::filesystem::path(files[i].string() + ".json")}) {
            std::error_code remove_ec;
            std::filesystem::remove(target, remove_ec);   // a missing file is fine; another error leaves it for the next time
        }
        ++removed;
    }
    return removed;
}

bool IqCapture::check_trigger(const std::map<int, ChannelView>& channels, double now, const IqEnv& env) {
    trigger_dirty = note_candidates(channels) || trigger_dirty;   // the screen lists these: republish once the poll's other updates are in
    const Settings s = trigger_settings(env);
    if (!s.on || !env.iq_trigger) { wl_notifier_clear_calls(notifier_); return false; }
    if (s.user_codes.empty() && s.frequencies.empty()) { wl_notifier_clear_calls(notifier_); return false; }
    const std::vector<WlView> views = notifier_views(channels, env.slot_frequency);
    WlNotice out[64];
    const std::vector<std::int64_t> frequencies = s.frequencies, codes = s.user_codes;
    const int written = wl_notifier_update(notifier_, views.data(), static_cast<int>(views.size()), frequencies.data(), static_cast<int>(frequencies.size()), codes.data(),
                                           static_cast<int>(codes.size()), nullptr, 0, now, kTriggerCooldownSec, out, 64);
    if (written <= 0) return false;
    const WlNotice& notice = out[0];
    if (active || !env.session_ready) return false;
    std::int64_t frequency = 0;
    for (const auto& [slot, hz] : env.slot_frequency) if (slot == notice.channel_id) frequency = hz;
    char tag[128];
    wl_file_tag(notice.has_uc, notice.user_code, frequency, tag, sizeof tag);
    const std::string path = new_path(env.data_dir, tag);
    if (!env.capture_iq || !env.capture_iq(path, static_cast<double>(seconds(env)))) return false;
    active = true;
    text = kStartingText;
    trigger_last = stem_name(path);
    prune(U(P(path).parent_path()), s.keep);
    return true;
}

bool IqCapture::tick(const nlohmann::json& state, std::string& message) {
    if (!state.is_object() || state.empty()) return false;
    const auto kind = state.find("state");
    const std::string path = state.contains("path") && state["path"].is_string() ? state["path"].get<std::string>() : std::string();
    const double elapsed = state.contains("seconds") && state["seconds"].is_number() ? state["seconds"].get<double>() : 0.0;
    std::string shown;
    bool recording;
    if (kind != state.end() && kind->is_string() && *kind == "recording") {
        shown = "記録中… " + stem_name(path) + "（" + fmt("%.0f", elapsed) + " 秒）";
        recording = true;
    } else if (kind != state.end() && kind->is_string() && *kind == "done") {
        const double bytes = state.contains("bytes") && state["bytes"].is_number() ? state["bytes"].get<double>() : 0.0;
        shown = "記録しました: " + stem_name(path) + "（" + fmt("%.0f", elapsed) + " 秒・" + grouped(bytes / 1e6) + " MB）";
        recording = false;
    } else return false;
    if (recording && (shown != text || !active)) { active = true; text = shown; return true; }
    if (!recording && active) {
        active = false;
        text = shown;
        message = "受信信号を記録しました: " + (state.contains("path") ? (state["path"].is_string() ? state["path"].get<std::string>() : state["path"].dump()) : std::string("None"));
        return true;
    }
    return false;
}

json IqCapture::status(const IqEnv& env) const {
    const int length = seconds(env);
    const bool local = env.running && env.session_ready;
    std::string shown = text;
    if (shown.empty()) {
        if (local && env.rate && *env.rate != 0.0) shown = "約 " + grouped(*env.rate * 8 * length / 1e6) + " MB（" + fmt("%.0f", *env.rate / 1e3) + " kS/s）";
        else shown = kIdleText;
    }
    const Settings s = trigger_settings(env);
    const std::string freq_text = pref_text(*env.preferences, "capture_trigger_freq", "");
    auto label_of = [&](int slot) { const auto it = env.labels.find(slot); return it == env.labels.end() ? "CH" + two_digits(slot) : it->second; };
    const Targets targets = parse_targets(freq_text);
    std::vector<int> chosen;
    for (int slot : targets.slots) if (is_slot(env, slot)) chosen.push_back(slot);
    std::vector<std::pair<int, std::int64_t>> sorted = env.slot_frequency;
    std::sort(sorted.begin(), sorted.end());
    json channels = json::array();
    for (const auto& [slot, hz] : sorted)
        channels.push_back({{"slot", slot}, {"mhz", static_cast<double>(hz) / 1e6}, {"active", open_slots_.count(slot) > 0}, {"label", label_of(slot)}});
    json seen = json::array();
    for (auto it = seen_user_codes_.rbegin(); it != seen_user_codes_.rend(); ++it) seen.push_back({{"code", it->first}, {"slot", it->second}});
    std::string extra;
    for (std::size_t i = 0; i < targets.hertz.size(); ++i) {
        std::string value = fmt("%.6f", static_cast<double>(targets.hertz[i]) / 1e6);
        while (!value.empty() && value.back() == '0') value.pop_back();
        if (!value.empty() && value.back() == '.') value.pop_back();
        extra += (i ? ", " : "") + value;
    }
    // summary_text / warning_text
    std::vector<const char*> labels;
    std::vector<std::string> label_storage;
    for (int slot : chosen) label_storage.push_back(label_of(slot));
    for (const auto& l : label_storage) labels.push_back(l.c_str());
    char summary[1024], warning[256];
    wl_summary_text(s.user_codes.data(), static_cast<int>(s.user_codes.size()), chosen.data(), labels.data(), static_cast<int>(chosen.size()), targets.hertz.data(),
                    static_cast<int>(targets.hertz.size()), summary, sizeof summary);
    wl_warning_text(s.on, static_cast<int>(s.user_codes.size()), static_cast<int>(chosen.size()), static_cast<int>(targets.hertz.size()), warning, sizeof warning);
    json trigger = {{"on", s.on}, {"user_codes", join_codes(s.user_codes)}, {"frequencies", format_targets(freq_text)}, {"keep", s.keep},
                    {"range", json::array({kKeepLow, kKeepHigh})}, {"last", trigger_last}, {"channels", channels}, {"selected", targets.slots},
                    {"selected_user_codes", s.user_codes}, {"seen_user_codes", seen}, {"extra_frequencies", extra}, {"summary", summary}, {"warning", warning}};
    return {{"seconds", length}, {"range", json::array({kSecondsLow, kSecondsHigh})}, {"can", local && !active}, {"active", active}, {"text", shown},
            {"label", kLabel}, {"tip", kTip}, {"trigger", trigger}};
}

bool IqCapture::apply(const std::string& action, const nlohmann::json& request, const IqEnv& env, std::string& message) {
    Preferences& prefs = *env.preferences;
    if (action == "iq_capture_seconds") {
        const auto value = request.find("value");
        if (value == request.end() || !value->is_number_integer() || value->get<long long>() < kSecondsLow || value->get<long long>() > kSecondsHigh)
            throw std::runtime_error("Invalid capture length");
        prefs.set("capture_seconds", value->get<long long>());
        return true;
    }
    if (action == "iq_trigger") {
        auto text_field = [&](const char* key, std::size_t limit, const char* error) -> std::optional<std::string> {
            const auto it = request.find(key);
            if (it == request.end()) return std::nullopt;
            if (!it->is_string() || it->get_ref<const std::string&>().size() > limit) throw std::runtime_error(error);
            return it->get<std::string>();
        };
        auto current_targets = [&] { return parse_targets(pref_text(prefs, "capture_trigger_freq", "")); };
        auto current_codes = [&] { return wl_user_codes(pref_text(prefs, "capture_trigger_uc", "")); };
        auto store_targets = [&](const std::vector<int>& slots, const std::vector<std::int64_t>& hertz) { prefs.set("capture_trigger_freq", targets_text(slots, hertz)); };
        if (const auto on = request.find("on"); on != request.end()) {
            if (!on->is_boolean()) throw std::runtime_error("Invalid capture trigger");
            prefs.set("capture_trigger", on->get<bool>());
        }
        if (const auto v = text_field("user_codes", 1024, "Invalid capture trigger list")) prefs.set("capture_trigger_uc", join_codes(wl_user_codes(*v)));
        if (const auto v = text_field("frequencies", 1024, "Invalid capture trigger list")) prefs.set("capture_trigger_freq", format_targets(*v));
        if (const auto toggle = request.find("toggle_user_code"); toggle != request.end()) {
            if (!toggle->is_number_integer() || toggle->get<long long>() < 0 || toggle->get<long long>() > 0xFFFF) throw std::runtime_error("Invalid user code");
            std::set<std::int64_t> codes;
            for (auto c : current_codes()) codes.insert(c);
            const std::int64_t code = toggle->get<long long>();
            if (!codes.erase(code)) codes.insert(code);
            prefs.set("capture_trigger_uc", join_codes(std::vector<std::int64_t>(codes.begin(), codes.end())));
        }
        if (const auto add = text_field("add_user_codes", 1024, "Invalid user code list")) {
            std::set<std::int64_t> codes;
            for (auto c : current_codes()) codes.insert(c);
            for (auto c : wl_user_codes(*add)) codes.insert(c);
            prefs.set("capture_trigger_uc", join_codes(std::vector<std::int64_t>(codes.begin(), codes.end())));
        }
        if (const auto mode = request.find("set_channels"); mode != request.end()) {
            if (!mode->is_string() || (*mode != "all" && *mode != "none" && *mode != "active")) throw std::runtime_error("Invalid channel selection");
            Targets t = current_targets();
            std::set<int> slots(t.slots.begin(), t.slots.end());
            if (*mode == "all") { slots.clear(); for (const auto& [slot, hz] : env.slot_frequency) slots.insert(slot); }
            else if (*mode == "none") slots.clear();
            else for (int slot : open_slots_) if (is_slot(env, slot)) slots.insert(slot);
            store_targets(std::vector<int>(slots.begin(), slots.end()), t.hertz);
        }
        if (const auto v = text_field("extra_frequencies", 1024, "Invalid frequency list")) {
            const Targets t = current_targets();
            store_targets(t.slots, parse_targets(*v).hertz);
        }
        if (const auto clear = request.find("clear_all"); clear != request.end() && clear->is_boolean() && clear->get<bool>()) {
            prefs.set("capture_trigger_uc", "");
            prefs.set("capture_trigger_freq", "");
        }
        if (const auto picked = request.find("channels"); picked != request.end()) {
            const auto enabled = request.find("enabled");
            bool valid = enabled != request.end() && enabled->is_boolean() && picked->is_array() && !picked->empty() && picked->size() <= 256;
            std::set<int> chosen;
            if (valid) for (const auto& s : *picked) { if (!s.is_number_integer() || !is_slot(env, s.get<long long>())) { valid = false; break; } chosen.insert(static_cast<int>(s.get<long long>())); }
            if (!valid) throw std::runtime_error("Invalid channels");
            Targets t = current_targets();
            std::set<int> slots(t.slots.begin(), t.slots.end());
            if (enabled->get<bool>()) slots.insert(chosen.begin(), chosen.end()); else for (int s : chosen) slots.erase(s);
            store_targets(std::vector<int>(slots.begin(), slots.end()), t.hertz);
        }
        if (const auto slot = request.find("toggle_channel"); slot != request.end()) {
            if (!slot->is_number_integer() || !is_slot(env, slot->get<long long>())) throw std::runtime_error("Invalid channel");
            Targets t = current_targets();
            std::set<int> slots(t.slots.begin(), t.slots.end());
            const int s = static_cast<int>(slot->get<long long>());
            if (!slots.erase(s)) slots.insert(s);
            store_targets(std::vector<int>(slots.begin(), slots.end()), t.hertz);
        }
        if (const auto keep = request.find("keep"); keep != request.end()) {
            if (!keep->is_number_integer() || keep->get<long long>() < kKeepLow || keep->get<long long>() > kKeepHigh) throw std::runtime_error("Invalid number of captures to keep");
            prefs.set("capture_trigger_keep", keep->get<long long>());
        }
        return true;
    }
    if (action == "iq_capture") {
        if (active) throw std::runtime_error("記録中です。");
        if (!env.session_ready) throw std::runtime_error(kNotReady);
        if (!env.iq_manual) throw std::runtime_error("この帯域では広帯域IQの手動録音をオフにしています（帯域の管理で変更できます）。");
        std::string tag;
        const auto slots = request.find("slots");   // channels picked in the history (right-click): named in the file
        if (slots != request.end() && !slots->is_null()) {
            bool valid = slots->is_array() && !slots->empty() && slots->size() <= 256;
            std::vector<std::int64_t> hz;
            if (valid)
                for (const auto& s : *slots) {
                    if (!s.is_number_integer() || !is_slot(env, s.get<long long>())) { valid = false; break; }
                    for (const auto& [slot, f] : env.slot_frequency) if (slot == s.get<long long>()) hz.push_back(f);
                }
            if (!valid) throw std::runtime_error("Invalid capture channels");
            tag = selection_tag(hz);
        }
        const std::string path = new_path(env.data_dir, tag);
        if (!env.capture_iq || !env.capture_iq(path, static_cast<double>(seconds(env)))) throw std::runtime_error(kSendFailed);
        active = true;
        text = kStartingText;
        if (!tag.empty()) message = "受信信号の記録を始めました（" + std::to_string(seconds(env)) + " 秒・" + tag.substr(4) + "）。全チャンネル分を記録します。";
        return true;
    }
    return false;
}

}  // namespace t98
