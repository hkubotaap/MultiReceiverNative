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
#include <stdlib.h>
#include <string.h>
#include "listening_dsp.h"
uint32_t listening_dsp_repair_source_stamps(const wchar_t* const* paths,uint32_t count,uint64_t* stamps){
    uint32_t i;if((!paths||!stamps)&&count)return ERROR_INVALID_PARAMETER;
    for(i=0;i<count;++i){
        HANDLE file;FILE_BASIC_INFO basic;FILE_STANDARD_INFO standard;DWORD error=0;
        if(!paths[i])return ERROR_INVALID_PARAMETER;
        file=CreateFileW(paths[i],FILE_READ_ATTRIBUTES,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
            0,OPEN_EXISTING,FILE_FLAG_BACKUP_SEMANTICS,0);
        if(file==INVALID_HANDLE_VALUE)return GetLastError();
        if(!GetFileInformationByHandleEx(file,FileBasicInfo,&basic,sizeof(basic))
            ||!GetFileInformationByHandleEx(file,FileStandardInfo,&standard,sizeof(standard)))error=GetLastError();
        else if(standard.Directory||standard.EndOfFile.QuadPart<0)error=ERROR_INVALID_PARAMETER;
        CloseHandle(file);if(error)return error;
        stamps[(size_t)i*2]=(uint64_t)standard.EndOfFile.QuadPart;
        stamps[(size_t)i*2+1]=(uint64_t)basic.LastWriteTime.QuadPart;
    }return 0;
}
static uint32_t le32(const uint8_t* p){return p[0]|(uint32_t)p[1]<<8|(uint32_t)p[2]<<16|(uint32_t)p[3]<<24;}
static uint16_t le16(const uint8_t* p){return p[0]|(uint16_t)p[1]<<8;}
/* Read only metadata. Preserve wave's declared data length (including odd or
 * physically truncated PCM); the repair timeline/RAW checks own consistency. */
static int at(HANDLE file,uint64_t offset,uint8_t* data,DWORD size,uint32_t* error){
    LARGE_INTEGER position;DWORD read=0;position.QuadPart=(LONGLONG)offset;
    if(!SetFilePointerEx(file,position,0,FILE_BEGIN)||!ReadFile(file,data,size,&read,0)){
        *error=GetLastError();return -1;
    }
    return read==size?0:1;
}
static int chunks(HANDLE file,uint64_t* frames,uint32_t* error){
    static const uint8_t pcm_guid[16]={1,0,0,0,0,0,0x10,0,0x80,0,0,0xaa,0,0x38,0x9b,0x71};
    uint8_t h[40];uint64_t end,offset=12;int format=0,result;
    result=at(file,0,h,12,error);if(result)return result;
    if(memcmp(h,"RIFF",4)||memcmp(h+8,"WAVE",4)||le32(h+4)<4)return 1;
    end=(uint64_t)le32(h+4)+8;
    while(offset<=end&&end-offset>=8){
        uint32_t size;uint64_t body;unsigned bits,tag;
        result=at(file,offset,h,8,error);if(result)return result;
        size=le32(h+4);body=offset+8;
        if(!memcmp(h,"data",4)){
            if(!format)return 1;*frames=size/2;return 0;
        }
        if(!memcmp(h,"fmt ",4)){
            if(size<16||end-body<16)return 1;
            result=at(file,body,h,16,error);if(result)return result;
            tag=le16(h);bits=le16(h+14);
            /* wave rounds sample bits up to a byte and ignores average byte
             * rate/block alignment when determining the frame count. */
            if(le16(h+2)!=1||le32(h+4)!=8000||(bits+7)/8!=2)return 1;
            if(tag==0xfffe){
                if(size<40||end-body<40)return 1;
                result=at(file,body+16,h,24,error);if(result)return result;
                if(memcmp(h+8,pcm_guid,sizeof(pcm_guid)))return 1;
            }else if(tag!=1)return 1;
            format=1;
        }
        /* wave skips padding, but rejects a seek past the parent RIFF size. */
        offset=body+(uint64_t)size+(size&1);if(offset>end)return 1;
    }
    return 1;
}
int listening_dsp_repair_wave_frames(const wchar_t* path,uint64_t* frames,uint32_t* error){
    HANDLE file;uint8_t h[44];DWORD read=0;uint32_t data,riff;int result;
    if(!path||!frames||!error)return 1;*error=0;
    file=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_WRITE,0,OPEN_EXISTING,0,0);
    if(file==INVALID_HANDLE_VALUE){*error=GetLastError();return -1;}
    if(!ReadFile(file,h,sizeof(h),&read,0)){*error=GetLastError();CloseHandle(file);return -1;}
    if(read==44&&!memcmp(h,"RIFF",4)&&!memcmp(h+8,"WAVEfmt ",8)&&le32(h+16)==16
        &&le16(h+20)==1&&le16(h+22)==1&&le32(h+24)==8000&&le32(h+28)==16000
        &&le16(h+32)==2&&le16(h+34)==16&&!memcmp(h+36,"data",4)){
        riff=le32(h+4);data=le32(h+40);
        if(riff>=36&&data%2==0&&data<=riff-36){*frames=data/2;CloseHandle(file);return 0;}
    }
    result=chunks(file,frames,error);CloseHandle(file);return result;
}

/* A closed repair owns three source stamps until publication or abort. No
 * handles are retained and no paths are borrowed across the API boundary. */
void* listening_dsp_repair_snapshot_create(const wchar_t* const* paths,uint32_t* error){
    uint64_t* values;if(!error)return 0;*error=0;
    values=malloc(6*sizeof(*values));if(!values){*error=ERROR_NOT_ENOUGH_MEMORY;return 0;}
    *error=listening_dsp_repair_source_stamps(paths,3,values);
    if(*error){free(values);return 0;}return values;
}
const uint64_t* listening_dsp_repair_snapshot_values(void* handle){return handle;}
int listening_dsp_repair_snapshot_check(void* handle,const wchar_t* const* paths,uint32_t* error){
    uint64_t current[6];if(!error)return -1;*error=0;
    if(!handle){*error=ERROR_INVALID_PARAMETER;return -1;}
    *error=listening_dsp_repair_source_stamps(paths,3,current);if(*error)return -1;
    return memcmp(handle,current,sizeof(current))!=0;
}
void listening_dsp_repair_snapshot_destroy(void* handle){free(handle);}
