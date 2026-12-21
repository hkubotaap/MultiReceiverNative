/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include <winsock2.h>
#include <ws2tcpip.h>
#include "controller_client.hpp"
#include <chrono>
#include <stdexcept>

namespace t98 {
namespace {
constexpr uint32_t max_packet=2*1024*1024;
void send_all(SOCKET socket,const char* data,size_t size) {
    while(size){int sent=send(socket,data,static_cast<int>(size),0);
        if(sent<=0)throw std::runtime_error("Controller send failed");data+=sent;size-=sent;}
}
void send_json(SOCKET socket,const std::string& json) {
    uint32_t size=static_cast<uint32_t>(json.size()+1);uint8_t kind=1;
    send_all(socket,reinterpret_cast<const char*>(&size),4);
    send_all(socket,reinterpret_cast<const char*>(&kind),1);send_all(socket,json.data(),json.size());
}
void exact(SOCKET socket,uint8_t* data,size_t size,const std::atomic<bool>& stop) {
    auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(5);
    while(size&&!stop){int got=recv(socket,reinterpret_cast<char*>(data),static_cast<int>(size),0);
        if(got==SOCKET_ERROR&&WSAGetLastError()==WSAETIMEDOUT&&std::chrono::steady_clock::now()<deadline)continue;
        if(got<=0)throw std::runtime_error("Controller disconnected");data+=got;size-=got;}
    if(stop)throw std::runtime_error("Controller closed");
}
}
ControllerClient::ControllerClient(std::string endpoint,std::string token) {
    // The local endpoint is intentionally restricted; never transmit the token remotely.
    if(endpoint.rfind("127.0.0.1:",0)!=0||token.empty())throw std::runtime_error("Expected private loopback controller");
    WSADATA data{};if(WSAStartup(MAKEWORD(2,2),&data))throw std::runtime_error("Cannot initialize Winsock");
    try{worker_=std::thread(&ControllerClient::run,this,std::move(endpoint),std::move(token));}
    catch(...){WSACleanup();throw;}
}
ControllerClient::~ControllerClient(){stop_=true;if(worker_.joinable())worker_.join();WSACleanup();}
void ControllerClient::command(nlohmann::json value) {
    // The controller starts the 記録確認ツール, but only the foreground process (this window, on the
    // user's click) may hand the foreground to another one; otherwise the tool opens behind this window.
    const std::string action=value.value("action","");
    if(action=="key_tool"||action=="usage_play")AllowSetForegroundWindow(ASFW_ANY);
    std::lock_guard<std::mutex> lock(mutex_);
    if(commands_.size()>=32){status_["error"]="操作が混み合っています。少し待って再操作してください。";++status_version_;return;}
    commands_.push_back(value.dump());
}
nlohmann::json ControllerClient::status(){std::lock_guard<std::mutex> lock(mutex_);return status_;}
bool ControllerClient::status_if_changed(nlohmann::json& out,std::uint64_t& seen) {
    std::lock_guard<std::mutex> lock(mutex_);
    if(seen==status_version_)return false;
    out=status_;seen=status_version_;return true;
}
std::vector<std::vector<uint8_t>> ControllerClient::eye_packets() {
    std::lock_guard<std::mutex> lock(mutex_);
    std::vector<std::vector<uint8_t>> result(std::make_move_iterator(eye_packets_.begin()),std::make_move_iterator(eye_packets_.end()));
    eye_packets_.clear();return result;
}
std::vector<uint8_t> ControllerClient::snapshot(){std::lock_guard<std::mutex> lock(mutex_);std::vector<uint8_t> result;result.swap(snapshot_);return result;}
void ControllerClient::run(std::string endpoint,std::string token) {
    SOCKET socket=INVALID_SOCKET;
    try {
        const auto raw=endpoint.substr(10);size_t used=0;int port=std::stoi(raw,&used);
        if(used!=raw.size()||port<1||port>65535)throw std::runtime_error("Invalid controller port");
        socket=::socket(AF_INET,SOCK_STREAM,IPPROTO_TCP);
        if(socket==INVALID_SOCKET)throw std::runtime_error("Cannot create controller socket");
        DWORD timeout=1000;setsockopt(socket,SOL_SOCKET,SO_RCVTIMEO,reinterpret_cast<char*>(&timeout),sizeof(timeout));
        setsockopt(socket,SOL_SOCKET,SO_SNDTIMEO,reinterpret_cast<char*>(&timeout),sizeof(timeout));
        // Nonblocking connect makes closing an unavailable endpoint bounded.
        u_long nonblocking=1;ioctlsocket(socket,FIONBIO,&nonblocking);
        sockaddr_in address{};address.sin_family=AF_INET;address.sin_port=htons(static_cast<u_short>(port));address.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
        int connected=connect(socket,reinterpret_cast<sockaddr*>(&address),sizeof(address));
        if(connected==SOCKET_ERROR&&WSAGetLastError()!=WSAEWOULDBLOCK)throw std::runtime_error("Cannot connect controller");
        if(connected==SOCKET_ERROR){fd_set write;FD_ZERO(&write);FD_SET(socket,&write);timeval wait{2,0};
            if(select(0,nullptr,&write,nullptr,&wait)<=0)throw std::runtime_error("Controller connect timed out");
            int error=0,len=sizeof(error);getsockopt(socket,SOL_SOCKET,SO_ERROR,reinterpret_cast<char*>(&error),&len);
            if(error)throw std::runtime_error("Cannot connect controller");}
        nonblocking=0;ioctlsocket(socket,FIONBIO,&nonblocking);
        send_json(socket,nlohmann::json({{"token",token}}).dump());token.clear();
        while(!stop_) {
            std::deque<std::string> outgoing;
            {std::lock_guard<std::mutex> lock(mutex_);outgoing.swap(commands_);}
            for(const auto& value:outgoing)send_json(socket,value);
            fd_set read;FD_ZERO(&read);FD_SET(socket,&read);timeval wait{0,20000};
            int ready=select(0,&read,nullptr,nullptr,&wait);
            if(ready<0)throw std::runtime_error("Controller socket failed");
            if(!ready)continue;
            uint32_t size=0;exact(socket,reinterpret_cast<uint8_t*>(&size),4,stop_);
            if(size<1||size>max_packet)throw std::runtime_error("Invalid controller packet size");
            std::vector<uint8_t> body(size);exact(socket,body.data(),body.size(),stop_);
            if(body[0]==1){auto value=nlohmann::json::parse(body.begin()+1,body.end());
                if(!value.is_object()||!value.contains("state")||!value["state"].is_string())throw std::runtime_error("Invalid controller status");
                std::lock_guard<std::mutex> lock(mutex_);status_=std::move(value);++status_version_;}
            else if(body[0]==2){std::vector<uint8_t> bytes(body.begin()+1,body.end());
                std::lock_guard<std::mutex> lock(mutex_);snapshot_=std::move(bytes);}
            else if(body[0]==3){std::vector<uint8_t> bytes(body.begin()+1,body.end());
                std::lock_guard<std::mutex> lock(mutex_);eye_packets_.push_back(std::move(bytes));
                while(eye_packets_.size()>64)eye_packets_.pop_front();}   // a window that stopped drawing keeps only the newest
            else throw std::runtime_error("Unknown controller packet");
        }
    } catch(const std::exception& error) {
        std::lock_guard<std::mutex> lock(mutex_);status_["state"]="disconnected";status_["error"]=error.what();++status_version_;
    }
    if(socket!=INVALID_SOCKET){shutdown(socket,SD_BOTH);closesocket(socket);}
}
}
