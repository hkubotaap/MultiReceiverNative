/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "cleanup_window.hpp"
#include "console.hpp"
#include "renderer.hpp"
#include <algorithm>
#include <cstdio>
#include <vector>

namespace t98 {
namespace {
constexpr unsigned TEXT=0xead9bf, MUTED=0x9c8668, LINE=0x3a2c1c, IDLE=0xff9a1f, RED=0xff3355;
ImU32 rgb(unsigned v){return IM_COL32((v>>16)&255,(v>>8)&255,v&255,255);}
ImVec4 color(unsigned v){return ImGui::ColorConvertU32ToFloat4(rgb(v));}
std::string str(const nlohmann::json& j,const char* key){return j.contains(key)&&j[key].is_string()?j[key].get<std::string>():std::string();}
const char* KINDS[]={"recordings","wav","dqpsk","monitor","iq"};
const char* KIND_TIPS[]={"その日の交信の raw・edu・WAV をまとめて消します。","音声WAVだけを消し、raw・edu は残します。\nWAVは記録確認ツールで raw から作り直せます。",
    "π/4-DQPSKの受信データ（フォルダごと）です。","利用監視の交信ログ（usage_日付.csv）と、\n通話の頭の同期バースト記録（sync_日付.jsonl）です。\n許可設定・無線機ごとの集計は消しません。",
    "受信信号の記録（iq_capture の .cf32 と説明 .json）と、\nゲイン比較の結果（gain_compare の .csv）です。"};

// core.audio.data_cleanup.format_bytes
std::string format_bytes(double n) {
    char text[32];
    if(n>=1<<30)std::snprintf(text,sizeof(text),"%.1f GB",n/(1<<30));
    else if(n>=1<<20)std::snprintf(text,sizeof(text),"%.1f MB",n/(1<<20));
    else if(n>=1<<10)std::snprintf(text,sizeof(text),"%.1f KB",n/(1<<10));
    else std::snprintf(text,sizeof(text),"%.0f B",n);
    return text;
}
std::string kind_label(const nlohmann::json& kinds,const std::string& kind,int index) {
    for(const auto& k:kinds)if(k[0]==kind)return k[index].get<std::string>();
    return kind;
}
// selected_kinds(): WAV is already part of 録音 when both are ticked.
std::vector<std::string> chosen_kinds(const CleanupWindowState& s) {
    std::vector<std::string> out;
    for(const char* k:KINDS)if(s.kinds.count(k)&&!(std::string(k)=="wav"&&s.kinds.count("recordings")))out.push_back(k);
    return out;
}
// The (kind, day) pairs with data, the confirmation lines and the total size (DataCleanupWindow.selection/_plan_lines).
struct Selection{nlohmann::json items=nlohmann::json::array();std::vector<std::string> lines;double bytes=0;};
Selection selection(const nlohmann::json& cleanup,const CleanupWindowState& s) {
    Selection out;const auto& kinds=cleanup["kinds"];
    for(const std::string& kind:chosen_kinds(s)) {
        std::vector<std::string> days;double size=0;
        for(const auto& row:cleanup["rows"]) {
            const std::string day=row["day"];if(!s.days.count(day))continue;
            const double b=row["bytes"].value(kind,0.);if(b<=0)continue;
            days.push_back(day);size+=b;out.items.push_back({kind,day});
        }
        if(days.empty())continue;
        std::sort(days.begin(),days.end());out.bytes+=size;
        const std::string span=days.size()==1?days[0]:days.front()+" ～ "+days.back()+"（"+std::to_string(days.size())+"日）";
        out.lines.push_back("・"+kind_label(kinds,kind,1)+": "+span+"  "+format_bytes(size));
    }
    return out;
}
}  // namespace

void draw_cleanup_window(ControllerClient& client,const nlohmann::json& status,float dpi,CleanupWindowState& s) {
    if(s.open!=s.sent_open){client.command({{"action","cleanup_view"},{"open",s.open}});s.sent_open=s.open;}
    if(!s.open||!status.contains("cleanup"))return;
    const auto& cleanup=status["cleanup"];const bool busy=cleanup.value("busy",false),allowed=cleanup.value("allowed",true);
    const ImGuiViewport* view=ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(940*dpi*.8f,view->WorkSize.x-20),std::min(660*dpi*.95f,view->WorkSize.y-20)},ImGuiCond_Appearing);
    ImGui::SetNextWindowPos({view->WorkPos.x+view->WorkSize.x*.5f,view->WorkPos.y+view->WorkSize.y*.5f},ImGuiCond_Appearing,{.5f,.5f});
    ImGui::PushFont(legacy_font(6),12.f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg,color(0x0b0a0d));ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_TitleBg,color(0x110f14));ImGui::PushStyleColor(ImGuiCol_TitleBgActive,color(0x23180d));
    const ImGuiCol slots[]={ImGuiCol_Button,ImGuiCol_ButtonHovered,ImGuiCol_ButtonActive,ImGuiCol_TableHeaderBg,ImGuiCol_Header,ImGuiCol_HeaderHovered,ImGuiCol_HeaderActive};
    const unsigned colors[]={ui::BUTTON,ui::BUTTON_HOVER,ui::BUTTON_ACTIVE,0x17110b,0x3a2810,0x2b2116,0x4a3018};
    for(int i=0;i<7;++i)ImGui::PushStyleColor(slots[i],color(colors[i]));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize,1.f);ImGui::PushStyleVar(ImGuiStyleVar_FramePadding,{6*dpi,2*dpi});
    if(ImGui::Begin("データ整理###data_cleanup",&s.open,ImGuiWindowFlags_NoCollapse|ImGuiWindowFlags_NoSavedSettings)) {
        ImGui::AlignTextToFramePadding();ImGui::Text("データフォルダ: %s",str(cleanup,"folder").c_str());
        ImGui::SameLine(ImGui::GetContentRegionMax().x-ImGui::CalcTextSize("再集計").x-ImGui::GetStyle().FramePadding.x*2);
        if(ui::button("再集計"))client.command({{"action","cleanup_refresh"}});
        ImGui::TextUnformatted(str(cleanup,"total").c_str());
        if(!allowed){ImGui::TextColored(color(RED),"模擬モードではデータを削除しません（一覧の表示だけ）。");}
        // Days × kinds; click / Ctrl / Shift selects days as the Qt table's rows.
        const auto& rows=cleanup.contains("rows")?cleanup["rows"]:nlohmann::json::array();
        const float bottom_h=ImGui::GetFrameHeightWithSpacing()*9+ImGui::GetTextLineHeightWithSpacing()*3;
        const char* columns[]={"日付","録音(件)","録音(容量)","うちWAV","DQPSK(件)","DQPSK(容量)","利用監視ログ","IQ・測定","合計"};
        if(ImGui::BeginTable("days",9,ImGuiTableFlags_ScrollY|ImGuiTableFlags_RowBg|ImGuiTableFlags_BordersOuter|ImGuiTableFlags_BordersInnerV,{0,-bottom_h})) {
            ImGui::TableSetupScrollFreeze(0,1);for(const char* c:columns)ImGui::TableSetupColumn(c);ImGui::TableHeadersRow();
            std::vector<std::string> order;for(const auto& r:rows)order.push_back(r["day"]);
            for(const auto& r:rows) {
                const std::string day=r["day"];ImGui::TableNextRow();ImGui::TableNextColumn();
                if(ImGui::Selectable(day.c_str(),s.days.count(day)>0,ImGuiSelectableFlags_SpanAllColumns)) {
                    const ImGuiIO& io=ImGui::GetIO();
                    if(io.KeyShift&&!s.anchor.empty()) {
                        auto a=std::find(order.begin(),order.end(),s.anchor),b=std::find(order.begin(),order.end(),day);
                        if(a!=order.end()&&b!=order.end()){if(a>b)std::swap(a,b);if(!io.KeyCtrl)s.days.clear();s.days.insert(a,b+1);}
                    } else if(io.KeyCtrl){if(s.days.count(day))s.days.erase(day);else s.days.insert(day);s.anchor=day;}
                    else{s.days={day};s.anchor=day;}
                }
                const auto& counts=r["counts"];const auto& sizes=r["sizes"];
                const std::string cells[]={std::to_string(counts.value("recordings",0)),str(sizes,"recordings"),str(sizes,"wav"),
                    std::to_string(counts.value("dqpsk",0)),str(sizes,"dqpsk"),str(sizes,"monitor"),str(sizes,"iq"),str(r,"total")};
                for(const auto& c:cells){ImGui::TableNextColumn();ImGui::SetCursorPosX(ImGui::GetCursorPosX()+ImGui::GetContentRegionAvail().x-ImGui::CalcTextSize(c.c_str()).x);ImGui::TextUnformatted(c.c_str());}
            }
            ImGui::EndTable();
        }
        // 消す種類
        ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("消す種類:");
        for(int i=0;i<5;++i) {
            ImGui::SameLine();bool on=s.kinds.count(KINDS[i])>0;
            ImGui::BeginDisabled(std::string(KINDS[i])=="wav"&&s.kinds.count("recordings"));
            if(fusion_checkbox((kind_label(cleanup["kinds"],KINDS[i],1)+"##kind").c_str(),&on,KIND_TIPS[i])){if(on)s.kinds.insert(KINDS[i]);else s.kinds.erase(KINDS[i]);}
            ImGui::EndDisabled();
        }
        const Selection chosen=selection(cleanup,s);
        std::string text;
        if(s.days.empty())text="削除する日を一覧から選んでください（Ctrl・Shift で複数）";
        else if(chosen_kinds(s).empty())text=std::to_string(s.days.size())+" 日を選択中 — 消す種類にチェックを入れてください";
        else text=std::to_string(s.days.size())+" 日を選択中 → "+format_bytes(chosen.bytes)+" をごみ箱へ";
        if(busy)text="ごみ箱へ移しています…";
        ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(text.c_str());
        ImGui::SameLine(ImGui::GetContentRegionMax().x-ImGui::CalcTextSize("選んだ日のデータをごみ箱へ…").x-ImGui::GetStyle().FramePadding.x*2);
        ImGui::BeginDisabled(chosen.items.empty()||busy||!allowed);
        if(ui::button("選んだ日のデータをごみ箱へ…"))ImGui::OpenPopup("データの削除");
        ImGui::EndDisabled();
        auto confirm=[&](const char* title,const char* heading,const std::vector<std::string>& lines,const nlohmann::json& command) {
            if(!ImGui::BeginPopupModal(title,nullptr,ImGuiWindowFlags_AlwaysAutoResize))return;
            ImGui::TextUnformatted(heading);for(const auto& line:lines)ImGui::TextUnformatted(line.c_str());
            ImGui::Spacing();ImGui::TextUnformatted("ごみ箱へ移します（元に戻せます）。よろしいですか?");
            if(ui::button("はい(Y)")){client.command(command);ImGui::CloseCurrentPopup();}
            ImGui::SameLine();ImGui::SetItemDefaultFocus();
            if(ui::button("いいえ(N)")||ImGui::IsKeyPressed(ImGuiKey_Escape))ImGui::CloseCurrentPopup();
            ImGui::EndPopup();
        };
        confirm("データの削除","次のデータを削除します:",chosen.lines,{{"action","cleanup_delete"},{"items",chosen.items}});
        // 自動削除
        ImGui::SeparatorText("自動削除（ごみ箱へ）");
        bool automatic=cleanup.value("auto",false);
        if(fusion_checkbox("自動で実行する（起動1分後と1時間ごと）",&automatic,"オンにすると、下の設定で古いデータ・上限を超えた分を自動で削除します。\n今日の分と書き込み中のファイルは消しません。"))
            client.command({{"action","cleanup_settings"},{"auto",automatic}});
        ImGui::TextUnformatted("残す日数（今日を含む）");
        const auto& keep=cleanup.contains("keep_days")?cleanup["keep_days"]:nlohmann::json::object();
        for(int i=0;i<5;++i) {
            if(i&&i!=3)ImGui::SameLine(0,14*dpi);   // two rows, so the fields fit a narrow window
            ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(kind_label(cleanup["kinds"],KINDS[i],2).c_str());ImGui::SameLine();
            int days=s.keep_edit[i]>=0?s.keep_edit[i]:keep.value(KINDS[i],0);const int step=1,fast=10;
            ImGui::SetNextItemWidth(100*dpi);ImGui::PushID(i);
            const bool changed=ImGui::InputScalar("##keep",ImGuiDataType_S32,&days,&step,&fast,days>0?"%d 日":"無期限");
            days=std::clamp(days,0,3650);if(changed)s.keep_edit[i]=days;
            if((changed&&!ImGui::IsItemActive())||ImGui::IsItemDeactivatedAfterEdit()){client.command({{"action","cleanup_settings"},{"keep_days",{{KINDS[i],days}}}});s.keep_edit[i]=-1;}
            ImGui::SetItemTooltip("%sを、今日を含めてこの日数だけ残します。0 は無期限。",kind_label(cleanup["kinds"],KINDS[i],1).c_str());
            ImGui::PopID();
        }
        ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("容量の上限");ImGui::SameLine();
        double cap=s.cap_edit>=0?s.cap_edit:cleanup.value("cap_gb",0.);const double cap_step=1,cap_fast=10;
        ImGui::SetNextItemWidth(120*dpi);
        const bool cap_changed=ImGui::InputScalar("##cap",ImGuiDataType_Double,&cap,&cap_step,&cap_fast,cap>0?"%.1f GB":"なし");
        cap=std::clamp(cap,0.,100000.);if(cap_changed)s.cap_edit=cap;
        if((cap_changed&&!ImGui::IsItemActive())||ImGui::IsItemDeactivatedAfterEdit()){client.command({{"action","cleanup_settings"},{"cap_gb",cap}});s.cap_edit=-1;}
        ImGui::SetItemTooltip("対象の合計がこれを超えたら、古い日から対象をまとめて削除します。0 は上限なし。");
        ImGui::SameLine();ImGui::TextUnformatted("対象:");
        const auto& cap_kinds=cleanup.contains("cap_kinds")?cleanup["cap_kinds"]:nlohmann::json::array();
        for(const char* kind:{"recordings","dqpsk","monitor","iq"}) {
            ImGui::SameLine();bool on=std::find(cap_kinds.begin(),cap_kinds.end(),kind)!=cap_kinds.end();
            if(fusion_checkbox((kind_label(cleanup["kinds"],kind,2)+"##cap").c_str(),&on))client.command({{"action","cleanup_settings"},{"cap",{{kind,on}}}});
        }
        ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(str(cleanup,"preview").c_str());
        ImGui::SameLine(ImGui::GetContentRegionMax().x-ImGui::CalcTextSize("この設定で今すぐ削除…").x-ImGui::GetStyle().FramePadding.x*2);
        std::vector<std::string> plan_lines;if(cleanup.contains("plan_lines"))for(const auto& l:cleanup["plan_lines"])plan_lines.push_back(l);
        ImGui::BeginDisabled(plan_lines.empty()||busy||!allowed);
        if(ui::button("この設定で今すぐ削除…"))ImGui::OpenPopup("今すぐ自動削除");
        ImGui::EndDisabled();
        confirm("今すぐ自動削除","今の設定で次のデータを削除します:",plan_lines,{{"action","cleanup_run_now"}});
        const std::string last=str(cleanup,"last_run");
        ImGui::TextColored(color(MUTED),"%s",last.empty()?"自動削除はまだ実行していません":("前回の自動削除: "+last).c_str());
        const std::string message=str(cleanup,"message");
        if(!message.empty()){ImGui::PushStyleColor(ImGuiCol_Text,color(message.find('\n')!=std::string::npos?RED:TEXT));ImGui::TextWrapped("%s",message.c_str());ImGui::PopStyleColor();}
        ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));
        ImGui::TextWrapped("削除したデータはごみ箱から元に戻せます。許可設定・別名・手入力の鍵・無線機ごとの集計は対象外です。今日の書き込み中のファイルは残します。");
        ImGui::PopStyleColor();
    }
    ImGui::End();
    ImGui::PopStyleVar(2);ImGui::PopStyleColor(11);ImGui::PopFont();
}
}  // namespace t98
