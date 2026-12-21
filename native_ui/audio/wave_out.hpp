/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// A streaming 48 kHz mono 16 bit output through waveOut (WinMM): a few buffers in flight, write() blocks while all of them are playing, so the caller is paced by the device.
#pragma once
#include <cstdint>
#include <string>
#include <vector>

namespace t98 {
namespace audio {

class WaveOut {
public:
    WaveOut() = default;
    ~WaveOut();
    WaveOut(const WaveOut&) = delete;
    WaveOut& operator=(const WaveOut&) = delete;
    // `device`: a waveOut device number, or -1 for the system default. false with the reason in *error.
    bool open(int device, unsigned rate, std::string* error);
    // queues the samples (any length); waits for a free buffer for at most `timeout_ms`. false when the device failed or closed.
    bool write(const std::string& pcm, unsigned timeout_ms = 1000);
    // everything written has been played
    void drain();
    void close();
    // the waveOut device of a stored "name|api" speaker key ("" = none): the first output whose name is the same endpoint (MME cuts names at 31 characters), -1 when none
    static int find_device(const std::string& key);
    // the names of the waveOut outputs (the first is the system default mapper, not listed), in device order
    static std::vector<std::string> output_names();
    bool is_open() const { return handle_ != nullptr; }
    long long underflows() const { return underflows_; }

private:
    static constexpr int kBuffers = 3;
    void* handle_ = nullptr;   // HWAVEOUT
    void* event_ = nullptr;
    struct Slot;
    Slot* slots_ = nullptr;
    long long underflows_ = 0;
    int in_flight() const;
};

}  // namespace audio
}  // namespace t98
