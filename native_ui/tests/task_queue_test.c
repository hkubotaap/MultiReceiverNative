/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include "listening_dsp.h"
#define CHECK(x) do{if(!(x)){fprintf(stderr,"line %d: %s\n",__LINE__,#x);return 1;}}while(0)
typedef struct {void* queue;uint64_t token;int result;} Job;
static DWORD WINAPI consumer(void* context){Job* job=context;job->result=listening_dsp_task_transfer(job->queue,&job->token,0,2000);return 0;}
int main(void){
    void* queue=listening_dsp_task_create(2);uint64_t token=11;HANDLE thread;Job job;
    CHECK(queue);CHECK(!listening_dsp_task_create(0));
    CHECK(!listening_dsp_task_transfer(queue,&token,1,0));token=22;
    CHECK(!listening_dsp_task_transfer(queue,&token,1,0));CHECK(listening_dsp_task_count(queue)==2);
    CHECK(listening_dsp_task_transfer(queue,&token,1,0)==WAIT_TIMEOUT);
    CHECK(!listening_dsp_task_transfer(queue,&token,0,0)&&token==11);
    CHECK(!listening_dsp_task_transfer(queue,&token,0,0)&&token==22);
    CHECK(listening_dsp_task_transfer(queue,&token,0,5)==WAIT_TIMEOUT);
    job.queue=queue;job.result=-1;job.token=0;
    thread=CreateThread(0,0,consumer,&job,0,0);CHECK(thread);
    token=UINT64_MAX;CHECK(!listening_dsp_task_transfer(queue,&token,1,0));
    CHECK(WaitForSingleObject(thread,3000)==WAIT_OBJECT_0);CloseHandle(thread);
    CHECK(!job.result&&job.token==UINT64_MAX);CHECK(!listening_dsp_task_count(queue));
    listening_dsp_task_destroy(queue);return 0;
}
