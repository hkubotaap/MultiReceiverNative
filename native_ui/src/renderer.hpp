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
#include "replay.hpp"
#include "imgui.h"
#include "ui_controls.hpp"
#include <d3d11.h>
#include <wrl/client.h>
#include <map>
#include <deque>

namespace t98 {
using Microsoft::WRL::ComPtr;
void check(HRESULT result, const char* operation);
void install_legacy_fonts();
// Listening roles of one channel (audio_settings.json), as the history grid shows them.
enum RoleBit : uint8_t { RoleExclude=1, RoleMute=2, RoleSolo=4, RolePriority=8, RoleNotify=16,
               RoleRecord=32, RoleRecordOff=64 };   // 自動記録（条件付き記録）の監視対象 / 自動記録が無効のとき
// Channel-history selection: click, Ctrl+click toggle, Shift+click range; right-click asks for the role menu.
// One visible tile: channel index, its honeycomb slot, and seconds left as a just-ended card (<0: live).
struct CardItem { int index=0, slot=0; float recent=-1; Cell cell; };
struct HistorySelection {
    std::vector<int> indices; int anchor=-1, menu=-1;
    bool contains(int i) const { for(int v:indices) if(v==i) return true; return false; }
};
ImFont* legacy_font(int index);
class Renderer {
public:
    Renderer(ID3D11Device* device, ID3D11DeviceContext* context, unsigned bins, unsigned channels);
    void update(const Frame& frame);
    void reset();
    void draw_spectrum(const Frame& frame, const Replay& trace, float height, int& selected);
    void draw_waterfall(float height, bool channel_history, const Replay& trace, int& selected,
                        HistorySelection* selection=nullptr, const std::vector<uint8_t>* roles=nullptr);
    void draw_cards(const Frame& frame, const Replay& trace, float scale, int& selected, const std::vector<CardItem>* items=nullptr);
    // With the channel history shown, the spectrum and RF history put each channel's ±3.125 kHz
    // in that channel's history column (Qt SpectrumCanvas._layout aligned with the ChannelWaterfall).
    bool align_to_history = false;
    uint64_t uploaded_bytes = 0, uploaded_rows = 0;
    ImVec2 history_origin{}; float history_column = 0, history_left = 0, history_header = 0;  // last channel-history layout (input tests)
    unsigned cached_cards() const { return static_cast<unsigned>(cards_.size()); }
private:
    struct Ring {
        ComPtr<ID3D11Texture2D> texture;
        ComPtr<ID3D11ShaderResourceView> view;
        unsigned width = 0, rows = 0, head = 0;
    };
    Ring create_ring(unsigned width, unsigned rows);
    void append(Ring& ring, const std::vector<uint32_t>& pixels);
    ImTextureRef card(uint32_t color, bool live, float scale);
    ID3D11Device* device_;
    ID3D11DeviceContext* context_;
    ComPtr<ID3D11ShaderResourceView> sprites_;
    std::vector<Cell> current_cells_;
    std::deque<std::pair<double,std::vector<Cell>>> old_states_;
    double state_time_=0;
    float floor_=-112,top_=-40;bool range_ready_=false;
    ComPtr<ID3D11SamplerState> point_sampler_;
    std::map<std::pair<uint32_t, bool>, ComPtr<ID3D11ShaderResourceView>> cards_;
    int card_width_ = 0;
    Ring spectrum_, history_;
    double history_time_ = -1;
};
} // namespace t98
