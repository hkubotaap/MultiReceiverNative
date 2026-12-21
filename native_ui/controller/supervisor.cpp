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
#include "supervisor.hpp"

#include "housekeeping.hpp"

#include <windows.h>

#include <algorithm>
#include <chrono>
#include <fstream>
#include <functional>

#include "control_packets.hpp"

namespace t98 {
namespace {

std::wstring wide(const std::string& s) {
    if (s.empty()) return L"";
    const int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    std::wstring out(static_cast<std::size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), &out[0], n);
    return out;
}

std::string narrow(const std::wstring& s) {
    if (s.empty()) return "";
    const int n = WideCharToMultiByte(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0, nullptr, nullptr);
    std::string out(static_cast<std::size_t>(n), '\0');
    WideCharToMultiByte(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), &out[0], n, nullptr, nullptr);
    return out;
}

double monotonic() { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); }
double wall_clock() { return std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count(); }

Priority priority_of(const std::string& name) {   // PRIORITY_CLASS_NAMES: only the real roles
    return name == "backend" ? Priority::High : name == "audio" ? Priority::AboveNormal : Priority::Normal;
}

SpawnSpec spawn_spec(const StackProcess& p, const std::string& name) {
    SpawnSpec spec;
    spec.name = name;
    spec.program = p.python_executable;
    if (!p.native) spec.args.push_back(p.script_path);
    for (const auto& a : p.args) spec.args.push_back(wide(a));
    for (const auto& e : p.environment) spec.environment.emplace_back(wide(e.first), wide(e.second));
    const std::wstring& script = p.script_path;
    const auto at = script.find_last_of(L"\\/");
    spec.working_dir = at == std::wstring::npos ? L"" : script.substr(0, at);
    spec.priority = priority_of(p.name);
    return spec;
}

bool has_arg(const std::vector<std::string>& args, const std::string& value) { return std::find(args.begin(), args.end(), value) != args.end(); }

// the arguments rf_backend.exe takes from the backend's: the control socket and, for a graceful stop, the stop file
std::vector<std::string> control_arguments(const std::vector<std::string>& args) {
    std::vector<std::string> found;
    for (std::size_t i = 0; i + 1 < args.size(); ++i)
        if (args[i] == "--control-socket") { found.push_back("--control-socket"); found.push_back(args[i + 1]); break; }
    for (std::size_t i = 0; i + 1 < args.size(); ++i)
        if (args[i] == "--rf-stop-file") { found.push_back("--stop-file"); found.push_back(args[i + 1]); break; }
    return found;
}

constexpr int kPlanNotUsed = 3;

}  // namespace

// ------------------------------------------------------------------------------------------------ one child
struct Supervisor::Managed {
    StackProcess spec;
    std::string name;
    std::unique_ptr<Child> child;      // the direct child, or the real backend once the plan is in
    std::unique_ptr<Child> planner;    // the DeferredBackend's planner run
    std::wstring program, plan_path;   // rf_backend.exe and the plan the planner writes
    std::wstring running_program, running_script;
    std::vector<std::wstring> program_prefix;
    std::string status_socket;
    std::optional<int> failure;
    bool deferred = false, terminated = false, native_required = false;
    std::function<void(Managed&)> on_started;
    std::function<std::optional<std::wstring>(std::string*)> fallback_python;
    std::string startup_error;

    unsigned long pid() const { return child ? child->pid() : planner ? planner->pid() : 0; }

    void describe(ProcessView& view) const {
        view.pid = static_cast<int>(pid());
        view.python_executable = narrow(running_program.empty() ? spec.python_executable : running_program);
        const auto& script = running_script.empty() ? spec.script_path : running_script;
        const auto at = script.find_last_of(L"\\/");
        view.script_name = narrow(at == std::wstring::npos ? script : script.substr(at + 1));
    }

    Child* live() { return child ? child.get() : planner.get(); }

    // DeferredBackend.poll: the planner first, then the program (or the Python backend when the plan says "not covered")
    std::optional<int> poll() {
        if (deferred && !child && !failure) {
            const auto code = planner->poll();
            if (!code) return std::nullopt;
            start_real(*code);
        }
        if (deferred && !child) return failure;
        return child->poll();
    }

    void start_real(int planner_code) {
        if (planner_code == 0) {
            SpawnSpec launch;
            launch.name = "backend";
            launch.program = program;
            launch.args = program_prefix;
            for (const wchar_t* a : {L"--plan", plan_path.c_str(), L"--delete-plan"}) launch.args.push_back(a);
            const auto replay = std::find(spec.args.begin(), spec.args.end(), "--replay");
            if (replay != spec.args.end() && replay + 1 != spec.args.end()) {
                launch.args.push_back(L"--replay"); launch.args.push_back(wide(*(replay + 1)));
                launch.args.push_back(L"--realtime-replay");
            } else launch.args.push_back(L"--radio");
            launch.args.push_back(L"--status-socket");
            launch.args.push_back(wide(status_socket));
            for (const auto& a : control_arguments(this->spec.args)) launch.args.push_back(wide(a));
            launch.priority = Priority::High;
            const std::wstring& python = this->spec.python_executable;
            const auto at = python.find_last_of(L"\\/");
            const std::wstring library = (at == std::wstring::npos ? L"" : python.substr(0, at)) + L"\\Library\\bin";   // FFTW, librtlsdr
            for (const auto& e : this->spec.environment) launch.environment.emplace_back(wide(e.first), wide(e.second));
            wchar_t path[32768];
            const DWORD n = GetEnvironmentVariableW(L"PATH", path, 32768);
            launch.environment.emplace_back(L"PATH", library + L";" + std::wstring(path, n));
            child = Child::spawn(launch, nullptr);
            if (!child) { failure = 1; return; }
            running_program = running_script = launch.program;
        } else if (planner_code == kPlanNotUsed && !native_required) {
            // Unsupported profile settings are known only after planning. Probe a Python fallback only now.
            if (fallback_python) {
                std::string searched;
                const auto python = fallback_python(&searched);
                if (!python) { startup_error = "Could not find a Python interpreter for RF backend. " + searched; failure = 1; return; }
                spec.python_executable = *python;
            }
            child = Child::spawn(spawn_spec(spec, "backend"), nullptr);
            if (!child) { failure = 1; return; }
            running_program = spec.python_executable;
            running_script = spec.script_path;
        } else {
            failure = planner_code;
            return;
        }
        if (on_started) on_started(*this);
    }

    void terminate() {
        if (Child* c = live()) c->terminate();
        if (deferred && !failure && !child) failure = 0;   // nothing to start after this
        if (deferred && !plan_path.empty()) DeleteFileW(plan_path.c_str());
    }

    std::optional<int> wait(int timeout_ms) { return live()->wait(timeout_ms); }
    std::string log_tail(int lines) {
        if (!startup_error.empty()) return startup_error;
        if (Child* c = child ? child.get() : planner.get()) return c->log_tail(lines);
        return "";
    }
};

Supervisor::Supervisor(StackOptions options, SupervisorHooks hooks) : options_(std::move(options)), hooks_(std::move(hooks)) {}
Supervisor::~Supervisor() { if (started_) stop(); }

std::map<std::string, unsigned long> Supervisor::process_pids() const {
    std::map<std::string, unsigned long> out;
    for (const auto& item : processes_) out[item.first] = item.second->pid();
    return out;
}

std::string Supervisor::process_log_tail(const std::string& name, int lines) {
    for (auto& item : processes_)
        if (item.first == name) return item.second->log_tail(lines);
    return "";
}

bool Supervisor::start(std::string* error) {
    auto fail = [&](const std::string& why) { if (error) *error = why; return false; };
    if (started_) return true;
    auto plan = resolve_stack(options_, error);
    if (!plan) return false;
    plan_ = std::move(*plan);
    if (hooks_.processes) plan_.processes = *hooks_.processes;
    if (hooks_.status_socket) plan_.status_socket = *hooks_.status_socket;
    if (hooks_.control_socket) plan_.control_socket = *hooks_.control_socket;

    // the stop file the audio service (and, with DQPSK data, the backend) watches for a graceful stop
    wchar_t temp[MAX_PATH + 1];
    const DWORD n = GetTempPathW(MAX_PATH, temp);
    marker_dir_ = std::string();
    {
        std::wstring dir = std::wstring(temp, n) + L"std-t98-audio-stop-" + std::to_wstring(GetCurrentProcessId()) + L"-" + std::to_wstring(GetTickCount64());
        CreateDirectoryW(dir.c_str(), nullptr);
        int size = WideCharToMultiByte(CP_UTF8, 0, dir.c_str(), -1, nullptr, 0, nullptr, nullptr);
        marker_dir_.resize(static_cast<std::size_t>(size - 1));
        WideCharToMultiByte(CP_UTF8, 0, dir.c_str(), -1, &marker_dir_[0], size, nullptr, nullptr);
    }
    const std::string marker = marker_dir_ + "\\stop";
    apply_start(options_, plan_, marker);

    std::string transport_error;
    receiver_ = MessageReceiver::open(plan_.status_socket, &transport_error);
    if (!receiver_) return fail(transport_error);
    if (!plan_.control_socket.empty()) {
        control_ = PushServer::open(plan_.control_socket, &transport_error);
        if (!control_) { receiver_.reset(); return fail(transport_error); }
    }

    std::vector<ProcessView> views;
    for (const auto& p : plan_.processes) {
        ProcessView view;
        view.name = p.name;
        view.python_executable = narrow(p.python_executable);
        const auto at = p.script_path.find_last_of(L"\\/");
        const std::wstring script = at == std::wstring::npos ? p.script_path : p.script_path.substr(at + 1);
        view.script_name = narrow(script);
        views.push_back(view);
    }
    aggregator_.set_process_views(views);

    for (const auto& p : plan_.processes) {
        std::unique_ptr<Managed> managed(new Managed);
        managed->spec = p;
        managed->name = p.name;
        managed->status_socket = plan_.status_socket;
        const auto program = hooks_.rf_program ? hooks_.rf_program : rf_program_path(options_.repo_root);
        managed->native_required = options_.rf_mode != "local";
        const auto script_at = p.script_path.find_last_of(L"\\/");
        const std::wstring script_name = script_at == std::wstring::npos ? p.script_path : p.script_path.substr(script_at + 1);
        const bool excluded = !native_rf_arguments_supported(p.args);
        if (p.name == "backend" && options_.rf_mode != "local" && (excluded || !program ||
            !(hooks_.planner_program ? hooks_.planner_program : planner_program_path(options_.repo_root))))
            return fail("RF接続には対応するCバックエンドとネイティブプランナーが必要です。Pythonへの自動切替は行いません。");
        if (p.name == "backend" && !p.native && ((options_.rf_mode == "local" || options_.rf_mode == "client") && script_name == L"std_t98_30ch_multi_rf_backend.py" ||
                                                      options_.rf_mode == "server" && script_name == L"std_t98_rf_server.py") && !excluded && program) {
            managed->deferred = true;
            managed->fallback_python = [options = options_](std::string* searched) { return resolve_backend_python(options, searched); };
            managed->program = *program;
            managed->program_prefix = hooks_.rf_program_prefix;
            wchar_t plan_name[MAX_PATH + 64];
            const DWORD tn = GetTempPathW(MAX_PATH, plan_name);
            managed->plan_path = std::wstring(plan_name, tn) + L"std-t98-rf-plan-" + std::to_wstring(GetCurrentProcessId()) + L"-" + std::to_wstring(GetTickCount64() & 0xffff) + L".json";
            StackProcess planner = p;
            planner.args.push_back("--write-plan");
            planner.args.push_back(narrow(managed->plan_path));
            SpawnSpec spec = spawn_spec(planner, "backend-plan");   // the planner runs at normal priority
            if (const auto native_planner = hooks_.planner_program ? hooks_.planner_program : planner_program_path(options_.repo_root)) {
                // rfplan_plan.exe builds the plan from the same arguments (C++: no Python, no GNU Radio shim, no radio opened); STD_T98_RF_PLANNER=python keeps the Python one
                spec.program = *native_planner;
                if (!spec.args.empty()) spec.args.erase(spec.args.begin());   // the backend script
                if (script_name == L"std_t98_rf_server.py") spec.args.insert(spec.args.begin(), L"--as-rf-server");   // these are the RF server's arguments
            }
            managed->planner = Child::spawn(spec, error);
            if (!managed->planner) return fail(error && !error->empty() ? *error : "cannot start the backend planner");
            managed->running_program = spec.program;
            managed->running_script = spec.program == p.python_executable ? p.script_path : spec.program;
            Managed* raw = managed.get();
            managed->on_started = [this, raw](Managed& m) {
                for (auto& view : aggregator_.process_views)
                    if (view.name == raw->name) m.describe(view);
                std::vector<std::pair<std::string, unsigned long>> pids;
                for (auto& item : processes_) pids.emplace_back(item.first, item.second->pid());
                wchar_t path[MAX_PATH + 64];
                const DWORD pn = GetTempPathW(MAX_PATH, path);
                write_pid_file(std::wstring(path, pn) + L"std-t98-pids.json", pids);
            };
        } else {
            managed->child = Child::spawn(spawn_spec(p, p.name), error);
            if (!managed->child) return fail(error && !error->empty() ? *error : "cannot start " + p.name);
        }
        for (auto& view : aggregator_.process_views)
            if (view.name == p.name) { managed->describe(view); view.state = "STARTING"; }
        processes_.emplace_back(p.name, std::move(managed));
    }
    {
        std::vector<std::pair<std::string, unsigned long>> pids;
        for (auto& item : processes_) pids.emplace_back(item.first, item.second->pid());
        wchar_t path[MAX_PATH + 64];
        const DWORD pn = GetTempPathW(MAX_PATH, path);
        write_pid_file(std::wstring(path, pn) + L"std-t98-pids.json", pids);
    }
    started_ = true;
    {   // StackSupervisor._start_housekeeping: tidy the old leftovers (.pending calls, %TEMP% files, oversized logs) without delaying the start
        std::string data_dir;
        const auto& args = options_.audio_args;
        for (std::size_t i = 0; i + 1 < args.size(); ++i) if (args[i] == "--record-dir") { data_dir = args[i + 1]; break; }
        housekeeping::tidy_in_background(data_dir);
    }
    return true;
}

bool Supervisor::check_stalls(double now) {
    bool changed = false;
    for (auto& view : aggregator_.process_views) {
        if (view.name != "backend") continue;   // STALL_WATCHED_PROCESSES
        const auto last = last_report_.find(view.name);
        if (last == last_report_.end() || (view.state != "RUNNING" && view.state != "STALLED")) continue;
        const double silent = now - last->second;
        if (silent >= hooks_.stall_seconds) {
            if (view.state != "STALLED" || static_cast<int>(silent) != static_cast<int>(view.silent_seconds)) changed = true;
            view.state = "STALLED";
            view.silent_seconds = silent;
        }
    }
    return changed;
}

bool Supervisor::poll(int timeout_ms) {
    if (!started_) return false;
    bool changed = false;
    auto payload = receiver_->recv(timeout_ms);
    while (payload) {
        if (packet_sink_) packet_sink_(*payload);
        StatusPacket packet;
        if (decode_status_packet(*payload, packet)) {
            const double now = monotonic();
            changed = aggregator_.apply_packet(packet, now, wall_clock()) || changed;
            // any status packet proves the process is far enough to report in
            const std::string name = source_process_name(packet.source);
            if (!name.empty()) last_report_[name] = now;
            changed = aggregator_.note_report(packet.source) || changed;
        }
        payload = receiver_->recv(0);
    }
    changed = check_stalls(monotonic()) || changed;
    for (auto& item : processes_) {
        const auto code = item.second->poll();
        if (!code) continue;
        for (auto& view : aggregator_.process_views)
            if (view.name == item.first) view.state = "EXITED";
        exit_code_ = *code ? *code : 1;
        exit_message_ = item.first + " service exited with status " + std::to_string(*code);
        const std::string tail = item.second->log_tail(8);
        if (!tail.empty()) exit_message_ += "\n" + tail;
        changed = true;
        break;
    }
    return changed;
}

void Supervisor::stop() {
    // drain recordings and patch the WAV headers before the other children are ended: the audio service (and the DQPSK backend)
    // close on the stop file, each with a bounded wait
    if (!marker_dir_.empty()) {
        std::ofstream(marker_dir_ + "\\stop").put('\n');
        for (auto& item : processes_) {
            const bool dqpsk = has_arg(options_.backend_args, "--dqpsk-rtcm");
            if ((item.first == "audio" || (item.first == "backend" && dqpsk)) && !item.second->poll())
                item.second->wait(item.first == "backend" ? hooks_.backend_stop_timeout_ms : hooks_.audio_stop_timeout_ms);
        }
    }
    receiver_.reset();
    control_.reset();
    std::vector<Child*> children;
    for (auto& item : processes_) {
        if (item.second->deferred && !item.second->child && !item.second->failure) item.second->terminate();
        if (Child* c = item.second->child.get()) children.push_back(c);
        else if (Child* p = item.second->planner.get()) children.push_back(p);
    }
    terminate_all(children);
    for (auto& item : processes_)
        if (item.second->deferred && !item.second->plan_path.empty()) DeleteFileW(item.second->plan_path.c_str());
    processes_.clear();
    last_report_.clear();
    started_ = false;
    if (!marker_dir_.empty()) {
        const std::wstring dir = wide(marker_dir_);
        DeleteFileW((dir + L"\\stop").c_str());
        RemoveDirectoryW(dir.c_str());
        marker_dir_.clear();
    }
}

// ------------------------------------------------------------------------------------------------ controls
bool Supervisor::send(const std::optional<std::string>& packet) { return control_ && packet && control_->send(*packet); }

bool Supervisor::set_squelch(double v) { return send(encode_squelch(v)); }
bool Supervisor::set_gain(bool a, double g, bool h) { return send(encode_gain(a, g, h)); }
bool Supervisor::set_auto_gain_options(bool hold, double max_db) { return send(encode_auto_gain(hold, max_db)); }
bool Supervisor::set_call_channels(const std::vector<double>& f, bool only) { return send(encode_call_channels(f, only)); }
bool Supervisor::set_eye_channels(const std::vector<double>& c, bool idle) { return send(encode_eye_channels(c, idle)); }
bool Supervisor::set_hackrf_gain(bool a, double lna, double vga, bool amp) { return send(encode_hackrf_gain(a, lna, vga, amp)); }
bool Supervisor::set_correct_iq(bool e) { return send(encode_correct_iq(e)); }
bool Supervisor::set_freq_auto(bool e) { return send(encode_freq_auto(e)); }

bool Supervisor::capture_iq(const std::string& path, double seconds) {
    if (!control_) return false;
    aggregator_.iq_capture = {{"state", "requested"}, {"path", path}, {"seconds", seconds}};
    return send(encode_iq_capture(seconds, path));
}

bool Supervisor::set_band(double center_hz, long long num_channels, const std::vector<std::string>& backend_args) {
    if (!send(encode_band(center_hz, num_channels))) return false;
    options_.backend_args = backend_args;
    aggregator_.channels.clear();
    aggregator_.freq_error = nullptr;
    aggregator_.unknown_signals.clear();
    return true;
}

}  // namespace t98
