/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "gain_window.hpp"
#include "console.hpp"
#include "gain_texts.hpp"
#include "renderer.hpp"
#include <algorithm>
#include <cstdio>
#include <string>
#include <vector>

namespace t98 {
namespace {
constexpr unsigned LINE=0x3a2c1c, GRID=0x5a4630, LEVEL=0x4fc3f7, GAIN=0xe0b030, MUTED=0x9c8668, TEXT=0xe8e2d8;
constexpr double HISTORY_SEC=600, LEVEL_TOP=0, LEVEL_BOTTOM=-60;
ImU32 rgb(unsigned v,unsigned alpha=255){return IM_COL32((v>>16)&255,(v>>8)&255,v&255,alpha);}
ImVec4 color(unsigned v){return ImGui::ColorConvertU32ToFloat4(rgb(v));}
// gain_history.DECISION_MARKS
bool decision_mark(const std::string& decision,const char*& mark,unsigned& tint) {
    struct M{const char* d;const char* m;unsigned c;};
    static const M marks[]={{"clip","▼8",0xff5c5c},{"hot","▼4",0xffa040},{"quiet","▲2",0x3fbf6f},{"restore","↺",0x4fc3f7},
                            {"amp_on","AMP",0x3fbf6f},{"amp_off","AMP×",0xff5c5c},{"ceiling","上限",0xe0b030}};
    for(const auto& m:marks)if(decision==m.d){mark=m.m;tint=m.c;return true;}
    return false;
}

// GainChart: upper pane = level against the auto-gain zones, lower pane = gain steps and decisions.
void chart(const nlohmann::json& g,float dpi) {
    const ImVec2 size{ImGui::GetContentRegionAvail().x,std::max(320*dpi,ImGui::GetContentRegionAvail().y-ImGui::GetTextLineHeightWithSpacing()*3)};
    const ImVec2 p=ImGui::GetCursorScreenPos();ImGui::Dummy(size);auto* d=ImGui::GetWindowDrawList();
    d->AddRectFilled(p,{p.x+size.x,p.y+size.y},rgb(0x15110c));
    const float left=p.x+60*dpi,right=p.x+size.x-12*dpi,top=p.y+28*dpi,split=p.y+size.y*.58f,bottom=p.y+size.y-22*dpi;
    const float lt=top,lb=split-10*dpi,gt=split+14*dpi,gb=bottom;
    const auto& points=g.contains("points")?g["points"]:nlohmann::json::array();
    auto x_of=[&](double age){return static_cast<float>(right-(right-left)*age/HISTORY_SEC);};
    auto level_y=[&](double dbfs){dbfs=std::clamp(dbfs,LEVEL_BOTTOM,LEVEL_TOP);return static_cast<float>(lb-(dbfs-LEVEL_BOTTOM)/(LEVEL_TOP-LEVEL_BOTTOM)*(lb-lt));};
    char text[160];
    // Level zones: overload above, comfortable between, quiet below.
    const gain::Limits limits=gain::limits_from(g.contains("limits")?g["limits"]:nlohmann::json());
    const double overload=limits.overload_dbfs,quiet=limits.quiet_dbfs,restore=limits.restore_dbfs;
    const float y_hot=level_y(overload),y_quiet=level_y(quiet);
    d->AddRectFilled({left,lt},{right,y_hot},IM_COL32(224,72,72,40));
    d->AddRectFilled({left,y_hot},{right,y_quiet},IM_COL32(63,191,111,26));
    d->AddRectFilled({left,y_quiet},{right,lb},IM_COL32(136,136,136,30));
    for(int v=static_cast<int>(LEVEL_BOTTOM);v<=static_cast<int>(LEVEL_TOP);v+=10) {
        std::snprintf(text,sizeof(text),"%d",v);const float y=level_y(v);
        d->AddText({left-6*dpi-ImGui::CalcTextSize(text).x,y-ImGui::GetFontSize()*.5f},rgb(GRID),text);
    }
    const float yr=level_y(restore);for(float x=left;x<right;x+=8*dpi)d->AddLine({x,yr},{std::min(x+4*dpi,right),yr},rgb(GRID));
    d->AddText({left,lt-20*dpi},rgb(TEXT),"入力レベル（dBFS、1秒平均）");
    auto zone_text=[&](float y0,float y1,unsigned tint,const char* s){const ImVec2 t=ImGui::CalcTextSize(s);d->AddText({right-4*dpi-t.x,(y0+y1-t.y)*.5f},rgb(tint),s);};
    std::snprintf(text,sizeof(text),"過入力 → 下げる（%.0f dBFS 超）",overload);zone_text(lt,y_hot,0xe48080,text);
    zone_text(y_hot,y_quiet,0x7fd09a,"適正 → そのまま");
    std::snprintf(text,sizeof(text),"静か → %d秒続けば上げる（%.0f dBFS 未満）　破線: 復帰の目安 %.0f",limits.quiet_windows,quiet,restore);
    zone_text(y_quiet,lb,0xa8a8a8,text);
    std::vector<ImVec2> level;const double clip_fraction=limits.clip_fraction;
    for(const auto& pt:points) {
        const float x=x_of(pt[0].get<double>());if(x<left)continue;
        level.push_back({x,level_y(pt[1].get<double>())});
        if(pt[2].get<double>()>=clip_fraction)d->AddLine({x,lt},{x,lt+8*dpi},rgb(0xff5c5c),2*dpi);
    }
    if(level.size()>1)d->AddPolyline(level.data(),static_cast<int>(level.size()),rgb(LEVEL),ImDrawFlags_None,1.6f*dpi);
    // Gain pane: steps (a gain holds until it changes) and the decisions that moved it.
    double lo=1e9,hi=-1e9;for(const auto& pt:points){lo=std::min(lo,pt[3].get<double>());hi=std::max(hi,pt[3].get<double>());}
    if(points.empty()){lo=0;hi=0;}
    lo-=4;hi+=4;if(hi-lo<16){const double mid=(hi+lo)/2;lo=mid-8;hi=mid+8;}
    auto gain_y=[&](double v){return static_cast<float>(gb-(std::clamp(v,lo,hi)-lo)/(hi-lo)*(gb-gt));};
    d->AddLine({left,gb},{right,gb},rgb(GRID));
    for(double v:{lo+4,(lo+hi)/2,hi-4}){std::snprintf(text,sizeof(text),"%.0f",v);d->AddText({left-6*dpi-ImGui::CalcTextSize(text).x,gain_y(v)-ImGui::GetFontSize()*.5f},rgb(GRID),text);}
    std::string title="ゲイン（dB）";
    if(!points.empty()&&points.back()[6].is_number()){std::snprintf(text,sizeof(text),"　実効スケルチはゲインと同じだけ動く（今 %.0f dB）",points.back()[6].get<double>());title+=text;}
    d->AddText({left,gt-ImGui::GetFontSize()-4*dpi},rgb(TEXT),title.c_str());
    std::vector<ImVec2> steps;
    for(const auto& pt:points) {
        const float x=x_of(pt[0].get<double>());if(x<left)continue;const float y=gain_y(pt[3].get<double>());
        if(!steps.empty())steps.push_back({x,steps.back().y});
        steps.push_back({x,y});
    }
    if(!steps.empty())steps.push_back({right,steps.back().y});
    if(steps.size()>1)d->AddPolyline(steps.data(),static_cast<int>(steps.size()),rgb(GAIN),ImDrawFlags_None,2*dpi);
    for(const auto& pt:points) {
        const float x=x_of(pt[0].get<double>());const char* mark;unsigned tint;
        const std::string decision=pt[4].is_string()?pt[4].get<std::string>():"";
        if(x<left||!decision_mark(decision,mark,tint))continue;
        if(pt[5].get<double>()==0&&decision!="amp_on"&&decision!="amp_off")continue;
        const ImVec2 t=ImGui::CalcTextSize(mark);d->AddText({x-t.x*.5f,gain_y(pt[3].get<double>())-18*dpi},rgb(tint),mark);
    }
    d->AddText({left,bottom+3*dpi},rgb(GRID),"10分前");d->AddText({right-ImGui::CalcTextSize("今").x,bottom+3*dpi},rgb(GRID),"今");
}
}  // namespace

void draw_gain_window(ControllerClient& client,const nlohmann::json& status,float dpi,ConsoleState& console) {
    auto& s=console.gain_monitor;
    if(s.open!=s.sent_open){client.command({{"action","gain_view"},{"open",s.open}});s.sent_open=s.open;}
    if(!s.open)return;
    const nlohmann::json empty=nlohmann::json::object();
    const auto& g=status.contains("gain_monitor")&&status["gain_monitor"].is_object()?status["gain_monitor"]:empty;
    const ImGuiViewport* view=ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(900*dpi*.85f,view->WorkSize.x-20),std::min(640*dpi*.95f,view->WorkSize.y-20)},ImGuiCond_Appearing);
    ImGui::SetNextWindowPos({view->WorkPos.x+view->WorkSize.x*.5f,view->WorkPos.y+view->WorkSize.y*.5f},ImGuiCond_Appearing,{.5f,.5f});
    ImGui::PushFont(legacy_font(6),12.f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg,color(0x0b0a0d));ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_TitleBg,color(0x110f14));ImGui::PushStyleColor(ImGuiCol_TitleBgActive,color(0x23180d));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize,1.f);
    if(ImGui::Begin("ゲインの動き###gain_monitor",&s.open,ImGuiWindowFlags_NoCollapse|ImGuiWindowFlags_NoSavedSettings)) {
        const auto& tuner=status.contains("tuner")&&status["tuner"].is_object()?status["tuner"]:empty;
        if(tuner!=s.tuner_applied&&!ImGui::IsAnyItemActive()) {
            console.call_hold=tuner.value("call_hold",false);
            console.gain_max=tuner.value("gain_max",0);
            s.tuner_applied=tuner;
        }
        draw_gain_controls(client,status,dpi,console);
        ImGui::Separator();
        if(ImGui::BeginTable("gain_lines",2,ImGuiTableFlags_SizingFixedFit)) {
            ImGui::TableSetupColumn("name");ImGui::TableSetupColumn("value",ImGuiTableColumnFlags_WidthStretch);
            // The latest report in words (gain_texts.cpp); before the first one only the hint.
            const auto& state=g.contains("state")&&g["state"].is_object()?g["state"]:empty;
            const bool has=!state.empty();
            const char* names[]={"方式","ゲイン","自動調整の判断"};
            const std::string values[]={has?gain::mode_text(state):std::string(gain::WAITING),has?gain::gain_text(state):std::string(),
                                        has?gain::decision_text(state,gain::limits_from(g.contains("limits")?g["limits"]:nlohmann::json())):std::string()};
            for(int i=0;i<3;++i) {
                ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::TextColored(color(MUTED),"%s",names[i]);
                ImGui::TableNextColumn();ImGui::TextWrapped("%s",values[i].c_str());
            }
            ImGui::EndTable();
        }
        chart(g,dpi);
        ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));ImGui::TextWrapped("%s",gain::NOTE);ImGui::PopStyleColor();
    }
    ImGui::End();
    ImGui::PopStyleVar();ImGui::PopStyleColor(4);ImGui::PopFont();
}
}  // namespace t98
