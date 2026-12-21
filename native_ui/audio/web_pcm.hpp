/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#pragma once
#include <winsock2.h>
#include <ws2tcpip.h>
#include <cstdlib>
#include <string>
#include <filesystem>
#include <fstream>
#include "json.hpp"

namespace t98::audio {
// Optional, nonblocking loopback tap. A slow web listener never holds up audio.
class WebPcm {
    SOCKET socket_ = INVALID_SOCKET;
    sockaddr_in target_{};
    std::string key_;
    std::string manifest_;
    bool fixed_ = false;
    ULONGLONG next_poll_ = 0;
    void configure(int port,const std::string& key){
        if(port<1||port>65535||key.size()!=48){key_.clear();return;}
        key_=key;target_.sin_family=AF_INET;target_.sin_port=htons(static_cast<u_short>(port));inet_pton(AF_INET,"127.0.0.1",&target_.sin_addr);
        if(socket_==INVALID_SOCKET){socket_=socket(AF_INET,SOCK_DGRAM,0);if(socket_!=INVALID_SOCKET){u_long nonblocking=1;ioctlsocket(socket_,FIONBIO,&nonblocking);}}
    }
public:
    explicit WebPcm(const std::string& manifest="") :manifest_(manifest) {
        const char* port=std::getenv("STD_T98_WEB_PCM_PORT"),*key=std::getenv("STD_T98_WEB_PCM_KEY");
        if(port&&key&&std::string(key).size()==48){fixed_=true;configure(std::atoi(port),key);}
    }
    ~WebPcm(){if(socket_!=INVALID_SOCKET)closesocket(socket_);}
    void poll(){
        const auto now=GetTickCount64();if(now<next_poll_)return;next_poll_=now+1000;
        if(!fixed_){try{std::ifstream in(std::filesystem::u8path(manifest_),std::ios::binary);const auto value=nlohmann::json::parse(in,nullptr,false);if(!value.is_object()){key_.clear();return;}configure(value.value("port",0),value.value("key",std::string()));}catch(...){key_.clear();return;}}
        if(socket_!=INVALID_SOCKET&&!key_.empty())sendto(socket_,key_.data(),static_cast<int>(key_.size()),0,reinterpret_cast<sockaddr*>(&target_),sizeof target_);
    }
    void publish(const std::string& pcm){
        if(socket_==INVALID_SOCKET||key_.empty())return;
        for(std::size_t offset=0;offset<pcm.size();offset+=30720){auto packet=key_+pcm.substr(offset,30720);sendto(socket_,packet.data(),static_cast<int>(packet.size()),0,reinterpret_cast<sockaddr*>(&target_),sizeof target_);}
    }
};
}
