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
typedef struct WaitRecord {struct WaitRecord* next;uint64_t token;double at;} WaitRecord;
typedef struct WaitGroup {struct WaitGroup* next;uint64_t token;WaitRecord *first,*last;} WaitGroup;
typedef struct {
    WaitGroup *first,*last;uint64_t records,groups;
    uint64_t* removed;size_t capacity;double earliest;
} RepairWait;
void* listening_dsp_repair_wait_create(void){
    RepairWait* c=calloc(1,sizeof(*c));if(c)c->earliest=HUGE_VAL;return c;
}
void listening_dsp_repair_wait_destroy(void* handle){
    RepairWait* c=handle;WaitGroup* g;if(!c)return;
    g=c->first;while(g){WaitGroup* next=g->next;WaitRecord* r=g->first;
        while(r){WaitRecord* after=r->next;free(r);r=after;}free(g);g=next;}
    free(c->removed);free(c);
}
int listening_dsp_repair_wait_add(void* handle,uint64_t group,uint64_t token,double at){
    RepairWait* c=handle;WaitGroup* g;WaitGroup* fresh=0;WaitRecord* r;
    if(!c||c->records>=SIZE_MAX/sizeof(uint64_t))return -1;
    if(c->records>=c->capacity){
        size_t need=c->capacity?c->capacity*2:16;uint64_t* resized;
        if(need<c->capacity||need>SIZE_MAX/sizeof(uint64_t))need=(size_t)c->records+1;
        resized=realloc(c->removed,need*sizeof(uint64_t));if(!resized)return -2;
        c->removed=resized;c->capacity=need;
    }
    for(g=c->first;g&&g->token!=group;g=g->next){}
    if(!g){fresh=calloc(1,sizeof(*fresh));if(!fresh)return -2;fresh->token=group;g=fresh;}
    r=malloc(sizeof(*r));if(!r){free(fresh);return -2;}r->next=0;r->token=token;r->at=at;
    if(fresh){if(c->last)c->last->next=g;else c->first=g;c->last=g;++c->groups;}
    if(g->last)g->last->next=r;else g->first=r;g->last=r;++c->records;
    if(isnan(at))c->earliest=NAN;else if(at<c->earliest)c->earliest=at;
    return 0;
}
int listening_dsp_repair_wait_drop(void* handle,uint64_t group){
    RepairWait* c=handle;WaitGroup *g,*previous=0;if(!c)return -1;
    for(g=c->first;g&&g->token!=group;g=g->next)previous=g;
    if(g){WaitRecord* r=g->first;
        if(previous)previous->next=g->next;else c->first=g->next;
        if(c->last==g)c->last=previous;
        while(r){WaitRecord* next=r->next;free(r);r=next;--c->records;}
        free(g);--c->groups;c->earliest=NAN;
    }
    return 0;
}
int listening_dsp_repair_wait_expire(void* handle,double cutoff,uint32_t limit,
    const uint64_t** removed,uint64_t* count){
    RepairWait* c=handle;WaitGroup *g,*previous=0;uint64_t used=0;
    if(!c||!removed||!count)return -1;
    *removed=c->removed;*count=0;
    if(!c->records)return 0;
    if(cutoff<=c->earliest&&c->groups<=limit)return 0;
    g=c->first;c->earliest=HUGE_VAL;
    while(g){
        WaitRecord *r=g->first,*before=0;
        while(r){WaitRecord* next=r->next;
            if(!(r->at>=cutoff)){
                if(before)before->next=next;else g->first=next;
                if(g->last==r)g->last=before;
                c->removed[used++]=r->token;free(r);--c->records;
            }else{if(r->at<c->earliest)c->earliest=r->at;before=r;}
            r=next;
        }
        if(!g->first){WaitGroup* next=g->next;
            if(previous)previous->next=next;else c->first=next;
            if(c->last==g)c->last=previous;
            free(g);--c->groups;g=next;
        }else{previous=g;g=g->next;}
    }
    while(c->groups>limit){
        WaitRecord* r;g=c->first;c->first=g->next;if(c->last==g)c->last=0;
        r=g->first;while(r){WaitRecord* next=r->next;c->removed[used++]=r->token;free(r);r=next;--c->records;}
        free(g);--c->groups;
    }
    *count=used;return 0;
}
