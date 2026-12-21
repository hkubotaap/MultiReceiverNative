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
// The native controller: the C++ twin of core/ui/controller.py Controller for the receive path. It owns the settings (config/settings.json, the
// profile, audio_settings.json), the stack supervisor, the status the window reads and the display snapshot, and applies the window's requests.
// Requests the native controller does not have yet are refused with a message; stages 4 and 5 add them. Single threaded: the owner loop calls
// handle() and poll(); controller_server.* runs the sockets. test_controller_app.py drives it with the same request lists as the Python controller.
#pragma once
#include "radio_service.hpp"
#include "process.hpp"
#include "sdr_detect.hpp"
#include <atomic>
#include <mutex>
#include <thread>
#include "data_cleanup.hpp"
#include <deque>
#include <functional>
#include <mutex>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "audio_settings.hpp"
#include "follower_link.hpp"
#include "frame.hpp"
#include "playing_levels.hpp"
#include "reception_plan.hpp"
#include "preferences.hpp"
#include "stack_specs.hpp"
#include "status_core.hpp"
#include "supervisor.hpp"
#include "compare_session.hpp"
#include "eye_pattern.hpp"
#include "gain_history.hpp"
#include "iq_capture.hpp"
#include "patrol.hpp"
#include "perf_session.hpp"
#include "usage_feed.hpp"
#include "watchers.hpp"
#include "usage_session.hpp"

namespace t98 {

// What the controller needs of the stack. The production one wraps Supervisor; tests use a recording fake.
class StackPort {
public:
    virtual ~StackPort() = default;
    virtual bool start(std::string* error) = 0;
    virtual void poll(int timeout_ms) = 0;
    virtual void stop() = 0;
    virtual const std::string& exit_message() const = 0;
    virtual std::vector<ProcessView> process_views() const = 0;
    virtual const Aggregator* aggregator() const = 0;
    virtual const std::vector<std::string>& backend_args() const = 0;
    virtual std::string mode_label() const { return "full-stack"; }
    virtual bool set_squelch(double) = 0;
    virtual bool set_gain(bool automatic, double gain_db, bool hardware_agc) = 0;
    virtual bool set_hackrf_gain(bool automatic, double lna, double vga, bool amp) = 0;
    virtual bool set_call_channels(const std::vector<double>& frequencies, bool only) = 0;
    virtual bool set_band(double center_hz, long long num_channels, const std::vector<std::string>& backend_args) = 0;
    // the controls only the follower's features use; false when the stack cannot take them
    virtual bool set_auto_gain_options(bool, double) { return false; }
    virtual bool set_freq_auto(bool) { return false; }
    virtual bool set_correct_iq(bool) { return false; }
    virtual bool set_eye_channels(const std::vector<double>&, bool) { return false; }
    virtual bool capture_iq(const std::string&, double) { return false; }
    virtual void set_packet_sink(std::function<void(const std::string&)>) {}
};

std::unique_ptr<StackPort> make_supervisor_port(const StackOptions& options, const SupervisorHooks& hooks);

struct ControllerOptions {
    std::string app_root;            // the folder holding the Python app (app/)
    std::string distribution_root;   // the folder holding config/ and data/
    std::string profile_directory;   // where the profiles live
    std::string settings_path;       // config/settings.json
    std::string audio_path;          // audio_settings.json ("" = data/audio_settings.json)
    std::string custom_bands;        // custom_bands.json ("" = none)
    std::string service_python;      // interpreter for the Python services ("" = the search)
    bool memory_preferences = false;
    std::function<DetectResult()> detect_hook;   // tests: the SDR detection (default: sdrio.dll)
    std::function<nlohmann::ordered_json()> vocoder_hook;   // tests: the engine catalog (default: tools/vocoder_catalog.py)
    std::function<void(const std::string&, const std::string&)> key_tool_hook;   // tests: (what would be done, the data folder) instead of starting tools
    std::vector<std::string> radio_service_command;   // tests: the helper to start instead of tools/radio_bench_service.py (program, arguments...)
    std::vector<std::pair<std::string, std::string>> radio_service_environment;
    bool detect_sync = false;                    // tests: run the detection in the request
    bool fake_recycle = false;       // tests: the data cleanup deletes instead of using the recycle bin
    bool sleep_supported = true;
    std::function<std::unique_ptr<StackPort>(const StackOptions&)> factory;   // default: the Supervisor
    std::shared_ptr<FollowerPort> follower;                                   // the Python follower for the features not ported yet (none: refuse them)
    std::function<bool()> has_holders;                                        // another process holds the SDR; default: none (see sdr_holders)
};

class Controller {
public:
    explicit Controller(ControllerOptions options);
    ~Controller();

    // The run loop's handling of one request: apply, then publish; an exception becomes the status error (and a failed start stops).
    void handle(const nlohmann::json& request);
    // One tick of the owner loop (Controller._poll): the supervisor, retried controls, process chips, frames.
    void poll();
    void close();

    bool closed() const { return closed_; }
    const std::string& token() const { return token_; }
    // the packets the clients receive (kind byte + payload behind a little-endian length) and how often each changed; safe from other threads
    struct Published {
        std::string status, snapshot;
        long status_sequence = 0, snapshot_sequence = 0;
        std::deque<std::pair<long, std::string>> eye;   // (sequence, packet) of the newest eye-pattern packets
    };
    Published published() const;
    nlohmann::json status() const { return nlohmann::json::parse(build_status().dump()); }   // the status the next publish would send

    // for tests
    const std::string& state() const { return state_; }
    const std::string& error() const { return error_; }

private:
    bool apply(const nlohmann::json& request);   // true when the request was left to the follower
    void configure();
    void start();
    void launch_rf_stack();
    void rf_probe_start();
    void rf_probe_tick();
    struct RfProbe {
        std::mutex mutex;
        bool ready = false;
        nlohmann::json metadata;
        std::string wire_metadata;
        std::string error;
    };
    std::shared_ptr<RfProbe> rf_probe_;
    std::string remote_profile_, remote_format_, remote_metadata_;
    double rf_probe_started_ = 0;
    void stop();
    void finish_start();
    bool switch_band_live();
    void send_call_channels();
    std::pair<std::vector<std::int64_t>, bool> call_channels() const;
    nlohmann::ordered_json build_status() const;
    void take_follower_status();
    void relay_follower();
    void feed_follower_processes(bool force);
    std::string last_process_feed_;
    std::deque<std::pair<long, std::string>> eye_;
    long eye_sequence_ = 0;
    bool from_follower_ = false;   // the request being applied came from the follower: it already knows
    void publish_status();
    void publish_idle();
    void publish_frame(const DisplayFrame& frame);
    std::vector<ChipSource> chips() const;
    std::vector<DisplayChannel> display_channels() const;
    nlohmann::json pref(const std::string& name, const nlohmann::json& fallback) const;
    std::tuple<bool, bool, bool> reception_signature() const;
    Resolved band_reception() const;   // what the profile and the band ask of this reception (4FSK, DQPSK, IQ)
    // チューナー (stage 4i-1)
    nlohmann::json sdr_settings_ = nlohmann::json::object();   // the profile's raw [sdr] table
    std::optional<double> freq_err_;                            // the profile's freq_err_offset
    nlohmann::json freq_estimate_ = nullptr;                    // freq_error of the running session
    std::string estimate_band_;
    std::string calibration_path() const;
    void require_profile(bool stopped = false) const;
    nlohmann::ordered_json tuner_option(const std::string& name) const;
    double freq_scale(const std::string& band) const;
    std::string estimate_text() const;
    nlohmann::ordered_json tuner_status() const;
    std::string remember_calibration(const nlohmann::json& value) const;
    void save_auto_correction();
    bool tuner_request(const std::string& action, const nlohmann::json& request);
  public:
    void set_estimate_for_test(const nlohmann::json& estimate) { freq_estimate_ = estimate; estimate_band_ = band_; }
  private:
    // プロファイルの道具 (stage 4i-2): the profile files
    void select_profile(const std::string& path);
    bool profile_request(const std::string& action, const nlohmann::json& request);
    bool reception_request(const std::string& action, const nlohmann::json& request);
    // プロファイルの道具の表示 (stage 4i-6): the profile_tools status key and the SDR detection
    nlohmann::json profile_tools_status() const;
    void detect_start(const std::string& purpose);
    void detect_tick();
    nlohmann::json sdr_detect_ = {{"running", false}, {"purpose", ""}, {"devices", nlohmann::json::array()}, {"error", ""}, {"note", ""}};
    std::mutex detect_mutex_;
    std::optional<std::pair<std::string, DetectResult>> detect_result_;
    std::thread detect_thread_;
    mutable nlohmann::json preview_cache_, reception_cache_;
    mutable std::string preview_key_, reception_key_, managed_key_;
    mutable bool managed_ = false;
    // ラジオベンチ (stage 5 prep)
    nlohmann::ordered_json radio_values() const;
    bool radio_start_service();
    nlohmann::ordered_json radio_call(nlohmann::ordered_json request, nlohmann::ordered_json* reply = nullptr);
    void radio_tick();
    void radio_refresh();
    std::string radio_values_sent_;
public:
    void radio_wait_for_test();   // tests: take the helper's device lists (they arrive after the request)
private:
    bool radio_request(const std::string& action, const nlohmann::json& request);
    std::unique_ptr<RadioService> radio_;
    nlohmann::ordered_json radio_status_ = {{"open", false}};
    // 記録確認ツールの起動 (stage 5 prep)
    std::unique_ptr<Child> key_tool_process(const std::string& data_dir, const std::vector<std::wstring>& arguments);
    bool key_tool_starting(const std::string& data_dir);
    bool start_background_key_tool();
    bool key_tool_request(const std::string& action, const nlohmann::json& request);
    bool web_server_request(const std::string& action);
    nlohmann::ordered_json web_server_status() const;
    std::unique_ptr<Child> web_server_;
    std::map<std::string, std::pair<std::unique_ptr<Child>, double>> key_tools_;
    std::vector<std::unique_ptr<Child>> anatomy_windows_;
    // 音声エンジンの一覧 (stage 5 prep)
public:
    static nlohmann::ordered_json default_vocoders_for_test() { return default_vocoders(); }
private:
    static nlohmann::ordered_json default_vocoders();
    void vocoder_refresh();
    void vocoder_tick();
    bool vocoder_request(const std::string& action, const nlohmann::json& request);
    mutable std::mutex vocoder_mutex_;
    nlohmann::ordered_json vocoders_ = default_vocoders(), vocoders_error_ = nullptr;
    bool vocoders_loading_ = false, vocoder_dirty_ = false;
    std::thread vocoder_thread_;
    // 帯域の管理 (stage 4i-8)
    std::string bands_path() const;
    nlohmann::ordered_json band_manager_status() const;
    bool band_request(const std::string& action, const nlohmann::json& request);
    bool band_manager_open_ = false;
    // データ解析 (stage 4i-7)
    nlohmann::ordered_json dqpsk_view_status() const;
    void dqpsk_view_tick(const Aggregator& aggregator, double now);
    bool dqpsk_request(const std::string& action, const nlohmann::json& request);
    bool dqpsk_view_open_ = false;
    std::optional<std::pair<std::string, nlohmann::ordered_json>> dqpsk_session_;   // (folder, metadata state) of a loaded session
    std::vector<nlohmann::ordered_json> dqpsk_events_;
    int dqpsk_message_ = -1;
    std::vector<std::pair<nlohmann::json, nlohmann::ordered_json>> dqpsk_states_;   // the live receiver states last published
    double dqpsk_published_ = 0;
    // データ整理 (stage 4i-5)
    cleanup::Layout cleanup_layout() const;
    std::pair<bool, cleanup::Policy> cleanup_policy() const;
    bool cleanup_start(const cleanup::Selection& plan, bool automatic);
    void cleanup_tick();
    void cleanup_refresh();
    nlohmann::ordered_json cleanup_status() const;
    bool cleanup_request(const std::string& action, const nlohmann::json& request);
    bool cleanup_open_ = false;
    std::shared_ptr<cleanup::Inventory> cleanup_inventory_;
    std::string cleanup_message_;
    std::atomic<bool> cleanup_busy_{false};
    std::mutex cleanup_mutex_;
    std::optional<cleanup::Result> cleanup_result_;
    double cleanup_next_ = 0;
    std::thread cleanup_thread_;
    // 音声・録音の設定 (stage 4j-1)
    nlohmann::ordered_json audio_status() const;
    bool audio_request(const std::string& action, const nlohmann::json& request);
    bool notice_request(const std::string& action, const nlohmann::json& request);
    void notify(const Notice& notice);
    nlohmann::ordered_json notices_ = nlohmann::ordered_json::array();   // [{id, title, body, slot, desktop, sound, sound_kind, sound_file}], newest last
    long notice_id_ = 0;
    mutable std::map<std::int64_t, std::pair<std::string, std::string>> plan_info_;   // PLAN_BY_FREQUENCY: frequency -> (display, block)
    mutable std::string plan_info_key_;
    // RF接続・データ受信 (stage 4i-3)
    nlohmann::ordered_json rf_values() const;
    nlohmann::ordered_json rf_status() const;
    nlohmann::ordered_json dqpsk_values() const;
    bool connection_request(const std::string& action, const nlohmann::json& request);
    // ゲイン比較 (stage 4h-4)
    CompareSession compare_;
    CompareEnv compare_env();
    void compare_tick();
    // アイパターン (stage 4h-3)
    EyePattern eye_pattern_;
    std::vector<std::pair<int, bool>> cells_receiving_;   // (slot, receiving) of the newest frame
    EyeEnv eye_env(bool with_labels) const;
    // 受信信号の記録 (stage 4h-2)
    IqCapture iq_capture_;
    IqEnv iq_env() const;

    ControllerOptions options_;
    std::unique_ptr<Preferences> preferences_;
    std::unique_ptr<AudioSettingsFile> audio_;
    std::unique_ptr<StackPort> supervisor_;
    std::string token_;
    bool closed_ = false;

    std::string state_ = "stopped", error_, message_ = "Stopped.", profile_, band_;
    ConfiguredState configured_;
    std::vector<ProfileEntry> profiles_;
    std::vector<std::pair<int, std::int64_t>> slot_frequency_;
    std::map<int, std::string> labels_;   // channel_labels of slot_frequency_ (the status bar names the playing channels)
    PlayingLevels playing_;
    // 利用監視 (stage 4d): the monitor, its window state, and what it is fed with
    std::string usage_folder_;                      // a throw-away data folder while the preferences are in memory (tests, demo)
    std::unique_ptr<UsageRecorder> usage_;
    std::unique_ptr<UsageSession> usage_session_;
    DqpskActivity dqpsk_activity_;
    ChannelLevels usage_levels_;
    nlohmann::json usage_status_ = nullptr;        // the `usage` status value as of the last publish
    void feed_usage(const Aggregator& aggregator, double now);
    // ゲインの動き (stage 4h-1)
    GainHistory gain_history_;
    bool gain_view_ = false;
    // 処理状況モニタ (stage 4g)
    perf::CpuSampler cpu_sampler_;
    std::unique_ptr<PerfSession> perf_;
    std::uint32_t window_pid_ = 0;   // the window's process (its CPU use is measured too)
    void perf_tick(const Aggregator& aggregator, double now);
    // 帯域の巡回 (stage 4f)
    BandPatrol patrol_;
    bool receiving_ = false;   // any channel receiving in the newest frame (the patrol holds on a call)
    bool patrol_on() const;
    void patrol_tick(double now);
    void patrol_request(const std::string& action, const nlohmann::json& request);
  public:
    void patrol_tick_for_test(double offset_sec);
    void compare_tick_for_test(double offset_sec);   // a comparison tick `offset_sec` after now   // a patrol tick `offset_sec` after now (tests: the clock is real)
  private:
    // 通知 (stage 4e): call-start notices and the receive-health alerts; the notice queue stays the follower's
    CallWatch call_watch_;
    HealthWatch health_watch_;
    double audio_read_at_ = 0.0;
    void check_watchers(const Aggregator& aggregator, const std::vector<ChipSource>& chips, double now);
    void send_notice(const Notice& notice);
    std::vector<UsageColumn> usage_columns() const;
    double gain_ = 0, squelch_ = 0;
    bool auto_gain_ = true, hardware_agc_ = false, has_data_ = false, stalled_ = false;
    nlohmann::json hackrf_ = nullptr;
    std::vector<ChipSource> processes_;
    // controls the backend has not accepted yet (Controller._retry): one gain entry (soft or HackRF) and the squelch
    struct GainRetry { bool automatic = false, hardware = false, use_hackrf = false, amp = false; double gain = 0, lna = 0, vga = 0; };
    std::optional<GainRetry> retry_gain_;
    std::optional<double> retry_squelch_;
    std::vector<char> retry_order_;   // dict order of Controller._retry: 'g' gain, 's' squelch
    void set_retry(char kind);
    void clear_retry(char kind);
    std::optional<nlohmann::json> session_config_;
    std::optional<std::tuple<bool, bool, bool>> session_signature_;
    long deferred_serial_ = 0, follower_seen_ = 0;   // the unported request awaiting the follower's answer; the follower statuses merged so far
    double started_at_ = 0;
    mutable std::mutex publish_mutex_;
    std::string status_bytes_, snapshot_bytes_;
    long status_sequence_ = 0, snapshot_sequence_ = 0;
    struct Power;
    std::unique_ptr<Power> power_;
};

}  // namespace t98
