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
#include <iostream>
#include <iterator>
#include "frame_anatomy.hpp"
#include "gps_analysis.hpp"
#include "gps_recording_search.hpp"
#include "dqpsk_gps.hpp"
int main() {
    using namespace t98::keytool::anatomy;
    try {
        const auto request = Json::parse(std::string(std::istreambuf_iterator<char>(std::cin), {}));
        int load_remaining = request.value("load_cancel_after", -1);
        const auto doc = request.contains("dqpsk") ? load_dqpsk(request["dqpsk"].get<std::string>(), request.value("replay_iq", false), [&load_remaining] { return load_remaining == 0 || (load_remaining > 0 && --load_remaining == 0); }) : load(request.at("edu").get<std::string>(), request.value("raw", ""));
        Json out = {{"ok", doc.error.empty()}, {"cancelled", doc.cancelled}, {"error", doc.error}, {"warnings", doc.warnings}, {"header", doc.header}, {"recording", doc.recording}, {"aligned", doc.aligned}, {"malformed", doc.malformed}, {"count", doc.frames.size()}, {"frames", Json::array()}};
        if (request.value("summary", false)) {
            int remaining = request.value("summary_cancel_after", -1);
            out["summary"] = summarize(doc, [&remaining] { return remaining == 0 || (remaining > 0 && --remaining == 0); });
        }
        if (request.value("gps_index", false)) {
            out["gps_index"] = gps_recording_index(doc);
            out["matches"] = gps_recording_matches(out["gps_index"], request.value("mode", 1), request.value("protocol", ""), request.value("query", ""), request.value("aliases", std::map<std::string, std::string>{}));
        }
        if (request.value("gps", false)) {
            int remaining = request.value("gps_cancel_after", -1);
            out["gps"] = analyze_gps(doc, [&remaining] { return remaining == 0 || (remaining > 0 && --remaining == 0); }, request.value("gps_limit", std::size_t(20000)));
        }
        if (request.contains("indices")) for (const auto& index : request["indices"]) out["frames"].push_back(inspect(doc, index.get<std::size_t>()));
        else for (std::size_t i = 0; i < doc.frames.size(); ++i) out["frames"].push_back(inspect(doc, i));
        std::cout << out.dump(-1, ' ', false, Json::error_handler_t::replace) << std::endl;
        return doc.error.empty() ? 0 : 1;
    } catch (const std::exception& e) {
        std::cout << Json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1;
    }
}
