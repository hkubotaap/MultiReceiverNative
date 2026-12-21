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
#include "listening_dsp.h"
#include <stdlib.h>
#include <stddef.h>
#include <string.h>

typedef struct PcmNode {struct PcmNode* next;uint64_t length,token;uint8_t data[1];} PcmNode;
typedef struct {PcmNode* head;PcmNode* tail;uint64_t count,bytes;} PcmQueue;
void* listening_dsp_queue_create(void){return calloc(1,sizeof(PcmQueue));}
void listening_dsp_queue_clear(void* handle){
    PcmQueue* q=handle;PcmNode* node;if(!q)return;
    node=q->head;while(node){PcmNode* next=node->next;free(node);node=next;}
    q->head=q->tail=0;q->count=q->bytes=0;
}
void listening_dsp_queue_destroy(void* handle){listening_dsp_queue_clear(handle);free(handle);}
uint64_t listening_dsp_queue_count(const void* handle){return handle?((const PcmQueue*)handle)->count:0;}
uint64_t listening_dsp_queue_bytes(const void* handle){return handle?((const PcmQueue*)handle)->bytes:0;}
int listening_dsp_queue_append(void* handle,const uint8_t* data,uint64_t length,uint64_t token){
    PcmQueue* q=handle;PcmNode* node;
    if(!q||(!data&&length)||length>SIZE_MAX-sizeof(PcmNode)||length>UINT64_MAX-q->bytes||q->count==UINT64_MAX)return -1;
    node=malloc(sizeof(PcmNode)+(size_t)length);if(!node)return -2;
    node->next=0;node->length=length;node->token=token;if(length)memcpy(node->data,data,(size_t)length);
    if(q->tail)q->tail->next=node;else q->head=node;q->tail=node;++q->count;q->bytes+=length;return 0;
}
int listening_dsp_queue_view(const void* handle,uint64_t index,const uint8_t** data,uint64_t* length,uint64_t* token){
    const PcmQueue* q=handle;PcmNode* node;
    if(!q||!data||!length||!token||index>=q->count)return -1;
    node=q->head;while(index--)node=node->next;*data=node->data;*length=node->length;*token=node->token;return 0;
}
int listening_dsp_queue_drop(void* handle){
    PcmQueue* q=handle;PcmNode* node;if(!q||!q->head)return -1;
    node=q->head;q->head=node->next;if(!q->head)q->tail=0;--q->count;q->bytes-=node->length;free(node);return 0;
}
void* listening_dsp_queue_take(void* handle,const uint8_t** data,uint64_t* length,uint64_t* token){
    PcmQueue* q=handle;PcmNode* node;
    if(!q||!q->head||!data||!length||!token)return 0;
    node=q->head;q->head=node->next;if(!q->head)q->tail=0;
    --q->count;q->bytes-=node->length;node->next=0;
    *data=node->data;*length=node->length;*token=node->token;return node;
}
void listening_dsp_queue_release(void* lease){free(lease);}
int listening_dsp_queue_trim(void* handle,int64_t queued,int64_t maximum,int64_t* remaining,uint64_t* bytes,uint64_t* chunks){
    PcmQueue* q=handle;PcmNode* node;uint64_t n=0,dropped=0,i;int64_t value=queued;
    if(!q||!remaining||!bytes||!chunks)return -1;
    node=q->head;
    while(node&&value>maximum){
        if(node->length>INT64_MAX||value<INT64_MIN+(int64_t)node->length)return -1;
        value-=(int64_t)node->length;dropped+=node->length;++n;node=node->next;
    }
    for(i=0;i<n;++i)listening_dsp_queue_drop(q);
    *remaining=value;*bytes=dropped;*chunks=n;return 0;
}
