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
#include "listening_dsp.h"
typedef struct {
    CRITICAL_SECTION lock;
    CONDITION_VARIABLE readable,writable;
    uint64_t* tokens;
    uint32_t capacity,head,count;
} TaskQueue;
void* listening_dsp_task_create(uint32_t capacity){
    TaskQueue* q;
    if(!capacity||capacity>SIZE_MAX/sizeof(uint64_t))return 0;
    q=calloc(1,sizeof(*q));if(!q)return 0;
    q->tokens=malloc((size_t)capacity*sizeof(uint64_t));if(!q->tokens){free(q);return 0;}
    InitializeCriticalSection(&q->lock);
    InitializeConditionVariable(&q->readable);InitializeConditionVariable(&q->writable);
    q->capacity=capacity;return q;
}
/* Caller guarantees no active calls/waiters when destroying. */
void listening_dsp_task_destroy(void* handle){
    TaskQueue* q=handle;if(!q)return;
    DeleteCriticalSection(&q->lock);free(q->tokens);free(q);
}
static DWORD remaining(ULONGLONG started,uint32_t timeout){
    ULONGLONG elapsed;
    if(timeout==INFINITE)return INFINITE;
    elapsed=GetTickCount64()-started;
    return elapsed>=timeout?0:timeout-(DWORD)elapsed;
}
int listening_dsp_task_transfer(void* handle,uint64_t* token,int put,uint32_t timeout){
    TaskQueue* q=handle;ULONGLONG started=GetTickCount64();int result=0;
    if(!q||!token)return ERROR_INVALID_PARAMETER;
    EnterCriticalSection(&q->lock);
    while(put?q->count==q->capacity:q->count==0){
        DWORD wait=remaining(started,timeout);
        if(!wait){result=WAIT_TIMEOUT;break;}
        if(!SleepConditionVariableCS(put?&q->writable:&q->readable,&q->lock,wait)){
            DWORD error=GetLastError();
            if(error!=ERROR_TIMEOUT){result=(int)error;break;}
            /* Recheck the predicate, including a transfer racing the timeout. */
        }
    }
    if(!result){
        if(put){
            uint32_t tail=(uint32_t)(((uint64_t)q->head+q->count)%q->capacity);
            q->tokens[tail]=*token;++q->count;WakeConditionVariable(&q->readable);
        }else{
            *token=q->tokens[q->head];q->head=(q->head+1)%q->capacity;--q->count;
            WakeConditionVariable(&q->writable);
        }
    }
    LeaveCriticalSection(&q->lock);return result;
}
uint32_t listening_dsp_task_count(void* handle){
    TaskQueue* q=handle;uint32_t count;
    if(!q)return 0;
    EnterCriticalSection(&q->lock);count=q->count;LeaveCriticalSection(&q->lock);return count;
}
