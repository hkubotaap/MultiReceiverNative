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
#define _CRT_RAND_S
#include "controller_app.hpp"

#include <windows.h>
#include <shellapi.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <set>

#include "bands.hpp"
#include "profile_edit.hpp"
#include "reception_plan.hpp"
#include "start_args.hpp"
#include "toml.hpp"
#include "u8fs.hpp"

namespace t98 {
using nlohmann::json;
using nlohmann::ordered_json;

namespace {

// What an OS or CRT exception says can be in the ANSI code page (Shift-JIS): the status is UTF-8 JSON, so such text is converted first
std::string utf8_message(const char* what) {
    const std::string text = what ? what : "";
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text.c_str(), -1, nullptr, 0) > 0 || text.empty()) return text;
    const int wide = MultiByteToWideChar(CP_ACP, 0, text.c_str(), -1, nullptr, 0);
    if (wide <= 0) return "(unreadable error text)";
    std::wstring w(static_cast<std::size_t>(wide), L'\0');
    MultiByteToWideChar(CP_ACP, 0, text.c_str(), -1, w.data(), wide);
    const int bytes = WideCharToMultiByte(CP_UTF8, 0, w.c_str(), -1, nullptr, 0, nullptr, nullptr);
    std::string out(static_cast<std::size_t>(bytes > 0 ? bytes : 1), '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.c_str(), -1, out.data(), bytes, nullptr, nullptr);
    out.resize(out.empty() ? 0 : out.size() - 1);
    return out;
}

const char* const kRoleNames[] = {"exclude", "mute", "solo", "priority", "notify"};
const char* const kRoleKeys[] = {"excluded_frequencies", "mute_frequencies", "solo_frequencies", "priority_frequencies", "notify_frequencies"};

// the status keys of the features the follower still owns

double monotonic() {
    using namespace std::chrono;
    return duration<double>(steady_clock::now().time_since_epoch()).count();
}

double wall_time() {
    using namespace std::chrono;
    return duration<double>(system_clock::now().time_since_epoch()).count();
}

std::wstring wide(const std::string& utf8) { return P(utf8).wstring(); }

// controller.py packet(): a little-endian length, the kind byte, the payload
std::string packet(int kind, const std::string& payload) {
    const std::uint32_t size = static_cast<std::uint32_t>(payload.size() + 1);
    std::string out(4, '\0');
    for (int i = 0; i < 4; ++i) out[static_cast<std::size_t>(i)] = static_cast<char>((size >> (8 * i)) & 0xFF);
    out += static_cast<char>(kind);
    return out + payload;
}

// secrets.token_urlsafe(32): 32 random bytes as URL-safe base64 without padding
std::string random_token() {
    unsigned char bytes[33] = {};
    for (int i = 0; i < 32; ++i) {
        unsigned int v = 0;
        rand_s(&v);
        bytes[i] = static_cast<unsigned char>(v & 0xFF);
    }
    static const char* alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    std::string out;
    for (int i = 0; i < 32; i += 3) {
        const unsigned v = (bytes[i] << 16) | (bytes[i + 1] << 8) | bytes[i + 2];
        out += alphabet[(v >> 18) & 63];
        out += alphabet[(v >> 12) & 63];
        if (i + 1 < 32) out += alphabet[(v >> 6) & 63];
        if (i + 2 < 32) out += alphabet[v & 63];
    }
    return out;
}

bool truthy_text(const json& v) {
    std::string t = python_str(v);
    for (auto& c : t) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return t == "true" || t == "1";
}

bool known_role(const json& role) {
    return role.is_string() && std::find(std::begin(kRoleNames), std::end(kRoleNames), role.get<std::string>()) != std::end(kRoleNames);
}

// core.rf.channel_plan.call_stat_verified for a frequency
bool call_stat_verified(const std::vector<Band>& bands, double frequency) {
    if (!frequency) return true;
    const auto rounded = static_cast<std::int64_t>(std::nearbyint(frequency));
    for (const auto& b : bands)
        for (const auto& c : b.channels)
            if (c.frequency_hz == rounded) {
                const bool unverified = c.usage.compare(0, std::string("免許局").size(), "免許局") == 0 || c.usage == "ユーザー定義" ||
                                        c.usage == "タクシー無線" || c.usage == "コミュニティ無線";
                return !unverified;
            }
    return true;
}

// the request names the Python controller has (generated into status_static.inc): the ones this controller does not have yet are named in the error
bool known_python_action(const std::string& action) {
    const json& names = static_python_actions();
    return std::find(names.begin(), names.end(), action) != names.end();
}

class SupervisorPort : public StackPort {
public:
    SupervisorPort(const StackOptions& options, const SupervisorHooks& hooks) : supervisor_(options, hooks), backend_args_(options.backend_args) {}
    bool start(std::string* error) override { return supervisor_.start(error); }
    void poll(int timeout_ms) override { supervisor_.poll(timeout_ms); }
    void stop() override { supervisor_.stop(); }
    const std::string& exit_message() const override { return supervisor_.exit_message(); }
    std::vector<ProcessView> process_views() const override { return supervisor_.aggregator_const().process_views; }
    const Aggregator* aggregator() const override { return &supervisor_.aggregator_const(); }
    const std::vector<std::string>& backend_args() const override { return backend_args_; }
    bool set_squelch(double v) override { return supervisor_.set_squelch(v); }
    bool set_gain(bool a, double g, bool h) override { return supervisor_.set_gain(a, g, h); }
    bool set_hackrf_gain(bool a, double l, double v, bool amp) override { return supervisor_.set_hackrf_gain(a, l, v, amp); }
    bool set_call_channels(const std::vector<double>& f, bool only) override { return supervisor_.set_call_channels(f, only); }
    bool set_band(double c, long long n, const std::vector<std::string>& args) override {
        const bool ok = supervisor_.set_band(c, n, args);
        if (ok) backend_args_ = args;
        return ok;
    }
    bool set_auto_gain_options(bool hold, double max) override { return supervisor_.set_auto_gain_options(hold, max); }
    bool set_freq_auto(bool on) override { return supervisor_.set_freq_auto(on); }
    bool set_correct_iq(bool on) override { return supervisor_.set_correct_iq(on); }
    bool set_eye_channels(const std::vector<double>& channels, bool idle) override { return supervisor_.set_eye_channels(channels, idle); }
    bool capture_iq(const std::string& path, double seconds) override { return supervisor_.capture_iq(path, seconds); }
    void set_packet_sink(std::function<void(const std::string&)> sink) override { supervisor_.set_packet_sink(std::move(sink)); }

private:
    mutable Supervisor supervisor_;
    std::vector<std::string> backend_args_;
};

}  // namespace

std::unique_ptr<StackPort> make_supervisor_port(const StackOptions& options, const SupervisorHooks& hooks) { return std::make_unique<SupervisorPort>(options, hooks); }

// A process-owned power request (SystemRequired), as core/ui/sleep_prevention.py
struct Controller::Power {
    bool supported = true, wanted = false;
    HANDLE request = nullptr;
    std::string error;
    bool active() const { return request != nullptr; }
    void update(bool want) {
        want = want && supported;
        if (want == wanted) return;
        wanted = want;
        error.clear();
        if (want) {
            static wchar_t reason[] = L"MultiReceiver Nativeで無線を受信しています";
            REASON_CONTEXT context{};
            context.Version = POWER_REQUEST_CONTEXT_VERSION;
            context.Flags = POWER_REQUEST_CONTEXT_SIMPLE_STRING;
            context.Reason.SimpleReasonString = reason;
            HANDLE handle = PowerCreateRequest(&context);
            if (handle == INVALID_HANDLE_VALUE || !handle || !PowerSetRequest(handle, PowerRequestSystemRequired)) {
                error = "電源要求を作成できませんでした: " + std::to_string(GetLastError());
                if (handle && handle != INVALID_HANDLE_VALUE) CloseHandle(handle);
                return;
            }
            request = handle;
        } else if (request) {
            PowerClearRequest(request, PowerRequestSystemRequired);
            CloseHandle(request);
            request = nullptr;
        }
    }
};

Controller::Controller(ControllerOptions options) : options_(std::move(options)), power_(std::make_unique<Power>()) {
    power_->supported = options_.sleep_supported;
    preferences_ = std::make_unique<Preferences>(options_.settings_path, options_.distribution_root, options_.memory_preferences);
    cleanup_next_ = monotonic() + 60;
    vocoder_refresh();
    const json record_dir = preferences_->get("record_dir", "data"), mode = preferences_->get("record_dir_mode", "");
    const std::string dir = record_dir.is_null() || (record_dir.is_string() && record_dir.get<std::string>().empty()) ? "data" : python_str(record_dir);
    audio_ = std::make_unique<AudioSettingsFile>(options_.app_root, dir, mode.is_null() ? "" : python_str(mode), options_.audio_path);
    try { start_background_key_tool(); } catch (...) {}
    token_ = random_token();
    {   // 利用監視: collected and logged while receiving even with no window open. A demo or a test (memory preferences) writes into a throw-away folder.
        std::function<std::string()> data_dir = [this] { return audio_->data_dir(); };
        if (options_.memory_preferences) {
            usage_folder_ = (std::filesystem::temp_directory_path() / ("t98-mock-usage-" + random_token())).string();
            data_dir = [this] { return usage_folder_; };
        }
        auto notify = [this](const std::string& title, const std::string& body) {
            Notice notice;
            notice.title = title;
            notice.body = body;
            send_notice(notice);
        };
        auto truthy = [](const json& v) { std::string t = v.is_string() ? v.get<std::string>() : v.dump(); for (auto& c : t) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c))); return t == "true" || t == "1"; };
        int cooldown = UsageRecorder::DefaultCooldownMin;
        try { cooldown = std::stoi(python_str(preferences_->get("usage_alert_cooldown_min", cooldown))); } catch (const std::exception&) {}
        usage_ = std::make_unique<UsageRecorder>(data_dir, notify, truthy(preferences_->get("usage_monitor_enabled", true)),
                                                 truthy(preferences_->get("usage_notify_enabled", true)), cooldown);
        usage_->load_rules();
        usage_->restore_history();
        usage_session_ = std::make_unique<UsageSession>(*usage_);
        usage_session_->columns = [this] { return usage_columns(); };
        usage_session_->bands = [this] { return load_bands(options_.custom_bands); };
        usage_session_->set_preference = [this](const std::string& key, const json& value) { preferences_->set(key, value); };
        usage_session_->open_recording = [this](const std::string& path) {
            try { key_tool_request("open_recording", json{{"path", path}}); } catch (const std::exception& e) { message_ = e.what(); }
        };
        usage_session_->open_file = [](const std::string& path) { ShellExecuteW(nullptr, L"open", std::filesystem::u8path(path).wstring().c_str(), nullptr, nullptr, SW_SHOWNORMAL); };
    }
    perf_ = std::make_unique<PerfSession>(*preferences_, [this](const std::optional<std::map<std::string, std::uint32_t>>& roles) {
        return cpu_sampler_.sample(roles ? *roles : std::map<std::string, std::uint32_t>());
    }, default_audio_health_log(), default_stall_log());
    const json profile = preferences_->get("profile_path", ""), band = preferences_->get("band", "");
    profile_ = profile.is_null() ? std::string() : python_str(profile);
    band_ = band.is_null() ? std::string() : python_str(band);
    configure();
    publish_status();
    publish_idle();
}

void Controller::set_retry(char kind) {
    if (std::find(retry_order_.begin(), retry_order_.end(), kind) == retry_order_.end()) retry_order_.push_back(kind);
}

void Controller::clear_retry(char kind) {
    retry_order_.erase(std::remove(retry_order_.begin(), retry_order_.end(), kind), retry_order_.end());
    (kind == 'g' ? retry_gain_.reset() : retry_squelch_.reset());
}

Controller::Published Controller::published() const {
    std::lock_guard<std::mutex> lock(publish_mutex_);
    return {status_bytes_, snapshot_bytes_, status_sequence_, snapshot_sequence_, eye_};
}

Controller::~Controller() {
    try { stop(); } catch (...) {}
    if (cleanup_thread_.joinable()) cleanup_thread_.join();
    if (detect_thread_.joinable()) detect_thread_.join();
    if (vocoder_thread_.joinable()) vocoder_thread_.join();
    power_->update(false);
}

json Controller::pref(const std::string& name, const json& fallback) const { return preferences_->get(name, fallback); }

// Controller._configure
void Controller::configure() {
    ConfiguredState state = configure_state(profile_, band_, options_.custom_bands, calibration_path());
    profiles_ = list_profiles(options_.profile_directory, profile_);
    if (!state.profile_error.empty()) {
        error_ = state.profile_error;
        profile_.clear();
    }
    band_ = state.band;
    configured_ = std::move(state);
    sdr_settings_ = profile_.empty() ? nlohmann::json::object() : configured_.sdr_settings;   // per-profile tuner and calibration values
    freq_err_.reset();
    if (!profile_.empty() && !configured_.profile_config["sdr"]["freq_err_offset"].is_null()) freq_err_ = configured_.profile_config["sdr"]["freq_err_offset"].get<double>();
    gain_ = configured_.gain;
    auto_gain_ = configured_.auto_gain;
    hardware_agc_ = configured_.hardware_agc;
    squelch_ = configured_.squelch;
    if (profile_.empty()) {
        auto number = [&](const char* name, double fallback) {
            const json v = pref(name, fallback);
            if (v.is_number()) return v.get<double>();
            if (v.is_boolean()) return v.get<bool>() ? 1.0 : 0.0;
            const std::string t = python_str(v);
            char* end = nullptr;
            const double d = std::strtod(t.c_str(), &end);
            if (t.empty() || *end || t.find_first_of("xX") != std::string::npos) throw std::runtime_error("could not convert string to float: " + t);
            return d;
        };
        gain_ = number("gain/tuner_db", gain_);
        squelch_ = number("demod/squelch", squelch_);
        auto_gain_ = truthy_text(pref("gain/auto", auto_gain_));
        hardware_agc_ = truthy_text(pref("gain/hw_agc", hardware_agc_));
    }
    hackrf_ = configured_.hackrf;
    if (!hackrf_.is_null()) gain_ = hackrf_["total"].get<double>();
    slot_frequency_ = raster_frequencies(configured_.config);
    labels_ = channel_labels(load_bands(options_.custom_bands), slot_frequency_);
}

std::vector<DisplayChannel> Controller::display_channels() const {
    std::vector<DisplayChannel> out;
    for (const auto& c : configured_.channels) out.push_back({c.slot_id, c.channel_number, c.group, static_cast<double>(c.frequency_hz)});
    return out;
}

std::vector<UsageColumn> Controller::usage_columns() const {
    std::vector<UsageColumn> out;
    for (const auto& c : configured_.channels) {
        UsageColumn column;
        column.channel_id = c.slot_id;
        column.number = c.channel_number;
        column.group = c.group;
        column.frequency_hz = static_cast<double>(c.frequency_hz);
        out.push_back(column);
    }
    return out;
}

bool Controller::patrol_on() const {
    std::string t = python_str(pref("patrol/on", false));
    for (auto& c : t) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return t == "true" || t == "1";
}

// MainWindow._patrol_tick: while patrolling, move to the next band once this one has been heard long enough
void Controller::patrol_tick(double now) {
    if (!patrol_on() || state_ != "running" || !session_config_) return;
    const auto bands = load_bands(options_.custom_bands);
    const PatrolSettings settings = load_patrol(*preferences_, bands);
    if (!patrol_.due(now, settings, receiving_)) return;
    const std::string target = patrol_.next_band(band_, settings);
    if (target.empty()) return;
    auto band_name = [&](const std::string& key) { const Band* b = key.empty() ? nullptr : find_band(bands, key); return b ? b->name : std::string("帯域：プロファイルの設定"); };
    const std::string previous = band_;
    band_ = target;
    configure();
    if (switch_band_live()) {
        preferences_->set("band", target);
        message_ = "巡回: " + band_name(band_) + " を受信しています";
    } else {   // needs a restart (other sample rate / channelizer): leave it out of this session's patrol
        band_ = previous;
        configure();
        patrol_.skipped.insert(target);
        message_ = "巡回: " + band_name(target) + " は受信を止めずに切り替えられないため、巡回から外しました";
    }
    patrol_.arrive(now);
    publish_status();
}

void Controller::compare_tick_for_test(double offset_sec) {
    CompareEnv env = compare_env();
    std::optional<double> floor;
    if (compare_.tick(monotonic() + offset_sec, wall_time(), floor, env)) publish_status();
}

void Controller::patrol_tick_for_test(double offset_sec) { patrol_tick(monotonic() + offset_sec); }

void Controller::patrol_request(const std::string& action, const json& request) {
    const auto bands = load_bands(options_.custom_bands);
    if (action == "patrol_settings") {
        const auto given = request.find("bands");
        if (given == request.end() || !given->is_array()) throw std::runtime_error("Invalid patrol bands");
        std::set<std::string> keys;
        for (const auto& key : *given) {
            if (!key.is_string() || std::none_of(bands.begin(), bands.end(), [&](const Band& b) { return b.key == key.get<std::string>(); })) throw std::runtime_error("Invalid patrol bands");
            keys.insert(key.get<std::string>());
        }
        const auto hold = request.find("hold");
        if (hold == request.end() || !hold->is_boolean()) throw std::runtime_error("Invalid patrol setting");
        PatrolSettings s;
        for (const auto& band : bands) if (keys.count(band.key)) s.bands.push_back(band.key);
        auto whole = [&](const char* name, long long& into) {
            const auto it = request.find(name);
            into = it != request.end() && it->is_number_integer() ? it->get<long long>() : -1;   // anything but an int is out of range
        };
        whole("dwell_sec", s.dwell_sec);
        whole("hang_sec", s.hang_sec);
        whole("max_stay_sec", s.max_stay_sec);
        s.hold = hold->get<bool>();
        const std::string error = check_patrol(s);
        if (!error.empty()) throw std::runtime_error(error);
        save_patrol(*preferences_, s);
        message_ = "巡回の設定を保存しました。";
    } else {   // patrol
        const auto value = request.find("value");
        if (value == request.end() || !value->is_boolean()) throw std::runtime_error("Invalid patrol option");
        if (value->get<bool>() && load_patrol(*preferences_, bands).bands.size() < 2) throw std::runtime_error("巡回する帯域を2つ以上選んでください（「…」で設定します）。");
        preferences_->set("patrol/on", value->get<bool>());
        patrol_.reset(monotonic());
        patrol_.skipped.clear();
        message_ = !value->get<bool>() ? "帯域の巡回を止めました（今の帯域で受信を続けます）"
                   : state_ == "running" ? "帯域の巡回を始めました" : "帯域の巡回をオンにしました（受信を開始すると巡回します）";
    }
}

// Controller._perf_tick: measure once a second while the monitor is on
void Controller::perf_tick(const Aggregator& aggregator, double now) {
    if (!perf_->enabled()) return;
    std::map<std::string, std::uint32_t> roles;
    for (const auto& view : aggregator.process_views) if (view.pid) roles[view.name] = static_cast<std::uint32_t>(*view.pid);
    roles["controller"] = GetCurrentProcessId();
    if (window_pid_) roles["gui"] = window_pid_;
    perf::Timing timing;
    for (const auto& [process, entry] : aggregator.timing) timing.emplace_back(process, std::make_pair(entry.first, ordered_json::parse(entry.second.dump())));
    std::map<int, json> channels;
    for (const auto& [id, view] : aggregator.channels) channels[id] = view.reception_quality;
    const bool measured = perf_->tick(now, aggregator.spectrum, timing, channels, roles, [this](const std::string& title, const std::string& body, const std::string& category) {
        Notice notice;
        notice.title = title;
        notice.body = body;
        notice.category = category;
        send_notice(notice);
    });
    if (measured) publish_status();
}

// Controller._notify: queue a notice for the window (Windows notification and sound follow the 通知 tab)
void Controller::send_notice(const Notice& notice) { notify(notice); }

// Controller._check_notifications and _check_health
void Controller::check_watchers(const Aggregator& aggregator, const std::vector<ChipSource>& chips, double now) {
    if (!options_.memory_preferences && now - audio_read_at_ >= 2.0) {   // AUDIO_RELOAD_SEC: the Qt dialog may share the file
        audio_->reload();
        audio_read_at_ = now;
    }
    bool notified = false;
    for (const auto& notice : call_watch_.update(aggregator.channels, audio_->values(), audio_->role("notify"), slot_frequency_, labels_, now)) {
        send_notice(notice);
        notified = true;
    }
    const auto backend = std::find_if(chips.begin(), chips.end(), [](const ChipSource& c) { return c.name == "backend"; });
    bool active = false;
    for (const auto& [id, view] : aggregator.channels) active = active || (view.rx_status.is_string() && view.rx_status == "OPEN");
    for (const auto& notice : health_watch_.update(now, audio_->values(), backend != chips.end() && backend->state == "STALLED", aggregator.freq_error, active)) {
        send_notice(notice);
        notified = true;
    }
    (void)notified;
}

// Controller._feed_usage: one poll of the usage monitor (DQPSK bursts count as channel activity, open channels get their level)
void Controller::feed_usage(const Aggregator& aggregator, double now) {
    if (!usage_->enabled) return;
    if (usage_->rules_file_changed(now)) usage_session_->reload_rules("別のツールでの変更を反映しました");   // edited elsewhere (記録確認ツール)
    const auto columns = usage_columns();
    const auto timeline = usage_timeline(aggregator.channels, columns, dqpsk_activity_, usage_levels_, aggregator, now);
    const auto alerts = usage_->feed(timeline, columns, wall_time(), true, now);
    if (usage_session_->after_feed(alerts, now)) publish_status();
}

std::vector<ChipSource> Controller::chips() const {
    std::vector<ChipSource> out;
    if (!supervisor_) return out;
    for (const auto& v : supervisor_->process_views()) {
        ChipSource c;
        c.name = v.name;
        c.state = v.state;
        c.script_name = v.script_name;
        c.detail = v.detail.is_string() ? v.detail.get<std::string>() : (v.detail.is_null() ? "" : v.detail.dump());
        if (v.pid) c.pid = *v.pid;
        c.silent_seconds = v.silent_seconds;
        out.push_back(std::move(c));
    }
    return out;
}

ordered_json Controller::build_status() const {
    StatusInputs in;
    in.state = state_;
    in.error = error_;
    in.profile = profile_;
    in.band = band_;
    in.message = message_;
    in.custom_bands = options_.custom_bands;
    in.has_data = has_data_;
    in.prevent_sleep = truthy_text(pref("power/prevent_sleep", true));
    in.power_active = power_->active();
    in.power_error = power_->error;
    in.profiles = profiles_;
    in.configured = configured_;
    in.configured.gain = gain_;
    in.configured.squelch = squelch_;
    in.configured.auto_gain = auto_gain_;
    in.configured.hardware_agc = hardware_agc_;
    in.processes = processes_;
    if (remote_format_ == "frames-v1") in.spectrum_note = "復調済みフレーム配信：IQスペクトラムは受信していません。";
    in.volume = audio_->volume();
    in.voice_output = audio_->voice_output();
    in.slot_frequency = slot_frequency_;
    in.playing_levels = playing_.items();
    for (int i = 0; i < 5; ++i) in.roles[i] = audio_->role(kRoleNames[i]);
    in.view_preferences = preferences_->snapshot();
    in.extra["patrol"] = patrol_on();
    in.extra["perf"] = perf_->status(monotonic(), state_ == "running");
    in.extra["tuner"] = tuner_status();
    in.extra["rf"] = rf_status();
    in.extra["web_server"] = web_server_status();
    in.extra["audio"] = audio_status();
    in.extra["notices"] = notices_;
    in.extra["band_manager"] = band_manager_status();
    in.extra["dqpsk_view"] = dqpsk_view_status();
    in.extra["profile_tools"] = ordered_json::parse(profile_tools_status().dump());
    in.extra["cleanup"] = cleanup_status();
    in.extra["dqpsk"] = dqpsk_values();
    in.extra["gain_compare"] = compare_.status(state_ == "running" && supervisor_ != nullptr && python_str(pref("rf_mode", "local")) != "client");
    in.extra["eye"] = eye_pattern_.status(eye_env(true));
    in.extra["iq_capture"] = iq_capture_.status(iq_env());
    in.extra["gain_monitor"] = gain_view_ ? ordered_json(gain_history_.view(monotonic())) : ordered_json(nullptr);
    in.extra["patrol_settings"] = patrol_status(*preferences_, load_bands(options_.custom_bands));
    if (!usage_status_.is_null()) in.extra["usage"] = ordered_json::parse(usage_status_.dump());
    in.extra["radio_bench"] = radio_status_;
    return build_core_status(in);
}

void Controller::publish_status() {
    radio_refresh();
    usage_status_ = nlohmann::json::parse(usage_session_->status(wall_time(), monotonic()).dump());
    power_->update(truthy_text(pref("power/prevent_sleep", true)) && state_ == "running");
    const std::string bytes = packet(1, build_status().dump(-1, ' ', false, json::error_handler_t::replace));
    std::lock_guard<std::mutex> lock(publish_mutex_);
    status_bytes_ = bytes;
    ++status_sequence_;
}

void Controller::publish_frame(const DisplayFrame& frame) {
    const auto body = encode_snapshot(display_channels(), frame);
    if (!body) return;
    const std::string bytes = packet(2, *body);
    std::lock_guard<std::mutex> lock(publish_mutex_);
    snapshot_bytes_ = bytes;
    ++snapshot_sequence_;
}

void Controller::publish_idle() {
    has_data_ = false;
    DisplayFrame frame;
    frame.cells.assign(configured_.channels.size(), DisplayCell{});
    frame.spectrum.assign(4096, -120.0f);
    frame.center = configured_.config["sdr"]["center_freq"].get<double>();
    frame.rate = 800000.0;
    publish_frame(frame);
}

// Controller._call_channels: (raster Hz, only?)
std::pair<std::vector<std::int64_t>, bool> Controller::call_channels() const {
    std::set<std::int64_t> skipped;
    for (auto f : audio_->role("exclude")) skipped.insert(f);
    for (auto f : audio_->role("mute")) skipped.insert(f);
    const auto solo = audio_->role("solo");
    if (!solo.empty()) {
        std::vector<std::int64_t> out;
        for (auto f : solo) if (!skipped.count(f)) out.push_back(f);
        return {out, true};
    }
    return {std::vector<std::int64_t>(skipped.begin(), skipped.end()), false};
}

void Controller::send_call_channels() {
    if (state_ == "running" && supervisor_ && hackrf_.is_null()) {
        const auto [frequencies, only] = call_channels();
        supervisor_->set_call_channels(std::vector<double>(frequencies.begin(), frequencies.end()), only);
    }
}

Resolved Controller::band_reception() const {
    const auto bands = load_bands(options_.custom_bands);
    json plan = parse_reception(nullptr);
    if (!profile_.empty()) {
        std::ifstream in(P(profile_), std::ios::binary);
        json document;
        if (in && parse_toml(std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>()), document)) {
            try {
                plan = parse_reception(document.contains("reception") ? document["reception"] : json(nullptr));
            } catch (const std::exception&) {
            }
        }
    }
    const Band* band = band_.empty() ? nullptr : find_band(bands, band_);
    const std::optional<double> frequency = band && !band->channels.empty() ? std::optional<double>(static_cast<double>(band->channels[0].frequency_hz)) : std::nullopt;
    return resolve_reception(plan, band, frequency, bands);
}

std::tuple<bool, bool, bool> Controller::reception_signature() const {
    const Resolved r = band_reception();
    return {r.fsk, r.dqpsk, r.iq_channel};
}

CompareEnv Controller::compare_env() {
    CompareEnv env;
    env.running = state_ == "running";
    env.can_run = env.running && supervisor_ != nullptr && python_str(pref("rf_mode", "local")) != "client";
    env.data_dir = audio_->data_dir();
    env.apply_gain = [this](const gain_compare::GainSetting& setting) {   // switch live: 自動 means whatever the panel's 方式 says
        GainRetry g;
        g.automatic = setting.automatic;
        g.gain = setting.gain_db;
        g.hardware = hardware_agc_;
        retry_gain_ = g;
        set_retry('g');
        std::string label = setting.label();
        if (setting.automatic) label += hardware_agc_ ? "・受信機のAGC" : "・ソフト自動調整";
        message_ = "ゲイン比較: " + label + " で受信しています";
    };
    env.restore_gain = [this] {   // back to the user's gain
        GainRetry g;
        g.automatic = auto_gain_;
        g.gain = gain_;
        g.hardware = hardware_agc_;
        if (!hackrf_.is_null()) {
            g.use_hackrf = true;
            g.lna = hackrf_["lna"].get<double>();
            g.vga = hackrf_["vga"].get<double>();
            g.amp = hackrf_["amp"].get<bool>();
        }
        retry_gain_ = g;
        set_retry('g');
    };
    env.message = [this] { return message_; };
    env.set_message = [this](const std::string& text) { message_ = text; };
    env.use_gain = [this](const gain_compare::GainSetting& setting) {
        apply(json{{"action", "gain"}, {"value", setting.automatic ? gain_ : setting.gain_db}, {"auto", setting.automatic}, {"hardware_agc", hardware_agc_}});
    };
    env.open_folder = [](const std::string& folder) { ShellExecuteW(nullptr, L"open", std::filesystem::u8path(folder).wstring().c_str(), nullptr, nullptr, SW_SHOWNORMAL); };
    return env;
}

// Controller._compare_tick: once a second on the owner loop (also while stopped: the analysis finishes on a worker)
void Controller::compare_tick() {
    try {
        std::optional<double> floor;
        if (compare_.running() && supervisor_) if (const Aggregator* aggregator = supervisor_->aggregator()) floor = gain_compare::spectrum_floor_db(aggregator->spectrum);
        CompareEnv env = compare_env();
        if (compare_.tick(monotonic(), wall_time(), floor, env)) publish_status();
    } catch (const std::exception& e) {
        error_ = utf8_message(e.what());
        publish_status();
    }
}

EyeEnv Controller::eye_env(bool with_labels) const {
    EyeEnv env;
    env.preferences = preferences_.get();
    for (const auto& c : configured_.channels) env.raster.emplace_back(c.slot_id, static_cast<std::int64_t>(std::llround(static_cast<double>(c.frequency_hz))));
    if (with_labels) env.labels = channel_labels(load_bands(options_.custom_bands), env.raster);
    env.state = state_;
    env.receiving = cells_receiving_;
    env.has_supervisor = supervisor_ != nullptr && remote_format_ != "frames-v1";
    env.set_eye_channels = [this](const std::vector<double>& channels, bool include_idle) { return supervisor_ && supervisor_->set_eye_channels(channels, include_idle); };
    return env;
}

IqEnv Controller::iq_env() const {
    IqEnv env;
    env.preferences = preferences_.get();
    env.slot_frequency = slot_frequency_;
    env.labels = labels_;
    env.data_dir = audio_->data_dir();
    env.running = state_ == "running";
    env.session_ready = supervisor_ != nullptr && session_config_.has_value() && remote_format_ != "frames-v1";
    if (env.running && env.session_ready && session_config_->contains("channelizer"))
        env.rate = (*session_config_)["channelizer"]["pfb_num_channels"].get<double>() * (*session_config_)["channelizer"]["channel_spacing"].get<double>();
    const Resolved r = band_reception();
    env.iq_manual = r.iq_manual && remote_format_ != "frames-v1";
    env.iq_trigger = r.iq_trigger && remote_format_ != "frames-v1";
    env.capture_iq = [this](const std::string& path, double seconds) { return supervisor_ && supervisor_->capture_iq(path, seconds); };
    return env;
}

void Controller::start() {
    if (state_ != "stopped") throw std::runtime_error("受信は既に開始中または動作中です。");
    state_ = "starting";
    error_.clear();
    publish_status();
    const std::string mode = python_str(pref("rf_mode", "local"));
    if (mode == "client") { rf_probe_start(); return; }
    launch_rf_stack();
}

void Controller::launch_rf_stack() {
    const json rf = rf_values();
    const std::string mode = rf["mode"].get<std::string>();
    if (mode != "client" && options_.has_holders && options_.has_holders())
        throw std::runtime_error("別の受信プロセスがSDRを使用している可能性があります。先にそちらの受信を停止してください。");
    StartInput input;
    input.preferences = preferences_->snapshot();
    input.preferences["rf_remote_format"] = remote_format_;
    for (const char* name : {"mode", "token", "port", "max_clients", "iq_format", "client_host", "listen_host"}) input.preferences[std::string("rf_") + name] = rf[name];
    input.profile = profile_;
    input.band = band_;
    if (mode == "client") { input.profile = remote_profile_; input.band.clear(); }
    input.custom_bands = options_.custom_bands;
    input.gain = gain_;
    input.squelch = squelch_;
    input.auto_gain = auto_gain_;
    input.hardware_agc = hardware_agc_;
    if (!hackrf_.is_null()) input.hackrf = json{{"lna", hackrf_["lna"]}, {"vga", hackrf_["vga"]}, {"amp", hackrf_["amp"]}};
    for (auto f : audio_->role("exclude")) input.exclude.push_back(f);
    for (auto f : audio_->role("mute")) input.mute.push_back(f);
    for (auto f : audio_->role("solo")) input.solo.push_back(f);
    std::vector<std::string> args;
    try {
        args = build_backend_args(input);
    } catch (const StartError& e) {
        throw std::runtime_error(e.unsupported ? std::string("この起動設定は、ネイティブコントローラーでは未対応です: ") + e.what() : std::string(e.what()));
    }
    if (mode != "server") audio_->configure_backend(mode == "client" ? remote_profile_ : profile_, mode == "client" ? "" : band_, options_.custom_bands);
    else if (dqpsk_values()["enabled"].get<bool>()) message_ = "RFサーバーではDQPSKを解析しません。IQ配信を受けるクライアントで有効にしてください。";
    perf_->measuring = perf_->enabled();   // the services time their blocks only when asked at their start
    SetEnvironmentVariableA("STD_T98_TIMING", perf_->measuring ? "1" : "0");
    StackOptions stack;
    stack.repo_root = wide(options_.app_root);
    stack.rf_mode = mode;
    stack.rf_token = rf["token"].get<std::string>();
    stack.rf_metadata = remote_metadata_;
    stack.backend_args = args;
    stack.channel_count = static_cast<int>(configured_.channels.size());
    if (!options_.service_python.empty()) {
        stack.service_python = wide(options_.service_python);
        stack.backend_python = stack.service_python;
    }
    char no_secret[8] = {};
    GetEnvironmentVariableA("STD_T98_NO_SECRET", no_secret, sizeof no_secret);
    stack.no_secret = std::string(no_secret) == "1";
    stack.audio_args = audio_->service_args();
    session_config_ = configured_.config;
    session_signature_ = reception_signature();
    supervisor_ = options_.factory ? options_.factory(stack) : make_supervisor_port(stack, SupervisorHooks{});
    std::string error;
    if (!supervisor_->start(&error)) throw std::runtime_error(error.empty() ? "受信を開始できませんでした。" : error);
    GainRetry gain;
    gain.automatic = auto_gain_;
    gain.gain = gain_;
    gain.hardware = hardware_agc_;
    if (!hackrf_.is_null()) {
        gain.use_hackrf = true;
        gain.lna = hackrf_["lna"].get<double>();
        gain.vga = hackrf_["vga"].get<double>();
        gain.amp = hackrf_["amp"].get<bool>();
    }
    if (mode != "client") { retry_gain_ = gain; set_retry('g'); }
    if (remote_format_ != "frames-v1") { retry_squelch_ = squelch_; set_retry('s'); }
    finish_start();
}

void Controller::finish_start() {
    processes_ = chips();
    if (options_.follower) {   // the follower follows this session: the same start (it builds the same arguments), then the services' packets
        options_.follower->send(json{{"action", "start"}});
        std::shared_ptr<FollowerPort> follower = options_.follower;
        supervisor_->set_packet_sink([follower](const std::string& raw) { follower->feed_packet(raw); });
        feed_follower_processes(true);
    }
    message_ = "Running (" + supervisor_->mode_label() + ").";
    if (remote_format_ == "frames-v1") message_ = "復調済みフレームを受信中です。IQを含まないためDQPSK解析は行いません。";
    if (python_str(pref("rf_mode", "local")) == "server") message_ = "RFサーバーの配信準備中です。";
    stalled_ = false;
    state_ = "running";
    started_at_ = monotonic();
    health_watch_.reset(monotonic());   // a new session measures afresh
    perf_->session_started();
    gain_history_.clear();   // a new backend counts its reports from 1 again
    iq_capture_.reset();
    eye_pattern_.session_started();
    patrol_.reset(monotonic());
    patrol_.skipped.clear();
    receiving_ = false;
    freq_estimate_ = nullptr;   // a new session measures afresh
    estimate_band_ = band_;
    publish_status();
}

void Controller::stop() {
    if (state_ == "stopped") return;
    state_ = "stopping";
    rf_probe_.reset();   // a late asynchronous result belongs to the abandoned session
    remote_metadata_.clear();
    publish_status();
    if (supervisor_) {
        supervisor_->stop();
        supervisor_.reset();
        if (options_.follower) options_.follower->send(json{{"action", "stop"}});
    }
    usage_->finish_live_calls();
    usage_->save_state(monotonic());
    perf_->session_stopped();
    iq_capture_.reset();   // a recording ends with the backend
    retry_gain_.reset();
    retry_squelch_.reset();
    retry_order_.clear();
    session_config_.reset();
    processes_.clear();
    message_ = "Stopped.";
    save_auto_correction();
    if (!remote_profile_.empty()) {
        std::error_code ignored;
        std::filesystem::remove(P(remote_profile_), ignored);
        remote_profile_.clear();
        remote_format_.clear();
        configure();
    }
    state_ = "stopped";
    publish_idle();
    publish_status();
}

// Controller._switch_band_live: retune the running backend to band_; false when it needs a restart
bool Controller::switch_band_live() {
    if (!supervisor_ || !session_config_) return false;
    if (session_signature_ != std::optional<std::tuple<bool, bool, bool>>(reception_signature())) return false;
    std::vector<std::string> args;   // with_band_argument
    bool skip = false;
    for (const auto& arg : supervisor_->backend_args()) {
        if (skip) { skip = false; continue; }
        if (arg == "--band") { skip = true; continue; }
        if (arg.compare(0, 7, "--band=") == 0) continue;
        args.push_back(arg);
    }
    if (!band_.empty()) {
        args.push_back("--band");
        args.push_back(band_);
    }
    json target = configured_.config;
    const json& running = *session_config_;   // live_band_switchable
    // Python builds the target from the running arguments (--gain, --squelch, --auto-gain, --agc, --lna-gain, --vga-gain, --amp), which win over what the profile says now
    for (const char* key : {"tuner_gain", "auto_gain", "agc", "lna_gain", "vga_gain", "amp"}) if (running["sdr"].contains(key)) target["sdr"][key] = running["sdr"][key];
    if (running.contains("demod") && running["demod"].contains("squelch_threshold") && target.contains("demod")) target["demod"]["squelch_threshold"] = running["demod"]["squelch_threshold"];
    const auto bands_for_switch = load_bands(options_.custom_bands);
    bool t99_same = false;
    const json* both[] = {&running, &target};
    for (const json* cfg : both) {
        const Band* b = band_for_raster(bands_for_switch, (*cfg)["sdr"]["center_freq"].get<double>(),
            (*cfg)["channelizer"]["channel_spacing"].get<int>(), (*cfg)["channelizer"]["num_channels"].get<int>());
        if (b && b->key == "t99") {
            if (running != target) return false;   // sparse mapping needs a fresh RF plan
            t99_same = true;
        }
    }
    const auto& ch = running["channelizer"];
    if (!t99_same) {
    long long capacity = ch["num_channels"].get<long long>();
    if (ch["channel_spacing"].get<int>() == kSpacingHz && ch["pfb_num_channels"].get<double>() >= kFullChannelCount)
        capacity = std::max<long long>(ch["num_channels"].get<long long>(), std::min<long long>(126, static_cast<long long>(ch["pfb_num_channels"].get<double>())));
    if (target["channelizer"]["num_channels"].get<long long>() > capacity) return false;
    auto fixed = [](json config) {
        config["sdr"]["center_freq"] = 0.0;
        config["sdr"]["freq_err_offset"] = nullptr;
        config["channelizer"]["num_channels"] = 0;
        return config;
    };
    if (fixed(running) != fixed(target)) return false;
    }
    if (!supervisor_->set_band(target["sdr"]["center_freq"].get<double>(), target["channelizer"]["num_channels"].get<long long>(), args)) return false;
    session_config_ = target;
    audio_->configure_backend(profile_, band_, options_.custom_bands);
    const auto bands = load_bands(options_.custom_bands);
    const Band* b = band_.empty() ? nullptr : find_band(bands, band_);
    freq_estimate_ = nullptr;
    estimate_band_ = band_;
    receiving_ = false;
    health_watch_.reset(monotonic());   // the new band's stations are measured afresh
    message_ = "受信帯域を切り替えました: " + (b ? b->name : std::string("帯域：プロファイルの設定"));
    return true;
}

bool Controller::apply(const json& request) {
    const std::string action = request["action"];
    auto field = [&](const char* key, const json& fallback) { return request.contains(key) ? request[key] : fallback; };
    if (action == "start") {
        start();
    } else if (action == "stop") {
        stop();
    } else if (action == "profile" || action == "band") {
        if (state_ != "stopped" && python_str(pref("rf_mode", "local")) != "local") throw std::runtime_error("RF接続を停止してから変更してください。");
        if (state_ != "stopped" && !(action == "band" && state_ == "running")) throw std::runtime_error("受信を停止してから変更してください。");
        const json value = field("value", "");
        if (!value.is_string()) throw std::runtime_error("Invalid selection");
        const std::string v = value;
        if (action == "profile" && !v.empty() && std::none_of(profiles_.begin(), profiles_.end(), [&](const ProfileEntry& p) { return p.path == v; }))
            throw std::runtime_error("Unknown profile");
        if (action == "band" && !v.empty() && !find_band(load_bands(options_.custom_bands), v)) throw std::runtime_error("Unknown band");
        std::string& slot = action == "profile" ? profile_ : band_;
        const std::string old = slot;
        slot = v;
        try {
            configure();
        } catch (...) {
            slot = old;
            configure();
            throw;
        }
        preferences_->set(action == "profile" ? "profile_path" : "band", v);
        if (state_ == "running") {
            patrol_.arrive(monotonic());   // a hand-picked band gets a full dwell too
            if (!switch_band_live()) {   // not reachable by retuning: reopen on the new band
                stop();
                start();
            }
        } else {
            publish_idle();
        }
    } else if (action == "gain" || action == "squelch") {
        const bool remote = !remote_profile_.empty();
        if (remote && (action == "gain" || remote_format_ == "frames-v1")) throw std::runtime_error("この設定はRFサーバー側で変更してください。");
        const json value = field("value", nullptr);
        if (value.is_boolean() || !value.is_number() || !std::isfinite(value.get<double>())) throw std::runtime_error("Invalid numeric control");
        const double d = value.get<double>();
        if (action == "squelch") {
            if (!(d >= -100 && d <= 0)) throw std::runtime_error("Squelch is outside -100..0 dB");
            if (remote) write_squelch_threshold(remote_profile_, value);
            else if (!profile_.empty()) write_squelch_threshold(profile_, value);
            else preferences_->set("demod/squelch", value);
            squelch_ = d;
            retry_squelch_ = d;
            set_retry('s');
        } else {
            if (!(d >= 0 && d <= 113)) throw std::runtime_error("Gain is outside 0..113 dB");
            const json a = field("auto", auto_gain_), h = field("hardware_agc", hardware_agc_);
            if (!a.is_boolean() || !h.is_boolean()) throw std::runtime_error("Invalid AGC option");
            const bool automatic = a, hardware = h;
            json gains = nullptr;
            if (configured_.config["sdr"]["driver"] == "hackrf") {
                const json amp = configured_.config["sdr"]["amp"];
                const bool amp_on = !amp.is_null() && (amp.is_boolean() ? amp.get<bool>() : amp.get<double>() != 0);
                gains = hackrf_from_total(d, amp_on);
            }
            const double stored = gains.is_null() ? d : gains["total"].get<double>();
            const json stages = gains.is_null() ? json(nullptr) : json{{"lna", gains["lna"]}, {"vga", gains["vga"]}, {"amp", gains["amp"]}};
            if (!profile_.empty()) {
                write_gain_settings(profile_, automatic, stored, stages, hardware);
            } else {
                preferences_->set("gain/auto", automatic);
                preferences_->set("gain/tuner_db", value);
                preferences_->set("gain/hw_agc", hardware);
            }
            gain_ = stored;
            auto_gain_ = automatic;
            hardware_agc_ = hardware;
            hackrf_ = gains;
            GainRetry g;
            g.automatic = automatic;
            g.gain = gain_;
            g.hardware = hardware;
            if (!gains.is_null()) {
                g.use_hackrf = true;
                g.lna = gains["lna"].get<double>();
                g.vga = gains["vga"].get<double>();
                g.amp = gains["amp"].get<bool>();
            }
            retry_gain_ = g;
            set_retry('g');
        }
    } else if (action == "role") {
        const json role = field("role", nullptr), slots = field("slots", nullptr), enabled = field("enabled", nullptr);
        if (!known_role(role) || !enabled.is_boolean() || !slots.is_array() || slots.empty()) throw std::runtime_error("Invalid channel role");
        std::vector<std::int64_t> frequencies;
        for (const auto& slot : slots) {
            const auto found = slot.is_number_integer() ? std::find_if(slot_frequency_.begin(), slot_frequency_.end(), [&](const auto& p) { return p.first == slot.get<std::int64_t>(); }) : slot_frequency_.end();
            if (found == slot_frequency_.end()) throw std::runtime_error("Unknown channel");
            frequencies.push_back(found->second);
        }
        audio_->set_role(frequencies, role, enabled);
        send_call_channels();
    } else if (action == "clear_role") {
        const json role = field("role", nullptr);
        if (!known_role(role)) throw std::runtime_error("Invalid channel role");
        audio_->clear_role(role);
        send_call_channels();
    } else if (action == "role_frequencies") {
        const json role = field("role", nullptr), frequencies = field("frequencies", nullptr), enabled = field("enabled", nullptr);
        bool valid = known_role(role) && enabled.is_boolean() && frequencies.is_array() && !frequencies.empty();
        std::vector<std::int64_t> list;
        if (valid) {
            for (const auto& f : frequencies) {
                if (!f.is_number_integer() || !(f.get<std::int64_t>() > 0 && f.get<std::int64_t>() < 10000000000LL)) { valid = false; break; }
                list.push_back(f.get<std::int64_t>());
            }
        }
        if (!valid) throw std::runtime_error("Invalid channel role");
        audio_->set_role(list, role, enabled);
        send_call_channels();
    } else if (action == "clear_all_roles") {
        OrderedJson changes = OrderedJson::object();
        for (const char* key : kRoleKeys) changes[key] = OrderedJson::array();
        audio_->update(changes);
        send_call_channels();
    } else if (action == "view") {
        const json name = field("name", nullptr), value = field("value", nullptr);
        if (!name.is_string()) throw std::runtime_error("Invalid view option");
        const std::string n = name;
        if (n == "detail_cards_open") {
            if (!value.is_boolean()) throw std::runtime_error("Invalid view option");
            preferences_->set(n, value);
        } else if (n == "cards_view") {
            if (!value.is_string() || (value != "list" && value != "tiles")) throw std::runtime_error("Invalid view option");
            preferences_->set(n, value);
        } else if (n == "card_zoom") {
            if (value.is_boolean() || !value.is_number() || !(value.get<double>() >= 0.1 && value.get<double>() <= 1.2)) throw std::runtime_error("Invalid view option");
            preferences_->set(n, std::nearbyint(value.get<double>() * 100.0) / 100.0);
        } else {
            throw std::runtime_error("Invalid view option");
        }
    } else if (action == "volume") {
        const json value = field("value", nullptr);
        if (value.is_boolean() || !value.is_number_integer() || value.get<std::int64_t>() < 0 || value.get<std::int64_t>() > 200) throw std::runtime_error("Volume is outside 0..200 %");
        OrderedJson changes = OrderedJson::object();
        changes["volume"] = static_cast<double>(value.get<std::int64_t>()) / 100;
        audio_->update(changes);
    } else if (action == "voice_output") {
        const json value = field("value", nullptr);
        if (!value.is_boolean()) throw std::runtime_error("Invalid voice output option");
        OrderedJson changes = OrderedJson::object();
        changes["voice_output"] = value.get<bool>();
        audio_->update(changes);
    } else if (action == "prevent_sleep") {
        const json value = field("value", nullptr);
        if (!value.is_boolean()) throw std::runtime_error("Invalid sleep prevention option");
        preferences_->set("power/prevent_sleep", value);
    } else if (action == "shutdown") {
        closed_ = true;
    } else if (action == "iq_capture" || action == "iq_capture_seconds" || action == "iq_trigger") {
        std::string note;
        iq_capture_.apply(action, request, iq_env(), note);
        if (!note.empty()) message_ = note;
    } else if (action == "gain_compare_form" || action == "gain_compare_start" || action == "gain_compare_stop" || action == "gain_compare_use" || action == "gain_compare_folder") {
        std::optional<double> floor;
        if (supervisor_) if (const Aggregator* aggregator = supervisor_->aggregator()) floor = gain_compare::spectrum_floor_db(aggregator->spectrum);
        CompareEnv env = compare_env();
        bool publish = false;
        compare_.apply(action, request, env, monotonic(), floor, publish);
    } else if (action == "eye") {
        std::string body;
        const Aggregator* aggregator = supervisor_ ? supervisor_->aggregator() : nullptr;
        std::map<int, std::pair<long, json>> eyes;
        if (aggregator) eyes = aggregator->eye;
        eye_pattern_.apply(request, eye_env(true), eyes, &body);
        if (!body.empty()) {
            eye_.push_back({++eye_sequence_, packet(3, body)});
            if (eye_.size() > 64) eye_.pop_front();
        }
    } else if (action == "gain_view") {
        const auto open = request.find("open");
        if (open == request.end() || !open->is_boolean()) throw std::runtime_error("Invalid gain monitor request");
        gain_view_ = open->get<bool>();
    } else if (tuner_request(action, request)) {
        // done
    } else if (profile_request(action, request)) {
        // done
    } else if (connection_request(action, request)) {
        // done
    } else if (reception_request(action, request)) {
        // done
    } else if (audio_request(action, request)) {
        // done
    } else if (notice_request(action, request)) {
        // done
    } else if (cleanup_request(action, request)) {
        // done
    } else if (dqpsk_request(action, request)) {
        // done
    } else if (band_request(action, request)) {
        // done
    } else if (vocoder_request(action, request)) {
        // done
    } else if (web_server_request(action)) {
        // done
    } else if (key_tool_request(action, request)) {
        // done
    } else if (radio_request(action, request)) {
        // done
    } else if (action == "perf") {
        perf_->apply(request);
    } else if (action == "window") {   // the window's process: its CPU use is part of the measurement (the follower gets it too)
        const auto pid = request.find("pid");
        if (pid == request.end() || !pid->is_number_integer() || pid->get<long long>() <= 0) throw std::runtime_error("Invalid window process");
        window_pid_ = static_cast<std::uint32_t>(pid->get<long long>());
    } else if (action == "patrol" || action == "patrol_settings") {
        patrol_request(action, request);
    } else if (action.compare(0, 5, "usage") == 0 && (action.size() == 5 || action[5] == '_')) {
        try {
            if (!usage_session_->apply(action, request)) throw std::runtime_error("Unknown action");
        } catch (const UsageError& e) {
            throw std::runtime_error(e.what());
        }
        if (!usage_session_->message.empty()) { message_ = usage_session_->message; usage_session_->message.clear(); }
    } else if (known_python_action(action) && request.value("open", true) == false) {
        // a window that is closed tells the controller so on every change (usage_report, eye, ...): there is nothing to stop in a feature not ported yet
    } else if (action != "status") {
        if (known_python_action(action) && options_.follower) return true;   // the follower has it
        throw std::runtime_error(known_python_action(action) ? "ネイティブコントローラーでは、まだ使えない操作です: " + action : std::string("Unknown action"));
    }
    error_.clear();
    publish_status();
    return false;
}

void Controller::handle(const json& request) {
    try {
        if (!request.is_object() || !request.contains("action") || !request["action"].is_string()) throw std::runtime_error("Invalid controller request");
        const std::string action = request["action"];
        // the follower sees every request but the stack's own (start / stop / shutdown), before this controller acts: its settings and selection stay the same
        long serial = 0;
        const bool usage_action = (action.compare(0, 5, "usage") == 0 && (action.size() == 5 || action[5] == '_')) || action == "patrol" || action == "patrol_settings" || action == "perf" || action == "gain_view" || action == "iq_capture" || action == "iq_capture_seconds" || action == "iq_trigger" || action == "eye" || action.compare(0, 8, "profile_") == 0 || action == "sdr_detect" || action == "rf_settings" || action.compare(0, 8, "cleanup_") == 0 || action.compare(0, 6, "dqpsk_") == 0 || action.compare(0, 6, "radio_") == 0 || action == "key_tool" || action == "open_recording" || action == "web_server_start" || action == "web_server_stop" || action == "audio_engine" || action == "refresh_audio_engines" || action == "band_manager" || action == "bands_saved" || action == "test_notification" || action == "audio_check" || action == "audio_playback_mode" || action == "audio_speaker" || action == "audio_field" || action == "audio_choice" || action == "audio_listen_reset" || action == "notify" || action == "data_dir" || action == "backend_args" || action == "reception_plan" || action == "dqpsk_settings" || action == "antenna" || action == "bias_tee" || action == "auto_gain_options" || action == "demod" || action == "freq_err" || action == "apply_estimate" || action == "freq_auto" || action.compare(0, 13, "gain_compare_") == 0;   // native: the follower never sees them
        if (options_.follower && !from_follower_ && !usage_action && action != "start" && action != "stop" && action != "shutdown" && action != "status") serial = options_.follower->send(request);
        const bool deferred = apply(request);
        if (deferred && serial) deferred_serial_ = serial;
    } catch (const std::exception& e) {
        if (state_ == "starting") {
            try { stop(); } catch (...) {}
        }
        error_ = utf8_message(e.what());
        publish_status();
    }
}

void Controller::poll() {
    struct After { Controller& c; ~After() { c.compare_tick(); try { c.cleanup_tick(); c.detect_tick(); c.vocoder_tick(); c.radio_tick(); } catch (...) {} } } after{*this};   // the comparison ticks on every pass, also while stopped
    take_follower_status();
    relay_follower();
    rf_probe_tick();
    if (state_ != "running") return;
    try {
        const auto before_network = supervisor_->aggregator() ? supervisor_->aggregator()->rf_network : nlohmann::ordered_json(nullptr);
        supervisor_->poll(0);
        if (!supervisor_->exit_message().empty()) {
            const std::string message = supervisor_->exit_message();
            stop();
            error_ = message;
            Notice stopped;
            stopped.title = "受信が停止しました";
            stopped.body = "受信プロセスが終了しました。画面の詳細を確認してください。";
            stopped.category = "stopped";
            send_notice(stopped);
            message_ = "A process exited.";
            publish_status();
            return;
        }
        if (const Aggregator* aggregator = supervisor_->aggregator()) {   // the frequency estimate of the session
            if (aggregator->rf_network != before_network) {
                if (python_str(pref("rf_mode", "local")) == "server") {
                    message_ = "RFサーバーで配信中です。";
                    if (dqpsk_values()["enabled"].get<bool>()) message_ += " DQPSK解析はIQ配信先のクライアントで行います。";
                }
                publish_status();
            }
            if (!aggregator->freq_error.is_null() && aggregator->freq_error != freq_estimate_) {
                freq_estimate_ = aggregator->freq_error;
                publish_status();
            }
        }
        for (const char kind : std::vector<char>(retry_order_)) {
            bool done = false;
            if (kind == 's' && retry_squelch_) done = supervisor_->set_squelch(*retry_squelch_);
            else if (kind == 'g' && retry_gain_)
                done = retry_gain_->use_hackrf ? supervisor_->set_hackrf_gain(retry_gain_->automatic, retry_gain_->lna, retry_gain_->vga, retry_gain_->amp)
                                               : supervisor_->set_gain(retry_gain_->automatic, retry_gain_->gain, retry_gain_->hardware);
            if (done) clear_retry(kind);
        }
        const auto current = chips();
        const auto backend = std::find_if(current.begin(), current.end(), [](const ChipSource& c) { return c.name == "backend"; });
        const bool stalled = backend != current.end() && backend->state == "STALLED";
        std::string message = message_;
        if (stalled && !stalled_) message = "RF受信処理から応答がありません（プロセスは動作中）。受信を停止して開始し直してください。";
        else if (!stalled && stalled_) message = "Running (" + supervisor_->mode_label() + ").";
        stalled_ = stalled;
        bool changed = message != message_ || current.size() != processes_.size();
        for (std::size_t i = 0; !changed && i < current.size(); ++i)
            if (process_chip(current[i]) != process_chip(processes_[i])) changed = true;
        if (changed) {
            processes_ = current;
            message_ = message;
            publish_status();
        }
        feed_follower_processes(false);
        if (const Aggregator* aggregator = supervisor_->aggregator()) {
            check_watchers(*aggregator, current, monotonic());
            perf_tick(*aggregator, monotonic());
            dqpsk_view_tick(*aggregator, monotonic());
            if (gain_history_.feed(aggregator->gain_state, monotonic()) && gain_view_) publish_status();
            if (const auto body = eye_pattern_.tick(eye_env(false), aggregator->eye)) {   // アイパターン: new eyes and the receiving channels (kind 3)
                eye_.push_back({++eye_sequence_, packet(3, *body)});
                if (eye_.size() > 64) eye_.pop_front();
            }
            {   // 受信信号の記録: the conditional trigger, and the backend's recording reports
                bool changed = iq_capture_.check_trigger(aggregator->channels, monotonic(), iq_env());
                if (iq_capture_.trigger_dirty) { iq_capture_.trigger_dirty = false; changed = true; }
                std::string note;
                if (iq_capture_.tick(aggregator->iq_capture, note)) { changed = true; if (!note.empty()) message_ = note; }
                if (changed) publish_status();
            }
            feed_usage(*aggregator, monotonic());
            const auto bands = load_bands(options_.custom_bands);
            const double first = configured_.channels.empty() ? 0.0 : static_cast<double>(configured_.channels[0].frequency_hz);
            const auto frame = frame_from_aggregator(*aggregator, display_channels(), monotonic() - started_at_, monotonic(), wall_time(), call_stat_verified(bands, first));
            if (frame) {
                receiving_ = std::any_of(frame->cells.begin(), frame->cells.end(), [](const DisplayCell& c) { return c.receiving; });
                cells_receiving_.clear();
                for (std::size_t i = 0; i < frame->cells.size() && i < configured_.channels.size(); ++i) cells_receiving_.emplace_back(configured_.channels[i].slot_id, frame->cells[i].receiving);
                publish_frame(*frame);
                if (playing_.tick(display_channels(), frame->cells, aggregator->spectrum, labels_, monotonic())) publish_status();
                if (!has_data_) {
                    has_data_ = true;
                    publish_status();
                }
            }
        }
        if (python_str(pref("rf_mode", "local")) == "local") patrol_tick(monotonic());
    } catch (const std::exception& e) {
        error_ = utf8_message(e.what());
        publish_status();
    }
}

// A new follower status changes the unported keys; the answer to a request left to the follower carries its error.
void Controller::take_follower_status() {
    if (!options_.follower) return;
    const long count = options_.follower->status_count();
    if (count == follower_seen_) return;
    follower_seen_ = count;
    if (deferred_serial_) {
        const auto status = options_.follower->status();
        if (status && status->contains("serial_ack") && (*status)["serial_ack"].is_number_integer() && (*status)["serial_ack"].get<long>() >= deferred_serial_) {
            deferred_serial_ = 0;
            error_ = status->contains("error") && (*status)["error"].is_string() ? (*status)["error"].get<std::string>() : "";
        }
    }
    publish_status();
}

// The process chips for the follower, whenever they change: name, interpreter, script, pid, state, detail, silent seconds
void Controller::feed_follower_processes(bool force) {
    if (!options_.follower || !supervisor_) return;
    json rows = json::array();
    for (const auto& v : supervisor_->process_views())
        rows.push_back({{"name", v.name}, {"python_executable", v.python_executable}, {"script_name", v.script_name}, {"pid", v.pid ? json(*v.pid) : json(nullptr)},
                        {"state", v.state}, {"detail", v.detail.is_string() ? v.detail : json("")}, {"silent_seconds", v.silent_seconds}});
    const std::string text = rows.dump(-1, ' ', false, json::error_handler_t::replace);
    if (!force && text == last_process_feed_) return;
    last_process_feed_ = text;
    options_.follower->feed_processes(rows);
}

// What the follower asks of the stack's owner (kind 6 calls), and its eye-pattern packets for the window
void Controller::relay_follower() {
    if (!options_.follower) return;
    for (const json& call : options_.follower->take_calls()) {
        const std::string name = call.value("call", "");
        try {
            if (name == "set_band") {   // the patrol moved the follower to another band: the same change here (the follower knows already)
                std::string key;
                const auto& args = call["args"];
                for (std::size_t i = 0; i + 1 < args.size(); ++i) if (args[i] == "--band") key = args[i + 1];
                from_follower_ = true;
                handle(json{{"action", "band"}, {"value", key}});
                from_follower_ = false;
            } else if (!supervisor_) {
                continue;
            } else if (name == "set_auto_gain_options") supervisor_->set_auto_gain_options(call["call_hold"], call["max_gain_db"]);
            else if (name == "set_freq_auto") supervisor_->set_freq_auto(call["enabled"]);
            else if (name == "set_correct_iq") supervisor_->set_correct_iq(call["enabled"]);
            else if (name == "set_eye_channels") supervisor_->set_eye_channels(call["channels"].get<std::vector<double>>(), call["include_idle"]);
            else if (name == "capture_iq") supervisor_->capture_iq(call["path"], call["seconds"]);
        } catch (const std::exception& e) {
            from_follower_ = false;
            error_ = utf8_message(e.what());
            publish_status();
        }
    }
    const auto eye = options_.follower->take_eye_packets();
    if (!eye.empty()) {
        std::lock_guard<std::mutex> lock(publish_mutex_);
        for (const auto& body : eye) {
            eye_.push_back({++eye_sequence_, packet(3, body)});
            if (eye_.size() > 64) eye_.pop_front();
        }
    }
}

void Controller::close() {
    closed_ = true;
    stop();
}

}  // namespace t98
