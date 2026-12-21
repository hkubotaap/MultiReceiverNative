/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// audio_ralcwi_call <onnxruntime.dll> <model.onnx> <layout.json>   (JSON on stdin)
//   {"live": {"fec": bool, "soft": bool, "gate": bool}?,      (absent: the bare WaveDecoder flow)
//    "steps": [{"payload_hex": hex | null, "missed": n, "soft": [288 floats]?} | {"finish": true}]}
// -> {"ok": true, "out": [{"pcm": [int16...], "actions": ["C"|"V"...], "stats": {...}}]}
// Differential test against ralcwi_ai.WaveDecoder: app/tests/test_ralcwi_neural_call_native.py
#include <cstdio>
#include <iostream>
#include <iterator>

#include "json.hpp"
#include "ralcwi_neural_call.hpp"

using json = nlohmann::ordered_json;
using namespace t98::audio;

static std::wstring widen(const char* text) { return std::wstring(text, text + std::char_traits<char>::length(text)); }

int main(int argc, char** argv) {
    if (argc != 4) { std::fprintf(stderr, "usage: audio_ralcwi_call dll model layout.json < steps.json\n"); return 2; }
    try {
        const NeuralVocoder vocoder(widen(argv[1]), widen(argv[2]));
        const RalcwiLayout layout = RalcwiLayout::load(widen(argv[3]));
        const json request = json::parse(std::string((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>()));
        const bool live = request.contains("live");
        const RalcwiCorrector corrector(layout);
        RalcwiLiveCall::Options options;
        if (live) {
            if (request["live"].value("fec", true)) options.corrector = &corrector;
            options.soft_fec = request["live"].value("soft", false);
            options.gate = request["live"].value("gate", true);
        }
        RalcwiNeuralCall bare(vocoder, layout);
        RalcwiLiveCall live_call(vocoder, layout, options);
        json out = json::array();
        for (const auto& step : request["steps"]) {
            std::vector<short> pcm;
            const bool finish = step.value("finish", false);
            const int missed = step.value("missed", 0);
            uint8_t payload[RalcwiLayout::kPayloadBytes];
            const bool lost = !finish && step["payload_hex"].is_null();
            if (!finish && !lost) {
                const std::string text = step["payload_hex"];
                for (int i = 0; i < RalcwiLayout::kPayloadBytes; ++i) payload[i] = static_cast<uint8_t>(std::stoi(text.substr(2 * i, 2), nullptr, 16));
            }
            std::vector<float> soft;
            if (step.contains("soft")) soft = step["soft"].get<std::vector<float>>();
            if (finish) pcm = live ? live_call.finish() : bare.finish();
            else if (live) pcm = live_call.feed(lost ? nullptr : payload, missed, soft.empty() ? nullptr : soft.data());
            else pcm = bare.feed(lost ? nullptr : payload, missed);
            const auto& actions_now = live ? live_call.last_actions() : bare.last_actions();
            std::string actions;
            for (auto a : actions_now) actions.push_back(a == RalcwiNeuralCall::Action::ResearchVoice ? 'V' : 'C');
            const auto& s = live ? live_call.stats() : bare.stats();
            json entry = {{"pcm", pcm}, {"actions", actions},
                          {"stats", {{"packets", s.packets}, {"valid", s.valid}, {"lost", s.lost}, {"check_failed", s.check_failed},
                                     {"clipped_samples", s.clipped_samples}}}};
            if (live) entry["corrected"] = {live_call.corrected(), live_call.corrected_bits()};
            out.push_back(entry);
        }
        std::cout << json{{"ok", true}, {"out", out}}.dump() << std::endl;
    } catch (const std::exception& e) { std::cout << json{{"ok", false}, {"error", e.what()}}.dump() << std::endl; return 1; }
    return 0;
}
