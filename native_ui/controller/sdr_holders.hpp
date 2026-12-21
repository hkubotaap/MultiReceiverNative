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
// Processes that may already hold the SDR (the C++ twin of core/pipeline/sdr_holders.py find_holders): receiver scripts that open the radio,
// the stack roots that own them, and other SDR programs. The logic works on a process list (pid, parent, name, command line, creation time);
// list_processes() reads the live one with the Win32 API (the command line from the process's PEB). Compared with Python on synthetic lists
// by test_controller_holders.py.
#pragma once
#include <cstdint>
#include <string>
#include <vector>

namespace t98 {

struct Proc {
    std::int64_t pid = 0, ppid = 0;
    std::string name, cmdline;   // UTF-8
    double created = 0;          // seconds since the epoch, 0 when unknown
};

struct Holder {
    Proc root;
    std::vector<Proc> members;
    std::string label, detail;
    bool external = false;
};

std::vector<Holder> find_holders(const std::vector<Proc>& processes, std::int64_t own_pid);
// Other running MultiReceiver Native instances (launcher, controller, window and what runs under them): find_native_instances of the Python
std::vector<Holder> find_native_instances(const std::vector<Proc>& processes, std::int64_t own_pid);
// the same process (PID and start time), not a new one that reused the PID
bool same_process(const Proc* current, const Proc& original);
// Stops each holder's root with its children (taskkill /T /F); returns the holders still running after timeout_seconds
std::vector<Holder> stop_holders(const std::vector<Holder>& holders, double timeout_seconds = 5.0);
std::vector<Proc> list_processes();   // the live process table (a process whose command line cannot be read has an empty one)

}  // namespace t98
