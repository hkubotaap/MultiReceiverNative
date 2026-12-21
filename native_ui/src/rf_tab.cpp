/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// The settings panel's RF接続 tab (app/rf_connection_controls.py): local / IP client / RF server.
#include "profile_tools.hpp"
#include "console.hpp"
#include "imgui.h"
#include "ui_controls.hpp"
#include <algorithm>
#include <cstdio>
#include <string>
#include <windows.h>
#include <bcrypt.h>

namespace t98 {
namespace {
constexpr unsigned MUTED=0x9c8668, TEXT=0xead9bf;
ImVec4 color(unsigned v){return ImGui::ColorConvertU32ToFloat4(IM_COL32((v>>16)&255,(v>>8)&255,v&255,255));}
std::string str(const nlohmann::json& j,const char* key){return j.contains(key)&&j[key].is_string()?j[key].get<std::string>():std::string();}
// secrets.token_hex(16): 32 hex digits from the system's cryptographic random source.
std::string token_hex() {
    unsigned char bytes[16]={};
    BCryptGenRandom(nullptr,bytes,sizeof(bytes),BCRYPT_USE_SYSTEM_PREFERRED_RNG);
    std::string out;char hex[3];
    for(unsigned char b:bytes){std::snprintf(hex,sizeof(hex),"%02x",b);out+=hex;}
    return out;
}
// RFNetworkStatus: the connection line while a client or server runs.
std::string network_line(const nlohmann::json& network) {
    if(!network.is_object())return "IP配信：停止中";
    const auto& metadata=network.contains("metadata")?network["metadata"]:nlohmann::json::object();
    const bool frames=str(metadata,"format")=="frames-v1",client=str(network,"mode")=="client";
    const int clients=network.value("clients",0);
    std::string mode=std::string(frames?"フレーム":"IQ")+(client?"受信中":clients?"配信中":"");
    if(!client&&!clients)mode="RFサーバ待受中";
    char text[256];
    std::snprintf(text,sizeof(text),"%s · %s%s · 合計 %.1f MiB",mode.c_str(),str(network,"endpoint").c_str(),
                  client?"":(" · 接続 "+std::to_string(clients)+"台").c_str(),network.value("bytes",0.)/(1024.*1024.));
    return text;
}
}  // namespace

void draw_rf_tab(ControllerClient& client,const nlohmann::json& status,float dpi,ProfileToolsState& s) {
    if(!status.contains("rf")||!status["rf"].is_object())return;
    const auto& rf=status["rf"];const bool stopped=status.value("state","")=="stopped",running=status.value("state","")=="running";
    const std::string mode=str(rf,"mode");const bool server=mode=="server",remote=mode!="local";
    if(!s.rf_loaded) {
        std::snprintf(s.rf_host,sizeof(s.rf_host),"%s",str(rf,server?"listen_host":"client_host").c_str());
        std::snprintf(s.rf_token,sizeof(s.rf_token),"%s",str(rf,"token").c_str());
        s.rf_loaded=true;s.rf_mode=mode;
    }
    if(s.rf_mode!=mode){std::snprintf(s.rf_host,sizeof(s.rf_host),"%s",str(rf,server?"listen_host":"client_host").c_str());s.rf_mode=mode;}
    auto send=[&](const char* key,const nlohmann::json& value){client.command({{"action","rf_settings"},{key,value}});};
    if(ImGui::BeginTable("rf_form",2,ImGuiTableFlags_SizingFixedFit)) {
        ImGui::TableSetupColumn("label");ImGui::TableSetupColumn("field",ImGuiTableColumnFlags_WidthStretch);
        // 動作モード + Correct IQ
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("動作モード");
        ImGui::TableNextColumn();ImGui::BeginDisabled(!stopped);ImGui::SetNextItemWidth(220*dpi);
        std::string mode_label=mode;for(const auto& m:rf["modes"])if(m[1]==mode)mode_label=m[0];
        if(ImGui::BeginCombo("##rf_mode",mode_label.c_str())) {
            for(const auto& m:rf["modes"])if(ImGui::Selectable(m[0].get<std::string>().c_str(),m[1]==mode))send("mode",m[1]);
            ImGui::EndCombo();
        }
        ImGui::EndDisabled();ImGui::SetItemTooltip("%s",str(rf,"mode_tip").c_str());
        ImGui::SameLine(0,24*dpi);bool correct=rf.value("correct_iq",true);
        if(fusion_checkbox("Correct IQ（DCオフセット自動補正）",&correct,str(rf,"correct_tip").c_str()))send("correct_iq",correct);
        // ホスト・ポート・最大接続数
        ImGui::BeginDisabled(!stopped||!remote);
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(server?"待受IP":"サーバIP / ホスト名");
        ImGui::TableNextColumn();ImGui::SetNextItemWidth(220*dpi);ImGui::InputText("##rf_host",s.rf_host,sizeof(s.rf_host));
        if(ImGui::IsItemDeactivatedAfterEdit())send(server?"listen_host":"client_host",std::string(s.rf_host));
        ImGui::SetItemTooltip("%s",str(rf,"host_tip").c_str());
        ImGui::SameLine(0,16*dpi);ImGui::TextUnformatted("TCPポート");ImGui::SameLine();
        int port=static_cast<int>(ui::held_or("rf:port",rf.value("port",9850)));ImGui::SetNextItemWidth(110*dpi);
        if(ImGui::InputInt("##rf_port",&port,0,0,ImGuiInputTextFlags_EnterReturnsTrue)||ImGui::IsItemDeactivatedAfterEdit()){port=std::clamp(port,1,65535);ui::hold_sent("rf:port",port);send("port",port);}
        ImGui::SetItemTooltip("サーバとクライアントで同じ番号にします（既定 9850）。");
        ImGui::BeginDisabled(!server);
        ImGui::SameLine(0,16*dpi);ImGui::TextUnformatted("最大接続数");ImGui::SameLine();
        int limit=static_cast<int>(ui::held_or("rf:max_clients",rf.value("max_clients",4)));ImGui::SetNextItemWidth(90*dpi);
        if(ImGui::InputInt("##rf_limit",&limit,1,1)){limit=std::clamp(limit,1,16);ui::hold_sent("rf:max_clients",limit);send("max_clients",limit);}
        ImGui::SetItemTooltip("同時に接続できるクライアント数の上限です（サーバのとき）。");
        ImGui::EndDisabled();
        // アクセスキー
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("アクセスキー");
        ImGui::TableNextColumn();ImGui::SetNextItemWidth(320*dpi);
        ImGui::InputTextWithHint("##rf_token","サーバとクライアントで同じアクセスキー（16文字以上）",s.rf_token,sizeof(s.rf_token),
                                 s.rf_reveal?ImGuiInputTextFlags_None:ImGuiInputTextFlags_Password);
        if(ImGui::IsItemDeactivatedAfterEdit())send("token",std::string(s.rf_token));
        ImGui::SetItemTooltip("サーバとクライアントで同じ文字列にします。知らない相手からの接続を防ぎます。");
        ImGui::SameLine();
        if(ui::button("キー生成")){std::snprintf(s.rf_token,sizeof(s.rf_token),"%s",token_hex().c_str());send("token",std::string(s.rf_token));}
        ImGui::SetItemTooltip("推測されにくいアクセスキーを自動で作ります。相手側にも同じキーを入力してください。");
        ImGui::SameLine();fusion_checkbox("表示",&s.rf_reveal,"伏せ字のアクセスキーを表示します。");
        ImGui::EndDisabled();
        // 配信形式 (server)
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::BeginDisabled(!stopped||!server);
        ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("配信形式");
        ImGui::TableNextColumn();ImGui::SetNextItemWidth(320*dpi);
        std::string format_label;for(const auto& f:rf["formats"])if(f[1]==rf["iq_format"])format_label=f[0];
        if(ImGui::BeginCombo("##rf_format",format_label.c_str())) {
            for(const auto& f:rf["formats"])if(ImGui::Selectable(f[0].get<std::string>().c_str(),f[1]==rf["iq_format"]))send("iq_format",f[1]);
            ImGui::EndCombo();
        }
        ImGui::SetItemTooltip("%s",str(rf,"format_tip").c_str());
        ImGui::EndDisabled();
        ImGui::EndTable();
    }
    ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));ImGui::TextWrapped("%s",str(rf,"hint").c_str());ImGui::PopStyleColor();
    if(remote&&running)ImGui::TextColored(color(TEXT),"%s",network_line(rf.contains("network")?rf["network"]:nlohmann::json()).c_str());
}
}  // namespace t98
