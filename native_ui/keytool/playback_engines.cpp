/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 *
 * Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
 * Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
 * Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
 */
#include "playback_engines.hpp"
#include "process.hpp"
#include <windows.h>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <algorithm>
namespace t98::keytool {
using json=nlohmann::ordered_json;
namespace fs=std::filesystem;
void PlaybackEngines::restore(const json& config){
    auto read=[&](const char* name){auto it=config.find(name);return it!=config.end()&&it->is_string()&&!it->get<std::string>().empty()?it->get<std::string>():"inherit";};
    ambe=read("library_playback_engine");ralcwi=read("library_ralcwi_playback_engine");
}
void PlaybackEngines::save(json& config)const{config["library_playback_engine"]=ambe;config["library_ralcwi_playback_engine"]=ralcwi;}
json PlaybackEngines::apply(json options)const{
    if(ambe!="inherit")options["playback_engine"]=ambe;
    if(ralcwi!="inherit")options["ralcwi_playback_engine"]=ralcwi;
    return options;
}
bool engine_worker_required(const std::string& codec,const json& options){
    return options.value(codec=="ralcwi"?"ralcwi_playback_engine":"playback_engine",std::string("auto"))!="auto";
}
namespace {
struct Process {
    HANDLE read=nullptr,write=nullptr,input=INVALID_HANDLE_VALUE,process=nullptr,thread=nullptr,job=nullptr;
    fs::path request;
    ~Process(){
        // Closing this job also ends neural workers started by the helper.
        if(job)CloseHandle(job);
        if(process){if(WaitForSingleObject(process,1000)==WAIT_TIMEOUT){TerminateProcess(process,1);WaitForSingleObject(process,1000);}CloseHandle(process);}
        if(thread)CloseHandle(thread);if(read)CloseHandle(read);if(write)CloseHandle(write);if(input!=INVALID_HANDLE_VALUE)CloseHandle(input);
        std::error_code ec;if(!request.empty())fs::remove(request,ec);
    }
};
}
void render_engine_worker(const std::string& root,const std::string& raw,const std::string& edu,long long key,
    const json& options,std::optional<bool> secret,const std::function<bool()>& current,
    const std::function<void(std::vector<int16_t>)>& emit){
    Process p;wchar_t temp[MAX_PATH+1],file[MAX_PATH+1];
    if(!GetTempPathW(MAX_PATH,temp)||!GetTempFileNameW(temp,L"t98",0,file))throw std::runtime_error("再生要求の一時ファイルを作成できません");
    p.request=file;{std::ofstream out(p.request,std::ios::binary);json req={{"raw",raw},{"edu",edu},{"key",key},{"options",options},{"secret",secret?json(*secret):json(nullptr)}};
        out<<req.dump(-1,' ',false);if(!out)throw std::runtime_error("再生要求を書き込めません");}
    SECURITY_ATTRIBUTES sa{sizeof sa,nullptr,TRUE};
    if(!CreatePipe(&p.read,&p.write,&sa,0)||!SetHandleInformation(p.read,HANDLE_FLAG_INHERIT,0))throw std::runtime_error("再生用パイプを作成できません");
    p.input=CreateFileW(L"NUL",GENERIC_READ|GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE,&sa,OPEN_EXISTING,0,nullptr);
    if(p.input==INVALID_HANDLE_VALUE)throw std::runtime_error("再生ワーカーの入出力を開けません");
    const fs::path base=fs::u8path(root),python=base/"python/python.exe",script=base/"app/tools/keytool_engine_render.py";
    if(!fs::is_regular_file(python)||!fs::is_regular_file(script))throw std::runtime_error("選択したエンジンに必要な再生ワーカーがありません");
    auto command=t98::list2cmdline({python.wstring(),L"-u",script.wstring(),p.request.wstring()});
    STARTUPINFOW si{};si.cb=sizeof si;si.dwFlags=STARTF_USESTDHANDLES;si.hStdInput=p.input;si.hStdOutput=p.write;si.hStdError=p.input;
    PROCESS_INFORMATION pi{};p.job=CreateJobObjectW(nullptr,nullptr);JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};limits.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if(!p.job||!SetInformationJobObject(p.job,JobObjectExtendedLimitInformation,&limits,sizeof limits))throw std::runtime_error("再生ワーカーの管理を開始できません");
    if(!CreateProcessW(python.c_str(),command.data(),nullptr,nullptr,TRUE,CREATE_NO_WINDOW|CREATE_SUSPENDED,nullptr,base.c_str(),&si,&pi))throw std::runtime_error("再生ワーカーを起動できません");
    p.process=pi.hProcess;p.thread=pi.hThread;
    if(!AssignProcessToJobObject(p.job,p.process))throw std::runtime_error("再生ワーカーを管理できません");
    ResumeThread(p.thread);CloseHandle(p.write);p.write=nullptr;
    std::string pending;bool done=false;
    while(current()){
        DWORD available=0;BOOL pipe=PeekNamedPipe(p.read,nullptr,0,nullptr,&available,nullptr);
        if(available){char bytes[16384];DWORD got=0;if(!ReadFile(p.read,bytes,std::min(available,DWORD(sizeof bytes)),&got,nullptr))throw std::runtime_error("再生音声を読み込めません");pending.append(bytes,got);
            if(pending.size()>4*1024*1024)throw std::runtime_error("再生ワーカーの応答が大きすぎます");
            size_t end;while((end=pending.find('\n'))!=pending.npos){auto line=pending.substr(0,end);pending.erase(0,end+1);auto msg=json::parse(line,nullptr,false);
                if(!msg.is_object())throw std::runtime_error("再生ワーカーの応答が不正です");
                if(msg.contains("error"))throw std::runtime_error(msg["error"].get<std::string>());
                if(msg.contains("pcm")){const auto hex=msg["pcm"].get<std::string>();if(hex.size()%4)throw std::runtime_error("再生音声の長さが不正です");std::vector<int16_t> pcm(hex.size()/4);
                    auto digit=[](char c){if(c>='0'&&c<='9')return c-'0';if(c>='a'&&c<='f')return c-'a'+10;throw std::runtime_error("再生音声の形式が不正です");};
                    for(size_t i=0;i<pcm.size();++i){size_t n=i*4;pcm[i]=static_cast<int16_t>((digit(hex[n])*16+digit(hex[n+1]))|((digit(hex[n+2])*16+digit(hex[n+3]))<<8));}emit(std::move(pcm));}
                if(msg.value("done",false))done=true;
            }
        }else{DWORD code=STILL_ACTIVE;GetExitCodeProcess(p.process,&code);if(code!=STILL_ACTIVE){if(code!=0||!done||!pending.empty())throw std::runtime_error("選択したエンジンでの復号が中断されました");return;}
            if(!pipe&&GetLastError()!=ERROR_BROKEN_PIPE)throw std::runtime_error("再生ワーカーとの接続が切れました");Sleep(10);}
    }
}
}
