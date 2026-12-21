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
#include "live_writer.h"
#define CHECK(x) do{if(!(x)){fprintf(stderr,"line %d: %s\n",__LINE__,#x);return 1;}}while(0)
int wmain(int argc,wchar_t** argv){
    HMODULE module;void (*reset)(void);void (*configure)(int,int,int);uint32_t (*value)(unsigned);
    void* writer;int error;uint8_t bytes[4]={1,0,2,0};
    CHECK(argc==2);module=LoadLibraryW(argv[1]);CHECK(module);
    *(FARPROC*)&reset=GetProcAddress(module,"test_reset");
    *(FARPROC*)&configure=GetProcAddress(module,"test_configure");
    *(FARPROC*)&value=GetProcAddress(module,"test_value");CHECK(reset&&configure&&value);
    reset();writer=library_audio_writer_create(argv[1],2,.125,2,256,&error);
    CHECK(writer&&!error&&value(0)==1&&value(1)==1&&value(6)==2&&value(9)==256&&value(11)==125000);
    CHECK(!library_audio_writer_write(writer,bytes,4)&&value(4)==2);
    CHECK(library_audio_writer_write(writer,bytes,3)==-20000&&value(2)==1);
    configure(0,0,-9980);CHECK(library_audio_writer_write(writer,bytes,4)==-9980);
    configure(0,0,-9999);CHECK(library_audio_writer_write(writer,bytes,4)==-9999);
    library_audio_writer_destroy(writer);CHECK(value(3)==1);
    reset();configure(-9999,0,0);CHECK(!library_audio_writer_create(argv[1],2,.1,0,0,&error)&&error==-9999&&value(3)==0);
    reset();configure(0,-9997,0);CHECK(!library_audio_writer_create(argv[1],2,.1,0,0,&error)&&error==-9997&&value(3)==1);
    reset();writer=library_audio_writer_create(argv[1],2,.1,0,0,&error);CHECK(writer);
    library_audio_writer_destroy(writer);CHECK(value(3)==1);
    {void* event=library_audio_retry_create();CHECK(event);
        CHECK(!library_audio_retry_wait(event,0));CHECK(!library_audio_retry_signal(event));
        CHECK(library_audio_retry_wait(event,0)==1);CHECK(!library_audio_retry_reset(event));
        CHECK(!library_audio_retry_wait(event,1));library_audio_retry_destroy(event);}
    CHECK(library_audio_retry_wait(0,0)==-1);
    {LiveWriteState state={0},before;uint32_t action=99;double until=98.;
        CHECK(library_audio_write_state_size()==sizeof(state));
        CHECK(!library_audio_write_transition(&state,1,0,0,2,10.,1.,&action,&until));
        CHECK(state.opens==1&&!action&&!until);
        CHECK(!library_audio_write_transition(&state,3,28800,1,2,10.,1.,&action,&until));
        CHECK(state.writes==1&&state.bytes==28800&&state.streak==1&&action==3&&until==10.3);
        CHECK(!library_audio_write_transition(&state,3,320,1,2,11.,1.,&action,&until));
        CHECK(state.underflows==2&&!state.streak&&action==7);
        CHECK(!library_audio_write_transition(&state,2,0,0,2,12.,1.,&action,&until));
        CHECK(state.failures==1&&action==12);
        state.writes=UINT64_MAX;before=state;action=99;until=98.;
        CHECK(library_audio_write_transition(&state,3,320,0,2,12.,1.,&action,&until)==-1);
        CHECK(!memcmp(&state,&before,sizeof(state))&&action==99&&until==98.);}

    library_audio_writer_destroy(0);FreeLibrary(module);return 0;
}
