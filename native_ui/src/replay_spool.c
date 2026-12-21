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
#include <windows.h>
#include <stdlib.h>
#include <stdint.h>
#include "listening_dsp.h"

typedef struct {HANDLE file;uint64_t read,write,count,pending,peek_next;uint32_t peek_size;
    int reset_empty,peek_valid,failed;} ReplaySpool;
static int position(HANDLE file,uint64_t offset){
    LARGE_INTEGER at;at.QuadPart=(LONGLONG)offset;
    return SetFilePointerEx(file,at,0,FILE_BEGIN)?0:(int)GetLastError();
}
static int write_bytes(HANDLE file,const void* data,DWORD count){
    DWORD actual=0;if(!WriteFile(file,data,count,&actual,0))return (int)GetLastError();
    return actual==count?0:ERROR_WRITE_FAULT;
}
static int read_bytes(HANDLE file,void* data,DWORD count){
    DWORD actual=0;if(!ReadFile(file,data,count,&actual,0))return (int)GetLastError();
    return actual==count?0:ERROR_HANDLE_EOF;
}
void* listening_dsp_spool_create(void* file,int reset_empty){
    ReplaySpool* s;LARGE_INTEGER size;HANDLE copy=0;
    if(!file||file==INVALID_HANDLE_VALUE||!GetFileSizeEx(file,&size)||size.QuadPart!=0)return 0;
    if(!DuplicateHandle(GetCurrentProcess(),file,GetCurrentProcess(),&copy,0,FALSE,DUPLICATE_SAME_ACCESS))return 0;
    s=calloc(1,sizeof(*s));if(!s){CloseHandle(copy);return 0;}
    s->file=copy;s->reset_empty=!!reset_empty;return s;
}
void listening_dsp_spool_destroy(void* handle){ReplaySpool* s=handle;if(s){CloseHandle(s->file);free(s);}}
void listening_dsp_spool_release(void* data){free(data);}
int listening_dsp_spool_append(void* handle,const uint8_t* data,uint32_t length){
    ReplaySpool* s=handle;uint8_t header[4];int error,rollback;unsigned i;
    if(!s||(!data&&length))return ERROR_INVALID_PARAMETER;
    if(s->failed)return s->failed;
    if(s->count==UINT64_MAX||length>UINT64_MAX-s->pending||s->write>INT64_MAX-4-(uint64_t)length)return ERROR_ARITHMETIC_OVERFLOW;
    for(i=0;i<4;++i)header[i]=(uint8_t)(length>>(8*i));
    error=position(s->file,s->write);if(error)return error;
    error=write_bytes(s->file,header,4);if(!error&&length)error=write_bytes(s->file,data,length);
    if(error){
        rollback=position(s->file,s->write);
        if(!rollback&&!SetEndOfFile(s->file))rollback=(int)GetLastError();
        if(rollback)s->failed=rollback;
        return error;
    }
    s->write+=4+(uint64_t)length;++s->count;s->pending+=length;return 0;
}
int listening_dsp_spool_peek(void* handle,void** data,uint32_t* length,uint64_t* next){
    ReplaySpool* s=handle;uint8_t header[4];uint32_t size=0;void* buffer;int error;unsigned i;
    if(!s||!data||!length||!next)return ERROR_INVALID_PARAMETER;
    if(s->failed)return s->failed;
    if(!s->count)return ERROR_NO_MORE_ITEMS;
    error=position(s->file,s->read);if(error)return error;
    error=read_bytes(s->file,header,4);if(error)return error;
    for(i=0;i<4;++i)size|=(uint32_t)header[i]<<(8*i);
    if(s->write-s->read<4||size>s->write-s->read-4||size>s->pending)return ERROR_INVALID_DATA;
    buffer=malloc(size?size:1);if(!buffer)return ERROR_NOT_ENOUGH_MEMORY;
    error=size?read_bytes(s->file,buffer,size):0;
    if(error){free(buffer);return error;}
    s->peek_next=s->read+4+size;s->peek_size=size;s->peek_valid=1;
    *data=buffer;*length=size;*next=s->peek_next;return 0;
}
int listening_dsp_spool_commit(void* handle,uint64_t next){
    ReplaySpool* s=handle;uint64_t pending;int error;
    if(!s||!s->peek_valid||next!=s->peek_next)return ERROR_INVALID_PARAMETER;
    if(s->failed)return s->failed;
    pending=s->pending-s->peek_size;
    if(s->reset_empty&&!pending){
        error=position(s->file,0);if(error)return error;
        if(!SetEndOfFile(s->file))return (int)GetLastError();
        s->read=s->write=s->count=s->pending=0;
    }else{s->read=next;--s->count;s->pending=pending;}
    s->peek_valid=0;return 0;
}
int listening_dsp_spool_stats(void* handle,uint64_t* stats){
    ReplaySpool* s=handle;if(!s||!stats)return ERROR_INVALID_PARAMETER;
    stats[0]=s->read;stats[1]=s->write;stats[2]=s->count;stats[3]=s->pending;return 0;
}
