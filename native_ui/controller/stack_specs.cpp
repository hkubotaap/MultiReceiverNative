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
#include "stack_specs.hpp"

#include <windows.h>
#include <bcrypt.h>
#include <winsock2.h>
#include <ws2tcpip.h>

#include <algorithm>
#include <cwctype>
#include <fstream>
#include <filesystem>
#include <set>
#include <sstream>

#include "json.hpp"
#include "process.hpp"

#pragma comment(lib, "bcrypt.lib")
#pragma comment(lib, "ws2_32.lib")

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

std::optional<std::string> env(const char* name) {
    char buffer[32768];
    const DWORD n = GetEnvironmentVariableA(name, buffer, sizeof buffer);
    if (n == 0 || n >= sizeof buffer) return std::nullopt;
    return std::string(buffer, n);
}

bool exists(const std::wstring& path) { return GetFileAttributesW(path.c_str()) != INVALID_FILE_ATTRIBUTES; }
bool is_file(const std::wstring& path) {
    const DWORD a = GetFileAttributesW(path.c_str());
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

std::wstring join(const std::wstring& a, const std::wstring& b) {
    if (a.empty()) return b;
    return (a.back() == L'\\' || a.back() == L'/') ? a + b : a + L"\\" + b;
}
std::wstring parent_of(const std::wstring& path) {
    const auto at = path.find_last_of(L"\\/");
    return at == std::wstring::npos ? L"" : path.substr(0, at);
}
std::wstring lower(std::wstring s) { for (auto& c : s) c = static_cast<wchar_t>(std::towlower(c)); return s; }

// shutil.which(name) on Windows: the first PATH folder holding name with a PATHEXT extension
std::optional<std::wstring> which(const std::wstring& name) {
    wchar_t path[32768], pathext[1024];
    const DWORD pn = GetEnvironmentVariableW(L"PATH", path, 32768);
    DWORD en = GetEnvironmentVariableW(L"PATHEXT", pathext, 1024);
    std::wstring exts = en && en < 1024 ? std::wstring(pathext, en) : L".COM;.EXE;.BAT;.CMD";
    std::vector<std::wstring> extensions;
    for (std::size_t start = 0; start <= exts.size();) {
        auto end = exts.find(L';', start);
        if (end == std::wstring::npos) end = exts.size();
        if (end > start) extensions.push_back(lower(exts.substr(start, end - start)));
        start = end + 1;
    }
    std::wstring folders(path, pn);
    for (std::size_t start = 0; start <= folders.size();) {
        auto end = folders.find(L';', start);
        if (end == std::wstring::npos) end = folders.size();
        const std::wstring folder = folders.substr(start, end - start);
        start = end + 1;
        if (folder.empty()) continue;
        for (const auto& ext : extensions) {
            const std::wstring candidate = join(folder, name + ext);
            if (is_file(candidate)) return candidate;
        }
        if (is_file(join(folder, name))) return join(folder, name);
    }
    return std::nullopt;
}

// the interpreter import checks (stack_supervisor._run_import_checks)
const char* const kImportCheckCode =
    "import sys\n"
    "for statement in sys.argv[1:]:\n"
    "    try:\n"
    "        exec(statement, {})\n"
    "    except Exception:\n"
    "        sys.exit(1)\n"
    "sys.exit(0)\n";

bool run_import_checks(const std::wstring& python, const std::vector<std::string>& checks) {
    static std::set<std::pair<std::wstring, std::string>> ok;   // successful checks are kept for the life of the process
    for (const auto& check : checks) {
        if (ok.count({python, check})) continue;
        SpawnSpec spec;
        spec.name = "import-check";
        spec.program = python;
        spec.args = {L"-c", wide(kImportCheckCode), wide(check)};
        spec.passthrough_output = false;
        auto child = Child::spawn(spec, nullptr);
        if (!child) return false;
        const auto code = child->wait(5000);
        if (!code) { child->kill(); return false; }
        if (*code != 0) return false;
        ok.insert({python, check});
    }
    return true;
}

std::vector<std::string> backend_import_checks() {
    const auto no_gr = env("STD_T98_NO_GR");
    if (no_gr && (*no_gr == "1" || *no_gr == "true" || *no_gr == "yes")) return {"import numpy"};
    return {"from gnuradio import gr"};
}
const std::vector<std::string> kServiceImportChecks = {"import sounddevice"};

// _existing_candidates + _resolve_python: the first candidate that exists and passes the checks
std::optional<std::wstring> resolve_python(const std::optional<std::wstring>& override_path, const std::vector<std::optional<std::wstring>>& candidates,
                                           const std::vector<std::string>& checks, std::string* searched) {
    std::vector<std::wstring> ordered;
    std::set<std::wstring> seen;
    std::vector<std::optional<std::wstring>> all;
    if (override_path && !override_path->empty()) all.push_back(override_path);
    all.insert(all.end(), candidates.begin(), candidates.end());
    for (const auto& candidate : all) {
        if (!candidate || candidate->empty() || !seen.insert(*candidate).second) continue;
        if (exists(*candidate)) ordered.push_back(*candidate);
    }
    for (const auto& candidate : ordered)
        if (run_import_checks(candidate, checks)) return candidate;
    if (searched) {
        *searched = "Searched:";
        for (const auto& c : ordered) *searched += " " + narrow(c);
    }
    return std::nullopt;
}

std::vector<std::optional<std::wstring>> bundled_candidates(const std::wstring& repo_root) {
    std::vector<std::optional<std::wstring>> out;
    for (const std::wstring& base : {repo_root, join(repo_root, L"python"), parent_of(repo_root)}) {
        out.push_back(join(join(base, L"python"), L"python.exe"));
        out.push_back(join(join(base, L"python"), L"pythonw.exe"));
        out.push_back(join(join(join(base, L"python"), L"bin"), L"python"));
    }
    return out;
}

std::wstring default_python_self() {   // sys.executable's place: the interpreter running the controller; here, none (the bundled one is next)
    return L"";
}

bool sha256_matches(const std::wstring& path, const std::string& expected) {
    std::ifstream file(path, std::ios::binary);
    if (!file) return false;
    std::string data((std::istreambuf_iterator<char>(file)), std::istreambuf_iterator<char>());
    BCRYPT_ALG_HANDLE alg = nullptr;
    BCRYPT_HASH_HANDLE hash = nullptr;
    unsigned char digest[32];
    bool ok = BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, nullptr, 0) == 0 &&
              BCryptCreateHash(alg, &hash, nullptr, 0, nullptr, 0, 0) == 0 &&
              BCryptHashData(hash, reinterpret_cast<PUCHAR>(&data[0]), static_cast<ULONG>(data.size()), 0) == 0 &&
              BCryptFinishHash(hash, digest, sizeof digest, 0) == 0;
    if (hash) BCryptDestroyHash(hash);
    if (alg) BCryptCloseAlgorithmProvider(alg, 0);
    if (!ok) return false;
    static const char* digits = "0123456789abcdef";
    std::string hex;
    for (unsigned char c : digest) { hex += digits[c >> 4]; hex += digits[c & 15]; }
    return hex == expected;
}

bool secret_models_present(const std::wstring& repo_root) {
    const std::wstring folder = join(join(repo_root, L"models"), L"secret_voice");
    return is_file(join(folder, L"ambe2_ffnn.onnx")) && is_file(join(folder, L"ambe2_hybrid.onnx"));
}

std::string default_endpoint(const char* variable, int port) {
    if (const auto value = env(variable)) if (!value->empty()) return *value;
    return "127.0.0.1:" + std::to_string(port);
}

// six free loopback ports (the supervisor reserves them one after another and releases them)
bool reserve_ports(std::vector<unsigned short>& ports) {
    WSADATA data;
    WSAStartup(MAKEWORD(2, 2), &data);
    std::vector<SOCKET> held;
    bool ok = true;
    for (int i = 0; i < 6 && ok; ++i) {
        SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        sockaddr_in a{};
        a.sin_family = AF_INET;
        inet_pton(AF_INET, "127.0.0.1", &a.sin_addr);
        if (s == INVALID_SOCKET || bind(s, reinterpret_cast<sockaddr*>(&a), sizeof a) != 0) { ok = false; break; }
        int size = sizeof a;
        getsockname(s, reinterpret_cast<sockaddr*>(&a), &size);
        ports.push_back(ntohs(a.sin_port));
        held.push_back(s);
    }
    for (SOCKET s : held) closesocket(s);
    return ok;
}

}  // namespace

std::string json_dumps_strings(const std::vector<std::string>& values) {
    std::string out = "[";
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i) out += ", ";
        out += '"';
        const std::wstring text = wide(values[i]);
        for (std::size_t k = 0; k < text.size(); ++k) {
            const wchar_t c = text[k];
            char buf[16];
            if (c == L'"') out += "\\\"";
            else if (c == L'\\') out += "\\\\";
            else if (c == L'\n') out += "\\n";
            else if (c == L'\r') out += "\\r";
            else if (c == L'\t') out += "\\t";
            else if (c == L'\b') out += "\\b";
            else if (c == L'\f') out += "\\f";
            else if (c < 0x20 || c > 0x7E) {   // ensure_ascii escapes everything outside " "..."~" (DEL too)
                std::snprintf(buf, sizeof buf, "\\u%04x", static_cast<unsigned>(c));   // UTF-16 units: a surrogate pair is written as Python writes it
                out += buf;
            } else out += static_cast<char>(c);
        }
        out += '"';
    }
    return out + "]";
}

std::optional<std::wstring> native_protocol_program(const std::wstring& repo_root) {
    if (const auto v = env("STD_T98_PROTOCOL_NATIVE")) if (*v == "0") return std::nullopt;
    const std::wstring folder = join(join(repo_root, L"core"), L"native");
    std::ifstream file(join(folder, L"protocol_service.json"));
    if (!file) return std::nullopt;
    const nlohmann::json manifest = nlohmann::json::parse(file, nullptr, false);
    if (!manifest.is_object() || !manifest.contains("abi") || manifest["abi"] != 1 || !manifest.contains("library") ||
        !manifest["library"].is_string() || !manifest.contains("sha256") || !manifest["sha256"].is_string())
        return std::nullopt;
    const std::string library = manifest["library"];
    if (library.find_first_of("\\/") != std::string::npos || library.size() < 4 || lower(wide(library.substr(library.size() - 4))) != L".exe")
        return std::nullopt;
    const std::wstring program = join(folder, wide(library));
    if (!sha256_matches(program, manifest["sha256"])) return std::nullopt;
    return program;
}

// STD_T98_SECRET_NATIVE=1 and native_ui/bin/secret_service_native.exe built: the C++ secret service (opt-in)
std::optional<std::wstring> native_secret_program(const std::wstring& repo_root) {
    const auto v = env("STD_T98_SECRET_NATIVE");
    if (!v || *v != "1") return std::nullopt;
    const std::wstring program = join(join(join(repo_root, L".."), L"native_ui"), join(L"bin", L"secret_service_native.exe"));
    return is_file(program) ? std::optional<std::wstring>(program) : std::nullopt;
}

// STD_T98_AUDIO_NATIVE=1 and native_ui/bin/audio_service_native.exe built: the C++ audio service (opt-in)
std::optional<std::wstring> native_audio_program(const std::wstring& repo_root) {
    const auto v = env("STD_T98_AUDIO_NATIVE");
    if (!v || *v != "1") return std::nullopt;
    const std::wstring program = join(join(join(repo_root, L".."), L"native_ui"), join(L"bin", L"audio_service_native.exe"));
    return is_file(program) ? std::optional<std::wstring>(program) : std::nullopt;
}

std::optional<std::wstring> rf_program_path(const std::wstring& repo_root) {
    if (const auto v = env("STD_T98_RF_PROGRAM")) if (*v == "0") return std::nullopt;
    const std::wstring program = join(join(join(join(repo_root, L"core"), L"rf"), L"chanbank"), L"rf_backend.exe");
    return is_file(program) ? std::optional<std::wstring>(program) : std::nullopt;
}

std::optional<std::wstring> planner_program_path(const std::wstring& repo_root) {
    if (const auto v = env("STD_T98_RF_PLANNER")) if (*v == "python") return std::nullopt;
    auto root = repo_root;
    while (!root.empty() && (root.back() == L'\\' || root.back() == L'/')) root.pop_back();
    const auto path = std::filesystem::path(root).parent_path() / L"native_ui" / L"bin" / L"rfplan_plan.exe";
    return is_file(path.wstring()) ? std::optional<std::wstring>(path.wstring()) : std::nullopt;
}

bool native_rf_arguments_supported(const std::vector<std::string>& args) {
    for (const char* value : {"--rf-serve"})
        if (std::find(args.begin(), args.end(), value) != args.end()) return false;
    return true;
}

std::optional<std::wstring> resolve_backend_python(const StackOptions& o, std::string* searched) {
    auto override_path = o.backend_python;
    if (!override_path) if (const auto v = env("STD_T98_BACKEND_PYTHON")) override_path = wide(*v);
    std::vector<std::optional<std::wstring>> candidates{default_python_self()};
    for (auto& path : bundled_candidates(o.repo_root)) candidates.push_back(path);
    candidates.push_back(which(L"python3")); candidates.push_back(which(L"python"));
    candidates.push_back(std::wstring(L"/usr/bin/python"));
    return resolve_python(override_path, candidates, backend_import_checks(), searched);
}

std::optional<StackPlan> resolve_stack(const StackOptions& o, std::string* error) {
    auto fail = [&](const std::string& why) { if (error) *error = why; return std::optional<StackPlan>(); };
    if (o.rf_mode != "local" && o.rf_mode != "client" && o.rf_mode != "server") return fail("Invalid RF mode");
    if (o.services_only && o.rf_mode != "local") return fail("IP client/server requires a managed RF backend");
    StackPlan plan;

    // the interpreters
    std::string searched;
    std::optional<std::wstring> service_override = o.service_python;
    if (!service_override) if (const auto v = env("STD_T98_SERVICE_PYTHON")) service_override = wide(*v);
    std::vector<std::optional<std::wstring>> candidates{default_python_self()};
    for (auto& c : bundled_candidates(o.repo_root)) candidates.push_back(c);
    candidates.push_back(join(join(join(o.repo_root, L"env"), L"bin"), L"python"));
    candidates.push_back(which(L"python3"));
    candidates.push_back(which(L"python"));
    candidates.push_back(std::wstring(L"/usr/bin/python"));
    const auto protocol_program = native_protocol_program(o.repo_root);
    const auto audio_program = native_audio_program(o.repo_root);
    const auto secret_program = native_secret_program(o.repo_root);
    plan.include_secret = !o.no_secret && o.rf_mode != "server" && secret_models_present(o.repo_root);
    const bool need_service_python = o.rf_mode != "server" &&
        (!protocol_program || !audio_program || (plan.include_secret && !secret_program));
    // The anchor supplies the bundled DLL folder only; native RF never executes it.
    const std::wstring runtime_anchor = std::filesystem::path(join(join(o.repo_root, L".."), L"python\\python.exe")).lexically_normal().wstring();
    const auto service = need_service_python ? resolve_python(service_override, candidates, kServiceImportChecks, &searched)
                                             : std::optional<std::wstring>(service_override && !service_override->empty() ? *service_override : runtime_anchor);
    if (!service) return fail(std::string("Could not find a Python interpreter for ") + (o.rf_mode == "server" ? "RF server" : "protocol/audio services") + ". " + searched);
    plan.service_python = *service;
    plan.backend_python = runtime_anchor;
    const bool native_rf = rf_program_path(o.repo_root) && planner_program_path(o.repo_root) && native_rf_arguments_supported(o.backend_args);
    if (!o.services_only && o.rf_mode == "local" && !native_rf) {
        const auto backend = resolve_backend_python(o, &searched);
        if (!backend) return fail("Could not find a Python interpreter for RF backend. " + searched);
        plan.backend_python = *backend;
    }

    // the sockets
    plan.status_socket = default_endpoint("STD_T98_MULTI_STATUS_SOCKET", 48813);
    plan.control_socket = o.services_only ? "" : default_endpoint("STD_T98_MULTI_CONTROL_SOCKET", 48816);
    if (o.rf_mode != "local") {   // keep a server and clients on the same PC from sharing local IPC
        std::vector<unsigned short> ports;
        if (!reserve_ports(ports)) return fail("cannot reserve local ports");
        static const char* const names[6] = {"FRAME", "VOICE", "STATUS", "SECRET_REQUEST", "SECRET_RESULT", "CONTROL"};
        for (int i = 0; i < 6; ++i) plan.rf_ipc_environment.emplace_back(std::string("STD_T98_MULTI_") + names[i] + "_SOCKET", "127.0.0.1:" + std::to_string(ports[i]));
        plan.status_socket = plan.rf_ipc_environment[2].second;
        plan.control_socket = plan.rf_ipc_environment[5].second;
    }

    // build_process_specs
    const std::vector<std::string> headless = plan.status_socket.empty() ? std::vector<std::string>{"--headless"}
                                                                          : std::vector<std::string>{"--headless", "--status-socket", plan.status_socket};
    if (const auto native = protocol_program) plan.processes.push_back({"protocol", *native, *native, headless, {}, true});
    else plan.processes.push_back({"protocol", plan.service_python, join(o.repo_root, L"std_t98_multi_protocol_service.py"), headless, {}, false});
    if (plan.include_secret) {
        if (const auto native = secret_program) plan.processes.push_back({"secret", *native, *native, headless, {}, true});
        else plan.processes.push_back({"secret", plan.service_python, join(o.repo_root, L"std_t98_multi_secret_service.py"), headless, {}, false});
    }
    std::vector<std::string> audio_args = headless;
    audio_args.insert(audio_args.end(), o.audio_args.begin(), o.audio_args.end());
    if (const auto native = audio_program) plan.processes.push_back({"audio", *native, *native, audio_args, {}, true});
    else plan.processes.push_back({"audio", plan.service_python, join(o.repo_root, L"std_t98_multi_audio_service.py"), audio_args, {}, false});
    if (!o.services_only) {
        std::vector<std::string> backend_args = o.backend_args;
        if (!plan.control_socket.empty()) { backend_args.push_back("--control-socket"); backend_args.push_back(plan.control_socket); }
        plan.processes.push_back({"backend", plan.backend_python, join(o.repo_root, L"std_t98_30ch_multi_rf_backend.py"), backend_args, {}, false});
    }
    if (o.rf_mode == "server") {
        std::vector<std::string> args = o.backend_args;
        for (const char* a : {"--status-socket"}) { args.push_back(a); args.push_back(plan.status_socket); }
        args.push_back("--control-socket");
        args.push_back(plan.control_socket);
        plan.processes = {{"backend", plan.backend_python, join(o.repo_root, L"std_t98_rf_server.py"), args, {}, false}};
    }
    if (o.rf_mode != "local") {
        if (o.rf_token.size() < 16) return fail("RF access token must contain at least 16 bytes");
        for (auto& process : plan.processes) {
            for (const auto& item : plan.rf_ipc_environment) process.environment.push_back(item);
            if (process.name == "backend") process.environment.emplace_back("STD_T98_RF_TOKEN", o.rf_token);
            if (process.name == "backend" && !o.rf_metadata.empty()) process.environment.emplace_back("STD_T98_RF_METADATA", o.rf_metadata);
        }
    }
    return plan;
}

void apply_start(const StackOptions& o, StackPlan& plan, const std::string& marker) {
    for (auto& process : plan.processes) {
        if (process.name == "audio") {
            process.args.push_back("--stop-file");
            process.args.push_back(marker);
            if (!o.services_only) { process.args.push_back("--rf-args-json"); process.args.push_back(json_dumps_strings(o.backend_args)); }
        }
    }
    if (std::find(o.backend_args.begin(), o.backend_args.end(), "--dqpsk-rtcm") != o.backend_args.end() && o.rf_mode != "server")
        for (auto& process : plan.processes)
            if (process.name == "backend") { process.args.push_back("--rf-stop-file"); process.args.push_back(marker); }
}

}  // namespace t98
