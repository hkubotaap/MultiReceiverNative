/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// gain_texts (ゲインの動き). No arguments: unit checks. --script: reads {"limits": {...}, "states": [...]}
// from stdin and prints [[mode, gain, decision], ...] (app/tests/test_gain_texts_native.py).
#include "gain_texts.hpp"
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <fcntl.h>
#include <io.h>

namespace {
void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

int script() {
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    const auto request = nlohmann::json::parse(std::string{std::istreambuf_iterator<char>(std::cin), {}});
    const auto limits = t98::gain::limits_from(request.at("limits"));
    nlohmann::json out = nlohmann::json::array();
    for (const auto& state : request.at("states"))
        out.push_back({t98::gain::mode_text(state), t98::gain::gain_text(state), t98::gain::decision_text(state, limits)});
    std::cout << out.dump() << '\n';
    return 0;
}

void unit() {
    using namespace t98::gain;
    check(format_g(40) == "40" && format_g(1.5) == "1.5" && format_g(-2, true) == "-2" && format_g(2, true) == "+2" &&
          format_g(0, true) == "+0" && format_g(1e-5) == "1e-05" && format_g(1234567) == "1.23457e+06", "format_g");
    const Limits l;
    const auto manual = nlohmann::json::parse(R"({"seq":1,"rms_dbfs":-40.25,"clip":0,"gain_db":28.0,"auto":false})");
    check(mode_text(manual) == "手動（28 dB 固定）" && gain_text(manual) == "28 dB", "manual");
    check(decision_text(manual, l) == "入力 -40.2 dBFS：静かな範囲です（自動ゲインは使っていません）", "manual decision");
    const auto clip = nlohmann::json::parse(
        R"({"seq":2,"rms_dbfs":-10,"clip":0.0125,"gain_db":30,"auto":true,"decision":"clip","step_db":-8,"hackrf":true,"squelch_db":-55.5,"call_hold":true,"call":1})");
    check(gain_text(clip) == "30 dB（HackRF: LNA・VGA・AMP の合計）　実効スケルチ -56 dB", "hackrf gain");
    check(decision_text(clip, l) == "入力 -10.0 dBFS・振り切れ 1.25%：振り切れが 0.1% 以上 → すぐ -8 dB。通話中は上げない：通話あり", "clip");
    const auto wait = nlohmann::json::parse(R"({"seq":3,"rms_dbfs":-40,"clip":0,"gain_db":30,"auto":true,"decision":"quiet_wait","quiet":1.9})");
    check(decision_text(wait, l) == "入力 -40.0 dBFS：静か（-36 dBFS 未満）。あと 2 秒続けば +2 dB", "quiet wait truncates");
    const auto hold = nlohmann::json::parse(R"({"seq":4,"rms_dbfs":-30,"clip":0,"gain_db":30,"auto":true,"restore_to":36})");
    check(decision_text(hold, l).find("強い局の前の 36 dB へ戻す準備中") != std::string::npos, "restore pending");
    check(mode_text(nlohmann::json::parse(R"({"hw_agc":1,"auto":true,"gain_db":0})")) == "RTL-SDRのAGC（チューナが自分でゲインを決める）", "agc");
}
}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc == 2 && std::string(argv[1]) == "--script") return script();
        unit();
        std::cout << "gain texts ok\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
