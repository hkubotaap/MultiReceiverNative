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
    return CreateFileW(path,GENERIC_READ|GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
        0,OPEN_EXISTING,FILE_ATTRIBUTE_TEMPORARY|FILE_FLAG_DELETE_ON_CLOSE,0);
}
int main(void){
    HANDLE file=temporary();void* writer;uint64_t position,count;LARGE_INTEGER size,zero;DWORD actual;uint8_t bytes[48];
    CHECK(file!=INVALID_HANDLE_VALUE);writer=listening_dsp_file_create(file);CHECK(writer);
    CHECK(!listening_dsp_file_write(writer,(const uint8_t*)"1234",4));
    CHECK(!listening_dsp_file_seek(writer,0,0,&position)&&position==0);
    CHECK(!listening_dsp_file_write(writer,(const uint8_t*)"ab",2));
    CHECK(!listening_dsp_file_seek(writer,0,2,&position)&&position==4);
    CHECK(!listening_dsp_file_write(writer,(const uint8_t*)"cd",2));
    zero.QuadPart=0;CHECK(SetFilePointerEx(file,zero,0,FILE_BEGIN));
    CHECK(ReadFile(file,bytes,6,&actual,0)&&actual==6&&!memcmp(bytes,"ab34cd",6));
    CHECK(listening_dsp_raw_append(writer,0,1,(const uint8_t*)"x",1)==ERROR_INVALID_PARAMETER);
    CHECK(!listening_dsp_raw_append(writer,(const uint8_t*)"XY",2,(const uint8_t*)"ef",2));
    CHECK(!listening_dsp_file_seek(writer,0,1,&position)&&position==8);
    zero.QuadPart=0;CHECK(SetFilePointerEx(file,zero,0,FILE_BEGIN));
    CHECK(ReadFile(file,bytes,8,&actual,0)&&actual==8&&!memcmp(bytes,"XY34cdef",8));
    CHECK(!listening_dsp_file_seek(writer,0,0,&position));
    CHECK(!listening_dsp_file_read(writer,bytes,8,&count)&&count==8&&!memcmp(bytes,"XY34cdef",8));
    CHECK(!listening_dsp_file_read(writer,bytes,1,&count)&&count==0);
    CHECK(listening_dsp_file_read(writer,0,1,&count)==ERROR_INVALID_PARAMETER);
    listening_dsp_file_destroy(writer);CloseHandle(file);
    file=temporary();CHECK(file!=INVALID_HANDLE_VALUE);writer=listening_dsp_file_create(file);CHECK(writer);
    CHECK(!listening_dsp_wav_write(writer,(const uint8_t*)"1234",4));
    CHECK(GetFileSizeEx(file,&size)&&size.QuadPart==48);
    CHECK(listening_dsp_wav_write(writer,(const uint8_t*)"x",UINT32_MAX-1)==ERROR_FILE_TOO_LARGE);
    CHECK(GetFileSizeEx(file,&size)&&size.QuadPart==48);
    CHECK(!listening_dsp_wav_finish(writer));zero.QuadPart=0;CHECK(SetFilePointerEx(file,zero,0,FILE_BEGIN));
    CHECK(ReadFile(file,bytes,48,&actual,0)&&actual==48);
    CHECK(!memcmp(bytes,"RIFF",4)&&bytes[4]==40&&!memcmp(bytes+8,"WAVEfmt ",8));
    CHECK(bytes[22]==1&&bytes[24]==0x40&&bytes[25]==0x1f&&bytes[34]==16&&bytes[40]==4&&!memcmp(bytes+44,"1234",4));
    listening_dsp_file_destroy(writer);CloseHandle(file);
    file=temporary();CHECK(file!=INVALID_HANDLE_VALUE);writer=listening_dsp_file_create(file);CHECK(writer);
    CHECK(!listening_dsp_wav_finish(writer));CHECK(GetFileSizeEx(file,&size)&&size.QuadPart==44);
    listening_dsp_file_destroy(writer);CloseHandle(file);return 0;
}
