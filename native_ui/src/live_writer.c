/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#define LIVE_WRITER_EXPORTS
#include <windows.h>
#include <stdlib.h>
#include <stdint.h>
#include <limits.h>
#include <math.h>
#include "live_writer.h"
#define INVALID (-20000)
typedef struct {int device,channels;unsigned long format;double latency;void* extra;} Parameters;
typedef struct {
    HMODULE module;void* stream;
    int (*open)(void**,const Parameters*,const Parameters*,double,unsigned long,unsigned long,void*,void*);
    int (*start)(void*);int (*write)(void*,const void*,unsigned long);int (*close)(void*);
} LiveWriter;
void library_audio_writer_destroy(void* handle){
    LiveWriter* w=handle;if(!w)return;
    if(w->stream&&w->close)w->close(w->stream);
    if(w->module)FreeLibrary(w->module);free(w);
}
void* library_audio_writer_create(const wchar_t* path,int device,double latency,
    unsigned long flags,unsigned long blocksize,int* error){
    LiveWriter* w;Parameters parameters;int rc;
    if(!error)return 0;*error=INVALID;
    if(!path||device<0||!isfinite(latency)||latency<0.)return 0;
    w=calloc(1,sizeof(*w));if(!w)return 0;
    w->module=LoadLibraryW(path);if(!w->module){library_audio_writer_destroy(w);return 0;}
#define LOAD(member,name) *(FARPROC*)&w->member=GetProcAddress(w->module,name);if(!w->member){library_audio_writer_destroy(w);return 0;}
    LOAD(open,"Pa_OpenStream");LOAD(start,"Pa_StartStream");LOAD(write,"Pa_WriteStream");LOAD(close,"Pa_CloseStream");
#undef LOAD
    parameters.device=device;parameters.channels=1;parameters.format=8;parameters.latency=latency;parameters.extra=0;
    rc=w->open(&w->stream,0,&parameters,48000.,blocksize,flags,0,0);
    if(!rc)rc=w->start(w->stream);
    if(rc){*error=rc;library_audio_writer_destroy(w);return 0;}
    *error=0;return w;
}
int library_audio_writer_write(void* handle,const uint8_t* data,uint64_t bytes){
    LiveWriter* w=handle;
    if(!w||!w->stream||(!data&&bytes)||bytes%2||bytes/2>ULONG_MAX)return INVALID;
    return w->write(w->stream,data,(unsigned long)(bytes/2));
}

void* library_audio_retry_create(void){return CreateEventW(0,TRUE,FALSE,0);}
void library_audio_retry_destroy(void* event){if(event)CloseHandle(event);}
int library_audio_retry_signal(void* event){return event&&SetEvent(event)?0:-1;}
int library_audio_retry_reset(void* event){return event&&ResetEvent(event)?0:-1;}
int library_audio_retry_wait(void* event,unsigned long milliseconds){
    DWORD result;if(!event)return -1;result=WaitForSingleObject(event,milliseconds);
    return result==WAIT_OBJECT_0?1:result==WAIT_TIMEOUT?0:-1;
}

unsigned library_audio_write_state_size(void){return sizeof(LiveWriteState);}
static int increase(uint64_t* value,uint64_t amount){
    if(amount>UINT64_MAX-*value)return -1;*value+=amount;return 0;
}
int library_audio_write_transition(LiveWriteState* state,int event,uint64_t bytes,
    int underflow,int64_t threshold,double now,double gain,uint32_t* action,double* until){
    LiveWriteState next;uint32_t flags=0;double expires=0.;
    if(!state||!action||!until||event<1||event>3)return -1;
    next=*state;
    if(event==1){
        if(next.opens&&increase(&next.reopens,1))return -1;
        if(increase(&next.opens,1))return -1;
    }else if(event==2){
        if(increase(&next.failures,1))return -1;
        next.streak=0;flags=4|8;
    }else{
        if(increase(&next.writes,1)||increase(&next.bytes,bytes))return -1;
        flags=1;
        if(gain>0.){double duration=(double)bytes/96000.;expires=now+(duration>.3?duration:.3);flags|=2;}
        if(underflow){
            if(increase(&next.underflows,1)||increase(&next.streak,1))return -1;
            if(threshold<=0||next.streak>=(uint64_t)threshold){flags|=4;next.streak=0;}
        }else next.streak=0;
    }
    *state=next;*action=flags;*until=expires;return 0;
}
