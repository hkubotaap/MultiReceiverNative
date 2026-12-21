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
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include "listening_dsp.h"
#define CHECK(x) do{if(!(x)){fprintf(stderr,"line %d: %s\n",__LINE__,#x);return 1;}}while(0)
int main(void){
    wchar_t root[MAX_PATH],path[MAX_PATH];HANDLE file;void* spool;void* data;
    uint32_t length;uint64_t next,stats[4],before[4];LARGE_INTEGER size,zero;
    CHECK(GetTempPathW(MAX_PATH,root));CHECK(GetTempFileNameW(root,L"t98",0,path));
    file=CreateFileW(path,GENERIC_READ|GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
        0,OPEN_EXISTING,FILE_ATTRIBUTE_TEMPORARY|FILE_FLAG_DELETE_ON_CLOSE,0);CHECK(file!=INVALID_HANDLE_VALUE);
    spool=listening_dsp_spool_create(file,1);CHECK(spool);
    CHECK(!listening_dsp_spool_append(spool,(const uint8_t*)"ab",2));
    CHECK(!listening_dsp_spool_append(spool,(const uint8_t*)"cdef",4));
    CHECK(!listening_dsp_spool_append(spool,0,0));
    CHECK(!listening_dsp_spool_stats(spool,stats)&&stats[1]==18&&stats[2]==3&&stats[3]==6);
    CHECK(!listening_dsp_spool_peek(spool,&data,&length,&next)&&length==2&&next==6&&!memcmp(data,"ab",2));
    listening_dsp_spool_release(data);memcpy(before,stats,sizeof(stats));
    CHECK(listening_dsp_spool_commit(spool,next+1)==ERROR_INVALID_PARAMETER);
    CHECK(!listening_dsp_spool_stats(spool,stats)&&!memcmp(before,stats,sizeof(stats)));
    CHECK(!listening_dsp_spool_commit(spool,next));
    CHECK(!listening_dsp_spool_peek(spool,&data,&length,&next)&&length==4&&!memcmp(data,"cdef",4));
    listening_dsp_spool_release(data);CHECK(!listening_dsp_spool_commit(spool,next));
    CHECK(!listening_dsp_spool_stats(spool,stats)&&!stats[0]&&!stats[1]&&!stats[2]&&!stats[3]);
    CHECK(GetFileSizeEx(file,&size)&&size.QuadPart==0);
    CHECK(!listening_dsp_spool_append(spool,(const uint8_t*)"x",1));
    zero.QuadPart=0;CHECK(SetFilePointerEx(file,zero,0,FILE_BEGIN)&&SetEndOfFile(file));
    CHECK(!listening_dsp_spool_stats(spool,before));
    CHECK(listening_dsp_spool_peek(spool,&data,&length,&next)==ERROR_HANDLE_EOF);
    CHECK(!listening_dsp_spool_stats(spool,stats)&&!memcmp(before,stats,sizeof(stats)));
    listening_dsp_spool_destroy(spool);CloseHandle(file);
    CHECK(GetTempFileNameW(root,L"t98",0,path));
    file=CreateFileW(path,GENERIC_READ|GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
        0,OPEN_EXISTING,FILE_ATTRIBUTE_TEMPORARY|FILE_FLAG_DELETE_ON_CLOSE,0);CHECK(file!=INVALID_HANDLE_VALUE);
    spool=listening_dsp_spool_create(file,0);CHECK(spool);CloseHandle(file);
    CHECK(!listening_dsp_spool_append(spool,(const uint8_t*)"abc",3));
    CHECK(!listening_dsp_spool_peek(spool,&data,&length,&next)&&length==3&&!memcmp(data,"abc",3));
    listening_dsp_spool_release(data);CHECK(!listening_dsp_spool_commit(spool,next));
    CHECK(!listening_dsp_spool_stats(spool,stats)&&stats[0]==7&&stats[1]==7&&!stats[2]);
    listening_dsp_spool_destroy(spool);return 0;
}
