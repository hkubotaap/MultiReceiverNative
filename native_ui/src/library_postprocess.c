/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#define LIBRARY_POSTPROCESS_EXPORTS
#include "library_postprocess.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <emmintrin.h>

uint32_t library_postprocess_abi(void){return 1;}
static double clip(double x){return x<-32768.?-32768.:x>32767.?32767.:x;}
static int16_t trunc_pcm(double x){return (int16_t)clip(x);}
static double sum(const double* x,size_t n,int squared){
    size_t i;
    if(n<8){double s=-0.;for(i=0;i<n;++i)s+=squared?x[i]*x[i]:x[i];return s;}
    if(n<=128){
        double r[8],s;
        for(i=0;i<8;++i)r[i]=squared?x[i]*x[i]:x[i];
        for(i=8;i<n-n%8;i+=8){unsigned j;for(j=0;j<8;++j)r[j]+=squared?x[i+j]*x[i+j]:x[i+j];}
        s=((r[0]+r[1])+(r[2]+r[3]))+((r[4]+r[5])+(r[6]+r[7]));
        for(;i<n;++i)s+=squared?x[i]*x[i]:x[i];return s;
    }else{size_t half=n/2;half-=half%8;return sum(x,half,squared)+sum(x+half,n-half,squared);}
}
static double gain_from_rms(const double* rms,size_t n,double peak,double target,double limit,double* scratch){
    size_t i,active=0;double maximum=0,speech,gain;
    for(i=0;i<n;++i)if(rms[i]>maximum)maximum=rms[i];
    if(!n||maximum<=1)return 1.;
    for(i=0;i<n;++i)if(rms[i]>.2*maximum)scratch[active++]=rms[i];
    speech=active?sum(scratch,active,0)/active:maximum;
    if(speech<1)return 1.;
    gain=target/speech;if(peak>0&&peak*gain>limit)gain=limit/peak;return gain;
}

int library_postprocess_crc(const int16_t* input,uint64_t frames,const uint8_t* quality,
    uint32_t mode,double* scratch,int16_t* output,uint64_t capacity,PostCounts* counts){
    double last[640];uint64_t i,written=0,previous=0,bad=0,data=0,run=0;
    int have_last=0,previous_good=0;
    if(!input||!quality||!scratch||!output||!counts||mode<1||mode>3
        ||frames>SIZE_MAX/640/sizeof(double)||capacity<frames*640)return -1;
    for(i=0;i<frames;++i)if(quality[i*2]>1||quality[i*2+1]>15)return -1;
    for(i=0;i<frames;++i){
        unsigned j,b,ok=quality[i*2],voice=quality[i*2+1];double* frame=scratch+written;
        for(b=0;b<4;++b)if(!(voice&(1u<<b)))++data;
        if(!ok){++bad;++run;if(mode==2)continue;}
        else run=0;
        if(ok){
            for(j=0;j<640;++j)last[j]=frame[j]=(voice&(1u<<(j/160)))?input[i*640+j]:0.;have_last=1;
        }else if(mode==3&&have_last&&run<=3){
            double decay=pow(.6,(double)run);for(j=0;j<640;++j)frame[j]=last[j]*decay;
        }else memset(frame,0,640*sizeof(double));
        if(written&&!(previous_good&&ok&&i==previous+1)){
            for(j=0;j<32;++j){
                scratch[written-32+j]*=(31-j)*(1./31.);
                frame[j]*=j*(1./31.);
            }
        }
        previous=i;previous_good=(int)ok;written+=640;
    }
    for(i=0;i<written;++i)output[i]=trunc_pcm(scratch[i]);
    counts->written=written;counts->bad=bad;counts->data=data;return 0;
}

int library_postprocess_measure(const double* input,uint64_t samples,double target,double limit,double* gain){
    uint64_t i,n=samples/160;double peak=0,*rms=0,*scratch=0;
    if(!input||!gain||!isfinite(target)||!isfinite(limit)||n>SIZE_MAX/sizeof(double))return -1;
    if(n){rms=(double*)malloc((size_t)n*sizeof(double));scratch=(double*)malloc((size_t)n*sizeof(double));
        if(!rms||!scratch){free(rms);free(scratch);return -1;}}
    for(i=0;i<samples;++i){double magnitude=fabs(input[i]);if(!isfinite(magnitude)){free(rms);free(scratch);return -1;}if(magnitude>peak)peak=magnitude;}
    for(i=0;i<n;++i)rms[i]=sqrt(sum(input+i*160,160,1)/160.);
    *gain=gain_from_rms(rms,(size_t)n,peak,target,limit,scratch);free(rms);free(scratch);return 0;
}
int library_postprocess_scale(const double* input,uint64_t samples,double gain,int16_t* output){
    uint64_t i;if(!input||!output||!isfinite(gain))return -1;
    for(i=0;i<samples;++i)if(!isfinite(input[i]))return -1;
    for(i=0;i<samples;++i)output[i]=trunc_pcm(input[i]*gain);return 0;
}

typedef struct {
    uint32_t rate,tail_count;uint64_t seen;size_t count,capacity;
    double minimum,ramp,gain,peak,tail[160],*rms,*scratch;
} Fixed;
void* library_postprocess_fixed_create(uint32_t rate,double minimum,double ramp){
    Fixed* s;
    if(rate<1000||rate>192000||!isfinite(minimum)||minimum<0||!isfinite(ramp)||ramp<0||ramp>60)return 0;
    s=(Fixed*)calloc(1,sizeof(*s));if(s){s->rate=rate;s->minimum=minimum;s->ramp=ramp;s->gain=1.;}return s;
}
void library_postprocess_fixed_destroy(void* handle){Fixed* s=(Fixed*)handle;if(s){free(s->rms);free(s->scratch);free(s);}}
int library_postprocess_fixed(void* handle,const int16_t* input,uint64_t samples,double volume,int16_t* output,double* gain){
    Fixed* s=(Fixed*)handle;size_t needed;uint64_t i,n;double wanted,from,to,step;
    if(!s||!input||!output||!gain||!isfinite(volume)||samples>UINT64_MAX-s->seen
        ||samples/160>SIZE_MAX/sizeof(double)-s->count-2)return -1;
    needed=s->count+(size_t)(samples/160)+2;
    if(needed>s->capacity){
        size_t capacity=needed<1024?1024:needed;double *rms,*scratch;
        if(capacity<=SIZE_MAX/2/sizeof(double)&&capacity<s->capacity*2)capacity=s->capacity*2;
        rms=(double*)malloc(capacity*sizeof(double));scratch=(double*)malloc(capacity*sizeof(double));
        if(!rms||!scratch){free(rms);free(scratch);return -1;}
        if(s->count)memcpy(rms,s->rms,s->count*sizeof(double));
        free(s->rms);free(s->scratch);s->rms=rms;s->scratch=scratch;s->capacity=capacity;
    }
    for(i=0;i<samples;++i){
        double x=input[i],magnitude=fabs(x);if(magnitude>s->peak)s->peak=magnitude;
        s->tail[s->tail_count++]=x;
        if(s->tail_count==160){s->rms[s->count++]=sqrt(sum(s->tail,160,1)/160.);s->tail_count=0;}
    }
    s->seen+=samples;wanted=gain_from_rms(s->rms,s->count,s->peak,4000.,30000.,s->scratch);
    if(s->seen<s->minimum*s->rate&&wanted>1)wanted=1;
    n=(uint64_t)(s->ramp*s->rate);if(!n)n=1;if(n>samples)n=samples;
    from=log(s->gain);to=log(wanted);step=n?(to-from)/(double)n:0;
    for(i=0;i<samples;++i){
        double factor=wanted;
        if(i<n&&fabs(wanted-s->gain)>1e-6)factor=exp(i+1==n?to:from+(i+1)*step);
        output[i]=(int16_t)_mm_cvtsd_si32(_mm_set_sd(clip(input[i]*(factor*volume))));
    }
    s->gain=wanted;*gain=wanted;return 0;
}
