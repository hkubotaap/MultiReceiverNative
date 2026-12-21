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
    wchar_t root[MAX_PATH],path[MAX_PATH];const wchar_t* paths[1]={path};HANDLE file;DWORD written;
    void* pool;wchar_t first[MAX_PATH],keep[MAX_PATH];const wchar_t* created;
    void* snapshot;const wchar_t* sources[3]={path,path,path};
    uint8_t alternate[58];
    uint64_t stamps[2],frames;uint32_t error;uint8_t h[46]={
        'R','I','F','F',38,0,0,0,'W','A','V','E','f','m','t',' ',16,0,0,0,1,0,1,0,
        0x40,0x1f,0,0,0x80,0x3e,0,0,2,0,16,0,'d','a','t','a',2,0,0,0,'A','B'};
    CHECK(GetTempPathW(MAX_PATH,root)&&GetTempFileNameW(root,L"t98",0,path));
    file=CreateFileW(path,GENERIC_WRITE,7,0,CREATE_ALWAYS,0,0);CHECK(file!=INVALID_HANDLE_VALUE);
    CHECK(WriteFile(file,h,sizeof(h),&written,0)&&written==sizeof(h));CloseHandle(file);
    CHECK(!listening_dsp_repair_source_stamps(paths,1,stamps)&&stamps[0]==46&&stamps[1]);
    CHECK(!listening_dsp_repair_wave_frames(path,&frames,&error)&&!error&&frames==1);
    CHECK(listening_dsp_repair_source_stamps(0,1,stamps)==ERROR_INVALID_PARAMETER);
    snapshot=listening_dsp_repair_snapshot_create(sources,&error);CHECK(snapshot&&!error);
    CHECK(!listening_dsp_repair_snapshot_check(snapshot,sources,&error)&&!error);
    memcpy(alternate,h,12);alternate[4]=50;
    memcpy(alternate+12,"JUNK",4);memset(alternate+16,0,8);alternate[16]=3;
    memcpy(alternate+20,"abc",3);memcpy(alternate+24,h+12,34);
    file=CreateFileW(path,GENERIC_WRITE,7,0,CREATE_ALWAYS,0,0);CHECK(file!=INVALID_HANDLE_VALUE);
    CHECK(WriteFile(file,alternate,sizeof(alternate),&written,0)&&written==sizeof(alternate));CloseHandle(file);
    CHECK(!listening_dsp_repair_wave_frames(path,&frames,&error)&&!error&&frames==1);

    CHECK(listening_dsp_repair_snapshot_check(snapshot,sources,&error)==1&&!error);
    CHECK(DeleteFileW(path));
    CHECK(listening_dsp_repair_snapshot_check(snapshot,sources,&error)==-1&&error==ERROR_FILE_NOT_FOUND);
    listening_dsp_repair_snapshot_destroy(snapshot);
    CHECK(!listening_dsp_repair_snapshot_create(0,&error)&&error==ERROR_INVALID_PARAMETER);
    CHECK(listening_dsp_repair_wave_frames(path,&frames,&error)==-1&&error==ERROR_FILE_NOT_FOUND);
    pool=listening_dsp_repair_stages_create();CHECK(pool);
    created=listening_dsp_repair_stages_add(pool,root,L"t98",&error);CHECK(created&&!error);wcscpy_s(first,MAX_PATH,created);
    created=listening_dsp_repair_stages_add(pool,root,L"t98",&error);CHECK(created&&!error);wcscpy_s(keep,MAX_PATH,created);
    CHECK(wcscmp(first,keep)&&GetFileAttributesW(first)!=INVALID_FILE_ATTRIBUTES);
    listening_dsp_repair_stages_keep(pool,keep);listening_dsp_repair_stages_destroy(pool);
    CHECK(GetFileAttributesW(first)==INVALID_FILE_ATTRIBUTES&&GetFileAttributesW(keep)!=INVALID_FILE_ATTRIBUTES);
    CHECK(DeleteFileW(keep));listening_dsp_repair_stages_destroy(0);
    return 0;
}
