/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "console.hpp"
#include "renderer.hpp"
#include <map>
#include <algorithm>
#include <cstdio>
#include <cstring>
#include <cmath>
#include <set>
#include <string>
#include <vector>

namespace t98 {
namespace {
// control_console.py / channel_card.py / theme.py colours.
constexpr unsigned IDLE=0xff9a1f, LIVE=0x39ff88, STOP_RED=0xff3355, CARD_TEXT=0xf0b46e, CARD_BACKGROUND=0x07060a;
constexpr unsigned MUTED=0x9c8668, LINE=0x3a2c1c;

const char* label_end(const char* s){const char* p=std::strstr(s,"##");return p?p:s+std::strlen(s);}
ImU32 rgb(unsigned v,unsigned alpha=255){return IM_COL32((v>>16)&255,(v>>8)&255,v&255,alpha);}
std::string text(const nlohmann::json& j,const char* key){return j.contains(key)&&j[key].is_string()?j[key].get<std::string>():std::string();}

void hexagon(ImVec2 c,float r,ImVec2 out[6]){for(int i=0;i<6;++i){float a=60.f*i*3.14159265f/180.f;out[i]={c.x+r*std::cos(a),c.y+r*std::sin(a)};}}

// Text with a horizontal stretch (QFont::setStretch) and the neon halo of _glow().
void glow_text(ImDrawList* d,ImFont* font,float size,ImVec2 p,unsigned color,const char* s,float stretch,float radius) {
    auto emit=[&](ImVec2 o,ImU32 tint){int start=d->VtxBuffer.Size;d->AddText(font,size,{p.x+o.x,p.y+o.y},tint,s);
        if(stretch!=1)for(int v=start;v<d->VtxBuffer.Size;++v)d->VtxBuffer[v].pos.x=p.x+o.x+(d->VtxBuffer[v].pos.x-p.x-o.x)*stretch;};
    for(float r:{radius,radius*.5f})for(int k=0;k<12;++k){float a=k*6.2831853f/12;emit({std::cos(a)*r,std::sin(a)*r},rgb(color,r==radius?20:44));}
    emit({0,0},rgb(color));
}
// The Qt main window uses the application font, MS UI Gothic 9 pt (12 px); bold is synthesized.
ImFont* ui_font(){return legacy_font(6);}
int glyph_bytes(const char* s){unsigned char b=static_cast<unsigned char>(*s);return b<0x80?1:b>=0xf0?4:b>=0xe0?3:b>=0xc0?2:1;}
// Windows synthesizes bold for MS UI Gothic one px wider per glyph; Qt adds letter-spacing after each glyph.
float ui_text_width(float size,const char* s,const char* end=nullptr,bool bold=false,float tracking=0){
    if(!end)end=s+std::strlen(s);float w=0;
    for(const char* q=s;q<end;){const char* e=q+glyph_bytes(q);w+=ui_font()->CalcTextSizeA(size,10000,0,q,e).x+(bold?1.f:0.f)+tracking;q=e;}
    return w;
}
void ui_text(ImDrawList* d,float size,ImVec2 p,ImU32 color,const char* s,bool bold,float dpi,const char* end=nullptr,float tracking=0){
    (void)dpi;if(!end)end=s+std::strlen(s);float x=p.x;
    for(const char* q=s;q<end;){const char* e=q+glyph_bytes(q);d->AddText(ui_font(),size,{x,p.y},color,q,e);
        if(bold)d->AddText(ui_font(),size,{x+1,p.y},color,q,e);
        x+=ui_font()->CalcTextSizeA(size,10000,0,q,e).x+(bold?1.f:0.f)+tracking;q=e;}
}
float stretched_width(ImFont* font,float size,const char* s,float stretch){return font->CalcTextSizeA(size,10000,0,s).x*stretch;}

struct ButtonLook { unsigned text,border; float border_width,pad_x,pad_y,size; ImU32 bg,bg_hover; bool bold; float tracking; };
// QPushButton rules of CONSOLE_STYLE.
const ButtonLook PLAIN{CARD_TEXT,ui::BUTTON_BORDER,1,12,5,0,rgb(ui::BUTTON),rgb(ui::BUTTON_HOVER),false};
const ButtonLook START{LIVE,LIVE,2,22,7,15,rgb(LIVE,20),rgb(LIVE,51),true,1};          // letter-spacing: 1px
const ButtonLook STOP{STOP_RED,STOP_RED,2,22,7,15,rgb(STOP_RED,20),rgb(STOP_RED,51),true,1};

ImVec2 button_size(const char* label,const ButtonLook& look,float dpi) {
    float size=look.size?look.size*dpi:ImGui::GetFontSize();
    ImVec2 t=ui_font()->CalcTextSizeA(size,10000,0,label,label_end(label));
    t.x=ui_text_width(size,label,label_end(label),look.bold,look.tracking);
    return {t.x+(look.pad_x+look.border_width)*2*dpi,t.y+(look.pad_y+look.border_width)*2*dpi};
}
bool console_button(const char* label,const ButtonLook& look,bool enabled,float dpi,const char* tip,bool checked=false) {
    ImVec2 size=button_size(label,look,dpi),p=ImGui::GetCursorScreenPos();
    ImGui::BeginDisabled(!enabled);bool pressed=ImGui::InvisibleButton(label,size);ImGui::EndDisabled();
    bool hover=enabled&&ImGui::IsItemHovered(),down=enabled&&ImGui::IsItemActive();
    if(tip&&*tip)ImGui::SetItemTooltip("%s",tip);
    auto* d=ImGui::GetWindowDrawList();ImVec2 q{p.x+size.x,p.y+size.y};
    unsigned ink=look.text,border=look.border;ImU32 bg=hover?look.bg_hover:look.bg;
    if(&look==&PLAIN&&hover){ink=0xffd9a6;border=IDLE;}
    if(&look==&PLAIN&&(down||checked))bg=rgb(checked?ui::BUTTON_SELECTED:ui::BUTTON_ACTIVE);
    if(!enabled){ink=&look==&PLAIN?0x5a4630:0x4a3d2c;border=0x2e2318;if(&look!=&PLAIN)bg=0;}
    d->AddRectFilled(p,q,bg,3*dpi);d->AddRect(p,q,rgb(border),3*dpi,0,look.border_width*dpi);
    float fs=look.size?look.size*dpi:ImGui::GetFontSize();
    const char* end=label_end(label);ImVec2 t=ui_font()->CalcTextSizeA(fs,10000,0,label,end);
    t.x=ui_text_width(fs,label,end,look.bold,look.tracking);
    ui_text(d,fs,{p.x+(size.x-t.x)*.5f,p.y+(size.y-t.y)*.5f},rgb(ink),label,look.bold,dpi,end,look.tracking);
    return pressed&&enabled;
}
// The 設定 QToolButton: arrow icon (24 px slot at 144 dpi) at the left padding, the text after it,
// and the remaining width (measured 103 px with the 18 px font) on the right.
float arrow_button_width(const char* label){return ui_text_width(ImGui::GetFontSize(),label)+ImGui::GetFontSize()*4/3+17+(PLAIN.pad_x+PLAIN.border_width)*2;}
bool arrow_button(const char* label,bool open,float height,float dpi,const char* tip) {
    const float icon=ImGui::GetFontSize()*4/3;
    ImVec2 size{arrow_button_width(label),height},p=ImGui::GetCursorScreenPos();
    bool pressed=ImGui::InvisibleButton(label,size),hover=ImGui::IsItemHovered(),down=ImGui::IsItemActive();
    if(tip&&*tip)ImGui::SetItemTooltip("%s",tip);
    auto* d=ImGui::GetWindowDrawList();ImVec2 q{p.x+size.x,p.y+size.y};
    unsigned ink=hover?0xffd9a6:PLAIN.text,border=hover?IDLE:PLAIN.border;
    d->AddRectFilled(p,q,down||open?rgb(ui::BUTTON_SELECTED):hover?PLAIN.bg_hover:PLAIN.bg,3*dpi);d->AddRect(p,q,rgb(border),3*dpi,0,PLAIN.border_width*dpi);
    float x=p.x+(PLAIN.pad_x+PLAIN.border_width)*dpi,cy=p.y+size.y*.5f,a=icon*.21f;ImVec2 c{x+icon*.5f,cy};
    if(open)d->AddTriangleFilled({c.x-a,c.y-a*.55f},{c.x+a,c.y-a*.55f},{c.x,c.y+a*.55f},rgb(ink));
    else d->AddTriangleFilled({c.x-a*.55f,c.y-a},{c.x-a*.55f,c.y+a},{c.x+a*.55f,c.y},rgb(ink));
    ui_text(d,ImGui::GetFontSize(),{x+icon+3*dpi,cy-ImGui::GetFontSize()*.5f},rgb(ink),label,false,dpi);
    return pressed;
}
void rule(float dpi,float height) {
    ImVec2 p=ImGui::GetCursorScreenPos();ImGui::Dummy({1*dpi,height});
    ImGui::GetWindowDrawList()->AddLine({p.x,p.y},{p.x,p.y+height},rgb(LINE),1*dpi);
}
void caption(const char* s,float dpi) {
    // QLabel#consoleCaption: Consolas 10px bold, letter-spacing 2px.
    ImFont* font=legacy_font(4);float fs=10*dpi,x=0;ImVec2 p=ImGui::GetCursorScreenPos();
    for(const char* c=s;*c;++c){char ch[2]={*c,0};x+=font->CalcTextSizeA(fs,100,0,ch).x+2*dpi;}
    float h=ImGui::GetFrameHeight();ImGui::Dummy({x,h});x=0;
    for(const char* c=s;*c;++c){char ch[2]={*c,0};ImGui::GetWindowDrawList()->AddText(font,fs,{p.x+x,p.y+(h-fs)*.5f},rgb(0xb98a52),ch);x+=font->CalcTextSizeA(fs,100,0,ch).x+2*dpi;}
}
// QSlider rules of CONSOLE_STYLE: 4px groove, orange sub-page, 10px handle.
bool neon_slider(const char* id,int* value,int lo,int hi,float width,bool enabled,float dpi,int ticks,const char* tip) {
    float h=std::max(ImGui::GetFrameHeight(),(ticks?26.f:20.f)*dpi);ImVec2 p=ImGui::GetCursorScreenPos();
    ImGui::BeginDisabled(!enabled);ImGui::InvisibleButton(id,{width,h});ImGui::EndDisabled();
    if(tip)ImGui::SetItemTooltip("%s",tip);
    const float handle=10*dpi,cy=p.y+(ticks?9.f*dpi+2*dpi:h*.5f),left=p.x+handle*.5f,span=std::max(1.f,width-handle);
    bool changed=false;
    if(enabled&&ImGui::IsItemActive()){int v=lo+static_cast<int>(std::lround(std::clamp((ImGui::GetIO().MousePos.x-left)/span,0.f,1.f)*(hi-lo)));
        if(v!=*value){*value=v;changed=true;}}
    if(enabled&&ImGui::IsItemFocused()){int step=0;if(ImGui::IsKeyPressed(ImGuiKey_LeftArrow))step=-1;if(ImGui::IsKeyPressed(ImGuiKey_RightArrow))step=1;
        if(ImGui::IsKeyPressed(ImGuiKey_PageDown))step=-10;if(ImGui::IsKeyPressed(ImGuiKey_PageUp))step=10;
        if(step){*value=std::clamp(*value+step,lo,hi);changed=true;}}
    float x=left+span*(*value-lo)/static_cast<float>(hi-lo);auto* d=ImGui::GetWindowDrawList();
    unsigned accent=enabled?IDLE:0x5a4630;
    d->AddRectFilled({p.x,cy-2*dpi},{p.x+width,cy+2*dpi},rgb(0x2a2018),2*dpi);
    d->AddRectFilled({p.x,cy-2*dpi},{x,cy+2*dpi},rgb(accent),2*dpi);
    d->AddRectFilled({x-handle*.5f,cy-9*dpi},{x+handle*.5f,cy+9*dpi},rgb(accent),2*dpi);
    d->AddRect({x-handle*.5f,cy-9*dpi},{x+handle*.5f,cy+9*dpi},rgb(enabled?0xffd9a6:0x5a4630),2*dpi);
    if(ticks)for(int t=lo;t<=hi;t+=ticks){float tx=left+span*(t-lo)/static_cast<float>(hi-lo);d->AddLine({tx,cy+11*dpi},{tx,cy+15*dpi},rgb(MUTED),1*dpi);}
    return changed;
}
// A box bound to a value the controller reports: the status answers a click a moment later (a request left to the follower takes a few
// hundred ms), and until then the box would show the old value again and flicker. So a clicked value is kept for up to 2 s, or until the
// status agrees with it.
static std::map<ImGuiID,std::pair<bool,double>> clicked_values;
static void keep_clicked_value(ImGuiID id,bool* value) {
    const auto held=clicked_values.find(id);
    if(held==clicked_values.end())return;
    if(*value==held->second.first||ImGui::GetTime()>=held->second.second)clicked_values.erase(held);else *value=held->second.first;
}
static void remember_clicked_value(ImGuiID id,bool value) { clicked_values[id]={value,ImGui::GetTime()+2.}; }
// QCheckBox rules of CONSOLE_STYLE: 13px orange-outlined indicator, 6px spacing.
bool neon_checkbox(const char* label,bool* value,bool enabled,float dpi,const char* tip) {
    const char* end=label_end(label);ImVec2 t=ImGui::CalcTextSize(label,end);
    const ImGuiID id=ImGui::GetID(label);keep_clicked_value(id,value);
    float box=13*dpi,h=std::max(ImGui::GetFrameHeight(),box);ImVec2 p=ImGui::GetCursorScreenPos();
    ImGui::BeginDisabled(!enabled);bool pressed=ImGui::InvisibleButton(label,{box+6*dpi+t.x,h});ImGui::EndDisabled();
    if(tip)ImGui::SetItemTooltip("%s",tip);
    if(pressed&&enabled){*value=!*value;remember_clicked_value(id,*value);}
    auto* d=ImGui::GetWindowDrawList();ImVec2 b{p.x,p.y+(h-box)*.5f};unsigned accent=enabled?IDLE:0x5a4630;
    d->AddRectFilled(b,{b.x+box,b.y+box},*value?rgb(accent):rgb(0x120e0a));d->AddRect(b,{b.x+box,b.y+box},rgb(accent),0,0,1*dpi);
    d->AddText({p.x+box+6*dpi,p.y+(h-t.y)*.5f},rgb(enabled?CARD_TEXT:0x5e4f3e),label,end);
    return pressed&&enabled;
}
}  // namespace
// A visible square outline when unchecked, and an amber fill/check mark when selected.
bool fusion_checkbox(const char* label,bool* value,const char* tip) {
    const float dpi=ImGui::GetStyle().FontScaleDpi;
    const char* end=label_end(label);const ImVec2 t=ImGui::CalcTextSize(label,end);
    const ImGuiID id=ImGui::GetID(label);keep_clicked_value(id,value);
    const float box=std::round(14*dpi),gap=6*dpi,h=std::max(ImGui::GetFrameHeight(),box);
    const ImVec2 p=ImGui::GetCursorScreenPos();
    const bool pressed=ImGui::InvisibleButton(label,{box+(t.x>0?gap+t.x:0),h});
    const bool enabled=!(ImGui::GetItemFlags()&ImGuiItemFlags_Disabled);   // BeginDisabled() around the call
    if(tip)ImGui::SetItemTooltip("%s",tip);
    if(pressed){*value=!*value;remember_clicked_value(id,*value);}
    auto* d=ImGui::GetWindowDrawList();
    const ImVec2 b{std::round(p.x),std::round(p.y+(h-box)*.5f)},e{b.x+box,b.y+box};
    d->AddRectFilled(b,e,rgb(enabled&&*value?ui::BUTTON_SELECTED:ui::FIELD));
    d->AddRect(b,e,rgb(!enabled?0x49433b:ImGui::IsItemHovered()?0xffc078:*value?ui::BUTTON_BORDER:ui::FIELD_BORDER),1.f,ImDrawFlags_None,1.f);
    if(enabled&&ImGui::IsItemFocused())d->AddRect({b.x-2,b.y-2},{e.x+2,e.y+2},rgb(0xffd399),2.f);
    if(*value) {
        // QFusionStyle::drawPrimitive(PE_IndicatorCheckBox) check mark path.
        const float pad=1+box*.13f;const ImVec2 o{b.x-.8f*dpi,b.y+.5f*dpi};
        const ImVec2 mark[]={{o.x+pad+box*.11f,o.y+box*.47f},{o.x+box*.5f,o.y+box-pad},{o.x+box-pad,o.y+pad}};
        d->AddPolyline(mark,3,rgb(enabled?0xffedcf:0x776a59),ImDrawFlags_None,1.5f*dpi);
    }
    if(t.x>0)d->AddText({b.x+box+gap,p.y+(h-t.y)*.5f},rgb(enabled?0xead9bf:0x5e4f3e),label,end);
    return pressed;
}
namespace {
void label_text(const char* s,unsigned color) {
    ImGui::AlignTextToFramePadding();ImGui::PushStyleColor(ImGuiCol_Text,ImGui::ColorConvertU32ToFloat4(rgb(color)));ImGui::TextUnformatted(s);ImGui::PopStyleColor();
}
const char* session_label(const std::string& state) {
    if(state=="running")return "受信中";if(state=="stopped")return "停止中";if(state=="starting")return "起動中…";
    if(state=="stopping")return "停止処理中…";if(state=="connecting")return "接続中…";return "切断";
}
float spacing(float dpi){return 10*dpi;}
} // namespace

static void draw_console_body(ControllerClient& client,const nlohmann::json& status,float text_dpi,ConsoleState& s) {
    (void)text_dpi;
    const float dpi=1.f;                       // Qt px (measured: panel 108 px high at 150 % with an 18 px font)
    const float app_text=ImGui::GetFontSize(); // MS UI Gothic 9 pt
    const std::string state=status.value("state","connecting");
    const bool stopped=state=="stopped",running=state=="running",live=running;
    if(state!=s.last_state){if(state=="running"&&(s.last_state=="starting"||s.last_state=="stopped"))s.settings_open=false;s.last_state=state;}   // Qt folds the panel on start
    if((status!=s.applied||s.voice_output_pending_until>0)&&!ImGui::IsAnyItemActive()) {
        s.squelch=static_cast<int>(std::lround(status.value("squelch",-50.)));s.volume=status.value("volume",100);
        const bool voice_output=status.value("voice_output",true);
        if(voice_output==s.voice_output||ImGui::GetTime()>=s.voice_output_pending_until||!text(status,"error").empty()) {
            s.voice_output=voice_output;s.voice_output_pending_until=0;
        }
        s.gain=static_cast<int>(std::lround(ui::held_or("console:gain",status.value("gain",30.))));   // a value just sent stays until the status shows it
        s.auto_gain=status.value("auto_gain",true);s.hardware_agc=status.value("hardware_agc",true);s.applied=status;
    }
    auto* d=ImGui::GetWindowDrawList();d->ChannelsSplit(2);d->ChannelsSetCurrent(1);
    const ImVec2 origin=ImGui::GetCursorScreenPos();const float width=ImGui::GetContentRegionAvail().x;
    ImGui::SetCursorScreenPos({origin.x+18*dpi,origin.y+20*dpi});
    ImGui::BeginGroup();ImGui::PushStyleVar(ImGuiStyleVar_ItemSpacing,{spacing(dpi),10*dpi});
    // Row 1 is as tall as the 設定 tool button (arrow icon + text): 39 px with the 18 px font.
    const float inner_right=origin.x+width-18*dpi,row_h=std::max(button_size("▶  受信開始",START,dpi).y,app_text+21);

    // Row 1: lamp, session state, run buttons, band, patrol; tools on the right.
    // Every item is centred on the row from its top, as the Qt QHBoxLayout does.
    const float top=ImGui::GetCursorScreenPos().y;float row_top=top;
    float x=origin.x+18*dpi;
    auto place=[&](float item_h){ImGui::SetCursorScreenPos({x,row_top+(row_h-item_h)*.5f});};
    auto next=[&](float gap){x=ImGui::GetItemRectMax().x+gap;};
    place(row_h);ImVec2 lamp=ImGui::GetCursorScreenPos();ImGui::Dummy({34*dpi,row_h});next(spacing(dpi));
    {ImVec2 c{lamp.x+17*dpi,lamp.y+row_h*.5f},h[6];hexagon(c,13*dpi,h);unsigned color=live?LIVE:IDLE;
     if(live){d->AddPolyline(h,6,rgb(color,40),ImDrawFlags_Closed,8*dpi);d->AddPolyline(h,6,rgb(color,110),ImDrawFlags_Closed,4*dpi);d->AddConvexPolyFilled(h,6,rgb(color));}
     d->AddPolyline(h,6,rgb(color),ImDrawFlags_Closed,2*dpi);}
    {const char* label=session_label(state);ImFont* font=legacy_font(1);float fs=24*dpi,w=std::max(96*dpi,stretched_width(font,fs,label,.8f));
     place(row_h);ImVec2 p=ImGui::GetCursorScreenPos();ImGui::Dummy({w,row_h});glow_text(d,font,fs,{p.x,p.y+(row_h-fs)*.5f},live?LIVE:IDLE,label,.8f,4*dpi);}
    next(6*dpi+spacing(dpi));place(row_h);rule(dpi,row_h);next(6*dpi+spacing(dpi));
    place(button_size("▶  受信開始",START,dpi).y);
    {// As RemoteRFWindow: the start button names what it starts in the chosen RF mode.
     const std::string rf_mode=status.contains("rf")&&status["rf"].is_object()?status["rf"].value("mode","local"):"local";
     const char* start_label=rf_mode=="server"?"▶  配信開始":rf_mode=="client"?"▶  接続・受信開始":"▶  受信開始";
     const char* start_tip=rf_mode=="server"?"選択中のプロファイルでSDRを開き、RFデータを配信します。":
         rf_mode=="client"?"RFデータ配信サーバに接続し、受け取ったデータを復号・再生・録音します。":
         "選択中のプロファイルでSDRを開き、全チャンネルの受信・復号・音声再生・録音を始めます。";
     if(console_button(start_label,START,stopped,dpi,start_tip))client.command({{"action","start"}});}
    next(spacing(dpi));
    const bool can_stop=running||(state=="stopping"&&!text(status,"error").empty());
    place(button_size("■  停止",STOP,dpi).y);
    if(console_button("■  停止",STOP,can_stop,dpi,"受信を止めてSDRを解放します。録音中のデータは書き込んでから終了します。"))client.command({{"action","stop"}});
    next(spacing(dpi));
    {std::string band=text(status,"band"),name="帯域を選択";
     if(status.contains("bands"))for(const auto& b:status["bands"])if(b.value("key","")==band)name=b.value("name","");
     // QComboBox under the dark Fusion palette: #18161b field, thin dark outline, sized to the longest entry.
     float longest=ImGui::CalcTextSize("帯域を選択").x;
     if(status.contains("bands"))for(const auto& b:status["bands"])longest=std::max(longest,ImGui::CalcTextSize(b.value("name","").c_str()).x);
     ImGui::PushStyleVar(ImGuiStyleVar_FramePadding,{6.f,std::max(0.f,(26-app_text)*.5f)});
     ImGui::PushStyleVar(ImGuiStyleVar_FrameBorderSize,1.f);ImGui::PushStyleVar(ImGuiStyleVar_FrameRounding,2.f);
     const ImGuiCol slots[]={ImGuiCol_FrameBg,ImGuiCol_FrameBgHovered,ImGuiCol_FrameBgActive,ImGuiCol_Button,ImGuiCol_ButtonHovered,ImGuiCol_ButtonActive,ImGuiCol_Border};
     const unsigned colors[]={ui::FIELD,ui::FIELD_HOVER,ui::FIELD_ACTIVE,ui::BUTTON,ui::BUTTON_HOVER,ui::BUTTON_ACTIVE,ui::FIELD_BORDER};
     for(int i=0;i<7;++i)ImGui::PushStyleColor(slots[i],ui::color(colors[i]));
     place(ImGui::GetFrameHeight());
     ImGui::SetNextItemWidth(longest+ImGui::GetFrameHeight()+24);ImGui::BeginDisabled(!stopped&&!running);
     const bool band_open=ImGui::BeginCombo("##band",name.c_str());
     ImGui::PopStyleColor(7);ImGui::PopStyleVar(3);
     if(band_open) {
        if(status.contains("bands"))for(const auto& b:status["bands"])if(ImGui::Selectable(b.value("name","").c_str(),b.value("key","")==band))client.command({{"action","band"},{"value",b["key"]}});
        ImGui::Separator();if(ImGui::Selectable("帯域の追加・編集…"))s.bands.open=true;
        ImGui::SetItemTooltip("%s","ユーザー定義の帯域（開始周波数・ch数・ch名）を追加・編集・複製・削除します。");
        ImGui::EndCombo();
     }
     ImGui::EndDisabled();
     ImGui::SetItemTooltip("%s","受信する帯域を選びます（どれもデジタル簡易無線 STD-T98）。\n"
        "465/468MHz の中継用はペア波で、どちらが中継機の送信側かは局によって異なります。\n"
        "受信中に切り替えると、受信を続けたまま同調し直します（ほぼ途切れません）。\n"
        "サンプルレートなどが異なるプロファイル設定との切り替えでは、\n"
        "受信を止めて開き直します（数秒途切れます）。");}
    next(spacing(dpi));
    {bool patrol=status.value("patrol",false);place(ImGui::GetFrameHeight());
     if(s.patrol_pending_until>0){   // the status lags the click: keep showing what was asked, or the box flickers back and forth
        if(patrol==s.patrol_wanted||ImGui::GetTime()>=s.patrol_pending_until||!text(status,"error").empty())s.patrol_pending_until=0;else patrol=s.patrol_wanted;}
     if(neon_checkbox("巡回",&patrol,stopped||running,dpi,"オンにすると、選んだ帯域を順に受信します（交信中はとどまります）。\n"
        "受信中にもオン・オフできます。帯域と時間は右の「…」で設定します。"))
        {client.command({{"action","patrol"},{"value",patrol}});s.patrol_wanted=patrol;s.patrol_pending_until=ImGui::GetTime()+3.;}
     next(spacing(dpi));place(button_size("…",PLAIN,dpi).y);
     if(console_button("…",PLAIN,true,dpi,"巡回の設定（巡回する帯域・1帯域の受信時間など）",s.patrol.open))s.patrol.open=!s.patrol.open;
     next(spacing(dpi));}
    {struct Tool{const char* label;const char* tip;};
     const Tool tools[]={{"利用監視…","貸し出した無線機が許可どおり（CSM・ユーザコード・秘話番号・ch・秘話ON/OFF）に\n使われているかと、chごとの混雑度を表示します。"},
        {"記録確認…","保存した録音を試聴するツールを開きます。\nシーク、鍵を指定しての秘話の聞き直し、再デコード、WAV保存ができます。"},
        {"Web記録確認…","ブラウザー向け記録確認サーバーの起動・停止と状態を表示します。"},
        {"データ整理…","録音・DQPSKデータ・利用監視ログを日付と種類で選んでごみ箱へ移します。\n古いものや容量の上限を超えた分の自動削除も設定できます。"},
        {"ゲインの動き…","入力レベル・ゲイン・自動調整の判断を、直近10分のグラフで表示します。"},
        {"音声設定…","音量の自動調整、音切れの補間、自動録音、チャンネルごとの除外・優先・通知などを設定します。"},
        {"テスト・解析…","ゲイン比較・アイパターン・受信信号の記録・録音やデータの解析・無線機の試験を開きます。"}};
     float group=0;for(const auto& t:tools)group+=button_size(t.label,PLAIN,dpi).x+spacing(dpi);
     group+=1*dpi+spacing(dpi)+arrow_button_width("設定");
     // addStretch(1) before the tools. Scaled for DPI, a narrow window wraps them
     // right-aligned below instead of clipping (Qt grows the minimum window width).
     // Qt's minimum width is the exact sum, so allow sub-pixel text-width rounding before wrapping.
     if(x>inner_right-group+1)row_top+=row_h+10*dpi;
     x=row_top==top?std::max(x,inner_right-group):std::max(origin.x+18*dpi,inner_right-group);
     for(const auto& t:tools) {
         if(x+button_size(t.label,PLAIN,dpi).x>inner_right){row_top+=row_h+10*dpi;x=origin.x+18*dpi;}
         place(button_size(t.label,PLAIN,dpi).y);
         const std::string label=t.label;
         const std::string tip=label=="音声設定…"?std::string(t.tip)+"\n受信中の変更も約0.5秒で反映します。":std::string(t.tip);
         if(console_button(t.label,PLAIN,true,dpi,tip.c_str(),(label=="音声設定…"&&s.audio.open)||(label=="利用監視…"&&s.usage.open)||(label=="データ整理…"&&s.cleanup.open)||(label=="ゲインの動き…"&&s.gain_monitor.open)||(label=="テスト・解析…"&&s.tools_open)||(label=="Web記録確認…"&&s.web_open))) {
             if(label=="音声設定…")s.audio.open=!s.audio.open;
             else if(label=="利用監視…")s.usage.open=!s.usage.open;
             else if(label=="データ整理…")s.cleanup.open=!s.cleanup.open;
             else if(label=="ゲインの動き…")s.gain_monitor.open=!s.gain_monitor.open;
             else if(label=="記録確認…")client.command({{"action","key_tool"}});
             else if(label=="Web記録確認…")s.web_open=!s.web_open;
             else if(label=="テスト・解析…")s.tools_open=!s.tools_open;
         }
         next(spacing(dpi));
     }
     if(x+1*dpi+spacing(dpi)+arrow_button_width("設定")>inner_right){row_top+=row_h+10*dpi;x=origin.x+18*dpi;}
     place(row_h);rule(dpi,row_h);next(spacing(dpi));place(row_h);
     if(arrow_button("設定",s.settings_open,row_h,dpi,"設定パネルの表示・非表示を切り替えます。受信を始めると自動で畳みます。"))s.settings_open=!s.settings_open;}

    // Row 2: squelch and live volume, usable while receiving.
    const bool controls=stopped||running;
    const float row2=ImGui::GetFrameHeight(),top2=row_top+row_h+10*dpi;
    x=origin.x+18*dpi;
    auto place2=[&](float item_h){ImGui::SetCursorScreenPos({x,top2+(row2-item_h)*.5f});};
    place2(ImGui::GetFrameHeight());caption("SQUELCH",dpi);next(spacing(dpi));
    const char* voice="受信音声を再生";
    const float voice_w=13*dpi+6*dpi+ImGui::CalcTextSize(voice).x,label_w=ImGui::CalcTextSize("再生音量").x;
    const float shared=inner_right-x-spacing(dpi)-86*dpi-2*(8*dpi+spacing(dpi))-1*dpi;
    // Both stretch 1: equal halves, the volume control (label, slider, value, checkbox) capped at 700 px.
    const float volume_block=std::min(shared*.5f,700*dpi),squelch_w=std::max(60*dpi,shared-volume_block);
    const float volume_slider=std::max(60*dpi,volume_block-label_w-52*dpi-voice_w-3*8*dpi);
    place2(20*dpi);
    const int stored_squelch=static_cast<int>(std::lround(status.value("squelch",-50.)));
    bool keyed=neon_slider("##squelch",&s.squelch,-100,0,squelch_w,controls,dpi,0,
        "この強さ（dB）を超える電波が来たチャンネルだけを復調します。\n下げるほど弱い局も拾えますが、雑音を交信と取り違えやすくなり、CPU負荷も増えます。\n"
        "-100 にすると全チャンネルが常に開きます。受信中も変更できます。\n動かした値はそのまま保存し、次回の開始値になります。")&&!ImGui::IsItemActive();
    if((keyed||ImGui::IsItemDeactivated())&&s.squelch!=stored_squelch)client.command({{"action","squelch"},{"value",s.squelch}});
    next(spacing(dpi));
    {char readout[16];std::snprintf(readout,sizeof(readout),"%d dB",s.squelch);ImFont* font=legacy_font(4);float fs=20*dpi,w=86*dpi;
     place2(row2);ImVec2 p=ImGui::GetCursorScreenPos();ImGui::Dummy({w,row2});float tw=font->CalcTextSizeA(fs,1000,0,readout).x;
     d->AddText(font,fs,{p.x+w-tw,p.y+(row2-fs)*.5f},rgb(IDLE),readout);}
    next(8*dpi+spacing(dpi));place2(row2);rule(dpi,row2);next(8*dpi+spacing(dpi));
    place2(ImGui::GetFrameHeight());label_text("再生音量",CARD_TEXT);next(8*dpi);
    place2(row2);
    keyed=neon_slider("##volume",&s.volume,0,200,volume_slider,controls,dpi,0,"リアルタイム再生の音量。0%：消音、100%：標準、200%：2倍。受信中にも変更できます。")&&!ImGui::IsItemActive();
    if((keyed||ImGui::IsItemDeactivated())&&s.volume!=status.value("volume",100))client.command({{"action","volume"},{"value",s.volume}});
    next(8*dpi);
    {char v[16];std::snprintf(v,sizeof(v),"%d %%",s.volume);float tw=ImGui::CalcTextSize(v).x;
     x+=52*dpi-tw;place2(ImGui::GetFrameHeight());label_text(v,CARD_TEXT);next(8*dpi);}
    place2(ImGui::GetFrameHeight());
    if(neon_checkbox(voice,&s.voice_output,controls,dpi,"オフにするとスピーカーへの再生だけを止めます。受信・録音・秘話鍵探索・通知は続けます。受信中も切り替えられます。"))
        {s.voice_output_pending_until=ImGui::GetTime()+3.;
         s.applied=nlohmann::json();
         client.command({{"action","voice_output"},{"value",s.voice_output}});}
    ImGui::SetCursorScreenPos({origin.x+18*dpi,top2});ImGui::Dummy({1,row2});
    ImGui::PopStyleVar();ImGui::EndGroup();
    const float bottom=ImGui::GetItemRectMax().y+12*dpi;

    // ConsolePanel.paintEvent: chamfered outline, rear honeycomb, halo, COMMAND tab.
    d->ChannelsSetCurrent(0);
    {const float c=14*dpi,x0=origin.x,y0=origin.y,x1=origin.x+width-1,y1=bottom-1;unsigned accent=live?LIVE:IDLE;
     ImVec2 outline[6]={{x0+c,y0+1},{x1-1,y0+1},{x1-1,y1-c},{x1-c,y1-1},{x0+1,y1-1},{x0+1,y0+c}};
     d->AddConvexPolyFilled(outline,6,rgb(CARD_BACKGROUND));
     d->PushClipRect({x0+(x1-x0)*.62f,y0+c},{x1-1,y1-c},true);
     const float r=12*dpi,dx=r*1.5f,dy=r*std::sqrt(3.f);
     for(int col=0;col<static_cast<int>((x1-x0)/dx)+2;++col)for(int row=0;row<static_cast<int>((y1-y0)/dy)+2;++row){
        ImVec2 h[6];hexagon({x0+col*dx,y0+row*dy+(col%2?dy*.5f:0)},r-1.5f*dpi,h);d->AddPolyline(h,6,rgb(accent,22),ImDrawFlags_Closed,1*dpi);}
     d->PopClipRect();
     d->AddPolyline(outline,6,rgb(accent,26),ImDrawFlags_Closed,7*dpi);d->AddPolyline(outline,6,rgb(accent,60),ImDrawFlags_Closed,4*dpi);
     d->AddPolyline(outline,6,rgb(accent),ImDrawFlags_Closed,1.6f*dpi);
     ImVec2 tab[4]={{x0+c+4*dpi,y0},{x0+c+92*dpi,y0},{x0+c+84*dpi,y0+13*dpi},{x0+c+4*dpi,y0+13*dpi}};d->AddConvexPolyFilled(tab,4,rgb(accent));
     float tx=x0+c+10*dpi;for(const char* q="COMMAND";*q;++q){char ch[2]={*q,0};d->AddText(legacy_font(4),10*dpi,{tx,y0+1.5f*dpi},rgb(CARD_BACKGROUND),ch);tx+=legacy_font(4)->CalcTextSizeA(10*dpi,100,0,ch).x+2*dpi;}
     d->AddRectFilled({x1-c-26*dpi,y1-4*dpi},{x1-c-6*dpi,y1-1*dpi},rgb(accent));}
    d->ChannelsMerge();
    ImGui::SetCursorScreenPos({origin.x,bottom});ImGui::Dummy({width,0});
    const std::string error=text(status,"error");
    if(!error.empty()){ImGui::PushStyleColor(ImGuiCol_Text,ImGui::ColorConvertU32ToFloat4(rgb(0xff5c77)));ImGui::TextWrapped("%s",error.c_str());ImGui::PopStyleColor();}
    if(running&&!status.value("has_data",false))label_text("受信データを待っています…",MUTED);
}

void draw_gain_controls(ControllerClient& client,const nlohmann::json& status,float dpi,ConsoleState& s) {
    const std::string state=text(status,"state");
    const bool editable=state=="stopped"||state=="running",hackrf=text(status,"driver")=="hackrf";
    label_text("ゲイン",0xead9bf);ImGui::SameLine();
    ImGui::BeginDisabled(!editable);
    bool changed=fusion_checkbox("自動調整",&s.auto_gain,"ゲインを自動で調整します。やり方は右の「方式」で選びます。\nオン・オフはそのまま保存し、次回の開始値になります。");
    ImGui::SameLine();int mode=s.hardware_agc?0:1;const char* modes[]={"受信機のAGC","ソフト自動調整"};
    ImGui::SetNextItemWidth(150*dpi);
    if(ImGui::Combo("##agc_mode",&mode,modes,2)){s.hardware_agc=mode==0;changed=true;}
    ImGui::SetItemTooltip("自動調整のやり方です。\n受信機のAGC：チューナ内蔵のAGCに任せます（RTL-SDRの従来の動作）。\n"
        "ソフト自動調整：このアプリが毎秒入力レベルを測って決めます。");
    ImGui::SameLine();ImGui::SetNextItemWidth(110*dpi);
    const int top=hackrf?113:100;
    if(ImGui::InputInt("##gain",&s.gain,1,10)){s.gain=std::clamp(s.gain,0,top);if(!ImGui::IsItemActive())changed=true;}   // +/- buttons
    if(ImGui::IsItemDeactivatedAfterEdit())changed=true;
    ImGui::SetItemTooltip("受信感度（dB）。上げると弱い電波を拾えますが、強い電波で歪みやすくなります。\n「自動調整」がオフのときに使います。");
    ImGui::SameLine();label_text("dB",0xead9bf);
    ImGui::EndDisabled();
    ImGui::SameLine();label_text("変更は保存します",MUTED);
    ImGui::SetItemTooltip("ゲインの設定（自動調整のオン・オフ、手動の値）は、変えるたびに保存し、\n次回の開始値になります。");
    if(changed){ui::hold_sent("console:gain",s.gain);client.command({{"action","gain"},{"value",s.gain},{"auto",s.auto_gain},{"hardware_agc",s.hardware_agc}});}
    // ソフト自動調整の詳細 (app-wide); goes live through set_auto_gain_options. HackRF has neither option.
    if(!hackrf) {
        ImGui::BeginDisabled(!(editable&&s.auto_gain&&!s.hardware_agc));
        label_text("ソフト自動調整：",0xead9bf);ImGui::SameLine();
        bool options=fusion_checkbox("通話中は上げない（試験中）",&s.call_hold,
            "どこかのchで通話を受けている間は、ゲインをなるべく動かしません（切り替えの瞬間に全chの復調が乱れるため）。\n"
            "・振り切れ（クリップ）は今までどおりすぐ下げます\n・強すぎ（振り切れなし）は2秒続いたときだけ下げます\n"
            "・静かなときの +2 dB は、通話が途切れてから上げます\n・強い局が去ったあと元のゲインへ戻す動作は止めません（弱い局のため）\n"
            "通話中かどうかは、各chの同期語の検出（毎秒6回以上）で判断します。\n"
            "数えるのは再生するchだけです（除外・聞かないのchは数えず、ソロがあるときはソロのchだけ）。\n受信中に切り替えられます。");
        ImGui::SameLine();label_text("上限",0xead9bf);ImGui::SameLine();ImGui::SetNextItemWidth(110*dpi);
        // QSpinBox 0..100 dB with special value text なし for 0.
        const int step=1,fast=10;
        if(ImGui::InputScalar("##gain_max",ImGuiDataType_S32,&s.gain_max,&step,&fast,s.gain_max>0?"%d dB":"なし")) {
            s.gain_max=std::clamp(s.gain_max,0,100);
            if(!ImGui::IsItemActive())options=true;   // the +/- buttons
        }
        options|=ImGui::IsItemDeactivatedAfterEdit();
        ImGui::SetItemTooltip("自動調整がこれより上へは上げません（「なし」は受信機の最大まで）。\n"
            "ゲインは上げすぎると雑音や混変調が増えることがあります。「ゲインを比較…」で\n"
            "成績の良かった値を入れると、普段はその値で止まり、強い局のときだけ下がります。\n受信中に切り替えられます。");
        ImGui::EndDisabled();
        if(options)client.command({{"action","auto_gain_options"},{"call_hold",s.call_hold},{"gain_max",s.gain_max}});
    }
}

static void draw_settings_panel_body(ControllerClient& client,const nlohmann::json& status,float dpi,ConsoleState& s) {
    if(!s.settings_open)return;
    const std::string state=status.value("state","connecting");const bool stopped=state=="stopped",running=state=="running";
    auto* d=ImGui::GetWindowDrawList();d->ChannelsSplit(2);d->ChannelsSetCurrent(1);
    const ImVec2 origin=ImGui::GetCursorScreenPos();const float width=ImGui::GetContentRegionAvail().x;
    ImGui::SetCursorScreenPos({origin.x+14*dpi,origin.y+12*dpi});ImGui::BeginGroup();
    // Fusion frames under the dark palette: 1px palette(mid) outline on buttons, fields and boxes.
    ImGui::PushStyleVar(ImGuiStyleVar_FrameBorderSize,1*dpi);ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushItemWidth(-1);
    // Profile row.
    {label_text("プロファイル",0xead9bf);ImGui::SameLine();
     std::string profile=text(status,"profile"),name="(none — built-in defaults)";
     if(status.contains("profiles"))for(const auto& p:status["profiles"])if(p.value("path","")==profile)name=p.value("name","");
     const float rest=profile_buttons_width();
     ImGui::SetNextItemWidth(std::max(160*dpi,origin.x+width-14*dpi-ImGui::GetCursorScreenPos().x-rest));
     ImGui::BeginDisabled(!stopped);
     if(ImGui::BeginCombo("##profile",name.c_str())) {
        if(ImGui::Selectable("(none — built-in defaults)",profile.empty()))client.command({{"action","profile"},{"value",""}});
        if(status.contains("profiles"))for(const auto& p:status["profiles"])if(ImGui::Selectable(p.value("name","").c_str(),p.value("path","")==profile))client.command({{"action","profile"},{"value",p["path"]}});
        ImGui::EndCombo();
     }
     ImGui::EndDisabled();
     ImGui::SetItemTooltip("受信に使う設定ファイルを選びます（SDRの種類、周波数、チャンネル数、ゲイン、周波数補正）。\n受信中は変更できません。");
     draw_profile_buttons(client,status,dpi,s.profile_tools);}
    ImGui::PopItemWidth();
    draw_device_row(client,status,dpi,s.profile_tools);
    {const auto power=status.value("power",nlohmann::json::object());
     bool prevent_sleep=power.value("prevent_sleep",true);
     if(fusion_checkbox("受信中はスリープしない",&prevent_sleep,
         "受信中だけ、操作しない時間が続いた場合の自動スリープを防ぎます。受信停止・アプリ終了時に解除します。\n"
         "画面の自動消灯はそのままです。スタートメニューからのスリープや、ふたを閉じる操作は妨げません。\n受信中にも切り替えられます。"))
         client.command({{"action","prevent_sleep"},{"value",prevent_sleep}});
     if(power.value("active",false)){ImGui::SameLine();label_text("自動スリープを抑止中",MUTED);}
     const auto power_error=power.value("error",std::string());
     if(!power_error.empty())label_text(("スリープ抑止を設定できません: "+power_error).c_str(),MUTED);}
    // QTabWidget in documentMode under the dark Fusion palette, amber accent.
    const ImGuiCol tab_slots[]={ImGuiCol_Tab,ImGuiCol_TabHovered,ImGuiCol_TabSelected,ImGuiCol_TabSelectedOverline,ImGuiCol_TabDimmed,ImGuiCol_TabDimmedSelected};
    const unsigned tab_colors[]={0x110f14,0x2b2116,0x23180d,IDLE,0x110f14,0x23180d};
    for(int i=0;i<6;++i)ImGui::PushStyleColor(tab_slots[i],ImGui::ColorConvertU32ToFloat4(rgb(tab_colors[i])));
    const nlohmann::json tuner=status.contains("tuner")&&status["tuner"].is_object()?status["tuner"]:nlohmann::json::object();
    if(tuner!=s.tuner_applied&&!ImGui::IsAnyItemActive()) {
        std::snprintf(s.antenna,sizeof(s.antenna),"%s",text(tuner,"antenna").c_str());
        std::snprintf(s.freq_err,sizeof(s.freq_err),"%s",text(tuner,"freq_err").c_str());
        s.bias_tee=tuner.value("bias_tee",false);s.call_hold=tuner.value("call_hold",false);s.gain_max=tuner.value("gain_max",0);
        s.weak_demod=tuner.value("weak_demod",false);s.dual_demod=tuner.value("dual_demod",false);s.freq_auto=tuner.value("freq_auto",false);
        s.tuner_applied=tuner;
    }
    const bool has_profile=!text(status,"profile").empty();
    if(ImGui::BeginTabBar("settings")) {
        auto tab_flags=[&s](int index){if(s.select_tab!=index)return ImGuiTabItemFlags_None;s.select_tab=-1;return ImGuiTabItemFlags_SetSelected;};
        if(ImGui::BeginTabItem("アンテナ・ゲイン",nullptr,tab_flags(0))) {
            ImGui::SetItemTooltip("アンテナ端子、アンテナ給電、受信ゲインの設定です。");
            ImGui::Dummy({0,6*dpi});
            // Antenna port and bias tee: per profile, read when the SDR opens (stopped only).
            {label_text("アンテナ端子",0xead9bf);ImGui::SameLine();
             ImGui::BeginDisabled(!(stopped&&has_profile));
             const char* antenna_tip="アンテナをつなぐ端子です。端子が1つの機器は「（機器の既定）」のままにします。\n"
                 "一覧に無い名前も入力できます。機器に無い名前だと、受信開始時に使える名前を表示します。";
             ImGui::SetNextItemWidth(140*dpi);ImGui::InputText("##antenna",s.antenna,sizeof(s.antenna));
             if(ImGui::IsItemDeactivatedAfterEdit())client.command({{"action","antenna"},{"value",std::string(s.antenna)}});
             ImGui::SetItemTooltip("%s",antenna_tip);
             ImGui::SameLine(0,0);
             if(ImGui::BeginCombo("##antenna_list","",ImGuiComboFlags_NoPreview|ImGuiComboFlags_PopupAlignLeft)) {
                 if(tuner.contains("antennas"))for(const auto& a:tuner["antennas"])if(a.is_string()) {
                     const std::string name=a.get<std::string>();
                     if(ImGui::Selectable(name.c_str(),name==s.antenna)){std::snprintf(s.antenna,sizeof(s.antenna),"%s",name.c_str());client.command({{"action","antenna"},{"value",name}});}
                 }
                 ImGui::EndCombo();
             }
             ImGui::SetItemTooltip("%s",antenna_tip);
             ImGui::SameLine();bool bias=s.bias_tee;
             if(fusion_checkbox("アンテナに給電（Bias Tee）",&bias,"アンテナ端子に直流の電圧をかけ、外付けのLNAなどに電源を送ります。\n"
                 "給電で動く機器をつないでいるときだけONにしてください。\n受信開始時に反映します。")) {
                 if(bias)s.confirm_bias_tee=true;   // asks first, as Qt's warning box
                 else{s.bias_tee=false;client.command({{"action","bias_tee"},{"value",false}});}
             }
             ImGui::EndDisabled();
             if(s.confirm_bias_tee){ImGui::OpenPopup("アンテナへの給電");s.confirm_bias_tee=false;}
             if(ImGui::BeginPopupModal("アンテナへの給電",nullptr,ImGuiWindowFlags_AlwaysAutoResize)) {
                 ImGui::TextUnformatted("アンテナ端子に直流の電圧をかけます。\n給電で動く外付けLNAなどをつないでいるときだけONにしてください。\n"
                     "直流的にショートしているアンテナや機器では、故障の原因になることがあります。\n\nONにしますか？");
                 if(ui::button("はい(Y)")){s.bias_tee=true;client.command({{"action","bias_tee"},{"value",true}});ImGui::CloseCurrentPopup();}
                 ImGui::SameLine();
                 if(ui::button("いいえ(N)")||ImGui::IsKeyPressed(ImGuiKey_Escape))ImGui::CloseCurrentPopup();
                 ImGui::EndPopup();
             }}
            draw_gain_controls(client,status,dpi,s);
            ImGui::EndTabItem();
        }
        if(ImGui::BeginTabItem("復調",nullptr,tab_flags(5))) {
            ImGui::SetItemTooltip("復調方式の設定です。変更は次の受信開始から反映します。");
            ImGui::Dummy({0,6*dpi});
            // 復調方式 (app-wide, next start).
            {bool demod=fusion_checkbox("弱い局向けの復調（試験中）",&s.weak_demod,
                 "弱い電波の局を読み取りやすくします（次の受信開始から反映）。\n・FM弁別の前のフィルタを標準の2200 Hzから1800 Hzに狭め、雑音を減らします\n"
                 "・雑音を誤って同期と判定しないよう、同期語の一致を厳しくします\n"
                 "周波数が500 Hz以上ずれた局は、標準の復調より読みにくくなります。\n"
                 "CPU負荷は変わりません。音の聞こえ方を確かめてから使ってください。");
             ImGui::SameLine();bool c_bank=true;ImGui::BeginDisabled();
             fusion_checkbox("高速チャネル処理（C版）",&c_bank,"新GUIでは各chの復調に常にC言語のチャネル処理を使います（Qt版の「高速チャネル処理（C版）」をオンにした状態）。");
             ImGui::EndDisabled();
             ImGui::SameLine();
             demod|=fusion_checkbox("両方式で復調（試験中）",&s.dual_demod,
                 "全chを標準の復調と弱い局向けの復調の両方で読み、フレームごとに\n正しく復号できた方（制御情報のCRC、誤り訂正の少なさ）を使います（次の受信開始から反映）。\n"
                 "弱い局向けの復調は周波数のずれた局を読みにくくします。両方式ならその影響を受けずに、\n"
                 "弱い局で増えるフレームも使えます。\n"
                 "弱い局向けの復調より優先します。CPU負荷は弱い局向けの復調より約0.3〜0.4コア増えます。");
             if(demod)client.command({{"action","demod"},{"weak_demod",s.weak_demod},{"dual_demod",s.dual_demod}});}
            label_text("変更は次の受信開始から反映します。",MUTED);
            ImGui::EndTabItem();
        }
        if(ImGui::BeginTabItem("周波数補正",nullptr,tab_flags(1))) {
            ImGui::SetItemTooltip("受信機の周波数のずれの補正と、受信中の交信からの推定値です。");
            ImGui::Dummy({0,6*dpi});
            const char* err_tip="受信機の周波数のずれを補正します（Hz）。受信機ごとに違う値です。\n"
                "入力すると選択中のプロファイルに保存し、次回の受信開始から使います。\n下の「推定値を反映」で、交信から測った値を入れられます。";
            label_text("周波数補正",0xead9bf);ImGui::SameLine();
            ImGui::BeginDisabled(!(stopped&&has_profile));
            ImGui::SetNextItemWidth(120*dpi);
            ImGui::InputTextWithHint("##freq_err","(none)",s.freq_err,sizeof(s.freq_err),ImGuiInputTextFlags_CharsScientific);
            if(ImGui::IsItemDeactivatedAfterEdit())client.command({{"action","freq_err"},{"value",std::string(s.freq_err)}});
            ImGui::SetItemTooltip("%s",err_tip);
            ImGui::EndDisabled();
            ImGui::SameLine();label_text("Hz ・選択中のプロファイルに保存",0xead9bf);
            const std::string estimate=text(tuner,"estimate");
            ImGui::PushTextWrapPos(ImGui::GetCursorPosX()+std::max(200*dpi,width-200*dpi));
            ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(estimate.c_str());ImGui::PopTextWrapPos();
            ImGui::SetItemTooltip("交信中のチャンネルから測った、受信機の周波数のずれです（約5秒ごとに更新）。\n"
                "各局の送信機にも数十Hzのずれがあるので、3ch以上で測れているときの値が目安です。");
            ImGui::SameLine();ImGui::BeginDisabled(!tuner.value("can_apply_estimate",false));
            if(ui::button("推定値を反映"))client.command({{"action","apply_estimate"}});
            ImGui::EndDisabled();
            ImGui::SetItemTooltip("推定した補正値をプロファイルに保存します。次回の受信開始から反映します。");
            const char* auto_tip="受信中に測ったずれに合わせて、SDRの受信周波数を自動で合わせ直します。\n注意:\n"
                "・合わせ直すたびに、全チャンネルの受信が数十ミリ秒途切れます。\n"
                "・3ch以上で交信を測れていて、ch間のばらつきが80Hz以内のときだけ動きます。\n"
                "・ずれが30Hz未満なら動きません（数十Hzのずれは復調側でほぼ吸収されるため）。\n"
                "・合わせ直しは3分以上あけ、交信の少ないときに行います（最長10分待ちます）。\n"
                "・1回で動かすのは最大1500Hzまでです。\n・受信を停止すると、最後の補正値をプロファイルに保存します。\n受信中でも切り替えられます。";
            ImGui::BeginDisabled(!has_profile);
            if(fusion_checkbox("自動で補正する",&s.freq_auto,auto_tip))client.command({{"action","freq_auto"},{"value",s.freq_auto}});
            ImGui::EndDisabled();
            ImGui::PushTextWrapPos(ImGui::GetCursorPosX()+width-40*dpi);
            label_text("注意: 自動補正は合わせ直すたびに全chの受信が数十ms途切れます（3分以上の間隔・交信の少ないときに実施）。"
                "停止時に補正値をプロファイルへ保存します。",MUTED);
            ImGui::PopTextWrapPos();ImGui::SetItemTooltip("%s",auto_tip);
            if(!has_profile)label_text("周波数補正は機器ごとの値です。プロファイルを選ぶと設定できます。",MUTED);
            ImGui::EndTabItem();
        }
        if(ImGui::BeginTabItem("RF接続",nullptr,tab_flags(2))) {
            ImGui::SetItemTooltip("ローカル受信・IPクライアント・RFデータ配信サーバの切り替えと接続設定です。");
            ImGui::Dummy({0,6*dpi});draw_rf_tab(client,status,dpi,s.profile_tools);ImGui::EndTabItem();
        }
        if(ImGui::BeginTabItem("詳細",nullptr,tab_flags(3))) {
            ImGui::SetItemTooltip("実際に使われる設定の一覧と、上級者向けの追加引数です。");
            ImGui::Dummy({0,6*dpi});draw_detail_tab(client,status,dpi,s.profile_tools);ImGui::EndTabItem();
        }
        if(ImGui::BeginTabItem("データ受信",nullptr,tab_flags(4))) {
            ImGui::SetItemTooltip("π/4-DQPSK・RTCM3の受信・保存設定です。解析画面は「テスト・解析」から開きます。");
            ImGui::Dummy({0,6*dpi});draw_data_tab(client,status,dpi,s.profile_tools);ImGui::EndTabItem();
        }
        if(ImGui::BeginTabItem("受信方式",nullptr,tab_flags(6))) {
            ImGui::SetItemTooltip("帯域ごとの変調方式（4値FSK／π/4シフトQPSK）と音声コーデック（ボコーダ）を、プロファイルに保存します。");
            ImGui::Dummy({0,6*dpi});draw_reception_tab(client,status,dpi,s.profile_tools);ImGui::EndTabItem();
        }
        ImGui::EndTabBar();
    }
    ImGui::PopStyleColor(7);ImGui::PopStyleVar();
    (void)running;
    ImGui::EndGroup();const float bottom=ImGui::GetItemRectMax().y+12*dpi;
    d->ChannelsSetCurrent(0);
    // QWidget#settingsPanel: 1px palette(mid) border, 6px radius, #0f0d12.
    d->AddRectFilled(origin,{origin.x+width,bottom},rgb(0x0f0d12),6*dpi);d->AddRect(origin,{origin.x+width,bottom},rgb(LINE),6*dpi,0,1*dpi);
    d->ChannelsMerge();
    ImGui::SetCursorScreenPos({origin.x,bottom});ImGui::Dummy({width,0});
}

void draw_tools_window(ControllerClient& client,const nlohmann::json& status,float dpi,ConsoleState& s) {
    s.audio.radio_test_visible=false;
    if(!s.tools_open)return;
    const ImGuiViewport* view=ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(720*dpi,view->WorkSize.x-20),std::min(580*dpi,view->WorkSize.y-20)},ImGuiCond_Appearing);
    ImGui::SetNextWindowPos({view->WorkPos.x+view->WorkSize.x*.5f,view->WorkPos.y+view->WorkSize.y*.5f},ImGuiCond_Appearing,{.5f,.5f});
    ImGui::PushFont(ui_font(),12.f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg,ImGui::ColorConvertU32ToFloat4(rgb(0x0b0a0d)));
    ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_TitleBgActive,ImGui::ColorConvertU32ToFloat4(rgb(0x23180d)));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize,1.f);
    ImGui::PushStyleVar(ImGuiStyleVar_FramePadding,{6*dpi,2*dpi});
    const ImGuiCol tab_slots[]={ImGuiCol_Tab,ImGuiCol_TabHovered,ImGuiCol_TabSelected,ImGuiCol_TabSelectedOverline,ImGuiCol_TabDimmed,ImGuiCol_TabDimmedSelected};
    const unsigned tab_colors[]={0x110f14,0x2b2116,0x23180d,IDLE,0x110f14,0x23180d};
    for(int i=0;i<6;++i)ImGui::PushStyleColor(tab_slots[i],ImGui::ColorConvertU32ToFloat4(rgb(tab_colors[i])));
    if(ImGui::Begin("テスト・解析###receiver_tools",&s.tools_open,ImGuiWindowFlags_NoCollapse|ImGuiWindowFlags_NoSavedSettings)) {
        auto tab_flags=[&s](int index){if(s.select_tools_tab!=index)return ImGuiTabItemFlags_None;s.select_tools_tab=-1;return ImGuiTabItemFlags_SetSelected;};
        auto tool=[&](const char* label,bool& open,const char* tip) {
            ImGui::PushStyleColor(ImGuiCol_Button,open?ui::color(ui::BUTTON_SELECTED):ImGui::GetStyleColorVec4(ImGuiCol_Button));
            if(ui::button(label))open=!open;
            ImGui::PopStyleColor();ImGui::SetItemTooltip("%s",tip);
        };
        if(ImGui::BeginTabBar("tool_tabs")) {
            if(ImGui::BeginTabItem("受信診断",nullptr,tab_flags(0))) {
                ImGui::BeginChild("receive_tools");
                ImGui::SeparatorText("受信状態の確認");
                tool("ゲインの動き…",s.gain_monitor.open,"入力レベル・ゲイン・自動調整の判断を、直近10分のグラフで表示します。");
                tool("アイパターン…",s.eye.open,"選んだチャンネルの通話中の復調波形を表示します。");
                tool("処理状況モニタ…",s.perf.open,"受信処理・音声処理の負荷とログを確認します。");
                ImGui::SeparatorText("ゲイン設定の比較");
                ImGui::TextWrapped("受信中にゲインを順に切り替え、受信レベル・欠落率・CRCを比較します。");
                tool("ゲインを比較…",s.compare.open,"比較する値と測定時間を設定し、比較を開始する画面を開きます。");
                ImGui::SeparatorText("受信信号の記録（IQ）");
                if(status.contains("iq_capture")&&status["iq_capture"].is_object()) {
                    const auto& capture=status["iq_capture"];
                    int seconds=s.capture_seconds>=0?s.capture_seconds:capture.value("seconds",60);
                    const int low=capture["range"][0],high=capture["range"][1];
                    ImGui::SetNextItemWidth(140*dpi);
                    if(ImGui::InputInt("##capture_seconds",&seconds,10,60,ImGuiInputTextFlags_EnterReturnsTrue)||ImGui::IsItemDeactivatedAfterEdit()) {
                        s.capture_seconds=std::clamp(seconds,low,high);
                        client.command({{"action","iq_capture_seconds"},{"value",s.capture_seconds}});
                    } else if(ImGui::IsItemActive())s.capture_seconds=seconds;
                    if(!ImGui::IsItemActive()&&s.capture_seconds==capture.value("seconds",60))s.capture_seconds=-1;
                    ImGui::SameLine();ImGui::TextUnformatted("秒");ImGui::SameLine();
                    ImGui::BeginDisabled(!capture.value("can",false));
                    if(ui::button("受信信号を記録"))client.command({{"action","iq_capture"}});
                    ImGui::EndDisabled();ImGui::SetItemTooltip("%s",capture.value("tip","").c_str());
                    ImGui::TextWrapped("%s",capture.value("text","").c_str());
                    if(capture.contains("trigger")&&capture["trigger"].is_object()) {
                        // 条件付き記録: a matching call starts one capture by itself (app/app/iq_trigger.py).
                        const auto& trigger=capture["trigger"];
                        ImGui::Spacing();
                        bool on=trigger.value("on",false);
                        if(fusion_checkbox("条件に合う通話で自動記録",&on,
                            "下のユーザコード・チャンネル・周波数に一致する通話が始まると、上の秒数だけ自動で記録します。\n"
                            "ユーザコードが分かるのは通話開始の約1秒後なので、記録はそこから始まります。\n"
                            "同じ通話・同じ相手は60秒あけ、記録中は新しく始めません。"))
                            client.command({{"action","iq_trigger"},{"on",on}});
                        const auto text_field=[&](const char* id,const char* label,char* buffer,std::size_t size,std::string& seen,
                                                  const char* key,const char* tip) {
                            ImGui::AlignTextToFramePadding();ImGui::TextUnformatted(label);ImGui::SameLine();
                            ImGui::SetNextItemWidth(220*dpi);
                            ImGui::InputText(id,buffer,size);
                            ImGui::SetItemTooltip("%s",tip);
                            if(ImGui::IsItemDeactivatedAfterEdit())client.command({{"action","iq_trigger"},{key,std::string(buffer)}});
                            else if(!ImGui::IsItemActive()) {   // follow the controller's (normalised) value, but never while typing
                                const std::string current=trigger.value(key,"");
                                if(current!=seen) {std::snprintf(buffer,size,"%s",current.c_str());seen=current;}
                            }
                        };
                        const std::string warning=trigger.value("warning","");
                        if(!warning.empty())ImGui::TextColored(ImVec4(0.95f,0.65f,0.25f,1.f),"%s",warning.c_str());
                        else ImGui::TextWrapped("記録する条件（どれかに一致）: %s",trigger.value("summary","条件なし").c_str());
                        std::set<int> picked,picked_uc;
                        if(trigger.contains("selected"))for(const auto& v:trigger["selected"])picked.insert(v.get<int>());
                        if(trigger.contains("selected_user_codes"))for(const auto& v:trigger["selected_user_codes"])picked_uc.insert(v.get<int>());
                        {   // CH: multi-select list with 全選択 / 全解除 / 受信中を追加 and a filter
                            ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("CH");ImGui::SameLine();
                            std::string preview="選ぶ…";
                            if(!picked.empty()){
                                preview.clear();int shown=0;
                                for(int v:picked) {   // the channels' display names (as the history shows), not the internal slot number
                                    if(shown++==4){preview+="…";break;}
                                    std::string name;
                                    if(trigger.contains("channels"))for(const auto& ch:trigger["channels"])if(ch.value("slot",0)==v){name=ch.value("label",std::string());break;}
                                    if(name.empty()){char b[16];std::snprintf(b,sizeof b,"CH%02d",v);name=b;}
                                    preview+=name+" ";
                                }
                                char b[24];std::snprintf(b,sizeof b,"(%zu件)",picked.size());preview+=b;
                            }
                            ImGui::SetNextItemWidth(260*dpi);
                            if(ImGui::BeginCombo("##trigger_channel",preview.c_str())) {
                                if(ImGui::SmallButton("全選択"))client.command({{"action","iq_trigger"},{"set_channels","all"}});
                                ImGui::SameLine();
                                if(ImGui::SmallButton("全解除"))client.command({{"action","iq_trigger"},{"set_channels","none"}});
                                ImGui::SameLine();
                                if(ImGui::SmallButton("受信中を追加"))client.command({{"action","iq_trigger"},{"set_channels","active"}});
                                ImGui::SetNextItemWidth(200*dpi);
                                ImGui::InputTextWithHint("##trigger_ch_filter","絞り込み（ch・MHz）",s.trigger_ch_filter,sizeof(s.trigger_ch_filter));
                                const std::string filter=s.trigger_ch_filter;
                                ImGui::BeginChild("##trigger_channel_list",ImVec2(300*dpi,260*dpi));
                                if(trigger.contains("channels"))for(const auto& ch:trigger["channels"]) {
                                    const int slot=ch.value("slot",0);
                                    char label[96];
                                    std::snprintf(label,sizeof label,"%s %s   %.5f MHz##ch%d",ch.value("active",false)?"●":"  ",
                                                  ch.value("label","").c_str(),ch.value("mhz",0.0),slot);
                                    if(!filter.empty()&&std::string(label).find(filter)==std::string::npos)continue;
                                    if(ImGui::Selectable(label,picked.count(slot)>0,ImGuiSelectableFlags_DontClosePopups))
                                        client.command({{"action","iq_trigger"},{"toggle_channel",slot}});
                                }
                                ImGui::EndChild();
                                ImGui::EndCombo();
                            }
                            ImGui::SetItemTooltip("%s","記録するチャンネルを選びます（複数可。もう一度選ぶと外れます）。\n● は今受信中のチャンネルです。");
                        }
                        {   // ユーザコード: chips (click to remove) + heard list + typed add
                            ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("ユーザコード");ImGui::SameLine();
                            ImGui::SetNextItemWidth(160*dpi);
                            if(ImGui::BeginCombo("##trigger_seen_uc","受信したUCから選ぶ…")) {
                                if(trigger.contains("seen_user_codes")&&!trigger["seen_user_codes"].empty()) {
                                    for(const auto& item:trigger["seen_user_codes"]) {
                                        const int code=item.value("code",0);
                                        char label[64];std::snprintf(label,sizeof label,"%d   （CH%02d で受信）##uc%d",code,item.value("slot",0),code);
                                        if(ImGui::Selectable(label,picked_uc.count(code)>0,ImGuiSelectableFlags_DontClosePopups))
                                            client.command({{"action","iq_trigger"},{"toggle_user_code",code}});
                                    }
                                } else ImGui::TextDisabled("まだ受信していません");
                                ImGui::EndCombo();
                            }
                            ImGui::SetItemTooltip("%s","受信中に聞こえたユーザコードの一覧です。選ぶと追加、もう一度選ぶと外れます。");
                            ImGui::SameLine();
                            ImGui::SetNextItemWidth(130*dpi);
                            const bool entered=ImGui::InputTextWithHint("##trigger_uc_add","番号を入力",s.trigger_uc_add,sizeof(s.trigger_uc_add),
                                                                        ImGuiInputTextFlags_EnterReturnsTrue);
                            ImGui::SetItemTooltip("%s","ユーザコードを直接追加します。カンマか空白で区切って複数入力できます（例: 98, 137）。Enter か「追加」で確定。");
                            ImGui::SameLine();
                            if((ui::button("追加")||entered)&&s.trigger_uc_add[0]) {
                                client.command({{"action","iq_trigger"},{"add_user_codes",std::string(s.trigger_uc_add)}});
                                s.trigger_uc_add[0]=0;
                            }
                            if(!picked_uc.empty()) {   // chips: click a code to remove it
                                ImGui::Indent(20*dpi);
                                float room=ImGui::GetContentRegionAvail().x;
                                bool first=true;
                                for(int code:picked_uc) {
                                    char label[32];std::snprintf(label,sizeof label,"%d  ×##rm%d",code,code);
                                    const float width=ImGui::CalcTextSize(label).x+ImGui::GetStyle().FramePadding.x*2+ImGui::GetStyle().ItemSpacing.x;
                                    if(!first&&width<=room)ImGui::SameLine();
                                    else room=ImGui::GetContentRegionAvail().x;
                                    first=false;
                                    room-=width;
                                    if(ImGui::SmallButton(label))client.command({{"action","iq_trigger"},{"toggle_user_code",code}});
                                    ImGui::SetItemTooltip("%s","クリックで外します。");
                                }
                                ImGui::Unindent(20*dpi);
                            }
                        }
                        text_field("##trigger_freq","周波数(MHz)",s.trigger_freq,sizeof(s.trigger_freq),s.trigger_freq_seen,"extra_frequencies",
                                   "チャンネルにない周波数を MHz で指定します（351.2625 のように。カンマか空白で複数可）。\n"
                                   "そのチャンネル・周波数の通話は、ユーザコードに関係なく記録します。");
                        ImGui::BeginDisabled(picked.empty()&&picked_uc.empty()&&trigger.value("extra_frequencies","").empty());
                        if(ui::button("条件をすべて解除"))client.command({{"action","iq_trigger"},{"clear_all",true}});
                        ImGui::EndDisabled();
                        int keep=s.trigger_keep>=0?s.trigger_keep:trigger.value("keep",20);
                        const int keep_low=trigger.contains("range")?trigger["range"][0].get<int>():1;
                        const int keep_high=trigger.contains("range")?trigger["range"][1].get<int>():200;
                        ImGui::AlignTextToFramePadding();ImGui::TextUnformatted("残す件数");ImGui::SameLine();
                        ImGui::SetNextItemWidth(140*dpi);
                        if(ImGui::InputInt("##trigger_keep",&keep,1,10,ImGuiInputTextFlags_EnterReturnsTrue)||ImGui::IsItemDeactivatedAfterEdit()) {
                            s.trigger_keep=std::clamp(keep,keep_low,keep_high);
                            client.command({{"action","iq_trigger"},{"keep",s.trigger_keep}});
                        } else if(ImGui::IsItemActive())s.trigger_keep=keep;
                        if(!ImGui::IsItemActive()&&s.trigger_keep==trigger.value("keep",20))s.trigger_keep=-1;
                        ImGui::SetItemTooltip("%s","自動記録のファイルをこの件数まで残し、古いものから削除します（手動の記録は消しません）。");
                        ImGui::SameLine();ImGui::TextUnformatted("件");
                        const std::string last=trigger.value("last","");
                        if(!last.empty())ImGui::TextWrapped("直近の自動記録: %s",last.c_str());
                    }
                }
                ImGui::SeparatorText("通知の確認");
                if(ui::button("テスト通知"))client.command({{"action","test_notification"}});
                ImGui::SetItemTooltip("「音声設定」→「通知」の現在の設定で、試しに通知を出します。");
                ImGui::EndChild();ImGui::EndTabItem();
            }
            if(ImGui::BeginTabItem("録音・データ",nullptr,tab_flags(1))) {
                ImGui::BeginChild("recording_tools");
                ImGui::SeparatorText("録音の試聴・解析");
                if(ui::button("記録確認…"))client.command({{"action","key_tool"}});
                ImGui::SetItemTooltip("保存した通話の試聴・再デコード・WAV保存を行います。");
                draw_recording_tools(client,status);
                ImGui::SeparatorText("データ通信の解析");
                tool("受信データ・保存済みデータを解析…",s.profile_tools.dqpsk_window.open,
                     "受信中のCRC合格データと、保存済みセッションのRTCM3電文を表で確認します。");
                ImGui::TextWrapped("受信・保存の条件は、メイン画面の「設定」→「データ受信」で変更します。");
                ImGui::EndChild();ImGui::EndTabItem();
            }
            const bool radio=ImGui::BeginTabItem("無線機テスト",nullptr,tab_flags(2));
            s.audio.radio_test_visible=radio;
            if(radio){ImGui::BeginChild("radio_tests");draw_radio_test_controls(client,status,dpi,s.audio);ImGui::EndChild();ImGui::EndTabItem();}
            ImGui::EndTabBar();
        }
    }
    ImGui::End();
    s.audio.radio_test_visible=s.audio.radio_test_visible&&s.tools_open;
    ImGui::PopStyleVar(2);ImGui::PopStyleColor(9);ImGui::PopFont();
}

void draw_web_window(ControllerClient& client,const nlohmann::json& status,float dpi,ConsoleState& s) {
    if(!s.web_open)return;
    const ImGuiViewport* view=ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(460*dpi,view->WorkSize.x-20),std::min(300*dpi,view->WorkSize.y-20)},ImGuiCond_Appearing);
    ImGui::SetNextWindowPos({view->WorkPos.x+view->WorkSize.x*.5f,view->WorkPos.y+view->WorkSize.y*.5f},ImGuiCond_Appearing,{.5f,.5f});
    ImGui::PushFont(ui_font(),12.f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg,ImGui::ColorConvertU32ToFloat4(rgb(0x0b0a0d)));
    ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_TitleBgActive,ImGui::ColorConvertU32ToFloat4(rgb(0x23180d)));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize,1.f);
    ImGui::PushStyleVar(ImGuiStyleVar_FramePadding,{6*dpi,2*dpi});
    if(ImGui::Begin("Web記録確認###web_recordings",&s.web_open,ImGuiWindowFlags_NoCollapse|ImGuiWindowFlags_NoSavedSettings)) {
        const auto web=status.value("web_server",nlohmann::json::object());
        const bool web_running=web.value("running",false),web_busy=web.value("starting",false)||web.value("stopping",false);
        ImGui::TextUnformatted(web.value("stopping",false)?"停止処理中":web.value("starting",false)?"起動処理中":web_running?"起動中（ポート 9860）":"停止中");
        if(!web.value("error",std::string()).empty())ImGui::TextWrapped("%s",web.value("error",std::string()).c_str());
        ImGui::BeginDisabled(web_running||web_busy||!web.value("available",false));
        if(ui::button("Webサーバーを起動"))client.command({{"action","web_server_start"}});
        ImGui::EndDisabled();ImGui::SameLine();ImGui::BeginDisabled(!web_running||web_busy);
        if(ui::button("Webサーバーを停止"))client.command({{"action","web_server_stop"}});
        ImGui::EndDisabled();
        ImGui::TextUnformatted("このPC: http://127.0.0.1:9860/");
        if(ui::button("接続URLをコピー"))ImGui::SetClipboardText("http://127.0.0.1:9860/");
        ImGui::TextWrapped("別の端末では、このPCのIPアドレスとポート9860を指定してください。アクセスキーはRF接続と共通です。");
    }
    ImGui::End();
    ImGui::PopStyleVar(2);ImGui::PopStyleColor(3);ImGui::PopFont();
}

static void draw_process_strip_body(const nlohmann::json& status,float dpi) {
    if(!status.contains("processes")||!status["processes"].is_array()||status["processes"].empty())return;
    auto* d=ImGui::GetWindowDrawList();ImGui::SetCursorPosX(ImGui::GetCursorPosX()+2*dpi);
    {float fs=11*dpi,h=24*dpi;ImVec2 p=ImGui::GetCursorScreenPos();float w=ui_font()->CalcTextSizeA(fs,1000,0,"プロセス").x;
     ImGui::Dummy({w+4*dpi,h});ui_text(d,fs,{p.x,p.y+(h-fs)*.5f},rgb(MUTED),"プロセス",true,dpi);}
    for(const auto& chip:status["processes"]) {
        const std::string tone=chip.value("tone","starting"),label=chip.value("label",""),word=chip.value("text","");
        // QFrame#processChip and its tone rules.
        unsigned border=0x221c26,dot=LIVE;ImU32 bg=rgb(CARD_BACKGROUND);
        if(tone=="starting"||tone=="warn"||tone=="stalled"){border=0xc99a2e;bg=IM_COL32(255,210,58,26);dot=0xffd23a;}
        if(tone=="exited"){border=0xff3355;bg=IM_COL32(255,51,85,31);dot=0xff3355;}
        float fs=12*dpi,minor_size=11*dpi;
        float name_w=ui_font()->CalcTextSizeA(fs,1000,0,label.c_str()).x+1*dpi,word_w=tone=="running"?0:(word.empty()?0:ui_font()->CalcTextSizeA(minor_size,1000,0,word.c_str()).x+6*dpi);
        float w=10*dpi+8*dpi+6*dpi+name_w+word_w+12*dpi,h=24*dpi;
        ImGui::SameLine(0,6*dpi);ImVec2 p=ImGui::GetCursorScreenPos();ImGui::InvisibleButton(("##chip"+chip.value("name","")).c_str(),{w,h});
        d->AddRectFilled(p,{p.x+w,p.y+h},bg,12*dpi);d->AddRect(p,{p.x+w,p.y+h},rgb(border),12*dpi,0,1*dpi);
        d->AddCircleFilled({p.x+14*dpi,p.y+h*.5f},4*dpi,rgb(dot));
        ui_text(d,fs,{p.x+24*dpi,p.y+(h-fs)*.5f},rgb(0xead9bf),label.c_str(),true,dpi);
        if(word_w)ui_text(d,minor_size,{p.x+24*dpi+name_w+6*dpi,p.y+(h-minor_size)*.5f},rgb(tone=="exited"?0xff5c77:0xffd23a),word.c_str(),tone=="exited"||tone=="stalled",dpi);
        if(ImGui::IsItemHovered(ImGuiHoveredFlags_ForTooltip)&&ImGui::BeginTooltip()) {
            ImGui::Text("%s　%s",label.c_str(),chip.value("state","").c_str());
            if(tone=="stalled")ImGui::Text("%.0f秒間 報告がありません。プロセスは動いていますが、受信処理が止まっている可能性があります。\n受信を停止して開始し直してください。",chip.value("silent",0.));
            if(chip.contains("pid")&&chip["pid"].is_number())ImGui::Text("pid %d · %s",chip["pid"].get<int>(),chip.value("script","").c_str());
            const std::string detail=chip.value("detail","");if(!detail.empty()){ImGui::PushFont(legacy_font(2),0);ImGui::TextUnformatted(detail.c_str());ImGui::PopFont();}
            ImGui::EndTooltip();
        }
    }
}

static void draw_history_header_body(int active,int total,int recent,float dpi) {
    // QLabel#sectionTitle and the QLabel#activeCount pill.
    auto* d=ImGui::GetWindowDrawList();float h=ImGui::GetFrameHeight();ImVec2 p=ImGui::GetCursorScreenPos();
    float tw=ui_text_width(15*dpi,"チャンネル履歴",nullptr,true)+1*dpi;ImGui::Dummy({tw,h});   // bold: 1 px wider per glyph
    ui_text(d,15*dpi,{p.x,p.y+(h-15*dpi)*.5f},rgb(0xffb45c),"チャンネル履歴",true,dpi);
    char count[64];if(recent)std::snprintf(count,sizeof(count),"受信中  %d / %d  ·  履歴 %d",active,total,recent);else std::snprintf(count,sizeof(count),"受信中  %d / %d",active,total);
    ImGui::SameLine(0,10*dpi);p=ImGui::GetCursorScreenPos();float fs=12*dpi,cw=ui_text_width(fs,count,nullptr,true)+20*dpi,ch=fs+8*dpi;
    ImGui::Dummy({cw,h});const bool live=active>0;ImVec2 a{p.x,p.y+(h-ch)*.5f},b{p.x+cw,a.y+ch};
    d->AddRectFilled(a,b,live?IM_COL32(57,255,136,26):rgb(CARD_BACKGROUND),10*dpi);d->AddRect(a,b,rgb(live?0x2a8a55:0x221c26),10*dpi,0,1*dpi);
    ui_text(d,fs,{a.x+10*dpi,a.y+4*dpi},rgb(live?LIVE:0xead9bf),count,true,dpi);
}

std::vector<uint8_t> channel_roles(const nlohmann::json& status,const Replay& trace) {
    std::vector<uint8_t> result(trace.channels().size(),0);
    // 自動記録の監視対象チャンネル（条件付き記録の CH 条件）。無効のときは RoleRecordOff を足して薄く描く。
    if(status.contains("iq_capture")&&status["iq_capture"].is_object()&&status["iq_capture"].contains("trigger")&&status["iq_capture"]["trigger"].is_object()) {
        const auto& trigger=status["iq_capture"]["trigger"];
        const uint8_t bits=trigger.value("on",false)?RoleRecord:uint8_t(RoleRecord|RoleRecordOff);
        if(trigger.contains("selected"))for(const auto& slot:trigger["selected"])if(slot.is_number_integer())
            for(size_t i=0;i<trace.channels().size();++i)if(trace.channels()[i].slot==slot.get<int>())result[i]|=bits;
    }
    if(!status.contains("roles")||!status["roles"].is_object())return result;
    const std::pair<const char*,uint8_t> names[]={{"exclude",RoleExclude},{"mute",RoleMute},{"solo",RoleSolo},{"priority",RolePriority},{"notify",RoleNotify}};
    for(const auto& [name,bit]:names){if(!status["roles"].contains(name))continue;
        for(const auto& slot:status["roles"][name])if(slot.is_number_integer())
            for(size_t i=0;i<trace.channels().size();++i)if(trace.channels()[i].slot==slot.get<int>())result[i]|=bit;}
    return result;
}

std::string selection_text(const Replay& trace,const HistorySelection& selection) {
    // ChannelWaterfall._selection_changed wording for several columns.
    std::string labels;int shown=0;
    for(int i:selection.indices){if(shown==8)break;const auto& c=trace.channels()[i];char t[48];std::snprintf(t,sizeof(t),"%s%s CH%02u",shown?"、":"",c.group.c_str(),c.number);labels+=t;++shown;}
    char head[160];std::snprintf(head,sizeof(head),"%zu チャンネルを選択：",selection.indices.size());
    std::string text=head+labels;
    if(selection.indices.size()>8){char more[32];std::snprintf(more,sizeof(more)," ほか%zu件",selection.indices.size()-8);text+=more;}
    return text+"　（右クリックでまとめて設定）";
}

ImVec2 role_menu_probe{};bool role_menu_open=false;

static void draw_role_menu_body(ControllerClient& client,const nlohmann::json& status,const Replay& trace,HistorySelection& sel,const std::vector<uint8_t>& roles,float dpi) {
    static std::vector<int> targets;
    if(sel.menu>=0){targets=sel.indices;if(targets.empty())targets={sel.menu};sel.menu=-1;ImGui::OpenPopup("##roles");}
    ImGui::PushStyleColor(ImGuiCol_PopupBg,ImGui::ColorConvertU32ToFloat4(rgb(0x110f14)));ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_HeaderHovered,ImGui::ColorConvertU32ToFloat4(rgb(IDLE)));ImGui::PushStyleColor(ImGuiCol_CheckMark,ImGui::ColorConvertU32ToFloat4(rgb(IDLE)));
    role_menu_open=false;
    if(ImGui::BeginPopup("##roles")) {
        role_menu_open=true;
        std::vector<int> slots;for(int i:targets)if(i>=0&&i<static_cast<int>(trace.channels().size()))slots.push_back(trace.channels()[i].slot);
        if(targets.size()==1&&targets[0]<static_cast<int>(trace.channels().size())){const auto& c=trace.channels()[targets[0]];ImGui::TextDisabled("%s CH%02u  %.5f MHz",c.group.c_str(),c.number,c.frequency/1e6);}
        else ImGui::TextDisabled("%zu チャンネルを選択中",targets.size());
        ImGui::Separator();
        const std::pair<const char*,uint8_t> bits[]={{"exclude",RoleExclude},{"mute",RoleMute},{"solo",RoleSolo},{"priority",RolePriority},{"notify",RoleNotify}};
        if(status.contains("role_menu"))for(const auto& action:status["role_menu"]) {
            if(!action.is_array()||action.size()!=3)continue;
            const std::string role=action[0].get<std::string>(),text=action[1].get<std::string>(),tip=action[2].get<std::string>();
            uint8_t bit=0;for(const auto& [name,b]:bits)if(role==name)bit=b;
            size_t have=0;for(int i:targets)if(i<static_cast<int>(roles.size())&&(roles[i]&bit))++have;
            std::string label=text;if(targets.size()>1&&have&&have!=targets.size())label+="（"+std::to_string(have)+"/"+std::to_string(targets.size())+"）";
            const bool checked=!targets.empty()&&have==targets.size();
            if(ImGui::MenuItem(label.c_str(),nullptr,checked))client.command({{"action","role"},{"role",role},{"slots",slots},{"enabled",!checked}});
            if(role=="exclude"){ImVec2 a=ImGui::GetItemRectMin(),b=ImGui::GetItemRectMax();role_menu_probe={(a.x+b.x)*.5f,(a.y+b.y)*.5f};}
            ImGui::SetItemTooltip("%s",tip.c_str());
            if(role=="exclude")ImGui::Separator();
        }
        if(status.contains("iq_capture")&&status["iq_capture"].is_object()&&!slots.empty()) {
            // 受信信号の記録: 選択チャンネルの周波数を名前にして記録する（秒数は「テスト・解析」の設定）。
            const auto& capture=status["iq_capture"];
            ImGui::Separator();
            const std::string label="選択chの受信信号(IQ)を記録（"+std::to_string(capture.value("seconds",60))+" 秒）";
            if(ImGui::MenuItem(label.c_str(),nullptr,false,capture.value("can",false)))client.command({{"action","iq_capture"},{"slots",slots}});
            if(ImGui::IsItemHovered(ImGuiHoveredFlags_AllowWhenDisabled))
                ImGui::SetTooltip("%s\n記録は全チャンネル分で、ファイル名に選んだチャンネルの周波数を付けます。\n秒数は「テスト・解析」の記録時間です。",
                                  capture.value("text",std::string()).c_str());
            // 自動記録（条件付き記録）: 有効/無効と、選択chの通話・そのユーザーコードを条件に加える/外す。
            if(capture.contains("trigger")&&capture["trigger"].is_object()) {
                const auto& trigger=capture["trigger"];
                const bool on=trigger.value("on",false);
                if(ImGui::MenuItem("自動記録を有効にする",nullptr,on))client.command({{"action","iq_trigger"},{"on",!on}});
                if(ImGui::IsItemHovered(ImGuiHoveredFlags_AllowWhenDisabled))
                    ImGui::SetTooltip("条件に合う通話が始まったら、受信信号を自動で記録します（条件: %s）。",trigger.value("summary",std::string()).c_str());
                std::set<int> chosen;if(trigger.contains("selected"))for(const auto& v:trigger["selected"])if(v.is_number_integer())chosen.insert(v.get<int>());
                bool all=true;for(int slot:slots)all=all&&chosen.count(slot);
                if(ImGui::MenuItem("選択chの通話を自動記録の条件にする",nullptr,all))client.command({{"action","iq_trigger"},{"channels",slots},{"enabled",!all}});
                std::set<int> codes_on;if(trigger.contains("selected_user_codes"))for(const auto& v:trigger["selected_user_codes"])if(v.is_number_integer())codes_on.insert(v.get<int>());
                int shown=0;
                if(trigger.contains("seen_user_codes"))for(const auto& seen:trigger["seen_user_codes"]) {
                    if(shown>=6)break;
                    const int slot=seen.value("slot",-1),code=seen.value("code",-1);
                    if(std::find(slots.begin(),slots.end(),slot)==slots.end())continue;
                    const std::string text="ユーザーコード "+std::to_string(code)+" を自動記録の条件にする";
                    if(ImGui::MenuItem(text.c_str(),nullptr,codes_on.count(code)>0))client.command({{"action","iq_trigger"},{"toggle_user_code",code}});
                    ++shown;
                }
            }
        }
        size_t solo=0;for(auto r:roles)solo+=(r&RoleSolo)?1:0;
        if(solo){ImGui::Separator();std::string clear="ソロをすべて解除（"+std::to_string(solo)+"件）";if(ImGui::MenuItem(clear.c_str()))client.command({{"action","clear_role"},{"role","solo"}});}
        if(targets.size()>1&&ImGui::MenuItem("選択を解除"))sel.indices.clear();
        ImGui::EndPopup();
    }
    ImGui::PopStyleColor(4);(void)dpi;
}

float status_bar_height(float dpi){return 12*dpi*1.25f+8*dpi;}
static void draw_status_bar_body(const nlohmann::json& status,float dpi,const std::string& notice) {
    ImGui::SetCursorPosY(ImGui::GetCursorPosY()+4*dpi);
    label_text(notice.empty()?status.value("message",std::string("Stopped.")).c_str():notice.c_str(),0xead9bf);
}
void draw_console(ControllerClient& client,const nlohmann::json& status,float dpi,ConsoleState& s) {
    ImGui::PushFont(ui_font(),12.f);draw_console_body(client,status,dpi,s);ImGui::PopFont();
}
void draw_settings_panel(ControllerClient& client,const nlohmann::json& status,float dpi,ConsoleState& s) {
    ImGui::PushFont(ui_font(),12.f);draw_settings_panel_body(client,status,dpi,s);ImGui::PopFont();
}
void draw_process_strip(const nlohmann::json& status,float dpi) {
    ImGui::PushFont(ui_font(),12.f);draw_process_strip_body(status,dpi);ImGui::PopFont();
}
void draw_history_header(int active,int total,int recent,float dpi) {
    ImGui::PushFont(ui_font(),12.f);draw_history_header_body(active,total,recent,dpi);ImGui::PopFont();
}
void draw_status_bar(const nlohmann::json& status,float dpi,const std::string& notice) {
    ImGui::PushFont(ui_font(),12.f);draw_status_bar_body(status,dpi,notice);ImGui::PopFont();
}
// 再生中のチャンネルと受信レベル。メッセージ（Running …）の直後に左から並べ、右端の処理モニタのボタン
// （reserved_right）にも重ならないよう、入らないときは1チャンネル分に縮め、それでも入らなければ出さない。
// レベルは電波バー（5段）と dB。dB は雑音床との差（使用状況の「受信レベル」と同じ値）。
void draw_playing_levels(const nlohmann::json& status,float dpi,float reserved_right) {
    if(!status.contains("playing_levels")||!status["playing_levels"].is_array()||status["playing_levels"].empty())return;
    ImGui::PushFont(ui_font(),12.f);
    static const float steps[5]={3.f,6.f,10.f,15.f,20.f};    // 点灯する段の下限（dB）
    const float bar_w=3*dpi,bar_gap=1.5f*dpi,bars_w=5*bar_w+4*bar_gap,gap=6*dpi;
    struct Entry{std::string label,db;int lit;};
    const bool sequential=status.contains("audio")&&status["audio"].value("playback_mode",std::string())=="sequential";
    std::vector<Entry> entries;
    for(const auto& item:status["playing_levels"]) {
        Entry e{item.value("label",std::string()),std::string(),0};
        if(item.contains("db")&&item["db"].is_number()) {
            const int db=item["db"].get<int>();e.db=std::string(item.value("replay",false)?"受信時 ":"")+std::to_string(db)+" dB";
            for(float step:steps)if(db>=step)++e.lit;
            if(e.lit==0)e.lit=0;
        } else e.lit=-1;                                       // レベル不明（スペクトラムなし）
        entries.push_back(e);
    }
    auto width_of=[&](size_t count){
        float w=ImGui::CalcTextSize(sequential?"再生中（順次）":"再生中").x;
        for(size_t k=0;k<count&&k<entries.size();++k) {
            const Entry& e=entries[k];w+=gap*2+ImGui::CalcTextSize(e.label.c_str()).x;
            if(e.lit>=0)w+=gap+bars_w+(e.db.empty()?0:gap/2+ImGui::CalcTextSize(e.db.c_str()).x);
        }
        return w;
    };
    ImGui::SameLine(0,16*dpi);
    const float room=ImGui::GetContentRegionMax().x-reserved_right-12*dpi-ImGui::GetCursorPosX();
    size_t count=entries.size();
    while(count>1&&width_of(count)>room)--count;                // 入らなければ先頭の何件かだけ
    if(width_of(count)<=room) {
        const ImVec2 start=ImGui::GetCursorScreenPos();
        label_text(sequential?"再生中（順次）":"再生中",0x9be59b);
        for(size_t k=0;k<count;++k) {
            const Entry& e=entries[k];
            ImGui::SameLine(0,gap*2);label_text(e.label.c_str(),0x9be59b);
            if(e.lit<0)continue;
            ImGui::SameLine(0,gap);
            const ImVec2 origin=ImGui::GetCursorScreenPos();const float h=ImGui::GetTextLineHeight();
            ImGui::Dummy({bars_w,h});
            const unsigned lit_color=e.lit<=1?0xe05a4a:e.lit==2?0xe0a040:0x6fcf6f;
            for(int b=0;b<5;++b) {
                const float bh=h*(0.35f+0.15f*b),x=origin.x+b*(bar_w+bar_gap);
                ImGui::GetWindowDrawList()->AddRectFilled({x,origin.y+h-bh-1*dpi},{x+bar_w,origin.y+h-1*dpi},
                    ImGui::GetColorU32(ImGui::ColorConvertU32ToFloat4(rgb(b<e.lit?lit_color:0x3a3a44))));
            }
            if(!e.db.empty()){ImGui::SameLine(0,gap/2);label_text(e.db.c_str(),0xc8c8d0);}
        }
        const ImVec2 end={ImGui::GetItemRectMax().x,start.y+ImGui::GetTextLineHeightWithSpacing()};
        if(ImGui::IsMouseHoveringRect(start,end))ImGui::SetTooltip("%s","再生中のチャンネルの受信レベルです。バーは5段（3・6・10・15・20 dB で点灯）。\n数値は雑音床（全チャンネルの中央値）からの差で、使用状況の「受信レベル(dB)」と同じ値です。");
    }
    ImGui::PopFont();
}
void draw_role_menu(ControllerClient& client,const nlohmann::json& status,const Replay& trace,HistorySelection& selection,const std::vector<uint8_t>& roles,float dpi) {
    ImGui::PushFont(ui_font(),12.f);draw_role_menu_body(client,status,trace,selection,roles,dpi);ImGui::PopFont();
}
} // namespace t98
