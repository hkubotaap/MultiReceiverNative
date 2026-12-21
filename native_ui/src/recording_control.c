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
#include <string.h>
#include "listening_dsp.h"
typedef struct {int64_t value;uint32_t count,present;} Pending;
typedef struct {
    Pending pending[3];double rejected_at;char rejected_csm[16];
    int32_t rejected_mode;uint32_t rejected;
} Control;
#pragma pack(push,1)
typedef struct {
    double now,last;int64_t current_user,user;
    uint32_t flags,current_codec,codec,current_mode,mode,active,limit;
    char current_csm[16],csm[16];
} Input;
#pragma pack(pop)
static int observe(Pending* p,int known,int64_t current,int observed,int64_t value){
    if(!observed)return 0;
    if(!known||current==value){p->present=0;return 0;}
    if(p->present&&p->value==value){p->present=0;return 1;}
    p->value=value;p->count=1;p->present=1;return 0;
}
uint32_t listening_dsp_record_control_state_size(void){return sizeof(Control);}
uint32_t listening_dsp_record_control_input_size(void){return sizeof(Input);}
uint32_t listening_dsp_record_control(void* state,const void* input){
    Control* c=state;Input i;int previous,codec=0,user=0,mode=0,close=0;uint32_t action=0,active;
    if(!state||!input)return 0x80000000u;
    memcpy(&i,input,sizeof(i));previous=!!(i.flags&1);
    if(previous){
        codec=observe(&c->pending[0],i.current_codec!=0,i.current_codec,i.codec!=0,i.codec);
        user=observe(&c->pending[1],!!(i.flags&4),i.current_user,!!(i.flags&8),i.user);
    }
    if(c->rejected&&i.now-c->rejected_at<=2
        &&(!i.csm[0]||!c->rejected_csm[0]||!memcmp(i.csm,c->rejected_csm,16))
        &&(!i.mode||!c->rejected_mode||i.mode==(uint32_t)c->rejected_mode)){
        c->rejected_at=i.now;memcpy(c->rejected_csm,i.csm,16);c->rejected_mode=(int32_t)i.mode;
        return 1; /* rejected call stays rejected until its own boundary */
    }
    c->rejected=0;
    if(previous){
        mode=observe(&c->pending[2],i.current_mode!=0,i.current_mode,i.mode!=0,i.mode);
        close=(i.now-i.last>2)||(i.csm[0]&&i.current_csm[0]&&memcmp(i.csm,i.current_csm,16))
            ||codec||user||mode||!!(i.flags&(16|32|64));
        if(close){memset(c->pending,0,sizeof(c->pending));action|=2;}
    }
    active=i.active;
    if(close&&active)--active;
    if(!previous||close){
        if(i.limit&&active>=i.limit){
            c->rejected=1;c->rejected_at=i.now;
            memcpy(c->rejected_csm,i.csm,16);c->rejected_mode=(int32_t)i.mode;
            return action|1|16;
        }
        action|=4;
    }
    if(!c->pending[1].present&&!c->pending[2].present)action|=8;
    return action;
}
