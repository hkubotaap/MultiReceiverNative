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
#include "controller_client.hpp"
#include "renderer.hpp"
#include <map>

namespace t98 {
// The cards section of the Qt MainWindow: 詳細カード toggle, 一覧 / 六角カード, and only the
// receiving channels plus those that ended within RECENT_CHANNEL_SECONDS (main_window.py).
class CardsView {
public:
    // Track receiving / just-ended channels and their stable honeycomb slots (HoneycombSlots).
    void update(const Frame& frame, double now);
    void reset();
    // Header bar; returns whether the section is open.
    bool draw_bar(ControllerClient& client, const nlohmann::json& status, float dpi);
    void draw(Renderer& renderer, const Frame& frame, const Replay& trace, bool running, float scale, float dpi, int& selected);
    int active_count() const { return static_cast<int>(tracker_.active.size()); }
    int recent_count() const { return tracker_.recent_count(); }
private:
    CardTracker tracker_;
    double now_ = 0;
    bool open_ = false, list_ = true, applied_ = false;
};
}
