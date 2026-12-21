/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// π/4-DQPSK / RTCM3 受信・解析 (DqpskAnalysis in app/dqpsk_controls.py).
#include "dqpsk_window.hpp"
#include "renderer.hpp"
#include <algorithm>
#include <string>
#include <windows.h>
#include <shobjidl.h>

namespace t98 {
namespace {
constexpr unsigned MUTED=0x9c8668, LINE=0x3a2c1c;
ImVec4 color(unsigned v){return ImGui::ColorConvertU32ToFloat4(IM_COL32((v>>16)&255,(v>>8)&255,v&255,255));}
std::string str(const nlohmann::json& j,const char* key){return j.contains(key)&&j[key].is_string()?j[key].get<std::string>():std::string();}
// QFileDialog.getOpenFileName for a session's metadata.json.
bool open_metadata(std::string& out) {
    IFileOpenDialog* dialog=nullptr;bool ok=false;
    if(FAILED(CoCreateInstance(CLSID_FileOpenDialog,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&dialog))))return false;
    const COMDLG_FILTERSPEC types[]={{L"受信メタデータ (metadata.json)",L"metadata.json"},{L"All files (*.*)",L"*.*"}};
    dialog->SetFileTypes(2,types);dialog->SetTitle(L"セッションの metadata.json を開く");
    IShellItem* item=nullptr;
    if(SUCCEEDED(dialog->Show(GetActiveWindow()))&&SUCCEEDED(dialog->GetResult(&item))) {
        PWSTR path=nullptr;
        if(SUCCEEDED(item->GetDisplayName(SIGDN_FILESYSPATH,&path))) {
            std::string s(WideCharToMultiByte(CP_UTF8,0,path,-1,nullptr,0,nullptr,nullptr),'\0');
            WideCharToMultiByte(CP_UTF8,0,path,-1,s.data(),static_cast<int>(s.size()),nullptr,nullptr);
            out=s.c_str();CoTaskMemFree(path);ok=true;
        }
        item->Release();
    }
    dialog->Release();return ok;
}
}  // namespace

void draw_dqpsk_window(ControllerClient& client,const nlohmann::json& status,float dpi,DqpskWindowState& s) {
    if(s.open!=s.sent_open){client.command({{"action","dqpsk_view"},{"open",s.open}});s.sent_open=s.open;}
    if(!s.open||!status.contains("dqpsk_view")||!status["dqpsk_view"].value("open",false))return;
    const auto& v=status["dqpsk_view"];
    const ImGuiViewport* view=ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(1000*dpi*.85f,view->WorkSize.x-20),std::min(650*dpi*.9f,view->WorkSize.y-20)},ImGuiCond_Appearing);
    ImGui::SetNextWindowPos({view->WorkPos.x+view->WorkSize.x*.5f,view->WorkPos.y+view->WorkSize.y*.5f},ImGuiCond_Appearing,{.5f,.5f});
    ImGui::PushFont(legacy_font(6),12.f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg,color(0x0b0a0d));ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_TitleBg,color(0x110f14));ImGui::PushStyleColor(ImGuiCol_TitleBgActive,color(0x23180d));
    ImGui::PushStyleColor(ImGuiCol_TableHeaderBg,color(0x17110b));ImGui::PushStyleColor(ImGuiCol_Header,color(0x3a2810));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize,1.f);ImGui::PushStyleVar(ImGuiStyleVar_FramePadding,{6*dpi,2*dpi});
    const std::string title=str(v,"title")+"###dqpsk_analysis";
    if(ImGui::Begin(title.c_str(),&s.open,ImGuiWindowFlags_NoCollapse|ImGuiWindowFlags_NoSavedSettings)) {
        if(ui::button("保存済みセッションを開く…")){std::string path;if(open_metadata(path)){client.command({{"action","dqpsk_load"},{"path",path}});s.selected=0;}}
        ImGui::SameLine();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(str(v,"mode").c_str());
        const bool saved=v.value("saved",false);
        ImGui::SameLine(ImGui::GetWindowContentRegionMax().x-ImGui::CalcTextSize("ライブ表示に戻る").x-ImGui::GetStyle().FramePadding.x*2);
        ImGui::BeginDisabled(!saved);
        if(ui::button("ライブ表示に戻る")){client.command({{"action","dqpsk_live"}});s.selected=0;}
        ImGui::EndDisabled();
        // receiver table
        const auto& rows=v["rows"];const auto& headers=v["headers"];
        s.selected=rows.empty()?0:std::clamp(s.selected,0,static_cast<int>(rows.size())-1);
        if(ImGui::BeginTable("dqpsk_rows",static_cast<int>(headers.size()),ImGuiTableFlags_Borders|ImGuiTableFlags_RowBg|ImGuiTableFlags_ScrollY|ImGuiTableFlags_SizingFixedFit,
                             {0,std::clamp(ImGui::GetTextLineHeightWithSpacing()*(rows.size()+1.6f),ImGui::GetTextLineHeightWithSpacing()*3,ImGui::GetContentRegionAvail().y*.35f)})) {
            ImGui::TableSetupScrollFreeze(0,1);
            for(const auto& h:headers)ImGui::TableSetupColumn(h.get<std::string>().c_str());
            ImGui::TableHeadersRow();
            for(size_t r=0;r<rows.size();++r) {
                ImGui::TableNextRow();const auto& values=rows[r]["values"];
                for(size_t c=0;c<values.size();++c) {
                    ImGui::TableSetColumnIndex(static_cast<int>(c));
                    if(c==0){ImGui::PushID(static_cast<int>(r));
                        if(ImGui::Selectable(values[c].get<std::string>().c_str(),s.selected==static_cast<int>(r),ImGuiSelectableFlags_SpanAllColumns)) {
                            s.selected=static_cast<int>(r);if(v.value("message",-1)>=0)client.command({{"action","dqpsk_message"},{"index",-1}});
                        }
                        ImGui::PopID();}
                    else ImGui::TextUnformatted(values[c].get<std::string>().c_str());
                }
            }
            ImGui::EndTable();
        }
        // RTCM3 messages of a saved session
        const auto& messages=v["messages"];const int message=v.value("message",-1);
        const std::string current=message>=0&&message<static_cast<int>(messages.size())?messages[message].get<std::string>():str(v,"whole");
        ImGui::BeginDisabled(!saved);ImGui::SetNextItemWidth(-1);
        if(ImGui::BeginCombo("##messages",saved?current.c_str():"")) {
            if(ImGui::Selectable(str(v,"whole").c_str(),message<0))client.command({{"action","dqpsk_message"},{"index",-1}});
            ImGuiListClipper clipper;clipper.Begin(static_cast<int>(messages.size()));
            while(clipper.Step())for(int i=clipper.DisplayStart;i<clipper.DisplayEnd;++i) {
                ImGui::PushID(i);
                if(ImGui::Selectable(messages[i].get<std::string>().c_str(),i==message))client.command({{"action","dqpsk_message"},{"index",i}});
                ImGui::PopID();
            }
            ImGui::EndCombo();
        }
        ImGui::EndDisabled();ImGui::SetItemTooltip("%s",str(v,"messages_tip").c_str());
        // details
        std::string details=message>=0?str(v,"message_details"):rows.empty()?str(v,"empty"):str(rows[s.selected],"details");
        const float note_h=ImGui::GetTextLineHeightWithSpacing()*2.4f;
        // Consolas (with Meiryo for Japanese) keeps the JSON indentation readable.
        ImGui::PushFont(legacy_font(2),13.f);
        ImGui::InputTextMultiline("##details",details.data(),details.size()+1,{-1,std::max(80*dpi,ImGui::GetContentRegionAvail().y-note_h)},ImGuiInputTextFlags_ReadOnly);
        ImGui::PopFont();
        ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));ImGui::TextWrapped("%s",str(v,"note").c_str());ImGui::PopStyleColor();
    }
    ImGui::End();
    ImGui::PopStyleVar(2);ImGui::PopStyleColor(6);ImGui::PopFont();
}
}  // namespace t98
