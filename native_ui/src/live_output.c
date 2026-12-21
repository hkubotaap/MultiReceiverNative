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
#include <math.h>
#include <string.h>
#include <stddef.h>
#include <emmintrin.h>

int listening_dsp_mix(const int16_t* const* inputs,const uint64_t* lengths,const float* weights,
    uint32_t channels,float gain,float* scratch,int16_t* output,uint64_t capacity){
    uint32_t c,audible=0;uint64_t k,length=0;float divisor;
    __m128 div,g,lo=_mm_set1_ps(-32768.f),hi=_mm_set1_ps(32767.f);
    if(!inputs||!lengths||!weights||!scratch||!output||!isfinite(gain))return -1;
    for(c=0;c<channels;++c){
        if(!isfinite(weights[c])||(!inputs[c]&&lengths[c]))return -1;
        if(lengths[c]>length)length=lengths[c];if(weights[c]>0.f)++audible;
    }
    if(length>capacity||length>SIZE_MAX/sizeof(float))return -1;
    memset(scratch,0,(size_t)length*sizeof(float));
    for(c=0;c<channels;++c){
        __m128 weight=_mm_set1_ps(weights[c]);
        for(k=0;k+4<=lengths[c];k+=4){
            __m128i words=_mm_loadl_epi64((const __m128i*)(inputs[c]+k));
            __m128 x=_mm_cvtepi32_ps(_mm_unpacklo_epi16(words,_mm_srai_epi16(words,15)));
            _mm_storeu_ps(scratch+k,_mm_add_ps(_mm_loadu_ps(scratch+k),_mm_mul_ps(x,weight)));
        }
        for(;k<lengths[c];++k){volatile float product=(float)inputs[c][k]*weights[c];scratch[k]+=product;}
    }
    divisor=(float)sqrt((double)audible);div=_mm_set1_ps(divisor);g=_mm_set1_ps(gain);
    for(k=0;k+4<=length;k+=4){
        __m128 x=_mm_loadu_ps(scratch+k);__m128i integer;
        if(audible>1)x=_mm_div_ps(x,div);
        x=_mm_mul_ps(x,g);x=_mm_min_ps(hi,_mm_max_ps(lo,x));
        integer=_mm_cvttps_epi32(x);
        _mm_storel_epi64((__m128i*)(output+k),_mm_packs_epi32(integer,integer));
    }
    for(;k<length;++k){
        volatile float mixed=scratch[k];
        if(audible>1)mixed=mixed/divisor;mixed=mixed*gain;
        if(mixed>32767.f)mixed=32767.f;if(mixed< -32768.f)mixed= -32768.f;
        output[k]=(int16_t)mixed;
    }
    return 0;
}

static int member(int64_t id,const int64_t* ids,uint32_t count){
    uint32_t i;for(i=0;i<count;++i)if(ids[i]==id)return 1;return 0;
}
int listening_dsp_output_limit(ListeningOutputSlot* slots,uint32_t* count,uint32_t capacity,
    const int64_t* candidates,uint32_t n,const int64_t* priority,uint32_t priorities,
    int64_t limit,double now,double call_end){
    uint32_t i,j,size=0,used=0;
    if(!slots||!count||(!candidates&&n)||(!priority&&priorities)||*count>capacity||n>capacity-*count)return -1;
    for(i=0;i<*count;++i)if(slots[i].kind!=1&&slots[i].kind!=2)return -1;
    for(i=0;i<*count;++i){
        if(now-slots[i].last>call_end)continue;
        slots[size]=slots[i];
        if(member(slots[size].id,candidates,n))slots[size].last=now;
        if(slots[size].kind==1&&!member(slots[size].id,priority,priorities))++used;
        ++size;
    }
    for(i=0;i<n;++i){
        if(member(candidates[i],priority,priorities))continue;
        for(j=0;j<size;++j)if(slots[j].id==candidates[i])break;
        if(j<size)continue;
        slots[size].id=candidates[i];slots[size].last=now;slots[size].reserved=0;
        if(!limit||(int64_t)used<limit){slots[size].kind=1;++used;}
        else slots[size].kind=2;
        ++size;
    }
    *count=size;return 0;
}

/* channel/audible bits: excluded=1, priority=2. */
int listening_dsp_output_duck(const uint8_t* channels,uint32_t count,const uint8_t* audible,
    uint32_t audible_count,int has_priority,double now,double hold,double* until,uint8_t* duck){
    uint32_t i;double next;
    if((!channels&&count)||(!audible&&audible_count)||!until||(!duck&&count))return -1;
    next=*until;
    for(i=0;i<audible_count;++i)if((audible[i]&3)==2){next=now+hold;break;}
    for(i=0;i<count;++i)duck[i]=(uint8_t)(has_priority&&now<next&&!(channels[i]&3));
    *until=next;return 0;
}
int listening_dsp_output_select(const int64_t* order,const uint8_t* allowed,uint32_t count,
    int sequential,int active_held,int64_t active_index,uint8_t* selected,int64_t* next){
    uint32_t i;int64_t chosen=-1;
    if((!order&&count)||(!allowed&&count)||(!selected&&count)||!next||active_index< -1
        ||(active_index>=0&&(uint64_t)active_index>=count))return -1;
    if(!sequential){for(i=0;i<count;++i)selected[i]=1;*next=-1;return 0;}
    memset(selected,0,count);
    if(active_held){
        if(active_index>=0&&allowed[active_index])selected[active_index]=1;
        *next=-2;return 0;
    }
    for(i=0;i<count;++i)if(allowed[i]&&(chosen<0||order[i]<order[chosen]))chosen=i;
    if(chosen>=0)selected[chosen]=1;
    *next=chosen;return 0;
}
/* pending,primed,enough,writing,prepared bits. Result: ready bit0,primed bit1. */
int listening_dsp_output_ready(const uint8_t* flags,const double* elapsed,uint32_t count,
    double flush,uint8_t* result){
    uint32_t i;
    if((!flags&&count)||(!elapsed&&count)||(!result&&count))return -1;
    for(i=0;i<count;++i){
        int pending=!!(flags[i]&1),primed=!!(flags[i]&2);
        if(pending&&!primed&&((flags[i]&28)||elapsed[i]>=flush))primed=1;
        result[i]=(uint8_t)((pending&&primed?1:0)|(primed?2:0));
    }
    return 0;
}
