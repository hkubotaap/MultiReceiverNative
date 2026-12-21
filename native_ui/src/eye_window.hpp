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
#include "imgui.h"
#include <d3d11.h>
#include <wrl/client.h>
#include <deque>
#include <map>
#include <memory>
#include <optional>
#include <set>
#include <string>
#include <vector>

namespace t98 {
// アイパターン (app/eye_pattern_window.py). The controller relays the backend's eye images as kind-3 packets
// while this window is shown; the tiles (persistence, whole-call eyes, history, fixed grid positions) live here.
struct EyeTexture {
    Microsoft::WRL::ComPtr<ID3D11Texture2D> texture;
    Microsoft::WRL::ComPtr<ID3D11ShaderResourceView> view;
    int width = 0, height = 0;
};
struct EyeFigures { float open = 0, spread = 0, offset_hz = 0, range = 4.5f; bool active = false; };
struct EyeRecord {   // one finished call: the eye summed over the call and its figures
    int id = 0;
    std::vector<uint8_t> image;
    int width = 0, height = 0, frames = 0;
    double started = 0, ended = 0;   // wall clock (seconds since the epoch)
    float open = 0, open_min = 0, open_max = 0, spread = 0, offset_hz = 0;
    EyeTexture texture;
};
struct EyeCall { std::vector<float> sum; std::vector<float> opens, spreads, offsets; double started = 0, last = 0; };
struct EyeTile {
    int index = 0;
    std::string label;
    double frequency = 0;
    int width = 0, height = 0;
    std::vector<float> displayed;
    double rendered_at = -1;
    std::vector<float> acc;            // live phosphor (persistence)
    std::optional<EyeFigures> figures;
    double updated = -1, call_until = 0;
    std::optional<EyeCall> call;
    std::deque<std::shared_ptr<EyeRecord>> history;   // oldest first, at most 12
    std::shared_ptr<EyeRecord> viewing;               // picked in the large view's history strip
    EyeTexture live_texture;
    bool dirty = true;
};
struct EyeWindowState {
    bool open = false, sent_open = false, picker = false, paused = false, focus_escape = false;
    std::set<int> selection, status_selection, calls;
    bool selection_loaded = false;
    std::map<int, EyeTile> tiles;
    std::map<int, double> call_until;  // call holds of channels without a tile yet
    std::vector<int> slots;            // grid positions: channel index or -1 (gap)
    int focus = -1;
    double cleared_at = 0, last_fade = 0;
    int next_record = 1;
    int tile_width = -1;               // pending slider value until controller acknowledgement
    int persistence = -1;              // slider value while dragging
    std::string raster;                // labels signature: a new raster clears the tiles
    std::string source;
};
void draw_eye_window(ControllerClient& client, const nlohmann::json& status, float dpi, ID3D11Device* device,
                     ID3D11DeviceContext* context, EyeWindowState& state);
// The main window was minimized (false) or restored: the backend draws only while the window can be seen.
void eye_window_visible(ControllerClient& client, EyeWindowState& state, bool visible);
}
