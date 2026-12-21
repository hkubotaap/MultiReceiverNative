/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Batch orchestration only. Synthesis and FEC stay in the selected existing DLL. */
#define LIBRARY_DECODE_EXPORTS
#include "library_decode.h"
#include <string.h>

uint32_t library_decode_abi(void){return 1;}

int library_decode_missing(const LibraryDecodeFunctions* f,void* decoder,uint32_t frames,
    int16_t* pcm,uint64_t capacity,void* meta){
    uint32_t i;
    if(!f||!f->missing||!decoder||!pcm||!meta||capacity<(uint64_t)frames*160)return -1;
    for(i=0;i<frames;++i)if(f->missing(decoder,pcm+(size_t)i*160,0,meta))return -2;
    return 0;
}

int library_decode_frame(const LibraryDecodeFunctions* f,void* decoder,const uint8_t* raw,
    const uint8_t* info,uint32_t kind,int16_t* pcm,void* meta,uint32_t* errors){
    uint8_t packed[7];uint32_t u[4];int e0=0,e1=0,failure=0,result;
    if(!f||!f->decode||!f->missing||!decoder||!pcm||!meta||!errors||kind>2
        ||(kind<2&&!raw)||(kind&& !info)||(kind==1&&!f->fec))return -1;
    if(kind){memcpy(packed,info,7);packed[6]&=0x80;}
    if(kind==1&&f->fec(raw,9,0,u,&e0,&e1,&failure))return -2;
    *errors=0;
    result=f->decode(decoder,kind?packed:raw,kind?7:9,kind?3:0,
        kind==1?1:kind==2?2:0,e0,e1,failure,pcm,0,meta);
    if(result==-1||result==-2){++*errors;result=f->missing(decoder,pcm,0,meta);}
    return result?-2:0;
}

int library_decode_soft_frame(const LibraryDecodeFunctions* f,LibraryDecodeSoft soft_decode,
    void* decoder,const uint8_t* raw,const uint8_t* soft,int16_t* pcm,void* meta,
    uint32_t* errors,uint32_t* rejects){
    int result;
    if(!f||!f->decode||!f->missing||!soft_decode||!decoder||!raw||!soft||!pcm||!meta||!errors||!rejects)return -1;
    *errors=0;*rejects=0;
    result=soft_decode(decoder,raw,soft,9,0,pcm,0,meta);
    if(result==-2)return -3;
    if(result==-1){*rejects=1;return library_decode_frame(f,decoder,raw,0,0,pcm,meta,errors);}
    return result?-2:0;
}

/* Word membership of the existing S28 Annex H dibit interleave, from bitio.T.INTERLEAVE.
 * Only channel bit distances are counted; no synthesis coefficients are used. */
static const uint8_t channel_words[72]={0,0,1,2,0,0,1,2,0,0,1,2,0,0,1,2,0,0,1,3,0,0,1,3,0,1,1,3,0,1,1,3,0,1,1,3,0,1,1,3,0,1,1,3,0,1,2,3,0,1,2,3,0,1,2,3,0,1,2,3,0,1,2,3,0,1,2,3,0,1,2,3};
int library_decode_soft_info(const LibraryDecodeFunctions* f,void* decoder,const uint8_t* raw,
    const uint8_t* soft,const uint8_t* info,int16_t* pcm,void* meta,uint32_t* errors,uint32_t* rejects){
    uint32_t u[4],i,d0=0,d1=0;int e0,e1,failure,invalid=0,result;uint8_t packed[7];
    if(!f||!f->fec||!f->decode||!f->missing||!decoder||!raw||!soft||!info||!pcm||!meta||!errors||!rejects)return -1;
    *errors=0;*rejects=0;
    if(f->fec(soft,9,0,u,&e0,&e1,&failure))return -2;
    invalid=e0||e1;
    for(i=0;i<72;++i)if(((raw[i/8]^soft[i/8])>>(7-i%8))&1){
        if(channel_words[i]==0)++d0;else if(channel_words[i]==1)++d1;else invalid=1;
    }
    if(invalid){*rejects=1;return library_decode_frame(f,decoder,raw,info,1,pcm,meta,errors);}
    e0=d0>4?4:(int)d0;e1=d1>3?3:(int)d1;failure=e0==4;
    memcpy(packed,info,7);packed[6]&=0x80;
    result=f->decode(decoder,packed,7,3,1,e0,e1,failure,pcm,0,meta);
    if(result==-1||result==-2){++*errors;result=f->missing(decoder,pcm,0,meta);}
    return result?-2:0;
}

static void pack_t49(const uint32_t* u,uint8_t* packed){
    static const unsigned widths[4]={12,12,11,14};
    uint8_t info[49];unsigned w,b,j=0;
    memset(packed,0,7);
    for(w=0;w<4;++w)for(b=widths[w];b>0;--b)info[j++]=(uint8_t)((u[w]>>(b-1))&1);
    for(j=0;j<49;++j){
        unsigned from=j<39?j/3+18*(j%3):13+(j-39)/2+18*((j-39)%2);
        packed[j/8]|=info[from]<<(7-j%8);
    }
}

int library_decode_run(const LibraryDecodeFunctions* f,void* decoder,const uint8_t* input,
    uint32_t blocks,uint32_t key,int16_t* pcm,uint64_t capacity,void* meta,uint32_t* input_errors){
    uint8_t sequence[196];uint32_t i;
    if(!f||!f->decode||!f->missing||!decoder||!input||!pcm||!meta||!input_errors
        ||capacity<(uint64_t)blocks*160||key>524287||(key&&(!(key&32767)||blocks%4)))return -1;
    if(key&&(!f->fec||!f->pn||!f->xor_burst))return -1;
    *input_errors=0;
    if(key&&f->pn(key>>15,key&32767,sequence))return -2;
    for(i=0;i<blocks;){
        uint8_t packed[28],plain[28];int e0[4],e1[4],failure[4];
        unsigned n=key?4:1,j;
        if(key){
            for(j=0;j<4;++j){
                uint32_t u[4];
                if(f->fec(input+(size_t)(i+j)*9,9,0,u,e0+j,e1+j,failure+j))return -2;
                pack_t49(u,packed+j*7);
            }
            if(f->xor_burst(packed,sequence,plain))return -2;
        }
        for(j=0;j<n;++j){
            int result;
            int16_t* output=pcm+(size_t)(i+j)*160;
            if(key)result=f->decode(decoder,plain+j*7,7,3,1,e0[j],e1[j],failure[j],output,0,meta);
            else result=f->decode(decoder,input+(size_t)i*9,9,0,0,0,0,0,output,0,meta);
            if(result==-1||result==-2){
                ++*input_errors;
                result=f->missing(decoder,output,0,meta);
            }
            if(result)return -2;
        }
        i+=n;
    }
    return 0;
}
