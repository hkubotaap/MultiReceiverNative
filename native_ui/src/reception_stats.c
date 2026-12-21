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
#include "reception_stats.h"
#include <math.h>

enum {RQ_RECEIVED,RQ_LOST,RQ_LOSS_UNKNOWN,RQ_VOICE,RQ_FEC_BAD,RQ_UNKNOWN,RQ_FEC_UNKNOWN};
uint32_t listening_dsp_reception_size(void){return sizeof(ReceptionState);}
static void push(ReceptionState* s,uint8_t value){
    if(s->count<100){s->window[(s->head+s->count)%100]=value;++s->count;}
    else{s->window[s->head]=value;s->head=(s->head+1)%100;}
}
static double percent(const ReceptionState* s,unsigned size,unsigned minimum){
    unsigned i,good=0;
    if(size>s->count)size=s->count;if(size<minimum)return NAN;
    for(i=s->count-size;i<s->count;++i){uint8_t value=s->window[(s->head+i)%100];if(value==2)return NAN;good+=value;}
    return 100.*good/size;
}
static int add(uint64_t* count,uint64_t n){if(n>UINT64_MAX-*count)return -1;*count+=n;return 0;}
int listening_dsp_reception(ReceptionState* state,int known,uint64_t missed,int32_t mode,int parity,
    const uint8_t* bad,uint32_t blocks,double* rates){
    ReceptionState s;uint32_t i;
    if(!state||!rates||(blocks&&!bad)||state->head>=100||state->count>100)return -1;
    s=*state;
    if(add(s.counts+RQ_LOSS_UNKNOWN,!known))return -1;
    if(s.counts[RQ_RECEIVED]&&known&&missed){
        uint64_t gap;
        if(missed>UINT64_MAX/80||add(s.counts+RQ_LOST,missed))return -1;
        gap=missed*80;if(gap>s.max_gap_ms)s.max_gap_ms=gap;
        for(i=0;i<(missed>=25?100:(unsigned)missed*4);++i)push(&s,0);
    }
    if(add(s.counts+RQ_RECEIVED,1))return -1;
    for(i=0;i<blocks;++i){
        if(bad[i]>2)return -1;
        if(!parity||mode<0||mode>4){if(add(s.counts+RQ_UNKNOWN,1))return -1;push(&s,0);}
        else if(mode==3||(i<2?mode==2:mode==1)){
            if(bad[i]==2){if(add(s.counts+RQ_FEC_UNKNOWN,1))return -1;push(&s,2);}
            else{
                if(add(s.counts+RQ_VOICE,1)||add(s.counts+RQ_FEC_BAD,bad[i]))return -1;
                push(&s,known?(uint8_t)!bad[i]:2);
            }
        }
    }
    rates[0]=percent(&s,s.count,1);rates[1]=percent(&s,25,10);*state=s;return 0;
}
