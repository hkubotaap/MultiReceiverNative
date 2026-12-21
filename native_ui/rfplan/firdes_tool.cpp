/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// rfplan_firdes: stdin {"op": ..., args} -> {"taps": [...]} for tests/test_rfplan_firdes.py
//   low_pass {gain, fs, cutoff, trans, window, beta}, low_pass_2 {gain, fs, cutoff, trans, attenuation, window, beta}, resampler {interp, decim, fractional_bw}, rx {fs, sym_rate, alpha, ntaps}, kaiser {n, beta}
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "rf_firdes.hpp"

using json = nlohmann::ordered_json;
using namespace t98::rfplan;

int main() {
    try {
        const json r = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const std::string op = r["op"];
        const auto win = [&] { return static_cast<Window>(r.value("window", 0)); };
        std::vector<float> taps;
        if (op == "low_pass") taps = low_pass(r["gain"], r["fs"], r["cutoff"], r["trans"], win(), r.value("beta", 6.76));
        else if (op == "low_pass_2") taps = low_pass_2(r["gain"], r["fs"], r["cutoff"], r["trans"], r["attenuation"], win(), r.value("beta", 6.76));
        else if (op == "resampler") taps = design_resampler_filter(r["interp"], r["decim"], r.value("fractional_bw", 0.0));
        else if (op == "rx") taps = make_rx_taps(r["fs"], r["sym_rate"], r["alpha"], r["ntaps"]);
        else if (op == "kaiser") { const auto w = kaiser(r["n"], r["beta"]); taps.assign(w.begin(), w.end()); }
        std::cout << json{{"ok", true}, {"taps", taps}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
