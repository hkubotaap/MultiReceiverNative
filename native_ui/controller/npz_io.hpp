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
// A small NumPy .npz reader and writer for the usage monitor's congestion history (monitor/occupancy.npz): the reader takes the stored and
// the deflated members np.savez_compressed writes (the C part native_ui/src/npz_reader.c inflates them), the writer stores them uncompressed,
// which np.load reads as well.
#pragma once
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace t98 {

struct NpyArray {
    std::string descr;                 // "<f8" "<i4" "<i8" ...
    std::vector<std::int64_t> shape;   // empty for a scalar
    std::string bytes;                 // C order, little endian
};

// every member "<name>.npy" of the file as name -> array; false when the file cannot be read as an .npz
bool read_npz(const std::string& path, std::map<std::string, NpyArray>& arrays);
// the members in the given order (name, array); false when the file cannot be written. The file is replaced as a whole (temp file, then rename).
bool write_npz(const std::string& path, const std::vector<std::pair<std::string, NpyArray>>& arrays);

}  // namespace t98
