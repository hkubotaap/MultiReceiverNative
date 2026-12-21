/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "listening_dsp.h"
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define CHECK(x) do{if(!(x)){fprintf(stderr,"line %d: %s\n",__LINE__,#x);return 1;}}while(0)
int main(void){
    void* q=listening_dsp_queue_create();uint8_t input[8]={1,2,3,4,5,6,7,8};
    const uint8_t* view;uint64_t length,token,dropped,chunks;int64_t remaining;unsigned i;
    CHECK(q);
    CHECK(listening_dsp_queue_drop(q)==-1);
    for(i=0;i<10000;++i){
        CHECK(!listening_dsp_queue_append(q,input,8,i));
        CHECK(!listening_dsp_queue_view(q,0,&view,&length,&token));
        CHECK(length==8&&token==i&&!memcmp(view,input,8));
        CHECK(!listening_dsp_queue_drop(q));
    }
    CHECK(!listening_dsp_queue_count(q)&&!listening_dsp_queue_bytes(q));
    CHECK(listening_dsp_queue_append(q,input,UINT64_MAX,0)==-1);
    for(i=0;i<3;++i)CHECK(!listening_dsp_queue_append(q,input,8,i));
    CHECK(!listening_dsp_queue_trim(q,24,10,&remaining,&dropped,&chunks));
    CHECK(remaining==8&&dropped==16&&chunks==2&&listening_dsp_queue_count(q)==1);
    CHECK(!listening_dsp_queue_view(q,0,&view,&length,&token)&&token==2);
    remaining=99;dropped=98;chunks=97;
    CHECK(listening_dsp_queue_trim(q,INT64_MIN+4,INT64_MIN,&remaining,&dropped,&chunks)==-1);
    CHECK(remaining==99&&dropped==98&&chunks==97&&listening_dsp_queue_count(q)==1);
    listening_dsp_queue_clear(q);
    CHECK(!listening_dsp_queue_count(q)&&!listening_dsp_queue_bytes(q));
    CHECK(!listening_dsp_queue_append(q,input,8,12));
    {void* lease=listening_dsp_queue_take(q,&view,&length,&token);
        CHECK(lease&&length==8&&token==12&&!listening_dsp_queue_count(q));
        listening_dsp_queue_clear(q);listening_dsp_queue_destroy(q);
        CHECK(!memcmp(view,input,8));listening_dsp_queue_release(lease);}
    listening_dsp_queue_release(0);listening_dsp_queue_destroy(0);return 0;
}
