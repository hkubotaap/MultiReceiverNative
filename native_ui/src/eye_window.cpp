/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// アイパターン (app/eye_pattern_window.py): eye diagrams of the chosen channels while they carry a call.
#include "eye_window.hpp"
#include "eye_model.hpp"
#include "console.hpp"
#include "renderer.hpp"
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <ctime>

namespace t98 {
namespace {
constexpr float GAP=10;
constexpr unsigned BG=0x07060a, TILE=0x0c0a0f, PLOT=0x030204, LINE=0x2c2218, TEXT=0xead9bf, MUTED=0x8f7a5f, FAINT=0x4a3d30,
    ACCENT=0xff9a1f, GOOD=0x5fe08a, FAIR=0xffc04a, POOR=0xff5c5c, HELD=0x2d5866, HELD_TEXT=0x7fd3ea;
ImU32 rgb(unsigned v,int alpha=255){return IM_COL32((v>>16)&255,(v>>8)&255,v&255,alpha);}
ImVec4 color(unsigned v){return ImGui::ColorConvertU32ToFloat4(rgb(v));}
std::string str(const nlohmann::json& j,const char* key){return j.contains(key)&&j[key].is_string()?j[key].get<std::string>():std::string();}
double mono(){return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();}
double wall(){return std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();}
unsigned quality_color(float opening){return opening>=55?GOOD:opening>=25?FAIR:POOR;}
std::string clock_text(double seconds) {
    std::time_t t=static_cast<std::time_t>(seconds);std::tm local{};localtime_s(&local,&t);
    char text[16];std::strftime(text,sizeof(text),"%H:%M:%S",&local);return text;
}
// '3R CH15（呼出）' -> group '3R', chip '15'; 'CH05' -> 'CH', '05'.
std::string group_of(const std::string& label) {
    const size_t space=label.find(' ');
    if(space!=std::string::npos&&label.compare(space+1,2,"CH")==0&&space+3<label.size()&&std::isdigit(static_cast<unsigned char>(label[space+3])))
        return label.substr(0,space);
    return "CH";
}
std::string short_label(const std::string& label) {
    for(size_t at=label.find("CH");at!=std::string::npos;at=label.find("CH",at+2)) {
        size_t end=at+2;while(end<label.size()&&std::isdigit(static_cast<unsigned char>(label[end])))++end;
        if(end>at+2)return label.substr(at+2,end-at-2);
    }
    return label;
}

// 256-entry colour table: black -> ember -> orange -> amber -> white-hot (RGBA bytes).
const std::array<uint32_t,256>& phosphor() {
    static const std::array<uint32_t,256> table=[]{
        struct Stop{int x;int r,g,b;};
        const Stop stops[]={{0,3,2,4},{40,22,6,0},{95,110,34,0},{150,230,100,6},{200,255,170,50},{240,255,228,170},{255,255,252,235}};
        std::array<uint32_t,256> t{};
        for(int v=0;v<256;++v)for(int i=0;i+1<7;++i)if(stops[i].x<=v&&v<=stops[i+1].x) {
            const double f=double(v-stops[i].x)/(stops[i+1].x-stops[i].x);
            auto mix=[&](int a,int b){return static_cast<uint32_t>(std::lround(a+(b-a)*f));};
            t[v]=mix(stops[i].r,stops[i+1].r)|mix(stops[i].g,stops[i+1].g)<<8|mix(stops[i].b,stops[i+1].b)<<16|0xff000000u;break;
        }
        return t;
    }();
    return table;
}
template<class T> void upload(ID3D11Device* device,ID3D11DeviceContext* context,EyeTexture& tex,const T* values,int width,int height) {
    if(!tex.texture||tex.width!=width||tex.height!=height) {
        D3D11_TEXTURE2D_DESC d{};d.Width=width;d.Height=height;d.MipLevels=1;d.ArraySize=1;d.Format=DXGI_FORMAT_R8G8B8A8_UNORM;
        d.SampleDesc.Count=1;d.Usage=D3D11_USAGE_DYNAMIC;d.BindFlags=D3D11_BIND_SHADER_RESOURCE;d.CPUAccessFlags=D3D11_CPU_ACCESS_WRITE;
        tex=EyeTexture{};
        check(device->CreateTexture2D(&d,nullptr,&tex.texture),"Create eye texture");
        check(device->CreateShaderResourceView(tex.texture.Get(),nullptr,&tex.view),"Create eye texture view");
        tex.width=width;tex.height=height;
    }
    D3D11_MAPPED_SUBRESOURCE mapped{};
    check(context->Map(tex.texture.Get(),0,D3D11_MAP_WRITE_DISCARD,0,&mapped),"Map eye texture");
    const auto& table=phosphor();
    for(int y=0;y<height;++y) {
        auto* row=reinterpret_cast<uint32_t*>(static_cast<uint8_t*>(mapped.pData)+y*mapped.RowPitch);
        for(int x=0;x<width;++x)row[x]=table[static_cast<int>(std::clamp(std::lround(static_cast<double>(values[y*width+x])),0L,255L))];
    }
    context->Unmap(tex.texture.Get(),0);
}

// ---- the tile model (EyeTile) ----
using namespace eye_model;
// Reception stopped: a call still on is kept in the history, the live eye goes.
void clear(EyeTile& t,int& next_id) {
    t.call_until=0;finish(t,mono(),next_id);
    t.acc.clear();t.displayed.clear();t.rendered_at=-1;t.figures.reset();t.updated=-1;t.call.reset();t.dirty=true;
}
std::shared_ptr<EyeRecord> last_record(const EyeTile& t){return t.history.empty()?nullptr:t.history.back();}
enum class EyeMode{Live,Ended,History,Idle};
struct Shown{EyeMode mode;std::shared_ptr<EyeRecord> record;};
Shown shown(const EyeTile& t,double now) {
    if(t.viewing)return {EyeMode::History,t.viewing};
    if(calling(t,now)||(live(t,now)&&t.history.empty()))return {EyeMode::Live,nullptr};
    if(auto record=last_record(t))return {EyeMode::Ended,record};
    return {EyeMode::Idle,nullptr};
}

// ---- drawing ----
ImFont* font(){return legacy_font(6);}
ImVec2 text_size(float size,const std::string& s){return font()->CalcTextSizeA(size,FLT_MAX,0,s.c_str());}
void text(ImDrawList* d,float size,ImVec2 p,ImU32 col,const std::string& s){d->AddText(font(),size,p,col,s.c_str());}
void dashed(ImDrawList* d,ImVec2 a,ImVec2 b,ImU32 col,float dash,float gap) {
    const float length=std::hypot(b.x-a.x,b.y-a.y);if(length<=0)return;
    const ImVec2 u{(b.x-a.x)/length,(b.y-a.y)/length};
    for(float s=0;s<length;s+=dash+gap){const float e=std::min(s+dash,length);d->AddLine({a.x+u.x*s,a.y+u.y*s},{a.x+u.x*e,a.y+u.y*e},col);}
}

struct Context { ID3D11Device* device; ID3D11DeviceContext* context; float dpi; };

void draw_plot(ImDrawList* d,const Context& c,ImVec2 p0,ImVec2 p1,EyeTile& t,const Shown& view,float small_px) {
    d->AddRectFilled(p0,p1,rgb(PLOT),5*c.dpi);
    ID3D11ShaderResourceView* texture=nullptr;
    if(view.record) {
        auto& r=*view.record;
        if(!r.texture.view)upload(c.device,c.context,r.texture,r.image.data(),r.width,r.height);
        texture=r.texture.view.Get();
    } else if(!t.acc.empty()) {
        if(smooth(t,mono())||t.dirty){upload(c.device,c.context,t.live_texture,t.displayed.data(),t.width,t.height);t.dirty=false;}
        texture=t.live_texture.view.Get();
    }
    if(texture) {
        d->AddImageRounded(ImTextureRef(texture),p0,p1,{0,0},{1,1},IM_COL32_WHITE,5*c.dpi);
        const float g=2*c.dpi;d->PushClipRect(p0,p1,true);   // bloom: the same image a little larger and faint
        d->AddImage(ImTextureRef(texture),{p0.x-g,p0.y-g},{p1.x+g,p1.y+g},{0,0},{1,1},IM_COL32(255,255,255,46));
        d->PopClipRect();
    }
    // graticule: levels +-1 / +-3, decision thresholds 0 / +-2, symbol instants
    const float span=view.record?4.5f:(t.figures?t.figures->range:4.5f);
    auto y_of=[&](float level){return p0.y+(span-level)/(2*span)*(p1.y-p0.y);};
    for(int level:{-3,-1,1,3})dashed(d,{p0.x,y_of(level)},{p1.x,y_of(level)},IM_COL32(255,154,31,34),1.5f*c.dpi,3*c.dpi);
    for(int level:{-2,0,2})dashed(d,{p0.x,y_of(level)},{p1.x,y_of(level)},IM_COL32(255,154,31,level==0?70:34),5*c.dpi,4*c.dpi);
    for(float f:{.25f,.75f}){const float x=p0.x+f*(p1.x-p0.x);dashed(d,{x,p0.y},{x,p1.y},IM_COL32(255,154,31,70),6*c.dpi,3*c.dpi);}
    if(!texture) {
        const std::string none="— 信号なし —";const ImVec2 s=text_size(small_px,none);
        text(d,small_px,{(p0.x+p1.x-s.x)*.5f,(p0.y+p1.y-s.y)*.5f},rgb(FAINT),none);
    } else if(view.mode==EyeMode::Ended||view.mode==EyeMode::History) {   // tag: a whole call, not the live signal
        const std::string tag="通話全体";const ImVec2 s=text_size(small_px,tag);
        const ImVec2 b0{p0.x+6*c.dpi,p0.y+6*c.dpi},b1{b0.x+s.x+14*c.dpi,b0.y+s.y+4*c.dpi};
        d->AddRectFilled(b0,b1,IM_COL32(8,28,36,210),4*c.dpi);text(d,small_px,{b0.x+7*c.dpi,b0.y+2*c.dpi},rgb(HELD_TEXT),tag);
    }
    d->AddRect(p0,p1,rgb(LINE),5*c.dpi);
}

void draw_figures(ImDrawList* d,const Context& c,ImVec2 p0,ImVec2 p1,const EyeTile& t,const Shown& view,bool big,float small_px) {
    char buffer[96];
    std::optional<EyeFigures> f;
    if(view.record)f=EyeFigures{view.record->open,view.record->spread,view.record->offset_hz,4.5f,false};else f=t.figures;
    const float h=p1.y-p0.y,w=p1.x-p0.x;
    if(!f){std::snprintf(buffer,sizeof(buffer),"%.5f MHz",t.frequency/1e6);text(d,small_px,{p0.x,p0.y+(h-small_px)*.5f},rgb(FAINT),buffer);return;}
    const int alpha=view.mode==EyeMode::Idle?110:255;const unsigned q=quality_color(f->open);
    const float meter_w=w*(big?.30f:.34f),value=(big?26.f:17.f)*c.dpi;
    text(d,small_px,{p0.x,p0.y+h*.42f-small_px},rgb(MUTED),"開口率");
    std::snprintf(buffer,sizeof(buffer),"%.0f%%",f->open);text(d,value,{p0.x,p0.y+h*.30f+(h*.70f-value)*.5f},rgb(q,alpha),buffer);
    // meter bar; a finished call also shows its min-max range (and the % is its median)
    const float cy=(p0.y+p1.y)*.5f+(view.record?3:-3)*c.dpi,bx=p0.x+meter_w,bw=w*.26f,bh=6*c.dpi;
    d->AddRectFilled({bx,cy},{bx+bw,cy+bh},rgb(0x1d1712),3*c.dpi);
    d->AddRectFilled({bx,cy},{bx+bw*std::clamp(f->open/100.f,0.f,1.f),cy+bh},rgb(q,alpha),3*c.dpi);
    if(view.record) {
        const auto& r=*view.record;
        d->AddRectFilled({bx+bw*r.open_min/100,cy-3*c.dpi},{bx+bw*r.open_min/100+std::max(2.f,bw*(r.open_max-r.open_min)/100),cy-1*c.dpi},rgb(q,90),1);
        std::snprintf(buffer,sizeof(buffer),big?"中央値・幅 %.0f–%.0f%%":"幅 %.0f–%.0f%%",r.open_min,r.open_max);
        const ImVec2 s=text_size(small_px,buffer);text(d,small_px,{bx+(bw-s.x)*.5f,cy-4*c.dpi-s.y-2*c.dpi},rgb(MUTED),buffer);
    }
    // spread / centre
    char line1[48],line2[48];std::snprintf(line1,sizeof(line1),"ばらつき %.0f%%",f->spread);std::snprintf(line2,sizeof(line2),"中心 %+.0f Hz",f->offset_hz);
    const ImU32 col=rgb(view.mode!=EyeMode::Idle?TEXT:MUTED);
    const float top=(p0.y+p1.y)*.5f-small_px;
    text(d,small_px,{p1.x-text_size(small_px,line1).x,top},col,line1);text(d,small_px,{p1.x-text_size(small_px,line2).x,top+small_px},col,line2);
}

// Large view: this channel's last calls as thumbnails; click one to see it.
void draw_strip(ImDrawList* d,const Context& c,ImVec2 p0,ImVec2 p1,EyeTile& t,float small_px) {
    const float h=p1.y-p0.y;
    text(d,small_px,{p0.x,p0.y+(h-small_px)*.5f},rgb(MUTED),"通話の履歴");
    float x=p0.x+80*c.dpi;
    if(t.history.empty()){text(d,small_px,{x,p0.y+(h-small_px)*.5f},rgb(MUTED),"まだ記録された通話はありません（通話が終わると残ります）");return;}
    const ImVec2 size{h*1.45f,h};
    std::vector<std::shared_ptr<EyeRecord>> entries{nullptr};
    for(auto it=t.history.rbegin();it!=t.history.rend();++it)entries.push_back(*it);
    for(const auto& record:entries) {
        if(x+size.x>p1.x)break;
        const ImVec2 r0{x,p0.y},r1{x+size.x,p1.y};const bool selected=record==t.viewing;
        d->AddRectFilled(r0,r1,rgb(PLOT),4*c.dpi);
        std::string label;ImU32 col;
        if(record) {
            if(!record->texture.view)upload(c.device,c.context,record->texture,record->image.data(),record->width,record->height);
            d->AddImage(ImTextureRef(record->texture.view.Get()),{r0.x+1,r0.y+1},{r1.x-1,r1.y-18*c.dpi});
            char buffer[48];std::snprintf(buffer,sizeof(buffer),"%s  %.0f%%",clock_text(record->ended).c_str(),record->open);
            label=buffer;col=rgb(quality_color(record->open));
        } else {
            label=t.call?"ライブ":"最新";col=rgb(ACCENT);
            const ImVec2 s=text_size(small_px*1.4f,"▶");text(d,small_px*1.4f,{(r0.x+r1.x-s.x)*.5f,(r0.y+r1.y-18*c.dpi-s.y)*.5f},col,"▶");
        }
        const ImVec2 s=text_size(small_px,label);text(d,small_px,{(r0.x+r1.x-s.x)*.5f,r1.y-small_px-3*c.dpi},col,label);
        d->AddRect(r0,r1,rgb(selected?ACCENT:LINE),4*c.dpi,0,selected?2.f:1.f);
        ImGui::SetCursorScreenPos(r0);ImGui::PushID(record?record->id:0);
        if(ImGui::InvisibleButton("strip",size))t.viewing=record;
        ImGui::PopID();
        x+=size.x+6*c.dpi;
    }
}

// One channel: header, phosphor eye with graticule, figures. Returns true on a double click.
bool draw_tile(const Context& c,EyeTile& t,ImVec2 p0,ImVec2 p1,double now) {
    auto* d=ImGui::GetWindowDrawList();
    const bool is_live=live(t,now),is_calling=calling(t,now);const Shown view=shown(t,now);
    const float dpi=c.dpi,rounding=9*dpi;
    d->AddRectFilled(p0,p1,rgb(TILE),rounding);
    if(is_calling&&view.mode==EyeMode::Live) {   // glowing rim while the channel carries a call
        for(auto [w,a]:{std::pair{5.f,26},{3.f,60},{1.2f,200}})d->AddRect(p0,p1,rgb(ACCENT,a),rounding,0,w*dpi);
    } else d->AddRect(p0,p1,rgb(view.mode==EyeMode::Ended||view.mode==EyeMode::History?HELD:LINE),rounding,0,1.2f*dpi);
    if(p1.x-p0.x<160*dpi) {
        const float pad=4*dpi;
        text(d,11*dpi,{p0.x+pad,p0.y+3*dpi},rgb(is_calling?ACCENT:TEXT),short_label(t.label));
        draw_plot(d,c,{p0.x+pad,p0.y+18*dpi},{p1.x-pad,p1.y-pad},t,view,8*dpi);
        ImGui::SetCursorScreenPos(p0);ImGui::PushID(t.index);
        ImGui::InvisibleButton("tile",{p1.x-p0.x,p1.y-p0.y});
        const bool clicked=ImGui::IsItemHovered()&&ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left);
        if(ImGui::IsItemHovered())ImGui::SetTooltip("%s  %.5f MHz",t.label.c_str(),t.frequency/1e6);
        ImGui::PopID();return clicked;
    }
    const bool big=p1.y-p0.y>400*dpi;
    const float pad=(big?14:10)*dpi,title=(big?20.f:14.f)*dpi,small_px=(big?13.f:11.f)*dpi;
    const float header_h=(big?34:24)*dpi,footer_h=(big?46:34)*dpi,strip_h=big?92*dpi:0;
    text(d,title,{p0.x+pad,p0.y+6*dpi+(header_h-title)*.5f},rgb(is_live||view.record?TEXT:MUTED),t.label);
    std::string status;unsigned tint;char buffer[96];
    if(view.mode==EyeMode::History){std::snprintf(buffer,sizeof(buffer),"履歴  %s（%.1f秒）",clock_text(view.record->ended).c_str(),view.record->ended-view.record->started);status=buffer;tint=HELD_TEXT;}
    else if(is_calling){std::snprintf(buffer,sizeof(buffer),"● 受信中  %.0f秒",t.call?wall()-t.call->started+.25:0.);status=buffer;tint=ACCENT;}
    else if(view.mode==EyeMode::Ended){std::snprintf(buffer,sizeof(buffer),"終了 %s（%.1f秒）",clock_text(view.record->ended).c_str(),view.record->ended-view.record->started);status=buffer;tint=HELD_TEXT;}
    else if(is_live){status="雑音";tint=MUTED;}
    else {status="待機";tint=FAINT;}
    text(d,small_px,{p1.x-pad-text_size(small_px,status).x,p0.y+6*dpi+(header_h-small_px)*.5f},rgb(tint),status);
    const ImVec2 plot0{p0.x+pad,p0.y+header_h+8*dpi},plot1{p1.x-pad,p1.y-footer_h-strip_h-6*dpi};
    ImGui::SetCursorScreenPos(p0);ImGui::PushID(t.index);
    ImGui::InvisibleButton("tile",{p1.x-p0.x,std::max(1.f,p1.y-p0.y-strip_h-6*dpi)});
    const bool double_clicked=ImGui::IsItemHovered()&&ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left);
    if(ImGui::IsItemHovered())ImGui::SetTooltip("%s  %.5f MHz\nダブルクリックで%s",t.label.c_str(),t.frequency/1e6,big?"一覧に戻ります":"大きく表示（通話の履歴つき）");
    draw_plot(d,c,plot0,plot1,t,view,small_px);
    draw_figures(d,c,{plot0.x,plot1.y+4*dpi},{plot1.x,plot1.y+4*dpi+footer_h},t,view,big,small_px);
    if(big)draw_strip(d,c,{p0.x+pad,p1.y-strip_h-6*dpi},{p1.x-pad,p1.y-6*dpi},t,small_px);
    ImGui::PopID();
    return double_clicked;
}

// Packets: u8 version, u16 call count, u16 calls…, u16 eye count, eyes (u16 index, w, h; f32 open, spread, offset, range; u8 active; image).
template<class T> bool take(const std::vector<uint8_t>& b,size_t& at,T& value){if(at+sizeof(T)>b.size())return false;std::memcpy(&value,b.data()+at,sizeof(T));at+=sizeof(T);return true;}

int keep_seconds(const nlohmann::json& eye){return eye.value("keep_seconds",300);}

// Channels to lay out (frequency order): calls and finished calls kept on screen; with
// 受信中の ch だけ並べる off, every chosen channel.
std::vector<int> shown_indices(EyeWindowState& s,const nlohmann::json& eye,const std::map<int,double>& freq,double now) {
    std::vector<int> selected(s.selection.begin(),s.selection.end());
    auto by_freq=[&](int a,int b){auto fa=freq.count(a)?freq.at(a):a,fb=freq.count(b)?freq.at(b):b;return fa<fb;};
    std::sort(selected.begin(),selected.end(),by_freq);
    if(!eye.value("only_calls",true))return selected;
    const int keep=keep_seconds(eye);const double w=wall();
    std::vector<int> out;
    for(int index:selected) {
        auto found=s.tiles.find(index);
        const bool in_call=s.calls.count(index)||(found!=s.tiles.end()&&calling(found->second,now));
        if(in_call){out.push_back(index);continue;}
        auto record=found!=s.tiles.end()?last_record(found->second):nullptr;
        if(!record||record->ended<s.cleared_at||(keep&&w-record->ended>keep))continue;
        out.push_back(index);
    }
    return out;
}
// A channel keeps its grid position while shown; one that leaves leaves a gap the next new one fills.
void place(EyeWindowState& s,const std::vector<int>& shown,bool compact) {
    std::vector<int> slots;
    if(!compact)for(int index:s.slots)slots.push_back(std::find(shown.begin(),shown.end(),index)!=shown.end()?index:-1);
    for(int index:shown) {
        if(std::find(slots.begin(),slots.end(),index)!=slots.end())continue;
        auto gap=std::find(slots.begin(),slots.end(),-1);
        if(gap!=slots.end())*gap=index;else slots.push_back(index);
    }
    while(!slots.empty()&&slots.back()==-1)slots.pop_back();
    s.slots=slots;
}

bool chip(const char* label,bool on,bool call,float dpi,const char* tip) {
    ImGui::PushStyleColor(ImGuiCol_Button,ui::color(on?ui::BUTTON_SELECTED:ui::BUTTON));
    ImGui::PushStyleColor(ImGuiCol_ButtonHovered,ui::color(ui::BUTTON_HOVER));
    ImGui::PushStyleColor(ImGuiCol_Text,on?color(0xffcf8a):color(MUTED));
    ImGui::PushStyleColor(ImGuiCol_Border,call?color(GOOD):on?color(0x8a5a20):color(LINE));
    ImGui::PushStyleVar(ImGuiStyleVar_FrameBorderSize,call?2.f:1.f);
    const bool pressed=ImGui::Button(label,{34*dpi,0}); // channel chips retain their live-call border
    if(tip)ImGui::SetItemTooltip("%s",tip);
    ImGui::PopStyleVar();ImGui::PopStyleColor(4);
    return pressed;
}
}  // namespace

void eye_window_visible(ControllerClient& client,EyeWindowState& s,bool visible) {
    if(!visible&&s.sent_open){client.command({{"action","eye"},{"open",false}});s.sent_open=false;}
}

void draw_eye_window(ControllerClient& client,const nlohmann::json& status,float dpi,ID3D11Device* device,
                     ID3D11DeviceContext* context,EyeWindowState& s) {
    auto packets=client.eye_packets();
    if(!s.open){if(s.sent_open){client.command({{"action","eye"},{"open",false}});s.sent_open=false;}return;}
    if(!s.sent_open){client.command({{"action","eye"},{"open",true}});s.sent_open=true;}
    if(!status.contains("eye")||!status["eye"].is_object()||!status["eye"].value("open",false))return;   // waits for the first status
    const auto& eye=status["eye"];const double now=mono();
    int next_id=s.next_record;
    // Raster: labels per channel index; a new raster starts afresh.
    std::map<int,std::string> labels;std::map<int,double> freq;
    for(const auto& item:eye["labels"]){labels[item[0].get<int>()]=item[1].get<std::string>();freq[item[0].get<int>()]=item[2].get<double>();}
    const std::string raster=labels.empty()?"":std::to_string(freq.begin()->second)+"_"+std::to_string(labels.size());
    if(raster!=s.raster){s.raster=raster;s.tiles.clear();s.slots.clear();s.selection_loaded=false;s.focus=-1;s.calls.clear();}
    std::set<int> status_selection;for(const auto& i:eye["selection"])status_selection.insert(i.get<int>());
    if(!s.selection_loaded||status_selection!=s.status_selection){s.selection=status_selection;s.status_selection=status_selection;s.selection_loaded=true;}
    auto send_selection=[&]{client.command({{"action","eye"},{"selection",std::vector<int>(s.selection.begin(),s.selection.end())}});s.status_selection=s.selection;};
    // Source: what the backend can draw; anything but ok clears the live eyes (history stays).
    const std::string source=str(eye,"source");
    if(source!=s.source){s.source=source;if(source!="ok"){for(auto& [i,t]:s.tiles)clear(t,next_id);s.calls.clear();}}
    const float persistence=(s.persistence>=0?s.persistence:eye.value("persistence",60))/100.f;
    auto tile=[&](int index)->EyeTile&{
        auto [it,added]=s.tiles.try_emplace(index);
        if(added){it->second.index=index;it->second.label=labels.count(index)?labels[index]:"CH"+std::to_string(index+1);
                  it->second.frequency=freq.count(index)?freq[index]:0;
                  if(auto held=s.call_until.find(index);held!=s.call_until.end()){it->second.call_until=held->second;s.call_until.erase(held);}}
        return it->second;
    };
    bool compact=false;
    for(const auto& b:packets) {
        size_t at=0;uint8_t version=0;uint16_t count=0;
        if(!take(b,at,version)||version!=1||!take(b,at,count))continue;
        std::set<int> calls;bool ok=true;
        for(int i=0;i<count&&ok;++i){uint16_t v;ok=take(b,at,v);calls.insert(v);}
        uint16_t eyes=0;if(!ok||!take(b,at,eyes))continue;
        s.calls=calls;
        for(int index:calls){if(auto it=s.tiles.find(index);it!=s.tiles.end())it->second.call_until=now+CALL_HOLD_SEC;else s.call_until[index]=now+CALL_HOLD_SEC;}
        for(int i=0;i<eyes;++i) {
            uint16_t index,w,h;float open,spread,offset,range;uint8_t active;
            if(!take(b,at,index)||!take(b,at,w)||!take(b,at,h)||!take(b,at,open)||!take(b,at,spread)||!take(b,at,offset)||!take(b,at,range)||!take(b,at,active))break;
            const size_t n=static_cast<size_t>(w)*h;if(at+n>b.size()||!n)break;
            if(!s.paused&&labels.count(index)&&s.selection.count(index))
                feed(tile(index),b.data()+at,w,h,EyeFigures{open,spread,offset,range,active!=0},now,persistence,wall());
            at+=n;
        }
    }
    // Channel cards in a call keep their hold while OPEN.
    for(int index:s.calls){if(auto it=s.tiles.find(index);it!=s.tiles.end())it->second.call_until=now+CALL_HOLD_SEC;else s.call_until[index]=now+CALL_HOLD_SEC;}
    if(!s.paused&&now-s.last_fade>=.1) {   // the 100 ms tick: finished calls become records, idle eyes fade
        s.last_fade=now;
        for(auto& [i,t]:s.tiles)finish(t,now,next_id);
        for(int index:s.slots)if(index>=0)if(auto it=s.tiles.find(index);it!=s.tiles.end()&&it->second.history.empty())fade(it->second,now);
    }

    const ImGuiViewport* view=ImGui::GetMainViewport();
    ImGui::SetNextWindowSize({std::min(1220*dpi*.8f,view->WorkSize.x-20),std::min(800*dpi*.85f,view->WorkSize.y-20)},ImGuiCond_Appearing);
    ImGui::SetNextWindowPos({view->WorkPos.x+view->WorkSize.x*.5f,view->WorkPos.y+view->WorkSize.y*.5f},ImGuiCond_Appearing,{.5f,.5f});
    ImGui::PushFont(legacy_font(6),12.f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg,color(BG));ImGui::PushStyleColor(ImGuiCol_ChildBg,color(BG));ImGui::PushStyleColor(ImGuiCol_Border,ui::color(ui::FIELD_BORDER));
    ImGui::PushStyleColor(ImGuiCol_TitleBg,color(0x110f14));ImGui::PushStyleColor(ImGuiCol_TitleBgActive,color(0x23180d));
    ImGui::PushStyleColor(ImGuiCol_Button,ui::color(ui::BUTTON));ImGui::PushStyleColor(ImGuiCol_ButtonHovered,ui::color(ui::BUTTON_HOVER));ImGui::PushStyleColor(ImGuiCol_ButtonActive,ui::color(ui::BUTTON_ACTIVE));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowBorderSize,1.f);ImGui::PushStyleVar(ImGuiStyleVar_FramePadding,{6*dpi,2*dpi});
    if(ImGui::Begin("アイパターン###eye_pattern",&s.open,ImGuiWindowFlags_NoCollapse|ImGuiWindowFlags_NoSavedSettings)) {
        int live_calls=0;for(auto& [i,t]:s.tiles)live_calls+=calling(t,now);
        // header: brand, title, pills
        auto* d=ImGui::GetWindowDrawList();const ImVec2 h0=ImGui::GetCursorScreenPos();
        text(d,10*dpi,h0,rgb(ACCENT),"EYE PATTERN");text(d,20*dpi,{h0.x,h0.y+12*dpi},rgb(TEXT),"アイパターン");
        auto pill=[&](const std::string& label,bool hot,float right)->float{
            const ImVec2 sz=text_size(12*dpi,label);const float w=sz.x+20*dpi,x=right-w;
            d->AddRectFilled({x,h0.y+8*dpi},{right,h0.y+30*dpi},rgb(hot?0x3a2610:0x110f14),11*dpi);
            d->AddRect({x,h0.y+8*dpi},{right,h0.y+30*dpi},rgb(hot?ACCENT:LINE),11*dpi);
            text(d,12*dpi,{x+10*dpi,h0.y+19*dpi-sz.y*.5f},rgb(hot?0xffcf8a:TEXT),label);return x-8*dpi;};
        char buffer[64];const float right=h0.x+ImGui::GetContentRegionAvail().x;
        if(s.paused)std::snprintf(buffer,sizeof(buffer),"‖ 一時停止中");else std::snprintf(buffer,sizeof(buffer),live_calls?"● 受信中 %d ch":"受信中 %d ch",live_calls);
        float x=pill(buffer,live_calls||s.paused,right);
        std::snprintf(buffer,sizeof(buffer),"監視 %zu ch",s.selection.size());pill(buffer,false,x);
        ImGui::Dummy({0,38*dpi});
        // controls
        ImGui::PushStyleColor(ImGuiCol_Button,ui::color(s.picker?ui::BUTTON_SELECTED:ui::BUTTON));
        if(ui::button(s.picker?"監視する ch ▴":"監視する ch ▾"))s.picker=!s.picker;
        ImGui::PopStyleColor();ImGui::SetItemTooltip("アイパターンを描く ch を選びます。");
        ImGui::SameLine(0,12*dpi);bool only_calls=eye.value("only_calls",true);
        if(fusion_checkbox("受信中の ch だけ並べる",&only_calls,"オフにすると、選んだ ch をすべて並べます。")){client.command({{"action","eye"},{"only_calls",only_calls}});compact=true;}
        ImGui::SameLine(0,12*dpi);ImGui::AlignTextToFramePadding();ImGui::TextColored(color(MUTED),"終わった通話を残す");ImGui::SameLine();
        std::string keep_label;for(const auto& k:eye["keep_choices"])if(k[1].get<int>()==keep_seconds(eye))keep_label=k[0];
        ImGui::SetNextItemWidth(90*dpi);
        if(ImGui::BeginCombo("##keep",keep_label.c_str())) {
            for(const auto& k:eye["keep_choices"])if(ImGui::Selectable(k[0].get<std::string>().c_str(),k[1].get<int>()==keep_seconds(eye)))
                client.command({{"action","eye"},{"keep_seconds",k[1]}});
            ImGui::EndCombo();
        }
        ImGui::SetItemTooltip("通話が終わっても、その通話全体のアイパターンをこの時間だけ一覧に残します。");
        ImGui::SameLine();if(ui::button("終了分を消す")){s.cleared_at=wall();compact=true;}   // the only time the list is packed again
        ImGui::SetItemTooltip("終わった通話のタイルを一覧から外します（各 ch の履歴は拡大表示で見られます）。");
        ImGui::SameLine();
        ImGui::PushStyleColor(ImGuiCol_Button,ui::color(s.paused?ui::BUTTON_SELECTED:ui::BUTTON));
        if(ui::button(s.paused?"▶ 再開":"‖ 一時停止"))s.paused=!s.paused;
        ImGui::PopStyleColor();ImGui::SetItemTooltip("画面を止めて、じっくり見られるようにします。もう一度押すと再開します。");
        // right side: 残光, サイズ
        const float size_w=(3*28+140)*dpi+3*ImGui::GetStyle().ItemSpacing.x,slider_w=110*dpi;
        const float block=text_size(12*dpi,"残光").x+slider_w+text_size(12*dpi,"サイズ").x+size_w+5*ImGui::GetStyle().ItemSpacing.x+12*dpi;
        if(ImGui::GetWindowContentRegionMax().x-(ImGui::GetItemRectMax().x-ImGui::GetWindowPos().x)>block+ImGui::GetStyle().ItemSpacing.x)
            ImGui::SameLine(ImGui::GetWindowContentRegionMax().x-block);
        ImGui::AlignTextToFramePadding();ImGui::TextColored(color(MUTED),"残光");ImGui::SameLine();
        int value=s.persistence>=0?s.persistence:eye.value("persistence",60);ImGui::SetNextItemWidth(slider_w);
        if(ImGui::SliderInt("##persistence",&value,0,90,""))s.persistence=value;
        ImGui::SetItemTooltip("ライブのアイパターンに前の像を残す割合です（%d%%）。",value);
        if(ImGui::IsItemDeactivatedAfterEdit()){client.command({{"action","eye"},{"persistence",value}});}
        if(!ImGui::IsItemActive()&&s.persistence>=0&&eye.value("persistence",60)==s.persistence)s.persistence=-1;
        ImGui::SameLine(0,12*dpi);ImGui::TextColored(color(MUTED),"サイズ");
        const std::string size=str(eye,"tile_size");
        const int stored_width=eye.value("tile_width",0);
        int tile_width=s.tile_width>=0?s.tile_width:stored_width>0?std::clamp(stored_width,80,640):size=="S"?210:size=="L"?380:280;
        ImGui::SameLine();ImGui::SetNextItemWidth(140*dpi);
        if(ImGui::SliderInt("##eye_size",&tile_width,80,640,"%d px",ImGuiSliderFlags_AlwaysClamp))s.tile_width=tile_width;
        ImGui::SetItemTooltip("カードの幅を連続調整します。高さも追従します。Ctrl＋クリックで数値を入力できます。");
        if(ImGui::IsItemDeactivatedAfterEdit())client.command({{"action","eye"},{"tile_width",tile_width}});
        if(!ImGui::IsItemActive()&&s.tile_width==stored_width)s.tile_width=-1;
        for(const char* key:{"S","M","L"}) {
            const bool selected=tile_width==(key[0]=='S'?210:key[0]=='L'?380:280);
            ImGui::SameLine();ImGui::PushStyleColor(ImGuiCol_Button,ui::color(selected?ui::BUTTON_SELECTED:ui::BUTTON));
            ImGui::PushStyleColor(ImGuiCol_Text,selected?color(0xffcf8a):color(TEXT));
            if(ui::button(key,{28*dpi,0})){s.tile_width=key[0]=='S'?210:key[0]=='L'?380:280;tile_width=s.tile_width;client.command({{"action","eye"},{"tile_size",key},{"tile_width",tile_width}});}
            ImGui::PopStyleColor(2);
        }
        // channel picker: chips per channel, grouped by band block
        if(s.picker) {
            ImGui::PushStyleColor(ImGuiCol_ChildBg,color(0x0e0c12));
            ImGui::BeginChild("picker",{0,0},ImGuiChildFlags_Borders|ImGuiChildFlags_AutoResizeY|ImGuiChildFlags_AlwaysUseWindowPadding);
            ImGui::AlignTextToFramePadding();ImGui::TextColored(color(MUTED),"監視する ch  %zu / %zu",s.selection.size(),labels.size());
            ImGui::SameLine(0,16*dpi);bool idle=eye.value("include_idle",false);
            if(fusion_checkbox("信号なしも描く（雑音・CPU増）",&idle,"通話のない ch の雑音もアイパターンに描きます（CPUを多く使います）。"))
                client.command({{"action","eye"},{"include_idle",idle}});
            ImGui::SameLine(0,16*dpi);
            if(ui::button("すべて")){for(auto& [i,l]:labels)s.selection.insert(i);send_selection();compact=true;}
            ImGui::SameLine();if(ui::button("すべて解除")){s.selection.clear();send_selection();compact=true;}
            ImGui::SameLine();if(ui::button("受信中の ch を追加")){for(int i:s.calls)if(labels.count(i))s.selection.insert(i);send_selection();compact=true;}
            std::vector<std::pair<std::string,std::vector<int>>> groups;
            for(auto& [i,l]:labels){const std::string g=group_of(l);if(groups.empty()||groups.back().first!=g)groups.push_back({g,{}});groups.back().second.push_back(i);}
            const float head_w=48*dpi;
            for(auto& [g,members]:groups) {
                ImGui::PushID(g.c_str());
                if(ui::button(g.c_str(),{head_w,0})) {
                    const bool all=std::all_of(members.begin(),members.end(),[&](int i){return s.selection.count(i)>0;});
                    for(int i:members)if(all)s.selection.erase(i);else s.selection.insert(i);
                    send_selection();compact=true;
                }
                ImGui::SetItemTooltip("%s を まとめて切り替え",g.c_str());
                const float left=ImGui::GetCursorPosX()+head_w+ImGui::GetStyle().ItemSpacing.x,limit=ImGui::GetWindowContentRegionMax().x;
                ImGui::SameLine();bool first=true;
                for(int i:members) {
                    const float w=34*dpi;
                    if(!first){if(ImGui::GetItemRectMax().x-ImGui::GetWindowPos().x+4*dpi+w>limit){ImGui::SetCursorPosX(left);}else ImGui::SameLine(0,4*dpi);}
                    else ImGui::SetCursorPosX(left);
                    first=false;ImGui::PushID(i);
                    if(chip(short_label(labels[i]).c_str(),s.selection.count(i)>0,s.calls.count(i)>0,dpi,labels[i].c_str())) {
                        if(s.selection.count(i))s.selection.erase(i);else s.selection.insert(i);
                        send_selection();compact=true;
                    }
                    ImGui::PopID();
                }
                ImGui::PopID();
            }
            ImGui::EndChild();ImGui::PopStyleColor();
        }
        // the board
        std::vector<int> shown=shown_indices(s,eye,freq,now);
        place(s,shown,compact||!eye.value("only_calls",true));
        if(s.focus>=0&&std::find(s.slots.begin(),s.slots.end(),s.focus)==s.slots.end())s.focus=-1;
        std::string message;
        if(source=="stopped")message="受信を開始すると、選んだ ch の通話中にアイパターンを表示します。";
        else if(source=="client")message="フレーム配信のクライアントでは表示できません（波形を受信しないため）。";
        else if(source=="server")message="RFデータ配信サーバでは表示しません。配信を受けるクライアント側で表示してください。";
        else if(s.selection.empty())message="監視する ch が選ばれていません。「監視する ch ▾」から選んでください。";
        else if(s.slots.empty())message="受信中の ch はまだありません。通話が始まると、ここに並びます（終わった通話もしばらく残ります）。";
        const float legend_h=ImGui::GetTextLineHeightWithSpacing()*2.6f;
        ImGui::BeginChild("board",{0,std::max(120*dpi,ImGui::GetContentRegionAvail().y-legend_h)},ImGuiChildFlags_None);
        const Context c{device,context,dpi};
        const ImVec2 origin=ImGui::GetCursorScreenPos();const float width=ImGui::GetContentRegionAvail().x;
        if(!message.empty()&&s.slots.empty()) {
            ImGui::SetCursorPos({40*dpi,40*dpi});ImGui::PushTextWrapPos(width-40*dpi);
            ImGui::PushFont(legacy_font(6),14.f);ImGui::TextColored(color(MUTED),"%s",message.c_str());ImGui::PopFont();ImGui::PopTextWrapPos();
        } else if(s.focus>=0) {
            const float h=std::max(380*dpi,ImGui::GetContentRegionAvail().y-2*GAP*dpi);
            const ImVec2 p0{origin.x+GAP*dpi,origin.y+GAP*dpi};
            if(draw_tile(c,tile(s.focus),p0,{p0.x+width-2*GAP*dpi,p0.y+h},now))s.focus=-1;
            ImGui::SetCursorScreenPos(origin);ImGui::Dummy({width,h+2*GAP*dpi});
            if(ImGui::IsWindowFocused(ImGuiFocusedFlags_RootAndChildWindows)&&ImGui::IsKeyPressed(ImGuiKey_Escape))s.focus=-1;
        } else {
            const float gap=GAP*dpi;
            const float tw=tile_width*dpi,th=(tile_width*.8f+4)*dpi;
            const int columns=std::max(1,static_cast<int>((width-gap)/(tw+gap)));
            const float w=std::max(1.f,std::min(tw,width-2*gap));
            for(size_t position=0;position<s.slots.size();++position) {
                const int row=static_cast<int>(position)/columns,column=static_cast<int>(position)%columns;
                const ImVec2 p0{origin.x+gap+column*(w+gap),origin.y+gap+row*(th+gap)},p1{p0.x+w,p0.y+th};
                if(s.slots[position]<0){ImGui::GetWindowDrawList()->AddRect(p0,p1,rgb(LINE,160),9*dpi);continue;}   // a gap keeps the others in place
                if(draw_tile(c,tile(s.slots[position]),p0,p1,now))s.focus=s.slots[position];
            }
            const int rows=(static_cast<int>(s.slots.size())+columns-1)/columns;
            ImGui::SetCursorScreenPos(origin);ImGui::Dummy({width,gap+rows*(th+gap)});
        }
        ImGui::EndChild();
        ImGui::PushStyleColor(ImGuiCol_Text,color(MUTED));
        ImGui::TextWrapped("開口率: 3つの目のうち最も狭い目の開き（100%%=きれい）　ばらつき: シンボルのレベルからのずれ　中心: レベル中心の周波数ずれ　｜　縦線=シンボル点、点線=±1/±3 レベル\n"
                           "通話が終わると、その通話全体の目を青い枠で残します（開口率は中央値と幅）。ダブルクリックで拡大し、その ch の通話の履歴（最新12件）を選んで見られます。");
        ImGui::PopStyleColor();
    }
    ImGui::End();
    ImGui::PopStyleVar(2);ImGui::PopStyleColor(8);ImGui::PopFont();
    s.next_record=next_id;
}
}  // namespace t98
