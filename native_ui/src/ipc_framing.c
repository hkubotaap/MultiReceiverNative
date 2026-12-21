/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#define IPC_FRAMING_EXPORTS
#include "ipc_framing.h"
#include <stdlib.h>
#include <string.h>
typedef struct {
    uint8_t* bytes;size_t used,consumed,capacity;
    uint64_t* positions;size_t entries;uint32_t limit;int error;
} Framing;
uint32_t ipc_framing_abi(void){return 1;}
void* ipc_framing_create(uint32_t limit){Framing* c=calloc(1,sizeof(*c));if(c)c->limit=limit;return c;}
void ipc_framing_destroy(void* handle){Framing* c=handle;if(c){free(c->bytes);free(c->positions);free(c);}}
uint64_t ipc_framing_storage(void* handle){
    Framing* c=handle;return c?(uint64_t)sizeof(*c)+c->capacity+c->entries*2*sizeof(uint64_t):0;
}
void ipc_framing_commit(void* handle){
    Framing* c=handle;if(!c)return;
    if(c->consumed){c->used-=c->consumed;memmove(c->bytes,c->bytes+c->consumed,c->used);c->consumed=0;}
    if(c->capacity>1048576&&c->used<=65536){
        if(!c->used){free(c->bytes);c->bytes=0;c->capacity=0;}
        else{size_t capacity=c->used>4096?c->used:4096;uint8_t* next=realloc(c->bytes,capacity);
            if(next){c->bytes=next;c->capacity=capacity;}}
    }
    if(c->entries>4096){uint64_t* next=realloc(c->positions,256*2*sizeof(uint64_t));
        if(next){c->positions=next;c->entries=256;}}
}
int ipc_framing_feed(void* handle,const uint8_t* chunk,uint64_t length,const uint8_t** wire,
    const uint64_t** positions,uint64_t* count,uint64_t* complete){
    Framing* c=handle;size_t offset=0,n=0,need;
    if(!c||(!chunk&&length)||!wire||!positions||!count||!complete)return 3;
    *count=0;*complete=0;*wire=0;*positions=0;if(c->error)return c->error;
    if(c->consumed){c->used-=c->consumed;memmove(c->bytes,c->bytes+c->consumed,c->used);c->consumed=0;}
    if(length>SIZE_MAX-c->used){c->error=2;return 2;}need=c->used+(size_t)length;
    if(need>c->capacity){
        size_t capacity=c->capacity?c->capacity:4096;uint8_t* resized;
        while(capacity<need){if(capacity>SIZE_MAX/2){capacity=need;break;}capacity*=2;}
        if(need>4096&&need<=SIZE_MAX-need/4&&capacity>need+need/4){
            size_t extra=need/8+32;capacity=need<=SIZE_MAX-extra?need+extra:need;
        }
        if((uint64_t)need<=(uint64_t)c->limit+65540&&capacity>(uint64_t)c->limit+65540)
            capacity=(size_t)((uint64_t)c->limit+65540);
        resized=realloc(c->bytes,capacity);if(!resized){c->error=2;return 2;}
        c->bytes=resized;c->capacity=capacity;
    }
    if(length)memcpy(c->bytes+c->used,chunk,(size_t)length);c->used=need;
    while(c->used-offset>=4){
        const uint8_t* p=c->bytes+offset;uint32_t bytes=(uint32_t)p[0]<<24|(uint32_t)p[1]<<16|(uint32_t)p[2]<<8|p[3];
        if(bytes>c->limit){c->error=1;break;}
        if((uint64_t)c->used-offset<(uint64_t)bytes+4)break;
        if(n>=c->entries){
            size_t entries=c->entries?c->entries*2:16;uint64_t* resized;
            if(entries<c->entries||entries>SIZE_MAX/(2*sizeof(uint64_t))){c->error=2;break;}
            resized=realloc(c->positions,entries*2*sizeof(uint64_t));if(!resized){c->error=2;break;}
            c->positions=resized;c->entries=entries;
        }
        c->positions[n*2]=offset+4;c->positions[n*2+1]=bytes;++n;offset+=(size_t)bytes+4;
    }
    c->consumed=offset;*wire=c->bytes;*positions=c->positions;*count=n;*complete=offset;return c->error;
}
