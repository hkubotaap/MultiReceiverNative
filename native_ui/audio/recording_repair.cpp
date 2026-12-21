/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "recording_repair.hpp"

#include <windows.h>

#include <algorithm>
#include <chrono>
#include <fstream>
#include <memory>
#include <stdexcept>

#include "ambe_call.hpp"
#include "call_recording.hpp"
#include "listening_dsp.h"

namespace t98 {
namespace audio {
using json = nlohmann::ordered_json;
namespace fs = std::filesystem;

namespace {
constexpr double kInitialSpeechAgcGain = 3.2;
constexpr size_t kQueueLimit = 128;

[[noreturn]] void win_error(const std::string& what, unsigned long code) { throw std::runtime_error(what + " (Win32 " + std::to_string(code) + ")"); }

struct HandleGuard {
    HANDLE handle = INVALID_HANDLE_VALUE;
    ~HandleGuard() { if (handle != INVALID_HANDLE_VALUE) CloseHandle(handle); }
};

// the private stage files of one repair: deleted at the end unless kept (listening_dsp_repair_stages_*)
class Stages {
public:
    Stages() : handle_(listening_dsp_repair_stages_create()) { if (!handle_) throw std::runtime_error("Native repair stage allocation failed"); }
    ~Stages() { listening_dsp_repair_stages_destroy(handle_); }
    Stages(const Stages&) = delete;
    Stages& operator=(const Stages&) = delete;
    fs::path stage(const fs::path& path) {
        const std::wstring directory = fs::absolute(path.parent_path()).wstring();
        std::wstring prefix = path.filename().wstring().substr(0, 3);
        if (prefix.empty()) prefix = L"t98";
        uint32_t error = 0;
        const wchar_t* name = listening_dsp_repair_stages_add(handle_, directory.c_str(), prefix.c_str(), &error);
        if (!name) win_error("cannot create a repair stage in " + path.parent_path().u8string(), error);
        return fs::path(name);
    }
    void keep(const fs::path& path) { listening_dsp_repair_stages_keep(handle_, fs::absolute(path).wstring().c_str()); }
private:
    void* handle_;
};

std::vector<std::pair<unsigned long long, unsigned long long>> stamps(const fs::path (&paths)[3]) {
    std::wstring names[3] = {fs::absolute(paths[0]).wstring(), fs::absolute(paths[1]).wstring(), fs::absolute(paths[2]).wstring()};
    const wchar_t* list[3] = {names[0].c_str(), names[1].c_str(), names[2].c_str()};
    uint64_t values[6];
    if (listening_dsp_repair_source_stamps(list, 3, values)) throw std::runtime_error("cannot read the recording's file times");
    return {{values[0], values[1]}, {values[2], values[3]}, {values[4], values[5]}};
}

std::string read_file(const fs::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open " + path.u8string());
    return std::string(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
}

bool all_blank(const std::string& line) {   // `not line.strip()` (ASCII whitespace; the rows are JSON)
    for (unsigned char c : line) if (c != ' ' && c != '\t' && c != '\r' && c != '\n' && c != '\v' && c != '\f') return false;
    return true;
}

// The decoder's view of one recorded burst (core.audio.offline_render._packet with secret=True)
VoiceBurst packet_of(unsigned long long index, const std::string& payload, const json& row) {
    const json empty = json::object();
    const auto object = [&](const char* key) -> const json& { const auto it = row.find(key); return it != row.end() && it->is_object() && !it->empty() ? *it : empty; };
    const json& rich = object("rich");
    const json& sacch = object("sacch");
    const auto truthy = [](const json& v) { return v.is_boolean() ? v.get<bool>() : v.is_number() ? v.get<double>() != 0 : v.is_string() ? !v.get<std::string>().empty() : !(v.is_null() || v.empty()); };
    const auto value = [&](const json& object_, const char* key, const json& fallback) { const auto it = object_.find(key); return it == object_.end() ? fallback : *it; };
    VoiceBurst packet;
    packet.sequence = static_cast<std::uint32_t>(index);
    packet.channel_id = 1;
    packet.call_stat = 1;
    packet.key_id = 0;
    packet.burst_index = static_cast<std::uint32_t>(index);
    packet.payload_format = kVoiceFormatRaw3600;
    packet.payload = payload;
    json quality = json::object();
    quality["crc_ok"] = truthy(value(sacch, "crcOK", true));
    quality["parity_ok"] = truthy(value(rich, "parityOK", true));
    quality["mode"] = value(rich, "M", 3);
    long long missed = 0;
    if (const auto it = row.find("missed"); it != row.end() && truthy(*it)) missed = it->is_number() ? static_cast<long long>(it->get<double>()) : (it->is_boolean() ? 1 : 0);
    quality["missed"] = missed;
    if (const auto it = row.find("codec"); it != row.end() && truthy(*it)) quality["codec"] = *it;
    if (const auto it = row.find("soft_fec"); it != row.end() && truthy(*it)) quality["soft_fec"] = *it;
    if (const auto it = row.find("soft_bits"); it != row.end() && it->is_string()) quality["soft_bits"] = *it;
    if (const auto it = row.find("recovered"); it != row.end() && truthy(*it)) quality["recovered"] = true;
    packet.quality = quality;
    return packet;
}
}  // namespace

bool repair_key_waiting_wav(const RepairJob& job) {
    if (!job.key || !valid_secret_key(job.key)) throw std::invalid_argument("Invalid recording key");
    const fs::path paths[3] = {job.raw, job.edu, job.wav};
    const auto before = stamps(paths);                                           // SourceSnapshot
    uint64_t samples = 0;
    {
        uint32_t error = 0;
        const int result = listening_dsp_repair_wave_frames(fs::absolute(job.wav).wstring().c_str(), &samples, &error);
        if (result < 0) win_error("cannot read " + job.wav.u8string(), error);
        if (result != 0) throw std::runtime_error("Unexpected recording WAV format");
    }
    Stages stages;
    const fs::path wav_stage = stages.stage(job.wav), edu_stage = stages.stage(job.edu);

    AmbeCall decoder(kInitialSpeechAgcGain);
    decoder.set_secret(true);
    json settings = job.options.is_object() ? job.options : json::object();
    settings["listen_preserve_audio"] = false;

    const std::string raw = read_file(job.raw);
    if (raw.size() < 52) throw std::runtime_error("Expected a closed secret T98RAW03 recording");
    std::string text = read_file(job.edu);
    {   // universal newlines
        std::string normal;
        normal.reserve(text.size());
        for (size_t i = 0; i < text.size(); ++i) {
            if (text[i] == '\r') { normal.push_back('\n'); if (i + 1 < text.size() && text[i + 1] == '\n') ++i; }
            else normal.push_back(text[i]);
        }
        text = std::move(normal);
    }

    bool waited = false;
    {
        HandleGuard wav_file, edu_file;
        for (const auto& [stage, file] : {std::pair<const fs::path&, HandleGuard&>{wav_stage, wav_file}, {edu_stage, edu_file}}) {
            file.handle = CreateFileW(stage.c_str(), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
            if (file.handle == INVALID_HANDLE_VALUE) win_error("cannot open " + stage.u8string(), GetLastError());
        }
        uint32_t error = 0;
        void* output = listening_dsp_repair_output_create(wav_file.handle, edu_file.handle, &error);
        if (!output) win_error("cannot start the repair output", error);
        struct OutputGuard { void* handle; ~OutputGuard() { listening_dsp_repair_output_destroy(handle); } } output_guard{output};
        if (listening_dsp_repair_job_begin(output, reinterpret_cast<const uint8_t*>(raw.data()), 52, samples)) throw std::runtime_error("Expected a closed secret T98RAW03 recording");
        const uint64_t* progress = listening_dsp_repair_job_progress(output);
        if (!progress) throw std::runtime_error("Missing native repair job state");
        size_t raw_at = 52;
        size_t at = 0;
        while (at < text.size()) {
            size_t end = text.find('\n', at);
            const bool last = end == std::string::npos;
            std::string line = text.substr(at, last ? std::string::npos : end - at);
            at = last ? text.size() : end + 1;
            if (all_blank(line)) continue;
            json row = json::parse(line);
            if (!row.is_object()) throw std::runtime_error("Invalid recording metadata");
            std::string pcm_bytes;
            uint32_t flags = 0;
            const auto type = row.find("type"), f = row.find("F");
            const bool frame = type != row.end() && type->is_string() && *type == "frame" && f != row.end() && ((f->is_number() && f->get<double>() == 1) || (f->is_boolean() && f->get<bool>()));
            if (frame) {
                if (raw.size() - raw_at < 36) throw std::runtime_error("RAW/EDU recording mismatch");
                const std::string payload = raw.substr(raw_at, 36);
                raw_at += 36;
                json previous = nullptr;
                if (const auto it = row.find("capture_playback"); it != row.end()) previous = *it;
                else if (const auto play = row.find("playback"); play != row.end()) previous = *play;
                bool frame_waited = false;
                if (previous.is_object()) {
                    const auto reason = previous.find("reason");
                    frame_waited = reason != previous.end() && reason->is_string() && (*reason == "Key required" || *reason == "Call state pending");
                    row["capture_playback"] = previous;
                }
                const VoiceBurst packet = packet_of(progress[0], payload, row);
                DecodedBurst decoded;
                std::string why;
                if (!decoder.takes(packet) || !decoder.decode(packet, job.key, settings, decoded, &why)) throw std::runtime_error("Recording decoder did not produce one complete burst");
                std::vector<std::string> actions = decoder.recording_actions();
                if (decoded.pcm.size() != 640 || std::find(actions.begin(), actions.end(), "UNAVAILABLE") != actions.end()) throw std::runtime_error("Recording decoder did not produce one complete burst");
                pcm_bytes.assign(reinterpret_cast<const char*>(decoded.pcm.data()), decoded.pcm.size() * 2);
                row["playback"] = json{{"actions", actions}, {"reason", decoder.last_reason()}, {"scope", "saved_pcm"}, {"key_restored", true}};
                flags = 1 | (frame_waited ? 2u : 0u);
            }
            const std::string out = py_dumps(row) + "\n";
            error = listening_dsp_repair_job_row(output, reinterpret_cast<const uint8_t*>(pcm_bytes.data()), pcm_bytes.size(), reinterpret_cast<const uint8_t*>(out.data()), out.size(), flags);
            if (error) win_error("cannot write the repair stage", error);
        }
        if (listening_dsp_repair_job_check(output, raw_at < raw.size() ? 1 : 0)) throw std::runtime_error("Recording timeline changed");
        error = listening_dsp_repair_output_finish(output);
        if (error) win_error("cannot finish the repair stage", error);
        waited = progress[1] != 0;
    }
    if (!waited) return false;
    if (stamps(paths) != before) throw std::runtime_error("Recording changed during key restoration");
    const fs::path backup = stages.stage(job.wav);
    const std::wstring names[5] = {fs::absolute(job.wav).wstring(), fs::absolute(job.edu).wstring(), fs::absolute(wav_stage).wstring(), fs::absolute(edu_stage).wstring(), fs::absolute(backup).wstring()};
    uint32_t phase = 0, rollback = 0;
    const uint32_t error = listening_dsp_repair_publish(names[0].c_str(), names[1].c_str(), names[2].c_str(), names[3].c_str(), names[4].c_str(), &phase, &rollback);
    if (phase == 4) {
        stages.keep(backup);
        win_error("Original WAV retained at " + backup.u8string() + "; rollback failed", rollback);
    }
    if (error) win_error("cannot publish the repaired recording (phase " + std::to_string(phase) + ")", error);
    return true;
}

RecordingRepairWorker::RecordingRepairWorker(std::function<void(const std::string&)> on_error, std::function<bool(const RepairJob&)> repair)
    : on_error_(std::move(on_error)), repair_(repair ? std::move(repair) : std::function<bool(const RepairJob&)>(repair_key_waiting_wav)) {}

RecordingRepairWorker::~RecordingRepairWorker() { close(); }

void RecordingRepairWorker::submit(const RepairJob& job) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (closed_) return;
    if (queue_.size() >= kQueueLimit) { if (on_error_) on_error_("録音WAVの再復号待ちが満杯です。RAWと現在のWAVは保持しています。"); return; }
    queue_.push_back(job);
    if (!thread_.joinable()) thread_ = std::thread([this] { run(); });
    wake_.notify_one();
}

int RecordingRepairWorker::completed() const { std::lock_guard<std::mutex> lock(mutex_); return completed_; }

void RecordingRepairWorker::run() {
    for (;;) {
        RepairJob job;
        {
            std::unique_lock<std::mutex> lock(mutex_);
            wake_.wait(lock, [&] { return stopping_ || !queue_.empty(); });
            if (queue_.empty()) return;   // stopping, nothing left
            job = std::move(queue_.front());
            queue_.pop_front();
        }
        try {
            const bool done = repair_(job);
            std::lock_guard<std::mutex> lock(mutex_);
            completed_ += done ? 1 : 0;
        } catch (const std::exception& e) {
            if (on_error_) on_error_("録音WAVの再復号に失敗しました (" + job.raw.filename().u8string() + "): " + e.what());
        }
    }
}

void RecordingRepairWorker::close() {
    {
        std::lock_guard<std::mutex> lock(mutex_);
        closed_ = true;
        stopping_ = true;
    }
    wake_.notify_all();
    if (thread_.joinable()) thread_.join();   // what is queued is finished first
}

}  // namespace audio
}  // namespace t98
