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

namespace t98 {
struct MetadataSummary {
    unsigned count=0;
    std::uint64_t upper_bound=0;
    unsigned available=0;
};
MetadataSummary write_recording_metadata(const std::filesystem::path& raw,
    const std::filesystem::path& edu,const std::filesystem::path& map,
    const std::filesystem::path& output,const std::atomic<bool>& cancelled);
}
