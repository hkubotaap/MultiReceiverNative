/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "audio_window.hpp"
#include "console.hpp"
#include "renderer.hpp"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <initializer_list>
#include <map>
#include <windows.h>
#include <shellapi.h>
#include <shlobj.h>
#include <shobjidl.h>

namespace t98 {
bool choice_combo(const char* id,const nlohmann::json& choices,const nlohmann::json& current,float width,nlohmann::json& picked);
namespace {
constexpr unsigned TEXT=0xead9bf, MUTED=0x9c8668, LINE=0x3a2c1c, IDLE=0xff9a1f;
ImU32 rgb(unsigned v){return IM_COL32((v>>16)&255,(v>>8)&255,v&255,255);}
ImVec4 color(unsigned v){return ImGui::ColorConvertU32ToFloat4(rgb(v));}
std::string str(const nlohmann::json& j,const char* key){return j.contains(key)&&j[key].is_string()?j[key].get<std::string>():std::string();}
void muted(const char* s){ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));ImGui::TextWrapped("%s",s);ImGui::PopStyleColor();}

std::wstring widen(const std::string& s) {
    std::wstring w(MultiByteToWideChar(CP_UTF8,0,s.data(),static_cast<int>(s.size()),nullptr,0),L'\0');
    MultiByteToWideChar(CP_UTF8,0,s.data(),static_cast<int>(s.size()),w.data(),static_cast<int>(w.size()));return w;
}
std::string narrow(const std::wstring& w) {
    std::string s(WideCharToMultiByte(CP_UTF8,0,w.data(),static_cast<int>(w.size()),nullptr,0,nullptr,nullptr),'\0');
    WideCharToMultiByte(CP_UTF8,0,w.data(),static_cast<int>(w.size()),s.data(),static_cast<int>(s.size()),nullptr,nullptr);return s;
}
// QFileDialog::getExistingDirectory: the shell folder picker, starting at ``start``.
bool pick_folder(const char* title,const std::string& start,std::string& out) {
    IFileOpenDialog* dialog=nullptr;bool ok=false;
    if(FAILED(CoCreateInstance(CLSID_FileOpenDialog,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&dialog))))return false;
    DWORD options=0;dialog->GetOptions(&options);dialog->SetOptions(options|FOS_PICKFOLDERS|FOS_FORCEFILESYSTEM);
    dialog->SetTitle(widen(title).c_str());
    IShellItem* folder=nullptr;
    if(!start.empty()&&SUCCEEDED(SHCreateItemFromParsingName(widen(start).c_str(),nullptr,IID_PPV_ARGS(&folder)))){dialog->SetFolder(folder);folder->Release();}
    if(SUCCEEDED(dialog->Show(GetActiveWindow()))) {
        IShellItem* item=nullptr;
        if(SUCCEEDED(dialog->GetResult(&item))) {
            PWSTR path=nullptr;
            if(SUCCEEDED(item->GetDisplayName(SIGDN_FILESYSPATH,&path))){out=narrow(path);CoTaskMemFree(path);ok=true;}
            item->Release();
        }
    }
    dialog->Release();return ok;
}
bool pick_notification_sound(const std::string& start,std::string& out) {
    IFileOpenDialog* dialog=nullptr;bool ok=false;
    if(FAILED(CoCreateInstance(CLSID_FileOpenDialog,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&dialog))))return false;
    DWORD options=0;dialog->GetOptions(&options);
    dialog->SetOptions(options|FOS_FILEMUSTEXIST|FOS_PATHMUSTEXIST|FOS_FORCEFILESYSTEM|FOS_NOCHANGEDIR);
    const COMDLG_FILTERSPEC types[]={{L"WAV音声 (*.wav)",L"*.wav"}};
    dialog->SetFileTypes(1,types);dialog->SetDefaultExtension(L"wav");dialog->SetTitle(L"通知音のWAVファイルを選ぶ");
    if(!start.empty())dialog->SetFileName(widen(start).c_str());
    IShellItem* item=nullptr;
    if(SUCCEEDED(dialog->Show(GetActiveWindow()))&&SUCCEEDED(dialog->GetResult(&item))) {
        PWSTR path=nullptr;
        if(SUCCEEDED(item->GetDisplayName(SIGDN_FILESYSPATH,&path))){out=narrow(path);CoTaskMemFree(path);ok=true;}
        item->Release();
    }
    dialog->Release();return ok;
}
std::string escape_percent(const std::string& s){std::string r;for(char c:s){r+=c;if(c=='%')r+='%';}return r;}

// One QSpinBox / QDoubleSpinBox row: special text at the minimum, suffix, +/- steps.
// Typed text is kept while editing and sent when the field loses focus.
void number_field(ControllerClient& client,const nlohmann::json& field,const nlohmann::json& values,float width) {
    static std::map<std::string,double> editing;
    const std::string name=str(field,"name"),special=str(field,"special"),suffix=str(field,"suffix");
    const int decimals=field.value("decimals",0);const double low=field.value("minimum",0.),high=field.value("maximum",0.);
    double value=ui::held_or("field:"+name,values.contains(name)&&values[name].is_number()?values[name].get<double>():low);
    static std::string active;   // the field being typed into (its group is the last item)
    if(active==name&&editing.count(name))value=editing[name];
    const std::string format=value==low&&!special.empty()?escape_percent(special):(decimals?"%.1f":"%.0f")+escape_percent(suffix);
    const double step=field.value("step",1.),fast=step*10;
    ImGui::SetNextItemWidth(width);
    const bool changed=ImGui::InputScalar(("##"+name).c_str(),ImGuiDataType_Double,&value,&step,&fast,format.c_str());
    if(ImGui::IsItemHovered(ImGuiHoveredFlags_ForTooltip))ImGui::SetTooltip("%s",str(field,"tip").c_str());
    value=std::clamp(value,low,high);
    if(changed)editing[name]=value;
    if(ImGui::IsItemActive())active=name;else if(active==name)active.clear();
    const bool commit=(changed&&!ImGui::IsItemActive())||ImGui::IsItemDeactivatedAfterEdit();
    if(commit) {
        const double sent=editing.count(name)?editing[name]:value;editing.erase(name);
        ui::hold_sent("field:"+name,decimals?std::round(sent*10)/10:std::round(sent));
        if(decimals)client.command({{"action","audio_field"},{"name",name},{"value",std::round(sent*10)/10}});
        else client.command({{"action","audio_field"},{"name",name},{"value",static_cast<long long>(std::llround(sent))}});
    }
}
// QFormLayout: label column, then the field (and an optional note after it).
void field_rows(ControllerClient& client,const nlohmann::json& schema,const nlohmann::json& audio,const char* tab,float dpi,
                std::initializer_list<const char*> names={}) {
    if(!ImGui::BeginTable(tab,2,ImGuiTableFlags_SizingFixedFit))return;
    ImGui::TableSetupColumn("label",ImGuiTableColumnFlags_WidthFixed);ImGui::TableSetupColumn("field",ImGuiTableColumnFlags_WidthStretch);
    for(const auto& field:schema["fields"]) {
        if(str(field,"tab")!=tab)continue;
        if(names.size()&&std::none_of(names.begin(),names.end(),[&](const char* name){return str(field,"name")==name;}))continue;
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(str(field,"label").c_str());
        ImGui::TableNextColumn();number_field(client,field,audio["fields"],170*dpi);
        if(str(field,"name")=="playback_buffer_frames"){ImGui::SameLine();ImGui::TextUnformatted(str(audio,"buffer_text").c_str());}
    }
    ImGui::EndTable();
}

void check_rows(ControllerClient& client,const nlohmann::json& schema,const nlohmann::json& audio,float dpi,
                std::initializer_list<const char*> names) {
    const auto& checks=audio["checks"];const auto& enabled=audio["enabled"];
    for(const char* key:names)for(const auto& item:schema["checks"]) {
        const std::string name=item[0],label=item[1],tip=item[2];
        if(name!=key)continue;
        bool value=checks.value(name,false);
        if(name=="record_frame_bits")ImGui::Indent(18*dpi);
        ImGui::BeginDisabled(!enabled.value(name,true));
        if(fusion_checkbox((label+"##"+name).c_str(),&value,tip.c_str()))client.command({{"action","audio_check"},{"name",name},{"value",value}});
        ImGui::EndDisabled();
        if(name=="record_frame_bits")ImGui::Unindent(18*dpi);
    }
}

// 聞き取り補正 rows: label | slider | value, as one QSlider row each. The dragged value is held until the
// button is released and then saved; until the status shows it, the slider keeps the value just set.
void listen_rows(ControllerClient& client,const nlohmann::json& schema,const nlohmann::json& audio,float dpi,
                 std::initializer_list<const char*> names) {
    static std::map<std::string,std::pair<int,double>> pending;   // name -> (value, drop time)
    if(!ImGui::BeginTable((std::string("listen_rows_")+*names.begin()).c_str(),3,ImGuiTableFlags_SizingFixedFit))return;
    ImGui::TableSetupColumn("label",ImGuiTableColumnFlags_WidthFixed,150*dpi);ImGui::TableSetupColumn("slider",ImGuiTableColumnFlags_WidthStretch);
    ImGui::TableSetupColumn("value",ImGuiTableColumnFlags_WidthFixed,70*dpi);
    for(const char* key:names)for(const auto& field:schema["fields"]) {
        const std::string name=str(field,"name");
        if(name!=key)continue;
        const int low=field.value("minimum",0),high=field.value("maximum",0);
        int value=audio["fields"].value(name,low);
        const auto held=pending.find(name);
        if(held!=pending.end()) {
            if(value==held->second.first||ImGui::GetTime()>held->second.second)pending.erase(held);
            else value=held->second.first;
        }
        bool off_at_maximum=false;
        if(audio.contains("listen")&&audio["listen"].contains("off_at_maximum"))
            for(const auto& item:audio["listen"]["off_at_maximum"])off_at_maximum|=item==name;
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(str(field,"label").c_str());
        ImGui::TableNextColumn();ImGui::SetNextItemWidth(-1);
        ImGui::SliderInt(("##"+name).c_str(),&value,low,high,"");
        const bool released=ImGui::IsItemDeactivatedAfterEdit();
        if(ImGui::IsItemActive()||released)pending[name]={value,ImGui::GetTime()+3.0};
        if(released)client.command({{"action","audio_field"},{"name",name},{"value",value}});
        if(ImGui::IsItemHovered(ImGuiHoveredFlags_ForTooltip))ImGui::SetTooltip("%s",str(field,"tip").c_str());
        ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();
        const std::string special=str(field,"special");
        char text[64];
        if(value==low&&!special.empty())std::snprintf(text,sizeof text,"%s",special.c_str());
        else if(off_at_maximum&&value==high)std::snprintf(text,sizeof text,"オフ");
        else std::snprintf(text,sizeof text,"%s%d%s",name.rfind("listen_gain",0)==0||name=="agc_max_boost_db"||name=="listen_clarity_db"?(value>0?"+":""):"",value,str(field,"suffix").c_str());
        const float width=ImGui::CalcTextSize(text).x;
        ImGui::SetCursorPosX(ImGui::GetCursorPosX()+std::max(0.f,ImGui::GetContentRegionAvail().x-width));
        ImGui::TextUnformatted(text);
    }
    ImGui::EndTable();
}

void listening_controls(ControllerClient& client,const nlohmann::json& schema,const nlohmann::json& audio,float dpi) {
    const bool agc=audio["checks"].value("speaker_agc",true);
    ImGui::SeparatorText("音量の自動調整（AGC）");
    ImGui::BeginDisabled(!agc);
    listen_rows(client,schema,audio,dpi,{"agc_target_db","agc_max_boost_db"});
    ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("合わせる速さ");ImGui::SameLine(150*dpi+ImGui::GetStyle().WindowPadding.x);
    const std::string speed=audio.contains("listen")?str(audio["listen"],"agc_speed"):std::string("normal");
    if(audio.contains("listen")&&audio["listen"].contains("agc_speeds"))for(const auto& item:audio["listen"]["agc_speeds"]) {
        const std::string id=item[0],label=item[1];
        ImGui::PushStyleColor(ImGuiCol_Button,id==speed?ui::color(ui::BUTTON_SELECTED):ImGui::GetStyleColorVec4(ImGuiCol_Button));
        if(ui::button((label+"##agc_speed_"+id).c_str(),{54*dpi,0}))client.command({{"action","audio_choice"},{"name","agc_speed"},{"value",id}});
        ImGui::PopStyleColor();ImGui::SameLine();
    }
    ImGui::NewLine();
    ImGui::SetItemTooltip("声の大きさの変化に、音量を合わせる速さです。速いと言葉の頭からそろいますが、息づかいや雑音にも反応します。");
    listen_rows(client,schema,audio,dpi,{"agc_floor_db"});
    ImGui::EndDisabled();
    if(!agc)muted("「音量を一定に保つ」をオンにすると調整できます。");
    ImGui::SeparatorText("全体の音量");
    listen_rows(client,schema,audio,dpi,{"listen_gain_db"});
    ImGui::SeparatorText("聞き取りやすくする");
    if(ui::button("初期値に戻す"))client.command({{"action","audio_listen_reset"}});
    ImGui::SetItemTooltip("ノイズ除去・低音カット・高音カット・声の明瞭さ・強弱の圧縮をすべて初期値（オフ）に戻します。");
    listen_rows(client,schema,audio,dpi,{"listen_noise_percent","listen_low_cut_hz","listen_high_cut_hz","listen_clarity_db","listen_compression"});
    muted("スピーカー再生だけに効く調整です。録音・解析・保存される音声は変わりません。");
}

void playback_tab(ControllerClient& client,const nlohmann::json& status,const nlohmann::json& schema,const nlohmann::json& audio,float dpi,AudioWindowState& s) {
    ImGui::SeparatorText("スピーカー再生");
    if(audio.contains("vocoders")) {
        for(const auto& kind:{std::string("ambe"),std::string("ralcwi")}) {
            const auto key=kind=="ambe"?"playback_engine":"ralcwi_playback_engine";
            const auto selected=audio.value(key,std::string("auto"));
            const auto& rows=audio["vocoders"][kind];
            std::string label=selected;
            for(const auto& row:rows)if(row.value("id","")==selected)label=row.value("label",selected);
            ImGui::SetNextItemWidth(390*dpi);
            if(ImGui::BeginCombo((kind=="ambe"?"AMBE+2 再生エンジン":"RALCWI 再生エンジン"),label.c_str())) {
                for(const auto& row:rows) {
                    const bool available=row.value("available",false);
                    const auto id=row.value("id",std::string());
                    const auto title=row.value("label",id)+(available?"":"（利用不可）");
                    ImGui::BeginDisabled(!available);
                    if(ImGui::Selectable(title.c_str(),selected==id))
                        client.command({{"action","audio_engine"},{"name",key},{"value",id}});
                    ImGui::EndDisabled();
                    const auto tip=available?row.value("note",std::string()):row.value("error",std::string());
                    if(ImGui::IsItemHovered(ImGuiHoveredFlags_AllowWhenDisabled))ImGui::SetTooltip("%s",tip.c_str());
                }
                ImGui::EndCombo();
            }
        }
        if(ImGui::Button("エンジン一覧を更新"))client.command({{"action","refresh_audio_engines"}});
        if(audio.value("vocoders_loading",false)){ImGui::SameLine();muted("利用可否を確認中…");}
        muted("補助解析のボコーダ一覧と共通です。変更は次に処理する音声から反映します。");
    }
    check_rows(client,schema,audio,dpi,{"voice_output","speaker_agc"});
    ImGui::Dummy({0,4*dpi});
    if(ImGui::BeginTable("volume",2,ImGuiTableFlags_SizingFixedFit)) {
        ImGui::TableSetupColumn("label",ImGuiTableColumnFlags_WidthFixed);ImGui::TableSetupColumn("field",ImGuiTableColumnFlags_WidthStretch);
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("音量");
        // QSlider + "N %" label; the dragged value is held until release, then saved.
        static bool dragging=false;static int held=100;
        ImGui::TableNextColumn();int volume=dragging?held:status.value("volume",100);ImGui::SetNextItemWidth(260*dpi);
        ImGui::SliderInt("##volume",&volume,0,200,"");
        dragging=ImGui::IsItemActive();held=volume;
        if(ImGui::IsItemDeactivatedAfterEdit())client.command({{"action","volume"},{"value",volume}});
        ImGui::SetItemTooltip("リアルタイム再生の音量です。100%%が標準、200%%で2倍です。");
        ImGui::SameLine();ImGui::Text("%d %%",volume);
        // リアルタイム再生のスピーカー: "" = the system default. Saved on change (audio_settings.json speaker_device).
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("スピーカー");
        ImGui::TableNextColumn();
        const std::string current=audio.value("speaker_device",std::string());
        nlohmann::json choices=nlohmann::json::array({nlohmann::json::array({"システムの既定の出力",""})});
        bool known=current.empty();
        if(status.contains("radio_bench")&&status["radio_bench"].contains("outputs"))
            for(const auto& item:status["radio_bench"]["outputs"]) {
                if(item[1].get<std::string>().empty())continue;
                known=known||item[1].get<std::string>()==current;choices.push_back(item);
            }
        if(!known)choices.push_back(nlohmann::json::array({current.substr(0,current.find('|'))+"（見つかりません）",current}));
        nlohmann::json picked;
        // Chosen while reception is stopped: the speaker is opened when reception starts.
        const bool receiving=status.value("state",std::string("stopped"))!="stopped";
        ImGui::BeginDisabled(receiving);
        if(choice_combo("##speaker_device",choices,current,360*dpi,picked))client.command({{"action","audio_speaker"},{"value",picked}});
        ImGui::EndDisabled();
        const std::string speaker_tip=receiving?"受信中は変更できません。受信を停止してから選んでください。":"リアルタイム再生で鳴らすスピーカーです。設定は保存され、次の受信開始から使います。\n接続されていない機器を選んでいるときは既定の出力で鳴らします。\n記録確認ツールの再生スピーカーとは別に保存します。";
        if(ImGui::IsItemHovered(ImGuiHoveredFlags_AllowWhenDisabled))ImGui::SetTooltip("%s",speaker_tip.c_str());
        ImGui::SameLine();
        ImGui::BeginDisabled(receiving);
        if(ui::button("更新##speaker"))client.command({{"action","radio_bench_refresh"}});
        ImGui::EndDisabled();
        if(ImGui::IsItemHovered(ImGuiHoveredFlags_AllowWhenDisabled))ImGui::SetTooltip("機器をつないだ後に押すと、スピーカーの一覧を読み直します。");
        ImGui::EndTable();
    }
    if(audio.contains("listen"))listening_controls(client,schema,audio,dpi);
    const auto mode=audio.value("playback_mode",std::string("simultaneous"));
    ImGui::SetNextItemWidth(280*dpi);
    if(ImGui::BeginCombo("再生方法",mode=="sequential"?"順次再生（通話ごと）":"同時再生")) {
        if(ImGui::Selectable("同時再生",mode=="simultaneous"))client.command({{"action","audio_playback_mode"},{"value","simultaneous"}});
        if(ImGui::Selectable("順次再生（通話ごと）",mode=="sequential"))client.command({{"action","audio_playback_mode"},{"value","sequential"}});
        ImGui::EndCombo();
    }
    if(mode=="sequential")muted("重なった通話を保持し、再生可能になった通話を順番に頭から再生します。");
    else field_rows(client,schema,audio,"audio",dpi,{"max_playback_channels"});
    muted("チャンネルごとのミュート・ソロ・優先は「チャンネル」で設定します。");
    muted("秘話は鍵待ち音声を保持し、鍵取得後に通話の頭から再生します。");
}

void quality_tab(ControllerClient& client,const nlohmann::json& schema,const nlohmann::json& audio,float dpi) {
    ImGui::SeparatorText("音質の調整");
    check_rows(client,schema,audio,dpi,{"hq_resampler","ambe_high_band_shelf","ai_denoise","noise_suppression"});
    field_rows(client,schema,audio,"audio",dpi,{"playback_quality_min_percent"});
    ImGui::SeparatorText("誤り訂正・音切れの補間");
    check_rows(client,schema,audio,dpi,{"soft_voice_fec","crc_concealment","pitch_plc","fill_lost_frames",
                                     "secret_live_buffer","flywheel_recovery","rich_undefined_as_voice"});
    field_rows(client,schema,audio,"audio",dpi,{"playback_buffer_frames"});
}

void ralcwi_tab(ControllerClient& client,const nlohmann::json& schema,const nlohmann::json& audio,float dpi) {
    ImGui::SeparatorText("RALCWIの復号");
    check_rows(client,schema,audio,dpi,{"ralcwi_decode","ralcwi_fec","ralcwi_soft_fec","ralcwi_short_conceal"});
    ImGui::SeparatorText("従来方式との比較用設定");
    check_rows(client,schema,audio,dpi,{"ralcwi_synth","ralcwi_pitch_preview"});
    muted("試験合成・音程確認は、本体のRALCWIデコードをオフにすると選べます。");
}

void recording_tab(ControllerClient& client,const nlohmann::json& status,const nlohmann::json& schema,const nlohmann::json& audio,float dpi) {
    ImGui::SeparatorText("自動録音");
    check_rows(client,schema,audio,dpi,{"recording","record_frame_bits"});
    ImGui::SeparatorText("保存する通話の条件");
    field_rows(client,schema,audio,"audio",dpi,{"min_recording_seconds","record_crc_min_percent","max_recordings"});
    ImGui::SeparatorText("保存先");
    ImGui::TextWrapped("%s",str(audio,"data_dir").c_str());
    ImGui::SetItemTooltip("実際のフォルダ: %s",str(audio,"data_dir_path").c_str());
    ImGui::BeginDisabled(status.value("mock",false));
    if(ui::button("保存先…")) {
        std::string folder;
        if(pick_folder("録音保存先（raw / rec / edu の親フォルダ）",str(audio,"data_dir_path"),folder))client.command({{"action","data_dir"},{"value",folder}});
    }
    ImGui::EndDisabled();ImGui::SetItemTooltip("%s",str(schema,"folder_tip").c_str());
    ImGui::SameLine();
    if(ui::button("フォルダを開く")) {
        const std::wstring path=widen(str(audio,"data_dir_path"));
        SHCreateDirectoryExW(nullptr,path.c_str(),nullptr);
        ShellExecuteW(nullptr,L"open",path.c_str(),nullptr,nullptr,SW_SHOWNORMAL);
    }
    muted("録音条件の変更は、新しい通話から適用します。録音の試聴・フレーム解析は「テスト・解析」から開けます。");
}

void channels_tab(ControllerClient& client,const nlohmann::json& status,const nlohmann::json& schema,const nlohmann::json& audio,float dpi,AudioWindowState& s) {
    const auto& rows=audio["channels"];const auto& roles=audio["roles"];const auto& role_list=schema["roles"];
    auto has=[&](const std::string& role,long long f){if(!roles.contains(role))return false;for(const auto& v:roles[role])if(v.get<long long>()==f)return true;return false;};
    const float table_h=std::max(170*dpi,ImGui::GetContentRegionAvail().y-ImGui::GetFrameHeightWithSpacing()*2-8*dpi);
    if(ImGui::BeginTable("roles",1+static_cast<int>(role_list.size()),ImGuiTableFlags_ScrollY|ImGuiTableFlags_RowBg|ImGuiTableFlags_BordersOuter|ImGuiTableFlags_BordersInnerV,{0,table_h})) {
        ImGui::TableSetupScrollFreeze(0,1);
        ImGui::TableSetupColumn("チャンネル",ImGuiTableColumnFlags_WidthStretch);
        for(const auto& r:role_list)ImGui::TableSetupColumn(r[1].get<std::string>().c_str(),ImGuiTableColumnFlags_WidthFixed);
        ImGui::TableNextRow(ImGuiTableRowFlags_Headers);
        for(int c=0;c<=static_cast<int>(role_list.size());++c) {
            ImGui::TableSetColumnIndex(c);ImGui::TableHeader(ImGui::TableGetColumnName(c));
            if(c==0)ImGui::SetItemTooltip("%s",str(schema,"channel_table_tip").c_str());
            else ImGui::SetItemTooltip("%s",role_list[c-1][2].get<std::string>().c_str());
        }
        std::vector<long long> order;for(const auto& row:rows)order.push_back(row["frequency"].get<long long>());
        for(const auto& row:rows) {
            const long long f=row["frequency"].get<long long>();const std::string label=str(row,"label");
            ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::PushID(static_cast<int>(f%2147483647));
            const bool selected=s.selected.count(f)>0;
            if(ImGui::Selectable(label.c_str(),selected)) {
                const ImGuiIO& io=ImGui::GetIO();
                if(io.KeyShift&&s.anchor>=0) {
                    auto a=std::find(order.begin(),order.end(),s.anchor),b=std::find(order.begin(),order.end(),f);
                    if(a!=order.end()&&b!=order.end()){if(a>b)std::swap(a,b);if(!io.KeyCtrl)s.selected.clear();s.selected.insert(a,b+1);}
                } else if(io.KeyCtrl){if(selected)s.selected.erase(f);else s.selected.insert(f);s.anchor=f;}
                else{s.selected={f};s.anchor=f;}
            }
            if(row.contains("tip"))ImGui::SetItemTooltip("%s",str(row,"tip").c_str());
            if(ImGui::IsItemClicked(ImGuiMouseButton_Right)) {
                if(!selected){s.selected={f};s.anchor=f;}
                s.menu_targets.assign(s.selected.begin(),s.selected.end());ImGui::OpenPopup("##audio_roles");
            }
            for(const auto& r:role_list) {
                ImGui::TableNextColumn();const std::string role=r[0];bool on=has(role,f);
                if(fusion_checkbox(("##"+role).c_str(),&on)) {
                    // Toggling a box on a selected row applies to every selected row (as Qt).
                    std::vector<long long> targets=selected&&s.selected.size()>1?std::vector<long long>(s.selected.begin(),s.selected.end()):std::vector<long long>{f};
                    client.command({{"action","role_frequencies"},{"role",role},{"frequencies",targets},{"enabled",on}});
                }
            }
            if(ImGui::BeginPopup("##audio_roles")) {
                const auto& targets=s.menu_targets;
                if(targets.size()==1)ImGui::TextDisabled("%s",label.c_str());else ImGui::TextDisabled("%zu チャンネルを選択中",targets.size());
                ImGui::Separator();
                if(status.contains("role_menu"))for(const auto& action:status["role_menu"]) {
                    if(!action.is_array()||action.size()!=3)continue;
                    const std::string role=action[0],text=action[1],tip=action[2];
                    size_t count=0;for(long long t:targets)count+=has(role,t)?1:0;
                    std::string item=text;if(targets.size()>1&&count&&count!=targets.size())item+="（"+std::to_string(count)+"/"+std::to_string(targets.size())+"）";
                    const bool checked=!targets.empty()&&count==targets.size();
                    if(ImGui::MenuItem(item.c_str(),nullptr,checked))client.command({{"action","role_frequencies"},{"role",role},{"frequencies",targets},{"enabled",!checked}});
                    ImGui::SetItemTooltip("%s",tip.c_str());
                    if(role=="exclude")ImGui::Separator();
                }
                ImGui::EndPopup();
            }
            ImGui::PopID();
        }
        ImGui::EndTable();
    }
    field_rows(client,schema,audio,"channels",dpi);
    ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(str(audio,"summary").c_str());
    ImGui::SameLine(ImGui::GetContentRegionMax().x-ImGui::CalcTextSize("すべて解除").x-ImGui::GetStyle().FramePadding.x*2);
    if(ui::button("すべて解除"))client.command({{"action","clear_all_roles"}});
    ImGui::SetItemTooltip("すべてのチャンネルの除外・ミュート・ソロ・優先・通知の設定を解除します。");
}

// One notice kind's sound: a Windows sound or a WAV file. Kinds other than 通話開始 can also follow the 通話開始 sound.
void sound_picker(ControllerClient& client,const nlohmann::json& schema,const std::string& category,const std::string& label,
                  const std::string& kind,const std::string& filename,float dpi,bool entry=false) {
    const bool inherit_allowed=entry||category!="call";   // 'category' is the entry key ("csm:..."/"code:...") when entry
    std::string sound_label=kind=="inherit"?str(schema,"notify_inherit"):"";
    for(const auto& sound:schema["notify_sounds"])if(sound[0]==kind)sound_label=sound[1];
    bool choose_file=false;
    auto send=[&](nlohmann::json request){request["action"]="notify";request[entry?"entry":"category"]=category;client.command(request);};
    ImGui::PushID(category.c_str());
    ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(label.c_str());ImGui::SameLine(170*dpi);ImGui::SetNextItemWidth(220*dpi);
    if(ImGui::BeginCombo("##kind",sound_label.c_str())) {
        if(inherit_allowed&&ImGui::Selectable(str(schema,"notify_inherit").c_str(),kind=="inherit"))send({{"notify_sound_kind","inherit"}});
        for(const auto& sound:schema["notify_sounds"]) {
            const std::string key=sound[0],text=sound[1];
            if(ImGui::Selectable(text.c_str(),key==kind)) {
                if(key=="custom"&&filename.empty())choose_file=true;
                else send({{"notify_sound_kind",key}});
            }
        }
        ImGui::EndCombo();
    }
    ImGui::SetItemTooltip("Windows標準の音、または任意のWAVファイルを選べます。");
    ImGui::SameLine();if(ui::button("WAVを選ぶ…"))choose_file=true;
    ImGui::SameLine();if(ui::button("試す"))client.command({{"action","test_notification"},{entry?"entry":"category",category}});
    if(choose_file) {
        std::string path;
        if(pick_notification_sound(filename,path))send({{"notify_sound_kind","custom"},{"notify_sound_file",path}});
    }
    if(kind=="custom"){ImGui::Indent(170*dpi);ImGui::TextWrapped("%s",filename.c_str());ImGui::Unindent(170*dpi);}
    ImGui::PopID();
}

void notify_tab(ControllerClient& client,const nlohmann::json& schema,const nlohmann::json& audio,float dpi,AudioWindowState& s) {
    for(const char* key:{"notify_desktop","notify_sound"}) {
        bool value=audio.value(key,true);const auto& text=schema[key];
        if(fusion_checkbox((text[0].get<std::string>()+"##"+key).c_str(),&value,text[1].get<std::string>().c_str()))
            client.command({{"action","notify"},{key,value}});
    }
    ImGui::BeginDisabled(!audio.value("notify_sound",true));
    ImGui::TextUnformatted("通知ごとの音");
    const auto& overrides=audio.contains("notify_sound_overrides")?audio["notify_sound_overrides"]:nlohmann::json::object();
    if(schema.contains("notify_categories"))for(const auto& category:schema["notify_categories"]) {
        const std::string id=category[0],label=category[1];
        if(id=="call")sound_picker(client,schema,id,label,audio.value("notify_sound_kind","information"),str(audio,"notify_sound_file"),dpi);
        else if(overrides.contains(id))sound_picker(client,schema,id,label,overrides[id].value("kind","inherit"),str(overrides[id],"file"),dpi);
    }
    if(audio.contains("notify_entries")&&!audio["notify_entries"].empty()) {
        ImGui::Spacing();ImGui::TextUnformatted("CSM・ユーザーコードごとの音（通話開始の通知で、一致した局・コードの音を優先します）");
        for(const auto& row:audio["notify_entries"])
            sound_picker(client,schema,row.value("key",""),row.value("label",""),row.value("kind","inherit"),str(row,"file"),dpi,true);
    }
    ImGui::EndDisabled();
    muted("「試す」でその種類の通知音を確認できます。「通話開始と同じ」を選ぶと通話開始の音を使います。");
    if(ImGui::BeginTable("notify_form",2,ImGuiTableFlags_SizingFixedFit)) {
        ImGui::TableSetupColumn("label",ImGuiTableColumnFlags_WidthFixed);ImGui::TableSetupColumn("field",ImGuiTableColumnFlags_WidthStretch);
        const std::pair<const char*,char*> lists[]={{"notify_csms",s.csms},{"notify_user_codes",s.user_codes}};
        for(const auto& [key,buffer]:lists) {
            const auto& text=schema[key];
            ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(text[0].get<std::string>().c_str());
            ImGui::TableNextColumn();ImGui::SetNextItemWidth(-1);
            ImGui::InputTextWithHint((std::string("##")+key).c_str(),text[1].get<std::string>().c_str(),buffer,512);
            if(ImGui::IsItemDeactivatedAfterEdit())client.command({{"action","notify"},{key,std::string(buffer)}});
            ImGui::SetItemTooltip("%s",text[2].get<std::string>().c_str());
        }
        ImGui::EndTable();
    }
    if(ImGui::BeginTable("cooldown",2,ImGuiTableFlags_SizingFixedFit)) {
        ImGui::TableSetupColumn("label",ImGuiTableColumnFlags_WidthFixed);ImGui::TableSetupColumn("field",ImGuiTableColumnFlags_WidthStretch);
        for(const auto& field:schema["fields"])if(str(field,"name")=="notify_cooldown_seconds") {
            ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(str(field,"label").c_str());
            ImGui::TableNextColumn();number_field(client,field,audio["fields"],170*dpi);
        }
        ImGui::EndTable();
    }
    muted("周波数で通知するチャンネルは「チャンネル」タブの「通知」列、またはチャンネル履歴の列を右クリックして設定します。"
          "1 通話につき 1 回だけ通知します。通知をクリックすると、そのチャンネルを選択します。");
    ImGui::SeparatorText("受信の異常を通知");
    {bool value=audio.value("health_stall",true);const auto& text=schema["health_stall"];
     if(fusion_checkbox(text[0].get<std::string>().c_str(),&value,text[1].get<std::string>().c_str()))client.command({{"action","notify"},{"health_stall",value}});}
    if(ImGui::BeginTable("health",2,ImGuiTableFlags_SizingFixedFit)) {
        ImGui::TableSetupColumn("label",ImGuiTableColumnFlags_WidthFixed);ImGui::TableSetupColumn("field",ImGuiTableColumnFlags_WidthStretch);
        for(const auto& field:schema["fields"])if(str(field,"tab")=="notify"&&str(field,"name")!="notify_cooldown_seconds") {
            ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(str(field,"label").c_str());
            ImGui::TableNextColumn();number_field(client,field,audio["fields"],170*dpi);
        }
        ImGui::EndTable();
    }
}
}  // namespace

// 無線機の接続 (AudioControls._build_radio_input_tab): ① radio speaker → PC input, ② PC output → radio microphone.
bool choice_combo(const char* id,const nlohmann::json& choices,const nlohmann::json& current,float width,nlohmann::json& picked) {
    std::string label;for(const auto& c:choices)if(c[1]==current)label=c[0];
    ImGui::SetNextItemWidth(width);bool changed=false;
    if(ImGui::BeginCombo(id,label.c_str())) {
        for(size_t i=0;i<choices.size();++i){ImGui::PushID(static_cast<int>(i));
            if(ImGui::Selectable(choices[i][0].get<std::string>().c_str(),choices[i][1]==current)){picked=choices[i][1];changed=true;}
            ImGui::PopID();}
        ImGui::EndCombo();
    }
    return changed;
}
void radio_tab(ControllerClient& client,const nlohmann::json& status,float dpi,AudioWindowState& s,bool testing=false) {
    if(!status.contains("radio_bench")||!status["radio_bench"].value("open",false)){muted("入出力の一覧を読み込んでいます…");return;}
    const auto& r=status["radio_bench"];const auto& t=r["texts"];
    auto setting=[&](const char* field,const nlohmann::json& value){client.command({{"action","radio_setting"},{"field",field},{"value",value}});};
    const float wide=std::max(200*dpi,ImGui::GetContentRegionAvail().x-200*dpi);
    nlohmann::json picked;
    if(!testing) {
        ImGui::SeparatorText(str(t,"receive_title").c_str());
        muted(str(t,"receive_note").c_str());
        if(ImGui::BeginTable("radio_in",2,ImGuiTableFlags_SizingFixedFit)) {
            auto row=[&](const char* label){ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(label);ImGui::TableNextColumn();};
            row("つないだPCの入力");
            if(choice_combo("##radio_input",r["inputs"],r["input"],wide-70*dpi,picked))setting("input",picked);
            ImGui::SetItemTooltip("%s",str(t,"device_tip").c_str());
            ImGui::SameLine();if(ui::button("更新##in"))client.command({{"action","radio_bench_refresh"}});
            ImGui::SetItemTooltip("%s",str(t,"input_refresh_tip").c_str());
            row("ReSpeakerで録る場合");
            if(choice_combo("##radio_channel",r["channels"],r["channel"],wide,picked))setting("channel",picked);
            ImGui::SetItemTooltip("%s",str(t,"channel_tip").c_str());
            row("無線機のチャンネル");
            if(choice_combo("##radio_frequency",r["frequencies"],r["frequency"],wide,picked))setting("frequency",picked);
            ImGui::SetItemTooltip("%s",str(t,"frequency_tip").c_str());
            ImGui::EndTable();
        }
        muted("入力レベルの確認と無線機への試験音出力は、メイン画面の「テスト・解析」→「無線機テスト」で行えます。");
        return;
    }
    ImGui::SeparatorText("入力レベルの確認");
    muted("録音する入力・チャンネルは「音声設定」→「無線機入力」で設定します。");
    if(ImGui::BeginTable("radio_meter",2,ImGuiTableFlags_SizingFixedFit)) {
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("音の大きさ");ImGui::TableNextColumn();
        const bool meter=r.value("meter",false);
        ImGui::PushStyleColor(ImGuiCol_Button,meter?ui::color(ui::BUTTON_SELECTED):ImGui::GetStyleColorVec4(ImGuiCol_Button));
        if(ui::button(meter?"録る音の大きさを見る（測定中）":"録る音の大きさを見る"))client.command({{"action","radio_meter"},{"on",!meter}});
        ImGui::PopStyleColor();ImGui::SetItemTooltip("%s",str(t,"meter_tip").c_str());
        ImGui::SameLine();ImGui::TextUnformatted(str(r,"meter_text").c_str());
        ImGui::EndTable();
    }
    ImGui::SeparatorText(str(t,"send_title").c_str());
    ImGui::PushStyleColor(ImGuiCol_Text,color(0xe05a4a));ImGui::TextWrapped("%s",str(t,"send_warning").c_str());ImGui::PopStyleColor();
    if(ImGui::BeginTable("radio_out",2,ImGuiTableFlags_SizingFixedFit)) {
        auto row=[&](const char* label){ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(label);ImGui::TableNextColumn();};
        row("つないだPCの出力");
        if(choice_combo("##radio_output",r["outputs"],r["output"],wide-70*dpi,picked))setting("output",picked);
        ImGui::SetItemTooltip("%s",str(t,"output_tip").c_str());
        ImGui::SameLine();if(ui::button("更新##out"))client.command({{"action","radio_bench_refresh"}});
        ImGui::SetItemTooltip("%s",str(t,"output_refresh_tip").c_str());
        row("聞かせる音の大きさ");
        const double low=r["level_range"][0],high=r["level_range"][1];
        double level=s.radio_level<=0?s.radio_level:r.value("level",-20.);
        ImGui::SetNextItemWidth(160*dpi);
        if(ImGui::InputDouble("##radio_level",&level,1,5,"%.0f dBFS",ImGuiInputTextFlags_EnterReturnsTrue)||ImGui::IsItemDeactivatedAfterEdit()) {
            level=std::clamp(level,low,high);setting("level",level);s.radio_level=1;
        } else if(ImGui::IsItemActive())s.radio_level=level;
        ImGui::SetItemTooltip("%s",str(t,"level_tip").c_str());
        row("つなぎ方の確認");
        const int lo=r["seconds_range"][0],hi=r["seconds_range"][1];
        ImGui::SetNextItemWidth(110*dpi);ImGui::InputInt("##radio_seconds",&s.radio_seconds,1,5);s.radio_seconds=std::clamp(s.radio_seconds,lo,hi);
        ImGui::SameLine();ImGui::TextUnformatted("秒");ImGui::SameLine();
        const bool playing=r.value("playing",false);
        if(ui::button(playing?"止める":"試験音を鳴らす")) {
            if(playing)client.command({{"action","radio_test"},{"stop",true}});
            else if(!s.radio_confirmed)ImGui::OpenPopup("試験音");
            else client.command({{"action","radio_test"},{"seconds",s.radio_seconds}});
        }
        ImGui::SetItemTooltip("%s",str(t,"test_tip").c_str());
        ImGui::SameLine();ImGui::TextUnformatted(str(r,"output_text").c_str());
        // As the Qt dialog: the first test sound in a session asks once (VOX transmits for real).
        if(ImGui::BeginPopupModal("試験音",nullptr,ImGuiWindowFlags_AlwaysAutoResize)) {
            ImGui::TextUnformatted(str(t,"test_confirm").c_str());
            if(ui::button("はい",{90*dpi,0})){s.radio_confirmed=true;client.command({{"action","radio_test"},{"seconds",s.radio_seconds}});ImGui::CloseCurrentPopup();}
            ImGui::SameLine();if(ui::button("いいえ",{90*dpi,0})||ImGui::IsKeyPressed(ImGuiKey_Escape))ImGui::CloseCurrentPopup();
            ImGui::EndPopup();
        }
        ImGui::EndTable();
    }
}

void draw_radio_test_controls(ControllerClient& client,const nlohmann::json& status,float dpi,AudioWindowState& s) {
    radio_tab(client,status,dpi,s,true);
}

void draw_recording_tools(ControllerClient& client,const nlohmann::json& status) {
    if(!status.contains("audio_schema")||!status.contains("audio"))return;
    if(ui::button("フレーム解析…"))client.command({{"action","key_tool"},{"frame_anatomy",true}});
    ImGui::SetItemTooltip("%s",str(status["audio_schema"],"frame_analysis_tip").c_str());
    ImGui::BeginDisabled(status.value("mock",false));
    if(ui::button("既存のSDR#録音フォルダを開く…")) {
        std::string folder;
        if(pick_folder("SDR#録音ライブラリ（raw / rec / edu の親フォルダ）",str(status["audio"],"data_dir_path"),folder))
            client.command({{"action","key_tool"},{"data_directory",folder}});
    }
    ImGui::EndDisabled();
    ImGui::SetItemTooltip("raw / rec / edu が入っているフォルダを指定して試聴します。");
}

void sync_radio_bench_view(ControllerClient& client,AudioWindowState& s) {
    // Leaving the test page stops its active devices even if the input settings remain visible.
    if(s.radio_test_shown&&!s.radio_test_visible) {
        client.command({{"action","radio_meter"},{"on",false}});
        client.command({{"action","radio_test"},{"stop",true}});
    }
    s.radio_test_shown=s.radio_test_visible;
    const bool visible=s.radio_input_visible||s.radio_test_visible||s.playback_visible;
    if(visible!=s.radio_shown){client.command({{"action","radio_bench_view"},{"open",visible}});s.radio_shown=visible;}
}

void draw_audio_window(ControllerClient& client,const nlohmann::json& status,float dpi,AudioWindowState& s) {
    s.radio_input_visible=false;s.playback_visible=false;
    if(!s.open||!status.contains("audio")||!status.contains("audio_schema"))return;
    const auto& audio=status["audio"];const auto& schema=status["audio_schema"];
    if(audio!=s.applied&&!ImGui::IsAnyItemActive()) {
        std::snprintf(s.csms,sizeof(s.csms),"%s",str(audio,"notify_csms").c_str());
        std::snprintf(s.user_codes,sizeof(s.user_codes),"%s",str(audio,"notify_user_codes").c_str());
        s.applied=audio;
    }
    const ImGuiViewport* view=ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(660*dpi,view->WorkSize.x-20),std::min(720*dpi,view->WorkSize.y-20)},ImGuiCond_Appearing);
    ImGui::SetNextWindowPos({view->WorkPos.x+view->WorkSize.x*.5f,view->WorkPos.y+view->WorkSize.y*.5f},ImGuiCond_Appearing,{.5f,.5f});
    ImGui::PushFont(legacy_font(6),12.f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg,color(0x0b0a0d));ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_TitleBg,color(0x110f14));ImGui::PushStyleColor(ImGuiCol_TitleBgActive,color(0x23180d));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize,1.f);
    // Fusion rows are tighter than ImGui's defaults; tabs use the settings panel's amber QTabWidget colours.
    ImGui::PushStyleVar(ImGuiStyleVar_FramePadding,{6*dpi,2*dpi});ImGui::PushStyleVar(ImGuiStyleVar_ItemSpacing,{8*dpi,4*dpi});
    const ImGuiCol tab_slots[]={ImGuiCol_Tab,ImGuiCol_TabHovered,ImGuiCol_TabSelected,ImGuiCol_TabSelectedOverline,ImGuiCol_TabDimmed,ImGuiCol_TabDimmedSelected,
                                ImGuiCol_Button,ImGuiCol_ButtonHovered,ImGuiCol_ButtonActive,ImGuiCol_Header,ImGuiCol_HeaderHovered,ImGuiCol_HeaderActive};
    const unsigned tab_colors[]={0x110f14,0x2b2116,0x23180d,IDLE,0x110f14,0x23180d,ui::BUTTON,ui::BUTTON_HOVER,ui::BUTTON_ACTIVE,0x3a2614,0x2b2116,0x4a3018};
    for(int i=0;i<12;++i)ImGui::PushStyleColor(tab_slots[i],color(tab_colors[i]));
    if(ImGui::Begin("音声・録音設定###audio_settings",&s.open,ImGuiWindowFlags_NoCollapse|ImGuiWindowFlags_NoSavedSettings)) {
        auto tab_flags=[&s](int index){if(s.select_tab!=index)return ImGuiTabItemFlags_None;s.select_tab=-1;return ImGuiTabItemFlags_SetSelected;};
        const float footer=ImGui::GetFrameHeightWithSpacing()+ImGui::GetTextLineHeightWithSpacing()*3;
        if(ImGui::BeginChild("tabs",{0,-footer})) {
            if(ImGui::BeginTabBar("audio_tabs")) {
                const bool playback=ImGui::BeginTabItem("再生",nullptr,tab_flags(0));
                s.playback_visible=playback;
                if(playback){ImGui::BeginChild("playback_page");playback_tab(client,status,schema,audio,dpi,s);ImGui::EndChild();ImGui::EndTabItem();}
                if(ImGui::BeginTabItem("音質・補間",nullptr,tab_flags(1))){ImGui::BeginChild("quality_page");quality_tab(client,schema,audio,dpi);ImGui::EndChild();ImGui::EndTabItem();}
                if(ImGui::BeginTabItem("RALCWI",nullptr,tab_flags(2))){ImGui::BeginChild("ralcwi_page");ralcwi_tab(client,schema,audio,dpi);ImGui::EndChild();ImGui::EndTabItem();}
                if(ImGui::BeginTabItem("録音",nullptr,tab_flags(3))){ImGui::BeginChild("recording_page");recording_tab(client,status,schema,audio,dpi);ImGui::EndChild();ImGui::EndTabItem();}
                if(ImGui::BeginTabItem("チャンネル",nullptr,tab_flags(4))){channels_tab(client,status,schema,audio,dpi,s);ImGui::EndTabItem();}
                if(ImGui::BeginTabItem("通知",nullptr,tab_flags(5))){ImGui::BeginChild("notify_page");notify_tab(client,schema,audio,dpi,s);ImGui::EndChild();ImGui::EndTabItem();}
                const bool radio=ImGui::BeginTabItem("無線機入力",nullptr,tab_flags(6));
                s.radio_input_visible=radio;
                if(radio){ImGui::BeginChild("radio_page");radio_tab(client,status,dpi,s);ImGui::EndChild();ImGui::EndTabItem();}
                ImGui::EndTabBar();
            }
        }
        ImGui::EndChild();
        muted("設定は変更時に保存します。録音条件・RALCWIの設定は新しい通話から、それ以外は受信中にも反映します。");
        ImGui::SetCursorPosX(std::max(ImGui::GetCursorPosX(),ImGui::GetContentRegionMax().x-ImGui::CalcTextSize("閉じる").x-ImGui::GetStyle().FramePadding.x*2));
        if(ui::button("閉じる"))s.open=false;
        ImGui::SetItemTooltip("この画面を閉じます。設定は変更した時点で保存済みです。");
    }
    ImGui::End();
    s.radio_input_visible=s.radio_input_visible&&s.open;s.playback_visible=s.playback_visible&&s.open;
    ImGui::PopStyleColor(12);ImGui::PopStyleVar(3);ImGui::PopStyleColor(4);ImGui::PopFont();
}
}  // namespace t98
