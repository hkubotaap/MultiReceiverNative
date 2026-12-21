/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "usage_window.hpp"
#include "console.hpp"
#include "renderer.hpp"
#include <algorithm>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <deque>
#include <vector>
#include <windows.h>
#include <shellapi.h>
#include <shlobj.h>
#include <shobjidl.h>

namespace t98 {
namespace {
constexpr unsigned AMBER=0xff9a1f, GREEN=0x39ff88, YELLOW=0xffe14d, RED=0xff3355, CYAN=0x3fd8ff, CARD_TEXT=0xf0b46e,
                   MUTED=0xb98a52, LINE=0x3a2c1c, ALERT_TEXT=0xffb3c0;
ImU32 rgb(unsigned v,unsigned alpha=255){return IM_COL32((v>>16)&255,(v>>8)&255,v&255,alpha);}
ImVec4 color(unsigned v){return ImGui::ColorConvertU32ToFloat4(rgb(v));}
std::string str(const nlohmann::json& j,const char* key){return j.contains(key)&&j[key].is_string()?j[key].get<std::string>():std::string();}
// usage_monitor_window.VERDICT_COLORS
unsigned verdict_color(const std::string& v) {
    return v=="OK"?GREEN:v=="VIOLATION"?RED:v=="UNREGISTERED"?0xff5ad1:v=="UNVERIFIED"?YELLOW:v=="PENDING"?AMBER:0xa39482;
}
struct Chip{const char* key;const char* caption;unsigned tint;const char* filter;};
const Chip CHIPS[]={{"live","ON AIR",CYAN,"all"},{"OK","適合",GREEN,"OK"},{"VIOLATION","違反",RED,"VIOLATION"},
                    {"UNREGISTERED","未登録",0xff5ad1,"UNREGISTERED"},{"UNVERIFIED","未確定",YELLOW,"UNVERIFIED"},{"NO_CSM","CSM不明",0xa39482,"NO_CSM"}};
const char* COLUMNS[]={"開始","ch","CSM","別名","UC","秘話","秘話番号","判定","理由","秒"};
const char* FIELDS[]={"start","ch","csm","alias","uc","secret","key","verdict_label","reasons","seconds"};

void open_path(const std::string& path) {
    std::wstring wide(MultiByteToWideChar(CP_UTF8,0,path.data(),static_cast<int>(path.size()),nullptr,0),L'\0');
    MultiByteToWideChar(CP_UTF8,0,path.data(),static_cast<int>(path.size()),wide.data(),static_cast<int>(wide.size()));
    SHCreateDirectoryExW(nullptr,wide.c_str(),nullptr);ShellExecuteW(nullptr,L"open",wide.c_str(),nullptr,nullptr,SW_SHOWNORMAL);
}

// The header counts (StatChip): a click shows only that verdict's calls in the log (Qt opened a separate list).
bool chip(const Chip& c,int value,bool active,float dpi) {
    const ImVec2 p=ImGui::GetCursorScreenPos(),size{96*dpi,48*dpi};
    ImGui::PushID(c.key);const bool pressed=ImGui::InvisibleButton("chip",size);ImGui::PopID();
    auto* d=ImGui::GetWindowDrawList();const bool hover=ImGui::IsItemHovered();
    d->AddRectFilled(p,{p.x+size.x,p.y+size.y},rgb(c.tint,active?46:hover?28:14),3*dpi);
    d->AddRect(p,{p.x+size.x,p.y+size.y},rgb(c.tint,active?255:120),3*dpi,0,(active?2.f:1.f)*dpi);
    d->AddText(legacy_font(6),11*dpi,{p.x+8*dpi,p.y+4*dpi},rgb(c.tint),c.caption);
    char text[16];std::snprintf(text,sizeof(text),"%d",value);
    d->AddText(legacy_font(4),24*dpi,{p.x+8*dpi,p.y+18*dpi},rgb(c.tint),text);
    return pressed;
}

void send_selection(ControllerClient& client,UsageWindowState& s) {
    client.command({{"action","usage_select"},{"ids",s.selection}});s.permit_row=-1;
}
// Click: one call; Ctrl+click toggles; Shift+click selects the range from the anchor within the same list.
void select_call(ControllerClient& client,const nlohmann::json& rows,long long rid,UsageWindowState& s) {
    const auto& io=ImGui::GetIO();
    if(io.KeyCtrl) {
        auto found=std::find(s.selection.begin(),s.selection.end(),rid);
        if(found!=s.selection.end())s.selection.erase(found);else s.selection.push_back(rid);
        s.anchor=rid;
    } else if(io.KeyShift&&s.anchor) {
        std::vector<long long> ids;for(const auto& row:rows)ids.push_back(row.value("id",0LL));
        auto a=std::find(ids.begin(),ids.end(),s.anchor),b=std::find(ids.begin(),ids.end(),rid);
        if(a==ids.end()||b==ids.end())s.selection={rid};
        else{if(a>b)std::swap(a,b);s.selection.assign(a,b+1);}
    } else {s.selection={rid};s.anchor=rid;}
    s.selected=rid;send_selection(client,s);
}
void call_table(ControllerClient& client,const char* id,const nlohmann::json& rows,float height,UsageWindowState& s) {
    const ImGuiTableFlags flags=ImGuiTableFlags_ScrollY|ImGuiTableFlags_RowBg|ImGuiTableFlags_BordersOuter|ImGuiTableFlags_BordersInnerV|
                                ImGuiTableFlags_Resizable|ImGuiTableFlags_SizingFixedFit;
    if(!ImGui::BeginTable(id,10,flags,{0,height}))return;
    ImGui::TableSetupScrollFreeze(0,1);
    // Starting widths that fit "15:14:58", "3R CH15", a 9-digit CSM and 未確定; 理由 takes the rest.
    const float widths[]={64,64,82,80,40,46,84,56,0,36};const float dpi=ImGui::GetStyle().FontScaleDpi;
    for(int c=0;c<10;++c)ImGui::TableSetupColumn(COLUMNS[c],c==8?ImGuiTableColumnFlags_WidthStretch:ImGuiTableColumnFlags_WidthFixed,widths[c]*dpi);
    ImGui::TableHeadersRow();
    // Only the visible rows are drawn: the history holds up to 500 calls.
    ImGuiListClipper clipper;clipper.Begin(rows.is_array()?static_cast<int>(rows.size()):0);
    while(clipper.Step())for(int k=clipper.DisplayStart;k<clipper.DisplayEnd;++k) {
        const auto& row=rows[k];
        const long long rid=row.value("id",0LL);const std::string verdict=str(row,"verdict");const bool alert=row.value("alert",false);
        ImGui::TableNextRow();ImGui::PushID(static_cast<int>(rid%2147483647));
        for(int c=0;c<10;++c) {
            ImGui::TableSetColumnIndex(c);const std::string value=str(row,FIELDS[c]);
            if(c==0) {
                const bool on=std::find(s.selection.begin(),s.selection.end(),rid)!=s.selection.end();
                if(ImGui::Selectable("##row",on,ImGuiSelectableFlags_SpanAllColumns|ImGuiSelectableFlags_AllowDoubleClick)) {
                    select_call(client,rows,rid,s);
                    if(ImGui::IsMouseDoubleClicked(0))client.command({{"action","usage_play"},{"id",rid}});
                }
                ImGui::SetItemTooltip("ダブルクリックで、その交信の録音を記録確認ツールで再生します。\n"
                                      "Ctrl・Shift＋クリックで複数選択（下の「まとめて許可に追加」に使います）。");
                ImGui::SameLine(0,0);
            }
            if(c==7)ImGui::TextColored(color(verdict_color(verdict)),"%s",value.c_str());
            else ImGui::TextColored(color(alert?ALERT_TEXT:CARD_TEXT),"%s",value.c_str());
        }
        ImGui::PopID();
    }
    ImGui::EndTable();
}

// --- レポート出力 (UsageReportDialog) -----------------------------------------------------------
std::wstring wide_text(const std::string& s) {
    std::wstring w(MultiByteToWideChar(CP_UTF8,0,s.data(),static_cast<int>(s.size()),nullptr,0),L'\0');
    MultiByteToWideChar(CP_UTF8,0,s.data(),static_cast<int>(s.size()),w.data(),static_cast<int>(w.size()));return w;
}
// QFileDialog::getSaveFileName: the shell save dialog in ``folder`` with ``name``.
bool save_file(const std::string& folder,const std::string& name,bool html,std::string& out) {
    IFileSaveDialog* dialog=nullptr;bool ok=false;
    if(FAILED(CoCreateInstance(CLSID_FileSaveDialog,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&dialog))))return false;
    const COMDLG_FILTERSPEC types[]={{html?L"HTML":L"CSV",html?L"*.html":L"*.csv"}};
    dialog->SetFileTypes(1,types);dialog->SetDefaultExtension(html?L"html":L"csv");dialog->SetTitle(L"レポートの保存先");
    dialog->SetFileName(wide_text(name).c_str());
    IShellItem* item=nullptr;
    if(SUCCEEDED(SHCreateItemFromParsingName(wide_text(folder).c_str(),nullptr,IID_PPV_ARGS(&item)))){dialog->SetFolder(item);item->Release();}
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

void report_dialog(ControllerClient& client,const nlohmann::json& usage,float dpi,UsageWindowState& s) {
    if(!ImGui::BeginPopupModal("利用監視のレポート",nullptr,ImGuiWindowFlags_AlwaysAutoResize)){s.report_open=false;return;}
    s.report_open=true;
    const nlohmann::json empty=nlohmann::json::object();
    const auto& report=usage.contains("report")?usage["report"]:empty;
    // The controller fills the dates for a preset; typing a date switches to 期間を指定 (as the Qt dialog).
    if(s.report_preset!="期間を指定"&&!report.empty()&&!ImGui::IsAnyItemActive()) {
        std::snprintf(s.report_first,sizeof(s.report_first),"%s",str(report,"first").c_str());
        std::snprintf(s.report_last,sizeof(s.report_last),"%s",str(report,"last").c_str());
    }
    const char* presets[]={"今日","昨日","直近7日","今月","先月","期間を指定"};
    int p=2;for(int i=0;i<6;++i)if(s.report_preset==presets[i])p=i;
    ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("期間");ImGui::SameLine(80*dpi);ImGui::SetNextItemWidth(160*dpi);
    if(ImGui::Combo("##preset",&p,presets,6))s.report_preset=presets[p];
    ImGui::SetCursorPosX(80*dpi+ImGui::GetStyle().WindowPadding.x);ImGui::SetNextItemWidth(110*dpi);
    if(ImGui::InputTextWithHint("##first","YYYY-MM-DD",s.report_first,sizeof(s.report_first)))s.report_preset="期間を指定";
    ImGui::SameLine();ImGui::TextUnformatted("～");ImGui::SameLine();ImGui::SetNextItemWidth(110*dpi);
    if(ImGui::InputTextWithHint("##last","YYYY-MM-DD",s.report_last,sizeof(s.report_last)))s.report_preset="期間を指定";
    ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("形式");ImGui::SameLine(80*dpi);
    if(ImGui::RadioButton("印刷用（HTML・ブラウザで開く）",s.report_html))s.report_html=true;
    ImGui::SetCursorPosX(80*dpi+ImGui::GetStyle().WindowPadding.x);
    if(ImGui::RadioButton("表計算用（CSV）",!s.report_html))s.report_html=false;
    ImGui::Spacing();
    ImGui::PushTextWrapPos(ImGui::GetCursorPosX()+520*dpi);
    ImGui::TextUnformatted(report.empty()?"集計しています…":str(report,"summary").c_str());
    ImGui::PushStyleColor(ImGuiCol_Text,color(0x8a6a44));
    ImGui::TextUnformatted("無線機（CSM）ごとの交信数・通話時間・判定（適合／違反／未登録／未確定）・使った ch・UC と、違反・未登録の交信の明細を書き出します。"
        "許可設定にあって交信のなかった無線機も載せます。判定は記録した時点のものです。");
    ImGui::PopStyleColor();ImGui::PopTextWrapPos();
    ImGui::Spacing();
    ImGui::BeginDisabled(report.empty());
    if(ui::button("書き出す…")) {
        std::string path;
        if(save_file(str(report,"folder"),str(report,"name")+(s.report_html?".html":".csv"),s.report_html,path))
            client.command({{"action","usage_report_export"},{"path",path},{"format",s.report_html?"html":"csv"}});
    }
    ImGui::EndDisabled();
    ImGui::SameLine();
    if(ui::button("閉じる")||ImGui::IsKeyPressed(ImGuiKey_Escape)){ImGui::CloseCurrentPopup();s.report_open=false;}
    ImGui::EndPopup();
}

// --- 交信一覧からの許可 (CallListDialog / RuleEditDialog / BulkRuleDialog) -------------------------------
int secret_index(const std::string& v){return v=="ON"?1:v=="OFF"?2:0;}
const char* SECRETS[]={"任意","ON","OFF"};
long long answers(const nlohmann::json& usage){return usage.contains("permit_status")?usage["permit_status"].value("saves",0LL):0;}

void rule_dialog(ControllerClient& client,const nlohmann::json& usage,float dpi,UsageWindowState& s) {
    if(!ImGui::BeginPopupModal("許可の追加・編集###rule_dialog",nullptr,ImGuiWindowFlags_AlwaysAutoResize))return;
    const auto& permit=usage["permit"];const auto& answer=usage["permit_status"];
    // The answer to 保存: an error stays here, anything else closes the editor.
    if(s.rule_wait>=0&&answers(usage)>s.rule_wait) {
        s.rule_wait=-1;
        if(answer.value("error",false)&&str(answer,"dialog")==s.rule_dialog)s.rule_error=str(answer,"text");
        else{s.rule_dialog.clear();ImGui::CloseCurrentPopup();ImGui::EndPopup();return;}
    }
    if(s.merge_wait>=0&&usage["rule_merge"].value("saves",0LL)>s.merge_wait) {
        s.merge_wait=-1;const auto& cells=usage["rule_merge"]["cells"];
        if(cells.is_array()&&cells.size()==6){for(int i:{1,2,3})std::snprintf(s.rule_cells[i],256,"%s",cells[i].get<std::string>().c_str());
            s.rule_secret=secret_index(cells[4].get<std::string>());}
    }
    ImGui::TextUnformatted(s.rule_title.c_str());ImGui::Spacing();
    const auto& fields=permit["fields"];
    if(ImGui::BeginTable("rule_form",2,ImGuiTableFlags_SizingFixedFit)) {
        for(int i=0;i<4&&i<static_cast<int>(fields.size());++i) {
            ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(fields[i][0].get<std::string>().c_str());
            ImGui::TableNextColumn();ImGui::SetNextItemWidth(320*dpi);ImGui::PushID(i);
            ImGui::InputTextWithHint("##cell",fields[i][1].get<std::string>().c_str(),s.rule_cells[i],256);
            ImGui::SetItemTooltip("%s",fields[i][1].get<std::string>().c_str());ImGui::PopID();
        }
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("秘話");
        ImGui::TableNextColumn();ImGui::SetNextItemWidth(120*dpi);ImGui::Combo("##secret",&s.rule_secret,SECRETS,3);
        ImGui::TableNextRow();ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("備考");
        ImGui::TableNextColumn();ImGui::SetNextItemWidth(320*dpi);ImGui::InputText("##note",s.rule_cells[5],256);
        ImGui::EndTable();
    }
    auto cells=[&]{return std::vector<std::string>{s.rule_cells[0],s.rule_cells[1],s.rule_cells[2],s.rule_cells[3],SECRETS[s.rule_secret],s.rule_cells[5]};};
    if(s.rule_dialog=="edit"&&permit.value("selected",0)>0) {
        ImGui::BeginDisabled(s.merge_wait>=0);
        if(ui::button("この交信の値を加える")){s.merge_wait=usage["rule_merge"].value("saves",0LL);client.command({{"action","usage_rule_merge"},{"cells",cells()}});}
        ImGui::EndDisabled();ImGui::SetItemTooltip("%s",str(permit,"merge_tip").c_str());
    }
    if(!s.rule_error.empty())ImGui::TextColored(color(RED),"%s",s.rule_error.c_str());
    ImGui::Spacing();ImGui::BeginDisabled(s.rule_wait>=0);
    if(ui::button("保存",{90*dpi,0})) {
        s.rule_error.clear();s.rule_wait=answers(usage);
        nlohmann::json request={{"action",s.rule_dialog=="add"?"usage_rule_add":"usage_rule_edit"},{"cells",cells()}};
        if(s.rule_dialog=="edit")request["index"]=s.rule_index;
        client.command(request);
    }
    ImGui::EndDisabled();ImGui::SameLine();
    if(ui::button("キャンセル",{90*dpi,0})||ImGui::IsKeyPressed(ImGuiKey_Escape)){s.rule_dialog.clear();s.rule_wait=s.merge_wait=-1;ImGui::CloseCurrentPopup();}
    ImGui::EndPopup();
}

void fill_bulk_row(BulkRow& row,const nlohmann::json& source,const std::string& action) {
    row.action=action;const auto& cells=source["cells"][action];
    std::snprintf(row.uc,sizeof(row.uc),"%s",cells[0].get<std::string>().c_str());
    std::snprintf(row.key,sizeof(row.key),"%s",cells[1].get<std::string>().c_str());
    std::snprintf(row.ch,sizeof(row.ch),"%s",cells[2].get<std::string>().c_str());
    row.secret=secret_index(cells[3].get<std::string>());
    std::snprintf(row.note,sizeof(row.note),"%s",cells[4].get<std::string>().c_str());
}

void bulk_dialog(ControllerClient& client,const nlohmann::json& usage,float dpi,UsageWindowState& s) {
    const auto& bulk=usage.contains("bulk")?usage["bulk"]:nlohmann::json();
    if(s.bulk_open&&!s.bulk_loaded&&bulk.is_object()) {   // the controller's proposals arrived
        s.bulk_rows.clear();for(const auto& r:bulk["rows"]){BulkRow row;fill_bulk_row(row,r,str(r,"default"));s.bulk_rows.push_back(row);}
        for(bool& f:s.bulk_fields)f=true;
        s.bulk_error.clear();s.bulk_loaded=true;ImGui::OpenPopup("まとめて許可に追加###bulk_dialog");
    }
    const ImGuiViewport* view=ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(1180*dpi*.8f,view->WorkSize.x-40),std::min(540*dpi,view->WorkSize.y-40)},ImGuiCond_Appearing);
    if(!ImGui::BeginPopupModal("まとめて許可に追加###bulk_dialog",nullptr,ImGuiWindowFlags_NoSavedSettings))return;
    auto close=[&]{s.bulk_open=s.bulk_loaded=false;s.bulk_wait=-1;ImGui::CloseCurrentPopup();};
    if(s.bulk_wait>=0&&answers(usage)>s.bulk_wait) {
        s.bulk_wait=-1;const auto& answer=usage["permit_status"];
        if(answer.value("error",false)&&str(answer,"dialog")=="bulk")s.bulk_error=str(answer,"text");
    }
    if(!bulk.is_object()||bulk["rows"].size()!=s.bulk_rows.size()){close();ImGui::EndPopup();return;}   // applied (or closed elsewhere)
    ImGui::PushTextWrapPos(0);ImGui::TextUnformatted(str(bulk,"intro").c_str());ImGui::PopTextWrapPos();
    ImGui::AlignTextToFramePadding();ImGui::TextColored(color(MUTED),"照合する項目");
    for(size_t i=0;i<bulk["fields"].size()&&i<4;++i) {
        ImGui::SameLine();const std::string name=bulk["fields"][i][0].get<std::string>();
        fusion_checkbox(name.c_str(),&s.bulk_fields[i],("オフにすると、追加・統合するすべての行で"+name+"を空欄（任意）にします。").c_str());
    }
    const auto& columns=bulk["columns"];
    const float bottom=ImGui::GetFrameHeightWithSpacing()*1.6f+(s.bulk_error.empty()?0:ImGui::GetTextLineHeightWithSpacing()*3);
    if(ImGui::BeginTable("bulk_rows",static_cast<int>(columns.size()),ImGuiTableFlags_Borders|ImGuiTableFlags_RowBg|ImGuiTableFlags_ScrollY|ImGuiTableFlags_Resizable,
                         {0,std::max(120*dpi,ImGui::GetContentRegionAvail().y-bottom)})) {
        ImGui::TableSetupScrollFreeze(0,1);
        const float widths[]={190,96,130,90,90,0,70,0,52};
        for(size_t c=0;c<columns.size();++c)ImGui::TableSetupColumn(columns[c].get<std::string>().c_str(),
            widths[c]?ImGuiTableColumnFlags_WidthFixed:ImGuiTableColumnFlags_WidthStretch,widths[c]*dpi);
        ImGui::TableHeadersRow();
        for(size_t r=0;r<s.bulk_rows.size();++r) {
            auto& row=s.bulk_rows[r];const auto& source=bulk["rows"][r];const bool skip=row.action=="skip";
            ImGui::TableNextRow();ImGui::PushID(static_cast<int>(r));
            ImGui::TableNextColumn();ImGui::SetNextItemWidth(-1);
            std::string current;for(const auto& a:source["actions"])if(a[1]==row.action)current=a[0];
            if(ImGui::BeginCombo("##action",current.c_str())) {
                for(const auto& a:source["actions"])if(ImGui::Selectable(a[0].get<std::string>().c_str(),a[1]==row.action))fill_bulk_row(row,source,a[1]);
                ImGui::EndCombo();
            }
            ImGui::TableNextColumn();ImGui::TextUnformatted(str(source,"csm").c_str());
            ImGui::TableNextColumn();ImGui::TextColored(color(source.value("has_existing",false)?YELLOW:0x6e5a44),"%s",str(source,"existing").c_str());
            ImGui::SetItemTooltip("%s",str(source,"existing_tip").c_str());
            ImGui::BeginDisabled(skip);
            auto field=[&](int f,char* buffer,size_t size){ImGui::TableNextColumn();ImGui::BeginDisabled(!s.bulk_fields[f]);ImGui::SetNextItemWidth(-1);
                ImGui::PushID(f);ImGui::InputText("##f",buffer,size);ImGui::PopID();ImGui::EndDisabled();};
            field(0,row.uc,sizeof(row.uc));field(1,row.key,sizeof(row.key));field(2,row.ch,sizeof(row.ch));
            ImGui::TableNextColumn();ImGui::BeginDisabled(!s.bulk_fields[3]);ImGui::SetNextItemWidth(-1);ImGui::Combo("##secret",&row.secret,SECRETS,3);ImGui::EndDisabled();
            ImGui::TableNextColumn();ImGui::SetNextItemWidth(-1);ImGui::InputText("##note",row.note,sizeof(row.note));
            ImGui::EndDisabled();
            ImGui::TableNextColumn();ImGui::Text("%d",source.value("calls",0));
            ImGui::PopID();
        }
        ImGui::EndTable();
    }
    if(!s.bulk_error.empty())ImGui::TextColored(color(RED),"%s",s.bulk_error.c_str());
    ImGui::BeginDisabled(s.bulk_wait>=0);
    if(ui::button("実行",{90*dpi,0})) {
        nlohmann::json rows=nlohmann::json::array();
        for(const auto& row:s.bulk_rows)rows.push_back({{"action",row.action},{"cells",{row.uc,row.key,row.ch,SECRETS[row.secret],row.note}}});
        s.bulk_error.clear();s.bulk_wait=answers(usage);
        client.command({{"action","usage_bulk_apply"},{"rows",rows},{"fields",{s.bulk_fields[0],s.bulk_fields[1],s.bulk_fields[2],s.bulk_fields[3]}}});
    }
    ImGui::EndDisabled();ImGui::SameLine();
    if(ui::button("キャンセル",{90*dpi,0})||ImGui::IsKeyPressed(ImGuiKey_Escape)){client.command({{"action","usage_bulk_close"}});close();}
    ImGui::EndPopup();
}

// PERMIT: the rules of the first selected call's CSM, and the add / edit / delete / bulk buttons.
void permit_panel(ControllerClient& client,const nlohmann::json& usage,float dpi,UsageWindowState& s) {
    if(!usage.contains("permit"))return;
    const auto& permit=usage["permit"];const auto& rows=permit["rows"];
    if(s.permit_row>=static_cast<int>(rows.size()))s.permit_row=-1;
    ImGui::TextColored(color(AMBER),"%s",str(permit,"caption").c_str());
    const auto& columns=permit["columns"];
    if(ImGui::BeginTable("permit_rules",static_cast<int>(columns.size()),ImGuiTableFlags_Borders|ImGuiTableFlags_RowBg|ImGuiTableFlags_ScrollY|ImGuiTableFlags_SizingFixedFit,
                         {0,ImGui::GetTextLineHeightWithSpacing()*4.6f})) {
        ImGui::TableSetupScrollFreeze(0,1);
        for(size_t c=0;c<columns.size();++c)ImGui::TableSetupColumn(columns[c].get<std::string>().c_str(),c+1==columns.size()?ImGuiTableColumnFlags_WidthStretch:0);
        ImGui::TableHeadersRow();
        for(size_t r=0;r<rows.size();++r) {
            const auto& row=rows[r];ImGui::TableNextRow();ImGui::PushID(static_cast<int>(r));
            const auto& cells=row["cells"];
            for(size_t c=0;c<cells.size();++c) {
                ImGui::TableSetColumnIndex(static_cast<int>(c));
                if(c==0){if(ImGui::Selectable(cells[c].get<std::string>().c_str(),s.permit_row==static_cast<int>(r),ImGuiSelectableFlags_SpanAllColumns|ImGuiSelectableFlags_AllowDoubleClick)) {
                        s.permit_row=static_cast<int>(r);
                        if(ImGui::IsMouseDoubleClicked(0)){s.rule_dialog="edit";}
                    }}
                else ImGui::TextUnformatted(cells[c].get<std::string>().c_str());
            }
            ImGui::TableSetColumnIndex(static_cast<int>(cells.size()));
            const std::string tint=str(row,"tint");
            ImGui::TextColored(color(tint=="ok"?GREEN:tint=="violation"?RED:YELLOW),"%s",str(row,"match").c_str());
            ImGui::PopID();
        }
        ImGui::EndTable();
    }
    // Buttons (CallListDialog): the editor opens with the call's values or the chosen rule's.
    const bool has_add=permit.contains("add")&&permit["add"].is_array();
    auto open_editor=[&](const char* mode,const nlohmann::json& cells,int index) {
        for(int i=0;i<6;++i)std::snprintf(s.rule_cells[i],256,"%s",cells[i].get<std::string>().c_str());
        s.rule_secret=secret_index(cells[4].get<std::string>());s.rule_dialog=mode;s.rule_index=index;s.rule_error.clear();
        s.rule_title=std::string(std::string(mode)=="add"?"許可を追加":"許可を編集")+" — CSM "+cells[0].get<std::string>();
        ImGui::OpenPopup("許可の追加・編集###rule_dialog");
    };
    ImGui::BeginDisabled(!has_add);
    if(ui::button("この交信の内容で許可を追加…"))open_editor("add",permit["add"],-1);
    ImGui::EndDisabled();
    ImGui::SameLine();ImGui::BeginDisabled(s.permit_row<0);
    if(ui::button("選択した許可を編集…")||(s.rule_dialog=="edit"&&s.permit_row>=0&&!ImGui::IsPopupOpen("許可の追加・編集###rule_dialog")))
        open_editor("edit",rows[s.permit_row]["edit"],s.permit_row);
    ImGui::SameLine();
    if(ui::button("選択した許可を削除"))ImGui::OpenPopup("許可の削除");
    ImGui::EndDisabled();
    rule_dialog(client,usage,dpi,s);
    if(ImGui::BeginPopupModal("許可の削除",nullptr,ImGuiWindowFlags_AlwaysAutoResize)) {
        if(s.permit_row>=0)ImGui::Text("この許可を削除しますか？\n%s",str(rows[s.permit_row],"delete").c_str());
        if(ui::button("削除",{90*dpi,0})&&s.permit_row>=0){client.command({{"action","usage_rule_delete"},{"index",s.permit_row}});s.permit_row=-1;ImGui::CloseCurrentPopup();}
        ImGui::SameLine();if(ui::button("キャンセル",{90*dpi,0})||ImGui::IsKeyPressed(ImGuiKey_Escape))ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }
    // Right side: すべて選択 and まとめて許可に追加.
    const int with_csm=permit.value("with_csm",0);
    char bulk_label[96];
    if(with_csm)std::snprintf(bulk_label,sizeof(bulk_label),"選択した%d件をまとめて許可に追加…",with_csm);
    else std::snprintf(bulk_label,sizeof(bulk_label),"選択した交信をまとめて許可に追加…");
    const float right=ImGui::CalcTextSize(bulk_label).x+ImGui::CalcTextSize("すべて選択").x+ImGui::GetStyle().FramePadding.x*4+ImGui::GetStyle().ItemSpacing.x;
    ImGui::SameLine(std::max(ImGui::GetCursorPosX(),ImGui::GetWindowContentRegionMax().x-right));
    if(ui::button("すべて選択")) {
        s.selection.clear();
        for(const char* list:{"live_calls","history"})if(usage.contains(list))for(const auto& row:usage[list])s.selection.push_back(row.value("id",0LL));
        send_selection(client,s);
    }
    ImGui::SetItemTooltip("交信中と終了した交信の一覧（表示中の分）をすべて選びます。");
    ImGui::SameLine();ImGui::BeginDisabled(!with_csm);
    if(ui::button(bulk_label)){s.bulk_open=true;s.bulk_loaded=false;client.command({{"action","usage_bulk_open"}});}
    ImGui::EndDisabled();ImGui::SetItemTooltip("%s",str(permit,"bulk_tip").c_str());
    bulk_dialog(client,usage,dpi,s);
    const auto& answer=usage.contains("permit_status")?usage["permit_status"]:nlohmann::json::object();
    if(!str(answer,"text").empty()&&str(answer,"dialog").empty())
        ImGui::TextColored(color(answer.value("error",false)?RED:MUTED),"%s",str(answer,"text").c_str());
}

void calls_tab(ControllerClient& client,const nlohmann::json& usage,float dpi,UsageWindowState& s) {
    ImGui::TextColored(color(MUTED),"ON AIR — 交信中（判定は情報がそろうと確定します）");
    call_table(client,"live",usage.contains("live_calls")?usage["live_calls"]:nlohmann::json::array(),std::min(200*dpi,ImGui::GetContentRegionAvail().y*.3f),s);
    ImGui::AlignTextToFramePadding();ImGui::TextColored(color(MUTED),"LOG — 終了した交信（新しい順）");
    ImGui::SameLine();
    const char* labels[]={"すべて","違反・未登録・未確定","適合","違反","未登録","未確定","CSM不明"};
    const char* values[]={"all","alerts","OK","VIOLATION","UNREGISTERED","UNVERIFIED","NO_CSM"};
    int current=0;for(int i=0;i<7;++i)if(s.filter==values[i])current=i;
    ImGui::SetNextItemWidth(190*dpi);
    if(ImGui::Combo("##filter",&current,labels,7))s.filter=values[current];
    ImGui::SetItemTooltip("終了した交信の一覧に出す判定です。上の件数をクリックしても切り替わります。");
    ImGui::SameLine();
    ImGui::BeginDisabled(s.selected==0);
    if(ui::button("選択した交信の録音を再生"))client.command({{"action","usage_play"},{"id",s.selected}});
    ImGui::EndDisabled();
    ImGui::SetItemTooltip("選んだ交信の録音を記録確認ツールで開いて再生します（行のダブルクリックでも同じ）。");
    ImGui::SameLine();
    if(ui::button("レポート出力…"))ImGui::OpenPopup("利用監視のレポート");
    ImGui::SetItemTooltip("期間内の交信を無線機（CSM）ごとにまとめ、印刷用HTMLかCSVに書き出します。");
    report_dialog(client,usage,dpi,s);
    ImGui::SameLine();
    if(ui::button("ログフォルダを開く"))open_path(str(usage,"log_dir"));
    ImGui::SetItemTooltip("終了した交信を日ごとのCSV（monitor/usage_YYYY-MM-DD.csv）に記録しています。");
    ImGui::SameLine();
    if(ui::button("集計をリセット"))ImGui::OpenPopup("集計をリセット");
    ImGui::SetItemTooltip("上の件数と終了した交信の一覧を空にします（ログファイルは消しません）。");
    if(ImGui::BeginPopupModal("集計をリセット",nullptr,ImGuiWindowFlags_AlwaysAutoResize)) {
        ImGui::TextUnformatted("件数と終了した交信の一覧を空にします。ログファイルはそのまま残ります。");
        if(ui::button("リセット")){client.command({{"action","usage_reset"}});ImGui::CloseCurrentPopup();}
        ImGui::SameLine();if(ui::button("キャンセル")||ImGui::IsKeyPressed(ImGuiKey_Escape))ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }
    const int total=usage.value("history_total",0),shown=usage.contains("history")?static_cast<int>(usage["history"].size()):0;
    const float permit_h=ImGui::GetTextLineHeightWithSpacing()*7.5f+ImGui::GetFrameHeightWithSpacing()*2;
    call_table(client,"history",usage.contains("history")?usage["history"]:nlohmann::json::array(),
               std::max(120*dpi,ImGui::GetContentRegionAvail().y-ImGui::GetTextLineHeightWithSpacing()-permit_h),s);
    if(shown<total)ImGui::TextColored(color(MUTED),"新しい %d 件を表示（全 %d 件。古い交信はログフォルダのCSVにあります）",shown,total);
    else ImGui::TextColored(color(MUTED),"%d 件",total);
    permit_panel(client,usage,dpi,s);
}

// --- 混雑度 (CongestionBoard) -------------------------------------------------------------
// Minute share colours: dark -> orange -> red -> white (usage_monitor_window._HEAT_STOPS).
ImU32 heat(int percent) {
    if(percent<0)return rgb(0x0e0b08);
    static const float stops[][4]={{0,30,22,14},{.1f,120,62,10},{.35f,255,154,31},{.65f,255,51,85},{1,255,225,235}};
    const float v=std::clamp(percent/100.f,0.f,1.f);int i=0;while(i<3&&v>stops[i+1][0])++i;
    const float t=(v-stops[i][0])/(stops[i+1][0]-stops[i][0]);
    auto mix=[&](int k){return static_cast<unsigned>(stops[i][k]+(stops[i+1][k]-stops[i][k])*t+.5f);};
    return IM_COL32(mix(1),mix(2),mix(3),255);
}
unsigned load_color(int percent){return percent>=60?RED:percent>=30?YELLOW:GREEN;}

void text_chip(const char* caption,const std::string& value,unsigned tint,float dpi) {
    const ImVec2 p=ImGui::GetCursorScreenPos(),size{std::max(96*dpi,ImGui::CalcTextSize(value.c_str()).x*2+24*dpi),48*dpi};
    ImGui::Dummy(size);auto* d=ImGui::GetWindowDrawList();
    d->AddRectFilled(p,{p.x+size.x,p.y+size.y},rgb(tint,14),3*dpi);d->AddRect(p,{p.x+size.x,p.y+size.y},rgb(tint,120),3*dpi,0,1*dpi);
    d->AddText(legacy_font(6),11*dpi,{p.x+8*dpi,p.y+4*dpi},rgb(tint),caption);
    d->AddText(legacy_font(4),24*dpi,{p.x+8*dpi,p.y+18*dpi},rgb(tint),value.c_str());
}

void congestion_tab(const nlohmann::json& usage,float dpi,UsageWindowState& s) {
    const nlohmann::json empty=nlohmann::json::object();
    const auto& c=usage.contains("congestion")?usage["congestion"]:empty;
    auto value=[&](const char* key){return c.contains(key)?(c[key].is_string()?c[key].get<std::string>():c[key].dump()):std::string("—");};
    text_chip("使用中ch",value("onair"),CYAN,dpi);ImGui::SameLine();text_chip("最混雑ch",value("busiest"),RED,dpi);ImGui::SameLine();
    text_chip("最混雑chの平均",value("busiest_avg"),YELLOW,dpi);ImGui::SameLine();text_chip("全体平均",value("overall"),GREEN,dpi);ImGui::SameLine();
    text_chip("交信回数",value("calls"),AMBER,dpi);
    const char* ranges[]={"15分","1時間","6時間","24時間"};const int minutes[]={15,60,360,1440};
    int r=1;for(int i=0;i<4;++i)if(s.range==minutes[i])r=i;
    ImGui::AlignTextToFramePadding();ImGui::TextColored(color(MUTED),"RANGE");ImGui::SameLine();ImGui::SetNextItemWidth(90*dpi);
    if(ImGui::Combo("##range",&r,ranges,4))s.range=minutes[r];
    const char* sorts[]={"混雑順（平均）","現在の使用率順","ch順"};const char* sort_keys[]={"average","now","channel"};
    int o=0;for(int i=0;i<3;++i)if(s.sort==sort_keys[i])o=i;
    ImGui::SameLine(0,12*dpi);ImGui::TextColored(color(MUTED),"SORT");ImGui::SameLine();ImGui::SetNextItemWidth(150*dpi);
    if(ImGui::Combo("##sort",&o,sorts,3))s.sort=sort_keys[o];
    ImGui::SameLine(0,12*dpi);fusion_checkbox("交信のあったchだけ",&s.active_only);
    ImGui::SameLine(0,16*dpi);ImGui::TextColored(color(MUTED),"帯：1分ごとの使用率（暗→橙→赤→白）　ゲージ：塗り＝平均・細線＝最小〜最大・青線＝現在");
    const float note_h=ImGui::GetTextLineHeightWithSpacing()*3;
    ImGui::PushStyleColor(ImGuiCol_ChildBg,color(0x07060a));
    if(ImGui::BeginChild("board",{0,-note_h},ImGuiChildFlags_Borders)) {
        const float row_h=30*dpi,header=24*dpi,label_w=96*dpi,gauge_w=220*dpi,stats_w=(52*4+60)*dpi+30*dpi;
        const ImVec2 origin=ImGui::GetCursorScreenPos();const float width=ImGui::GetContentRegionAvail().x;
        const float strip_x=origin.x+label_w,strip_w=std::max(60*dpi,width-label_w-gauge_w-stats_w-24*dpi);
        const float gauge_x=strip_x+strip_w+16*dpi,stats_x=gauge_x+gauge_w+24*dpi;
        auto* d=ImGui::GetWindowDrawList();ImFont* mono=legacy_font(4);const float mono_size=11*dpi;
        const auto& rows=c.contains("rows")?c["rows"]:nlohmann::json::array();
        const int range=c.value("range",s.range);
        char text[64];
        // Header: time axis over the strip, scale over the gauge, column names.
        std::snprintf(text,sizeof(text),"-%dm",range);d->AddText(mono,mono_size,{strip_x,origin.y+6*dpi},rgb(MUTED),text);
        std::snprintf(text,sizeof(text),"-%dm",range/2);d->AddText(mono,mono_size,{strip_x+strip_w*.5f-12*dpi,origin.y+6*dpi},rgb(MUTED),text);
        d->AddText(mono,mono_size,{strip_x+strip_w-24*dpi,origin.y+6*dpi},rgb(MUTED),"NOW");
        for(int pct:{0,50,100}){std::snprintf(text,sizeof(text),"%d%%",pct);d->AddText(mono,mono_size,{gauge_x+gauge_w*pct/100.f-10*dpi,origin.y+6*dpi},rgb(MUTED),text);}
        const float stat_widths[]={52*dpi,52*dpi,52*dpi,52*dpi,60*dpi};const char* stat_names[]={"NOW","AVG","PEAK","MIN","CALLS"};
        {float x=stats_x;for(int i=0;i<5;++i){const float tw=mono->CalcTextSizeA(mono_size,1e4f,0,stat_names[i]).x;
            d->AddText(mono,mono_size,{x+stat_widths[i]-6*dpi-tw,origin.y+6*dpi},rgb(MUTED),stat_names[i]);x+=stat_widths[i];}}
        ImGui::Dummy({width,header+row_h*std::max<size_t>(1,rows.size())+8*dpi});
        if(rows.empty())d->AddText({origin.x+width*.5f-150*dpi,origin.y+header+row_h*.5f},rgb(0x6b5236),"まだ交信がありません（受信中のchがここに並びます）");
        const ImVec2 mouse=ImGui::GetIO().MousePos;const bool hovered=ImGui::IsWindowHovered();
        const auto& edges=c.contains("edges")?c["edges"]:nlohmann::json::array();const long long start=c.value("start",0LL);
        const ImVec2 clip_min=ImGui::GetWindowPos(),clip_max={clip_min.x+ImGui::GetWindowSize().x,clip_min.y+ImGui::GetWindowSize().y};
        for(size_t index=0;index<rows.size();++index) {
            const auto& row=rows[index];const float y=origin.y+header+row_h*index;
            if(y+row_h<clip_min.y||y>clip_max.y)continue;   // only rows in view
            if(index%2)d->AddRectFilled({origin.x,y+2*dpi},{origin.x+width,y+row_h-2*dpi},IM_COL32(16,12,9,255));
            const bool receiving=row.value("receiving",false);const int calls=row.value("calls",0);
            const unsigned tint=receiving?GREEN:calls?AMBER:0x6b5236;
            if(receiving){d->AddRectFilled({origin.x,y+4*dpi},{origin.x+4*dpi,y+row_h-4*dpi},rgb(GREEN));
                d->AddRectFilled({origin.x+4*dpi,y+4*dpi},{origin.x+label_w-10*dpi,y+row_h-4*dpi},rgb(GREEN,60));}
            const std::string label=row.value("label","");
            d->AddText(legacy_font(1),17*dpi,{origin.x+10*dpi,y+(row_h-17*dpi)*.5f},rgb(tint),label.c_str());
            // Minute strip.
            const auto& cells=row["minutes"];const size_t n=cells.size();
            for(size_t i=0;i<n;++i) {
                const float x0=strip_x+strip_w*i/n,x1=strip_x+strip_w*(i+1)/n;
                d->AddRectFilled({x0,y+6*dpi},{std::max(x0+1,x1-(x1-x0>3*dpi?1.f:0.f)),y+row_h-6*dpi},heat(cells[i].get<int>()));
            }
            // Gauge: track, average fill, low..peak range, NOW needle.
            const float tx=gauge_x,ty=y+10*dpi,th=row_h-20*dpi;
            d->AddRectFilled({tx,ty},{tx+gauge_w,ty+th},IM_COL32(24,18,12,255));
            const float avg=row.value("average",0)/100.f,low=row.value("low",0)/100.f,peak=row.value("peak",0)/100.f,now=row.value("now",0)/100.f;
            const float mid_x=tx+gauge_w*.45f,fill_x=tx+gauge_w*avg;
            d->AddRectFilledMultiColor({tx,ty},{std::min(fill_x,mid_x),ty+th},rgb(GREEN),rgb(YELLOW),rgb(YELLOW),rgb(GREEN));
            if(fill_x>mid_x)d->AddRectFilledMultiColor({mid_x,ty},{fill_x,ty+th},rgb(YELLOW),rgb(RED),rgb(RED),rgb(YELLOW));
            const float lx=tx+gauge_w*low,px=tx+gauge_w*peak,my=ty+th*.5f;
            d->AddLine({lx,my},{px,my},rgb(0xffd9a6),1*dpi);for(float x:{lx,px})d->AddLine({x,ty-3*dpi},{x,ty+th+3*dpi},rgb(0xffd9a6),1*dpi);
            const float nx=tx+gauge_w*now;d->AddLine({nx,y+5*dpi},{nx,y+row_h-5*dpi},rgb(CYAN,50),7*dpi);d->AddLine({nx,y+5*dpi},{nx,y+row_h-5*dpi},rgb(CYAN),3*dpi);
            // Numbers.
            float x=stats_x;const int values[]={row.value("now",0),row.value("average",0),row.value("peak",0),row.value("low",0)};
            for(int i=0;i<4;++i){std::snprintf(text,sizeof(text),"%d%%",values[i]);const float tw=mono->CalcTextSizeA(mono_size,1e4f,0,text).x;
                d->AddText(mono,mono_size,{x+stat_widths[i]-6*dpi-tw,y+(row_h-mono_size)*.5f},rgb(values[i]>0?load_color(values[i]):0x6b5236),text);x+=stat_widths[i];}
            std::snprintf(text,sizeof(text),"%d",calls);
            d->AddText(mono,mono_size,{x+stat_widths[4]-6*dpi-mono->CalcTextSizeA(mono_size,1e4f,0,text).x,y+(row_h-mono_size)*.5f},rgb(CARD_TEXT),text);
            // Tooltips: a strip cell's minute and share, else the row's numbers.
            if(hovered&&mouse.y>=y&&mouse.y<y+row_h&&mouse.x>=origin.x&&mouse.x<origin.x+width) {
                if(mouse.x>=strip_x&&mouse.x<strip_x+strip_w&&n&&edges.size()==n+1) {
                    const size_t i=std::min(n-1,static_cast<size_t>((mouse.x-strip_x)/strip_w*n));
                    const time_t from=static_cast<time_t>(start+edges[i].get<long long>()*60),to=static_cast<time_t>(start+edges[i+1].get<long long>()*60);
                    tm a{},b{};localtime_s(&a,&from);localtime_s(&b,&to);const int share=cells[i].get<int>();
                    char span[32];if(to-from>60)std::snprintf(span,sizeof(span),"%02d:%02d〜%02d:%02d",a.tm_hour,a.tm_min,b.tm_hour,b.tm_min);
                    else std::snprintf(span,sizeof(span),"%02d:%02d",a.tm_hour,a.tm_min);
                    if(share<0)ImGui::SetTooltip("%s  %s  未受信（監視していない時間）",label.c_str(),span);
                    else ImGui::SetTooltip("%s  %s  使用率 %d%%",label.c_str(),span,share);
                } else ImGui::SetTooltip("%s\n現在(直近60秒) %d%%\n平均 %d%%\n最大 %d%%（%s台）\n最小 %d%%\n交信回数 %d\n雑音とみなして除いた受信 %d%%（CSM・SACCHが取れなかった開放）",
                    label.c_str(),values[0],values[1],values[2],row.value("peak_minute","-").c_str(),values[3],calls,row.value("noise",0));
            }
        }
    }
    ImGui::EndChild();ImGui::PopStyleColor();
    ImGui::PushStyleColor(ImGuiCol_Text,color(0x8a6a44));
    ImGui::TextWrapped("使用率＝CSMかSACCHが復号できた受信の時間の割合（制御信号を含む）。同期を検出してもCSM・SACCHが取れなかった開放は雑音とみなして除きます（ch名にマウスで割合を表示）。"
        "最大・最小は30秒以上監視した分の中の値です。受信停止中は集計せず、集計は再起動後も引き継ぎます。");
    ImGui::PopStyleColor();
}

// --- 許可設定 --------------------------------------------------------------------------------
const char* RULE_TIPS[]={"無線機のCSM（呼出名称記憶装置の識別信号）","許可するユーザコード（0〜511）。空欄は任意、複数は 12,13",
    "許可する秘話番号（1〜32767）。秘話の交信だけを照合します。空欄は任意","許可するch。3R15 のようなch名か MHz（351.29375）。空欄は任意、複数は 3R15,3R16",
    "ON＝秘話必須、OFF＝平文必須、任意＝どちらでも","メモ（貸出先など）","csm_alias.csv の別名（表示のみ。CSM別名は記録確認ツールで編集）",
    "このCSMの通話回数（これまでの全ログの合計。判定にかかわらず数えます）","このCSMの最後の通話の終了日時",
    "この行を許可リストに追加した日。日付を記録する前からある行は「不明」"};

void load_rules(const nlohmann::json& rules,UsageWindowState& s) {
    s.rules.clear();
    for(const auto& row:rules["rows"]) {
        RuleRow r;
        auto put=[&](char* target,size_t size,const nlohmann::json& v){std::snprintf(target,size,"%s",v.is_string()?v.get<std::string>().c_str():"");};
        put(r.csm,sizeof(r.csm),row[0]);put(r.uc,sizeof(r.uc),row[1]);put(r.key,sizeof(r.key),row[2]);put(r.ch,sizeof(r.ch),row[3]);
        const std::string secret=row[4].is_string()?row[4].get<std::string>():"";r.secret=secret=="ON"?1:secret=="OFF"?2:0;
        put(r.note,sizeof(r.note),row[5]);
        if(row[6].is_string())r.registered=row[6].get<std::string>();else r.registered=std::string();   // loaded rows keep their date ("" = 不明)
        s.rules.push_back(r);
    }
    s.rules_version=rules.value("version",0LL);s.rules_dirty=false;s.rules_conflict=false;
}
nlohmann::json rule_rows(const UsageWindowState& s) {
    nlohmann::json rows=nlohmann::json::array();const char* secrets[]={"","ON","OFF"};
    for(const auto& r:s.rules)rows.push_back({r.csm,r.uc,r.key,r.ch,secrets[r.secret],r.note,
        r.registered?nlohmann::json(*r.registered):nlohmann::json(nullptr)});
    return rows;
}
bool matches(const RuleRow& r,const std::string& alias,const std::string& query) {
    if(query.empty()||(!*r.csm&&!*r.uc&&!*r.ch&&!*r.note))return true;   // a new, still empty row stays visible
    auto has=[&](const char* text){std::string t=text;std::transform(t.begin(),t.end(),t.begin(),[](unsigned char c){return static_cast<char>(std::tolower(c));});return t.find(query)!=std::string::npos;};
    return has(r.csm)||has(r.uc)||has(r.ch)||has(r.note)||has(alias.c_str());
}

void rules_tab(ControllerClient& client,const nlohmann::json& usage,float dpi,UsageWindowState& s) {
    if(!usage.contains("rules"))return;
    const auto& rules=usage["rules"];const long long version=rules.value("version",0LL);
    if(s.rules_saving) {
        if(version!=s.rules_version){load_rules(rules,s);s.rules_saving=false;}               // saved: show the stored list
        else if(rules.value("saves",0LL)!=s.rules_saves){s.rules_dirty=true;s.rules_saving=false;}   // refused: keep the edits
    } else if(version!=s.rules_version) {
        if(!s.rules_dirty)load_rules(rules,s);
        else{s.rules_version=version;s.rules_conflict=true;}   // the file changed under unsaved edits: keep them
    }
    ImGui::PushStyleColor(ImGuiCol_Text,color(CARD_TEXT));
    ImGui::TextWrapped("貸し出した無線機ごとに、許可する組み合わせを登録します。同じCSMを複数行に書くと、どれか1行に合えば適合です。"
        "空欄の項目は照合しません。秘話番号は秘話の鍵が確定した交信だけで照合します。");
    ImGui::PopStyleColor();
    ImGui::AlignTextToFramePadding();ImGui::TextColored(color(MUTED),"SEARCH");ImGui::SameLine();
    ImGui::SetNextItemWidth(-140*dpi);ImGui::InputTextWithHint("##rules_search","CSM・別名・UC・ch・備考で絞り込み（空欄で全件）",s.rules_search,sizeof(s.rules_search));
    std::string query=s.rules_search;std::transform(query.begin(),query.end(),query.begin(),[](unsigned char c){return static_cast<char>(std::tolower(c));});
    const auto& info=rules.contains("info")?rules["info"]:nlohmann::json::object();
    auto info_of=[&](const char* csm,int k)->std::string{auto it=info.find(csm);if(it==info.end())return k==1?"0":"";const auto& v=(*it)[k];return v.is_string()?v.get<std::string>():v.dump();};
    std::vector<int> shown;for(int i=0;i<static_cast<int>(s.rules.size());++i)if(matches(s.rules[i],info_of(s.rules[i].csm,0),query))shown.push_back(i);
    ImGui::SameLine();ImGui::TextColored(color(MUTED),query.empty()?"%zu 件":"%zu / %zu 件",query.empty()?s.rules.size():shown.size(),s.rules.size());
    const float footer=ImGui::GetFrameHeightWithSpacing()+ImGui::GetTextLineHeightWithSpacing()*3;
    const ImGuiTableFlags flags=ImGuiTableFlags_ScrollY|ImGuiTableFlags_RowBg|ImGuiTableFlags_BordersOuter|ImGuiTableFlags_BordersInnerV|ImGuiTableFlags_Resizable;
    if(ImGui::BeginTable("rules",11,flags,{0,-footer})) {
        ImGui::TableSetupScrollFreeze(0,1);
        ImGui::TableSetupColumn("##sel",ImGuiTableColumnFlags_WidthFixed,22*dpi);
        const char* names[]={"CSM","UC","秘話番号","ch","秘話","備考","別名","通話回数","最終通話","登録日"};
        const float widths[]={96,70,80,110,64,0,90,64,120,84};
        for(int c=0;c<10;++c)ImGui::TableSetupColumn(names[c],c==5?ImGuiTableColumnFlags_WidthStretch:ImGuiTableColumnFlags_WidthFixed,widths[c]*dpi);
        ImGui::TableNextRow(ImGuiTableRowFlags_Headers);
        for(int c=0;c<11;++c){ImGui::TableSetColumnIndex(c);ImGui::TableHeader(ImGui::TableGetColumnName(c));if(c>0)ImGui::SetItemTooltip("%s",RULE_TIPS[c-1]);}
        ImGuiListClipper clipper;clipper.Begin(static_cast<int>(shown.size()));
        while(clipper.Step())for(int k=clipper.DisplayStart;k<clipper.DisplayEnd;++k) {
            RuleRow& r=s.rules[shown[k]];ImGui::TableNextRow();ImGui::PushID(shown[k]);
            ImGui::TableNextColumn();if(fusion_checkbox("##selected",&r.selected,"削除する行を選びます。"))(void)0;
            auto cell=[&](const char* id,char* buffer,size_t size,const char* hint){ImGui::TableNextColumn();ImGui::SetNextItemWidth(-1);
                if(ImGui::InputTextWithHint(id,hint,buffer,size))s.rules_dirty=true;};
            cell("##csm",r.csm,sizeof(r.csm),"");cell("##uc",r.uc,sizeof(r.uc),"任意");cell("##key",r.key,sizeof(r.key),"任意");
            cell("##ch",r.ch,sizeof(r.ch),"任意");
            if(ImGui::IsItemHovered()&&!str(rules,"ch_example").empty())ImGui::SetTooltip("%s",str(rules,"ch_example").c_str());
            ImGui::TableNextColumn();ImGui::SetNextItemWidth(-1);const char* secrets[]={"任意","ON","OFF"};
            if(ImGui::Combo("##secret",&r.secret,secrets,3))s.rules_dirty=true;
            cell("##note",r.note,sizeof(r.note),"");
            for(int c=0;c<3;++c){ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();ImGui::TextColored(color(MUTED),"%s",info_of(r.csm,c).c_str());}
            ImGui::TableNextColumn();ImGui::AlignTextToFramePadding();
            ImGui::TextColored(color(MUTED),"%s",!r.registered?"（保存時）":r.registered->empty()?"不明":r.registered->c_str());
            ImGui::PopID();
        }
        if(s.rules_scroll_end){ImGui::SetScrollHereY(1.f);s.rules_scroll_end=false;}
        ImGui::EndTable();
    }
    if(ui::button("行を追加")){s.rules.emplace_back();s.rules_dirty=true;s.rules_scroll_end=true;s.rules_search[0]=0;}
    ImGui::SameLine();
    const bool any_selected=std::any_of(s.rules.begin(),s.rules.end(),[](const RuleRow& r){return r.selected;});
    ImGui::BeginDisabled(!any_selected);
    if(ui::button("選択行を削除")){s.rules.erase(std::remove_if(s.rules.begin(),s.rules.end(),[](const RuleRow& r){return r.selected;}),s.rules.end());s.rules_dirty=true;}
    ImGui::EndDisabled();ImGui::SameLine();
    ImGui::BeginDisabled(!s.rules_dirty);
    if(ui::button("保存して適用")){client.command({{"action","usage_rules_save"},{"rows",rule_rows(s)}});
        s.rules_dirty=false;s.rules_conflict=false;s.rules_saving=true;s.rules_saves=rules.value("saves",0LL);}
    ImGui::EndDisabled();
    ImGui::SetItemTooltip("表の内容を許可リスト（%s）に保存し、すぐに判定へ使います。誤りのある行があれば保存しません。",str(rules,"path").c_str());
    ImGui::SameLine();
    if(ui::button("ファイルから再読込")){if(s.rules_dirty)ImGui::OpenPopup("再読込");else client.command({{"action","usage_rules_reload"}});}
    ImGui::SetItemTooltip("ファイルの内容を読み直します（未保存の編集は破棄します）。");
    if(ImGui::BeginPopupModal("再読込",nullptr,ImGuiWindowFlags_AlwaysAutoResize)) {
        ImGui::TextUnformatted("保存していない編集を破棄して、ファイルから読み直しますか？");
        if(ui::button("破棄して読み直す")){s.rules_dirty=false;s.rules_version=-1;client.command({{"action","usage_rules_reload"}});ImGui::CloseCurrentPopup();}
        ImGui::SameLine();if(ui::button("キャンセル")||ImGui::IsKeyPressed(ImGuiKey_Escape))ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }
    if(s.rules_dirty){ImGui::SameLine();ImGui::TextColored(color(YELLOW),"未保存の変更があります");}
    const auto& status=rules.contains("status")?rules["status"]:nlohmann::json::object();
    std::string text=str(status,"text");bool error=status.value("error",false);
    if(s.rules_conflict){text="ファイルが別のツールで変更され、監視にはその内容を適用しました。この表の未保存の編集は残しています"
        "（「保存して適用」で上書き、「ファイルから再読込」で破棄）。";error=true;}
    ImGui::PushStyleColor(ImGuiCol_Text,color(error?RED:MUTED));ImGui::TextWrapped("%s",text.c_str());ImGui::PopStyleColor();
}

// --- 受信品質 / 通話の頭 ----------------------------------------------------------------------
const char* RANGE_LABELS[]={"24時間","7日","30日"};const int RANGE_DAYS[]={1,7,30};
int range_combo(const char* id,int days,float dpi) {
    int r=1;for(int i=0;i<3;++i)if(days==RANGE_DAYS[i])r=i;
    ImGui::SetNextItemWidth(90*dpi);if(ImGui::Combo(id,&r,RANGE_LABELS,3))return RANGE_DAYS[r];
    return days;
}
// Sortable rows: a stable index order from the table's sort specs (numbers as numbers, "—" last).
std::vector<int> sorted_rows(const nlohmann::json& rows,const std::vector<int>& key_column) {
    std::vector<int> order(rows.size());for(size_t i=0;i<order.size();++i)order[i]=static_cast<int>(i);
    ImGuiTableSortSpecs* specs=ImGui::TableGetSortSpecs();
    if(specs&&specs->SpecsCount>0) {
        const int column=specs->Specs[0].ColumnIndex;const bool up=specs->Specs[0].SortDirection==ImGuiSortDirection_Ascending;
        const int key=column<static_cast<int>(key_column.size())?key_column[column]:column;
        std::stable_sort(order.begin(),order.end(),[&](int a,int b){
            const auto& x=rows[a][key];const auto& y=rows[b][key];
            if(x.is_null()!=y.is_null())return y.is_null();   // missing values last either way
            if(x.is_null())return false;
            int order_xy;
            if(x.is_number()&&y.is_number()){const double u=x.get<double>(),v=y.get<double>();order_xy=u<v?-1:u>v?1:0;}
            else if(x.is_string()&&y.is_string())order_xy=x.get_ref<const std::string&>().compare(y.get_ref<const std::string&>());
            else order_xy=x.dump().compare(y.dump());
            return up?order_xy<0:order_xy>0;});
    }
    return order;
}
std::string cell_text(const nlohmann::json& v){return v.is_null()?"—":v.is_string()?v.get<std::string>():v.is_number_float()?[&]{char t[32];std::snprintf(t,sizeof(t),"%g",v.get<double>());return std::string(t);}():v.dump();}

// QualityChart: level dots (left dB scale), the chosen metric as squares (right % scale), the level
// trend, ticks for calls without measurements, hollow marks for CSM不明, ▲ above a shared scale.
void quality_chart(const nlohmann::json& chart,const std::string& metric_label,float dpi) {
    const ImVec2 size{ImGui::GetContentRegionAvail().x,std::max(220*dpi,ImGui::GetContentRegionAvail().y)};
    const ImVec2 p=ImGui::GetCursorScreenPos();ImGui::Dummy(size);auto* d=ImGui::GetWindowDrawList();
    d->AddRectFilled(p,{p.x+size.x,p.y+size.y},rgb(0x0b0907));
    const float left=p.x+46*dpi,top_y=p.y+70*dpi,right=p.x+size.x-54*dpi,bottom=p.y+size.y-22*dpi;
    const std::string title=str(chart,"title");
    d->AddText({left,p.y+4*dpi},rgb(MUTED),title.empty()?"一覧から局（またはch）を選ぶと、交信ごとの受信レベルと欠落・FECを表示します":title.c_str());
    const auto& points=chart.contains("points")?chart["points"]:nlohmann::json::array();
    const double top=chart.value("top",40.),since=chart.value("since",0.),until=chart.value("until",1.),span=std::max(1.,until-since);
    bool any_unknown=false,any_above=false;
    for(const auto& pt:points){any_unknown|=pt[3].get<bool>();any_above|=pt[1].is_number()&&pt[1].get<double>()>top;}
    // Legend, each mark as in the plot.
    {float x=left,y=p.y+24*dpi;const float mid_off=7*dpi;
     struct Item{int kind;unsigned tint;std::string label;};
     std::vector<Item> items={{0,AMBER,"受信レベル（左の目盛り・dB）"},{1,CYAN,metric_label+"（右の目盛り・%）"},{2,YELLOW,"レベルの傾向（直近5交信の平均）"},{3,0x5a4630,"記録なしの交信"}};
     if(any_unknown)items.push_back({4,AMBER,"白抜き＝CSM不明の交信"});if(any_above)items.push_back({5,AMBER,"▲＝目盛りより強い交信"});
     for(const auto& it:items) {
        const float need=16*dpi+ImGui::CalcTextSize(it.label.c_str()).x+18*dpi;
        if(x>left&&x+need>p.x+size.x-10*dpi){x=left;y+=17*dpi;}
        const float m=y+mid_off;
        if(it.kind==0)d->AddCircleFilled({x+5*dpi,m},3.5f*dpi,rgb(it.tint));
        else if(it.kind==1)d->AddRectFilled({x+2*dpi,m-3*dpi},{x+8*dpi,m+3*dpi},rgb(it.tint));
        else if(it.kind==2)d->AddLine({x-2*dpi,m},{x+12*dpi,m},rgb(it.tint),2*dpi);
        else if(it.kind==3)d->AddLine({x+5*dpi,m-4*dpi},{x+5*dpi,m+4*dpi},rgb(it.tint),1.5f*dpi);
        else if(it.kind==4)d->AddCircle({x+5*dpi,m},3.5f*dpi,rgb(it.tint),0,1*dpi);
        else d->AddTriangleFilled({x+5*dpi,m-4*dpi},{x+1*dpi,m+3*dpi},{x+9*dpi,m+3*dpi},rgb(it.tint));
        d->AddText({x+16*dpi,m-ImGui::GetFontSize()*.5f},rgb(it.kind==3?0x8a6a44:it.tint),it.label.c_str());x+=need;
     }}
    char text[32];
    for(int step=0;step<=static_cast<int>(top);step+=10) {
        const float y=static_cast<float>(bottom-step/top*(bottom-top_y));d->AddLine({left,y},{right,y},rgb(0x2a2018));
        std::snprintf(text,sizeof(text),"%d",step);d->AddText({left-6*dpi-ImGui::CalcTextSize(text).x,y-ImGui::GetFontSize()*.5f},rgb(AMBER),text);
    }
    for(int pct:{0,50,100}){const float y=bottom-pct/100.f*(bottom-top_y);std::snprintf(text,sizeof(text),"%d%%",pct);d->AddText({right+6*dpi,y-ImGui::GetFontSize()*.5f},rgb(CYAN),text);}
    d->AddText({left-ImGui::CalcTextSize("dB").x-4*dpi,top_y-18*dpi},rgb(AMBER),"dB");d->AddText({right+6*dpi,top_y-18*dpi},rgb(CYAN),"%");
    for(float f:{0.f,.5f,1.f}) {
        const time_t moment=static_cast<time_t>(since+f*span);tm t{};localtime_s(&t,&moment);
        if(span>86400)std::snprintf(text,sizeof(text),"%02d/%02d %02d:%02d",t.tm_mon+1,t.tm_mday,t.tm_hour,t.tm_min);
        else std::snprintf(text,sizeof(text),"%02d:%02d",t.tm_hour,t.tm_min);
        const float tw=ImGui::CalcTextSize(text).x;d->AddText({left+f*(right-left)-tw*f,bottom+4*dpi},rgb(MUTED),text);
    }
    if(points.empty())return;
    bool any_measured=false;for(const auto& pt:points)any_measured|=pt[1].is_number()||pt[2].is_number();
    if(!any_measured){const char* none="この期間の交信には選択した指標の記録がありません。未記録を0%とは扱いません（下の灰色の線が交信の時刻）。";
        d->AddText({(left+right-ImGui::CalcTextSize(none).x)*.5f,(top_y+bottom)*.5f},rgb(MUTED),none);}
    std::vector<ImVec2> trend;std::deque<double> recent;
    for(const auto& pt:points) {
        const double start=pt[0].get<double>();if(start<since)continue;
        const float x=static_cast<float>(left+(start-since)/span*(right-left));const bool unknown=pt[3].get<bool>();
        if(!pt[1].is_number()&&!pt[2].is_number()){d->AddLine({x,bottom-6*dpi},{x,bottom},rgb(0x5a4630),1*dpi);continue;}
        if(pt[2].is_number()) {
            const float y=static_cast<float>(bottom-pt[2].get<double>()/100*(bottom-top_y));
            if(unknown)d->AddRect({x-2.5f*dpi,y-2.5f*dpi},{x+2.5f*dpi,y+2.5f*dpi},rgb(CYAN),0,0,1*dpi);
            else d->AddRectFilled({x-2.5f*dpi,y-2.5f*dpi},{x+2.5f*dpi,y+2.5f*dpi},rgb(CYAN));
        }
        if(pt[1].is_number()) {
            const double level=pt[1].get<double>();const float y=static_cast<float>(bottom-std::min(level,top)/top*(bottom-top_y));
            if(level>top)d->AddTriangleFilled({x,y-1*dpi},{x-4*dpi,y+6*dpi},{x+4*dpi,y+6*dpi},rgb(AMBER));
            else if(unknown)d->AddCircle({x,y},3*dpi,rgb(AMBER),0,1*dpi);
            else d->AddCircleFilled({x,y},3*dpi,rgb(AMBER));
            recent.push_back(level);if(recent.size()>5)recent.pop_front();
            double mean=0;for(double v:recent)mean+=v;mean/=recent.size();
            trend.push_back({x,static_cast<float>(bottom-std::min(mean,top)/top*(bottom-top_y))});
        }
    }
    if(trend.size()>=2)d->AddPolyline(trend.data(),static_cast<int>(trend.size()),rgb(YELLOW),ImDrawFlags_None,1.5f*dpi);
}

void quality_tab(const nlohmann::json& usage,float dpi,UsageWindowState& s) {
    ImGui::AlignTextToFramePadding();ImGui::TextColored(color(MUTED),"RECEPTION — 局（CSM）・chごとの欠落・音声FEC・受信レベル");
    ImGui::SameLine(0,16*dpi);ImGui::TextColored(color(MUTED),"RANGE");ImGui::SameLine();s.q_days=range_combo("##q_range",s.q_days,dpi);
    ImGui::SameLine(0,16*dpi);ImGui::TextUnformatted("グラフの指標");ImGui::SameLine();
    const char* metrics[]={"欠落率（小さいほど良い）","音声FEC信頼不可率（小さいほど良い）","音声有効率（大きいほど良い）","SACCH CRC（参考）"};
    const char* metric_keys[]={"loss","fec","valid","crc"};const char* metric_labels[]={"欠落率","音声FEC信頼不可率","音声有効率","SACCH CRC参考"};
    int m=0;for(int i=0;i<4;++i)if(s.q_metric==metric_keys[i])m=i;
    ImGui::SetNextItemWidth(240*dpi);if(ImGui::Combo("##metric",&m,metrics,4))s.q_metric=metric_keys[m];
    ImGui::SameLine(0,16*dpi);ImGui::TextUnformatted("集計単位");ImGui::SameLine();
    const char* groups[]={"局（CSM）","ch"};int g=s.q_group=="ch"?1:0;ImGui::SetNextItemWidth(100*dpi);
    if(ImGui::Combo("##group",&g,groups,2)){s.q_group=g?"ch":"csm";s.q_selected.clear();}
    ImGui::SetItemTooltip("ch: CSMが取れなかった交信も含めてchごとに集計します（SACCH CRCが0%でUCも無い開局は雑音として除外）");
    ImGui::AlignTextToFramePadding();ImGui::TextColored(color(MUTED),"FILTER");ImGui::SameLine();ImGui::SetNextItemWidth(320*dpi);
    ImGui::InputTextWithHint("##q_search","CSM・別名・chで絞り込み（空白区切りでいずれか）",s.q_search,sizeof(s.q_search));
    ImGui::SetItemTooltip("例: 「1A2B 3C4D」で2局を並べて比較、「ch18」でch18を使った局だけ");
    ImGui::SameLine();ImGui::TextUnformatted("交信数");ImGui::SameLine();ImGui::SetNextItemWidth(110*dpi);
    const int step=1,fast=10;if(ImGui::InputScalar("##min_calls",ImGuiDataType_S32,&s.q_min_calls,&step,&fast,"%d 以上"))s.q_min_calls=std::clamp(s.q_min_calls,0,9999);
    ImGui::SetItemTooltip("期間内の交信がこの数に満たない局を隠します（0で全局）");
    ImGui::SameLine();fusion_checkbox("測定のある局だけ",&s.q_measured_only,"受信レベル・欠落・SACCH CRCのどれも記録されていない局を隠します");
    ImGui::SameLine();fusion_checkbox("時間軸を揃える",&s.q_shared_axis,"一覧に表示中の局（ch）すべてで同じ時間軸にします。外すと選んだ局の記録がある範囲に合わせます");
    ImGui::SameLine();fusion_checkbox("受信レベルを揃える",&s.q_shared_level,"一覧に表示中の局（ch）すべてで受信レベル（dB）の目盛りを同じにします。外すと選んだ局の最大値に合わせます");
    if(!usage.contains("quality"))return;
    const auto& q=usage["quality"];const auto& rows=q["rows"];const std::string selected=str(q,"selected");
    const bool by_channel=s.q_group=="ch";
    ImGui::SameLine();ImGui::TextColored(color(MUTED),"%zu / %d %s",rows.size(),q.value("total",0),by_channel?"ch":"局");
    const char* columns[]={by_channel?"ch":"CSM",by_channel?"CSM不明":"別名","交信","平均レベル(dB)","欠落率(%)","最長欠落(ms)",
                           "音声FEC信頼不可(%)","音声有効率(%)","測定交信","SACCH CRC参考(%)","最終"};
    const float note_h=ImGui::GetTextLineHeightWithSpacing()*4;
    const float table_h=std::max(120*dpi,(ImGui::GetContentRegionAvail().y-note_h)*.4f);
    if(ImGui::BeginTable("quality",11,ImGuiTableFlags_ScrollY|ImGuiTableFlags_RowBg|ImGuiTableFlags_BordersOuter|ImGuiTableFlags_BordersInnerV|
                         ImGuiTableFlags_Resizable|ImGuiTableFlags_Sortable|ImGuiTableFlags_SizingFixedFit,{0,table_h})) {
        ImGui::TableSetupScrollFreeze(0,1);
        for(int c=0;c<11;++c)ImGui::TableSetupColumn(columns[c],c==10?ImGuiTableColumnFlags_DefaultSort|ImGuiTableColumnFlags_PreferSortDescending:0);
        ImGui::TableHeadersRow();
        std::vector<int> keys={0,1,2,3,4,5,6,7,8,9,11};   // 最終 sorts by its time stamp
        const std::vector<int> order=sorted_rows(rows,keys);
        ImGuiListClipper clipper;clipper.Begin(static_cast<int>(order.size()));
        while(clipper.Step())for(int k=clipper.DisplayStart;k<clipper.DisplayEnd;++k) {
            const int index=order[k];
            const auto& row=rows[index];const std::string key=row[0].get<std::string>();ImGui::TableNextRow();ImGui::PushID(index);
            for(int c=0;c<11;++c) {
                ImGui::TableSetColumnIndex(c);
                if(c==0){if(ImGui::Selectable(key.c_str(),key==selected,ImGuiSelectableFlags_SpanAllColumns))s.q_selected=key;}
                else ImGui::TextUnformatted(cell_text(row[c]).c_str());
            }
            ImGui::PopID();
        }
        ImGui::EndTable();
    }
    if(ImGui::BeginChild("quality_chart",{0,-note_h}))quality_chart(q["chart"],metric_labels[m],dpi);
    ImGui::EndChild();
    ImGui::PushStyleColor(ImGuiCol_Text,color(0x8a6a44));
    ImGui::TextWrapped("受信レベルは交信中のchの電力が雑音（全chの中央値）より何dB上かの平均で、ゲインの自動調整に左右されにくい値です。"
        "欠落率は欠落80ms数÷（受信数＋欠落数）、音声FEC信頼不可率は確認できた音声20ms数を分母にします。音声有効率は欠落・FEC信頼不可・割当不明を有効と数えません。"
        "利用監視の日ごとのログから集計するため、監視を有効にしている間の交信だけが対象です。集計単位をchにすると、CSMが取れなかった交信（白抜き）も含めます。"
        "アンテナや設置場所を変えたら、変更前後で同じ局の値を比べてください。");
    ImGui::PopStyleColor();
}

void sync_tab(const nlohmann::json& usage,float dpi,UsageWindowState& s) {
    ImGui::AlignTextToFramePadding();ImGui::TextColored(color(MUTED),"SYNC — 通話の頭の同期バースト（CSMを運ぶ）を受けられたか");
    ImGui::SameLine(0,16*dpi);ImGui::TextColored(color(MUTED),"RANGE");ImGui::SameLine();s.sync_days=range_combo("##sync_range",s.sync_days,dpi);
    if(!usage.contains("sync"))return;
    const auto& sync=usage["sync"];
    ImGui::PushStyleColor(ImGuiCol_Text,color(CARD_TEXT));ImGui::TextWrapped("%s",str(sync,"summary").c_str());ImGui::PopStyleColor();
    const auto& rows=sync["rows"];const auto& kinds=sync["kinds"];
    const float note_h=ImGui::GetTextLineHeightWithSpacing()*5;
    const int ncol=3+static_cast<int>(kinds.size());
    if(ImGui::BeginTable("sync",ncol,ImGuiTableFlags_ScrollY|ImGuiTableFlags_RowBg|ImGuiTableFlags_BordersOuter|ImGuiTableFlags_BordersInnerV|
                         ImGuiTableFlags_Resizable|ImGuiTableFlags_Sortable|ImGuiTableFlags_SizingFixedFit,{0,-note_h})) {
        ImGui::TableSetupScrollFreeze(0,1);
        ImGui::TableSetupColumn("ch");ImGui::TableSetupColumn("周波数(MHz)");
        ImGui::TableSetupColumn("録音",ImGuiTableColumnFlags_DefaultSort|ImGuiTableColumnFlags_PreferSortDescending);
        for(const auto& k:kinds)ImGui::TableSetupColumn(k.get<std::string>().c_str());
        ImGui::TableHeadersRow();
        // Sort keys: label, frequency, count, then each kind's share.
        nlohmann::json keyed=nlohmann::json::array();
        for(const auto& r:rows){nlohmann::json k={r["label"],std::stod(r["frequency"].get<std::string>()),r["count"]};for(const auto& v:r["shares"])k.push_back(v);keyed.push_back(k);}
        for(int index:sorted_rows(keyed,{})) {
            const auto& r=rows[index];ImGui::TableNextRow();
            ImGui::TableNextColumn();ImGui::TextUnformatted(str(r,"label").c_str());
            ImGui::TableNextColumn();ImGui::TextUnformatted(str(r,"frequency").c_str());
            ImGui::TableNextColumn();ImGui::Text("%d",r.value("count",0));
            for(const auto& c:r["cells"]){ImGui::TableNextColumn();ImGui::TextUnformatted(c.get<std::string>().c_str());}
        }
        ImGui::EndTable();
    }
    ImGui::PushStyleColor(ImGuiCol_Text,color(0x8a6a44));
    ImGui::TextWrapped("CSMは通話の頭に送られる同期バースト（PICH）にだけ入っています。保存された録音ごとに、最初の音声の前に何を受けたかで分けます。"
        "CSM取得: 同期バーストを正しく読めた。CRC不合格: 同期バーストは受けたが誤りで読めなかった（電波の弱さ）。雑音のみ: 雑音を同期バーストと誤検出しただけ。"
        "同期バーストなし: 頭を受け損なったか、送られていない。「同期バーストなし」が多ければ通話の頭の検出、「CRC不合格」が多ければ受信感度に改善の余地があります。"
        "受信機がこの記録に対応した後（2026-10-20以降の更新）の録音だけが対象で、記録はデータ整理の「利用監視ログ」と一緒に消せます。");
    ImGui::PopStyleColor();
}
}  // namespace

void draw_usage_window(ControllerClient& client,const nlohmann::json& status,float dpi,UsageWindowState& s) {
    // Rows are sent only while the window is open, for its filter.
    const nlohmann::json request=s.open?nlohmann::json{{"action","usage_view"},{"open",true},{"filter",s.filter},{"tab",s.tab},
        {"range",s.range},{"sort",s.sort},{"active_only",s.active_only},{"days",s.q_days},{"group",s.q_group},{"metric",s.q_metric},
        {"search",std::string(s.q_search)},{"min_calls",s.q_min_calls},{"measured_only",s.q_measured_only},{"shared_axis",s.q_shared_axis},
        {"shared_level",s.q_shared_level},{"selected",s.q_selected.empty()?nlohmann::json(nullptr):nlohmann::json(s.q_selected)},
        {"sync_days",s.sync_days}}:nlohmann::json{{"action","usage_view"},{"open",false}};
    if(request!=s.sent){client.command(request);s.sent=request;}
    // The report dialog's period: the controller computes the dates and the summary while it is open.
    const nlohmann::json report=s.open&&s.report_open?nlohmann::json{{"action","usage_report"},{"preset",s.report_preset},
        {"first",std::string(s.report_first)},{"last",std::string(s.report_last)}}:nlohmann::json{{"action","usage_report"},{"open",false}};
    const bool complete=s.report_preset!="期間を指定"||(std::strlen(s.report_first)==10&&std::strlen(s.report_last)==10);
    if(report!=s.report_sent&&complete){client.command(report);s.report_sent=report;}
    if(!s.open||!status.contains("usage"))return;
    const auto& usage=status["usage"];const bool enabled=usage.value("enabled",true);
    const ImGuiViewport* view=ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(1280*dpi*.75f,view->WorkSize.x-20),std::min(760*dpi*.8f,view->WorkSize.y-20)},ImGuiCond_Appearing);
    ImGui::SetNextWindowPos({view->WorkPos.x+view->WorkSize.x*.5f,view->WorkPos.y+view->WorkSize.y*.5f},ImGuiCond_Appearing,{.5f,.5f});
    ImGui::PushFont(legacy_font(6),12.f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg,color(0x07060a));ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_TitleBg,color(0x110f14));ImGui::PushStyleColor(ImGuiCol_TitleBgActive,color(0x23180d));
    const ImGuiCol slots[]={ImGuiCol_Tab,ImGuiCol_TabHovered,ImGuiCol_TabSelected,ImGuiCol_TabSelectedOverline,ImGuiCol_TabDimmed,ImGuiCol_TabDimmedSelected,
                            ImGuiCol_Button,ImGuiCol_ButtonHovered,ImGuiCol_ButtonActive,ImGuiCol_TableHeaderBg,ImGuiCol_TableRowBgAlt,
                            ImGuiCol_Header,ImGuiCol_HeaderHovered,ImGuiCol_HeaderActive};
    const unsigned colors[]={0x120e0a,0x2b2116,0x1c140c,AMBER,0x120e0a,0x1c140c,ui::BUTTON,ui::BUTTON_HOVER,ui::BUTTON_ACTIVE,0x17110b,0x110d09,0x3a2810,0x2b2116,0x4a3018};
    for(int i=0;i<14;++i)ImGui::PushStyleColor(slots[i],color(colors[i]));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize,1.f);ImGui::PushStyleVar(ImGuiStyleVar_FramePadding,{6*dpi,2*dpi});
    if(ImGui::Begin("利用監視###usage_monitor",&s.open,ImGuiWindowFlags_NoCollapse|ImGuiWindowFlags_NoSavedSettings)) {
        // Header: counts (click = filter the log), notification options, on/off.
        const auto& counts=usage.contains("counts")?usage["counts"]:nlohmann::json::object();
        for(const auto& c:CHIPS) {
            const int value=std::string(c.key)=="live"?usage.value("live",0):counts.value(c.key,0);
            if(chip(c,value,s.filter==c.filter&&std::string(c.key)!="live",dpi))s.filter=c.filter;
            ImGui::SetItemTooltip(std::string(c.key)=="live"?"いま交信中の数です。クリックで一覧をすべての交信に戻します。":"クリックで、この判定の交信だけを一覧に出します。");
            ImGui::SameLine();
        }
        ImGui::BeginGroup();
        bool notify=usage.value("notify",true),on=enabled;
        if(fusion_checkbox("違反・未登録を通知",&notify,"許可と違う交信を検出したら、デスクトップ通知（通知音は音声設定に従う）を出します。"))
            client.command({{"action","usage"},{"notify",notify}});
        ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("同じ通知の間隔");ImGui::SameLine();
        int cooldown=s.cooldown>=0?s.cooldown:usage.value("cooldown",10);const int step=1,fast=10;
        ImGui::SetNextItemWidth(110*dpi);
        const bool changed=ImGui::InputScalar("##cooldown",ImGuiDataType_S32,&cooldown,&step,&fast,cooldown>0?"%d 分":"毎回");
        cooldown=std::clamp(cooldown,0,240);
        if(changed)s.cooldown=cooldown;
        if((changed&&!ImGui::IsItemActive())||ImGui::IsItemDeactivatedAfterEdit()){client.command({{"action","usage"},{"cooldown",cooldown}});s.cooldown=-1;}
        ImGui::SetItemTooltip("同じ無線機（CSM）が同じ理由で続けて違反・未登録になったとき、通知をこの間隔にまとめます。\n"
            "まとめた件数は次の通知に「ほか n件」と書きます。0（毎回）で交信ごとに通知します。");
        ImGui::SameLine(0,16*dpi);
        if(fusion_checkbox("監視を有効にする",&on,"オフにすると、許可の照合・混雑度の集計・通知・ログの記録をすべて止めます（負荷対策）。\n"
            "交信中の記録はその時点で終了してログに書きます。"))client.command({{"action","usage"},{"enabled",on}});
        ImGui::EndGroup();
        if(!enabled) {
            ImGui::PushStyleColor(ImGuiCol_Text,color(RED));
            ImGui::TextWrapped("MONITOR OFF — 利用監視は無効です。照合・混雑度の集計・通知・ログの記録を止めています。「監視を有効にする」で再開します。");
            ImGui::PopStyleColor();
        }
        auto tab_flags=[&s](int index){if(s.select_tab!=index)return ImGuiTabItemFlags_None;s.select_tab=-1;return ImGuiTabItemFlags_SetSelected;};
        if(ImGui::BeginTabBar("usage_tabs")) {
            if(ImGui::BeginTabItem("適合監視",nullptr,tab_flags(0))){s.tab="calls";calls_tab(client,usage,dpi,s);ImGui::EndTabItem();}
            if(ImGui::BeginTabItem("混雑度",nullptr,tab_flags(1))){s.tab="congestion";congestion_tab(usage,dpi,s);ImGui::EndTabItem();}
            if(ImGui::BeginTabItem("許可設定",nullptr,tab_flags(2)|(s.rules_dirty?ImGuiTabItemFlags_UnsavedDocument:0))) {
                s.tab="rules";rules_tab(client,usage,dpi,s);ImGui::EndTabItem();
            }
            if(ImGui::BeginTabItem("受信品質",nullptr,tab_flags(3))){s.tab="quality";quality_tab(usage,dpi,s);ImGui::EndTabItem();}
            if(ImGui::BeginTabItem("通話の頭",nullptr,tab_flags(4))){s.tab="sync";sync_tab(usage,dpi,s);ImGui::EndTabItem();}
            ImGui::EndTabBar();
        }
    }
    ImGui::End();
    ImGui::PopStyleVar(2);ImGui::PopStyleColor(18);ImGui::PopFont();
}
}  // namespace t98
