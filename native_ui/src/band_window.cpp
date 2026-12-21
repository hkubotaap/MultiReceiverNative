/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// 帯域の管理: user bands — list, form, 新規 / 複製 / 削除 / 保存. The edit itself is bands::Editor.
#include "band_window.hpp"
#include "renderer.hpp"
#include "console.hpp"
#include <algorithm>
#include <cstdio>
#include <string>

namespace t98 {
namespace {
constexpr unsigned MUTED=0x9c8668, RED=0xff5c5c, GOOD=0x8fd8a0;
using Field=bands::Editor::Field;
ImVec4 color(unsigned v){return ImGui::ColorConvertU32ToFloat4(IM_COL32((v>>16)&255,(v>>8)&255,v&255,255));}

// The editor for a newly opened window, from the controller's catalog (nullptr until it arrives).
std::unique_ptr<bands::Editor> open_editor(const nlohmann::json& status) {
    if(!status.contains("band_manager"))return nullptr;
    const auto& catalog=status["band_manager"];
    if(!catalog.value("open",false)||!catalog.contains("builtin"))return nullptr;
    try {
        const auto& path=catalog["path"];
        return std::make_unique<bands::Editor>(bands::builtins_from(catalog),bands::customs_from(catalog),
            path.is_string()?std::filesystem::u8path(path.get<std::string>()):std::filesystem::path());
    } catch(const std::exception&) {
        return nullptr;
    }
}
}  // namespace

void draw_band_window(ControllerClient& client,const nlohmann::json& status,float dpi,BandWindowState& s) {
    if(s.open!=s.sent_open){client.command({{"action","band_manager"},{"open",s.open}});s.sent_open=s.open;if(!s.open){s.editor.reset();s.loaded.clear();}}
    if(!s.open)return;
    if(!s.editor&&!(s.editor=open_editor(status)))return;
    bands::Editor& e=*s.editor;
    const std::string in_use=status.contains("band")&&status["band"].is_string()?status["band"].get<std::string>():std::string();
    auto saved=[&]{nlohmann::json keys=nlohmann::json::array();for(const auto& k:e.saved_keys())keys.push_back(k);
        client.command({{"action","bands_saved"},{"keys",keys}});};
    const bands::Shown band=e.current();
    const bool editable=!band.builtin;
    // Numbers apply on Enter, the +/- buttons or leaving the field; text as it is typed.
    // The fields follow the edit unless one is being typed in.
    char values[96];std::snprintf(values,sizeof(values),"|%lld|%d|%d",static_cast<long long>(band.first_hz),band.count,band.first_number);
    const std::string signature=band.key+values+"|"+band.name+"|"+band.group+"|"+band.memo;
    if(signature!=s.loaded&&!ImGui::IsAnyItemActive()) {
        std::snprintf(s.name,sizeof(s.name),"%s",band.name.c_str());
        std::snprintf(s.group,sizeof(s.group),"%s",band.group=="CH"?"":band.group.c_str());
        std::snprintf(s.memo,sizeof(s.memo),"%s",band.memo.c_str());
        s.first=band.first_hz/1e6;s.last=band.last_hz/1e6;s.count=band.count;s.first_number=band.first_number;
        s.loaded=signature;
    }
    const ImGuiViewport* view=ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(980*dpi*.85f,view->WorkSize.x-20),std::min(660*dpi*.95f,view->WorkSize.y-20)},ImGuiCond_Appearing);
    ImGui::SetNextWindowPos({view->WorkPos.x+view->WorkSize.x*.5f,view->WorkPos.y+view->WorkSize.y*.5f},ImGuiCond_Appearing,{.5f,.5f});
    ImGui::PushFont(legacy_font(6),12.f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg,color(0x0b0a0d));ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_TitleBg,color(0x110f14));ImGui::PushStyleColor(ImGuiCol_TitleBgActive,color(0x23180d));
    ImGui::PushStyleColor(ImGuiCol_Header,color(0x3a2810));ImGui::PushStyleColor(ImGuiCol_ChildBg,color(0x08070a));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize,1.f);ImGui::PushStyleVar(ImGuiStyleVar_FramePadding,{6*dpi,2*dpi});
    bool open=true;
    if(ImGui::Begin("帯域の管理###band_manager",&open,ImGuiWindowFlags_NoCollapse|ImGuiWindowFlags_NoSavedSettings)) {
        const float bottom=ImGui::GetFrameHeightWithSpacing();
        // left: the bands (built-ins grey)
        ImGui::BeginGroup();
        ImGui::BeginChild("bands",{340*dpi,ImGui::GetContentRegionAvail().y-bottom},ImGuiChildFlags_Borders);
        std::string pick;
        for(const auto& [entry,edited]:e.entries()) {
            ImGui::PushID(entry.key.c_str());
            if(entry.builtin)ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));
            if(ImGui::Selectable(bands::entry_text(entry,edited).c_str(),entry.key==e.selected()))pick=entry.key;
            if(entry.builtin)ImGui::PopStyleColor();
            ImGui::PopID();
        }
        ImGui::EndChild();
        if(!pick.empty())e.select(pick);
        if(ui::button("新規"))e.add();
        ImGui::SameLine();if(ui::button("複製"))e.duplicate();
        ImGui::SetItemTooltip("%s",bands::COPY_TIP);
        ImGui::SameLine();ImGui::BeginDisabled(!editable);if(ui::button("削除"))e.remove(in_use);ImGui::EndDisabled();
        ImGui::EndGroup();
        ImGui::SameLine(0,16*dpi);
        // right: the form
        ImGui::BeginGroup();
        ImGui::BeginChild("form",{0,ImGui::GetContentRegionAvail().y-bottom});
        ImGui::BeginDisabled(!editable);
        if(ImGui::BeginTable("band_form",2,ImGuiTableFlags_SizingFixedFit)) {
            ImGui::TableSetupColumn("label");ImGui::TableSetupColumn("field",ImGuiTableColumnFlags_WidthStretch);
            auto row=[&](const char* label){ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(label);ImGui::TableNextColumn();};
            auto text_field=[&](const char* label,const char* id,char* buffer,size_t size,Field field,const char* hint,const char* tip) {
                row(label);ImGui::SetNextItemWidth(300*dpi);
                if(ImGui::InputTextWithHint(id,hint,buffer,size))e.update(field,std::string(buffer));
                if(tip)ImGui::SetItemTooltip("%s",tip);
            };
            const double step=bands::SPACING_HZ/1e6;
            text_field("名前","##name",s.name,sizeof(s.name),Field::Name,bands::NAME_HINT,nullptr);
            row("開始周波数（最初のch）");ImGui::SetNextItemWidth(200*dpi);
            if(ImGui::InputDouble("##first",&s.first,step,step*16,"%.6f MHz",ImGuiInputTextFlags_EnterReturnsTrue)||ImGui::IsItemDeactivatedAfterEdit())e.update(Field::FirstMhz,std::clamp(s.first,bands::LOW_MHZ,bands::HIGH_MHZ));
            ImGui::SetItemTooltip("%s",bands::FIRST_TIP);
            row("ch 数");ImGui::SetNextItemWidth(200*dpi);
            if(ImGui::InputInt("##count",&s.count,1,10,ImGuiInputTextFlags_EnterReturnsTrue)||ImGui::IsItemDeactivatedAfterEdit())e.update(Field::Count,std::clamp(s.count,1,bands::MAX_CHANNELS));
            ImGui::SetItemTooltip("%s",bands::COUNT_TIP);
            row("終了周波数（最後のch）");ImGui::SetNextItemWidth(200*dpi);
            if(ImGui::InputDouble("##last",&s.last,step,step*16,"%.6f MHz",ImGuiInputTextFlags_EnterReturnsTrue)||ImGui::IsItemDeactivatedAfterEdit())e.update(Field::LastMhz,std::clamp(s.last,bands::LOW_MHZ,bands::HIGH_MHZ));
            ImGui::SetItemTooltip("%s",bands::LAST_TIP);
            row("帯域幅");ImGui::TextUnformatted(bands::width_text(e.current()).c_str());
            text_field("ch 名の頭","##group",s.group,sizeof(s.group),Field::Group,bands::GROUP_HINT,bands::GROUP_TIP);
            row("最初の ch 番号");ImGui::SetNextItemWidth(200*dpi);
            if(ImGui::InputInt("##number",&s.first_number,1,10,ImGuiInputTextFlags_EnterReturnsTrue)||ImGui::IsItemDeactivatedAfterEdit())e.update(Field::FirstNumber,std::clamp(s.first_number,0,9999));
            ImGui::SetItemTooltip("%s",bands::NUMBER_TIP);
            text_field("メモ","##memo",s.memo,sizeof(s.memo),Field::Memo,"",nullptr);
            ImGui::EndTable();
        }
        ImGui::EndDisabled();
        // 受信方式: what is received and kept on this band, stored in the profile's [reception.<band>]
        {
            const nlohmann::json* row=nullptr;
            const nlohmann::json* reception=status.contains("profile_tools")&&status["profile_tools"].is_object()&&status["profile_tools"].contains("reception")&&status["profile_tools"]["reception"].is_object()?&status["profile_tools"]["reception"]:nullptr;
            if(reception&&reception->contains("bands"))for(const auto& b:(*reception)["bands"])if(b.value("key","")==band.key){row=&b;break;}
            const bool stopped=status.value("state","")=="stopped",running=status.value("state","")=="running";
            ImGui::SeparatorText("この帯域の受信方式（プロファイルに保存）");
            if(!row||!reception->value("editable",false)) {
                ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));
                ImGui::TextWrapped("%s",!reception||!reception->value("editable",false)?"プロファイルを選ぶと設定できます。":"新しい帯域は、保存してから設定できます。");
                ImGui::PopStyleColor();
            } else {
                auto set=[&](const char* field,const char* label,const char* tip) {
                    bool value=row->value(field,false);
                    if(fusion_checkbox(label,&value,tip))client.command({{"action","reception_plan"},{"band",band.key},{"field",field},{"value",value?"on":"off"}});
                };
                ImGui::TextUnformatted("変調方式");
                set("fsk","4値FSK（STD-T98 / T99 / T102）を受信する","オフにすると、この帯域では4値FSKの復調と通話の復号をしません。\nπ/4 DQPSKやIQの記録は動き続けます。");
                set("dqpsk","π/4 DQPSK を受信する（この帯域の全チャンネルを監視）","スペクトルで強いチャンネルを見つけると、確認用の受信枝を向けてデータ（RTCM3など）を復調します。\n確認できなかった訪問は保存しません。");
                ImGui::Dummy({0,4*dpi});
                ImGui::TextUnformatted("IQの取得方法");
                ImGui::BeginDisabled(!row->value("dqpsk",false));
                set("iq_channel","チャネルIQを常時保存する（38.4 kHz・DQPSKを確認したチャンネル）","π/4 DQPSKを確認したチャンネルのIQを、セッションごとに保存します（約1.1 MB/分）。");
                ImGui::EndDisabled();
                set("iq_manual","広帯域IQを手動で録音できる（受信信号の記録）","オフにすると、この帯域で受信しているとき「受信信号を記録」を使えません。");
                ImGui::SameLine();
                {
                    const nlohmann::json empty=nlohmann::json::object();
                    const auto& capture=status.contains("iq_capture")&&status["iq_capture"].is_object()?status["iq_capture"]:empty;
                    const bool can=capture.value("can",false)&&in_use==band.key&&row->value("iq_manual",false);
                    ImGui::BeginDisabled(!can);
                    if(ui::button("この帯域を記録"))client.command({{"action","iq_capture"}});
                    ImGui::EndDisabled();
                    ImGui::SetItemTooltip("今受信している帯域（%d秒）の広帯域IQを保存します。\n記録の長さと保存先は設定の「受信信号の記録」で決めます。",capture.value("seconds",0));
                }
                set("iq_trigger","トリガー録音を使う（通話・UC・周波数で開始）","オフにすると、この帯域を受信している間は、条件付き記録を行いません。\n条件そのものは設定の「受信信号の記録」で決めます。");
                ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));
                ImGui::TextWrapped(running&&in_use==band.key?"変更は、受信中の帯域なら次の受信開始から反映します（4値FSK・DQPSK・チャネルIQ）。手動録音とトリガー録音はすぐ反映します。":stopped?"変更は次の受信開始から反映します。":"変更は受信を止めて開始し直すと反映します。");
                ImGui::PopStyleColor();
            }
        }
        ImGui::TextWrapped("%s",bands::preview_text(e.current()).c_str());
        ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));
        if(!e.editable())ImGui::TextWrapped("%s",bands::READONLY_NOTE);
        ImGui::TextWrapped("%s",bands::NOTE);
        ImGui::PopStyleColor();
        if(!e.message().empty())ImGui::TextColored(color(e.error()?RED:GOOD),"%s",e.message().c_str());
        ImGui::EndChild();
        // bottom right: 保存 / 閉じる
        const float w=90*dpi;ImGui::SetCursorPosX(ImGui::GetCursorPosX()+std::max(0.f,ImGui::GetContentRegionAvail().x-2*w-ImGui::GetStyle().ItemSpacing.x));
        ImGui::BeginDisabled(!e.dirty());if(ui::button("保存",{w,0})&&e.save())saved();ImGui::EndDisabled();
        ImGui::SameLine();if(ui::button("閉じる",{w,0}))open=false;
        ImGui::EndGroup();
        // Closing with unsaved changes asks first; a refused save keeps the window with its reason.
        if(!open&&e.dirty()){open=true;ImGui::OpenPopup("変更の保存");}
        if(ImGui::BeginPopupModal("変更の保存",nullptr,ImGuiWindowFlags_AlwaysAutoResize)) {
            ImGui::TextUnformatted("変更を保存しますか?");
            if(ui::button("保存",{w,0})){if(e.save()){saved();s.closing=true;}ImGui::CloseCurrentPopup();}
            ImGui::SameLine();if(ui::button("破棄",{w,0})){e.discard();s.closing=true;ImGui::CloseCurrentPopup();}
            ImGui::SameLine();if(ui::button("キャンセル",{w,0})||ImGui::IsKeyPressed(ImGuiKey_Escape))ImGui::CloseCurrentPopup();
            ImGui::EndPopup();
        }
    }
    ImGui::End();
    ImGui::PopStyleVar(2);ImGui::PopStyleColor(6);ImGui::PopFont();
    if(s.closing||(!open&&!e.dirty())){s.open=false;s.closing=false;}
}
}  // namespace t98
