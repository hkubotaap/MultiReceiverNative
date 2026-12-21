/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// multireceiver_launcher.exe: the C++ twin of app/tools/run_native_receiver.py (the native controller only). It stops an earlier instance when the user agrees,
// activates staged builds (bin/pending), starts controller_native.exe, waits for its ready file, opens the window (multireceiver_native.exe) and, when the window
// closes, shuts the controller down and waits for its recordings to drain.
// STD_T98_CONTROLLER=python (or --mock) hands over to the Python launcher, which still runs the Python controller.
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <random>
#include <regex>
#include <string>
#include <thread>
#include <vector>

#include "json.hpp"
#include "sdr_holders.hpp"

using nlohmann::json;
namespace fs = std::filesystem;
using namespace t98;

namespace {

constexpr wchar_t kTitle[] = L"MultiReceiver Native";
constexpr double kGracefulWaitSeconds = 15;

std::wstring wide(const std::string& s) {
    if (s.empty()) return {};
    const int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    std::wstring out(static_cast<std::size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), out.data(), n);
    return out;
}
std::string narrow(const std::wstring& w) {
    if (w.empty()) return {};
    const int n = WideCharToMultiByte(CP_UTF8, 0, w.data(), static_cast<int>(w.size()), nullptr, 0, nullptr, nullptr);
    std::string out(static_cast<std::size_t>(n), '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.data(), static_cast<int>(w.size()), out.data(), n, nullptr, nullptr);
    return out;
}
std::string env(const wchar_t* name) {
    wchar_t buffer[32768];
    const DWORD n = GetEnvironmentVariableW(name, buffer, 32768);
    return n && n < 32768 ? narrow(std::wstring(buffer, n)) : std::string();
}
int message_box(const std::wstring& text, UINT flags) { return MessageBoxW(nullptr, text.c_str(), kTitle, flags); }
double now_monotonic() { return static_cast<double>(GetTickCount64()) / 1000.0; }

std::string read_file(const fs::path& path) {
    std::ifstream in(path, std::ios::binary);
    return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

// core.ui.controller.packet: 4-byte little-endian size, the kind byte, the payload
std::string packet(char kind, const std::string& payload) {
    const std::uint32_t size = static_cast<std::uint32_t>(payload.size() + 1);
    std::string out(reinterpret_cast<const char*>(&size), 4);
    out.push_back(kind);
    return out + payload;
}

// shutdown_controller: half-close and drain so Windows does not reset unread status packets
bool shutdown_controller(int port, const std::string& token, int timeout_ms = 3000) {
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) return false;
    DWORD timeout = static_cast<DWORD>(timeout_ms);
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&timeout), sizeof timeout);
    setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, reinterpret_cast<const char*>(&timeout), sizeof timeout);
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_port = htons(static_cast<u_short>(port));
    inet_pton(AF_INET, "127.0.0.1", &address.sin_addr);
    bool ok = connect(s, reinterpret_cast<const sockaddr*>(&address), sizeof address) == 0;
    if (ok) {
        const std::string hello = packet(1, json{{"token", token}}.dump()) + packet(1, "{\"action\":\"shutdown\"}");
        ok = send(s, hello.data(), static_cast<int>(hello.size()), 0) == static_cast<int>(hello.size());
        shutdown(s, SD_SEND);
        char buffer[65536];
        while (ok && recv(s, buffer, sizeof buffer, 0) > 0) {}
    }
    closesocket(s);
    return ok;
}

// activate_staged_ui: a build staged in pending/ replaces the program (atomically); it stays staged when another receiver still has the program open
void activate_staged(const fs::path& exe) {
    const fs::path pending = exe.parent_path() / "pending" / exe.filename();
    std::error_code ec;
    if (!fs::is_regular_file(pending, ec)) return;
    const fs::path temporary = fs::path(exe).replace_extension(".update.exe");
    fs::copy_file(pending, temporary, fs::copy_options::overwrite_existing, ec);
    if (ec) return;
    if (!MoveFileExW(temporary.c_str(), exe.c_str(), MOVEFILE_REPLACE_EXISTING)) { fs::remove(temporary, ec); return; }
    const fs::path manifest = pending.parent_path() / "build.json";
    if (fs::is_regular_file(manifest, ec)) fs::copy_file(manifest, exe.parent_path() / "build.json", fs::copy_options::overwrite_existing, ec);
    fs::remove(pending, ec);
}

std::string describe_instances(const std::vector<Holder>& holders) {
    std::string out;
    for (const auto& holder : holders) {
        char started[16] = "不明";
        if (holder.root.created) {
            const std::time_t t = static_cast<std::time_t>(holder.root.created);
            std::tm local{};
            localtime_s(&local, &t);
            std::strftime(started, sizeof started, "%H:%M:%S", &local);
        }
        if (!out.empty()) out += "\n";
        out += "・PID " + std::to_string(holder.root.pid) + "（" + started + " 開始、" + holder.detail + "）";
    }
    return out;
}

std::vector<Holder> stop_previous(const std::vector<Holder>& holders) {
    for (const auto& holder : holders)
        for (const auto& member : holder.members) {
            std::smatch found;
            if (!std::regex_search(member.cmdline, found, std::regex("--ready-file\\s+(\"[^\"]+\"|\\S+)"))) continue;
            std::string path = found[1];
            if (path.size() >= 2 && path.front() == '"') path = path.substr(1, path.size() - 2);
            try {
                const json session = json::parse(read_file(fs::u8path(path)));
                shutdown_controller(session["port"].get<int>(), session["token"].get<std::string>());
            } catch (const std::exception&) {}
        }
    const double deadline = now_monotonic() + kGracefulWaitSeconds;
    std::vector<Holder> remaining = holders;
    while (!remaining.empty() && now_monotonic() < deadline) {
        Sleep(500);
        const auto table = list_processes();
        std::vector<Holder> still;
        for (const auto& holder : remaining)
            for (const auto& member : holder.members) {
                const Proc* alive = nullptr;
                for (const auto& p : table) if (p.pid == member.pid) { alive = &p; break; }
                if (same_process(alive, member)) { still.push_back(holder); break; }
            }
        remaining = std::move(still);
    }
    return remaining.empty() ? remaining : stop_holders(remaining);
}

// Yes replaces the previous instance; No starts another; Cancel aborts this launch.
bool resolve_previous_instances() {
    const auto holders = find_native_instances(list_processes(), GetCurrentProcessId());
    if (holders.empty()) return true;
    const int answer = message_box(std::wstring(kTitle) + L" は既に起動しています。\n\n" + wide(describe_instances(holders)) +
                                   L"\n\n前のものを終了して、新しく起動しますか？\n"
                                   L"はい：前のアプリを終了して起動\nいいえ：前のアプリを残して、もう1本起動\nキャンセル：今回の起動をやめる\n"
                                   L"（前のアプリを終了する場合、受信中の録音は書き出してから終了します）", MB_YESNOCANCEL | MB_ICONQUESTION | MB_DEFBUTTON2);
    if (answer == IDNO) return true;
    if (answer != IDYES) return false;
    const auto left = stop_previous(holders);
    if (!left.empty()) {
        message_box(L"前のプロセスを終了できませんでした。\n\n" + wide(describe_instances(left)) + L"\n\nタスクマネージャーで終了してから、もう一度起動してください。", MB_ICONERROR);
        return false;
    }
    return true;
}

fs::path make_session_folder() {
    wchar_t temp[MAX_PATH + 2];
    const DWORD n = GetTempPathW(MAX_PATH + 1, temp);
    std::random_device random;
    static const char alphabet[] = "abcdefghijklmnopqrstuvwxyz0123456789_";
    while (true) {
        std::string suffix;
        for (int i = 0; i < 8; ++i) suffix.push_back(alphabet[random() % (sizeof alphabet - 1)]);
        fs::path folder = fs::path(std::wstring(temp, n)) / ("t98-native-controller-" + suffix);
        std::error_code ec;
        if (fs::create_directory(folder, ec)) return folder;
    }
}

// environment block for the children: PYTHONNOUSERSITE=1 and the Python runtime's Library\bin first on PATH (the FFTW and SoapySDR DLLs)
std::vector<wchar_t> child_environment(const fs::path& root) {
    std::vector<std::wstring> entries;
    wchar_t* block = GetEnvironmentStringsW();
    for (const wchar_t* p = block; *p; p += wcslen(p) + 1) entries.emplace_back(p);
    FreeEnvironmentStringsW(block);
    const fs::path library = root / "python" / "Library" / "bin";
    std::error_code ec;
    bool path_set = false, nousersite = false;
    for (auto& entry : entries) {
        if (_wcsnicmp(entry.c_str(), L"PATH=", 5) == 0) {
            if (fs::is_directory(library, ec)) entry = L"PATH=" + library.wstring() + L";" + entry.substr(5);
            path_set = true;
        } else if (_wcsnicmp(entry.c_str(), L"PYTHONNOUSERSITE=", 17) == 0) { entry = L"PYTHONNOUSERSITE=1"; nousersite = true; }
    }
    if (!path_set && fs::is_directory(library, ec)) entries.push_back(L"PATH=" + library.wstring());
    if (!nousersite) entries.push_back(L"PYTHONNOUSERSITE=1");
    std::vector<wchar_t> out;
    for (const auto& e : entries) { out.insert(out.end(), e.begin(), e.end()); out.push_back(L'\0'); }
    out.push_back(L'\0');
    return out;
}

struct Child { HANDLE process = nullptr; HANDLE thread = nullptr; };

bool spawn(const std::wstring& command_line, const fs::path& cwd, std::vector<wchar_t>& environment, DWORD flags, HANDLE output, Child& child) {
    STARTUPINFOW startup{};
    startup.cb = sizeof startup;
    if (output != INVALID_HANDLE_VALUE) { startup.dwFlags = STARTF_USESTDHANDLES; startup.hStdOutput = output; startup.hStdError = output; startup.hStdInput = GetStdHandle(STD_INPUT_HANDLE); }
    PROCESS_INFORMATION info{};
    std::wstring line = command_line;
    if (!CreateProcessW(nullptr, line.data(), nullptr, nullptr, output != INVALID_HANDLE_VALUE, flags | CREATE_UNICODE_ENVIRONMENT, environment.data(), cwd.c_str(), &startup, &info)) return false;
    child = {info.hProcess, info.hThread};
    return true;
}

std::wstring quoted(const std::wstring& s) { return L"\"" + s + L"\""; }

int run(const fs::path& root) {
    if (!resolve_previous_instances()) return 0;
    const fs::path bin = root / "native_ui" / "bin";
    const fs::path window = bin / "multireceiver_native.exe";
    activate_staged(window);
    activate_staged(bin / "controller_native.exe");
    activate_staged(root / "app" / "core" / "rf" / "chanbank" / "rf_backend.exe");
    activate_staged(root / "native_ui" / "bin" / "radio_bench_native.exe");
    std::error_code ec;
    if (!fs::is_regular_file(window, ec)) { message_box(L"Build native_ui first", MB_ICONERROR); return 1; }
    const std::string override_exe = env(L"STD_T98_CONTROLLER_EXE");
    const fs::path controller_exe = override_exe.empty() ? bin / "controller_native.exe" : fs::u8path(override_exe);
    if (!fs::is_regular_file(controller_exe, ec)) { message_box(L"controller_native.exe was not found: " + controller_exe.wstring(), MB_ICONERROR); return 1; }

    std::vector<wchar_t> environment = child_environment(root);
    const fs::path folder = make_session_folder();
    const fs::path ready = folder / "ready.json";
    SECURITY_ATTRIBUTES inherit{sizeof inherit, nullptr, TRUE};
    HANDLE log = CreateFileW((folder / "controller.log").c_str(), GENERIC_WRITE, FILE_SHARE_READ, &inherit, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    Child controller;
    const std::wstring command = quoted(controller_exe.wstring()) + L" --ready-file " + quoted(ready.wstring()) + L" --parent-pid " + std::to_wstring(GetCurrentProcessId()) + L" --app-root " + quoted((root / "app").wstring());
    if (!spawn(command, root / "app", environment, CREATE_NO_WINDOW, log, controller)) { message_box(L"Controller failed to start. See " + (folder / "controller.log").wstring(), MB_ICONERROR); return 1; }
    auto controller_alive = [&] { return WaitForSingleObject(controller.process, 0) == WAIT_TIMEOUT; };

    json session;
    bool have_session = false;
    int code = 0;
    const double deadline = now_monotonic() + 20;
    while (!fs::exists(ready, ec)) {
        if (!controller_alive() || now_monotonic() > deadline) { message_box(L"Controller failed to start. See " + (folder / "controller.log").wstring(), MB_ICONERROR); code = 1; break; }
        Sleep(50);
    }
    if (code == 0) {
        try { session = json::parse(read_file(ready)); have_session = true; } catch (const std::exception& e) { message_box(wide(std::string("Controller failed to start: ") + e.what()), MB_ICONERROR); code = 1; }
    }
    if (have_session) {
        Child gui;
        const std::wstring gui_command = quoted(window.wstring()) + L" --connect 127.0.0.1:" + std::to_wstring(session["port"].get<int>()) + L" --token " + wide(session["token"].get<std::string>());
        if (spawn(gui_command, root, environment, 0, INVALID_HANDLE_VALUE, gui)) {
            WaitForSingleObject(gui.process, INFINITE);
            CloseHandle(gui.process);
            CloseHandle(gui.thread);
        } else { message_box(L"The window failed to start: " + window.wstring(), MB_ICONERROR); code = 1; }
    }
    if (!have_session && controller_alive()) TerminateProcess(controller.process, 1);   // no window was started and no start request can have reached this owner
    if (have_session && controller_alive()) shutdown_controller(session["port"].get<int>(), session["token"].get<std::string>());
    WaitForSingleObject(controller.process, 70000);   // keep the owner's recording drain alive; other stacks are not killed
    CloseHandle(controller.process);
    CloseHandle(controller.thread);
    if (log != INVALID_HANDLE_VALUE) CloseHandle(log);
    return code;
}

// the Python launcher (STD_T98_CONTROLLER=python or --mock): the Python controller is not ported to this program
int run_python_launcher(const fs::path& root, const std::wstring& arguments) {
    std::vector<wchar_t> environment = child_environment(root);
    Child child;
    const fs::path python = root / "python" / "pythonw.exe";
    const std::wstring command = quoted(python.wstring()) + L" " + quoted((root / "app" / "tools" / "run_native_receiver.py").wstring()) + L" " + arguments;
    if (!spawn(command, root, environment, 0, INVALID_HANDLE_VALUE, child)) { message_box(L"The Python runtime was not found: " + python.wstring(), MB_ICONERROR); return 1; }
    CloseHandle(child.process);
    CloseHandle(child.thread);
    return 0;
}

}  // namespace

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR arguments, int) {
    WSADATA wsa;
    WSAStartup(MAKEWORD(2, 2), &wsa);
    wchar_t module[MAX_PATH];
    GetModuleFileNameW(nullptr, module, MAX_PATH);
    const fs::path root = fs::path(module).parent_path().parent_path().parent_path();   // native_ui\bin\ -> the distribution folder
    try {
        const std::string controller = env(L"STD_T98_CONTROLLER");
        const std::wstring text = arguments ? arguments : L"";
        if (controller == "python" || text.find(L"--mock") != std::wstring::npos) return run_python_launcher(root, text);
        return run(root);
    } catch (const std::exception& e) {
        message_box(wide(e.what()), MB_ICONERROR);
        return 1;
    }
}
