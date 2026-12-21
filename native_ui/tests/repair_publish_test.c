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
#include "listening_dsp.h"
#define CHECK(x) do{if(!(x)){fprintf(stderr,"line %d: %s\n",__LINE__,#x);return 1;}}while(0)
static int make(wchar_t* path,const char* bytes){
    wchar_t root[MAX_PATH];HANDLE file;DWORD written;
    if(!GetTempPathW(MAX_PATH,root)||!GetTempFileNameW(root,L"t98",0,path))return 0;
    file=CreateFileW(path,GENERIC_WRITE,3,0,CREATE_ALWAYS,0,0);if(file==INVALID_HANDLE_VALUE)return 0;
    if(!WriteFile(file,bytes,(DWORD)strlen(bytes),&written,0)){CloseHandle(file);return 0;}
    CloseHandle(file);return written==strlen(bytes);
}
static int matches(const wchar_t* path,const char* bytes){
    HANDLE file=CreateFileW(path,GENERIC_READ,3,0,OPEN_EXISTING,0,0);char data[64];DWORD read;
    if(file==INVALID_HANDLE_VALUE)return 0;
    if(!ReadFile(file,data,sizeof(data),&read,0)){CloseHandle(file);return 0;}
    CloseHandle(file);return read==strlen(bytes)&&!memcmp(data,bytes,read);
}
int main(void){
    wchar_t wav[MAX_PATH],edu[MAX_PATH],ws[MAX_PATH],es[MAX_PATH],backup[MAX_PATH];uint32_t phase,rollback,i;
    for(i=0;i<64;++i)CHECK(listening_dsp_repair_route(i)==((i&15)!=15?0:i&16?1:i&32?2:0));
    CHECK(make(wav,"old wav")&&make(edu,"old edu")&&make(ws,"new wav")&&make(es,"new edu")&&make(backup,""));
    CHECK(DeleteFileW(es));
    CHECK(listening_dsp_repair_publish(wav,edu,ws,es,backup,&phase,&rollback)==ERROR_FILE_NOT_FOUND);
    CHECK(phase==3&&!rollback&&matches(wav,"old wav")&&matches(edu,"old edu"));
    CHECK(GetFileAttributesW(backup)==INVALID_FILE_ATTRIBUTES);
    DeleteFileW(wav);DeleteFileW(edu);DeleteFileW(ws);DeleteFileW(es);DeleteFileW(backup);return 0;
}
