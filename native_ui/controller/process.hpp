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
// Starting, watching and stopping the stack's child processes (the C++ twin of stack_supervisor._spawn_process,
// _terminate_processes, _write_pid_file and core/pipeline/child_job.py). Windows only.
#pragma once
#include <memory>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace t98 {

enum class Priority { Normal, AboveNormal, High };

struct SpawnSpec {
    std::string name;                                             // names the captured log: std-t98-<name>-xxxxxxxx.log
    std::wstring program;                                         // the executable
    std::vector<std::wstring> args;                               // after the program (a script path first for python)
    std::vector<std::pair<std::wstring, std::wstring>> environment;   // added to / replacing the inherited environment
    std::wstring working_dir;
    Priority priority = Priority::Normal;
    bool passthrough_output = false;                              // keep the parent's console and handles (debug)
};

// subprocess.list2cmdline: the command line CPython builds from an argument list
std::wstring list2cmdline(const std::vector<std::wstring>& args);

class Child {
public:
    // CPython's Popen with the supervisor's choices: PYTHONUNBUFFERED=1, output to a temporary log, no console window,
    // the priority class, and membership of the kill-on-close job. nullptr (reason in *error) when it cannot start.
    static std::unique_ptr<Child> spawn(const SpawnSpec& spec, std::string* error = nullptr);
    ~Child();
    unsigned long pid() const;
    std::optional<int> poll();                       // the exit code once it ended
    bool terminate();                                // TerminateProcess(handle, 1), as Popen.terminate on Windows
    bool kill();
    std::optional<int> wait(int timeout_ms);         // nothing on timeout
    std::wstring log_path() const;
    std::string log_tail(int max_lines = 8);         // stack_supervisor._tail_log: the last non-empty lines
private:
    Child() = default;
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

// stack_supervisor._terminate_processes: terminate every live child, wait 5 s each, terminate again, then kill
void terminate_all(const std::vector<Child*>& children);

// {"name": pid, ...} as json.dumps writes it (std-t98-pids.json)
bool write_pid_file(const std::wstring& path, const std::vector<std::pair<std::string, unsigned long>>& processes);

}  // namespace t98
