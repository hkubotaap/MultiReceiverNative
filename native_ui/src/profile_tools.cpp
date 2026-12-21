/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "profile_tools.hpp"
#include "imgui.h"
#include "renderer.hpp"
#include "console.hpp"
#include <algorithm>
#include <cstdio>
#include <windows.h>
#include <shobjidl.h>

namespace t98 {
namespace {
constexpr unsigned TEXT=0xead9bf, MUTED=0x9c8668, WARN=0xe0b030, ERR=0xff5c77;
ImVec4 color(unsigned v){return ImGui::ColorConvertU32ToFloat4(IM_COL32((v>>16)&255,(v>>8)&255,v&255,255));}
std::string str(const nlohmann::json& j,const char* key){return j.contains(key)&&j[key].is_string()?j[key].get<std::string>():std::string();}
const nlohmann::json& tools_of(const nlohmann::json& status){static const nlohmann::json empty=nlohmann::json::object();
    return status.contains("profile_tools")&&status["profile_tools"].is_object()?status["profile_tools"]:empty;}
std::string stem(const std::string& path){const size_t slash=path.find_last_of("/\\");std::string name=slash==std::string::npos?path:path.substr(slash+1);
    const size_t dot=name.rfind('.');return dot==std::string::npos?name:name.substr(0,dot);}
std::string current_name(const nlohmann::json& status) {
    const std::string profile=str(status,"profile");
    if(status.contains("profiles"))for(const auto& p:status["profiles"])if(p.value("path","")==profile)return p.value("name","");
    return stem(profile);
}
bool name_taken(const nlohmann::json& status,const std::string& name) {
    if(status.contains("profiles"))for(const auto& p:status["profiles"])if(p.value("name","")==name)return true;
    return false;
}
// QFileDialog::getOpenFileName for a profile (.toml).
bool open_toml(std::string& out) {
    IFileOpenDialog* dialog=nullptr;bool ok=false;
    if(FAILED(CoCreateInstance(CLSID_FileOpenDialog,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&dialog))))return false;
    const COMDLG_FILTERSPEC types[]={{L"TOML config (*.toml)",L"*.toml"},{L"All files (*.*)",L"*.*"}};
    dialog->SetFileTypes(2,types);dialog->SetTitle(L"プロファイルを開く");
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
bool name_dialog(const char* title,const char* button,ProfileToolsState& s,const nlohmann::json& status,bool allow_overwrite) {
    bool done=false;
    if(ImGui::BeginPopupModal(title,nullptr,ImGuiWindowFlags_AlwaysAutoResize)) {
        ImGui::TextUnformatted("プロファイル名:");ImGui::SetNextItemWidth(320);
        if(ImGui::IsWindowAppearing())ImGui::SetKeyboardFocusHere();
        const bool enter=ImGui::InputText("##name",s.name,sizeof(s.name),ImGuiInputTextFlags_EnterReturnsTrue);
        const bool taken=name_taken(status,s.name);
        if(taken){
            if(allow_overwrite){ImGui::PushStyleColor(ImGuiCol_Text,color(WARN));ImGui::Checkbox("同じ名前のプロファイルを上書きする",&s.overwrite);ImGui::PopStyleColor();}
            else ImGui::TextColored(color(ERR),"「%s」という名前のプロファイルは既にあります。",s.name);
        }
        ImGui::BeginDisabled(!s.name[0]||(taken&&!(allow_overwrite&&s.overwrite)));
        if(ui::button(button)||(enter&&s.name[0]&&!(taken&&!(allow_overwrite&&s.overwrite)))){done=true;ImGui::CloseCurrentPopup();}
        ImGui::EndDisabled();ImGui::SameLine();
        if(ui::button("キャンセル")||ImGui::IsKeyPressed(ImGuiKey_Escape))ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }
    return done;
}
void open_dialog(ProfileToolsState& s,const char* name,const std::string& initial) {
    s.dialog=name;std::snprintf(s.name,sizeof(s.name),"%s",initial.c_str());s.overwrite=false;ImGui::OpenPopup(name);
}
}  // namespace

float profile_buttons_width() {
    float rest=0;
    for(const char* b:{"機器から作成…","ファイルを開く…","SDR を検出","管理"})rest+=ImGui::CalcTextSize(b).x+ImGui::GetStyle().FramePadding.x*2+ImGui::GetStyle().ItemSpacing.x;
    return rest;
}

void draw_profile_buttons(ControllerClient& client,const nlohmann::json& status,float dpi,ProfileToolsState& s) {
    (void)dpi;
    const auto& tools=tools_of(status);const bool stopped=status.value("state","")=="stopped",has_profile=!str(status,"profile").empty();
    const auto& presets=tools.contains("presets")?tools["presets"]:nlohmann::json::array();
    ImGui::SameLine();ImGui::BeginDisabled(!stopped||presets.empty());
    if(ui::button("機器から作成…")){s.template_index=0;open_dialog(s,"機器から作成",presets.empty()?"":stem(str(presets[0],"path")));}
    ImGui::EndDisabled();ImGui::SetItemTooltip("SDRの種類別のひな形から、この受信機用のプロファイルを作ります。");
    ImGui::SameLine();ImGui::BeginDisabled(!stopped);
    if(ui::button("ファイルを開く…")){std::string path;if(open_toml(path))client.command({{"action","profile_open"},{"path",path}});}
    ImGui::EndDisabled();ImGui::SetItemTooltip("別の場所にあるプロファイル（.toml）を開いて使います。");
    ImGui::SameLine();
    if(ui::button("SDR を検出")){client.command({{"action","sdr_detect"},{"purpose","list"}});s.dialog="detect";ImGui::OpenPopup("SDR を検出");}
    ImGui::SetItemTooltip("接続されているSDRを一覧表示します。\n他のプログラムがSDRを使っていて開けないときも、ここで分かります。");
    ImGui::SameLine();ImGui::BeginDisabled(!stopped||!has_profile);
    if(ui::button("管理"))ImGui::OpenPopup("profile_manage");
    ImGui::EndDisabled();ImGui::SetItemTooltip("選択中のプロファイルの名前変更・複製・削除をします。");
    const bool managed=tools.value("managed",false);
    std::string pending;
    if(ImGui::BeginPopup("profile_manage")) {
        if(ImGui::MenuItem("名前を変更…",nullptr,false,managed))pending="名前を変更";
        ImGui::SetItemTooltip("プロファイルフォルダ内のプロファイルだけ変更できます。");
        if(ImGui::MenuItem("複製…"))pending="複製";
        ImGui::SetItemTooltip("設定を引き継いだ新しいプロファイルを作ります（別の場所のファイルはプロファイルフォルダにコピー）。");
        if(ImGui::MenuItem("削除…",nullptr,false,managed))pending="削除";
        ImGui::SetItemTooltip("プロファイルフォルダ内の .deleted へ移します。必要ならそこから戻せます。");
        ImGui::EndPopup();
    }
    const std::string name=current_name(status);
    if(pending=="名前を変更")open_dialog(s,"名前を変更",name);
    else if(pending=="複製")open_dialog(s,"複製",name+"-コピー");
    else if(pending=="削除")open_dialog(s,"削除","");
    // 機器から作成: the device template, then the name.
    if(ImGui::BeginPopupModal("機器から作成",nullptr,ImGuiWindowFlags_AlwaysAutoResize)) {
        ImGui::TextUnformatted("機器のひな形:");ImGui::SetNextItemWidth(320);
        if(!presets.empty()&&ImGui::BeginCombo("##template",str(presets[std::min<size_t>(s.template_index,presets.size()-1)],"name").c_str())) {
            for(int i=0;i<static_cast<int>(presets.size());++i) {
                if(ImGui::Selectable(str(presets[i],"name").c_str(),i==s.template_index)){s.template_index=i;std::snprintf(s.name,sizeof(s.name),"%s",stem(str(presets[i],"path")).c_str());}
                if(!str(presets[i],"description").empty())ImGui::SetItemTooltip("%s",str(presets[i],"description").c_str());
            }
            ImGui::EndCombo();
        }
        ImGui::TextUnformatted("プロファイル名:");ImGui::SetNextItemWidth(320);ImGui::InputText("##new_name",s.name,sizeof(s.name));
        const bool taken=name_taken(status,s.name);
        if(taken){ImGui::PushStyleColor(ImGuiCol_Text,color(WARN));ImGui::Checkbox("同じ名前のプロファイルを上書きする",&s.overwrite);ImGui::PopStyleColor();}
        ImGui::BeginDisabled(!s.name[0]||presets.empty()||(taken&&!s.overwrite));
        if(ui::button("作成")) {
            client.command({{"action","profile_create"},{"template",str(presets[std::min<size_t>(s.template_index,presets.size()-1)],"path")},
                            {"name",std::string(s.name)},{"overwrite",taken&&s.overwrite}});
            ImGui::CloseCurrentPopup();
        }
        ImGui::EndDisabled();ImGui::SameLine();
        if(ui::button("キャンセル")||ImGui::IsKeyPressed(ImGuiKey_Escape))ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }
    if(name_dialog("名前を変更","変更",s,status,false))client.command({{"action","profile_rename"},{"name",std::string(s.name)}});
    if(name_dialog("複製","複製",s,status,false))client.command({{"action","profile_duplicate"},{"name",std::string(s.name)}});
    if(ImGui::BeginPopupModal("削除",nullptr,ImGuiWindowFlags_AlwaysAutoResize)) {
        ImGui::Text("プロファイル「%s」を削除しますか？",name.c_str());
        ImGui::TextUnformatted("プロファイルフォルダ内の .deleted へ移すので、後から戻せます。");
        if(ui::button("はい(Y)")){client.command({{"action","profile_delete"}});ImGui::CloseCurrentPopup();}
        ImGui::SameLine();ImGui::SetItemDefaultFocus();
        if(ui::button("いいえ(N)")||ImGui::IsKeyPressed(ImGuiKey_Escape))ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }
    // SDR を検出: the controller detects on a worker; the result arrives in the status.
    if(ImGui::BeginPopupModal("SDR を検出",nullptr,ImGuiWindowFlags_AlwaysAutoResize)) {
        const auto& detect=tools.contains("detect")?tools["detect"]:nlohmann::json::object();
        if(detect.value("running",true)||str(detect,"purpose")!="list")ImGui::TextUnformatted("接続されているSDRを調べています…（数十秒かかることがあります）");
        else {
            if(!str(detect,"error").empty())ImGui::TextColored(color(ERR),"%s",str(detect,"error").c_str());
            for(const auto& d:detect["devices"]) {
                std::string line="・driver="+str(d,"driver");
                if(!str(d,"label").empty())line+="  label="+str(d,"label");
                if(!str(d,"serial").empty())line+="  serial="+str(d,"serial");
                ImGui::TextUnformatted(line.c_str());
            }
            if(!str(detect,"note").empty())ImGui::TextColored(color(str(detect,"note").rfind("⚠",0)==0?WARN:TEXT),"%s",str(detect,"note").c_str());
        }
        if(ui::button("閉じる")||ImGui::IsKeyPressed(ImGuiKey_Escape))ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }
}

void draw_device_row(ControllerClient& client,const nlohmann::json& status,float dpi,ProfileToolsState& s) {
    const auto& tools=tools_of(status);const bool stopped=status.value("state","")=="stopped",has_profile=!str(status,"profile").empty();
    ImGui::AlignTextToFramePadding();ImGui::TextColored(color(TEXT),"使用する機器");ImGui::SameLine();
    ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(str(tools,"device").c_str());
    ImGui::SetItemTooltip("このプロファイルで開くSDRです。周波数補正はこの機器ごとの値です。");
    const float buttons=ImGui::CalcTextSize("機器を割り当て…").x+ImGui::CalcTextSize("割り当て解除").x+ImGui::GetStyle().FramePadding.x*4+ImGui::GetStyle().ItemSpacing.x;
    ImGui::SameLine(std::max(ImGui::GetCursorPosX(),ImGui::GetContentRegionMax().x-buttons-28*dpi));   // inside the panel's 14 px margin
    ImGui::BeginDisabled(!stopped||!has_profile);
    if(ui::button("機器を割り当て…")){client.command({{"action","sdr_detect"},{"purpose","assign"}});ImGui::OpenPopup("機器を割り当て");}
    ImGui::SetItemTooltip("接続中のSDRから1台を選び、シリアル番号でこのプロファイルに結び付けます。\n同じ種類のSDRを複数つないでいても、その1台だけを使います。");
    ImGui::SameLine();
    ImGui::BeginDisabled(tools.value("serial",nlohmann::json()).is_null());
    if(ui::button("割り当て解除"))client.command({{"action","profile_assign"},{"serial",nullptr}});
    ImGui::EndDisabled();
    ImGui::SetItemTooltip("機器の指定をやめ、つながっている同じ種類の最初の1台を使います。");
    ImGui::EndDisabled();
    if(ImGui::BeginPopupModal("機器を割り当て",nullptr,ImGuiWindowFlags_AlwaysAutoResize)) {
        const auto& detect=tools.contains("detect")?tools["detect"]:nlohmann::json::object();
        if(detect.value("running",true)||str(detect,"purpose")!="assign")ImGui::TextUnformatted("接続されているSDRを調べています…（数十秒かかることがあります）");
        else if(detect["devices"].empty())ImGui::TextColored(color(ERR),"%s",str(detect,"error").c_str());
        else {
            ImGui::TextUnformatted("このプロファイルで使う機器:");
            for(const auto& d:detect["devices"]) {
                const std::string label=(str(d,"label").empty()?str(d,"driver"):str(d,"label"))+"  シリアル "+str(d,"serial");
                if(ImGui::Selectable(label.c_str())){client.command({{"action","profile_assign"},{"serial",str(d,"serial")}});ImGui::CloseCurrentPopup();}
            }
        }
        if(ui::button("キャンセル")||ImGui::IsKeyPressed(ImGuiKey_Escape))ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }
    (void)dpi;(void)s;
}

void draw_detail_tab(ControllerClient& client,const nlohmann::json& status,float dpi,ProfileToolsState& s) {
    const auto& tools=tools_of(status);
    const auto& preview=tools.contains("preview")?tools["preview"]:nlohmann::json::object();
    std::string summary=str(preview,"summary");
    ImGui::PushFont(legacy_font(2),12.f);   // monospace, so the "Name : value" columns line up
    ImGui::InputTextMultiline("##preview",summary.data(),summary.size()+1,{-14*dpi,150*dpi},ImGuiInputTextFlags_ReadOnly);
    ImGui::PopFont();
    ImGui::SetItemTooltip("選択中のプロファイルから、実際に使われる設定の一覧です。");
    const std::string note=str(preview,"note"),level=str(preview,"level");
    if(!note.empty()){ImGui::PushStyleColor(ImGuiCol_Text,color(level=="error"?ERR:WARN));ImGui::TextWrapped("%s",note.c_str());ImGui::PopStyleColor();}
    if(!s.args_loaded&&tools.contains("backend_args")){std::snprintf(s.backend_args,sizeof(s.backend_args),"%s",str(tools,"backend_args").c_str());s.args_loaded=true;}
    ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("追加引数");ImGui::SameLine();ImGui::SetNextItemWidth(-14*dpi);
    ImGui::InputTextWithHint("##backend_args","通常は空欄（例: --replay capture.cf32）",s.backend_args,sizeof(s.backend_args));
    if(ImGui::IsItemDeactivatedAfterEdit())client.command({{"action","backend_args"},{"value",std::string(s.backend_args)}});
    ImGui::SetItemTooltip("上級者向け。RF受信部に渡す追加オプションです（次の受信開始から）。\n例: --replay 録音.cf32 で、SDRの代わりにIQ録音を再生します。");
}
void draw_data_tab(ControllerClient& client,const nlohmann::json& status,float dpi,ProfileToolsState& s) {
    if(!status.contains("dqpsk")||!status["dqpsk"].is_object())return;
    const auto& d=status["dqpsk"];const bool stopped=status.value("state","")=="stopped";
    if(!s.dqpsk_loaded){std::snprintf(s.dqpsk_frequencies,sizeof(s.dqpsk_frequencies),"%s",str(d,"frequencies").c_str());
        std::snprintf(s.dqpsk_directory,sizeof(s.dqpsk_directory),"%s",str(d,"directory").c_str());s.dqpsk_loaded=true;}
    auto flag=[&](const char* key,const char* label,const char* tip,bool enabled) {
        bool on=d.value(key,false);ImGui::BeginDisabled(!enabled);
        if(fusion_checkbox(label,&on,tip))client.command({{"action","dqpsk_settings"},{key,on}});
        ImGui::EndDisabled();
    };
    flag("enabled","π/4-DQPSK・RTCM3 の受信・解析を有効にする","受信を停止しているときに切り替えられます。",stopped);
    const bool on=d.value("enabled",false);
    ImGui::BeginDisabled(!on);
    if(ImGui::BeginTable("dqpsk_form",2,ImGuiTableFlags_SizingFixedFit)) {
        ImGui::TableSetupColumn("label");ImGui::TableSetupColumn("field",ImGuiTableColumnFlags_WidthStretch);
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("対象周波数（MHz）");
        ImGui::TableNextColumn();ImGui::SetNextItemWidth(-14*dpi);
        ImGui::InputTextWithHint("##dqpsk_freq","例: 351.200, 351.20625（全ch監視のみなら空欄）",s.dqpsk_frequencies,sizeof(s.dqpsk_frequencies));
        if(ImGui::IsItemDeactivatedAfterEdit())client.command({{"action","dqpsk_settings"},{"frequencies",std::string(s.dqpsk_frequencies)}});
        ImGui::SetItemTooltip("常に解析する周波数をMHzで0～8件指定します（空欄は全ch監視がオンのときだけ）。現在のSDRの受信帯域内に設定してください。");
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::TableNextColumn();
        flag("scan","全chを監視する（π/4-DQPSKを自動検出）","スペクトルから、STD-T98の同期がないのに電力のあるchを見つけ、確認用の3系統を順に向けて\n"
            "PICHかCRC合格を確認できたものだけを表示・集計します（約0.4コア）。\n検出から同調まで約0.2秒かかるため、送信の最初のバーストは取り逃すことがあります。\n"
            "確認できなかった訪問は保存しません。",on);
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("保存先");
        ImGui::TableNextColumn();ImGui::SetNextItemWidth(-14*dpi);
        ImGui::InputText("##dqpsk_dir",s.dqpsk_directory,sizeof(s.dqpsk_directory));
        if(ImGui::IsItemDeactivatedAfterEdit())client.command({{"action","dqpsk_settings"},{"directory",std::string(s.dqpsk_directory)}});
        ImGui::EndTable();
    }
    flag("save_data","RTCM3・解析結果を保存する",nullptr,on);
    flag("save_iq","再解析用のチャネルIQも保存する（約18.4 MB/分/周波数）",nullptr,on&&d.value("save_data",true));
    ImGui::EndDisabled();
    ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));
    ImGui::TextWrapped("設定は次回の受信開始から反映します。周波数は固定しません。\n資料で実測された4800 symbol/s・PN9本文形式を使用します。異なるデータ形式は別途対応が必要です。");
    ImGui::PopStyleColor();
}

// The 受信方式 tab: the modulation and voice codec (ボコーダ) the profile receives each band with.
void draw_reception_tab(ControllerClient& client,const nlohmann::json& status,float dpi,ProfileToolsState& s) {
    (void)s;
    const auto& tools=tools_of(status);
    if(!tools.contains("reception")||!tools["reception"].is_object())return;
    const auto& r=tools["reception"];
    const bool editable=r.value("editable",false);
    if(!str(r,"error").empty())ImGui::TextColored(color(ERR),"%s",str(r,"error").c_str());
    auto choice=[&](const std::string& id,const nlohmann::json& options,const std::string& current,const std::string& band,const char* field) {
        std::string label=current;
        for(const auto& o:options)if(o[0].get<std::string>()==current)label=o[1].get<std::string>();
        ImGui::SetNextItemWidth(190*dpi);ImGui::BeginDisabled(!editable);
        if(ImGui::BeginCombo(id.c_str(),label.c_str())) {
            for(const auto& o:options) {
                const std::string key=o[0].get<std::string>();
                if(ImGui::Selectable(o[1].get<std::string>().c_str(),key==current)&&key!=current)
                    client.command({{"action","reception_plan"},{"band",band},{"field",field},{"value",key}});
            }
            ImGui::EndCombo();
        }
        ImGui::EndDisabled();
    };
    const auto& codecs=r["codecs"];const auto& modulations=r["modulations"];
    if(!editable)ImGui::TextColored(color(MUTED),"プロファイルを選ぶと設定できます。");
    ImGui::TextColored(color(TEXT),"プロファイルの既定");ImGui::SameLine();
    choice("##d_mod",modulations,r["default"].value("modulation","auto"),"","modulation");
    ImGui::SetItemTooltip("変調方式: 4値FSK（STD-T98/T99/T102）かπ/4シフトQPSK（STD-T61）。帯域ごとの指定が優先されます。");
    ImGui::SameLine();choice("##d_codec",codecs,r["default"].value("codec","auto"),"","codec");
    ImGui::SetItemTooltip("音声コーデック（ボコーダ）。「自動」は帯域の定義に従います（STD-T99はTOKUDER、STD-T98はAMBE+2／RALCWI）。");
    if(ImGui::BeginTable("reception_bands",4,ImGuiTableFlags_ScrollY|ImGuiTableFlags_RowBg|ImGuiTableFlags_SizingFixedFit,{-14*dpi,230*dpi})) {
        ImGui::TableSetupScrollFreeze(0,1);
        ImGui::TableSetupColumn("帯域");ImGui::TableSetupColumn("変調方式");ImGui::TableSetupColumn("コーデック");
        ImGui::TableSetupColumn("実際の受信方式",ImGuiTableColumnFlags_WidthStretch);ImGui::TableHeadersRow();
        for(const auto& b:r["bands"]) {
            const std::string key=str(b,"key");
            ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();
            ImGui::TextColored(color(b.value("current",false)?WARN:TEXT),"%s%s",b.value("current",false)?"▶ ":"",str(b,"name").c_str());
            ImGui::TableNextColumn();choice("##m"+key,modulations,b["own"].value("modulation","auto"),key,"modulation");
            ImGui::TableNextColumn();choice("##c"+key,codecs,b["own"].value("codec","auto"),key,"codec");
            ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();
            ImGui::TextColored(color(MUTED),"%s ／ %s",str(b,"modulation_label").c_str(),str(b,"codec_label").c_str());
            ImGui::SetItemTooltip("変調: %s\nコーデック: %s%s%s",str(b,"modulation_source").c_str(),str(b,"codec_source").c_str(),
                str(b,"note").empty()?"":"\n",str(b,"note").c_str());
        }
        ImGui::EndTable();
    }
    ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));
    ImGui::TextWrapped("コーデックは受信中でも反映します。変調方式の変更は次の受信開始からです。\nπ/4シフトQPSKの復調は未実装のため、指定は保存されますが4値FSKとして受信します。");
    ImGui::PopStyleColor();
}
}  // namespace t98
