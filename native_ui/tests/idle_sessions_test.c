/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include <stdint.h>
#include <math.h>
#include <stdio.h>
#include "listening_dsp.h"
#define CHECK(x) do{if(!(x)){fprintf(stderr,"line %d: %s\n",__LINE__,#x);return 1;}}while(0)
typedef struct {double at;uint32_t valid,reserved;} Stamp;
int main(void){
    double earliest;Stamp a={100,1,0},b={101,1,0};void* c=listening_dsp_idle_create(&earliest);
    const uint64_t* tokens;uint64_t count;
    CHECK(c&&isinf(earliest));CHECK(!listening_dsp_idle_add(c,10,&a));
    CHECK(!listening_dsp_idle_add(c,20,&b)&&earliest==100);
    CHECK(!listening_dsp_idle_expired(c,102,&tokens,&count)&&!count);
    CHECK(!listening_dsp_idle_expired(c,103,&tokens,&count)&&count==1&&tokens[0]==10);
    a.at=110;CHECK(!listening_dsp_idle_expired(c,104,&tokens,&count)&&count==1&&tokens[0]==20&&earliest==101);
    a.at=90;CHECK(!listening_dsp_idle_expired(c,104,&tokens,&count)&&count==2&&tokens[0]==10&&tokens[1]==20);
    CHECK(!listening_dsp_idle_drop(c,10));
    b.valid=0;CHECK(listening_dsp_idle_expired(c,104,&tokens,&count)==1);
    b.valid=1;b.at=NAN;CHECK(!listening_dsp_idle_expired(c,104,&tokens,&count)&&!count);
    CHECK(!listening_dsp_idle_drop(c,20));
    listening_dsp_idle_destroy(c);return 0;
}
