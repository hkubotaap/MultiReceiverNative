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
#include "output_loop.h"
#define CHECK(x) do{if(!(x)){fprintf(stderr,"line %d: %s\n",__LINE__,#x);return 1;}}while(0)
int wmain(int argc,wchar_t** argv){
    HMODULE module;void (*reset)(void);void (*configure)(int,int,int);uint32_t (*value)(unsigned);
    LiveWriteState initial={0};OutputEvent event;void* loop;uint8_t pcm[4]={1,0,2,0};
    CHECK(argc==2);module=LoadLibraryW(argv[1]);CHECK(module);
    *(FARPROC*)&reset=GetProcAddress(module,"test_reset");
    *(FARPROC*)&configure=GetProcAddress(module,"test_configure");
    *(FARPROC*)&value=GetProcAddress(module,"test_value");CHECK(reset&&configure&&value);
    reset();loop=library_audio_loop_create(argv[1],2,.1,0,0,0,2,&initial);CHECK(loop);
    CHECK(library_audio_loop_event_size()==sizeof(event));
    CHECK(!library_audio_loop_submit(loop,pcm,4));
    CHECK(library_audio_loop_next(loop,&event)==1&&event.kind==1&&event.state.opens==1);library_audio_loop_ack(loop);
    CHECK(library_audio_loop_next(loop,&event)==1&&event.kind==3&&event.state.writes==1&&event.bytes==4);library_audio_loop_ack(loop);
    CHECK(library_audio_loop_next(loop,&event)==1&&event.kind==6);library_audio_loop_ack(loop);
    library_audio_loop_stop(loop);CHECK(library_audio_loop_next(loop,&event)==0);library_audio_loop_destroy(loop);
    CHECK(value(12)!=GetCurrentThreadId()&&value(12)==value(13)&&value(13)==value(14)&&value(3)==1);
    reset();configure(-9999,0,0);loop=library_audio_loop_create(argv[1],2,.1,0,0,10000,2,&initial);CHECK(loop);
    CHECK(!library_audio_loop_submit(loop,pcm,4));
    CHECK(library_audio_loop_next(loop,&event)==1&&event.kind==2);library_audio_loop_ack(loop);
    library_audio_loop_stop(loop);CHECK(library_audio_loop_next(loop,&event)==0);library_audio_loop_destroy(loop);
    CHECK(value(2)==0&&value(3)==0);FreeLibrary(module);return 0;
}
