/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "perf_window.hpp"
#include "console.hpp"
#include "renderer.hpp"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <string>
#include <vector>
#include <windows.h>
#include <shellapi.h>

namespace t98 {
namespace {
constexpr unsigned MUTED=0x9c8668, LINE=0x3a2c1c, IDLE=0xff9a1f, TEXT=0xead9bf, BAD_TEXT=0xe04848;
constexpr double HISTORY_SEC=600, GAP_WINDOW_SEC=10;
ImU32 rgb(unsigned v,unsigned alpha=255){return IM_COL32((v>>16)&255,(v>>8)&255,v&255,alpha);}
ImVec4 color(unsigned v){return ImGui::ColorConvertU32ToFloat4(rgb(v));}
std::string str(const nlohmann::json& j,const char* key){return j.contains(key)&&j[key].is_string()?j[key].get<std::string>():std::string();}
// perf_monitor_window.LEVEL_COLORS / LEVEL_WORDS
unsigned level_color(const std::string& level){return level=="ok"?0x3fbf6f:level=="warn"?0xe0b030:level=="bad"?0xe04848:0x888888;}
const char* level_word(const std::string& level){return level=="ok"?"正常":level=="warn"?"注意":level=="bad"?"処理落ち":"—";}
int level_rank(const std::string& level){return level=="ok"?1:level=="warn"?2:level=="bad"?3:0;}

struct Row{std::string level,value,detail,word;};   // word: the lamp text when the monitor gives its own
Row item(const nlohmann::json& perf,const char* key) {
    if(!perf.contains(key)||!perf[key].is_object())return {"none","",""};
    const auto& j=perf[key];return {str(j,"level"),str(j,"value"),str(j,"detail"),str(j,"word")};
}
Row gui_row(const nlohmann::json& perf,const PerfWindowState& s) {
    const double gap=s.worst_gap(),warn=perf.value("gui_warn",.5),bad=perf.value("gui_bad",2.);
    char value[32];std::snprintf(value,sizeof(value),"%.2f秒",gap);
    return {gap<warn?"ok":gap<bad?"warn":"bad",value,"画面の描画の間隔（直近10秒の最大）。長いと表示や操作が止まって見えます。"};
}
bool measuring(const nlohmann::json& status){const auto& perf=status["perf"];return perf.value("enabled",false)&&status.value("state","")=="running"&&perf.contains("rf");}

void lamp(const Row& row,float dpi) {
    const ImVec2 p=ImGui::GetCursorScreenPos();const char* word=row.word.empty()?level_word(row.level):row.word.c_str();
    const ImVec2 t=ImGui::CalcTextSize(word);const float w=std::max(70*dpi,t.x+12*dpi),h=ImGui::GetFrameHeight();
    auto* d=ImGui::GetWindowDrawList();
    if(row.level!="none"){d->AddRectFilled(p,{p.x+w,p.y+h},rgb(level_color(row.level)),4*dpi);d->AddText({p.x+(w-t.x)*.5f,p.y+(h-t.y)*.5f},IM_COL32(17,17,17,255),word);}
    else d->AddText({p.x+(w-t.x)*.5f,p.y+(h-t.y)*.5f},rgb(0x888888),word);
    ImGui::Dummy({w,h});
}

// RF処理（%）と CPU（PC全体・RF受信部, one core = 100 %）, last 10 minutes (HistoryChart).
void chart(const nlohmann::json& perf,float dpi) {
    const ImVec2 size{ImGui::GetContentRegionAvail().x,std::max(210*dpi,ImGui::GetContentRegionAvail().y)};
    const ImVec2 p=ImGui::GetCursorScreenPos();ImGui::Dummy(size);
    auto* d=ImGui::GetWindowDrawList();d->AddRectFilled(p,{p.x+size.x,p.y+size.y},rgb(0x15110c));
    const float left=p.x+52*dpi,top=p.y+26*dpi,right=p.x+size.x-10*dpi,bottom=p.y+size.y-22*dpi;
    const auto& history=perf.contains("history")?perf["history"]:nlohmann::json::array();
    double peak=100;
    for(const auto& point:history)for(int i=1;i<=3;++i)if(point[i].is_number())peak=std::max(peak,point[i].get<double>());
    const double scale=std::max(110.,peak*1.1);const int step=scale<=220?50:100;
    for(int v=0;v<=static_cast<int>(scale);v+=step) {
        const float y=static_cast<float>(bottom-(bottom-top)*v/scale);d->AddLine({left,y},{right,y},rgb(0x5a4630));
        char label[16];std::snprintf(label,sizeof(label),"%d%%",v);const ImVec2 t=ImGui::CalcTextSize(label);
        d->AddText({left-4*dpi-t.x,y-t.y*.5f},rgb(MUTED),label);
    }
    d->AddText({left,bottom+3*dpi},rgb(MUTED),"10分前");
    d->AddText({right-ImGui::CalcTextSize("今").x,bottom+3*dpi},rgb(MUTED),"今");
    const struct{const char* name;int index;unsigned color;} series[]={{"RF処理",1,0x4fc3f7},{"CPU 全体",2,0xe0b030},{"CPU RF受信部(1コア=100%)",3,0xc070e0}};
    float x=left;
    for(const auto& serie:series) {
        const std::string legend=std::string("― ")+serie.name;d->AddText({x,p.y+6*dpi},rgb(serie.color),legend.c_str());x+=ImGui::CalcTextSize(legend.c_str()).x+16*dpi;
        std::vector<ImVec2> line;
        auto flush=[&]{if(line.size()>1)d->AddPolyline(line.data(),static_cast<int>(line.size()),rgb(serie.color),ImDrawFlags_None,1.6f*dpi);line.clear();};
        for(const auto& point:history) {
            if(!point[serie.index].is_number()){flush();continue;}
            const double age=point[0].get<double>(),value=std::clamp(point[serie.index].get<double>(),0.,scale);
            line.push_back({static_cast<float>(right-(right-left)*age/HISTORY_SEC),static_cast<float>(bottom-(bottom-top)*value/scale)});
        }
        flush();
    }
    if(history.empty()){const char* wait="受信中にモニタリングをオンにすると、1秒ごとに記録します。";const ImVec2 t=ImGui::CalcTextSize(wait);
        d->AddText({(left+right-t.x)*.5f,(top+bottom-t.y)*.5f},rgb(MUTED),wait);}
}

void log_lines(const char* id,const nlohmann::json& lines,const char* empty,bool stamped) {
    ImGui::PushStyleColor(ImGuiCol_ChildBg,color(0x07060a));
    if(ImGui::BeginChild(id,{0,0},ImGuiChildFlags_Borders)) {
        if(!lines.is_array()||lines.empty()){ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));ImGui::TextWrapped("%s",empty);ImGui::PopStyleColor();}
        else for(const auto& line:lines) {
            if(stamped&&line.is_array()&&line.size()==2)ImGui::Text("%s  %s",line[0].get<std::string>().c_str(),line[1].get<std::string>().c_str());
            else if(line.is_string())ImGui::TextUnformatted(line.get<std::string>().c_str());
        }
        if(ImGui::GetScrollY()>=ImGui::GetScrollMaxY()-1)ImGui::SetScrollHereY(1.f);   // follow new lines
    }
    ImGui::EndChild();ImGui::PopStyleColor();
}
}  // namespace

void PerfWindowState::frame(double now) {
    if(last_frame>0)gaps.emplace_back(now,now-last_frame);
    last_frame=now;
    while(!gaps.empty()&&now-gaps.front().first>GAP_WINDOW_SEC)gaps.pop_front();
}
double PerfWindowState::worst_gap() const {double worst=0;for(const auto& g:gaps)worst=std::max(worst,g.second);return worst;}

void draw_perf_status_button(const nlohmann::json& status,float dpi,PerfWindowState& s) {
    if(!status.contains("perf")){draw_playing_levels(status,dpi,0);return;}
    const auto& perf=status["perf"];std::vector<std::string> parts;unsigned tint=0xb98a52;std::vector<unsigned> tints;
    if(!perf.value("enabled",false)){parts={"処理モニタ: オフ"};tint=0x7a6a55;}
    else if(status.value("state","")!="running")parts={"処理モニタ: 受信停止中"};
    else if(!measuring(status))parts={"処理モニタ: 測定中"};
    else {
        const Row rows[]={item(perf,"rf"),item(perf,"audio"),item(perf,"cpu"),gui_row(perf,s),item(perf,"quality"),item(perf,"load")};
        std::string level="none";for(const auto& r:rows)if(level_rank(r.level)>level_rank(level))level=r.level;
        char cpu[16]="—";if(perf.contains("cpu_total")&&perf["cpu_total"].is_number())std::snprintf(cpu,sizeof(cpu),"%.0f%%",perf["cpu_total"].get<double>());
        const std::string rf=perf.contains("rf_ratio")&&perf["rf_ratio"].is_number()?rows[0].value:"—";
        parts={std::string("処理: ")+(level=="none"?"測定中":level_word(level)),"品質 "+(rows[4].value.empty()?"—":rows[4].value),"RF "+rf,std::string("CPU ")+cpu};
        if(level!="none")tint=level_color(level);
        // 原因: 品質が下がったとき、PC側の負荷の兆候があれば「PC負荷」、なければ「電波」（app/perf_monitor.py cause）。
        if(perf.contains("cause")&&perf["cause"].is_object()) {
            const std::string kind=str(perf["cause"],"kind");
            parts.push_back("原因 "+str(perf["cause"],"word"));
            tints.assign(parts.size(),tint);
            tints.back()=kind=="pc"?0xe0a040:kind=="radio"?0x5aaee0:kind=="pc_margin"?0xe0c070:kind=="ok"?0x8fbf8f:0x7a6a55;
        }
    }
    // 数値の桁が変わっても後ろの項目が動かないよう、項目ごとに「これまでで一番広かった幅」の区画に置く。
    static std::vector<float> cells;
    if(cells.size()!=parts.size())cells.assign(parts.size(),0.f);
    const float gap=ImGui::CalcTextSize("  ").x;float w=12*dpi;
    for(size_t k=0;k<parts.size();++k){cells[k]=std::max(cells[k],ImGui::CalcTextSize(parts[k].c_str()).x);w+=cells[k]+(k?gap:0);}
    draw_playing_levels(status,dpi,w);
    ImGui::SameLine(std::max(ImGui::GetCursorPosX(),ImGui::GetContentRegionMax().x-w));
    const ImVec2 origin=ImGui::GetCursorScreenPos();
    if(ImGui::InvisibleButton("##perf_status",{w,ImGui::GetTextLineHeight()}))s.open=!s.open;
    float x=origin.x+6*dpi;
    for(size_t k=0;k<parts.size();++k){
        ImGui::GetWindowDrawList()->AddText({x,origin.y},ImGui::GetColorU32(color(k<tints.size()?tints[k]:tint)),parts[k].c_str());
        x+=cells[k]+gap;
    }
    const std::string diagnosis=perf.contains("diagnosis")&&perf["diagnosis"].is_string()?perf["diagnosis"].get<std::string>():std::string();
    std::string tip="処理状況モニタを開きます（受信品質・RF受信部の余裕・RF処理・音声・CPU・画面の状態と、直近10分のグラフ）。";
    if(!diagnosis.empty())tip+="\n\n原因の判定: "+diagnosis;
    ImGui::SetItemTooltip("%s",tip.c_str());
}

void draw_perf_window(ControllerClient& client,const nlohmann::json& status,float dpi,PerfWindowState& s) {
    if(!s.open||!status.contains("perf"))return;
    const auto& perf=status["perf"];const bool enabled=perf.value("enabled",false),running=status.value("state","")=="running";
    const ImGuiViewport* view=ImGui::GetMainViewport();
    // Sized to fit the screen and kept inside it (the Qt window could open partly off screen).
    ImGui::SetNextWindowSize({std::min(800*dpi,view->WorkSize.x-20),std::min(680*dpi,view->WorkSize.y-20)},ImGuiCond_Appearing);
    ImGui::SetNextWindowPos({view->WorkPos.x+view->WorkSize.x*.5f,view->WorkPos.y+view->WorkSize.y*.5f},ImGuiCond_Appearing,{.5f,.5f});
    ImGui::PushFont(legacy_font(6),12.f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg,color(0x0b0a0d));ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_TitleBg,color(0x110f14));ImGui::PushStyleColor(ImGuiCol_TitleBgActive,color(0x23180d));
    const ImGuiCol slots[]={ImGuiCol_Tab,ImGuiCol_TabHovered,ImGuiCol_TabSelected,ImGuiCol_TabSelectedOverline,ImGuiCol_TabDimmed,ImGuiCol_TabDimmedSelected,
                            ImGuiCol_Button,ImGuiCol_ButtonHovered,ImGuiCol_ButtonActive,ImGuiCol_TableHeaderBg};
    const unsigned colors[]={0x110f14,0x2b2116,0x23180d,IDLE,0x110f14,0x23180d,ui::BUTTON,ui::BUTTON_HOVER,ui::BUTTON_ACTIVE,0x1a1510};
    for(int i=0;i<10;++i)ImGui::PushStyleColor(slots[i],color(colors[i]));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize,1.f);ImGui::PushStyleVar(ImGuiStyleVar_FramePadding,{6*dpi,2*dpi});
    if(ImGui::Begin("処理状況モニタ###perf_monitor",&s.open,ImGuiWindowFlags_NoCollapse|ImGuiWindowFlags_NoSavedSettings)) {
        bool on=enabled,notify=perf.value("notify",true);
        if(fusion_checkbox("モニタリングを有効にする",&on,"オフの間は測定・集計をしません（CPU の測定・ログの読み取りも止まります）。"))
            client.command({{"action","perf"},{"enabled",on}});
        ImGui::SameLine(0,16*dpi);
        if(fusion_checkbox("処理落ちを通知",&notify,"RF処理が95%を下回った状態が10秒続いたとき、受信品質（欠落率）の不良が1分続いたときに知らせます（戻ったときも）。\n通知の方法は 音声設定 → 通知 に従います。"))
            client.command({{"action","perf"},{"notify",notify}});
        ImGui::Spacing();
        // 結果（受信品質）→ 原因の兆候（RF受信部の余裕・RF処理・音声・CPU・画面）の順。
        const char* names[]={"受信品質","RF受信部の余裕","RF処理","音声","CPU","画面"};
        Row rows[6];
        if(!enabled){rows[2]={"none","","モニタリングはオフです。"};}
        else if(!running){rows[2]={"none","停止中","受信していません。"};rows[3]={"none","停止中",""};}
        else if(!measuring(status)){rows[2]={"none","測定中","1秒ほどで表示します。"};}
        else{rows[0]=item(perf,"quality");rows[1]=item(perf,"load");rows[2]=item(perf,"rf");rows[3]=item(perf,"audio");rows[4]=item(perf,"cpu");}
        if(enabled)rows[5]=gui_row(perf,s);
        if(ImGui::BeginTable("rows",4,ImGuiTableFlags_SizingFixedFit)) {
            ImGui::TableSetupColumn("name");ImGui::TableSetupColumn("lamp");ImGui::TableSetupColumn("value",ImGuiTableColumnFlags_WidthFixed,90*dpi);
            ImGui::TableSetupColumn("detail",ImGuiTableColumnFlags_WidthStretch);
            for(int i=0;i<6;++i) {
                ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(names[i]);
                ImGui::TableNextColumn();lamp(rows[i],dpi);
                ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(rows[i].value.c_str());
                ImGui::TableNextColumn();ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));ImGui::AlignTextToFramePadding();ImGui::TextWrapped("%s",rows[i].detail.c_str());ImGui::PopStyleColor();
            }
            ImGui::EndTable();
        }
        const std::string diagnosis=str(perf,"diagnosis");
        if(!diagnosis.empty()) {
            ImGui::Spacing();
            const std::string quality_level=str(perf.contains("quality")&&perf["quality"].is_object()?perf["quality"]:nlohmann::json::object(),"level");
            ImGui::PushStyleColor(ImGuiCol_Text,color(quality_level=="bad"||quality_level=="warn"?level_color(quality_level):TEXT));
            ImGui::TextWrapped("判定: %s",diagnosis.c_str());ImGui::PopStyleColor();
            ImGui::SetItemTooltip("%s","受信品質（結果）が悪いとき、PC側の負荷の兆候（RF受信部の余裕・RF処理・音声）があるかで、PC側か電波側かを推定します。\n"
                "兆候がないことは、PC負荷が原因でない証明ではありません（測っていない要因があります）。");
            ImGui::Spacing();
        }
        auto tab_flags=[&s](int index){if(s.select_tab!=index)return ImGuiTabItemFlags_None;s.select_tab=-1;return ImGuiTabItemFlags_SetSelected;};
        const float note_h=ImGui::GetTextLineHeightWithSpacing()*3+8*dpi;
        if(ImGui::BeginChild("perf_tabs",{0,-note_h})&&ImGui::BeginTabBar("perf_tab_bar")) {
            if(ImGui::BeginTabItem("グラフ（直近10分）",nullptr,tab_flags(0))){chart(perf,dpi);ImGui::EndTabItem();}
            if(ImGui::BeginTabItem("どこで止まったか",nullptr,tab_flags(1))) {
                ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));
                ImGui::TextWrapped("%s",perf.value("measuring",false)?"各プロセスの Python の停止と、時間のかかった処理です（直近10秒の最大）。":
                    "内訳は、モニタリングをオンにしてから受信を開始すると測ります（受信中にオンにした場合は、受信を停止して開始し直してください）。");
                ImGui::PopStyleColor();
                const double warn_ms=perf.value("stall_warn_ms",300.);
                if(ImGui::BeginTable("breakdown",5,ImGuiTableFlags_Borders|ImGuiTableFlags_RowBg|ImGuiTableFlags_SizingFixedFit)) {
                    for(const char* h:{"処理","Pythonの停止","GC","いちばん長い1回の処理"})ImGui::TableSetupColumn(h);
                    ImGui::TableSetupColumn("その他",ImGuiTableColumnFlags_WidthStretch);ImGui::TableHeadersRow();
                    if(perf.contains("breakdown"))for(const auto& r:perf["breakdown"]) {
                        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::TextUnformatted(r[0].get<std::string>().c_str());
                        ImGui::TableNextColumn();const double lag=r[1].get<double>();
                        if(lag>=warn_ms)ImGui::TextColored(color(BAD_TEXT),"%.0f ms",lag);else ImGui::Text("%.0f ms",lag);
                        ImGui::TableNextColumn();ImGui::Text("%.0f ms",r[2].get<double>());
                        ImGui::TableNextColumn();if(r[3].is_array())ImGui::Text("%s %.0f ms",r[3][0].get<std::string>().c_str(),r[3][1].get<double>());else ImGui::TextUnformatted("—");
                        ImGui::TableNextColumn();ImGui::TextUnformatted(r[4].get<std::string>().c_str());
                    }
                    ImGui::EndTable();
                }
                ImGui::SetItemTooltip("直近10秒の最大値です。\nPythonの停止: そのプロセスの Python が動けなかった最長時間（処理が同時に1つしか動かないため、"
                    "どれかの処理が長いと全部が待たされます）。\nいちばん長い1回の処理: 名前の付いた処理の、1回の処理時間の最長。");
                ImGui::TextUnformatted("一時停止の記録");
                log_lines("stalls",perf.contains("stalls")?perf["stalls"]:nlohmann::json::array(),"0.3秒以上の停止があると、ここに時刻と原因の候補を記録します。",true);
                ImGui::EndTabItem();
            }
            if(ImGui::BeginTabItem("音声の欠落ログ",nullptr,tab_flags(2))) {
                ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("音声の欠落ログ（有効にしてから記録された分）");
                ImGui::SameLine(ImGui::GetContentRegionMax().x-ImGui::CalcTextSize("ログファイルを開く").x-ImGui::GetStyle().FramePadding.x*2);
                if(ui::button("ログファイルを開く")) {
                    const std::string path=str(perf,"log_path");
                    std::wstring wide(MultiByteToWideChar(CP_UTF8,0,path.data(),static_cast<int>(path.size()),nullptr,0),L'\0');
                    MultiByteToWideChar(CP_UTF8,0,path.data(),static_cast<int>(path.size()),wide.data(),static_cast<int>(wide.size()));
                    ShellExecuteW(nullptr,L"open",wide.c_str(),nullptr,nullptr,SW_SHOWNORMAL);
                }
                log_lines("audio_log",perf.contains("audio_log")?perf["audio_log"]:nlohmann::json::array(),"処理の遅れによる音切れがあると、ここに記録します。",false);
                ImGui::EndTabItem();
            }
            ImGui::EndTabBar();
        }
        ImGui::EndChild();
        ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));
        ImGui::TextWrapped("RF処理: 実時間に対する処理量。100%%未満のぶんはSDR側であふれて捨てられたか、処理が遅れています。"
            "音声: 処理の遅れによる音切れ（電波由来の欠落は除く）。CPU: プロセス別は1コアを100%%とした値。"
            "画面: 画面の描画の間隔。処理落ちが続くときは、chを減らす・スケルチを上げる・データ受信の全ch監視を切るなどで負荷を下げてください。");
        ImGui::PopStyleColor();
    }
    ImGui::End();
    ImGui::PopStyleVar(2);ImGui::PopStyleColor(14);ImGui::PopFont();
}
}  // namespace t98
