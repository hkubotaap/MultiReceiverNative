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
#include "remote_iq_client.h"
#include "controller_app.hpp"
#include "remote_session.hpp"
#include "start_args.hpp"
#include "u8fs.hpp"
#include <filesystem>
#include <fstream>

namespace t98 {
namespace { double monotonic() { return GetTickCount64() / 1000.0; } }
using nlohmann::json;

void Controller::rf_probe_start() {
    const json rf = rf_values();
    const std::string host = rf["client_host"], token = rf["token"];
    if (token.size() < 16 || token.size() > 256) throw std::runtime_error("RF access token must contain 16 to 256 bytes");
    if (host.empty() || host.find_first_of(" \t\r\n") != std::string::npos) throw std::runtime_error("Invalid RF host");
    message_ = "RFサーバへ接続中… " + host + ":" + rf["port"].dump();
    rf_probe_ = std::make_shared<RfProbe>();
    rf_probe_started_ = monotonic();
    const auto result = rf_probe_;
    const int port = rf["port"].get<int>();
    // Own no Controller state: stop/close can discard this session immediately.
    std::thread([result, host, port, token] {
        json metadata;
        std::string wire_metadata;
        std::string error;
        try {
            RiqClient client{};
            char why[512] = {};
            if (riq_connect(&client, host.c_str(), port, token.c_str(), 1, 3000, why, sizeof why)) throw std::runtime_error(why);
            wire_metadata = client.metadata;
            metadata = json::parse(wire_metadata);
            validate_remote_metadata(metadata);
        } catch (const std::exception& e) { error = e.what(); }
        std::lock_guard<std::mutex> lock(result->mutex);
        result->metadata = std::move(metadata);
        result->wire_metadata = std::move(wire_metadata);
        result->error = std::move(error);
        result->ready = true;
    }).detach();
    publish_status();
}

void Controller::rf_probe_tick() {
    if (!rf_probe_ || state_ != "starting") return;
    json metadata;
    std::string error;
    {
        std::lock_guard<std::mutex> lock(rf_probe_->mutex);
        if (!rf_probe_->ready && monotonic() - rf_probe_started_ < 15) return;
        error = rf_probe_->ready ? rf_probe_->error : "RF metadata request timed out";
        metadata = rf_probe_->metadata;
        remote_metadata_ = rf_probe_->wire_metadata;
    }
    rf_probe_.reset();
    try {
        if (!error.empty()) throw std::runtime_error(error);
        remote_format_ = metadata["format"].get<std::string>();
        wchar_t folder[MAX_PATH], file[MAX_PATH];
        if (!GetTempPathW(MAX_PATH, folder) || !GetTempFileNameW(folder, L"rfp", 0, file)) throw std::runtime_error("cannot create remote RF profile");
        remote_profile_ = std::filesystem::path(file).u8string();
        std::ofstream out(P(remote_profile_), std::ios::binary | std::ios::trunc);
        out << "[sdr]\ndriver = \"remote\"\nfreq_err_offset = 0\nagc = false\nauto_gain = false\n"
            << "sample_rate = " << metadata["sample_rate"].dump() << "\ncenter_freq = " << metadata["center_freq"].dump() << '\n';
        for (const char* section : {"channelizer", "demod"}) {
            out << '\n' << '[' << section << "]\n";
            for (auto it = metadata[section].begin(); it != metadata[section].end(); ++it) out << it.key() << " = " << it.value().dump() << '\n';
        }
        out.close();
        if (!out) throw std::runtime_error("cannot write remote RF profile");
        configured_ = configure_state(remote_profile_, "", options_.custom_bands);
        gain_ = configured_.gain;
        auto_gain_ = configured_.auto_gain;
        hardware_agc_ = configured_.hardware_agc;
        hackrf_ = nullptr;
        squelch_ = configured_.squelch;
        slot_frequency_ = raster_frequencies(configured_.config);
        labels_ = channel_labels(load_bands(options_.custom_bands), slot_frequency_);
        launch_rf_stack();
    } catch (const std::exception& e) {
        const std::string why = e.what();
        stop();
        remote_format_.clear();
        error_ = "RFサーバへ接続できません。接続・アクセスキーを確認してください。\n" + why;
        message_ = "RFサーバへの接続失敗";
        publish_status();
    }
}
}
