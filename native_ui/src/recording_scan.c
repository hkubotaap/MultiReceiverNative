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
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include "listening_dsp.h"
static void put32(uint8_t* p,uint32_t n){unsigned i;for(i=0;i<4;++i)p[i]=(uint8_t)(n>>(i*8));}
static void put64(uint8_t* p,uint64_t n){unsigned i;for(i=0;i<8;++i)p[i]=(uint8_t)(n>>(i*8));}
void listening_dsp_scan_release(void* data){free(data);}
int listening_dsp_scan_directory(const wchar_t* path,const wchar_t* ext,void** result,uint64_t* length,uint32_t* error){
    WIN32_FIND_DATAW item;HANDLE find;wchar_t* pattern;size_t n,e,used=0,capacity=0;uint8_t* bytes=0;DWORD failure=0;int fallback=0;
    if(!path||!ext||!result||!length||!error)return -1;
    n=wcslen(path);e=wcslen(ext);if(!n||n>SIZE_MAX/sizeof(wchar_t)-3)return -1;
    pattern=malloc((n+3)*sizeof(wchar_t));if(!pattern)return -1;
    memcpy(pattern,path,n*sizeof(wchar_t));
    if(path[n-1]!=L'\\'&&path[n-1]!=L'/')pattern[n++]=L'\\';pattern[n++]=L'*';pattern[n]=0;
    find=FindFirstFileW(pattern,&item);free(pattern);
    if(find==INVALID_HANDLE_VALUE){
        failure=GetLastError();
        if(failure==ERROR_FILE_NOT_FOUND){DWORD attr=GetFileAttributesW(path);if(attr!=INVALID_FILE_ATTRIBUTES&&(attr&FILE_ATTRIBUTE_DIRECTORY))failure=0;}
        *result=0;*length=0;*error=failure;return 0;
    }
    do{
        size_t name_length;int utf8;uint32_t directory;size_t need;uint64_t size,ticks;
        if(!wcscmp(item.cFileName,L".")||!wcscmp(item.cFileName,L".."))continue;
        if(item.dwFileAttributes&(FILE_ATTRIBUTE_REPARSE_POINT|FILE_ATTRIBUTE_DEVICE)){fallback=1;break;}
        directory=!!(item.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY);name_length=wcslen(item.cFileName);
        if(!directory&&(e>name_length||wmemcmp(item.cFileName+name_length-e,ext,e)))continue;
        utf8=WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,item.cFileName,(int)name_length,0,0,0,0);
        if(!utf8||used>SIZE_MAX-24-(size_t)utf8){fallback=1;break;}
        need=used+24+(size_t)utf8;
        if(need>capacity){
            size_t grow=capacity?capacity:65536;uint8_t* next;
            while(grow<need){if(grow>SIZE_MAX/2){grow=need;break;}grow*=2;}
            next=realloc(bytes,grow);if(!next){fallback=1;break;}bytes=next;capacity=grow;
        }
        size=((uint64_t)item.nFileSizeHigh<<32)|item.nFileSizeLow;
        ticks=((uint64_t)item.ftLastWriteTime.dwHighDateTime<<32)|item.ftLastWriteTime.dwLowDateTime;
        put64(bytes+used,size);put64(bytes+used+8,ticks);put32(bytes+used+16,(uint32_t)utf8);put32(bytes+used+20,directory);
        if(!WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,item.cFileName,(int)name_length,(char*)bytes+used+24,utf8,0,0)){fallback=1;break;}
        used=need;
    }while(FindNextFileW(find,&item));
    if(!fallback){failure=GetLastError();if(failure==ERROR_NO_MORE_FILES)failure=0;}
    FindClose(find);
    if(fallback){free(bytes);return -1;}
    *result=bytes;*length=used;*error=failure;return 0;
}
