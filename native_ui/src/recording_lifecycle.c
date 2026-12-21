/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#define LISTENING_DSP_EXPORTS
#include <windows.h>
#include <stdint.h>
#include "listening_dsp.h"
int listening_dsp_record_keep(uint64_t samples,uint64_t minimum,uint64_t frames,uint64_t crc,
    uint32_t percent,int discard,int32_t* keep){
    int low=0;
    if(!keep||percent>100)return -1;
    if(percent){
        if(crc>UINT64_MAX/100||frames>UINT64_MAX/percent)return -1;
        low=crc*100<(uint64_t)percent*frames;
    }
    *keep=!(discard||samples<minimum||low);return 0;
}
static DWORD perform(const wchar_t* source,const wchar_t* destination,int operation,
    uint32_t attempts,uint32_t delay){
    uint32_t i;DWORD error;
    for(i=0;i<attempts;++i){
        BOOL ok=operation==1?MoveFileExW(source,destination,0):operation==2?DeleteFileW(source):RemoveDirectoryW(source);
        if(ok)return 0;error=GetLastError();
        if(operation==2&&(error==ERROR_FILE_NOT_FOUND||error==ERROR_PATH_NOT_FOUND))return 0;
        if(operation==2)return error;
        if((error!=ERROR_ACCESS_DENIED&&error!=ERROR_SHARING_VIOLATION&&error!=ERROR_LOCK_VIOLATION)||i+1==attempts)return error;
        Sleep(delay);
    }
    return ERROR_INVALID_PARAMETER;
}
uint32_t listening_dsp_record_finalize(const wchar_t* const* sources,const wchar_t* const* destinations,
    uint32_t count,int publish,const wchar_t* pending,uint32_t attempts,uint32_t delay,uint32_t* completed){
    uint32_t i;DWORD error;
    if(!completed||(!sources&&count)||(publish&&!destinations&&count)||!attempts)return ERROR_INVALID_PARAMETER;
    for(i=0;i<count;++i)if(!sources[i]||(publish&&!destinations[i]))return ERROR_INVALID_PARAMETER;
    *completed=0;
    for(i=0;i<count;++i){
        error=perform(sources[i],publish?destinations[i]:0,publish?1:2,attempts,delay);
        if(error)return error;*completed=i+1;
    }
    if(pending&&pending[0])return perform(pending,0,3,attempts,delay);
    return 0;
}
