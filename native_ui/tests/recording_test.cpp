/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "recording_source.hpp"
#include "pcm_player.h"
#include <windows.h>
#include <atomic>
#include <iostream>
#include <stdexcept>

int wmain(int argc,wchar_t** argv){
    try{
        if(argc==2&&std::wstring(argv[1])==L"--audio-device"){
            struct Player {T98PcmPlayer* p=t98_pcm_create();~Player(){t98_pcm_destroy(p);}} player;
            std::vector<std::int16_t> silence(48000);
            auto check=[](unsigned result){if(result)throw std::runtime_error("WinMM operation failed: "+std::to_string(result));};
            if(!player.p)throw std::runtime_error("Cannot create PCM player");
            check(t98_pcm_load(player.p,silence.data(),silence.size(),48000));
            check(t98_pcm_play(player.p));Sleep(70);check(t98_pcm_pause(player.p));
            auto paused=t98_pcm_status(player.p);Sleep(30);
            if(!paused.paused||t98_pcm_status(player.p).position!=paused.position)throw std::runtime_error("Device did not pause");
            check(t98_pcm_seek(player.p,24000));
            if(!t98_pcm_status(player.p).paused)throw std::runtime_error("Seek lost paused state");
            check(t98_pcm_play(player.p));Sleep(40);check(t98_pcm_volume(player.p,.55));
            auto current=t98_pcm_status(player.p);
            if(!current.playing||current.position<24000)throw std::runtime_error("Device did not resume after seek");
            check(t98_pcm_stop(player.p));
            std::cout<<"WinMM silent-output pause/seek/volume/stop checks passed\n";return 0;
        }
        if(argc==7&&std::wstring(argv[1])==L"--render"){
            auto key=t98::recording_key(std::filesystem::path(argv[5]).u8string());
            t98::RecordingOptions options;options.key=key;
            std::atomic<bool> cancel{false};
            auto pcm=t98::recording_pcm(argv[2],argv[3],argv[4],options,cancel);
            t98::recording_wav(argv[6],pcm);
            std::cout<<"{\"samples\":"<<pcm.size()<<",\"rate\":48000,\"python\":false}\n";
            return 0;
        }
        if(t98::recording_key("123")!=123||t98::recording_key("2-123")!=((2u<<15)|123)
            ||t98::recording_key("15-00000")!=0)throw std::runtime_error("Key conversion failed");
        for(const char* invalid:{"","-1","16-123","32768","2-3-4"," 123","1.5"}){
            bool rejected=false;try{t98::recording_key(invalid);}catch(const std::exception&){rejected=true;}
            if(!rejected)throw std::runtime_error("Invalid key accepted");
        }
        std::cout<<"Native recording key checks passed\n";return 0;
    }catch(const std::exception& error){std::cerr<<error.what()<<'\n';return 1;}
}
