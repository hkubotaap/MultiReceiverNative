/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "gdi_font.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <vector>
#include <windows.h>
#include "imgui.h"
#include "imgui_internal.h"

namespace {

// Per font source: a memory DC and a reusable 32 bpp DIB the glyphs are drawn into.
struct GdiSource {
    wchar_t face[LF_FACESIZE]={};
    HDC dc=nullptr;HFONT probe=nullptr;
    HBITMAP bitmap=nullptr;HGDIOBJ old_bitmap=nullptr;uint32_t* pixels=nullptr;int width=0,height=0;
};
struct GdiBaked {HFONT font;int ascent;};   // stored in ImFontBaked::FontLoaderDatas

HFONT create_font(const wchar_t* face,int pixels) {
    // ANTIALIASED_QUALITY: grayscale coverage. GDI still honours the font's gasp table and embedded
    // bitmaps, so small MS UI Gothic sizes stay crisp exactly as Qt shows them.
    return CreateFontW(-pixels,0,0,0,FW_NORMAL,FALSE,FALSE,FALSE,DEFAULT_CHARSET,OUT_TT_PRECIS,CLIP_DEFAULT_PRECIS,
                       ANTIALIASED_QUALITY,DEFAULT_PITCH|FF_DONTCARE,face);
}
int baked_pixels(const ImFontBaked* baked){return std::max(1,static_cast<int>(std::lround(baked->Size*baked->RasterizerDensity)));}

bool ensure_bitmap(GdiSource& s,int w,int h) {
    if(w<=s.width&&h<=s.height)return true;
    w=std::max(w,s.width);h=std::max(h,s.height);
    BITMAPINFO info{};info.bmiHeader={sizeof(BITMAPINFOHEADER),w,-h,1,32,BI_RGB};
    void* bits=nullptr;HBITMAP bitmap=CreateDIBSection(s.dc,&info,DIB_RGB_COLORS,&bits,nullptr,0);
    if(!bitmap)return false;
    HGDIOBJ previous=SelectObject(s.dc,bitmap);
    if(s.bitmap)DeleteObject(s.bitmap);else s.old_bitmap=previous;
    s.bitmap=bitmap;s.pixels=static_cast<uint32_t*>(bits);s.width=w;s.height=h;
    return true;
}

bool src_init(ImFontAtlas*,ImFontConfig* src) {
    auto* s=IM_NEW(GdiSource)();
    if(!MultiByteToWideChar(CP_UTF8,0,src->Name,-1,s->face,LF_FACESIZE)){IM_DELETE(s);return false;}
    s->dc=CreateCompatibleDC(nullptr);s->probe=create_font(s->face,16);
    if(!s->dc||!s->probe){if(s->probe)DeleteObject(s->probe);if(s->dc)DeleteDC(s->dc);IM_DELETE(s);return false;}
    SetBkMode(s->dc,OPAQUE);SetBkColor(s->dc,RGB(0,0,0));SetTextColor(s->dc,RGB(255,255,255));SetTextAlign(s->dc,TA_LEFT|TA_TOP|TA_NOUPDATECP);
    src->FontLoaderData=s;
    return true;
}
void src_destroy(ImFontAtlas*,ImFontConfig* src) {
    auto* s=static_cast<GdiSource*>(src->FontLoaderData);if(!s)return;
    if(s->bitmap){SelectObject(s->dc,s->old_bitmap);DeleteObject(s->bitmap);}
    DeleteObject(s->probe);DeleteDC(s->dc);IM_DELETE(s);src->FontLoaderData=nullptr;
}
// The glyph "index" handed back to ImGui is the code point itself; 0 means the face lacks it.
int glyph_index(ImFontAtlas*,ImFontConfig* src,ImWchar codepoint) {
    auto* s=static_cast<GdiSource*>(src->FontLoaderData);    if(codepoint==0||codepoint>0xffff||(codepoint>=0xd800&&codepoint<0xe000))return 0;
    wchar_t c=static_cast<wchar_t>(codepoint);WORD index=0xffff;
    SelectObject(s->dc,s->probe);
    if(GetGlyphIndicesW(s->dc,&c,1,&index,GGI_MARK_NONEXISTING_GLYPHS)==GDI_ERROR||index==0xffff)return 0;
    return codepoint;
}
bool contains_glyph(ImFontAtlas* atlas,ImFontConfig* src,int index){return index>0&&glyph_index(atlas,src,static_cast<ImWchar>(index))!=0;}

bool baked_init(ImFontAtlas*,ImFontConfig* src,ImFontBaked* baked,void* data) {
    auto* s=static_cast<GdiSource*>(src->FontLoaderData);auto* b=static_cast<GdiBaked*>(data);
    b->font=create_font(s->face,baked_pixels(baked));if(!b->font)return false;
    SelectObject(s->dc,b->font);TEXTMETRICW metrics{};GetTextMetricsW(s->dc,&metrics);b->ascent=metrics.tmAscent;
    if(!src->MergeMode) {
        const float density=baked->RasterizerDensity;
        baked->Ascent=std::ceil(metrics.tmAscent/density);baked->Descent=-std::ceil(metrics.tmDescent/density);
    }
    return true;
}
void baked_destroy(ImFontAtlas*,ImFontConfig*,ImFontBaked*,void* data){auto* b=static_cast<GdiBaked*>(data);if(b->font)DeleteObject(b->font);b->font=nullptr;}

bool load_glyph(ImFontAtlas* atlas,ImFontConfig* src,ImFontBaked* baked,void* data,int index,ImFontGlyph* out_glyph,float* out_advance_x) {
    auto* s=static_cast<GdiSource*>(src->FontLoaderData);auto* b=static_cast<GdiBaked*>(data);
    const float density=baked->RasterizerDensity;
    SelectObject(s->dc,b->font);
    const wchar_t c=static_cast<wchar_t>(index);
    const MAT2 identity{{0,1},{0,0},{0,0},{0,1}};GLYPHMETRICS gm{};
    if(GetGlyphOutlineW(s->dc,c,GGO_METRICS,&gm,0,nullptr,&identity)==GDI_ERROR)return false;
    const float advance=gm.gmCellIncX/density;   // hinted, whole-pixel advance as GDI lays text out
    if(out_advance_x){*out_advance_x=advance;return true;}
    out_glyph->AdvanceX=advance;

    // Draw the glyph with ExtTextOut (the path Qt's Windows font engine takes) and keep its coverage.
    const int pixels=baked_pixels(baked),margin=pixels/2+2;
    const int w=std::max<int>(gm.gmCellIncX,gm.gmptGlyphOrigin.x+gm.gmBlackBoxX)+2*margin;
    TEXTMETRICW metrics{};GetTextMetricsW(s->dc,&metrics);const int h=metrics.tmHeight+2*margin;
    if(!ensure_bitmap(*s,w,h))return false;
    RECT clear{0,0,w,h};ExtTextOutW(s->dc,margin,margin,ETO_OPAQUE,&clear,&c,1,nullptr);
    GdiFlush();
    int x0=w,y0=h,x1=-1,y1=-1;
    for(int y=0;y<h;++y)for(int x=0;x<w;++x)if(s->pixels[y*s->width+x]&0xff00){x0=std::min(x0,x);x1=std::max(x1,x);y0=std::min(y0,y);y1=std::max(y1,y);}
    if(x1<0)return true;   // blank (space)
    const int gw=x1-x0+1,gh=y1-y0+1;
    ImFontAtlasRectId pack=ImFontAtlasPackAddRect(atlas,gw,gh);
    if(pack==ImFontAtlasRectId_Invalid)return false;
    ImTextureRect* r=ImFontAtlasPackGetRect(atlas,pack);
    std::vector<unsigned char> alpha(static_cast<size_t>(gw)*gh);
    // Grayscale anti-aliasing writes the same coverage to all three channels; take green.
    for(int y=0;y<gh;++y)for(int x=0;x<gw;++x)alpha[static_cast<size_t>(y)*gw+x]=static_cast<unsigned char>((s->pixels[(y0+y)*s->width+x0+x]>>8)&0xff);
    const float ref=baked->OwnerFont->Sources[0]->SizePixels,scale=ref!=0?baked->Size/ref:1.f;
    const float off_x=std::floor(src->GlyphOffset.x*scale+.5f),off_y=std::floor(src->GlyphOffset.y*scale+.5f);
    // Text was drawn with its top at `margin`; ImGui places glyphs relative to the baked ascent.
    const float base_y=IM_ROUND(baked->Ascent)-b->ascent/density;
    out_glyph->X0=(x0-margin)/density+off_x;out_glyph->Y0=(y0-margin)/density+base_y+off_y;
    out_glyph->X1=out_glyph->X0+gw/density;out_glyph->Y1=out_glyph->Y0+gh/density;
    out_glyph->Visible=true;out_glyph->PackId=pack;
    ImFontAtlasBakedSetFontGlyphBitmap(atlas,baked,src,out_glyph,r,alpha.data(),ImTextureFormat_Alpha8,gw);
    return true;
}

const ImFontLoader* gdi_loader() {
    static ImFontLoader loader=[]{ImFontLoader l;l.Name="gdi";l.FontSrcInit=src_init;l.FontSrcDestroy=src_destroy;
        l.FontSrcGetGlyphIndexFromCodepoint=glyph_index;l.FontSrcContainsGlyph=contains_glyph;l.FontBakedInit=baked_init;
        l.FontBakedDestroy=baked_destroy;l.FontBakedLoadGlyph=load_glyph;l.FontBakedSrcLoaderDataSize=sizeof(GdiBaked);return l;}();
    return &loader;
}

}  // namespace

ImFont* add_gdi_font(const wchar_t* face,float size_pixels) {
    // The face name travels in ImFontConfig::Name (UTF-8) so FontSrcInit can read it back.
    ImFontConfig config;config.FontLoader=gdi_loader();config.SizePixels=size_pixels;config.PixelSnapH=true;
    if(!WideCharToMultiByte(CP_UTF8,0,face,-1,config.Name,sizeof(config.Name),nullptr,nullptr))return nullptr;
    return ImGui::GetIO().Fonts->AddFont(&config);
}
