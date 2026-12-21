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
int main(void){
    int32_t keep=99;uint32_t completed=99;
    CHECK(!listening_dsp_record_keep(8000,8000,5,4,80,0,&keep)&&keep==1);
    CHECK(!listening_dsp_record_keep(8000,8000,5,3,80,0,&keep)&&keep==0);
    CHECK(!listening_dsp_record_keep(7999,8000,5,5,80,0,&keep)&&keep==0);
    CHECK(!listening_dsp_record_keep(8000,8000,5,5,80,1,&keep)&&keep==0);
    CHECK(!listening_dsp_record_keep(0,0,0,0,100,0,&keep)&&keep==1);
    keep=99;CHECK(listening_dsp_record_keep(0,0,UINT64_MAX,UINT64_MAX,100,0,&keep)==-1&&keep==99);
    CHECK(listening_dsp_record_finalize(0,0,0,0,0,0,0,&completed)==ERROR_INVALID_PARAMETER&&completed==99);
    CHECK(!listening_dsp_record_finalize(0,0,0,0,0,1,0,&completed)&&completed==0);
    return 0;
}
