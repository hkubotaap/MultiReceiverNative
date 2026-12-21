/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "notifier.hpp"
#include <algorithm>
#include <shellapi.h>
#include <mmsystem.h>

namespace t98 {
namespace {
std::wstring widen(const std::string& s) {
    std::wstring w(MultiByteToWideChar(CP_UTF8,0,s.data(),static_cast<int>(s.size()),nullptr,0),L'\0');
    MultiByteToWideChar(CP_UTF8,0,s.data(),static_cast<int>(s.size()),w.data(),static_cast<int>(w.size()));return w;
}
template<size_t N> void copy(wchar_t (&target)[N],const std::string& text){lstrcpynW(target,widen(text).c_str(),static_cast<int>(N));}
NOTIFYICONDATAW icon_data(HWND hwnd) {
    NOTIFYICONDATAW data{};data.cbSize=sizeof(data);data.hWnd=hwnd;data.uID=1;return data;
}
bool play_notice_sound(const nlohmann::json& notice) {
    const std::string kind=notice.value("sound_kind","information");
    if(kind=="custom") {
        const std::wstring path=widen(notice.value("sound_file",""));
        if(!path.empty()&&PlaySoundW(path.c_str(),nullptr,SND_FILENAME|SND_ASYNC|SND_NODEFAULT|SND_SYSTEM))return true;
        MessageBeep(MB_ICONASTERISK);
        return false;
    }
    // Stop any previous custom clip before switching back to a system sound.
    PlaySoundW(nullptr,nullptr,0);
    const UINT sound=kind=="default"?MB_OK:kind=="warning"?MB_ICONEXCLAMATION:
                     kind=="error"?MB_ICONHAND:kind=="question"?MB_ICONQUESTION:MB_ICONASTERISK;
    MessageBeep(sound);
    return true;
}
}

NoticeTray::NoticeTray(HWND hwnd,bool deliver):hwnd_(hwnd),deliver_(deliver){}

NoticeTray::~NoticeTray(){if(added_){auto data=icon_data(hwnd_);Shell_NotifyIconW(NIM_DELETE,&data);}}

void NoticeTray::update(const nlohmann::json& status,double now) {
    if(!status.contains("notices")||!status["notices"].is_array())return;
    const auto& notices=status["notices"];
    if(!primed_) {   // the first status after connecting: older notices were for another window
        for(const auto& n:notices)if(n.contains("id")&&n["id"].is_number_integer())last_id_=std::max(last_id_,n["id"].get<long long>());
        primed_=true;return;
    }
    for(const auto& n:notices) {
        if(!n.contains("id")||!n["id"].is_number_integer()||n["id"].get<long long>()<=last_id_)continue;
        last_id_=n["id"].get<long long>();++shown_;
        const std::string title=n.value("title",""),body=n.value("body","");
        line_="通知: "+title+"  ·  "+body;line_until_=now+15;
        slot_=n.contains("slot")&&n["slot"].is_number_integer()?n["slot"].get<int>():-1;
        if(deliver_&&n.value("desktop",true))show(title,body);
        if(deliver_&&n.value("sound",true)&&!play_notice_sound(n))line_+="（WAVを再生できないため従来の通知音を使用）";
    }
}

void NoticeTray::show(const std::string& title,const std::string& body) {
    auto data=icon_data(hwnd_);
    if(!added_) {
        data.uFlags=NIF_ICON|NIF_MESSAGE|NIF_TIP;data.uCallbackMessage=CALLBACK_MESSAGE;
        data.hIcon=LoadIconW(nullptr,IDI_INFORMATION);copy(data.szTip,"STD-T98 受信");
        if(!Shell_NotifyIconW(NIM_ADD,&data))return;
        data.uVersion=NOTIFYICON_VERSION_4;Shell_NotifyIconW(NIM_SETVERSION,&data);
        added_=true;data=icon_data(hwnd_);
    }
    // Sound is delivered explicitly, so Windows must not add its default balloon sound.
    data.uFlags=NIF_INFO;data.dwInfoFlags=NIIF_INFO|NIIF_NOSOUND;copy(data.szInfoTitle,title);copy(data.szInfo,body);
    Shell_NotifyIconW(NIM_MODIFY,&data);
}

void NoticeTray::on_tray_message(LPARAM l) {
    // NOTIFYICON_VERSION_4: the event is in LOWORD(lParam). Clicking the notice or the icon shows the window.
    const UINT event=LOWORD(l);
    if(event==NIN_BALLOONUSERCLICK||event==WM_LBUTTONUP||event==NIN_SELECT) {
        clicked_=event==NIN_BALLOONUSERCLICK;
        if(IsIconic(hwnd_))ShowWindow(hwnd_,SW_RESTORE);
        SetForegroundWindow(hwnd_);
    }
}
}
