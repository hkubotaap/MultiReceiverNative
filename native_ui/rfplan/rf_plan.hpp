/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The RF backend's start-up plan in C++: what `std_t98_30ch_multi_rf_backend.py --write-plan` writes for rf_backend.exe (test3.pipeline_plan), built from the
// backend's own command line without the Python, GNU Radio or the radio: the configuration (profile, command line, band), the derived rates, the filter taps,
// the channel bank, the correlator, the SDR, the gain control and the monitors. Compared with the Python plan on many command lines (tests/test_rfplan_plan.py).
#pragma once
#include <functional>
#include <string>
#include <vector>

#include "json.hpp"

namespace t98 {
namespace rfplan {

struct PlanEnvironment {
    std::string distribution_root;        // the folder with config\ and data\ (the unit calibration, the user bands)
    std::string custom_bands;             // the user bands file ("" = none); STD_T98_CUSTOM_BANDS overrides it when set
    bool program_exists = true;           // rf_backend.exe is there (tests say so without the file)
    // --rf-remote: the RF IQ server's stream metadata (JSON text) for host and port, or false with the reason in `error`. Unset: the server is asked
    // (core/rf/remote_iq.py's handshake, the token from STD_T98_RF_TOKEN).
    std::function<bool(const std::string& host, int port, std::string& metadata, std::string& error)> remote_metadata;
};

struct PlanResult {
    enum class Kind { Plan, NotUsed, Error } kind = Kind::Error;
    nlohmann::ordered_json plan;          // Kind::Plan
    std::string message;                  // Kind::NotUsed: the reasons; Kind::Error: what the Python backend would have raised
};

// `args`: the backend's arguments after the script name (--write-plan and its path may be among them: they only end up in the plan's "args")
PlanResult build_plan(const std::vector<std::string>& args, const PlanEnvironment& environment);

}  // namespace rfplan
}  // namespace t98
