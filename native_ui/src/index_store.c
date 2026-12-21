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
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <wchar.h>
#include "listening_dsp.h"
void listening_dsp_index_release(void* data){free(data);}
uint32_t listening_dsp_index_read(const wchar_t* path,void** output,uint64_t* length){
    HANDLE file;uint8_t* data=0;size_t capacity=0,used=0;DWORD error=0;
    if(!path||!output||!length)return ERROR_INVALID_PARAMETER;
    file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_WRITE,0,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,0);
    if(file==INVALID_HANDLE_VALUE)return GetLastError();
    for(;;){
        uint8_t chunk[65536];DWORD actual=0;size_t need;
        if(!ReadFile(file,chunk,sizeof(chunk),&actual,0)){error=GetLastError();break;}
        if(!actual)break;
        if(used>SIZE_MAX-actual){error=ERROR_NOT_ENOUGH_MEMORY;break;}need=used+actual;
        if(need>capacity){
            size_t next=capacity?capacity:65536;uint8_t* resized;
            while(next<need){if(next>SIZE_MAX/2){next=need;break;}next*=2;}
            resized=realloc(data,next);if(!resized){error=ERROR_NOT_ENOUGH_MEMORY;break;}data=resized;capacity=next;
        }
        memcpy(data+used,chunk,actual);used=need;
    }
    CloseHandle(file);
    if(error){free(data);return error;}
    *output=data;*length=used;return 0;
}
uint32_t listening_dsp_index_save(const wchar_t* path,const uint8_t* data,uint64_t bytes){
    size_t n;wchar_t* temporary;HANDLE file;DWORD error=0;uint64_t offset=0;
    if(!path||(!data&&bytes)||bytes>SIZE_MAX)return ERROR_INVALID_PARAMETER;
    n=wcslen(path);if(n>SIZE_MAX/sizeof(wchar_t)-5)return ERROR_INVALID_PARAMETER;
    temporary=malloc((n+5)*sizeof(wchar_t));if(!temporary)return ERROR_NOT_ENOUGH_MEMORY;
    memcpy(temporary,path,n*sizeof(wchar_t));memcpy(temporary+n,L".tmp",5*sizeof(wchar_t));
    file=CreateFileW(temporary,GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE,0,CREATE_ALWAYS,FILE_ATTRIBUTE_NORMAL,0);
    if(file==INVALID_HANDLE_VALUE){error=GetLastError();free(temporary);return error;}
    while(offset<bytes){
        DWORD count=bytes-offset>0x7fffffff?0x7fffffff:(DWORD)(bytes-offset),actual=0;
        if(!WriteFile(file,data+(size_t)offset,count,&actual,0)){error=GetLastError();break;}
        if(!actual){error=ERROR_WRITE_FAULT;break;}offset+=actual;
    }
    if(!CloseHandle(file)&&!error)error=GetLastError();
    if(!error&&!MoveFileExW(temporary,path,MOVEFILE_REPLACE_EXISTING))error=GetLastError();
    free(temporary);return error;
}
uint32_t listening_dsp_folder_stamp(const wchar_t* path,uint64_t* stamp){
    HANDLE file;FILE_BASIC_INFO info;DWORD error=0;
    if(!path||!stamp)return ERROR_INVALID_PARAMETER;
    file=CreateFileW(path,FILE_READ_ATTRIBUTES,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
        0,OPEN_EXISTING,FILE_FLAG_BACKUP_SEMANTICS,0);
    if(file==INVALID_HANDLE_VALUE)return GetLastError();
    if(!GetFileInformationByHandleEx(file,FileBasicInfo,&info,sizeof(info)))error=GetLastError();
    else if(!(info.FileAttributes&FILE_ATTRIBUTE_DIRECTORY))error=ERROR_DIRECTORY;
    CloseHandle(file);if(error)return error;
    *stamp=(uint64_t)info.LastWriteTime.QuadPart;return 0;
}
int listening_dsp_cache_reuse(int64_t now,int64_t stamp,int64_t settle,int has_cached,int64_t cached_stamp){
    uint64_t age;
    if(!has_cached||stamp!=cached_stamp||now<=stamp)return 0;
    age=(uint64_t)now-(uint64_t)stamp;
    return settle<0||age>(uint64_t)settle;
}
