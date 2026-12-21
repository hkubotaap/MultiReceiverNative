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
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
static void whitespace(JsonTokens* c){while(c->at<c->length){char ch=c->data[c->at];if(ch!=' '&&ch!='\t'&&ch!='\n'&&ch!='\r')break;++c->at;}}
static int hex(unsigned char ch){return (ch>='0'&&ch<='9')||(ch>='a'&&ch<='f')||(ch>='A'&&ch<='F');}
static size_t token(JsonTokens* c,int kind,size_t start){
    size_t n=c->count;
    if(n==c->capacity){
        size_t capacity=c->capacity?c->capacity*2:32;JsonToken* next;
        if(capacity<c->capacity||capacity>SIZE_MAX/sizeof(JsonToken)){c->error=2;return SIZE_MAX;}
        next=realloc(c->tokens,capacity*sizeof(JsonToken));if(!next){c->error=2;return SIZE_MAX;}
        c->tokens=next;c->capacity=capacity;
    }
    memset(c->tokens+n,0,sizeof(JsonToken));c->tokens[n].kind=kind;c->tokens[n].start=start;++c->count;return n;
}
static int string(JsonTokens* c){
    size_t n;if(c->at>=c->length||c->data[c->at]!='"')return 0;
    ++c->at;n=token(c,JT_STRING,c->at);if(n==SIZE_MAX)return 0;
    while(c->at<c->length){
        unsigned char ch=(unsigned char)c->data[c->at++];
        if(ch=='"'){c->tokens[n].end=c->at-1;c->tokens[n].next=c->count;return 1;}
        if(ch<32)return 0;
        if(ch=='\\'){
            size_t i;if(c->at==c->length)return 0;ch=(unsigned char)c->data[c->at++];
            if(ch=='u'){
                if(c->length-c->at<4)return 0;
                for(i=0;i<4;++i)if(!hex((unsigned char)c->data[c->at+i]))return 0;c->at+=4;
            }else if(ch!='"'&&ch!='\\'&&ch!='/'&&ch!='b'&&ch!='f'&&ch!='n'&&ch!='r'&&ch!='t')return 0;
        }
    }return 0;
}
static int literal(JsonTokens* c,const char* text,int kind){
    size_t size=strlen(text),n;
    if(c->length-c->at<size||memcmp(c->data+c->at,text,size))return 0;
    n=token(c,kind,c->at);if(n==SIZE_MAX)return 0;c->at+=size;
    c->tokens[n].end=c->at;c->tokens[n].next=c->count;return 1;
}
static int number(JsonTokens* c){
    size_t start=c->at,n;int floating=0;
    if(c->data[c->at]=='-')++c->at;if(c->at==c->length)return 0;
    if(c->data[c->at]=='0')++c->at;
    else{if(c->data[c->at]<'1'||c->data[c->at]>'9')return 0;
        while(c->at<c->length&&c->data[c->at]>='0'&&c->data[c->at]<='9')++c->at;}
    if(c->at<c->length&&c->data[c->at]=='.'){
        size_t first=++c->at;floating=1;
        while(c->at<c->length&&c->data[c->at]>='0'&&c->data[c->at]<='9')++c->at;if(c->at==first)return 0;
    }
    if(c->at<c->length&&(c->data[c->at]=='e'||c->data[c->at]=='E')){
        size_t first;floating=1;++c->at;
        if(c->at<c->length&&(c->data[c->at]=='+'||c->data[c->at]=='-'))++c->at;first=c->at;
        while(c->at<c->length&&c->data[c->at]>='0'&&c->data[c->at]<='9')++c->at;if(c->at==first)return 0;
    }
    n=token(c,floating?JT_FLOAT:JT_INTEGER,start);if(n==SIZE_MAX)return 0;
    c->tokens[n].end=c->at;c->tokens[n].next=c->count;return 1;
}
static int value(JsonTokens* c,unsigned depth){
    char ch;size_t n;
    if(depth>256){c->error=3;return 0;}whitespace(c);if(c->at==c->length)return 0;ch=c->data[c->at];
    if(ch=='"')return string(c);
    if(ch=='{'||ch=='['){
        int object=ch=='{';char closing=object?'}':']';
        n=token(c,object?JT_OBJECT:JT_ARRAY,c->at++);if(n==SIZE_MAX)return 0;whitespace(c);
        if(c->at<c->length&&c->data[c->at]==closing){++c->at;}
        else for(;;){
            if(object){
                if(!string(c))return 0;++c->tokens[n].children;whitespace(c);
                if(c->at==c->length||c->data[c->at++]!=':')return 0;
            }
            if(!value(c,depth+1))return 0;++c->tokens[n].children;whitespace(c);
            if(c->at==c->length)return 0;ch=c->data[c->at++];
            if(ch==closing)break;if(ch!=',')return 0;whitespace(c);
        }
        c->tokens[n].end=c->at;c->tokens[n].next=c->count;return 1;
    }
    if(ch=='t')return literal(c,"true",JT_TRUE);
    if(ch=='f')return literal(c,"false",JT_FALSE);
    if(ch=='n')return literal(c,"null",JT_NULL);
    if(ch=='N')return literal(c,"NaN",JT_NAN);
    if(ch=='I')return literal(c,"Infinity",JT_INF);
    if(ch=='-'&&c->at+1<c->length&&c->data[c->at+1]=='I')return literal(c,"-Infinity",JT_NEGINF);
    return number(c);
}
int receiver_json_tokenize(JsonTokens* c,const char* data,size_t size){
    memset(c,0,sizeof(*c));c->data=data;c->length=size;
    if(!value(c,0))return c->error?c->error:1;
    whitespace(c);return c->at==c->length?0:1;
}
void receiver_json_tokens_free(JsonTokens* c){free(c->tokens);c->tokens=0;c->count=c->capacity=0;}
