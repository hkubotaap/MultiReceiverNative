/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// 帯域の巡回 (app/band_patrol_dialog.py PatrolDialog): the bands and times of the band patrol.
#include "patrol_window.hpp"
#include "console.hpp"
#include "renderer.hpp"
#include <algorithm>
#include <cstdio>

namespace t98 {
namespace {
constexpr unsigned MUTED=0x9c8668, LINE=0x3a2c1c, RED=0xff3355;
ImVec4 color(unsigned v){return ImGui::ColorConvertU32ToFloat4(IM_COL32((v>>16)&255,(v>>8)&255,v&255,255));}
int low(const nlohmann::json& p,const char* key,int fallback){return p.contains(key)&&p[key].is_array()?p[key][0].get<int>():fallback;}
int high(const nlohmann::json& p,const char* key,int fallback){return p.contains(key)&&p[key].is_array()?p[key][1].get<int>():fallback;}

// A seconds field with the Qt spin box's range; max_stay shows 0 as 無制限.
void seconds(const char* label,const char* id,int* value,int lo,int hi,float dpi,const char* tip,bool unlimited=false) {
    ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(label);
    ImGui::TableNextColumn();ImGui::SetNextItemWidth(130*dpi);
    ImGui::InputInt(id,value,1,10);*value=std::clamp(*value,lo,hi);
    ImGui::SetItemTooltip("%s",tip);
    ImGui::SameLine();ImGui::TextUnformatted(unlimited&&*value==0?"秒（無制限）":"秒");
}
}  // namespace

void draw_patrol_window(ControllerClient& client,const nlohmann::json& status,float dpi,PatrolWindowState& s) {
    if(!s.open||!status.contains("patrol_settings")||!status["patrol_settings"].is_object()){s.loaded=false;return;}
    const auto& p=status["patrol_settings"];
    if(!s.loaded) {   // the dialog edits a copy; OK saves it, キャンセル drops it (as the Qt dialog)
        s.bands.clear();for(const auto& b:p["bands"])s.bands.insert(b.get<std::string>());
        s.dwell=p.value("dwell_sec",30);s.hold=p.value("hold",true);s.hang=p.value("hang_sec",5);s.max_stay=p.value("max_stay_sec",300);
        s.problem.clear();s.loaded=true;
    }
    const ImGuiViewport* view=ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(430*dpi,view->WorkSize.x-20),0},ImGuiCond_Appearing);
    ImGui::SetNextWindowPos({view->WorkPos.x+view->WorkSize.x*.5f,view->WorkPos.y+view->WorkSize.y*.5f},ImGuiCond_Appearing,{.5f,.5f});
    ImGui::PushFont(legacy_font(6),12.f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg,color(0x0b0a0d));ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_TitleBg,color(0x110f14));ImGui::PushStyleColor(ImGuiCol_TitleBgActive,color(0x23180d));
    ImGui::PushStyleColor(ImGuiCol_Button,ui::color(ui::BUTTON));ImGui::PushStyleColor(ImGuiCol_ButtonHovered,ui::color(ui::BUTTON_HOVER));ImGui::PushStyleColor(ImGuiCol_ButtonActive,ui::color(ui::BUTTON_ACTIVE));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize,1.f);ImGui::PushStyleVar(ImGuiStyleVar_FramePadding,{6*dpi,2*dpi});
    bool open=true;
    if(ImGui::Begin("帯域の巡回###band_patrol",&open,ImGuiWindowFlags_NoCollapse|ImGuiWindowFlags_NoSavedSettings|ImGuiWindowFlags_AlwaysAutoResize)) {
        ImGui::SeparatorText("巡回する帯域");
        for(const auto& b:p["all_bands"]) {
            const std::string key=b[0].get<std::string>();bool on=s.bands.count(key)>0;
            if(fusion_checkbox(b[1].get<std::string>().c_str(),&on)){if(on)s.bands.insert(key);else s.bands.erase(key);s.problem.clear();}
        }
        ImGui::Dummy({0,4*dpi});
        if(ImGui::BeginTable("patrol_form",2,ImGuiTableFlags_SizingFixedFit)) {
            seconds("1帯域の受信時間","##dwell",&s.dwell,low(p,"dwell_range",10),high(p,"dwell_range",3600),dpi,
                    "1つの帯域を最低この時間受信してから次へ移ります。");
            ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::TableNextColumn();
            fusion_checkbox("交信中はその帯域にとどまる",&s.hold);
            ImGui::BeginDisabled(!s.hold);
            seconds("交信が終わってから移るまで","##hang",&s.hang,low(p,"hang_range",1),high(p,"hang_range",120),dpi,
                    "交信が終わってからこの時間、次の交信を待ってから移ります（応答を聞き逃さないため）。");
            ImGui::EndDisabled();
            seconds("1帯域の最長","##max_stay",&s.max_stay,low(p,"max_stay_range",0),high(p,"max_stay_range",3600),dpi,
                    "交信が続いていても、この時間で次の帯域へ移ります（混んだ帯域に張り付かないため）。\n0 で無制限です。",true);
            ImGui::EndTable();
        }
        ImGui::PushTextWrapPos(400*dpi);
        ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));ImGui::TextWrapped("%s",p.value("note","").c_str());ImGui::PopStyleColor();
        if(!s.problem.empty())ImGui::TextColored(color(RED),"%s",s.problem.c_str());
        ImGui::PopTextWrapPos();
        ImGui::Dummy({0,4*dpi});
        const float w=90*dpi;ImGui::SetCursorPosX(ImGui::GetCursorPosX()+std::max(0.f,ImGui::GetContentRegionAvail().x-w*2-ImGui::GetStyle().ItemSpacing.x));
        if(ui::button("OK",{w,0})) {
            if(s.bands.size()<2)s.problem="巡回する帯域を2つ以上選んでください。";
            else {
                nlohmann::json bands=nlohmann::json::array();for(const auto& b:p["all_bands"])if(s.bands.count(b[0].get<std::string>()))bands.push_back(b[0]);
                client.command({{"action","patrol_settings"},{"bands",bands},{"dwell_sec",s.dwell},{"hold",s.hold},
                                {"hang_sec",s.hang},{"max_stay_sec",s.max_stay}});
                open=false;
            }
        }
        ImGui::SameLine();if(ui::button("キャンセル",{w,0}))open=false;
    }
    ImGui::End();
    ImGui::PopStyleVar(2);ImGui::PopStyleColor(7);ImGui::PopFont();
    if(!open){s.open=false;s.loaded=false;}
}
}  // namespace t98
