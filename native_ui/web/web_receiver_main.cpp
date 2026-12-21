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
#include <windows.h>
#include "web_audio.hpp"
#include "controller_app.hpp"
#include <csignal>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <thread>

namespace fs=std::filesystem;
using nlohmann::json;
namespace {
std::atomic<bool> running{true};
BOOL WINAPI stop_signal(DWORD type){if(type==CTRL_C_EVENT||type==CTRL_BREAK_EVENT||type==CTRL_CLOSE_EVENT){running=false;return TRUE;}return FALSE;}
json read_json(const fs::path& path){std::ifstream in(path,std::ios::binary);auto value=json::parse(in,nullptr,false);return value.is_object()?value:json::object();}
std::string text(const json& v){return v.is_string()?v.get<std::string>():v.dump();}
std::string environment(const char* name){const char* v=std::getenv(name);return v?v:"";}
void set_env(const wchar_t* key,const std::string& value){const auto path=fs::u8path(value).wstring();SetEnvironmentVariableW(key,path.c_str());}
}
int wmain(int argc,wchar_t** argv){
    try {
        wchar_t module[MAX_PATH];GetModuleFileNameW(nullptr,module,MAX_PATH);
        fs::path root=fs::path(module).parent_path().parent_path().parent_path();
        std::string listen="0.0.0.0",host,data_dir,ready_file,settings_file;int port=9860,rf_port=0;bool receive=true,stop=false,explicit_host=false;
        for(int i=1;i<argc;++i){const std::wstring arg=argv[i];auto value=[&]{if(i+1>=argc)throw std::runtime_error("missing argument value");return fs::path(argv[++i]).u8string();};
            if(arg==L"--root")root=fs::u8path(value());else if(arg==L"--listen")listen=value();else if(arg==L"--port")port=std::stoi(value());
            else if(arg==L"--rf-host"){host=value();explicit_host=true;}else if(arg==L"--rf-port")rf_port=std::stoi(value());else if(arg==L"--data-dir")data_dir=value();
            else if(arg==L"--ready-file")ready_file=value();else if(arg==L"--settings")settings_file=value();else if(arg==L"--no-receiver")receive=false;else if(arg==L"--stop")stop=true;
            else throw std::runtime_error("unknown argument");}
        if(stop){const auto name=L"Local\\T98WebAudioStop-"+std::to_wstring(port);HANDLE event=OpenEventW(EVENT_MODIFY_STATE,FALSE,name.c_str());if(!event){std::cerr<<"Web recording server is not running on that port.\n";return 1;}SetEvent(event);CloseHandle(event);return 0;}
        const auto settings=read_json(settings_file.empty()?root/"config/settings.json":fs::u8path(settings_file));
        const bool local_tap=receive&&!explicit_host&&settings.value("rf_mode",std::string("local"))=="local";
        if(local_tap)receive=false;
        std::string token=environment("STD_T98_WEB_TOKEN");if(token.empty()&&settings.contains("rf_token"))token=text(settings["rf_token"]);
        std::string rf_token=environment("STD_T98_RF_TOKEN");if(rf_token.empty()&&settings.contains("rf_token"))rf_token=text(settings["rf_token"]);
        if(host.empty())host=settings.value("rf_mode",std::string())=="server"?"127.0.0.1":settings.value("rf_client_host",std::string("127.0.0.1"));
        if(!rf_port)rf_port=settings.contains("rf_port")?std::stoi(text(settings["rf_port"])):9850;
        if(data_dir.empty())data_dir=settings.contains("record_dir")?text(settings["record_dir"]):"data";
        fs::path data=fs::u8path(data_dir);if(!data.is_absolute())data=root/data;data=fs::absolute(data).lexically_normal();fs::create_directories(data);
        t98::web::AudioServer web(listen,port,token,(data/"rec").u8string());
        struct Event { HANDLE handle; ~Event(){if(handle)CloseHandle(handle);} } stop_event{CreateEventW(nullptr,TRUE,FALSE,(L"Local\\T98WebAudioStop-"+std::to_wstring(web.port())).c_str())};
        if(!stop_event.handle)throw std::runtime_error("cannot create web server stop event");
        struct Tap {fs::path path;std::string key;~Tap(){if(path.empty())return;try{if(read_json(path).value("key",std::string())==key){std::error_code ignored;fs::remove(path,ignored);}}catch(...){}}} tap;
        if(local_tap){tap.path=data/"web_audio_tap.json";tap.key=web.pcm_key();auto temporary=tap.path;temporary+=L".tmp";std::ofstream(temporary,std::ios::binary)<<json{{"port",web.pcm_port()},{"key",web.pcm_key()}}.dump();if(!MoveFileExW(temporary.c_str(),tap.path.c_str(),MOVEFILE_REPLACE_EXISTING))throw std::runtime_error("cannot publish web audio tap");}
        set_env(L"STD_T98_WEB_PCM_PORT",std::to_string(web.pcm_port()));set_env(L"STD_T98_WEB_PCM_KEY",web.pcm_key());
        SetEnvironmentVariableW(L"STD_T98_WEB_HEADLESS",L"1");SetEnvironmentVariableW(L"STD_T98_WEB_NO_AI",L"1");
        SetEnvironmentVariableW(L"STD_T98_AUDIO_NATIVE",L"1");SetEnvironmentVariableW(L"STD_T98_PROTOCOL_NATIVE",L"1");
        SetEnvironmentVariableW(L"DCR_RALCWI_AI_LIVE",L"0");SetEnvironmentVariableW(L"DCR_NEURAL_PREWARM",L"0");
        std::unique_ptr<t98::Controller> receiver;
        if(receive){
            auto audio=read_json(data/"audio_settings.json");
            for(const char* name:{"ai_denoise","ralcwi_decode","ralcwi_synth","ralcwi_pitch_preview"})audio[name]=false;
            audio["recording"]=true;audio["voice_output"]=true;audio["volume"]=1.0;audio["data_dir"]=data.u8string();audio["data_dir_mode"]="absolute";
            const auto audio_path=data/"web_audio_settings.json";std::ofstream(audio_path,std::ios::binary|std::ios::trunc)<<audio.dump(2);
            t98::ControllerOptions options;options.app_root=(root/"app").u8string();options.distribution_root=root.u8string();options.profile_directory=(root/"config/profiles").u8string();
            options.memory_preferences=true;options.audio_path=audio_path.u8string();options.custom_bands=(data/"custom_bands.json").u8string();
            options.key_tool_hook=[](const std::string&,const std::string&){};options.vocoder_hook=[]{return t98::Controller::default_vocoders_for_test();};
            receiver=std::make_unique<t98::Controller>(options);
            receiver->handle(json{{"action","data_dir"},{"value",data.u8string()}});
            receiver->handle(json{{"action","rf_settings"},{"mode","client"},{"client_host",host},{"port",rf_port},{"token",rf_token}});
        }
        std::cout<<"MultiReceiver web recording tool: http://"<<(listen=="0.0.0.0"?"127.0.0.1":listen)<<":"<<web.port()<<"\nLAN: http://<server IP>:"<<web.port()<<"\nUse the RF access key to sign in. Ctrl+C stops this server.\n"<<std::flush;
        if(!ready_file.empty())std::ofstream(fs::u8path(ready_file),std::ios::binary)<<json{{"port",web.port()},{"pcm_port",web.pcm_port()},{"pcm_key",web.pcm_key()},{"pid",GetCurrentProcessId()}}.dump();
        SetConsoleCtrlHandler(stop_signal,TRUE);double retry=0;
        while(running&&WaitForSingleObject(stop_event.handle,0)!=WAIT_OBJECT_0){
            if(receiver){receiver->poll();if(receiver->state()=="stopped"&&GetTickCount64()/1000.0>=retry){receiver->handle(json{{"action","start"}});retry=GetTickCount64()/1000.0+10;}
                web.status(json{{"state",receiver->state()},{"error",receiver->error()}});
            }else web.status(json{{"state",local_tap&&web.source_active()?"running":"stopped"},{"error",local_tap&&!web.source_active()?"Nativeアプリの受信を開始してください。更新前から起動中の場合は、一度アプリを再起動してください。":""}});
            std::this_thread::sleep_for(std::chrono::milliseconds(25));
        }
        if(receiver)receiver->close();return 0;
    }catch(const std::exception& e){std::cerr<<"Web audio: "<<e.what()<<"\n";return 1;}
}
