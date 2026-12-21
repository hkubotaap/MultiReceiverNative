/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#define RECORDING_IO_EXPORTS
#include "recording_io.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>

typedef struct {uint64_t size;uint8_t* data;} Raw;
static uint32_t u32(const uint8_t* p){return p[0]|(uint32_t)p[1]<<8|(uint32_t)p[2]<<16|(uint32_t)p[3]<<24;}
uint32_t recording_io_abi(void){return 1;}
void recording_io_close(void* handle){Raw* s=(Raw*)handle;if(s){free(s->data);free(s);}}
void* recording_io_open(const wchar_t* path,RecordingRawInfo* info,int* status,int* error_number){
    uint8_t header[52];FILE* file=0;Raw* s=0;unsigned length;long long size;uint64_t frame_bytes;
    int result=-1,saved_errno=0;
    if(!status||!error_number)return 0;*status=-1;*error_number=0;if(!path||!info)return 0;
    file=_wfopen(path,L"rb");if(!file){*status=-3;*error_number=errno;return 0;}
    if(fread(header,1,32,file)!=32||memcmp(header,"T98RAW0",7)||header[7]<'1'||header[7]>'3')goto done;
    length=header[7]=='1'?32:header[7]=='2'?48:52;
    if(fread(header+32,1,length-32,file)!=length-32)goto done;
    if(length==52&&header[49]){result=-2;goto done;}
    memset(info,0,sizeof(*info));memcpy(&info->frequency,header+8,8);
    info->blocks=u32(header+24);if(!info->blocks||u32(header+28)!=9)goto done;
    info->secret=length==52?(header[48]==2?1:header[48]==1?0:-1):-1;
    if(length>=48)memcpy(info->csm,header+32,16);
    if(_fseeki64(file,0,SEEK_END)||(size=_ftelli64(file))<0){result=-3;saved_errno=errno;goto done;}
    if(size<length)goto done;
    frame_bytes=(uint64_t)info->blocks*9;info->frames=((uint64_t)size-length)/frame_bytes;
    s=(Raw*)calloc(1,sizeof(*s));if(!s){result=-4;goto done;}
    s->size=info->frames*frame_bytes;if(s->size>SIZE_MAX){result=-4;goto done;}
    if(s->size){
        s->data=(uint8_t*)malloc((size_t)s->size);if(!s->data){result=-4;goto done;}
        if(_fseeki64(file,length,SEEK_SET)||fread(s->data,1,(size_t)s->size,file)!=(size_t)s->size){result=-3;saved_errno=errno?errno:EIO;goto done;}
    }
    result=0;
done:
    fclose(file);*status=result;
    if(result){recording_io_close(s);s=0;*error_number=saved_errno;}
    return s;
}
int recording_io_copy(void* handle,uint8_t* output,uint64_t capacity){
    Raw* s=(Raw*)handle;if(!s||capacity<s->size||(!output&&s->size))return -1;
    if(s->size)memcpy(output,s->data,(size_t)s->size);return 0;
}
const uint8_t* recording_io_data(void* handle,uint64_t* length){
    Raw* s=(Raw*)handle;if(!s||!length)return 0;*length=s->size;return s->data;
}
