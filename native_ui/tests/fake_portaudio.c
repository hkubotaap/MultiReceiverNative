/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Test-only blocking PortAudio surface. Never opens hardware. */
#include <windows.h>
#include <stdint.h>
#include <stddef.h>
#define EXPORT __declspec(dllexport)
typedef struct {int device,channels;unsigned long format;double latency;void* extra;} Parameters;
static HANDLE entered,release;
static int rc_open,rc_start,rc_write,next_open,next_write;static uint32_t counters[16];
EXPORT void test_reset(void){unsigned i;rc_open=rc_start=rc_write=next_open=next_write=0;for(i=0;i<16;++i)counters[i]=0;}
EXPORT void test_configure(int open,int start,int write){rc_open=open;rc_start=start;rc_write=write;}
EXPORT uint32_t test_value(unsigned index){return index<16?counters[index]:0;}
EXPORT void test_block_write(int enabled){
    if(entered)CloseHandle(entered);if(release)CloseHandle(release);entered=release=0;
    if(enabled){entered=CreateEventW(0,TRUE,FALSE,0);release=CreateEventW(0,TRUE,FALSE,0);}
}
EXPORT int test_wait_writing(unsigned long milliseconds){return entered&&WaitForSingleObject(entered,milliseconds)==WAIT_OBJECT_0;}
EXPORT void test_release_write(void){if(release)SetEvent(release);}
EXPORT void test_fail_next_open(int code){next_open=code;}
EXPORT void test_fail_next_write(int code){next_write=code;}
EXPORT int Pa_OpenStream(void** stream,const Parameters* input,const Parameters* output,double rate,
    unsigned long block,unsigned long flags,void* callback,void* context){
    ++counters[0];counters[12]=GetCurrentThreadId();*stream=0;
    if(input||!output||output->channels!=1||output->format!=8||output->extra||rate!=48000.||callback||context)return -9998;
    counters[5]=flags;counters[6]=(uint32_t)output->device;counters[7]=(uint32_t)output->channels;
    counters[9]=block;counters[11]=(uint32_t)(output->latency*1000000.);
    if(next_open){int rc=next_open;next_open=0;return rc;}
    if(rc_open)return rc_open;*stream=(void*)(uintptr_t)1;return 0;
}
EXPORT int Pa_StartStream(void* stream){++counters[1];return stream?rc_start:-9988;}
EXPORT int Pa_WriteStream(void* stream,const void* input,unsigned long frames){
    const uint8_t* bytes=input;unsigned long i;uint32_t hash=2166136261u;
    ++counters[2];counters[4]=frames;counters[13]=GetCurrentThreadId();
    if(entered){SetEvent(entered);if(WaitForSingleObject(release,3000)!=WAIT_OBJECT_0)return -9999;}
    for(i=0;i<frames*2;++i)hash=(hash^bytes[i])*16777619u;
    counters[8]=hash;counters[10]=frames*2;
    if(next_write){int rc=next_write;next_write=0;return rc;}
    return stream?rc_write:-9988;
}
EXPORT int Pa_CloseStream(void* stream){++counters[3];counters[14]=GetCurrentThreadId();return stream?0:-9988;}
