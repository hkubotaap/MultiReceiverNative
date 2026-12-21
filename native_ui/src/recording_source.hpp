/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#pragma once
#include <atomic>
#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

namespace t98 {
struct RecordingOptions {
    std::uint32_t key=0;
    bool soft=true,fill=true,recovered=true;
};
std::uint32_t recording_key(const std::string& text);
std::vector<std::filesystem::path> recording_files(const std::filesystem::path& data);
std::vector<std::int16_t> recording_pcm(const std::filesystem::path& distribution,
    const std::filesystem::path& data,const std::filesystem::path& raw,
    const RecordingOptions& options,const std::atomic<bool>& cancelled);
void recording_wav(const std::filesystem::path& path,const std::vector<std::int16_t>& pcm);
}
