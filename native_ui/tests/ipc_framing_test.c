/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "ipc_framing.h"
#define CHECK(x) do{if(!(x)){fprintf(stderr,"line %d: %s\n",__LINE__,#x);return 1;}}while(0)
int main(void){
    void* c=ipc_framing_create(8);const uint8_t *wire;const uint64_t* positions;uint64_t count,complete;
    const uint8_t data[]={0,0,0,0,0,0,0,3,'a','b','c',0,0,0,9};
    CHECK(c&&ipc_framing_abi()==1);
    CHECK(!ipc_framing_feed(c,data,2,&wire,&positions,&count,&complete)&&count==0);
    CHECK(ipc_framing_feed(c,data+2,sizeof(data)-2,&wire,&positions,&count,&complete)==1);
    CHECK(count==2&&complete==11&&positions[0]==4&&positions[1]==0&&positions[2]==8&&positions[3]==3);
    CHECK(!memcmp(wire+positions[2],"abc",3));
    ipc_framing_commit(c);
    CHECK(ipc_framing_feed(c,0,0,&wire,&positions,&count,&complete)==1&&count==0);
    CHECK(ipc_framing_storage(c)<65536);ipc_framing_destroy(c);
    c=ipc_framing_create(8);
    CHECK(!ipc_framing_feed(c,data,7,&wire,&positions,&count,&complete)&&count==1);
    ipc_framing_commit(c);
    CHECK(!ipc_framing_feed(c,data+7,4,&wire,&positions,&count,&complete)&&count==1&&positions[1]==3);
    CHECK(!memcmp(wire+positions[0],"abc",3));ipc_framing_destroy(c);return 0;
}
