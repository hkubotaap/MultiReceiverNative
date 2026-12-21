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
static HANDLE temporary(void){
    wchar_t root[MAX_PATH],path[MAX_PATH];
    if(!GetTempPathW(MAX_PATH,root)||!GetTempFileNameW(root,L"t98",0,path))return INVALID_HANDLE_VALUE;
    return CreateFileW(path,GENERIC_READ|GENERIC_WRITE,7,0,OPEN_EXISTING,FILE_FLAG_DELETE_ON_CLOSE,0);
}
int main(void){
    HANDLE wav=temporary(),edu=temporary(),wr,er;void* c;uint32_t error;LARGE_INTEGER zero;DWORD read;uint8_t data[64],raw[52]={0},pcm[1280]={0};const uint64_t* status;
    CHECK(wav!=INVALID_HANDLE_VALUE&&edu!=INVALID_HANDLE_VALUE);
    CHECK(DuplicateHandle(GetCurrentProcess(),wav,GetCurrentProcess(),&wr,0,FALSE,DUPLICATE_SAME_ACCESS));
    CHECK(DuplicateHandle(GetCurrentProcess(),edu,GetCurrentProcess(),&er,0,FALSE,DUPLICATE_SAME_ACCESS));
    c=listening_dsp_repair_output_create(wav,edu,&error);CHECK(c&&!error);
    CloseHandle(wav);CloseHandle(edu);
    CHECK(!listening_dsp_repair_output_row(c,(const uint8_t*)"ABCD",4,(const uint8_t*)"line\n",5));
    CHECK(!listening_dsp_repair_output_finish(c));listening_dsp_repair_output_destroy(c);
    zero.QuadPart=0;CHECK(SetFilePointerEx(wr,zero,0,FILE_BEGIN));
    CHECK(ReadFile(wr,data,64,&read,0)&&read==48&&!memcmp(data,"RIFF",4)&&data[4]==40);
    CHECK(data[40]==4&&!memcmp(data+44,"ABCD",4));
    CHECK(SetFilePointerEx(er,zero,0,FILE_BEGIN));
    CHECK(ReadFile(er,data,64,&read,0)&&read==6&&!memcmp(data,"line\r\n",6));
    CloseHandle(wr);CloseHandle(er);
    wav=temporary();edu=temporary();c=listening_dsp_repair_output_create(wav,edu,&error);CHECK(c);
    CHECK(listening_dsp_repair_output_pcm(c,(const uint8_t*)"x",UINT32_MAX-1)==ERROR_FILE_TOO_LARGE);
    CHECK(listening_dsp_repair_output_finish(c)==ERROR_INVALID_PARAMETER);
    listening_dsp_repair_output_destroy(c);CloseHandle(wav);CloseHandle(edu);
    wav=temporary();edu=temporary();c=listening_dsp_repair_output_create(wav,edu,&error);CHECK(c);
    memcpy(raw,"T98RAW03",8);raw[48]=2;
    CHECK(!listening_dsp_repair_job_begin(c,raw,52,640));
    status=listening_dsp_repair_job_progress(c);CHECK(status&&!status[0]&&!status[1]&&status[2]==640);
    CHECK(!listening_dsp_repair_job_row(c,pcm,sizeof(pcm),(const uint8_t*)"{}\n",3,3));
    CHECK(status[0]==1&&status[1]==1&&!listening_dsp_repair_job_check(c,0));
    CHECK(!listening_dsp_repair_output_finish(c));
    listening_dsp_repair_output_destroy(c);CloseHandle(wav);CloseHandle(edu);return 0;
}
