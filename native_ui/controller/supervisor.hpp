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
// The receiver stack's lifecycle (the C++ twin of core/pipeline/stack_supervisor.StackSupervisor and DeferredBackend):
// opens the status and control sockets, starts the services (the RF backend through the planner), folds the status packets into
// the Aggregator, watches the children, sends control messages and stops everything in the supervisor's order.
// Windows only. tests/test_controller_supervisor.py drives it with fake services; the real stack is checked live.
#pragma once
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "aggregator.hpp"
#include "process.hpp"
#include "stack_specs.hpp"
#include "transport.hpp"

namespace t98 {

// What a test may change (all empty/zero in production)
struct SupervisorHooks {
    std::optional<std::vector<StackProcess>> processes;   // replaces the resolved processes (fake services)
    std::optional<std::wstring> rf_program;               // replaces rf_backend.exe
    std::optional<std::wstring> planner_program;           // the program that writes the plan (tests): else native_uiinfplan_plan.exe, or the Python backend with STD_T98_RF_PLANNER=python
    std::vector<std::wstring> rf_program_prefix;          // arguments placed before the program's own (a fake backend script)
    int audio_stop_timeout_ms = 40000;                    // AUDIO_STOP_TIMEOUT
    int backend_stop_timeout_ms = 10000;
    double stall_seconds = 5.0;                           // STALL_SECONDS
    std::optional<std::string> status_socket, control_socket;   // fixed endpoints (else the plan's)
};

class Supervisor {
public:
    Supervisor(StackOptions options, SupervisorHooks hooks = {});
    ~Supervisor();
    // resolve + start: false (reason in *error) when something cannot be set up
    bool start(std::string* error = nullptr);
    // drain the status socket for up to timeout_ms and check the children once; true when the shown state changed
    bool poll(int timeout_ms = 100);
    void stop();

    // called with every status packet (the raw bytes) before it is folded in: the Python follower is fed through it
    void set_packet_sink(std::function<void(const std::string&)> sink) { packet_sink_ = std::move(sink); }
    Aggregator& aggregator() { return aggregator_; }
    const Aggregator& aggregator_const() const { return aggregator_; }
    const std::string& exit_message() const { return exit_message_; }   // empty until a child exits
    int exit_code() const { return exit_code_; }
    bool started() const { return started_; }
    std::map<std::string, unsigned long> process_pids() const;
    const StackPlan& plan() const { return plan_; }
    std::string process_log_tail(const std::string& name, int lines = 8);

    // control messages to the RF backend (false when it has not connected yet or there is no backend)
    bool set_squelch(double threshold_db);
    bool set_gain(bool automatic, double gain_db, bool hardware_agc = true);
    bool set_auto_gain_options(bool call_hold, double max_gain_db);
    bool set_call_channels(const std::vector<double>& frequencies, bool only);
    bool set_eye_channels(const std::vector<double>& channels, bool include_idle = false);
    bool set_hackrf_gain(bool automatic, double lna, double vga, bool amp);
    bool set_correct_iq(bool enabled);
    bool set_freq_auto(bool enabled);
    bool capture_iq(const std::string& path, double seconds);
    // retunes the running backend; backend_args replace the recorded ones on success and the old band's channel state is dropped
    bool set_band(double center_hz, long long num_channels, const std::vector<std::string>& backend_args);

private:
    struct Managed;   // one child: a direct process, or the RF backend behind its planner
    bool send(const std::optional<std::string>& packet);
    bool check_stalls(double now);

    StackOptions options_;
    SupervisorHooks hooks_;
    StackPlan plan_;
    Aggregator aggregator_;
    std::function<void(const std::string&)> packet_sink_;
    std::unique_ptr<MessageReceiver> receiver_;
    std::unique_ptr<PushServer> control_;
    std::vector<std::pair<std::string, std::unique_ptr<Managed>>> processes_;
    std::map<std::string, double> last_report_;
    std::string exit_message_, marker_dir_;
    int exit_code_ = 0;
    bool started_ = false;
};

}  // namespace t98
