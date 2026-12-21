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
// 音声エンジンの一覧 (stage 5 prep): the audio status' vocoders / vocoders_loading / vocoders_error and the audio_engine / refresh_audio_engines requests of
// core/ui/controller.py. Availability is probed in C++ without starting an interpreter.
#include <algorithm>

#include "audio_options.hpp"
#include "vocoder_probe.hpp"
#include "controller_app.hpp"

namespace t98 {
namespace {
using json = nlohmann::ordered_json;

}  // namespace

json Controller::default_vocoders() { json d = {{"id", "auto"}, {"label", "既定（従来の再生エンジン）"}, {"note", ""}, {"available", true}, {"error", nullptr}}; return {{"ambe", json::array({d})}, {"ralcwi", json::array({d})}}; }

void Controller::vocoder_refresh() {
    {
        std::lock_guard<std::mutex> lock(vocoder_mutex_);
        if (vocoders_loading_) return;
        vocoders_loading_ = true;
        vocoders_ = default_vocoders();
        vocoders_error_ = nullptr;
    }
    if (vocoder_thread_.joinable()) vocoder_thread_.join();
    auto work = [this] {
        json catalog = default_vocoders(), error = nullptr;
        try {
            if (options_.vocoder_hook) {
                catalog = options_.vocoder_hook();
            } else {
                catalog = native_vocoder_catalog(options_.app_root);
            }
        } catch (const std::exception& e) {
            error = e.what();
        }
        std::lock_guard<std::mutex> lock(vocoder_mutex_);
        vocoders_ = catalog;
        vocoders_error_ = error;
        vocoders_loading_ = false;
        vocoder_dirty_ = true;
    };
    if (options_.detect_sync) work(); else vocoder_thread_ = std::thread(work);
}

void Controller::vocoder_tick() {
    bool dirty = false;
    {
        std::lock_guard<std::mutex> lock(vocoder_mutex_);
        dirty = vocoder_dirty_;
        vocoder_dirty_ = false;
    }
    if (dirty) publish_status();
}

bool Controller::vocoder_request(const std::string& action, const nlohmann::json& request) {
    if (action == "refresh_audio_engines") { vocoder_refresh(); return true; }
    if (action != "audio_engine") return false;
    static const std::pair<const char*, const char*> kinds[] = {{"playback_engine", "ambe"}, {"ralcwi_playback_engine", "ralcwi"}};
    const auto name = request.find("name"), value = request.find("value");
    const char* kind = nullptr;
    if (name != request.end() && name->is_string()) for (const auto& [n, k] : kinds) if (*name == n) kind = k;
    json catalog;
    {
        std::lock_guard<std::mutex> lock(vocoder_mutex_);
        catalog = vocoders_;
    }
    const json empty = json::array();
    const json& rows = kind && catalog.contains(kind) ? catalog[kind] : empty;
    const auto row = value != request.end() && value->is_string() ? std::find_if(rows.begin(), rows.end(), [&](const json& r) { return r["id"] == value->get<std::string>(); }) : rows.end();
    if (!kind || row == rows.end()) throw std::runtime_error("Invalid playback engine");
    if (!(*row)["available"].get<bool>()) {
        const json& error = (*row)["error"];
        throw std::runtime_error(error.is_string() && !error.get<std::string>().empty() ? error.get<std::string>() : "Playback engine unavailable");
    }
    audio_->update(json{{name->get<std::string>(), value->get<std::string>()}});
    return true;
}

}  // namespace t98
