/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#pragma once
#include "json.hpp"
#include <string>
#include <windows.h>

namespace t98 {
// Delivers the controller's notices (status["notices"]) as MainWindow._notify does: a Windows
// notification from a tray icon (shown as a toast), the selected sound, and the status bar line.
class NoticeTray {
public:
    static constexpr UINT CALLBACK_MESSAGE = WM_APP + 1;
    explicit NoticeTray(HWND hwnd, bool deliver);
    ~NoticeTray();
    NoticeTray(const NoticeTray&) = delete;
    NoticeTray& operator=(const NoticeTray&) = delete;
    // New notices since the last call; the ones already queued when the window connects are not replayed.
    void update(const nlohmann::json& status, double now);
    void on_tray_message(LPARAM l);   // from the window procedure
    // The status bar line while a notice is fresh (15 s), else empty.
    const std::string& line(double now) const { static const std::string none; return now < line_until_ ? line_ : none; }
    // Slot of the notice the user clicked (-1 if none); cleared by the call.
    int take_clicked_slot() { int slot = clicked_ ? slot_ : -1; clicked_ = false; return slot; }
    long long shown() const { return shown_; }
private:
    void show(const std::string& title, const std::string& body);
    HWND hwnd_;
    bool deliver_, added_ = false, clicked_ = false, primed_ = false;
    long long last_id_ = 0, shown_ = 0;
    int slot_ = -1;
    std::string line_;
    double line_until_ = 0;
};
}
