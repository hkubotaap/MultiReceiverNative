/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#define OUTPUT_LOOP_EXPORTS
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <process.h>
#include <math.h>
#include "output_loop.h"

typedef struct {
    CRITICAL_SECTION lock;HANDLE stop,work,change,ready,ack,thread;
    wchar_t* path;int device,busy,reopen,pending;double latency;
    unsigned long flags,blocksize,retry_ms;int64_t threshold;
    const uint8_t* pcm;uint64_t bytes;LiveWriteState state;OutputEvent event;
} OutputLoop;
static int stopped(OutputLoop* c){return WaitForSingleObject(c->stop,0)==WAIT_OBJECT_0;}
static int post(OutputLoop* c,unsigned kind,int error,uint32_t action,uint64_t bytes,double duration){
    HANDLE waits[2]={c->stop,c->ack};
    EnterCriticalSection(&c->lock);
    memset(&c->event,0,sizeof(c->event));c->event.kind=kind;c->event.error=error;c->event.action=action;
    c->event.bytes=bytes;c->event.state=c->state;c->event.duration=duration;c->pending=1;
    LeaveCriticalSection(&c->lock);SetEvent(c->ready);
    return WaitForMultipleObjects(2,waits,FALSE,INFINITE)==WAIT_OBJECT_0+1;
}
static int wait_retry(OutputLoop* c){
    HANDLE waits[2]={c->stop,c->change};DWORD rc=WaitForMultipleObjects(2,waits,FALSE,c->retry_ms);
    if(rc==WAIT_OBJECT_0)return 0;
    if(rc==WAIT_OBJECT_0+1){
        EnterCriticalSection(&c->lock);c->reopen=1;LeaveCriticalSection(&c->lock);
        return post(c,5,0,0,0,0.);
    }
    return rc==WAIT_TIMEOUT;
}
static unsigned __stdcall run_output(void* handle){
    OutputLoop* c=handle;void* writer=0;HANDLE waits[3]={c->stop,c->work,c->change};
    for(;;){
        DWORD rc=WaitForMultipleObjects(3,waits,FALSE,INFINITE);
        const uint8_t* pcm;uint64_t bytes;int done=0;
        if(rc==WAIT_OBJECT_0||rc==WAIT_FAILED)break;
        if(rc==WAIT_OBJECT_0+2){EnterCriticalSection(&c->lock);c->reopen=1;LeaveCriticalSection(&c->lock);continue;}
        EnterCriticalSection(&c->lock);pcm=c->pcm;bytes=c->bytes;LeaveCriticalSection(&c->lock);
        while(!stopped(c)){
            int reopen,device,error;double latency;unsigned long flags,blocksize;uint32_t action;double duration;
            if(WaitForSingleObject(c->change,0)==WAIT_OBJECT_0){
                EnterCriticalSection(&c->lock);c->reopen=1;LeaveCriticalSection(&c->lock);
                if(!post(c,5,0,0,0,0.))break;
            }
            EnterCriticalSection(&c->lock);
            reopen=c->reopen;c->reopen=0;device=c->device;latency=c->latency;flags=c->flags;blocksize=c->blocksize;
            LeaveCriticalSection(&c->lock);
            if(reopen&&writer){library_audio_writer_destroy(writer);writer=0;}
            if(!writer){
                writer=library_audio_writer_create(c->path,device,latency,flags,blocksize,&error);
                if(!writer){if(!post(c,2,error,0,0,0.)||!wait_retry(c))break;continue;}
                if(library_audio_write_transition(&c->state,1,0,0,c->threshold,0.,1.,&action,&duration)){
                    post(c,7,-20001,0,0,0.);goto finish;
                }
                if(!post(c,1,0,action,0,0.))break;
            }
            if(stopped(c))break;
            if(WaitForSingleObject(c->change,0)==WAIT_OBJECT_0){
                EnterCriticalSection(&c->lock);c->reopen=1;LeaveCriticalSection(&c->lock);
                if(!post(c,5,0,0,0,0.))break;
                continue;
            }
            error=library_audio_writer_write(writer,pcm,bytes);
            if(error&&error!=-9980){
                if(library_audio_write_transition(&c->state,2,0,0,c->threshold,0.,1.,&action,&duration)){
                    post(c,7,-20001,0,0,0.);goto finish;
                }
                library_audio_writer_destroy(writer);writer=0;
                if(!post(c,4,error,action,bytes,0.)||!wait_retry(c))break;
                done=1;break;
            }
            if(library_audio_write_transition(&c->state,3,bytes,error==-9980,c->threshold,0.,1.,&action,&duration)){
                post(c,7,-20001,0,0,0.);goto finish;
            }
            if(!post(c,3,error,action,bytes,duration))break;
            if(action&4){library_audio_writer_destroy(writer);writer=0;}
            done=1;break;
        }
        EnterCriticalSection(&c->lock);c->pcm=0;c->bytes=0;c->busy=0;LeaveCriticalSection(&c->lock);
        if(stopped(c)||!done)break;
        if(!post(c,6,0,0,0,0.))break;
    }
finish:
    if(writer)library_audio_writer_destroy(writer);return 0;
}
unsigned library_audio_loop_event_size(void){return sizeof(OutputEvent);}
void library_audio_loop_stop(void* handle){OutputLoop* c=handle;if(c&&c->stop)SetEvent(c->stop);}
void library_audio_loop_interrupt(void* handle){OutputLoop* c=handle;if(c&&c->change)SetEvent(c->change);}
void library_audio_loop_ack(void* handle){
    OutputLoop* c=handle;if(!c)return;EnterCriticalSection(&c->lock);c->pending=0;LeaveCriticalSection(&c->lock);SetEvent(c->ack);
}
void library_audio_loop_destroy(void* handle){
    OutputLoop* c=handle;if(!c)return;library_audio_loop_stop(c);
    if(c->thread){WaitForSingleObject(c->thread,INFINITE);CloseHandle(c->thread);}
    if(c->stop)CloseHandle(c->stop);if(c->work)CloseHandle(c->work);if(c->change)CloseHandle(c->change);
    if(c->ready)CloseHandle(c->ready);if(c->ack)CloseHandle(c->ack);
    DeleteCriticalSection(&c->lock);free(c->path);free(c);
}
void* library_audio_loop_create(const wchar_t* path,int device,double latency,unsigned long flags,
    unsigned long blocksize,unsigned long retry_ms,int64_t threshold,const LiveWriteState* initial){
    OutputLoop* c;if(!path||!initial||device<0||!isfinite(latency)||latency<0.)return 0;
    c=calloc(1,sizeof(*c));if(!c)return 0;InitializeCriticalSection(&c->lock);
    c->path=_wcsdup(path);c->device=device;c->latency=latency;c->flags=flags;c->blocksize=blocksize;
    c->retry_ms=retry_ms;c->threshold=threshold;c->state=*initial;
    c->stop=CreateEventW(0,TRUE,FALSE,0);c->work=CreateEventW(0,FALSE,FALSE,0);
    c->change=CreateEventW(0,FALSE,FALSE,0);c->ready=CreateEventW(0,FALSE,FALSE,0);c->ack=CreateEventW(0,FALSE,FALSE,0);
    if(!c->path||!c->stop||!c->work||!c->change||!c->ready||!c->ack){library_audio_loop_destroy(c);return 0;}
    c->thread=(HANDLE)_beginthreadex(0,0,run_output,c,0,0);if(!c->thread){library_audio_loop_destroy(c);return 0;}return c;
}
int library_audio_loop_configure(void* handle,int device,double latency,unsigned long flags,unsigned long blocksize){
    OutputLoop* c=handle;if(!c||device<0||!isfinite(latency)||latency<0.)return -1;
    EnterCriticalSection(&c->lock);
    if(c->device!=device||c->latency!=latency||c->flags!=flags||c->blocksize!=blocksize)c->reopen=1;
    c->device=device;c->latency=latency;c->flags=flags;c->blocksize=blocksize;
    LeaveCriticalSection(&c->lock);return 0;
}
int library_audio_loop_submit(void* handle,const uint8_t* pcm,uint64_t bytes){
    OutputLoop* c=handle;if(!c||(!pcm&&bytes)||bytes%2||bytes/2>0xffffffff||stopped(c))return -1;
    EnterCriticalSection(&c->lock);if(c->busy||c->pending){LeaveCriticalSection(&c->lock);return -1;}
    c->busy=1;c->pcm=pcm;c->bytes=bytes;LeaveCriticalSection(&c->lock);SetEvent(c->work);return 0;
}
int library_audio_loop_next(void* handle,OutputEvent* event){
    OutputLoop* c=handle;HANDLE waits[2];DWORD rc;if(!c||!event)return -1;
    waits[0]=c->ready;waits[1]=c->thread;rc=WaitForMultipleObjects(2,waits,FALSE,INFINITE);
    if(rc==WAIT_OBJECT_0){EnterCriticalSection(&c->lock);*event=c->event;LeaveCriticalSection(&c->lock);return 1;}
    return rc==WAIT_OBJECT_0+1?0:-1;
}
