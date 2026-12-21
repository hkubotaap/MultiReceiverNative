/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// Internal file adapter for the existing recording library; no user interface.
#include "recording_metadata_reader.hpp"
#define RECORDING_METADATA_EXPORTS
#include "recording_metadata_api.h"
#include <cstdio>

uint32_t recording_metadata_abi(){return 1;}
int recording_metadata_write(const wchar_t* raw,const wchar_t* edu,
    const wchar_t* map,const wchar_t* output,unsigned* count,std::uint64_t* upper_bound,
    unsigned* available,char* error,unsigned capacity){
    if(!error||!capacity)return -1;
    if(!raw||!edu||!map||!output||!count||!upper_bound||!available){
        std::snprintf(error,capacity,"Invalid recording metadata argument");return -1;
    }
    try{
        const std::atomic<bool> cancelled{false};
        const auto summary=t98::write_recording_metadata(raw,edu,map,output,cancelled);
        *count=summary.count;*upper_bound=summary.upper_bound;*available=summary.available;
        error[0]=0;return 0;
    }catch(const std::exception& failure){std::snprintf(error,capacity,"%s",failure.what());return -1;}
    catch(...){std::snprintf(error,capacity,"Unknown recording metadata error");return -1;}
}
