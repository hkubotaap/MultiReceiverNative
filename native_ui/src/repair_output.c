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
#define CAPACITY 65536
typedef struct {HANDLE file;uint8_t bytes[CAPACITY];size_t used;} Sink;
typedef struct {Sink wav,edu;uint64_t pcm_bytes,progress[3];int finished,job_active,job_checked;} RepairOutput;
static DWORD write_all(HANDLE file,const uint8_t* bytes,size_t count){
    size_t at=0;while(at<count){DWORD actual=0,n=count-at>0x7fffffff?0x7fffffff:(DWORD)(count-at);
        if(!WriteFile(file,bytes+at,n,&actual,0))return GetLastError();
        if(!actual)return ERROR_WRITE_FAULT;at+=actual;}return 0;
}
static DWORD flush(Sink* s){DWORD error=write_all(s->file,s->bytes,s->used);if(!error)s->used=0;return error;}
static DWORD append(Sink* s,const uint8_t* data,size_t bytes){
    while(bytes){size_t part=CAPACITY-s->used;DWORD error;
        if(part>bytes)part=bytes;memcpy(s->bytes+s->used,data,part);s->used+=part;data+=part;bytes-=part;
        if(s->used==CAPACITY){error=flush(s);if(error)return error;}}
    return 0;
}
static void le16(uint8_t* p,unsigned n){p[0]=(uint8_t)n;p[1]=(uint8_t)(n>>8);}
static void le32(uint8_t* p,uint32_t n){unsigned i;for(i=0;i<4;++i)p[i]=(uint8_t)(n>>(8*i));}
static void header(uint8_t* h,uint32_t bytes){
    memset(h,0,44);memcpy(h,"RIFF",4);le32(h+4,bytes+36);memcpy(h+8,"WAVEfmt ",8);
    le32(h+16,16);le16(h+20,1);le16(h+22,1);le32(h+24,8000);le32(h+28,16000);
    le16(h+32,2);le16(h+34,16);memcpy(h+36,"data",4);le32(h+40,bytes);
}
void listening_dsp_repair_output_destroy(void* handle){
    RepairOutput* c=handle;if(!c)return;
    if(c->wav.file)CloseHandle(c->wav.file);if(c->edu.file)CloseHandle(c->edu.file);free(c);
}
void* listening_dsp_repair_output_create(void* wav,void* edu,uint32_t* error){
    RepairOutput* c;if(!error)return 0;*error=0;
    if(!wav||!edu||wav==INVALID_HANDLE_VALUE||edu==INVALID_HANDLE_VALUE){*error=ERROR_INVALID_HANDLE;return 0;}
    c=calloc(1,sizeof(*c));if(!c){*error=ERROR_NOT_ENOUGH_MEMORY;return 0;}
    if(!DuplicateHandle(GetCurrentProcess(),wav,GetCurrentProcess(),&c->wav.file,0,FALSE,DUPLICATE_SAME_ACCESS)
        ||!DuplicateHandle(GetCurrentProcess(),edu,GetCurrentProcess(),&c->edu.file,0,FALSE,DUPLICATE_SAME_ACCESS)){
        *error=GetLastError();listening_dsp_repair_output_destroy(c);return 0;}
    header(c->wav.bytes,0);c->wav.used=44;return c;
}
uint32_t listening_dsp_repair_output_pcm(void* handle,const uint8_t* data,uint64_t bytes){
    RepairOutput* c=handle;DWORD error;
    if(!c||c->finished)return ERROR_INVALID_PARAMETER;
    if((!data&&bytes)||bytes%2||bytes>SIZE_MAX){c->finished=1;return ERROR_INVALID_PARAMETER;}
    if(bytes>UINT32_MAX-36-c->pcm_bytes){c->finished=1;return ERROR_FILE_TOO_LARGE;}
    error=append(&c->wav,data,(size_t)bytes);
    if(error){c->finished=1;return error;}c->pcm_bytes+=bytes;return 0;
}
uint32_t listening_dsp_repair_output_text(void* handle,const uint8_t* data,uint64_t bytes){
    RepairOutput* c=handle;size_t at=0,start=0;DWORD error=0;
    if(!c||c->finished)return ERROR_INVALID_PARAMETER;
    if((!data&&bytes)||bytes>SIZE_MAX){c->finished=1;return ERROR_INVALID_PARAMETER;}
    while(at<(size_t)bytes){
        if(data[at]=='\n'){
            error=append(&c->edu,data+start,at-start);if(error)break;
            error=append(&c->edu,(const uint8_t*)"\r\n",2);if(error)break;start=at+1;
        }++at;
    }
    if(!error&&start<(size_t)bytes)error=append(&c->edu,data+start,(size_t)bytes-start);
    if(error)c->finished=1;return error;
}
uint32_t listening_dsp_repair_output_row(void* handle,const uint8_t* pcm,uint64_t pcm_bytes,
    const uint8_t* text,uint64_t text_bytes){
    uint32_t error=listening_dsp_repair_output_pcm(handle,pcm,pcm_bytes);
    if(error)return error;return listening_dsp_repair_output_text(handle,text,text_bytes);
}
int listening_dsp_repair_job_begin(void* handle,const uint8_t* raw,uint64_t bytes,uint64_t samples){
    RepairOutput* c=handle;
    if(!c||c->finished||c->job_active||c->pcm_bytes||c->edu.used)return 1;
    if(!raw||bytes!=52||memcmp(raw,"T98RAW03",8)||raw[48]!=2)return 1;
    c->progress[0]=c->progress[1]=0;c->progress[2]=samples;c->job_active=1;return 0;
}
const uint64_t* listening_dsp_repair_job_progress(void* handle){
    RepairOutput* c=handle;return c&&c->job_active?c->progress:0;
}
uint32_t listening_dsp_repair_job_row(void* handle,const uint8_t* pcm,uint64_t pcm_bytes,
    const uint8_t* text,uint64_t text_bytes,uint32_t flags){
    RepairOutput* c=handle;uint32_t error;
    if(!c)return ERROR_INVALID_PARAMETER;
    if(c->job_active){
        if(c->job_checked||flags>3||((flags&1)?pcm_bytes!=1280:pcm_bytes!=0)
            ||((flags&2)&&!(flags&1))||c->progress[0]>=UINT64_MAX/640){
            c->finished=1;return ERROR_INVALID_DATA;}
    }
    error=listening_dsp_repair_output_row(c,pcm,pcm_bytes,text,text_bytes);if(error)return error;
    if(c->job_active&&(flags&1)){++c->progress[0];if(flags&2)++c->progress[1];}return 0;
}
int listening_dsp_repair_job_check(void* handle,int has_tail){
    RepairOutput* c=handle;
    if(!c||c->finished||!c->job_active)return 1;
    if(has_tail||c->progress[0]>UINT64_MAX/1280||c->progress[0]*640!=c->progress[2]
        ||c->progress[0]*1280!=c->pcm_bytes){
        c->finished=1;return 1;}
    c->job_checked=1;return 0;
}
uint32_t listening_dsp_repair_output_finish(void* handle){
    RepairOutput* c=handle;DWORD error;LARGE_INTEGER zero;uint8_t h[44];
    if(!c||c->finished)return ERROR_INVALID_PARAMETER;
    if(c->job_active&&(!c->job_checked||c->progress[0]>UINT64_MAX/1280
        ||c->progress[0]*1280!=c->pcm_bytes)){c->finished=1;return ERROR_INVALID_DATA;}
    c->finished=1;
    error=flush(&c->wav);if(error)return error;error=flush(&c->edu);if(error)return error;
    zero.QuadPart=0;if(!SetFilePointerEx(c->wav.file,zero,0,FILE_BEGIN))return GetLastError();
    header(h,(uint32_t)c->pcm_bytes);return write_all(c->wav.file,h,sizeof(h));
}
