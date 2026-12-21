/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "wave_out.hpp"

#include <windows.h>
#include <mmsystem.h>

#include <vector>

namespace t98 {
namespace audio {

struct WaveOut::Slot {
    WAVEHDR header{};
    std::vector<char> data;
    bool queued = false;
};

namespace {
std::string to_utf8(const wchar_t* text) { char out[512] = {0}; WideCharToMultiByte(CP_UTF8, 0, text, -1, out, sizeof(out) - 1, nullptr, nullptr); return out; }
std::string lower(std::string s) { for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c))); return s; }
std::string trim(const std::string& s) { const auto b = s.find_first_not_of(" 	"); if (b == std::string::npos) return ""; return s.substr(b, s.find_last_not_of(" 	") - b + 1); }
// radio_bench._same_endpoint: host APIs name one endpoint differently
bool same_endpoint(const std::string& a_in, const std::string& b_in) {
    const std::string a = lower(trim(a_in)), b = lower(trim(b_in));
    const std::size_t n = std::min(a.size(), b.size());
    return n >= 8 && (a.compare(0, n, b, 0, n) == 0 || a.find(b) != std::string::npos || b.find(a) != std::string::npos);
}
}  // namespace

int WaveOut::find_device(const std::string& key) {
    const std::string name = key.substr(0, key.find('|'));
    if (name.empty()) return -1;
    const UINT count = waveOutGetNumDevs();
    for (UINT i = 0; i < count; ++i) {
        WAVEOUTCAPSW caps{};
        if (waveOutGetDevCapsW(i, &caps, sizeof(caps)) != MMSYSERR_NOERROR) continue;
        if (same_endpoint(to_utf8(caps.szPname), name)) return static_cast<int>(i);
    }
    return -1;
}

std::vector<std::string> WaveOut::output_names() {
    std::vector<std::string> names;
    const UINT count = waveOutGetNumDevs();
    for (UINT i = 0; i < count; ++i) {
        WAVEOUTCAPSW caps{};
        if (waveOutGetDevCapsW(i, &caps, sizeof(caps)) == MMSYSERR_NOERROR) names.push_back(to_utf8(caps.szPname));
    }
    return names;
}

WaveOut::~WaveOut() { close(); }

bool WaveOut::open(int device, unsigned rate, std::string* error) {
    close();
    WAVEFORMATEX format{};
    format.wFormatTag = WAVE_FORMAT_PCM;
    format.nChannels = 1;
    format.nSamplesPerSec = rate;
    format.wBitsPerSample = 16;
    format.nBlockAlign = 2;
    format.nAvgBytesPerSec = rate * 2;
    event_ = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    HWAVEOUT handle = nullptr;
    const MMRESULT result = waveOutOpen(&handle, device < 0 ? WAVE_MAPPER : static_cast<UINT>(device), &format, reinterpret_cast<DWORD_PTR>(event_), 0, CALLBACK_EVENT);
    if (result != MMSYSERR_NOERROR) {
        wchar_t text[MAXERRORLENGTH] = {0};
        waveOutGetErrorTextW(result, text, MAXERRORLENGTH);
        if (error) { char utf8[512] = {0}; WideCharToMultiByte(CP_UTF8, 0, text, -1, utf8, sizeof(utf8) - 1, nullptr, nullptr); *error = utf8; }
        CloseHandle(event_);
        event_ = nullptr;
        return false;
    }
    handle_ = handle;
    slots_ = new Slot[kBuffers];
    return true;
}

int WaveOut::in_flight() const {
    int n = 0;
    for (int i = 0; i < kBuffers; ++i) if (slots_[i].queued && !(slots_[i].header.dwFlags & WHDR_DONE)) ++n;
    return n;
}

bool WaveOut::write(const std::string& pcm, unsigned timeout_ms) {
    if (!handle_) return false;
    std::size_t offset = 0;
    const std::size_t piece = 7680;   // one 80 ms burst per buffer
    while (offset < pcm.size()) {
        Slot* free_slot = nullptr;
        const DWORD start = GetTickCount();
        while (!free_slot) {
            for (int i = 0; i < kBuffers && !free_slot; ++i) {
                Slot& slot = slots_[i];
                if (!slot.queued) { free_slot = &slot; break; }
                if (slot.header.dwFlags & WHDR_DONE) { waveOutUnprepareHeader(static_cast<HWAVEOUT>(handle_), &slot.header, sizeof(WAVEHDR)); slot.queued = false; free_slot = &slot; }
            }
            if (free_slot) break;
            if (GetTickCount() - start > timeout_ms) return handle_ != nullptr;
            WaitForSingleObject(event_, 20);
        }
        if (in_flight() == 0 && offset == 0) ++underflows_;   // the device had run dry
        const std::size_t n = std::min(piece, pcm.size() - offset);
        free_slot->data.assign(pcm.data() + offset, pcm.data() + offset + n);
        free_slot->header = WAVEHDR{};
        free_slot->header.lpData = free_slot->data.data();
        free_slot->header.dwBufferLength = static_cast<DWORD>(n);
        if (waveOutPrepareHeader(static_cast<HWAVEOUT>(handle_), &free_slot->header, sizeof(WAVEHDR)) != MMSYSERR_NOERROR) return false;
        if (waveOutWrite(static_cast<HWAVEOUT>(handle_), &free_slot->header, sizeof(WAVEHDR)) != MMSYSERR_NOERROR) { waveOutUnprepareHeader(static_cast<HWAVEOUT>(handle_), &free_slot->header, sizeof(WAVEHDR)); return false; }
        free_slot->queued = true;
        offset += n;
    }
    return true;
}

void WaveOut::drain() {
    if (!handle_) return;
    for (int tries = 0; tries < 100 && in_flight() > 0; ++tries) WaitForSingleObject(event_, 20);
}

void WaveOut::close() {
    if (handle_) {
        waveOutReset(static_cast<HWAVEOUT>(handle_));
        for (int i = 0; i < kBuffers; ++i) if (slots_[i].queued) waveOutUnprepareHeader(static_cast<HWAVEOUT>(handle_), &slots_[i].header, sizeof(WAVEHDR));
        waveOutClose(static_cast<HWAVEOUT>(handle_));
        handle_ = nullptr;
    }
    delete[] slots_;
    slots_ = nullptr;
    if (event_) { CloseHandle(event_); event_ = nullptr; }
}

}  // namespace audio
}  // namespace t98
