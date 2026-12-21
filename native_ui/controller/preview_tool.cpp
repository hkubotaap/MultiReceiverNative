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
// controller_preview: stdin {"profile", "band", "freq_err" (number or null), "custom_bands", "calibration", "plan_profile"} -> {preview: {ok, summary, error}, overview}.
// tests/test_controller_profile_view.py compares it with app.config_preview.preview_config and core.rf.reception_plan.overview.
#include <fstream>
#include <iostream>
#include <iterator>

#include "config_preview.hpp"
#include "reception_plan.hpp"
#include "toml.hpp"
#include "u8fs.hpp"

using json = nlohmann::ordered_json;
using namespace t98;

int main() {
    try {
        const nlohmann::json request = nlohmann::json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const std::string profile = request.value("profile", std::string()), band = request.value("band", std::string()), custom = request.value("custom_bands", std::string());
        std::optional<double> override_hz;
        if (request.contains("freq_err") && request["freq_err"].is_number()) override_hz = request["freq_err"].get<double>();
        const auto result = preview::preview_config(profile, override_hz, band, custom, request.value("calibration", std::string()));
        json out = {{"preview", {{"ok", result.ok}, {"summary", result.summary}, {"error", result.error}}}};
        // the reception overview of the profile
        nlohmann::json plan = parse_reception(nullptr);
        std::string error;
        bool editable = !profile.empty();
        if (!profile.empty()) {
            std::ifstream in(P(profile), std::ios::binary);
            nlohmann::json document;
            std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
            try {
                if (!parse_toml(text, document, &error)) throw std::runtime_error(error);
                plan = parse_reception(document.contains("reception") ? document["reception"] : nlohmann::json(nullptr));
                error.clear();
            } catch (const std::exception& e) { error = e.what(); plan = parse_reception(nullptr); }
        }
        out["overview"] = preview::overview(plan, error, editable, band, load_bands(custom));
        std::cout << json{{"ok", true}, {"result", out}}.dump() << std::endl;
    } catch (const std::exception& e) {
        std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl;
        return 1;
    }
    return 0;
}
