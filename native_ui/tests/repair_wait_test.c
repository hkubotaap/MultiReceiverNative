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
int main(void){
    void* c=listening_dsp_repair_wait_create();const uint64_t* removed;uint64_t count;
    CHECK(c);CHECK(!listening_dsp_repair_wait_add(c,1,11,10));
    CHECK(!listening_dsp_repair_wait_add(c,1,12,130));
    CHECK(!listening_dsp_repair_wait_add(c,2,21,140));
    CHECK(!listening_dsp_repair_wait_expire(c,10,256,&removed,&count)&&count==0);
    CHECK(!listening_dsp_repair_wait_expire(c,10.001,256,&removed,&count)&&count==1&&removed[0]==11);
    CHECK(!listening_dsp_repair_wait_drop(c,1));
    CHECK(!listening_dsp_repair_wait_add(c,1,13,1));
    CHECK(!listening_dsp_repair_wait_expire(c,-HUGE_VAL,1,&removed,&count)&&count==1&&removed[0]==21);
    CHECK(!listening_dsp_repair_wait_add(c,3,31,NAN));
    CHECK(!listening_dsp_repair_wait_drop(c,1));
    CHECK(!listening_dsp_repair_wait_expire(c,-HUGE_VAL,256,&removed,&count)&&count==1&&removed[0]==31);
    CHECK(!listening_dsp_repair_wait_add(c,4,41,HUGE_VAL));
    CHECK(!listening_dsp_repair_wait_expire(c,HUGE_VAL,256,&removed,&count)&&count==0);
    CHECK(!listening_dsp_repair_wait_expire(c,NAN,256,&removed,&count)&&count==1&&removed[0]==41);
    listening_dsp_repair_wait_destroy(c);return 0;
}
