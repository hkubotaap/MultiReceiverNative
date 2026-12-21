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
#include <stdio.h>
#include <string.h>
#include "listening_dsp.h"
#define CHECK(x) do{if(!(x)){fprintf(stderr,"line %d: %s\n",__LINE__,#x);return 1;}}while(0)
#pragma pack(push,1)
typedef struct {double now,last;int64_t old_user,user;uint32_t flags,old_codec,codec,old_mode,mode,active,limit;char old_csm[16],csm[16];} Input;
#pragma pack(pop)
int main(void){
    uint64_t state[10]={0};Input i={0};
    CHECK(sizeof(i)==listening_dsp_record_control_input_size());
    CHECK(sizeof(state)==listening_dsp_record_control_state_size());
    i.codec=1;i.mode=1;CHECK(listening_dsp_record_control(state,&i)==12);
    i.flags=1|4|8;i.old_user=10;i.user=20;i.old_codec=1;i.old_mode=1;i.mode=2;i.active=1;i.limit=1;
    CHECK(listening_dsp_record_control(state,&i)==0);
    CHECK(listening_dsp_record_control(state,&i)==14);
    memset(state,0,sizeof(state));i.flags=0;i.mode=1;i.now=1;
    CHECK(listening_dsp_record_control(state,&i)==17);
    i.now=3;i.limit=0;CHECK(listening_dsp_record_control(state,&i)==1);
    i.now=5.001;CHECK(listening_dsp_record_control(state,&i)==12);
    CHECK(listening_dsp_record_control(0,&i)==0x80000000u);return 0;
}
