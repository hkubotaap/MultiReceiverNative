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
/* Byte copy into a pre-created, distinct backup. Keep attributes/timestamps of
 * the existing backup, like copyfile rather than a metadata-preserving copy. */
static DWORD backup_bytes(const wchar_t* source,const wchar_t* target){
    HANDLE input,output;BY_HANDLE_FILE_INFORMATION a,b;DWORD error=0;LARGE_INTEGER zero;
    uint8_t block[65536];
    input=CreateFileW(source,GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_WRITE,0,OPEN_EXISTING,0,0);
    if(input==INVALID_HANDLE_VALUE)return GetLastError();
    output=CreateFileW(target,GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE,0,OPEN_EXISTING,0,0);
    if(output==INVALID_HANDLE_VALUE){error=GetLastError();CloseHandle(input);return error;}
    if(!GetFileInformationByHandle(input,&a)||!GetFileInformationByHandle(output,&b))error=GetLastError();
    else if(a.dwVolumeSerialNumber==b.dwVolumeSerialNumber&&a.nFileIndexHigh==b.nFileIndexHigh
            &&a.nFileIndexLow==b.nFileIndexLow)error=ERROR_INVALID_PARAMETER;
    zero.QuadPart=0;
    if(!error&&(!SetFilePointerEx(output,zero,0,FILE_BEGIN)||!SetEndOfFile(output)))error=GetLastError();
    while(!error){
        DWORD read=0,offset=0;
        if(!ReadFile(input,block,sizeof(block),&read,0)){error=GetLastError();break;}
        if(!read)break;
        while(offset<read){DWORD written=0;
            if(!WriteFile(output,block+offset,read-offset,&written,0)){error=GetLastError();break;}
            if(!written){error=ERROR_WRITE_FAULT;break;}offset+=written;
        }
    }
    if(!CloseHandle(output)&&!error)error=GetLastError();CloseHandle(input);return error;
}
uint32_t listening_dsp_repair_publish(const wchar_t* wav,const wchar_t* edu,const wchar_t* wav_stage,
    const wchar_t* edu_stage,const wchar_t* backup,uint32_t* phase,uint32_t* rollback){
    DWORD error;
    if(!wav||!edu||!wav_stage||!edu_stage||!backup||!phase||!rollback)return ERROR_INVALID_PARAMETER;
    *phase=1;*rollback=0;error=backup_bytes(wav,backup);if(error)return error;
    *phase=2;if(!MoveFileExW(wav_stage,wav,MOVEFILE_REPLACE_EXISTING))return GetLastError();
    *phase=3;if(!MoveFileExW(edu_stage,edu,MOVEFILE_REPLACE_EXISTING)){
        error=GetLastError();
        if(!MoveFileExW(backup,wav,MOVEFILE_REPLACE_EXISTING)){*rollback=GetLastError();*phase=4;}
        return error;
    }
    *phase=0;return 0;
}
/* eligible bits: AMBE, kept, waited-for-key, secret header; then key/session. */
uint32_t listening_dsp_repair_route(uint32_t flags){
    if((flags&15)!=15)return 0;
    return flags&16?1:flags&32?2:0;
}
