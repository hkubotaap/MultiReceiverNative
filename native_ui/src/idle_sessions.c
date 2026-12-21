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
#include <stdint.h>
#include <stdlib.h>
#include <math.h>
#include "listening_dsp.h"
typedef struct {double at;uint32_t valid,reserved;} IdleStamp;
typedef struct IdleEntry {struct IdleEntry* next;uint64_t token;const IdleStamp* stamp;} IdleEntry;
typedef struct {IdleEntry *first,*last;double* earliest;uint64_t *expired;size_t count,capacity;} IdleSessions;
void* listening_dsp_idle_create(double* earliest){
    IdleSessions* c;if(!earliest)return 0;
    c=calloc(1,sizeof(*c));if(c){c->earliest=earliest;*earliest=HUGE_VAL;}return c;
}
void listening_dsp_idle_destroy(void* handle){
    IdleSessions* c=handle;IdleEntry* e;if(!c)return;
    e=c->first;while(e){IdleEntry* next=e->next;free(e);e=next;}
    free(c->expired);free(c);
}
int listening_dsp_idle_add(void* handle,uint64_t token,const void* stamp){
    IdleSessions* c=handle;IdleEntry* e;const IdleStamp* s=stamp;
    if(!c||!s||c->count>=SIZE_MAX/sizeof(uint64_t))return -1;
    if(c->count>=c->capacity){
        size_t capacity=c->capacity?c->capacity*2:16;uint64_t* resized;
        if(capacity<c->capacity||capacity>SIZE_MAX/sizeof(uint64_t))capacity=c->count+1;
        resized=realloc(c->expired,capacity*sizeof(uint64_t));if(!resized)return -2;
        c->expired=resized;c->capacity=capacity;
    }
    e=malloc(sizeof(*e));if(!e)return -2;
    e->next=0;e->token=token;e->stamp=s;
    if(c->last)c->last->next=e;else c->first=e;c->last=e;++c->count;
    if(s->valid&&s->at<*c->earliest)*c->earliest=s->at;
    return 0;
}
int listening_dsp_idle_drop(void* handle,uint64_t token){
    IdleSessions* c=handle;IdleEntry *e,*previous=0;if(!c)return -1;
    for(e=c->first;e&&e->token!=token;e=e->next)previous=e;
    if(!e)return -1;
    if(previous)previous->next=e->next;else c->first=e->next;
    if(c->last==e)c->last=previous;
    free(e);--c->count;return 0;
}
int listening_dsp_idle_expired(void* handle,double now,const uint64_t** tokens,uint64_t* count){
    IdleSessions* c=handle;IdleEntry* e;size_t used=0;double earliest=HUGE_VAL;
    if(!c||!tokens||!count)return -1;
    /* Validate before exposing a result. Unsupported stamps need Python's
       original arithmetic and exception ordering, with no native mutation. */
    for(e=c->first;e;e=e->next)if(!e->stamp->valid)return 1;
    for(e=c->first;e;e=e->next){
        double at=e->stamp->at;
        if(now-at>2)c->expired[used++]=e->token;
        if(at<earliest)earliest=at;
    }
    *c->earliest=earliest;*tokens=c->expired;*count=used;return 0;
}
