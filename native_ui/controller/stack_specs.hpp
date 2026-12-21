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
// What to start for the receiver stack, and how: the C++ twin of StackSupervisor.__init__ / resolve / the specs part of start()
// and of build_process_specs, native_protocol_program, secret_models_present, the interpreter search (core/pipeline/
// stack_supervisor.py). Native-only stacks skip interpreter checks; Python fallback paths keep their import checks. Replayed against the Python
// supervisor's specs (tests/test_controller_specs.py). Windows.
#pragma once
#include <map>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace t98 {

struct StackOptions {
    std::wstring repo_root;                          // the folder holding std_t98_*.py (app/)
    bool services_only = false;
    std::vector<std::string> backend_args, audio_args;
    std::optional<std::wstring> service_python, backend_python;   // overrides (else STD_T98_*_PYTHON, else a search)
    bool no_secret = false;
    std::string rf_mode = "local";                   // local / client / server
    std::string rf_token;
    std::string rf_metadata;                       // client's authenticated metadata; empty outside a remote session
    int channel_count = 30;
};

struct StackProcess {
    std::string name;                                // protocol / secret / audio / backend
    std::wstring python_executable, script_path;     // for a native program both name it
    std::vector<std::string> args;
    std::vector<std::pair<std::string, std::string>> environment;
    bool native = false;
};

struct StackPlan {
    std::vector<StackProcess> processes;
    std::string status_socket, control_socket;       // control is empty without a backend
    bool include_secret = false;
    std::wstring service_python, backend_python;
    std::vector<std::pair<std::string, std::string>> rf_ipc_environment;   // in the order the supervisor lists them
};

// StackSupervisor.__init__'s checks and resolve(): nullopt (reason in *error) where the Python raises
std::optional<StackPlan> resolve_stack(const StackOptions& options, std::string* error = nullptr);

// the specs part of StackSupervisor.start(): the audio service gets --stop-file and --rf-args-json, the backend --rf-stop-file
// when DQPSK data is on; marker is the stop file's path
void apply_start(const StackOptions& options, StackPlan& plan, const std::string& marker);

// json.dumps(list of str): ", " between items, non-ASCII as \uXXXX (the audio service reads its backend arguments from it)
std::string json_dumps_strings(const std::vector<std::string>& values);

// rf_program_path / native_protocol_program, for the supervisor's later steps
std::optional<std::wstring> native_protocol_program(const std::wstring& repo_root);
std::optional<std::wstring> rf_program_path(const std::wstring& repo_root);
std::optional<std::wstring> planner_program_path(const std::wstring& repo_root);
bool native_rf_arguments_supported(const std::vector<std::string>& args);
std::optional<std::wstring> resolve_backend_python(const StackOptions& options, std::string* searched = nullptr);

}  // namespace t98
