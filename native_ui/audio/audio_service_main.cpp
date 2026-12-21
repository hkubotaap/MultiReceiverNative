/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_service_native.exe: the audio service in C++ (std_t98_multi_audio_service.py), built up in steps (AUDIO_SERVICE_PLAN.md).
// Step 2: the plain AMBE+2 path plays (pipeline, mixer, waveOut) and records (recording thread). Step 1: the arguments, the connections (voice from the protocol service, key results from the secret service, the status publisher), the settings file,
// the stop file and the loop; the voice packets are decoded and counted. No sound yet.
#include <winsock2.h>
#include <windows.h>

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <algorithm>
#include <atomic>
#include <iterator>
#include <mutex>
#include <optional>
#include <set>
#include <string>
#include <thread>

extern "C" {
#include "ipc_tcp.h"
}

#include "channel_pipeline.hpp"
#include "deepfilter.hpp"
#include "health_log.hpp"
#include "ipc_client.hpp"
#include "listen_enhancer.hpp"
#include "recording_thread.hpp"
#include "wave_out.hpp"
#include "web_pcm.hpp"
#include "service_settings.hpp"
#include "voice_packets.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

namespace {

struct Args {
    bool headless = false;
    double gain = 4.0;
    std::string status_socket, audio_settings, record_dir, stop_file, rf_args_json = "[]", device, app_root;
};

std::string env(const char* name) {
    char* value = nullptr;
    std::size_t size = 0;
    std::string out;
    if (_dupenv_s(&value, &size, name) == 0 && value) out = value;
    free(value);
    return out;
}

double now_seconds() { using namespace std::chrono; return duration<double>(system_clock::now().time_since_epoch()).count(); }

class StatusLink {
public:
    bool open(const std::string& endpoint) {
        if (endpoint.empty()) return false;
        WSADATA data;
        WSAStartup(MAKEWORD(2, 2), &data);
        sockaddr_in address{};
        if (ipc_parse_endpoint(endpoint.c_str(), &address) != 0) return false;
        status_.socket = ipc_connect(&address, 50, 5000);
        if (status_.socket == INVALID_SOCKET) return false;
        ipc_nonblocking(status_.socket);
        status_.source = 2;   // STATUS_SOURCE_AUDIO
        return true;
    }
    void publish(int channel_id, const json& payload) {
        if (status_.socket == INVALID_SOCKET) return;
        const std::string text = payload.dump(-1, ' ', true);
        ipc_status_publish(channel_id, text.c_str(), text.size(), &status_);
    }
private:
    Status status_{INVALID_SOCKET, {nullptr, 0, 0}, 0, 0};
};

// the listening roles and playback options of the settings (the loop of std_t98_multi_audio_service.main applies them to AudioOutputWorker every turn)
std::set<int> channels_for(const json& options, const char* name) {
    std::set<int> out;
    const auto wanted = options.find(name);
    const auto freqs = options.find("frequencies");
    if (wanted == options.end() || !wanted->is_array() || wanted->empty() || freqs == options.end() || !freqs->is_object()) return out;
    for (const auto& [channel, frequency] : freqs->items()) {
        if (!frequency.is_number()) continue;
        for (const auto& w : *wanted) if (w.is_number() && w.get<double>() == frequency.get<double>()) { out.insert(std::atoi(channel.c_str())); break; }
    }
    return out;
}

void apply_to_mixer(LiveMixer& mixer, const json& options, double args_gain, double now) {
    auto number = [&](const char* key, double fallback) { const auto it = options.find(key); return it != options.end() && it->is_number() ? it->get<double>() : fallback; };
    auto flag = [&](const char* key, bool fallback) { const auto it = options.find(key); return it == options.end() ? fallback : (it->is_boolean() ? it->get<bool>() : (it->is_number() ? it->get<double>() != 0 : fallback)); };
    mixer.solo = channels_for(options, "solo_frequencies");
    mixer.mute = channels_for(options, "mute_frequencies");
    mixer.priority = channels_for(options, "priority_frequencies");
    mixer.duck_gain = number("priority_duck_percent", 25) / 100;
    mixer.prefill_frames = static_cast<int>(number("playback_buffer_frames", 4));
    mixer.max_playback = static_cast<long long>(number("max_playback_channels", 0));
    const auto mode = options.find("playback_mode");
    mixer.set_playback_mode(mode != options.end() && mode->is_string() ? mode->get<std::string>() : "simultaneous", now);
    mixer.gain = flag("voice_output", true) ? (flag("speaker_agc", true) ? 1.0 : args_gain) * number("volume", 1.0) : 0.0;
}

}  // namespace

int main(int argc, char** argv) {
    Args args;
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        auto value = [&]() -> std::string { return i + 1 < argc ? std::string(argv[++i]) : std::string(); };
        if (arg == "--headless") args.headless = true;
        else if (arg == "--status-socket") args.status_socket = value();
        else if (arg == "--audio-settings") args.audio_settings = value();
        else if (arg == "--record-dir") args.record_dir = value();
        else if (arg == "--stop-file") args.stop_file = value();
        else if (arg == "--rf-args-json") args.rf_args_json = value();
        else if (arg == "--device") args.device = value();
        else if (arg == "--app-root") args.app_root = value();
        else if (arg == "--gain") { const std::string text = value(); if (!text.empty()) args.gain = std::atof(text.c_str()); }
        else if (arg == "--latency") value();
    }
    if (args.app_root.empty()) {   // native_ui/bin/audio_service_native.exe beside ../../app
        wchar_t module[MAX_PATH] = {0};
        GetModuleFileNameW(nullptr, module, MAX_PATH);
        args.app_root = (std::filesystem::path(module).parent_path().parent_path().parent_path() / "app").u8string();
    }
    ServiceSettings settings(args.audio_settings, args.record_dir, args.app_root);
    const bool web_only = env("STD_T98_WEB_HEADLESS") == "1";
    const bool web_no_ai = env("STD_T98_WEB_NO_AI") == "1";
    // ipc/transport/_tcp.py: the fixed default ports of a local receiver
    const auto endpoint_of = [](const char* name, const char* fallback) { const std::string value = env(name); return value.empty() ? std::string(fallback) : value; };
    const std::string voice_endpoint = endpoint_of("STD_T98_MULTI_VOICE_SOCKET", "127.0.0.1:48812");
    IpcClient voice, secret_result, secret_request;
    std::string error;
    if (!voice.connect(voice_endpoint, 50, 30000, &error)) { std::cerr << error << "\n"; return 1; }
    const std::string result_endpoint = endpoint_of("STD_T98_MULTI_SECRET_RESULT_SOCKET", "127.0.0.1:48815");
    const bool have_secret = secret_result.connect(result_endpoint, 50, 3000, &error);   // without the secret service the calls stay scrambled
    const std::string request_endpoint = endpoint_of("STD_T98_MULTI_SECRET_REQUEST_SOCKET", "127.0.0.1:48814");
    const bool have_requests = have_secret && secret_request.connect(request_endpoint, 50, 3000, &error);
    StatusLink status;
    status.open(args.status_socket);

    LiveMixer mixer;
    std::mutex mixer_mutex;
    RecordingThread recorder([&](const std::string& message) { std::cerr << "recording: " << message << "\n"; });
    ListenEnhancer enhancer;
    // the AI noise suppression (DeepFilterNet3): the model loads in the background when the option is switched on, so neither the loop nor the speaker stalls while it starts
    std::unique_ptr<DeepFilter> denoiser;       // used with mixer_mutex held
    bool ai_on = false, ai_loading = false;
    std::string ai_error;
    std::thread ai_loader;
    mixer.denoise = [&](const std::string& pcm) { enhancer.configure(settings.values()); return enhancer.process(denoiser && ai_on ? denoiser->process(pcm) : pcm); };   // called with mixer_mutex held
    HealthLog health;   // dropouts and CPU, appended to %TEMP%/std-t98-audio-health.log; used with mixer_mutex held
    mixer.on_ran_dry = [&](int channel, double now) { health.ran_dry(channel, now); };
    ChannelPipelineSinks sinks;
    sinks.arrival = [&](int channel, long long missed, bool in_buffer, std::optional<double> rf_gap) { health.arrival(channel, missed, in_buffer, now_seconds(), rf_gap); };
    sinks.delivery = [&](double seconds) { health.delivery(seconds); };
    sinks.record = [&](const RecordingItem& item) { recorder.submit(item); };
    sinks.status = [&](int channel, const json& payload) { status.publish(channel, payload); };
    sinks.secret_request = [&](const SecretRequest& request) {
        std::string bytes, why;
        return have_requests && encode_secret_request(request, bytes, &why) && secret_request.send(bytes);
    };
    sinks.note_key = [&](int channel, long long session, long long key) { recorder.note_key(channel, session, key); };
    ChannelPipeline pipeline(mixer, settings, sinks);
    recorder.set_ralcwi_models(&pipeline.ralcwi_models());
    if (!web_no_ai) pipeline.ralcwi_models().start();   // the web receiver uses the conventional AMBE+2 decoder
    std::atomic<bool> running{true};
    std::atomic<int> wanted_device{args.device.empty() ? -1 : std::atoi(args.device.c_str())};   // the waveOut device the settings ask for
    std::string speaker_key = "";
    double speaker_retry_at = 0;
    bool speaker_missing = false;
    std::atomic<unsigned long> played_chunks{0}, output_errors{0};
    std::atomic<long long> underflows{0};
    std::atomic<double> render_max_ms{0};
    std::string output_reason;
    const auto web_pcm_manifest=(std::filesystem::u8path(settings.values()["data_dir"].get<std::string>())/"web_audio_tap.json").u8string();
    std::thread render([&] {   // the device writer: one 80 ms piece of the mix at a time; the device paces it
        WaveOut out;
        WebPcm web_pcm(web_pcm_manifest);
        std::string why;
        int device = wanted_device;
        // STD_T98_AUDIO_PCM_DUMP=<file>: the mix goes to a file (48 kHz int16 mono) instead of the speaker, for the tests
        const std::string dump_path = env("STD_T98_AUDIO_PCM_DUMP");
        std::ofstream dump;
        if (!dump_path.empty()) dump.open(dump_path, std::ios::binary);
        while (running && dump_path.empty() && !web_only && !out.open(device, 48000, &why)) { output_errors++; std::this_thread::sleep_for(std::chrono::milliseconds(500)); }
        while (running) {
            web_pcm.poll();
            if (!web_only && dump_path.empty() && wanted_device != device) { device = wanted_device; out.close(); while (running && !out.open(device, 48000, &why)) { output_errors++; std::this_thread::sleep_for(std::chrono::milliseconds(500)); } }
            std::optional<Rendered> piece;
            {
                std::lock_guard<std::mutex> lock(mixer_mutex);
                const json& values = settings.values();
                (void)values;
                const auto started = std::chrono::steady_clock::now();
                piece = mixer.render(now_seconds());
                if (piece) render_max_ms = std::max(render_max_ms.load(), std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - started).count());
                if (piece && piece->denoised && !mixer.has_pending()) {   // the speaker went idle: the last ~40 ms still inside the model, then the next call starts from silence
                    if (denoiser && ai_on) piece->pcm += enhancer.process(denoiser->flush());
                    enhancer.reset();
                }
            }
            if (!piece || piece->pcm.empty()) { std::this_thread::sleep_for(std::chrono::milliseconds(10)); continue; }
            web_pcm.publish(piece->pcm);
            if (!dump_path.empty()) { dump.write(piece->pcm.data(), static_cast<std::streamsize>(piece->pcm.size())); dump.flush(); }
            else if (web_only) std::this_thread::sleep_for(std::chrono::microseconds(piece->pcm.size() * 1000000 / 96000));
            else if (!out.write(piece->pcm)) { output_errors++; out.open(device, 48000, &why); }
            played_chunks++;
            underflows = out.underflows();
        }
        out.drain();
    });
    unsigned long bursts = 0, bad = 0, secret_results = 0;
    const std::string interval_text = env("STD_T98_AUDIO_REPORT_SEC");
    const double interval = interval_text.empty() ? 5.0 : std::atof(interval_text.c_str());
    double next_report = now_seconds() + interval;
    IpcClient* clients[2] = {&voice, have_secret ? &secret_result : nullptr};
    while (true) {
        if (!args.stop_file.empty() && std::filesystem::exists(std::filesystem::path(args.stop_file))) break;
        wait_readable(clients, 2, 100);
        {
            std::lock_guard<std::mutex> lock(mixer_mutex);
            const double now = now_seconds();
            const json& values = settings.poll(now);
            apply_to_mixer(mixer, values, args.gain, now);
            const auto ai = values.find("ai_denoise");
            const bool want_ai = !web_no_ai && ai != values.end() && ((ai->is_boolean() && ai->get<bool>()) || (ai->is_number() && ai->get<double>() != 0));
            if (want_ai != ai_on) {
                ai_on = want_ai;
                if (!ai_on) denoiser.reset();
                else if (!denoiser && !ai_loading && ai_error.empty()) {
                    ai_loading = true;
                    if (ai_loader.joinable()) ai_loader.join();
                    ai_loader = std::thread([&, app_root = args.app_root] {
                        std::unique_ptr<DeepFilter> built;
                        std::string failure;
                        try {
                            namespace fs = std::filesystem;
                            const std::string dll_override = env("STD_T98_ONNXRUNTIME_DLL"), model_override = env("STD_T98_DEEPFILTER_MODEL");
                            const fs::path dll = dll_override.empty() ? fs::u8path(app_root).parent_path() / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll" : fs::u8path(dll_override);
                            const fs::path model = model_override.empty() ? fs::u8path(app_root) / "vendor" / "deepfilternet" / "denoiser_model.onnx" : fs::u8path(model_override);
                            for (const fs::path& needed : {dll, model}) if (!fs::exists(needed)) throw std::runtime_error("missing " + needed.u8string());
                            built = std::make_unique<DeepFilter>(std::make_shared<DeepFilterModel>(dll.wstring(), model.wstring()));
                        } catch (const std::exception& e) { failure = e.what(); }
                        std::lock_guard<std::mutex> lock(mixer_mutex);
                        ai_loading = false;
                        if (built) denoiser = std::move(built); else { ai_error = failure; std::cerr << "AI noise suppression unavailable: " << failure << "\n"; }
                    });
                }
            }
            const std::string key = values.contains("speaker_device") && values["speaker_device"].is_string() ? values["speaker_device"].get<std::string>() : "";
            if (key != speaker_key || (speaker_missing && now >= speaker_retry_at)) {   // a speaker that is not connected falls back to the default and is looked for again every 5 s
                speaker_key = key;
                speaker_retry_at = now + 5.0;
                const int found = key.empty() ? -1 : WaveOut::find_device(key);
                speaker_missing = !key.empty() && found < 0;
                wanted_device = key.empty() || found < 0 ? (args.device.empty() ? -1 : std::atoi(args.device.c_str())) : found;
            }
        }
        std::string message;
        while (voice.try_recv(message)) {
            VoiceBurst burst;
            if (decode_voice_burst(message, burst, &error)) {
                ++bursts;
                std::lock_guard<std::mutex> lock(mixer_mutex);
                try { pipeline.burst(burst, settings.values(), now_seconds()); } catch (const std::exception& e) { std::cerr << "voice burst: " << e.what() << "\n"; }
            } else { ++bad; if (!args.headless) std::cerr << "voice packet: " << error << "\n"; }
        }
        if (have_secret) while (secret_result.try_recv(message)) {
            SecretResult result;
            if (decode_secret_result(message, result, &error)) {
                ++secret_results;
                std::lock_guard<std::mutex> lock(mixer_mutex);
                pipeline.secret_result(result);
            } else ++bad;
        }
        { std::lock_guard<std::mutex> lock(mixer_mutex); try { pipeline.idle(now_seconds()); } catch (const std::exception& e) { std::cerr << "idle: " << e.what() << "\n"; } }
        {   // the dropout log: a line when the interval had trouble, a heartbeat once a minute otherwise
            std::optional<std::string> line;
            bool pending = false;
            {
                std::lock_guard<std::mutex> lock(mixer_mutex);
                line = health.collect(now_seconds(), underflows.load(), static_cast<long long>(mixer.queue_trim_events()));
                pending = mixer.has_pending();
            }
            if (line) {
                MEMORYSTATUSEX memory{};
                memory.dwLength = sizeof(memory);
                *line += " | ready=" + std::to_string(pending ? 1 : 0) + " prep_max=" + std::to_string(static_cast<long long>(render_max_ms.exchange(0) + 0.5)) + "ms";
                if (GlobalMemoryStatusEx(&memory)) *line += " mem_free=" + std::to_string(memory.ullAvailPhys / (1024 * 1024)) + "MB";
                health.append(*line);
            }
        }
        if (voice.closed()) { std::cerr << "the protocol service closed the voice connection\n"; running = false; render.join(); if (ai_loader.joinable()) ai_loader.join(); recorder.stop(); return 1; }
        if (now_seconds() >= next_report) {
            next_report = now_seconds() + interval;
            // key=value only, as the Python service's summary: any free text makes the process chip say 要確認
            long long pending = 0, trims = 0;
            { std::lock_guard<std::mutex> lock(mixer_mutex); pending = mixer.pending_bytes(); trims = static_cast<long long>(mixer.queue_trim_events()); }
            const std::string summary = "rx=" + std::to_string(bursts) + " bad=" + std::to_string(bad) + " keys=" + std::to_string(secret_results) + " q=" + std::to_string(pending) + "B trim=" + std::to_string(trims) +
                                        " write=" + std::to_string(played_chunks.load()) + " under=" + std::to_string(underflows.load()) + " err=" + std::to_string(output_errors.load()) + " prep_max=" + std::to_string(static_cast<long long>(render_max_ms.load() + 0.5)) + "ms";
            status.publish(0, {{"event", "service_metrics"}, {"summary", summary},
                               {"voice_bursts", bursts}, {"recording", settings.values()["recording"]}, {"voice_output", settings.values()["voice_output"]}});
        }
    }
    running = false;
    render.join();
    if (ai_loader.joinable()) ai_loader.join();
    recorder.stop();
    return 0;
}
