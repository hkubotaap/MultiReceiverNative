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
#include "process.hpp"

#include <windows.h>

#include <algorithm>
#include <cwctype>
#include <fstream>
#include <map>
#include <random>

namespace t98 {

namespace {

// one job for this process: every child joins it, and Windows ends them all when this process ends
HANDLE child_job() {
    static HANDLE job = [] {
        HANDLE h = CreateJobObjectW(nullptr, nullptr);   // not inheritable: no child can keep the job alive
        if (!h) return static_cast<HANDLE>(nullptr);
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if (!SetInformationJobObject(h, JobObjectExtendedLimitInformation, &limits, sizeof limits)) { CloseHandle(h); return static_cast<HANDLE>(nullptr); }
        return h;
    }();
    return job;
}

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

std::wstring upper(std::wstring s) { for (auto& c : s) c = static_cast<wchar_t>(std::towupper(c)); return s; }

}  // namespace

std::wstring list2cmdline(const std::vector<std::wstring>& args) {
    std::wstring result;
    for (const auto& arg : args) {
        std::wstring backslashes;
        if (!result.empty()) result += L' ';
        const bool need_quote = arg.find(L' ') != std::wstring::npos || arg.find(L'\t') != std::wstring::npos || arg.empty();
        if (need_quote) result += L'"';
        for (wchar_t c : arg) {
            if (c == L'\\') {
                backslashes += c;
            } else if (c == L'"') {
                result.append(backslashes.size() * 2, L'\\');
                backslashes.clear();
                result += L"\\\"";
            } else {
                if (!backslashes.empty()) { result += backslashes; backslashes.clear(); }
                result += c;
            }
        }
        if (!backslashes.empty()) result += backslashes;
        if (need_quote) { result += backslashes; result += L'"'; }
    }
    return result;
}

struct Child::Impl {
    HANDLE process = nullptr, log = INVALID_HANDLE_VALUE;
    DWORD pid = 0;
    std::wstring log_path;
    std::optional<int> exit_code;
};

Child::~Child() {
    if (!impl_) return;
    if (impl_->process) CloseHandle(impl_->process);
    if (impl_->log != INVALID_HANDLE_VALUE) CloseHandle(impl_->log);   // the log is deleted on close
}

std::unique_ptr<Child> Child::spawn(const SpawnSpec& spec, std::string* error) {
    auto fail = [&](const std::string& why) { if (error) *error = why; return std::unique_ptr<Child>(); };
    std::unique_ptr<Child> child(new Child);
    child->impl_.reset(new Impl);
    Impl& impl = *child->impl_;

    // the environment: ours, PYTHONUNBUFFERED=1, then the spec's (names are case-insensitive)
    std::map<std::wstring, std::pair<std::wstring, std::wstring>> environment;   // UPPER name -> (name, value)
    if (wchar_t* block = GetEnvironmentStringsW()) {
        for (const wchar_t* p = block; *p; p += wcslen(p) + 1) {
            const std::wstring entry = p;
            const auto equals = entry.find(L'=', 1);   // a name may begin with '=' (drive variables)
            if (equals == std::wstring::npos) continue;
            const std::wstring name = entry.substr(0, equals);
            environment[upper(name)] = {name, entry.substr(equals + 1)};
        }
        FreeEnvironmentStringsW(block);
    }
    environment[L"PYTHONUNBUFFERED"] = {L"PYTHONUNBUFFERED", L"1"};
    for (const auto& item : spec.environment) environment[upper(item.first)] = item;
    std::wstring env_block;
    for (const auto& entry : environment) {
        env_block += entry.second.first + L"=" + entry.second.second;
        env_block.push_back(L'\0');
    }
    env_block.push_back(L'\0');

    STARTUPINFOW startup{};
    startup.cb = sizeof startup;
    SECURITY_ATTRIBUTES inheritable{sizeof inheritable, nullptr, TRUE};
    HANDLE null_input = INVALID_HANDLE_VALUE;
    if (!spec.passthrough_output) {
        // not NUL: keep the output so a non-zero exit can be explained (a temporary file, deleted when closed)
        wchar_t temp[MAX_PATH + 1];
        const DWORD n = GetTempPathW(MAX_PATH, temp);
        std::wstring dir(temp, n);
        static const wchar_t alphabet[] = L"abcdefghijklmnopqrstuvwxyz0123456789_";
        std::mt19937 rng{std::random_device{}()};
        for (int attempt = 0; attempt < 20 && impl.log == INVALID_HANDLE_VALUE; ++attempt) {
            std::wstring suffix;
            for (int i = 0; i < 8; ++i) suffix += alphabet[rng() % 37];
            impl.log_path = dir + L"std-t98-" + wide(spec.name) + L"-" + suffix + L".log";
            impl.log = CreateFileW(impl.log_path.c_str(), GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                   &inheritable, CREATE_NEW, FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE, nullptr);
        }
        if (impl.log == INVALID_HANDLE_VALUE) return fail("cannot create the log file");
        null_input = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, &inheritable, OPEN_EXISTING, 0, nullptr);
        startup.dwFlags = STARTF_USESTDHANDLES;
        startup.hStdInput = null_input;
        startup.hStdOutput = impl.log;
        startup.hStdError = impl.log;
    }
    DWORD flags = CREATE_UNICODE_ENVIRONMENT;
    if (!spec.passthrough_output) flags |= CREATE_NO_WINDOW;
    if (spec.priority == Priority::High) flags |= HIGH_PRIORITY_CLASS;
    if (spec.priority == Priority::AboveNormal) flags |= ABOVE_NORMAL_PRIORITY_CLASS;

    std::vector<std::wstring> command{spec.program};
    command.insert(command.end(), spec.args.begin(), spec.args.end());
    std::wstring line = list2cmdline(command);
    PROCESS_INFORMATION info{};
    const BOOL ok = CreateProcessW(nullptr, &line[0], nullptr, nullptr, TRUE, flags, &env_block[0],
                                   spec.working_dir.empty() ? nullptr : spec.working_dir.c_str(), &startup, &info);
    if (null_input != INVALID_HANDLE_VALUE) CloseHandle(null_input);
    if (!ok) return fail("CreateProcess failed: " + std::to_string(GetLastError()));
    CloseHandle(info.hThread);
    impl.process = info.hProcess;
    impl.pid = info.dwProcessId;
    if (HANDLE job = child_job()) AssignProcessToJobObject(job, impl.process);
    return child;
}

unsigned long Child::pid() const { return impl_->pid; }
std::wstring Child::log_path() const { return impl_->log_path; }

std::optional<int> Child::poll() {
    if (impl_->exit_code) return impl_->exit_code;
    DWORD code = 0;
    if (!GetExitCodeProcess(impl_->process, &code) || code == STILL_ACTIVE) return std::nullopt;
    impl_->exit_code = static_cast<int>(code);
    return impl_->exit_code;
}

bool Child::terminate() { return !poll() && TerminateProcess(impl_->process, 1) != 0; }
bool Child::kill() { return !poll() && TerminateProcess(impl_->process, 1) != 0; }

std::optional<int> Child::wait(int timeout_ms) {
    if (WaitForSingleObject(impl_->process, timeout_ms < 0 ? INFINITE : static_cast<DWORD>(timeout_ms)) != WAIT_OBJECT_0) return std::nullopt;
    return poll();
}

std::string Child::log_tail(int max_lines) {
    if (impl_->log == INVALID_HANDLE_VALUE) return "";
    LARGE_INTEGER size{};
    GetFileSizeEx(impl_->log, &size);
    std::string text(static_cast<std::size_t>(size.QuadPart), '\0');
    OVERLAPPED at{};   // read from the start without disturbing the child's write position
    DWORD got = 0;
    if (!text.empty() && !ReadFile(impl_->log, &text[0], static_cast<DWORD>(text.size()), &got, &at)) return "";
    text.resize(got);
    std::vector<std::string> lines;
    std::size_t start = 0;
    while (start <= text.size()) {
        std::size_t end = text.find_first_of("\r\n", start);
        if (end == std::string::npos) end = text.size();
        std::string line = text.substr(start, end - start);
        while (!line.empty() && std::isspace(static_cast<unsigned char>(line.back()))) line.pop_back();
        const bool blank = std::all_of(line.begin(), line.end(), [](unsigned char c) { return std::isspace(c) != 0; });
        if (!blank) lines.push_back(line);
        if (end >= text.size()) break;
        start = end + ((text[end] == '\r' && end + 1 < text.size() && text[end + 1] == '\n') ? 2 : 1);
    }
    if (lines.size() > static_cast<std::size_t>(max_lines)) lines.erase(lines.begin(), lines.end() - max_lines);
    std::string out;
    for (std::size_t i = 0; i < lines.size(); ++i) out += (i ? "\n" : "") + lines[i];
    return out;
}

void terminate_all(const std::vector<Child*>& children) {
    for (Child* child : children) child->terminate();
    for (Child* child : children)
        if (!child->poll()) child->wait(5000);
    for (Child* child : children) {
        if (child->poll()) continue;
        child->terminate();
        if (!child->wait(5000)) { child->kill(); child->wait(-1); }
    }
}

bool write_pid_file(const std::wstring& path, const std::vector<std::pair<std::string, unsigned long>>& processes) {
    std::string text = "{";
    for (std::size_t i = 0; i < processes.size(); ++i) {
        if (i) text += ", ";
        text += "\"" + processes[i].first + "\": " + std::to_string(processes[i].second);
    }
    text += "}";
    std::ofstream file(path, std::ios::binary);
    if (!file) return false;
    file << text;
    return static_cast<bool>(file);
}

}  // namespace t98
