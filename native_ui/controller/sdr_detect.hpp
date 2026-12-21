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
// The connected RTL-SDR / HackRF units (app/config_preview.detect_sdrs over core/rf/sdr_device.list_devices): sdrio.dll's sdr_list.
#pragma once
#include <string>
#include <vector>

namespace t98 {

struct DetectedUnit { std::string driver, label, serial; };
struct DetectResult {
    bool loaded = true;                   // false: the device layer could not be loaded (Python: devices None)
    std::vector<DetectedUnit> devices;
    std::string error;
};
DetectResult detect_sdrs(const std::string& app_root);

}  // namespace t98
