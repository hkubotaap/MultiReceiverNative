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
// ゲインの動き (stage 4h-1): the C++ twin of app/gain_history.py. The last 10 minutes of the RF backend's gain_state, kept while receiving and sent while
// the window is open. Replayed against the Python (tests/test_controller_gain_history.py).
#pragma once
#include <deque>
#include <optional>
#include <utility>

#include "json.hpp"

namespace t98 {

class GainHistory {
public:
    static constexpr double HistorySec = 600.0;
    bool feed(const nlohmann::json& state, double now);   // true when the report was new and well formed
    void clear();
    // the `gain_monitor` status value: the latest report, the thresholds and the points [age s, dBFS, clip, gain, decision, step, squelch]
    nlohmann::ordered_json view(double now) const;

private:
    std::deque<std::pair<double, nlohmann::json>> entries_;   // (monotonic, state)
    std::optional<double> last_seq_;
};

}  // namespace t98
