/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "json_tokens.h"
#include <stdio.h>
#include <string.h>
#define CHECK(x) do{if(!(x)){fprintf(stderr,"line %d: %s\n",__LINE__,#x);return 1;}}while(0)
int main(void){
    JsonTokens c;size_t i;char deep[603];
    const char* valid="{\"a\":[1,2.0,true,null],\"b\":{\"c\":\"\\uD83D\\uDE00\"}}";
    const char* bad[]={"","01","[1,]","{\"a\":1,}","true false","\"\\u00GG\"","\"\\u00x1\"","\"\\x00\"","[","{1:2}","+1",".2","1.","1e","--1","\"a\001b\""};
    CHECK(!receiver_json_tokenize(&c,valid,strlen(valid)));
    CHECK(c.tokens[0].kind==JT_OBJECT&&c.tokens[0].children==4&&c.tokens[0].next==c.count);
    CHECK(c.tokens[2].kind==JT_ARRAY&&c.tokens[2].children==4&&c.tokens[2].next==7);
    for(i=0;i<c.count;++i)CHECK(c.tokens[i].next>i&&c.tokens[i].next<=c.count&&c.tokens[i].end<=strlen(valid));
    receiver_json_tokens_free(&c);
    for(i=0;i<sizeof(bad)/sizeof(bad[0]);++i){CHECK(receiver_json_tokenize(&c,bad[i],strlen(bad[i]))==1);receiver_json_tokens_free(&c);}
    memset(deep,'[',300);deep[300]='0';memset(deep+301,']',300);deep[601]=0;
    CHECK(receiver_json_tokenize(&c,deep,601)==3);receiver_json_tokens_free(&c);
    CHECK(!receiver_json_tokenize(&c,"[NaN,Infinity,-Infinity,-0,1e-9]",strlen("[NaN,Infinity,-Infinity,-0,1e-9]")));receiver_json_tokens_free(&c);
    return 0;
}
