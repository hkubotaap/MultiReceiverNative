/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// voicefixer_tool: stdin {"runtime_dir", "cpu_runtime", "in": float32 file (44.1 kHz mono), "out": float32 file, "gpu": bool} -> {"backend", "seconds"}.
// tests/test_voicefixer_native.py compares the restored audio with voicefixer's restore_inmem.
#include <windows.h>

#include <chrono>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "resample.hpp"
#include "voicefixer.hpp"

using json = nlohmann::ordered_json;

namespace {
std::wstring wide(const std::string& s) { return std::wstring(s.begin(), s.end()); }
}

namespace {
LONG WINAPI report(EXCEPTION_POINTERS* info) {   // where a crash inside onnxruntime happens
    HMODULE module = nullptr;
    char name[MAX_PATH] = "?";
    if (GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT, static_cast<LPCSTR>(info->ExceptionRecord->ExceptionAddress), &module)) GetModuleFileNameA(module, name, MAX_PATH);
    std::fprintf(stderr, "exception %08lx at %p (%s +%llx)", info->ExceptionRecord->ExceptionCode, info->ExceptionRecord->ExceptionAddress, name,
                 static_cast<unsigned long long>(reinterpret_cast<char*>(info->ExceptionRecord->ExceptionAddress) - reinterpret_cast<char*>(module)));
    std::fprintf(stderr, "\n");
    return EXCEPTION_EXECUTE_HANDLER;
}
}  // namespace

int main() {
    SetUnhandledExceptionFilter(report);
    try {
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        std::ifstream in(request["in"].get<std::string>(), std::ios::binary);
        const std::string bytes((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        std::vector<float> wav(bytes.size() / 4);
        std::copy(bytes.begin(), bytes.end(), reinterpret_cast<char*>(wav.data()));
        t98::voicefixer::VoiceFixerEngine engine(wide(request["dir"].get<std::string>()), wide(request.value("cpu_runtime", std::string())), request.value("gpu", true));
        const auto start = std::chrono::steady_clock::now();
        const auto out = engine.restore(wav);
        const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
        json extra = json::object();
        if (request.value("bench", false)) {   // timings: the networks of the run above, the second run on the same length, and other lengths in a row
            extra["first_networks"] = std::vector<double>{engine.last_seconds[0], engine.last_seconds[1], engine.last_seconds[2]};
            json lengths = json::array();
            for (const std::size_t n : {wav.size(), wav.size(), wav.size() * 7 / 10, wav.size() * 3 / 10, wav.size() * 7 / 10 + 5000}) {
                const std::vector<float> part(wav.begin(), wav.begin() + static_cast<std::ptrdiff_t>(std::min(n, wav.size())));
                const auto started = std::chrono::steady_clock::now();
                engine.restore(part);
                lengths.push_back({part.size(), std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count(), engine.last_seconds[1]});
            }
            extra["lengths"] = lengths;
            const auto r0 = std::chrono::steady_clock::now();
            t98::voicefixer::resample(t98::voicefixer::resample(wav, 44100, 48000), 48000, 44100);
            extra["resample_seconds"] = std::chrono::duration<double>(std::chrono::steady_clock::now() - r0).count();
        }
        std::ofstream file(request["out"].get<std::string>(), std::ios::binary);
        file.write(reinterpret_cast<const char*>(out.data()), static_cast<std::streamsize>(out.size() * 4));
        std::cout << json{{"ok", true}, {"backend", engine.backend()}, {"seconds", seconds}, {"samples", out.size()}, {"bench", extra}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
