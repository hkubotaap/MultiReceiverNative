/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// ゲイン比較 (app/gain_compare_dialog.py): switch gain settings while receiving and compare them per setting.
#include "compare_window.hpp"
#include "renderer.hpp"
#include <algorithm>
#include <cstdio>
#include <string>

namespace t98 {
namespace {
constexpr unsigned MUTED=0x9c8668, LINE=0x3a2c1c, BEST_TEXT=0x9be8b0;
ImVec4 color(unsigned v){return ImGui::ColorConvertU32ToFloat4(IM_COL32((v>>16)&255,(v>>8)&255,v&255,255));}
std::string str(const nlohmann::json& j,const char* key){return j.contains(key)&&j[key].is_string()?j[key].get<std::string>():std::string();}
int low(const nlohmann::json& j,const char* key){return j.contains(key)&&j[key].is_array()?j[key][0].get<int>():1;}
int high(const nlohmann::json& j,const char* key){return j.contains(key)&&j[key].is_array()?j[key][1].get<int>():60;}
}  // namespace

void draw_compare_window(ControllerClient& client,const nlohmann::json& status,float dpi,CompareWindowState& s) {
    if(!s.open||!status.contains("gain_compare")||!status["gain_compare"].is_object()){s.loaded=false;return;}
    const auto& g=status["gain_compare"];const auto& form=g["form"];
    const bool running=g.value("running",false),analysing=g.value("analysing",false);
    if(!s.loaded||running){std::snprintf(s.candidates,sizeof(s.candidates),"%s",str(form,"candidates").c_str());s.loaded=true;}
    const ImGuiViewport* view=ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(900*dpi*.85f,view->WorkSize.x-20),std::min(560*dpi*.9f,view->WorkSize.y-20)},ImGuiCond_Appearing);
    ImGui::SetNextWindowPos({view->WorkPos.x+view->WorkSize.x*.5f,view->WorkPos.y+view->WorkSize.y*.5f},ImGuiCond_Appearing,{.5f,.5f});
    ImGui::PushFont(legacy_font(6),12.f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg,color(0x0b0a0d));ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_TitleBg,color(0x110f14));ImGui::PushStyleColor(ImGuiCol_TitleBgActive,color(0x23180d));
    ImGui::PushStyleColor(ImGuiCol_TableHeaderBg,color(0x17110b));ImGui::PushStyleColor(ImGuiCol_Header,color(0x3a2810));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize,1.f);ImGui::PushStyleVar(ImGuiStyleVar_FramePadding,{6*dpi,2*dpi});
    if(ImGui::Begin("ゲイン比較###gain_compare",&s.open,ImGuiWindowFlags_NoCollapse|ImGuiWindowFlags_NoSavedSettings)) {
        ImGui::TextWrapped("%s",str(g,"intro").c_str());
        ImGui::Dummy({0,4*dpi});
        ImGui::BeginDisabled(running);
        if(ImGui::BeginTable("compare_form",2,ImGuiTableFlags_SizingFixedFit)) {
            ImGui::TableSetupColumn("label");ImGui::TableSetupColumn("field",ImGuiTableColumnFlags_WidthStretch);
            ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("比べる設定");
            ImGui::TableNextColumn();ImGui::SetNextItemWidth(320*dpi);
            if(ImGui::InputText("##candidates",s.candidates,sizeof(s.candidates)))client.command({{"action","gain_compare_form"},{"candidates",std::string(s.candidates)}});
            ImGui::SetItemTooltip("%s",str(g,"candidates_tip").c_str());
            ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("1設定あたり");
            ImGui::TableNextColumn();int dwell=static_cast<int>(ui::held_or("compare:dwell",form.value("dwell_min",5)));ImGui::SetNextItemWidth(110*dpi);
            if(ImGui::InputInt("##dwell",&dwell,1,5)){dwell=std::clamp(dwell,low(g,"dwell_range"),high(g,"dwell_range"));ui::hold_sent("compare:dwell",dwell);client.command({{"action","gain_compare_form"},{"dwell_min",dwell}});}
            ImGui::SetItemTooltip("%s",str(g,"dwell_tip").c_str());ImGui::SameLine();ImGui::TextUnformatted("分");
            ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("繰り返し");
            ImGui::TableNextColumn();int rounds=static_cast<int>(ui::held_or("compare:rounds",form.value("rounds",2)));ImGui::SetNextItemWidth(110*dpi);
            if(ImGui::InputInt("##rounds",&rounds,1,1)){rounds=std::clamp(rounds,low(g,"rounds_range"),high(g,"rounds_range"));ui::hold_sent("compare:rounds",rounds);client.command({{"action","gain_compare_form"},{"rounds",rounds}});}
            ImGui::SetItemTooltip("%s",str(g,"rounds_tip").c_str());ImGui::SameLine();ImGui::TextUnformatted("周");
            ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::TextUnformatted("合計");
            ImGui::TableNextColumn();ImGui::TextUnformatted(str(g,"total").c_str());
            ImGui::EndTable();
        }
        ImGui::EndDisabled();
        const bool can_run=g.value("can_run",false);
        ImGui::BeginDisabled(running||analysing||!can_run);
        if(ui::button("比較を始める"))client.command({{"action","gain_compare_start"}});
        ImGui::EndDisabled();
        if(!can_run&&!running)ImGui::SetItemTooltip("受信（ローカル受信またはRFデータ配信サーバ）を開始してから実行してください。");
        ImGui::SameLine();ImGui::BeginDisabled(!running);
        if(ui::button("中止して元に戻す"))client.command({{"action","gain_compare_stop"}});
        ImGui::EndDisabled();
        ImGui::SameLine();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(str(g,"status").c_str());
        // results
        const auto& rows=g["rows"];const int best=g.contains("best")&&g["best"].is_number_integer()?g["best"].get<int>():-1;
        if(s.selected>=static_cast<int>(rows.size()))s.selected=-1;
        const float bottom=ImGui::GetFrameHeightWithSpacing()+ImGui::GetTextLineHeightWithSpacing()*3.2f;
        const auto& headers=g["headers"];
        if(ImGui::BeginTable("compare_results",static_cast<int>(headers.size()),
                             ImGuiTableFlags_Borders|ImGuiTableFlags_RowBg|ImGuiTableFlags_ScrollY|ImGuiTableFlags_SizingFixedFit,
                             {0,std::max(100*dpi,ImGui::GetContentRegionAvail().y-bottom)})) {
            ImGui::TableSetupScrollFreeze(0,1);
            for(size_t i=0;i<headers.size();++i) {   // as wide as the widest header line or cell
                float width=0;const std::string header=headers[i].get<std::string>();
                for(size_t start=0;start<=header.size();) {
                    const size_t end=std::min(header.find('\n',start),header.size());
                    width=std::max(width,ImGui::CalcTextSize(header.c_str()+start,header.c_str()+end).x);start=end+1;
                }
                for(const auto& row:rows)if(i<row.size())width=std::max(width,ImGui::CalcTextSize(row[i].get<std::string>().c_str()).x);
                ImGui::TableSetupColumn(header.c_str(),i+1==headers.size()?ImGuiTableColumnFlags_WidthStretch:ImGuiTableColumnFlags_WidthFixed,
                                        i+1==headers.size()?0:width+4*dpi);
            }
            // Two-line headers: draw them as text rows (TableHeadersRow takes one line).
            ImGui::TableNextRow(ImGuiTableRowFlags_Headers);
            for(size_t i=0;i<headers.size();++i){ImGui::TableSetColumnIndex(static_cast<int>(i));ImGui::TextUnformatted(headers[i].get<std::string>().c_str());}
            for(size_t r=0;r<rows.size();++r) {
                ImGui::TableNextRow();const bool is_best=static_cast<int>(r)==best;
                if(is_best)ImGui::TableSetBgColor(ImGuiTableBgTarget_RowBg0,IM_COL32(29,58,36,255));
                if(is_best)ImGui::PushStyleColor(ImGuiCol_Text,color(BEST_TEXT));
                for(size_t c=0;c<rows[r].size();++c) {
                    ImGui::TableSetColumnIndex(static_cast<int>(c));
                    if(c==0){ImGui::PushID(static_cast<int>(r));
                        if(ImGui::Selectable(rows[r][c].get<std::string>().c_str(),s.selected==static_cast<int>(r),ImGuiSelectableFlags_SpanAllColumns))s.selected=static_cast<int>(r);
                        ImGui::PopID();}
                    else ImGui::TextUnformatted(rows[r][c].get<std::string>().c_str());
                }
                if(is_best)ImGui::PopStyleColor();
            }
            ImGui::EndTable();
        }
        ImGui::SetItemTooltip("%s",str(g,"table_tip").c_str());
        ImGui::TextWrapped("%s",str(g,"summary").c_str());
        ImGui::BeginDisabled(running||rows.empty()||s.selected<0);
        if(ui::button("選んだ設定を使う"))client.command({{"action","gain_compare_use"},{"row",s.selected}});
        ImGui::EndDisabled();
        ImGui::SetItemTooltip("表で選んだ設定を今のゲイン設定にし、プロファイルにも保存します。");
        ImGui::SameLine();if(ui::button("結果のフォルダを開く"))client.command({{"action","gain_compare_folder"}});
        ImGui::SameLine(ImGui::GetWindowContentRegionMax().x-ImGui::CalcTextSize("閉じる").x-ImGui::GetStyle().FramePadding.x*2);
        if(ui::button("閉じる"))s.open=false;
        if(running){ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));ImGui::TextUnformatted("この窓を閉じても比較は続きます。");ImGui::PopStyleColor();}
    }
    ImGui::End();
    ImGui::PopStyleVar(2);ImGui::PopStyleColor(6);ImGui::PopFont();
}
}  // namespace t98
