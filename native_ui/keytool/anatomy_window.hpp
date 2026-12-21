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
#pragma once
#include <atomic>
#include <memory>
#include <map>
#include <mutex>
#include <optional>
#include <thread>
#include "frame_anatomy.hpp"

struct ImFont;
namespace t98::keytool {
class AnatomyWindow {
public:
    ~AnatomyWindow();
    void open(const std::string& data_dir, const std::string& raw = "");
    // A playback request is handled by the recording tool's existing player/key selection.
    std::optional<std::string> draw(float dpi);
    void set_font(ImFont* font) { font_ = font; }
    void show_fields() { show_fields_ = true; }
    void show_overview() { overview_ = true; }
    void show_gps() { gps_view_ = true; overview_ = false; }
    void show_gps_search() { search_expand_ = true; start_gps_search(); }
    bool ready() const { return !busy_ && !summary_busy_ && !gps_busy_; }
private:
    void request(const std::string& edu, const std::string& raw, bool scan, bool replay_iq = false);
    void rebuild_visible();
    void select(int frame, bool reveal = false);
    void bits_view(const std::string& bits, int offset, float dpi);
    void section_detail(const anatomy::Json& section, float dpi);
    void draw_overview(float dpi);
    void start_summary();
    void rebuild_payloads();
    void start_gps();
    void draw_gps(float dpi);
    void rebuild_gps();
    void draw_gps_search(float dpi);
    void start_gps_search();
    std::thread search_worker_;
    std::atomic<bool> search_cancel_{false}, search_busy_{false};
    std::atomic<int> search_done_{0}, search_total_{0};
    std::mutex search_lock_;
    std::vector<anatomy::Json> search_rows_, search_incoming_;
    std::string search_error_;
    std::vector<int> search_matches_;
    bool search_dirty_ = true;
    bool search_expand_ = false;
    int search_errors_ = 0;
    char recording_query_[192] = "";
    int recording_mode_ = 1, recording_protocol_ = 0;
    int recording_transport_ = 0;
    bool open_ = false;
    bool focus_requested_ = false;
    std::string data_dir_;
    std::vector<std::string> files_;
    std::shared_ptr<anatomy::Document> doc_, incoming_;
    std::vector<std::string> incoming_files_;
    std::mutex lock_;
    std::thread worker_;
    std::atomic<bool> cancel_{false}, busy_{false};
    std::atomic<bool> summary_busy_{false};
    anatomy::Json summary_, incoming_summary_;
    bool overview_ = false;
    char payload_search_[128] = "";
    int payload_region_ = 0, payload_selected_ = -1;
    std::vector<int> payload_visible_;
    std::atomic<bool> gps_busy_{false};
    anatomy::Json gps_, incoming_gps_;
    bool gps_view_ = false, gps_reveal_ = false;
    int gps_protocol_ = 0, gps_status_ = 0, gps_selected_ = -1;
    char gps_search_[128] = "";
    std::vector<int> gps_visible_;
    std::map<std::string, std::string> aliases_;
    std::vector<int> visible_;
    char search_[128] = "", file_search_[128] = "";
    int filter_ = 0, selected_ = 0, region_ = -1, stage_ = 0;
    bool reveal_ = false;
    bool show_fields_ = false;
    anatomy::Json detail_;
    std::string detail_error_;
    ImFont* font_ = nullptr;
};
}  // namespace t98::keytool
