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
#include "radio_service.hpp"

#include <windows.h>

#include <chrono>

#include "process.hpp"

namespace t98 {
namespace {
std::wstring join_environment(const std::vector<std::pair<std::wstring, std::wstring>>& added) {
    std::wstring block;
    wchar_t* inherited = GetEnvironmentStringsW();
    for (const wchar_t* p = inherited; *p; p += wcslen(p) + 1) {
        const std::wstring entry = p;
        const auto eq = entry.find(L'=', 1);
        const std::wstring name = eq == std::wstring::npos ? entry : entry.substr(0, eq);
        bool replaced = _wcsicmp(name.c_str(), L"PYTHONUNBUFFERED") == 0 || _wcsicmp(name.c_str(), L"PYTHONIOENCODING") == 0;
        for (const auto& [n, v] : added) if (_wcsicmp(n.c_str(), name.c_str()) == 0) replaced = true;
        if (!replaced) { block += entry; block.push_back(L'\0'); }
    }
    FreeEnvironmentStringsW(inherited);
    for (const auto& [n, v] : added) {
        if (_wcsicmp(n.c_str(), L"PYTHONUNBUFFERED") == 0 || _wcsicmp(n.c_str(), L"PYTHONIOENCODING") == 0) continue;
        block += n + L"=" + v; block.push_back(L'\0');
    }
    block += L"PYTHONUNBUFFERED=1";
    block.push_back(L'\0');
    block += L"PYTHONIOENCODING=utf-8";  // JSON pipes are UTF-8 even on a CP932 Windows desktop.
    block.push_back(L'\0');
    block.push_back(L'\0');
    return block;
}
}  // namespace

std::unique_ptr<RadioService> RadioService::start(const std::wstring& program, const std::vector<std::wstring>& args, const std::wstring& working_dir,
                                                  const std::vector<std::pair<std::wstring, std::wstring>>& environment, std::string* error) {
    auto fail = [&](const std::string& why) { if (error) *error = why; return std::unique_ptr<RadioService>(); };
    SECURITY_ATTRIBUTES inheritable{sizeof inheritable, nullptr, TRUE};
    HANDLE child_in_read = nullptr, parent_write = nullptr, parent_read = nullptr, child_out_write = nullptr;
    if (!CreatePipe(&child_in_read, &parent_write, &inheritable, 0) || !CreatePipe(&parent_read, &child_out_write, &inheritable, 0)) return fail("CreatePipe failed");
    SetHandleInformation(parent_write, HANDLE_FLAG_INHERIT, 0);
    SetHandleInformation(parent_read, HANDLE_FLAG_INHERIT, 0);
    std::vector<std::wstring> all = {program};
    all.insert(all.end(), args.begin(), args.end());
    std::wstring command = list2cmdline(all);
    std::wstring env = join_environment(environment);
    STARTUPINFOW startup{};
    startup.cb = sizeof startup;
    startup.dwFlags = STARTF_USESTDHANDLES;
    startup.hStdInput = child_in_read;
    startup.hStdOutput = child_out_write;
    startup.hStdError = child_out_write;
    PROCESS_INFORMATION info{};
    const BOOL created = CreateProcessW(program.c_str(), command.data(), nullptr, nullptr, TRUE, CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | CREATE_SUSPENDED, env.data(),
                                        working_dir.empty() ? nullptr : working_dir.c_str(), &startup, &info);
    CloseHandle(child_in_read);
    CloseHandle(child_out_write);
    if (!created) { CloseHandle(parent_write); CloseHandle(parent_read); return fail("CreateProcess failed: " + std::to_string(GetLastError())); }
    std::unique_ptr<RadioService> service(new RadioService);
    service->job_ = CreateJobObjectW(nullptr, nullptr);
    if (service->job_) {
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        SetInformationJobObject(service->job_, JobObjectExtendedLimitInformation, &limits, sizeof limits);
        AssignProcessToJobObject(service->job_, info.hProcess);
    }
    ResumeThread(info.hThread);
    CloseHandle(info.hThread);
    service->process_ = info.hProcess;
    service->write_ = parent_write;
    service->read_ = parent_read;
    service->reader_ = std::thread([raw = service.get()] { raw->read_loop(); });
    return service;
}

void RadioService::read_loop() {
    std::string pending;
    char buffer[4096];
    DWORD got = 0;
    while (ReadFile(read_, buffer, sizeof buffer, &got, nullptr) && got > 0) {
        pending.append(buffer, got);
        std::size_t newline;
        while ((newline = pending.find('\n')) != std::string::npos) {
            std::string line = pending.substr(0, newline);
            pending.erase(0, newline + 1);
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (line.empty() || line[0] != '{') continue;   // a traceback or other noise
            const nlohmann::json message = nlohmann::json::parse(line, nullptr, false);
            if (!message.is_object()) continue;
            std::lock_guard<std::mutex> lock(mutex_);
            if (message.contains("id") && message["id"].is_number_integer()) answers_[message["id"].get<long>()] = message; else events_.push_back(message);
            answered_.notify_all();
        }
    }
    std::lock_guard<std::mutex> lock(mutex_);
    ended_ = true;
    answered_.notify_all();
}

std::optional<nlohmann::json> RadioService::call(nlohmann::json request, int timeout_ms) {
    long id;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (ended_) return std::nullopt;
        id = next_id_++;
    }
    request["id"] = id;
    const std::string line = request.dump(-1, ' ', false) + "\n";
    DWORD written = 0;
    if (!WriteFile(write_, line.data(), static_cast<DWORD>(line.size()), &written, nullptr) || written != line.size()) return std::nullopt;
    std::unique_lock<std::mutex> lock(mutex_);
    if (!answered_.wait_for(lock, std::chrono::milliseconds(timeout_ms), [&] { return answers_.count(id) || ended_; })) return std::nullopt;
    const auto it = answers_.find(id);
    if (it == answers_.end()) return std::nullopt;
    nlohmann::json answer = it->second;
    answers_.erase(it);
    return answer;
}

std::vector<nlohmann::json> RadioService::take_events() {
    std::lock_guard<std::mutex> lock(mutex_);
    std::vector<nlohmann::json> out(events_.begin(), events_.end());
    events_.clear();
    return out;
}

bool RadioService::alive() const {
    DWORD code = 0;
    return process_ && GetExitCodeProcess(process_, &code) && code == STILL_ACTIVE;
}

void RadioService::stop() {
    if (!process_) return;
    if (alive()) {
        call({{"op", "quit"}}, 2000);
        if (WaitForSingleObject(process_, 3000) == WAIT_TIMEOUT) TerminateProcess(process_, 1);
    }
}

RadioService::~RadioService() {
    stop();
    if (write_) CloseHandle(write_);
    if (reader_.joinable()) reader_.join();
    if (read_) CloseHandle(read_);
    if (process_) CloseHandle(process_);
    if (job_) CloseHandle(job_);
}

}  // namespace t98
