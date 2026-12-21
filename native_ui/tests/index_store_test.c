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
#include <string.h>
#include <wchar.h>
#include "listening_dsp.h"
#define CHECK(x) do{if(!(x)){fprintf(stderr,"line %d: %s\n",__LINE__,#x);return 1;}}while(0)
int main(void){
    wchar_t root[MAX_PATH],path[MAX_PATH],temporary[MAX_PATH];void* data=0;uint64_t length=0,stamp;HANDLE lock;
    CHECK(GetTempPathW(MAX_PATH,root)&&GetTempFileNameW(root,L"t98",0,path));
    CHECK(!listening_dsp_index_save(path,(const uint8_t*)"old",3));
    CHECK(!listening_dsp_index_read(path,&data,&length)&&length==3&&!memcmp(data,"old",3));listening_dsp_index_release(data);
    lock=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_WRITE,0,OPEN_EXISTING,0,0);CHECK(lock!=INVALID_HANDLE_VALUE);
    CHECK(listening_dsp_index_save(path,(const uint8_t*)"new",3)!=0);
    CHECK(!listening_dsp_index_read(path,&data,&length)&&length==3&&!memcmp(data,"old",3));listening_dsp_index_release(data);
    CloseHandle(lock);CHECK(!listening_dsp_index_save(path,(const uint8_t*)"new",3));
    CHECK(!listening_dsp_index_read(path,&data,&length)&&length==3&&!memcmp(data,"new",3));listening_dsp_index_release(data);
    CHECK(!listening_dsp_folder_stamp(root,&stamp)&&stamp>0);
    CHECK(listening_dsp_cache_reuse(100,10,20,1,10));
    CHECK(!listening_dsp_cache_reuse(30,10,20,1,10));
    CHECK(!listening_dsp_cache_reuse(10,100,0,1,100));
    CHECK(listening_dsp_cache_reuse(INT64_MAX,INT64_MIN,INT64_MAX,1,INT64_MIN));
    swprintf_s(temporary,MAX_PATH,L"%ls.tmp",path);CHECK(GetFileAttributesW(temporary)==INVALID_FILE_ATTRIBUTES);
    CHECK(DeleteFileW(path));return 0;
}
