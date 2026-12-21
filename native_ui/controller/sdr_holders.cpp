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
#include "sdr_holders.hpp"

#include <windows.h>
#include <tlhelp32.h>
#include <winternl.h>

#include <algorithm>
#include <cmath>
#include <map>
#include <set>

namespace t98 {

namespace {

const std::vector<std::pair<std::string, std::string>> kSdrScripts = {
    {"std_t98_30ch_multi_rf_backend.py", "RF受信処理"}, {"std_t98_rf_server.py", "RFデータ配信サーバ"}, {"std_t98_channel_scope.py", "チャンネルスコープ"},
    {"std_t98_record_iq.py", "IQ録音ツール"}, {"std_t98_fsk4800_monitor.py", "4800sym/s 4FSKモニタ"}};
const std::vector<std::pair<std::string, std::string>> kStackRoots = {{"std_t98_gui.py", "STD-T98 Multi Receiver"}, {"std_t98_multi_service_launcher.py", "STD-T98 受信（ターミナル版）"}};
const std::vector<std::string> kStackServices = {"std_t98_multi_protocol_service.py", "std_t98_multi_audio_service.py", "std_t98_multi_secret_service.py", "protocol_service_", "audio_service_native.exe", "secret_service_native.exe"};
const std::vector<std::string> kNativeLaunchers = {"run_native_receiver.py", "multireceiver_launcher.exe"};
const std::vector<std::string> kNativeParts = {"native_controller.py", "controller_native.exe", "multireceiver_native.exe"};
const std::map<std::string, std::string> kExternal = {
    {"sdrsharp.exe", "SDR#"}, {"sdrpp.exe", "SDR++"}, {"sdrpp", "SDR++"}, {"gqrx", "Gqrx"}, {"gqrx.exe", "Gqrx"}, {"cubicsdr.exe", "CubicSDR"}, {"cubicsdr", "CubicSDR"},
    {"hdsdr.exe", "HDSDR"}, {"sdruno.exe", "SDRuno"}, {"sdrconsole.exe", "SDR Console"}, {"hackrf_transfer.exe", "hackrf_transfer"}, {"hackrf_transfer", "hackrf_transfer"},
    {"hackrf_sweep.exe", "hackrf_sweep"}, {"hackrf_sweep", "hackrf_sweep"}, {"rtl_tcp.exe", "rtl_tcp"}, {"rtl_tcp", "rtl_tcp"}, {"rtl_fm.exe", "rtl_fm"}, {"rtl_fm", "rtl_fm"},
    {"rtl_sdr.exe", "rtl_sdr"}, {"rtl_sdr", "rtl_sdr"}, {"rtl_power.exe", "rtl_power"}, {"rtl_power", "rtl_power"}, {"soapysdrserver.exe", "SoapyRemote"},
    {"soapysdrserver", "SoapyRemote"}, {"dump1090.exe", "dump1090"}, {"dump1090", "dump1090"}};

std::string lower_ascii(std::string s) {
    for (auto& c : s) if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    return s;
}

bool contains(const std::string& text, const std::string& needle) { return text.find(needle) != std::string::npos; }

// _script_in: the first script of the list that the command line names
const std::pair<std::string, std::string>* script_in(const std::string& cmdline, const std::vector<std::pair<std::string, std::string>>& scripts) {
    std::string lowered = cmdline;
    std::replace(lowered.begin(), lowered.end(), '\\', '/');
    lowered = lower_ascii(lowered);
    for (const auto& entry : scripts) {
        const std::string& script = entry.first;
        if (contains(lowered, "/" + script) || lowered.compare(0, script.size(), script) == 0 || contains(lowered, " " + script) || contains(lowered, "\"" + script)) return &entry;
    }
    return nullptr;
}

bool script_in_names(const std::string& cmdline, const std::vector<std::string>& names) {
    std::vector<std::pair<std::string, std::string>> scripts;
    for (const auto& n : names) scripts.push_back({n, ""});
    return script_in(cmdline, scripts) != nullptr;
}

const std::pair<std::string, std::string>* holds_sdr(const Proc& proc) {
    const auto* script = script_in(proc.cmdline, kSdrScripts);
    if (!script) return nullptr;
    if (script->first == "std_t98_30ch_multi_rf_backend.py" && (contains(proc.cmdline, "--rf-remote") || contains(proc.cmdline, "--replay"))) return nullptr;
    if (script->first == "std_t98_rf_server.py" && contains(proc.cmdline, "--replay")) return nullptr;
    return script;
}

}  // namespace

std::vector<Holder> find_holders(const std::vector<Proc>& processes, std::int64_t own_pid) {
    std::map<std::int64_t, const Proc*> by_pid;
    for (const auto& p : processes) by_pid[p.pid] = &p;
    std::map<std::int64_t, std::vector<const Proc*>> children;
    for (const auto& p : processes) if (p.ppid != p.pid) children[p.ppid].push_back(&p);

    auto ancestors = [&](const Proc* proc) {
        std::vector<const Proc*> out;
        std::set<std::int64_t> seen;
        while (by_pid.count(proc->ppid) && !seen.count(proc->ppid)) {
            seen.insert(proc->ppid);
            const Proc* parent = by_pid[proc->ppid];
            if (parent->created && proc->created && parent->created > proc->created + 1) return out;   // a recycled PID
            proc = parent;
            out.push_back(proc);
        }
        return out;
    };
    auto descendants = [&](const Proc* proc) {
        std::vector<const Proc*> result, stack{proc};
        while (!stack.empty()) {
            const Proc* current = stack.back();
            stack.pop_back();
            for (const Proc* child : children[current->pid]) {
                if (child->created && current->created && child->created + 1 < current->created) continue;
                result.push_back(child);
                stack.push_back(child);
            }
        }
        return result;
    };

    std::set<std::int64_t> protected_pids{own_pid};
    if (by_pid.count(own_pid)) {
        const Proc* own = by_pid[own_pid];
        for (const Proc* p : ancestors(own)) protected_pids.insert(p->pid);
        for (const Proc* p : descendants(own)) protected_pids.insert(p->pid);
    }

    std::vector<std::pair<std::int64_t, Holder>> holders;   // insertion order, keyed by root pid
    auto find_holder = [&](std::int64_t pid) { return std::find_if(holders.begin(), holders.end(), [&](const auto& h) { return h.first == pid; }); };
    for (const auto& proc : processes) {
        if (protected_pids.count(proc.pid)) continue;
        if (const auto* script = holds_sdr(proc)) {
            const Proc* root = &proc;
            for (const Proc* parent : ancestors(&proc)) if (script_in(parent->cmdline, kStackRoots)) { root = parent; break; }
            if (protected_pids.count(root->pid) || find_holder(root->pid) != holders.end()) continue;
            const auto* front = script_in(root->cmdline, kStackRoots);
            Holder holder;
            holder.root = *root;
            holder.label = front ? front->second : script->second;
            holder.detail = script->second + (front ? "を含む受信一式" : "");
            holder.members.push_back(*root);
            for (const Proc* d : descendants(root)) holder.members.push_back(*d);
            if (!front && !by_pid.count(root->ppid)) {
                // its window is gone: the stack's other services were left behind with it and still hold the local IPC ports
                bool any = false;
                for (const auto& other : processes) {
                    if (other.ppid == root->ppid && other.pid != root->pid && !protected_pids.count(other.pid) && script_in_names(other.cmdline, kStackServices)) {
                        holder.members.push_back(other);
                        for (const Proc* d : descendants(&other)) holder.members.push_back(*d);
                        any = true;
                    }
                }
                if (any) holder.detail += "（終了したウィンドウの残り）";
            }
            holders.push_back({root->pid, std::move(holder)});
        } else {
            const auto external = kExternal.find(lower_ascii(proc.name));
            if (external != kExternal.end() && find_holder(proc.pid) == holders.end()) {
                Holder holder;
                holder.root = proc;
                holder.label = external->second;
                holder.detail = "外部のSDRソフト";
                holder.external = true;
                holder.members.push_back(proc);
                for (const Proc* d : descendants(&proc)) holder.members.push_back(*d);
                holders.push_back({proc.pid, std::move(holder)});
            }
        }
    }
    std::vector<Holder> out;
    for (auto& h : holders) out.push_back(std::move(h.second));
    std::stable_sort(out.begin(), out.end(), [](const Holder& a, const Holder& b) { return a.external != b.external ? !a.external : a.root.created < b.root.created; });
    return out;
}

// find_native_instances
std::vector<Holder> find_native_instances(const std::vector<Proc>& processes, std::int64_t own_pid) {
    std::map<std::int64_t, const Proc*> by_pid;
    for (const auto& p : processes) by_pid[p.pid] = &p;
    std::map<std::int64_t, std::vector<const Proc*>> children;
    for (const auto& p : processes) if (p.ppid != p.pid) children[p.ppid].push_back(&p);
    // A recycled PID can look like a parent that started after its child.
    auto parent = [&](const Proc* proc) -> const Proc* {
        const auto it = by_pid.find(proc->ppid);
        if (it == by_pid.end()) return nullptr;
        const Proc* found = it->second;
        return found->created && proc->created && found->created > proc->created + 1 ? nullptr : found;
    };
    auto chain = [&](const Proc* proc) {   // the ancestors, nearest first (_chain)
        std::vector<const Proc*> out;
        std::set<std::int64_t> seen;
        while (proc && !seen.count(proc->pid)) {
            seen.insert(proc->pid);
            proc = parent(proc);
            if (proc) out.push_back(proc);
        }
        return out;
    };
    auto descendants = [&](const Proc* proc) {
        std::vector<const Proc*> result, stack{proc};
        while (!stack.empty()) {
            const Proc* current = stack.back();
            stack.pop_back();
            for (const Proc* child : children[current->pid]) {
                if (child->created && current->created && child->created + 1 < current->created) continue;
                result.push_back(child);
                stack.push_back(child);
            }
        }
        return result;
    };
    std::set<std::int64_t> protected_pids{own_pid};
    if (by_pid.count(own_pid)) {
        const Proc* own = by_pid[own_pid];
        for (const Proc* p : chain(own)) protected_pids.insert(p->pid);
        for (const Proc* p : descendants(own)) protected_pids.insert(p->pid);
    }
    auto is_native = [](const Proc& proc, const std::vector<std::string>& names) {
        std::string lowered = proc.cmdline;
        std::replace(lowered.begin(), lowered.end(), '\\', '/');
        lowered = lower_ascii(lowered);
        for (const auto& name : names)
            if (contains(lowered, "/" + name) || contains(lowered, " " + name) || contains(lowered, "\"" + name) || lowered.compare(0, name.size(), name) == 0) return true;
        return false;
    };
    std::vector<Holder> holders;
    for (const auto& proc : processes) {
        if (protected_pids.count(proc.pid)) continue;
        const bool launcher = is_native(proc, kNativeLaunchers);
        bool orphan = false;
        if (!launcher && is_native(proc, kNativeParts)) {
            orphan = true;
            for (const Proc* p : chain(&proc)) if (is_native(*p, kNativeLaunchers)) { orphan = false; break; }
        }
        if (!launcher && !orphan) continue;
        Holder holder;
        holder.root = proc;
        holder.members.push_back(proc);
        for (const Proc* d : descendants(&proc)) holder.members.push_back(*d);
        bool touches_own = false;
        for (const auto& m : holder.members) if (protected_pids.count(m.pid)) touches_own = true;
        if (touches_own) continue;
        holder.label = "MultiReceiver Native";
        holder.detail = launcher ? "起動済みの受信ウィンドウ" : "ランチャーを失った受信の残り";
        holders.push_back(std::move(holder));
    }
    std::stable_sort(holders.begin(), holders.end(), [](const Holder& a, const Holder& b) { return a.root.created < b.root.created; });
    return holders;
}

bool same_process(const Proc* current, const Proc& original) { return current && (!original.created || std::abs(current->created - original.created) < 1); }

namespace {

std::string utf8(const std::wstring& w) {
    if (w.empty()) return {};
    const int n = WideCharToMultiByte(CP_UTF8, 0, w.data(), static_cast<int>(w.size()), nullptr, 0, nullptr, nullptr);
    std::string out(static_cast<std::size_t>(n), '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.data(), static_cast<int>(w.size()), out.data(), n, nullptr, nullptr);
    return out;
}

typedef LONG(NTAPI* NtQueryInformationProcessFn)(HANDLE, int, PVOID, ULONG, PULONG);

// The command line from the process's PEB (a 64-bit process of the same user); empty when it cannot be read
std::string command_line_of(HANDLE process) {
    static const auto query = reinterpret_cast<NtQueryInformationProcessFn>(GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "NtQueryInformationProcess"));
    if (!query) return {};
    PROCESS_BASIC_INFORMATION info{};
    if (query(process, 0, &info, sizeof info, nullptr) != 0 || !info.PebBaseAddress) return {};
    PEB peb{};
    if (!ReadProcessMemory(process, info.PebBaseAddress, &peb, sizeof peb, nullptr) || !peb.ProcessParameters) return {};
    RTL_USER_PROCESS_PARAMETERS parameters{};
    if (!ReadProcessMemory(process, peb.ProcessParameters, &parameters, sizeof parameters, nullptr)) return {};
    const UNICODE_STRING& line = parameters.CommandLine;
    if (!line.Buffer || line.Length == 0 || line.Length > 65534) return {};
    std::wstring text(line.Length / sizeof(wchar_t), L'\0');
    if (!ReadProcessMemory(process, line.Buffer, text.data(), line.Length, nullptr)) return {};
    return utf8(text);
}

}  // namespace

std::vector<Proc> list_processes() {
    std::vector<Proc> out;
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot == INVALID_HANDLE_VALUE) return out;
    PROCESSENTRY32W entry{};
    entry.dwSize = sizeof entry;
    for (BOOL ok = Process32FirstW(snapshot, &entry); ok; ok = Process32NextW(snapshot, &entry)) {
        Proc proc;
        proc.pid = entry.th32ProcessID;
        proc.ppid = entry.th32ParentProcessID;
        proc.name = utf8(entry.szExeFile);
        if (HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, FALSE, entry.th32ProcessID)) {
            FILETIME created, exited, kernel, user;
            if (GetProcessTimes(process, &created, &exited, &kernel, &user)) {
                const unsigned long long ticks = (static_cast<unsigned long long>(created.dwHighDateTime) << 32) | created.dwLowDateTime;   // 100 ns since 1601
                proc.created = static_cast<double>(ticks) / 1e7 - 11644473600.0;
            }
            proc.cmdline = command_line_of(process);
            CloseHandle(process);
        }
        out.push_back(std::move(proc));
    }
    CloseHandle(snapshot);
    return out;
}

std::vector<Holder> stop_holders(const std::vector<Holder>& holders, double timeout_seconds) {
    for (const auto& holder : holders) {
        const std::wstring command = L"taskkill /PID " + std::to_wstring(holder.root.pid) + L" /T /F";
        std::wstring line = command;
        STARTUPINFOW startup{};
        startup.cb = sizeof startup;
        PROCESS_INFORMATION info{};
        if (CreateProcessW(nullptr, line.data(), nullptr, nullptr, FALSE, CREATE_NO_WINDOW, nullptr, nullptr, &startup, &info)) {
            WaitForSingleObject(info.hProcess, 10000);
            CloseHandle(info.hProcess);
            CloseHandle(info.hThread);
        }
    }
    const ULONGLONG deadline = GetTickCount64() + static_cast<ULONGLONG>(timeout_seconds * 1000);
    std::vector<Holder> remaining = holders;
    while (!remaining.empty() && GetTickCount64() < deadline) {
        Sleep(200);
        const auto table = list_processes();
        std::map<std::int64_t, const Proc*> alive;
        for (const auto& p : table) alive[p.pid] = &p;
        std::vector<Holder> still;
        for (const auto& holder : remaining) {
            for (const auto& member : holder.members) {
                const auto it = alive.find(member.pid);
                if (same_process(it == alive.end() ? nullptr : it->second, member)) { still.push_back(holder); break; }
            }
        }
        remaining = std::move(still);
    }
    return remaining;
}

}  // namespace t98
