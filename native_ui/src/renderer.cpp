/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "renderer.hpp"
#include <wincodec.h>
#include "legacy_design.hpp"
#include "gdi_font.hpp"
#include <filesystem>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <stdexcept>

namespace t98 {
void check(HRESULT hr, const char* operation) {
    if (FAILED(hr)) { char code[24]; std::snprintf(code, sizeof(code), " (0x%08X)", static_cast<unsigned>(hr));
        throw std::runtime_error(std::string(operation) + code); }
}
namespace {
ImFont* fonts[7]{};
std::filesystem::path design_dir() {
 wchar_t path[32768];GetModuleFileNameW(nullptr,path,32768);
 return std::filesystem::path(path).parent_path().parent_path()/L"design";
}
ComPtr<ID3D11ShaderResourceView> load_png(ID3D11Device* device,const std::filesystem::path& path) {
 ComPtr<IWICImagingFactory> factory;ComPtr<IWICBitmapDecoder> decoder;ComPtr<IWICBitmapFrameDecode> frame;ComPtr<IWICFormatConverter> convert;
 check(CoCreateInstance(CLSID_WICImagingFactory,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&factory)),"Create PNG decoder");
 check(factory->CreateDecoderFromFilename(path.c_str(),nullptr,GENERIC_READ,WICDecodeMetadataCacheOnLoad,&decoder),"Read legacy design PNG");
 check(decoder->GetFrame(0,&frame),"Read PNG frame");UINT w=0,h=0;check(frame->GetSize(&w,&h),"PNG dimensions");
 if(!w||!h||w>4096||h>4096)throw std::runtime_error("Invalid design image size");
 check(factory->CreateFormatConverter(&convert),"Create PNG converter");
 check(convert->Initialize(frame.Get(),GUID_WICPixelFormat32bppRGBA,WICBitmapDitherTypeNone,nullptr,0,WICBitmapPaletteTypeCustom),"Convert design pixels");
 std::vector<unsigned char> pixels(w*h*4);check(convert->CopyPixels(nullptr,w*4,static_cast<UINT>(pixels.size()),pixels.data()),"Decode design pixels");
 D3D11_TEXTURE2D_DESC d{};d.Width=w;d.Height=h;d.MipLevels=1;d.ArraySize=1;d.Format=DXGI_FORMAT_R8G8B8A8_UNORM;d.SampleDesc.Count=1;d.BindFlags=D3D11_BIND_SHADER_RESOURCE;
 D3D11_SUBRESOURCE_DATA data{pixels.data(),w*4,0};ComPtr<ID3D11Texture2D> texture;ComPtr<ID3D11ShaderResourceView> view;
 check(device->CreateTexture2D(&d,&data,&texture),"Upload legacy design");check(device->CreateShaderResourceView(texture.Get(),nullptr,&view),"Create design texture view");return view;
}
ImU32 heat(float db) {
    float t = std::clamp((db + 112.f) / 72.f, 0.f, 1.f);
    const ImVec4 colors[] = {{.03f,.04f,.16f,1},{.08f,.28f,.63f,1},{.12f,.71f,.75f,1},{.94f,.86f,.24f,1},{.94f,.24f,.16f,1}};
    const float positions[] = {0,.35f,.6f,.8f,1};
    for (int i = 1; i < 5; ++i) if (t <= positions[i]) {
        float f = (t - positions[i-1]) / (positions[i] - positions[i-1]);
        auto a=colors[i-1], b=colors[i];
        return ImGui::ColorConvertFloat4ToU32({a.x+(b.x-a.x)*f,a.y+(b.y-a.y)*f,a.z+(b.z-a.z)*f,1});
    }
    return IM_COL32(240,60,40,255);
}
void label(ImDrawList* list, ImVec2 p, float width, const char* text, ImU32 color, float size) {
    auto* font = ImGui::GetFont();
    ImVec2 extent = font->CalcTextSizeA(size, 10000, 0, text);
    list->AddText(font, size, {p.x+(width-extent.x)*.5f,p.y}, color, text);
}
const char* mode_name(const Cell& c) {
    if (!c.receiving && !c.playing) return "待機";
    const char* names[] = {"待機","受信中","音声","データ","制御信号","鍵待ち","不明信号","消音"};
    return c.mode<8?names[c.mode]:c.mode==Dqpsk?"DQPSK":c.mode==Pending?"識別待ち":c.mode==Replaying?"再生準備":c.mode==Mismatch?"鍵不一致":"除外";
}
}

void install_legacy_fonts() {
    // 0 UI, 1 HGP明朝E (EVA titles), 2 Consolas, 3 Times New Roman Bold, 4 Consolas Bold, 5 UI bold,
    // 6 MS UI Gothic (the Qt application font of the original main window).
    const char* files[]={"meiryo.ttc","HGRME.TTC","consola.ttf","timesbd.ttf","consolab.ttf","meiryob.ttc","msgothic.ttc"};
    for(int i=0;i<7;++i){ImFontConfig config;config.FontNo=i==1||i==6?1:0;std::string path="C:\\Windows\\Fonts\\"+std::string(files[i]);
        // MS UI Gothic is rasterized by GDI with its own hinting, as Qt draws it (stb_truetype looks bold and blurry).
        fonts[i]=i==6?add_gdi_font(L"MS UI Gothic",15):ImGui::GetIO().Fonts->AddFontFromFileTTF(path.c_str(),15,&config);if(!fonts[i])throw std::runtime_error("Legacy font unavailable: "+path);
        if(i==2||i==4){ImFontConfig f;f.MergeMode=true;ImGui::GetIO().Fonts->AddFontFromFileTTF("C:\\Windows\\Fonts\\meiryo.ttc",15,&f);}
        // The RX badge (Times New Roman Bold) shows 受信終了; Qt substitutes its application font for kana/kanji.
        if(i==3){ImFontConfig f;f.MergeMode=true;f.FontNo=1;ImGui::GetIO().Fonts->AddFontFromFileTTF("C:\\Windows\\Fonts\\msgothic.ttc",15,&f);}}
}
ImFont* legacy_font(int index){return index>=0&&index<7&&fonts[index]?fonts[index]:ImGui::GetFont();}

Renderer::Renderer(ID3D11Device* device, ID3D11DeviceContext* context, unsigned bins, unsigned channels)
    : device_(device), context_(context) {
    HRESULT com=CoInitializeEx(nullptr,COINIT_APARTMENTTHREADED);
    if(FAILED(com)&&com!=RPC_E_CHANGED_MODE)check(com,"Initialize image decoder");
    sprites_=load_png(device_,design_dir()/L"history_sprites.png");
    D3D11_SAMPLER_DESC sampler{};sampler.Filter=D3D11_FILTER_MIN_MAG_MIP_POINT;
    sampler.AddressU=sampler.AddressV=sampler.AddressW=D3D11_TEXTURE_ADDRESS_CLAMP;
    sampler.MaxLOD=D3D11_FLOAT32_MAX;sampler.ComparisonFunc=D3D11_COMPARISON_ALWAYS;
    check(device_->CreateSamplerState(&sampler,&point_sampler_),"Create discrete history sampler");
    spectrum_=create_ring(bins,150); history_=create_ring(channels,120);
}

Renderer::Ring Renderer::create_ring(unsigned width, unsigned rows) {
    Ring ring; ring.width=width;ring.rows=rows;
    D3D11_TEXTURE2D_DESC d{};d.Width=width;d.Height=rows;d.MipLevels=1;d.ArraySize=1;
    d.Format=DXGI_FORMAT_R8G8B8A8_UNORM;d.SampleDesc.Count=1;d.Usage=D3D11_USAGE_DEFAULT;d.BindFlags=D3D11_BIND_SHADER_RESOURCE;
    std::vector<uint32_t> black(width*rows,IM_COL32(7,6,10,255));
    D3D11_SUBRESOURCE_DATA data{black.data(),width*4,0};
    check(device_->CreateTexture2D(&d,&data,&ring.texture),"Create history texture");
    check(device_->CreateShaderResourceView(ring.texture.Get(),nullptr,&ring.view),"Create history view");
    return ring;
}

void Renderer::reset() {
    spectrum_=create_ring(spectrum_.width,spectrum_.rows);
    history_=create_ring(history_.width,history_.rows); history_time_=-1;old_states_.clear();current_cells_.clear();range_ready_=false;
}

void Renderer::append(Ring& ring,const std::vector<uint32_t>& pixels) {
    ring.head=(ring.head+ring.rows-1)%ring.rows;
    D3D11_BOX box{0,ring.head,0,ring.width,ring.head+1,1};
    context_->UpdateSubresource(ring.texture.Get(),0,&box,pixels.data(),ring.width*4,0);
    uploaded_bytes+=ring.width*4; ++uploaded_rows;
}

void Renderer::update(const Frame& frame) {
    if(history_time_>=0&&frame.seconds-history_time_>=.499) {
        old_states_.push_front({frame.seconds,current_cells_});if(old_states_.size()>120)old_states_.pop_back();
    }
    current_cells_=frame.cells;state_time_=frame.seconds;
    std::vector<uint32_t> pixels;pixels.reserve(frame.spectrum.size());
    std::vector<float> ordered=frame.spectrum;std::sort(ordered.begin(),ordered.end());
    float q=(ordered.size()-1)*.2f;size_t at=static_cast<size_t>(q);
    float low=ordered[at]+(ordered[std::min(at+1,ordered.size()-1)]-ordered[at])*(q-at)-8;
    float high=std::max(ordered.back()+6,low+45);
    if(!range_ready_){floor_=low;top_=high;range_ready_=true;}else{floor_+=(low-floor_)*.1f;top_+=(high-top_)*.1f;}
    for (auto value:frame.spectrum) pixels.push_back(heat((value-floor_)/(top_-floor_)*72-112));
    append(spectrum_,pixels);
    if (history_time_<0 || frame.seconds-history_time_>=.499) {
        pixels.clear();
        for (const auto& cell:frame.cells) {
            auto color=accent(cell);
            if (!cell.receiving && !cell.playing) color=IM_COL32(17,15,20,255);
            else if (cell.mode==Data) color=IM_COL32(30,120,220,255);
            else if (cell.mode==Control) color=IM_COL32(155,100,240,255);
            else if (cell.mode==Key) color=IM_COL32(210,125,30,255);
            pixels.push_back(color);
        }
        append(history_,pixels);history_time_=frame.seconds;
    }
}

ImTextureRef Renderer::card(uint32_t color,bool live,float scale) {
    int width=static_cast<int>(std::ceil(199*scale));
    if (width!=card_width_) { cards_.clear();card_width_=width; }
    auto key=std::make_pair(color,live);auto found=cards_.find(key);
    if (found!=cards_.end()) return ImTextureRef(found->second.Get());
    const int scales[]={100,150,200,300};int chosen=300;
    for(int value:scales)if(value>=scale*100-.01f){chosen=value;break;}
    char name[96];std::snprintf(name,sizeof(name),"card_%08x_%d_%d.png",color,live?1:0,chosen);
    auto view=load_png(device_,design_dir()/name);cards_.emplace(key,view);return ImTextureRef(view.Get());
}

// The channel history's columns (draw_waterfall): a 54 px label strip, then one column per channel.
static void history_columns(float available,size_t count,float scale,float& left,float& cw) {
    left=54*scale;cw=std::max(12.f,(available/scale-54)/count)*scale;
}
static constexpr double CHANNEL_HALF_WIDTH_HZ=3125;

void Renderer::draw_spectrum(const Frame& frame,const Replay& trace,float height,int& selected) {
    const size_t count=trace.channels().size();float dpi=ImGui::GetStyle().FontScaleDpi;
    const bool aligned=align_to_history&&count>0&&!frame.spectrum.empty();
    float left=46*dpi,cw=0;
    if(aligned)history_columns(ImGui::GetContentRegionAvail().x,count,dpi,left,cw);
    ImVec2 p=ImGui::GetCursorScreenPos(), size={aligned?left+cw*count:ImGui::GetContentRegionAvail().x,height};
    ImGui::InvisibleButton("spectrum",size);auto* list=ImGui::GetWindowDrawList();p.x+=left;size.x=aligned?cw*count:size.x-52*dpi;
    list->AddRectFilled(p,{p.x+size.x,p.y+size.y},IM_COL32(7,6,10,255));
    // As SpectrumCanvas: 10 dB steps up to a 60 dB span, else 20; the top-left corner keeps the unit. The plot
    // shrinks with the window here, so the step also widens until the labels no longer overlap.
    const float span=top_-floor_,line=ImGui::GetTextLineHeight();
    int step=span<=60?10:20;
    for(int wider:{20,30,50,100})if(size.y*step/span<line&&wider>step)step=wider;
    for (int db=static_cast<int>(std::ceil(floor_/step)*step);db<top_;db+=step) {
        float y=p.y+size.y*(1-(db-floor_)/span);
        if(y<p.y+line)break;   // leave the corner for "dBFS"
        char text[24];std::snprintf(text,sizeof(text),"%d",db);
        list->AddLine({p.x,y},{p.x+size.x,y},IM_COL32(50,40,45,255));
        list->AddText({p.x-6*dpi-ImGui::CalcTextSize(text).x,std::min(y-line*.5f,p.y+size.y-line)},IM_COL32(145,125,110,255),text);
    }
    list->AddText({p.x-44*dpi,p.y},IM_COL32(234,217,191,255),"dBFS");
    auto y_of=[&](float db){return p.y+size.y*(1-std::clamp((db-floor_)/(top_-floor_),0.f,1.f));};
    // Peak of the bins [lo, hi): peak preservation avoids hiding narrow signals.
    auto peak=[&](double lo,double hi){
        const size_t n=frame.spectrum.size();
        size_t a=static_cast<size_t>(std::clamp(lo,0.,static_cast<double>(n-1)));
        size_t b=std::min(n,std::max(a+1,static_cast<size_t>(std::clamp(std::ceil(hi),0.,static_cast<double>(n)))));
        return *std::max_element(frame.spectrum.begin()+a,frame.spectrum.begin()+b);};
    if(!aligned) {
        // One point per horizontal pixel.
        std::vector<ImVec2> points;int pixels=std::max(16,static_cast<int>(size.x));points.reserve(pixels);
        const double n=static_cast<double>(frame.spectrum.size());
        for (int x=0;x<pixels;++x)points.push_back({p.x+x*size.x/(pixels-1),y_of(peak(x*n/pixels,(x+1)*n/pixels))});
        list->AddPolyline(points.data(),static_cast<int>(points.size()),IM_COL32(255,154,31,255),ImDrawFlags_None,1.5f);
    } else {
        // Each channel's ±3.125 kHz drawn in its history column, so a signal sits above its channel.
        const double n=static_cast<double>(frame.spectrum.size()),low=trace.center()-trace.rate()/2;
        auto bin=[&](double hz){return (hz-low)/trace.rate()*n;};
        for(size_t j=0;j<count;++j) {
            const auto& c=trace.channels()[j];const float x0=p.x+j*cw;
            if(j>0&&trace.channels()[j-1].group!=c.group)list->AddLine({x0,p.y},{x0,p.y+size.y},IM_COL32(234,217,191,40));
            if(selected==static_cast<int>(j))list->AddRectFilled({x0,p.y},{x0+cw,p.y+size.y},IM_COL32(18,104,212,28));
            const double b0=bin(c.frequency-CHANNEL_HALF_WIDTH_HZ),b1=bin(c.frequency+CHANNEL_HALF_WIDTH_HZ);
            const int pixels=std::max(2,static_cast<int>(cw));std::vector<ImVec2> points;points.reserve(pixels);
            for(int k=0;k<pixels;++k)points.push_back({x0+k*cw/(pixels-1),y_of(peak(b0+(b1-b0)*k/pixels,b0+(b1-b0)*(k+1)/pixels))});
            list->AddPolyline(points.data(),pixels,IM_COL32(255,154,31,255),ImDrawFlags_None,1.5f);
        }
    }
    // A channel's level over its ±3.125 kHz: power average (the strength of noise and signal together),
    // peak and the lowest bin, in the spectrum's dBFS.
    auto channel_tooltip=[&](int i,const char* pointer) {
        const auto& c=trace.channels()[i];
        const double n=static_cast<double>(frame.spectrum.size()),low=trace.center()-trace.rate()/2;
        const double b0=(c.frequency-CHANNEL_HALF_WIDTH_HZ-low)/trace.rate()*n,b1=(c.frequency+CHANNEL_HALF_WIDTH_HZ-low)/trace.rate()*n;
        const size_t first=static_cast<size_t>(std::clamp(std::floor(b0),0.,n)),last=static_cast<size_t>(std::clamp(std::ceil(b1),0.,n));
        if(last<=first){ImGui::SetTooltip("%s CH%02u  %.5f MHz%s",c.group.c_str(),c.number,c.frequency/1e6,pointer);return;}
        double power=0;float peak=-1e9f,floor_db=1e9f;
        for(size_t k=first;k<last;++k){const float v=frame.spectrum[k];power+=std::pow(10.,v/10.);peak=std::max(peak,v);floor_db=std::min(floor_db,v);}
        const double average=10*std::log10(power/(last-first));
        ImGui::SetTooltip("%s CH%02u  %.5f MHz%s\n平均 %.1f dBFS（電力平均）\n最大 %.1f dBFS　最小 %.1f dBFS\n%zu ビン（±3.125 kHz）",
                          c.group.c_str(),c.number,c.frequency/1e6,pointer,average,peak,floor_db,last-first);
    };
    if (aligned&&ImGui::IsItemHovered()&&ImGui::GetIO().MousePos.x>=p.x) {
        const int i=std::clamp(static_cast<int>((ImGui::GetIO().MousePos.x-p.x)/cw),0,static_cast<int>(count)-1);
        channel_tooltip(i,"");
        if(ImGui::IsMouseClicked(0))selected=i;
    } else if (!aligned&&ImGui::IsItemHovered()) {
        float ratio=std::clamp((ImGui::GetIO().MousePos.x-p.x)/size.x,0.f,1.f);
        double hz=trace.center()+(ratio-.5)*trace.rate();
        auto found=std::min_element(trace.channels().begin(),trace.channels().end(),[hz](const auto&a,const auto&b){return std::abs(a.frequency-hz)<std::abs(b.frequency-hz);});
        const int nearest=found==trace.channels().end()?-1:static_cast<int>(found-trace.channels().begin());
        if(nearest>=0&&std::abs(found->frequency-hz)<=CHANNEL_HALF_WIDTH_HZ&&!frame.spectrum.empty()) {
            char pointer[48];std::snprintf(pointer,sizeof(pointer),"\nマウス位置 %.5f MHz",hz/1e6);
            channel_tooltip(nearest,pointer);
        } else ImGui::SetTooltip("%.5f MHz",hz/1e6);
        if(ImGui::IsMouseClicked(0)&&nearest>=0)selected=nearest;
    }
}

void Renderer::draw_waterfall(float height,bool channel_history,const Replay& trace,int& selected,HistorySelection* selection,const std::vector<uint8_t>* roles) {
    if(channel_history) {
        float scale=ImGui::GetStyle().FontScaleDpi;
        float available=ImGui::GetContentRegionAvail().x;
        const float header=45*scale,rh=26*scale;float left=0,cw=0;
        history_columns(available,trace.channels().size(),scale,left,cw);
        float total=left+cw*trace.channels().size();height=std::max(height,175*scale);
        ImVec2 p=ImGui::GetCursorScreenPos();ImGui::InvisibleButton("legacy-history",{total,height});auto* d=ImGui::GetWindowDrawList();
        history_origin=p;history_column=cw;history_left=left;history_header=header;
        d->AddRectFilled(p,{p.x+total,p.y+height},IM_COL32(7,6,10,255));d->AddRectFilled(p,{p.x+total,p.y+header},IM_COL32(11,10,13,255));
        size_t first=0;int band=0;
        for(size_t j=0;j<trace.channels().size();++j)if(j+1==trace.channels().size()||trace.channels()[j+1].group!=trace.channels()[j].group) {
            float x=p.x+left+first*cw,w=(j-first+1)*cw;
            if(band%2)d->AddRectFilled({x,p.y},{x+w,p.y+header},IM_COL32(234,217,191,10));
            label(d,{x,p.y+3*scale},w,trace.channels()[j].group.c_str(),IM_COL32(234,217,191,190),12*scale);
            first=j+1;++band;
        }
        d->AddRectFilled({p.x+left,p.y+header},{p.x+total,p.y+header+rh},IM_COL32(18,104,212,16));
        d->AddText({p.x+15*scale,p.y+header+5*scale},IM_COL32(18,104,212,255),"最新");
        for(int sec=1;sec<=60;++sec){float y=p.y+header+rh*(1+sec/.5f);if(y>=p.y+height)break;char t[24];std::snprintf(t,24,"−%ds",sec);d->AddText({p.x+12*scale,y-7*scale},IM_COL32(234,217,191,140),t);}
        for(size_t j=0;j<=trace.channels().size();++j) {
            bool group=j==0||j==trace.channels().size()||trace.channels()[j-1].group!=trace.channels()[j].group;
            int number=j<trace.channels().size()?trace.channels()[j].number:0;
            float x=p.x+left+j*cw;int alpha=group?70:number%10==1?34:number%5==1?22:11;
            d->AddLine({x,p.y+(group?0:22*scale)},{x,p.y+height},IM_COL32(234,217,191,alpha));
            if(j<trace.channels().size()){char t[8];std::snprintf(t,8,"%02u",number);label(d,{x,p.y+24*scale},cw,t,IM_COL32(234,217,191,190),11*scale);}
        }
        for(int row=0;header+row*rh<height;++row)d->AddLine({p.x+left,p.y+header+row*rh},{p.x+total,p.y+header+row*rh},IM_COL32(234,217,191,row==0?60:row==1?40:10));
        const size_t count=trace.channels().size();const float group_h=22*scale;
        auto role=[&](size_t j){return roles&&j<roles->size()?(*roles)[j]:uint8_t(0);};
        bool any_solo=false,any_silence=false;for(size_t j=0;j<count;++j){any_solo|=(role(j)&RoleSolo)!=0;any_silence|=(role(j)&(RoleSolo|RoleMute))!=0;}
        // ChannelCanvas.paintEvent: excluded columns greyed and hatched (BDiagPattern), role strips under the group row.
        for(size_t j=0;j<count;++j)if(role(j)&RoleExclude){float x=p.x+left+j*cw;
            d->AddRectFilled({x,p.y+group_h},{x+cw,p.y+height},IM_COL32(110,110,110,24));
            d->PushClipRect({x,p.y+header},{x+cw,p.y+height},true);
            for(float k=-cw;k<height;k+=8*scale)d->AddLine({x,p.y+header+k+cw},{x+cw,p.y+header+k},IM_COL32(110,110,110,80),1);
            d->PopClipRect();}
        const ImU32 role_colors[]={IM_COL32(0x7a,0x87,0x94,255),IM_COL32(0x12,0x68,0xd4,255),IM_COL32(0xe0,0xa8,0x00,255),IM_COL32(0x0f,0x9d,0x8a,255)};
        const uint8_t role_bits[]={RoleMute,RoleSolo,RolePriority,RoleNotify};
        for(size_t j=0;j<count;++j){int marks=0;for(auto b:role_bits)marks+=(role(j)&b)?1:0;if(!marks)continue;
            float w=(cw-2)/marks,x=p.x+left+j*cw+1;
            for(int k=0;k<4;++k)if(role(j)&role_bits[k]){d->AddRectFilled({x,p.y+group_h},{x+w,p.y+group_h+3*scale},role_colors[k]);x+=w;}}
        // 自動記録の監視対象: 列の見出しに赤い丸と下線（無効のときは薄く）。
        for(size_t j=0;j<count;++j)if(role(j)&RoleRecord){
            const int a=(role(j)&RoleRecordOff)?90:255;const float x=p.x+left+j*cw;
            d->AddCircleFilled({x+cw*.5f,p.y+header-8*scale},3.2f*scale,IM_COL32(0xe0,0x3c,0x3c,a));
            d->AddRectFilled({x+1,p.y+group_h+3*scale},{x+cw-1,p.y+group_h+6*scale},IM_COL32(0xe0,0x3c,0x3c,a));}
        std::vector<int> chosen=selection?selection->indices:std::vector<int>{};if(!selection&&selected>=0)chosen.push_back(selected);
        for(int index:chosen){float x=p.x+left+index*cw;d->AddRectFilled({x,p.y},{x+cw,p.y+height},IM_COL32(18,104,212,20));d->AddRectFilled({x,p.y+header-3*scale},{x+cw,p.y+header},IM_COL32(18,104,212,255));}
        auto paint=[&](const std::vector<Cell>& cells,float y,float opacity,bool latest){
            for(size_t j=0;j<cells.size();++j) {const auto& cell=cells[j];if(!cell.receiving&&!cell.playing)continue;
                int quality=cell.mode==Dqpsk||cell.mode==Unknown||cell.crc<0?0:cell.crc>=80?1:cell.crc>=50?2:3;
                int blink=latest?(static_cast<int>(state_time_*2)%2):0;
                int sprite_mode=cell.mode==Pending||cell.mode==Replaying?Key:cell.mode==Mismatch?Muted:cell.mode==Excluded?Open:cell.mode;
                int index=((sprite_mode*4+quality)*2+int(cell.flags!=0))*2+blink;
                const int widths[]={12,20,32,48};int wi=0;for(int k=0;k<4;++k)if(std::abs(widths[k]-cw/scale)<std::abs(widths[wi]-cw/scale))wi=k;
                float x=p.x+left+j*cw;
                d->AddImage(ImTextureRef(sprites_.Get()),{x,y},{x+cw,y+rh},{wi*48/192.f,index*26/3744.f},{(wi*48+widths[wi])/192.f,(index+1)*26/3744.f},IM_COL32(255,255,255,int(opacity*255)));
            }
        };
        d->PushClipRect({p.x+left,p.y+header},{p.x+total,p.y+height},true);
        paint(current_cells_,p.y+header,1,true);
        for(const auto& row:old_states_){float age=static_cast<float>(state_time_-row.first);float y=p.y+header+rh*(1+age/.5f);if(y<p.y+height)paint(row.second,y,std::max(.38f,.9f-age*.045f),false);}
        d->PopClipRect();
        // Silenced channels (mute, or solo elsewhere) stay visible but recede behind a veil.
        if(any_silence)for(size_t j=0;j<count;++j){uint8_t r=role(j);
            if(!(r&RoleExclude)&&((r&RoleMute)||(any_solo&&!(r&RoleSolo)))){float x=p.x+left+j*cw;d->AddRectFilled({x,p.y+header},{x+cw,p.y+height},IM_COL32(7,6,10,150));}}
        const bool hovered=ImGui::IsItemHovered()&&ImGui::GetIO().MousePos.x>=p.x+left;
        const int hit=std::clamp(int((ImGui::GetIO().MousePos.x-p.x-left)/cw),0,int(count)-1);
        if(hovered&&ImGui::IsMouseClicked(0)) {
            selected=hit;
            if(selection) {
                auto& io=ImGui::GetIO();auto& v=selection->indices;
                if(io.KeyShift&&selection->anchor>=0){std::vector<int> span;for(int i=std::min(selection->anchor,hit);i<=std::max(selection->anchor,hit);++i)span.push_back(i);
                    if(io.KeyCtrl){for(int i:span)if(!selection->contains(i))v.push_back(i);}else v=span;}
                else if(io.KeyCtrl){auto it=std::find(v.begin(),v.end(),hit);if(it!=v.end())v.erase(it);else v.push_back(hit);selection->anchor=hit;}
                else{v={hit};selection->anchor=hit;}
                std::sort(v.begin(),v.end());
                if(!v.empty()&&!selection->contains(selected))selected=v.front();
            }
        }
        if(selection&&hovered&&ImGui::IsMouseClicked(1)) {
            // Right-click on a selected column acts on the whole selection.
            if(!selection->contains(hit)){selection->indices={hit};selection->anchor=hit;selected=hit;}
            selection->menu=hit;
        }
        if(selection&&ImGui::IsItemFocused()&&ImGui::IsKeyPressed(ImGuiKey_Escape))selection->indices.clear();
        return;
    }
    Ring& ring=channel_history?history_:spectrum_;
    ImVec2 p=ImGui::GetCursorScreenPos();float width=ImGui::GetContentRegionAvail().x;float dpi=ImGui::GetStyle().FontScaleDpi;
    const size_t count=trace.channels().size();
    if(!channel_history&&align_to_history&&count>0) {
        float left=0,cw=0;history_columns(width,count,dpi,left,cw);
        ImGui::InvisibleButton("rf-history",{left+cw*count,height});
        auto* draw=ImGui::GetWindowDrawList();p.x+=left;
        const float split=height*(ring.rows-ring.head)/ring.rows,v=static_cast<float>(ring.head)/ring.rows;
        const double low=trace.center()-trace.rate()/2;
        for(size_t j=0;j<count;++j) {
            const auto& c=trace.channels()[j];const float x0=p.x+j*cw;
            const float u0=static_cast<float>((c.frequency-CHANNEL_HALF_WIDTH_HZ-low)/trace.rate()),u1=static_cast<float>((c.frequency+CHANNEL_HALF_WIDTH_HZ-low)/trace.rate());
            draw->AddImage(ImTextureRef(ring.view.Get()),{x0,p.y},{x0+cw,p.y+split},{u0,v},{u1,1});
            if(ring.head)draw->AddImage(ImTextureRef(ring.view.Get()),{x0,p.y+split},{x0+cw,p.y+height},{u0,0},{u1,v});
            if(j>0&&trace.channels()[j-1].group!=c.group)draw->AddLine({x0,p.y},{x0,p.y+height},IM_COL32(234,217,191,40));
        }
        if(selected>=0&&selected<static_cast<int>(count))draw->AddRect({p.x+selected*cw,p.y},{p.x+(selected+1)*cw,p.y+height},IM_COL32(255,255,255,120));
        if(ImGui::IsItemHovered()&&ImGui::GetIO().MousePos.x>=p.x) {
            const int i=std::clamp(static_cast<int>((ImGui::GetIO().MousePos.x-p.x)/cw),0,static_cast<int>(count)-1);
            const auto& c=trace.channels()[i];ImGui::SetTooltip("%s CH%02u  %.5f MHz",c.group.c_str(),c.number,c.frequency/1e6);
            if(ImGui::IsMouseClicked(0))selected=i;
            if(selection&&ImGui::IsMouseClicked(1)) {   // as the channel history: a selected column acts on the whole selection
                if(!selection->contains(i)){selection->indices={i};selection->anchor=i;selected=i;}
                selection->menu=i;
            }
        }
        return;
    }
    ImGui::InvisibleButton(channel_history?"channel-history":"rf-history",{width,height});
    auto* draw=ImGui::GetWindowDrawList();
    if(!channel_history){p.x+=46*dpi;width-=52*dpi;height-=18*dpi;}
    float split=height*(ring.rows-ring.head)/ring.rows;
    if(channel_history)draw->AddCallback([](const ImDrawList*,const ImDrawCmd* command){
        auto* self=static_cast<Renderer*>(command->UserCallbackData);auto* sampler=self->point_sampler_.Get();
        self->context_->PSSetSamplers(0,1,&sampler);
    },this);
    draw->AddImage(ImTextureRef(ring.view.Get()),p,{p.x+width,p.y+split},{0,static_cast<float>(ring.head)/ring.rows},{1,1});
    if(ring.head) draw->AddImage(ImTextureRef(ring.view.Get()),{p.x,p.y+split},{p.x+width,p.y+height},{0,0},{1,static_cast<float>(ring.head)/ring.rows});
    if(channel_history)draw->AddCallback(ImDrawCallback_ResetRenderState,nullptr);
    if(!channel_history)for(double hz=std::ceil((trace.center()-trace.rate()/2)/100000)*100000;hz<trace.center()+trace.rate()/2;hz+=100000) {
        float x=p.x+static_cast<float>((hz-trace.center()+trace.rate()/2)/trace.rate())*width;
        char text[32];std::snprintf(text,sizeof(text),"%.2f",hz/1e6);label(draw,{x-40*dpi,p.y+height+2*dpi},80*dpi,text,IM_COL32(234,217,191,255),10*dpi);
    }
    if(channel_history && selected>=0) {
        float x=p.x+width*selected/ring.width;
        draw->AddRect({x,p.y},{x+width/ring.width,p.y+height},IM_COL32(255,255,255,220));
    }
    if(channel_history && ImGui::IsItemHovered()) {
        int i=std::clamp(static_cast<int>((ImGui::GetIO().MousePos.x-p.x)/width*ring.width),0,static_cast<int>(ring.width)-1);
        const auto& c=trace.channels()[i];ImGui::SetTooltip("%s CH%02u  %.5f MHz",c.group.c_str(),c.number,c.frequency/1e6);
        if(ImGui::IsMouseClicked(0)) selected=i;
    }
}

// ChannelCard.mark_recent: the last colour dimmed (QColor.darker(160)), or CLOSE when CRC was not measured.
uint32_t recent_color(const Cell& c) {
    if(c.crc<0)return 0xff36526b;
    return c.crc>=80?0xff559f24:c.crc>=50?0xff308d9f:0xff35209f;
}
int utf8_length(const char* s){unsigned char b=static_cast<unsigned char>(*s);return b<0x80?1:b>=0xf0?4:b>=0xe0?3:b>=0xc0?2:1;}

void Renderer::draw_cards(const Frame& frame,const Replay& trace,float scale,int& selected,const std::vector<CardItem>* items) {
    const float w=199*scale,h=230*scale,gap=4*scale,step=w+gap,ystep=176*scale;
    const auto grid=card_grid(static_cast<int>(std::floor(ImGui::GetContentRegionAvail().x/scale)));
    const int per=grid.per_row;
    ImVec2 origin=ImGui::GetCursorScreenPos();origin.x+=grid.left*scale;auto* draw=ImGui::GetWindowDrawList();
    auto clip_min=ImGui::GetWindowPos(), clip_max=ImVec2(clip_min.x+ImGui::GetWindowSize().x,clip_min.y+ImGui::GetWindowSize().y);
    const size_t count=items?items->size():frame.cells.size();int last_slot=-1;
    for(size_t k=0;k<count;++k) {
        const size_t i=items?static_cast<size_t>((*items)[k].index):k;const int slot=items?(*items)[k].slot:static_cast<int>(k);
        const float recent=items?(*items)[k].recent:-1.f;last_slot=std::max(last_slot,slot);
        int row=slot/per,col=slot%per;
        ImVec2 p={origin.x+col*step+(row%2?101*scale:0),origin.y+row*ystep};
        if(p.y+h<clip_min.y || p.y>clip_max.y) continue;
        const Cell& c=items?(*items)[k].cell:frame.cells[i];const auto& meta=trace.channels()[i];
        auto appearance=card_appearance(c);
        if(recent>=0){appearance.badge="受信終了";appearance.layout=1;appearance.color=recent_color(c);appearance.live=false;}
        const bool live=appearance.live;
        draw->AddImage(card(appearance.color,appearance.live,scale),p,{p.x+w,p.y+h});
        ImGui::SetCursorScreenPos({p.x+16*scale,p.y+24*scale});ImGui::PushID(static_cast<int>(i));
        ImGui::InvisibleButton("select",{w-32*scale,h-48*scale});
        if(ImGui::IsItemClicked()) selected=static_cast<int>(i);
        if(ImGui::IsItemHovered()) ImGui::SetTooltip("%s CH%02u / %s",meta.group.c_str(),meta.number,mode_name(c));
        ImGui::PopID();
        auto color=appearance.color;
        const char* badge=appearance.badge;
        char text[10][1024]{};
        std::snprintf(text[0],128,"%s CH%02u",meta.group.c_str(),meta.number);
        std::snprintf(text[1],128,"%.5f MHz",meta.frequency/1e6);
        std::snprintf(text[2],128,"%s",badge);
        if(c.crc<0)std::snprintf(text[3],128,"CRC --");else std::snprintf(text[3],128,"CRC %.0f%%",c.crc);
        std::snprintf(text[4],128,"Proto: %s",c.mode==Control?"Sync Burst":"Voice");
        const char* audio=c.mode==Voice?"Playing":c.mode==Data?"Data":c.mode==Key?"Key required":c.mode==Unknown?"UNKNOWN":c.mode==Muted?"CRC muted":"Idle";
        std::snprintf(text[5],128,"Audio: %s",audio);
        std::snprintf(text[6],128,"UC %03u  MK %03u  %s",c.user,c.maker,c.flags?"秘話":"平文");
        std::snprintf(text[7],128,"CSM: %s",c.csm.c_str());
        std::snprintf(text[8],128,"key=00000 | Idle");std::snprintf(text[9],128," 0.0s");
        if(c.has_details) {
            std::snprintf(text[4],1024,"Proto: %s",c.protocol.c_str());
            std::snprintf(text[5],1024,"Audio: %s",c.audio.c_str());
            std::snprintf(text[6],1024,"%s",c.sacch.c_str());
            std::snprintf(text[8],1024,"%s",c.secret.c_str());
            std::snprintf(text[9],1024,"%4.1fs",c.age);
        } else {
            std::snprintf(text[8],1024,"--");std::snprintf(text[9],1024,"--");
        }
        if(recent>=0)std::snprintf(text[9],1024,"あと %.1fs",recent);
        unsigned mode=appearance.layout;
        for(int j=0;j<10;++j) {
            const auto& box=legacy::labels[mode][j];if(!box.visible)continue;
            ImVec2 pos={p.x+box.x*scale,p.y+box.y*scale};float bw=box.w*scale,bh=box.h*scale;
            if(j==2){draw->AddRectFilled(pos,{pos.x+bw,pos.y+bh},(color&0xffffff)|((live?41u:0u)<<24),3*scale);
                draw->AddRect(pos,{pos.x+bw,pos.y+bh},color,3*scale,0,(live?2:1)*scale);}
            ImFont* font=fonts[box.font]?fonts[box.font]:ImGui::GetFont();float fs=box.size*scale;
            float tw=font->CalcTextSizeA(fs,10000,0,text[j]).x*box.stretch;
            if(j==2){int glyphs=0;for(const char* q=text[j];*q;q+=utf8_length(q))++glyphs;tw+=(glyphs-1)*box.tracking*scale;}
            ImVec2 at={pos.x+(bw-tw)*.5f,pos.y+(bh-fs)*.5f};
            ImU32 ink=(j==0||j==1||j==2||j==3||j==9)?color:IM_COL32(240,180,110,255);
            for(const auto& reference:legacy::inks)if(reference.base==color&&reference.live==live) {
                if(j==0)ink=reference.title;
                if(j==2)ink=reference.badge;
            }
            auto emit=[&](ImVec2 offset,ImU32 tint){
                if(j==2){float x=at.x+offset.x;for(const char* q=text[j];*q;){const char* e=q+utf8_length(q);draw->AddText(font,fs,{x,at.y+offset.y},tint,q,e);x+=font->CalcTextSizeA(fs,10000,0,q,e).x+box.tracking*scale;q=e;}}
                else {int start=draw->VtxBuffer.Size;draw->AddText(font,fs,{at.x+offset.x,at.y+offset.y},tint,text[j]);
                    if(box.stretch!=1)for(int v=start;v<draw->VtxBuffer.Size;++v)draw->VtxBuffer[v].pos.x=at.x+offset.x+(draw->VtxBuffer[v].pos.x-at.x-offset.x)*box.stretch;}
            };
            if(live&&(j<4||j==9))for(int g=0;g<12;++g){float angle=g*6.2831853f/12;emit({std::cos(angle)*3*scale,std::sin(angle)*3*scale},(color&0xffffff)|0x18000000);}
            emit({0,0},ink);
        }
    }
    int rows=(last_slot+1+per-1)/per;
    ImGui::SetCursorScreenPos(origin);ImGui::Dummy({(per*203-4+101)*scale,(rows-1)*ystep+h});
}
} // namespace t98
