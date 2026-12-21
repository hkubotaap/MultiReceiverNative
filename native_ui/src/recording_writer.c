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
typedef struct {HANDLE file;uint64_t wav_bytes;int wav_started;} RecordingFile;
void* listening_dsp_file_create(void* file){
    HANDLE copy;RecordingFile* c;
    if(!file||file==INVALID_HANDLE_VALUE||!DuplicateHandle(GetCurrentProcess(),file,GetCurrentProcess(),&copy,0,FALSE,DUPLICATE_SAME_ACCESS))return 0;
    c=calloc(1,sizeof(*c));if(!c){CloseHandle(copy);return 0;}c->file=copy;return c;
}
void listening_dsp_file_destroy(void* handle){RecordingFile* c=handle;if(c){CloseHandle(c->file);free(c);}}
int listening_dsp_file_seek(void* handle,int64_t offset,int whence,uint64_t* position){
    RecordingFile* c=handle;LARGE_INTEGER at,result;
    if(!c||!position||whence<0||whence>2)return ERROR_INVALID_PARAMETER;
    at.QuadPart=offset;
    if(!SetFilePointerEx(c->file,at,&result,(DWORD)whence))return (int)GetLastError();
    *position=(uint64_t)result.QuadPart;return 0;
}
int listening_dsp_file_write(void* handle,const uint8_t* data,uint64_t bytes){
    RecordingFile* c=handle;uint64_t offset=0;
    if(!c||(!data&&bytes)||bytes>SIZE_MAX)return ERROR_INVALID_PARAMETER;
    while(offset<bytes){
        DWORD count=bytes-offset>0x7fffffff?0x7fffffff:(DWORD)(bytes-offset),actual=0;
        if(!WriteFile(c->file,data+(size_t)offset,count,&actual,0))return (int)GetLastError();
        if(!actual)return ERROR_WRITE_FAULT;offset+=actual;
    }
    return 0;
}
int listening_dsp_file_read(void* handle,uint8_t* output,uint64_t capacity,uint64_t* count){
    RecordingFile* c=handle;DWORD actual=0,n;
    if(!c||!count||(!output&&capacity)||capacity>SIZE_MAX)return ERROR_INVALID_PARAMETER;
    *count=0;n=capacity>0x7ffff000?0x7ffff000:(DWORD)capacity;
    if(!ReadFile(c->file,output,n,&actual,0))return (int)GetLastError();
    *count=actual;return 0;
}
/* Keep the original four-operation order and partial-failure semantics. */
int listening_dsp_raw_append(void* handle,const uint8_t* head,uint64_t head_bytes,
    const uint8_t* payload,uint64_t payload_bytes){
    uint64_t position;int error;
    if(!handle||(!head&&head_bytes)||(!payload&&payload_bytes)
        ||head_bytes>SIZE_MAX||payload_bytes>SIZE_MAX)return ERROR_INVALID_PARAMETER;
    error=listening_dsp_file_seek(handle,0,0,&position);if(error)return error;
    error=listening_dsp_file_write(handle,head,head_bytes);if(error)return error;
    error=listening_dsp_file_seek(handle,0,2,&position);if(error)return error;
    return listening_dsp_file_write(handle,payload,payload_bytes);
}
static void le16(uint8_t* p,unsigned n){p[0]=(uint8_t)n;p[1]=(uint8_t)(n>>8);}
static void le32(uint8_t* p,uint32_t n){unsigned i;for(i=0;i<4;++i)p[i]=(uint8_t)(n>>(8*i));}
static int header(RecordingFile* c,uint64_t bytes){
    uint8_t h[44]={0};uint64_t position;int error;
    memcpy(h,"RIFF",4);le32(h+4,(uint32_t)bytes+36);memcpy(h+8,"WAVEfmt ",8);
    le32(h+16,16);le16(h+20,1);le16(h+22,1);le32(h+24,8000);le32(h+28,16000);
    le16(h+32,2);le16(h+34,16);memcpy(h+36,"data",4);le32(h+40,(uint32_t)bytes);
    error=listening_dsp_file_seek(c,0,0,&position);if(error)return error;
    return listening_dsp_file_write(c,h,44);
}
int listening_dsp_wav_write(void* handle,const uint8_t* data,uint64_t bytes){
    RecordingFile* c=handle;uint64_t position;int error;
    if(!c||(!data&&bytes)||bytes%2)return ERROR_INVALID_PARAMETER;
    if(bytes>UINT32_MAX-36-c->wav_bytes)return ERROR_FILE_TOO_LARGE;
    if(!c->wav_started){error=header(c,0);if(error)return error;c->wav_started=1;}
    error=listening_dsp_file_seek(c,(int64_t)(44+c->wav_bytes),0,&position);if(error)return error;
    error=listening_dsp_file_write(c,data,bytes);if(error)return error;
    c->wav_bytes+=bytes;
    error=header(c,c->wav_bytes);if(error)return error;
    return listening_dsp_file_seek(c,(int64_t)(44+c->wav_bytes),0,&position);
}
int listening_dsp_wav_finish(void* handle){
    RecordingFile* c=handle;uint64_t position;int error;if(!c)return ERROR_INVALID_PARAMETER;
    error=header(c,c->wav_bytes);if(error)return error;c->wav_started=1;
    return listening_dsp_file_seek(c,(int64_t)(44+c->wav_bytes),0,&position);
}
