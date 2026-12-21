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
static uint32_t get32(const uint8_t* p){return p[0]|((uint32_t)p[1]<<8)|((uint32_t)p[2]<<16)|((uint32_t)p[3]<<24);}
int main(void){
    wchar_t temp[MAX_PATH],root[MAX_PATH],path[MAX_PATH];HANDLE file;DWORD written;
    void* data=0;uint64_t length=0,offset=0;uint32_t error=0;unsigned files=0,dirs=0;
    CHECK(GetTempPathW(MAX_PATH,temp)&&GetTempFileNameW(temp,L"t98",0,root));
    CHECK(DeleteFileW(root)&&CreateDirectoryW(root,0));
    swprintf_s(path,MAX_PATH,L"%ls\\data.t98raw",root);
    file=CreateFileW(path,GENERIC_WRITE,0,0,CREATE_NEW,0,0);CHECK(file!=INVALID_HANDLE_VALUE);
    CHECK(WriteFile(file,"abc",3,&written,0)&&written==3);CloseHandle(file);
    swprintf_s(path,MAX_PATH,L"%ls\\folder",root);CHECK(CreateDirectoryW(path,0));
    CHECK(!listening_dsp_scan_directory(root,L".t98raw",&data,&length,&error)&&!error);
    while(offset<length){
        const uint8_t* row=(const uint8_t*)data+(size_t)offset;uint32_t size,name,kind;
        CHECK(length-offset>=24);size=get32(row);name=get32(row+16);kind=get32(row+20);
        CHECK(name<=length-offset-24);
        if(kind){CHECK(name==6&&!memcmp(row+24,"folder",6));++dirs;}
        else{CHECK(size==3&&name==11&&!memcmp(row+24,"data.t98raw",11));++files;}
        offset+=24+name;
    }
    CHECK(files==1&&dirs==1);listening_dsp_scan_release(data);
    CHECK(listening_dsp_scan_directory(0,L"",&data,&length,&error)==-1);
    swprintf_s(path,MAX_PATH,L"%ls\\data.t98raw",root);CHECK(DeleteFileW(path));
    swprintf_s(path,MAX_PATH,L"%ls\\folder",root);CHECK(RemoveDirectoryW(path));
    CHECK(RemoveDirectoryW(root));return 0;
}
