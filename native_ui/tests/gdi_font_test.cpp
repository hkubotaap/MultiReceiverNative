/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// GDI font loader: glyphs bake, metrics match GDI's own layout, and missing glyphs fall through.
#include "gdi_font.hpp"
#include <cstdio>
#include <cstdlib>
#include <windows.h>
#include "imgui.h"

#define CHECK(x) do{if(!(x)){std::fprintf(stderr,"FAILED %s:%d %s\n",__FILE__,__LINE__,#x);std::exit(1);}}while(0)

int main() {
    ImGui::CreateContext();ImGuiIO& io=ImGui::GetIO();
    io.BackendFlags|=ImGuiBackendFlags_RendererHasTextures;io.DisplaySize={800,600};
    io.Fonts->AddFontDefault();
    ImFont* font=add_gdi_font(L"MS UI Gothic",15);CHECK(font);
    ImGui::NewFrame();
    ImGui::PushFont(font,18.f);
    const wchar_t* wide=L"プロファイル 受信機のAGC";const char* text=u8"プロファイル 受信機のAGC";
    const ImVec2 size=ImGui::CalcTextSize(text);
    // GDI's advance for the same string at 18 px.
    HDC dc=CreateCompatibleDC(nullptr);HFONT f=CreateFontW(-18,0,0,0,FW_NORMAL,0,0,0,DEFAULT_CHARSET,OUT_TT_PRECIS,CLIP_DEFAULT_PRECIS,ANTIALIASED_QUALITY,DEFAULT_PITCH,L"MS UI Gothic");
    SelectObject(dc,f);SIZE gdi{};GetTextExtentPoint32W(dc,wide,lstrlenW(wide),&gdi);
    std::printf("imgui %.1f x %.1f  gdi %ld x %ld\n",size.x,size.y,gdi.cx,gdi.cy);
    CHECK(static_cast<long>(size.x+.5f)==gdi.cx);
    ImFontBaked* baked=ImGui::GetFontBaked();CHECK(baked);
    const ImFontGlyph* g=baked->FindGlyph(0x30d7);CHECK(g&&g->Visible&&g->X1>g->X0&&g->Y1>g->Y0);
    CHECK(g->Y0>=0&&g->Y1<=baked->Ascent-baked->Descent+1);
    ImGui::PopFont();
    ImGui::EndFrame();
    DeleteObject(f);DeleteDC(dc);ImGui::DestroyContext();
    std::puts("gdi font ok");
    return 0;
}
