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
#include "imgui.h"
#include <cmath>
#include <map>
#include <string>
#include <utility>

namespace t98::ui {
// Warm, rounded actions; dark, square entry fields; an amber arrow segment for choices.
constexpr unsigned BUTTON=0x573b23, BUTTON_HOVER=0x78532d, BUTTON_ACTIVE=0x392616;
constexpr unsigned BUTTON_SELECTED=0x825725, BUTTON_BORDER=0xc69255;
constexpr unsigned FIELD=0x101923, FIELD_HOVER=0x1a2938, FIELD_ACTIVE=0x22384b, FIELD_BORDER=0x718397;
inline ImVec4 color(unsigned value) {
    return ImGui::ColorConvertU32ToFloat4(IM_COL32((value>>16)&255,(value>>8)&255,value&255,255));
}
inline void style_controls(ImGuiStyle& style,float dpi) {
    style.FrameBorderSize=1.f;style.FrameRounding=1.f*dpi;
    style.Colors[ImGuiCol_Border]=color(FIELD_BORDER);
    style.Colors[ImGuiCol_BorderShadow]={0,0,0,.55f};
    style.Colors[ImGuiCol_FrameBg]=color(FIELD);
    style.Colors[ImGuiCol_FrameBgHovered]=color(FIELD_HOVER);
    style.Colors[ImGuiCol_FrameBgActive]=color(FIELD_ACTIVE);
    style.Colors[ImGuiCol_Button]=color(BUTTON);
    style.Colors[ImGuiCol_ButtonHovered]=color(BUTTON_HOVER);
    style.Colors[ImGuiCol_ButtonActive]=color(BUTTON_ACTIVE);
    style.Colors[ImGuiCol_NavCursor]=color(0xffd399);
    style.Colors[ImGuiCol_InputTextCursor]=color(0xffd399);
}
// A number sent to the controller stays on screen until the status shows it (3 s at most). Without this a +/- click
// shows the old value again for the frames before the controller has applied the change.
inline std::map<std::string,std::pair<double,double>>& sent_values() {
    static std::map<std::string,std::pair<double,double>> values;   // key -> (value, drop time)
    return values;
}
inline void hold_sent(const std::string& key,double value) { sent_values()[key]={value,ImGui::GetTime()+3.0}; }
inline double held_or(const std::string& key,double status) {
    auto& values=sent_values();
    const auto held=values.find(key);
    if(held==values.end())return status;
    if(std::fabs(held->second.first-status)<0.05||ImGui::GetTime()>held->second.second){values.erase(held);return status;}
    return held->second.first;
}
inline bool button(const char* label,const ImVec2& size=ImVec2(0,0)) {
    const float dpi=ImGui::GetStyle().FontScaleDpi;
    ImGui::PushStyleVar(ImGuiStyleVar_FrameRounding,4.f*dpi);
    ImGui::PushStyleVar(ImGuiStyleVar_FrameBorderSize,1.f);
    ImGui::PushStyleColor(ImGuiCol_Border,color(BUTTON_BORDER));
    const bool pressed=ImGui::Button(label,size);
    ImGui::PopStyleColor();ImGui::PopStyleVar(2);
    return pressed;
}
}  // namespace t98::ui
