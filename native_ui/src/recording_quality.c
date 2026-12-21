/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Selective JSON reader for the ordinary recording player's quality schema.
 * Validate all values, but retain only Q_F/type, Q_RICH parity/mode and Q_SACCH Q_CRC.
 * No Python runtime, JSON DOM, or per-row allocation is needed. */
#define RECORDING_IO_EXPORTS
#include "recording_io.h"
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

enum Target {Q_IGNORE,Q_TYPE,Q_F,Q_RICH,Q_SACCH,Q_PARITY,Q_MODE,Q_CRC};
enum Context {Q_OTHER,Q_ROOT,Q_RICH_OBJECT,Q_SACCH_OBJECT};
typedef struct {unsigned length;char ascii[8];} Text;
typedef struct {int truth,object,header;unsigned equals;} Atom;
typedef struct {int target,context,object,nonempty,pending;} Frame;
typedef struct {
    Frame stack[1001];unsigned depth;
    int root_object,header,frame,bad_rich,bad_sacch,parity,crc;
    unsigned mode;
} Quality;
typedef struct {const char* p;const char* end;Quality* row;} Parser;

static int text_is(const Text* text,const char* literal){
    size_t n=strlen(literal);return text->length==n&&n<=sizeof(text->ascii)&&!memcmp(text->ascii,literal,n);
}
static void append(Text* text,unsigned char ch){if(text){if(text->length<8)text->ascii[text->length]=(char)ch;++text->length;}}
static int take(Quality* row){
    Frame* parent;int target;if(!row->depth)return Q_IGNORE;
    parent=&row->stack[row->depth-1];parent->nonempty=1;target=parent->pending;parent->pending=Q_IGNORE;return target;
}
static void assign(Quality* row,int target,Atom a){
    switch(target){
    case Q_TYPE:row->header=a.header;break;
    case Q_F:row->frame=!!(a.equals&2);break;
    case Q_RICH:row->bad_rich=!a.object&&a.truth;if(!a.object){row->parity=0;row->mode=0;}break;
    case Q_SACCH:row->bad_sacch=!a.object&&a.truth;if(!a.object)row->crc=0;break;
    case Q_PARITY:row->parity=a.truth;break;
    case Q_MODE:row->mode=a.equals;break;
    case Q_CRC:row->crc=a.truth;break;
    default:break;
    }
}
static void scalar(Quality* row,Atom a){assign(row,take(row),a);}
static void number(Quality* row,double value){
    Atom a={0};unsigned i;a.truth=value!=0.;for(i=0;i<4;++i)if(value==i)a.equals|=1u<<i;scalar(row,a);
}
static void key(Quality* row,const Text* text){
    Frame* top=&row->stack[row->depth-1];top->nonempty=1;
    if(top->context==Q_ROOT)top->pending=text_is(text,"type")?Q_TYPE:text_is(text,"F")?Q_F:text_is(text,"rich")?Q_RICH:text_is(text,"sacch")?Q_SACCH:Q_IGNORE;
    else if(top->context==Q_RICH_OBJECT)top->pending=text_is(text,"parityOK")?Q_PARITY:text_is(text,"M")?Q_MODE:Q_IGNORE;
    else if(top->context==Q_SACCH_OBJECT)top->pending=text_is(text,"crcOK")?Q_CRC:Q_IGNORE;
}
static void begin(Quality* row,int object){
    int root=!row->depth,target=take(row),context=Q_OTHER;Frame* frame;
    if(root)row->root_object=object;
    if(object){
        if(root)context=Q_ROOT;
        else if(target==Q_RICH){context=Q_RICH_OBJECT;row->parity=0;row->mode=0;}
        else if(target==Q_SACCH){context=Q_SACCH_OBJECT;row->crc=0;}
    }
    frame=&row->stack[row->depth++];frame->target=target;frame->context=context;frame->object=object;frame->nonempty=0;frame->pending=Q_IGNORE;
}
static void end(Quality* row){Frame top=row->stack[--row->depth];Atom a={0};a.object=top.object;a.truth=top.nonempty;assign(row,top.target,a);}
static void whitespace(Parser* s){while(s->p<s->end&&(*s->p==' '||*s->p=='\t'||*s->p=='\r'||*s->p=='\n'))++s->p;}
static int literal(Parser* s,const char* text,size_t n){if((size_t)(s->end-s->p)<n||memcmp(s->p,text,n))return 0;s->p+=n;return 1;}
static int string(Parser* s,Text* out){
    if(s->p==s->end||*s->p++!='"')return 0;if(out)out->length=0;
    while(s->p<s->end){
        unsigned char ch=(unsigned char)*s->p++;
        if(ch=='"')return 1;if(ch<32)return 0;
        if(ch=='\\'){
            if(s->p==s->end)return 0;ch=(unsigned char)*s->p++;
            if(ch=='u'){
                unsigned code=0,i;
                for(i=0;i<4;++i){
                    unsigned digit,n;if(s->p==s->end)return 0;digit=(unsigned char)*s->p++;
                    if(digit>='0'&&digit<='9')n=digit-'0';else if(digit>='a'&&digit<='f')n=digit-'a'+10;
                    else if(digit>='A'&&digit<='F')n=digit-'A'+10;else return 0;code=code*16+n;
                }
                /* Only ASCII schema keys and "header" require full equality.
                 * Other code units remain truthy, including Python's accepted
                 * lone surrogate escapes. They cannot match an ASCII key. */
                ch=code<128?(unsigned char)code:0xff;
            }else if(ch=='b')ch=8;else if(ch=='f')ch=12;else if(ch=='n')ch=10;else if(ch=='r')ch=13;else if(ch=='t')ch=9;
            else if(ch!='"'&&ch!='\\'&&ch!='/')return 0;
        }
        append(out,ch);
    }
    return 0;
}
static int value(Parser* s,unsigned depth,int emit){
    Quality* row=s->row;int use,result=0;
    if(depth>1000)return 0;whitespace(s);if(s->p==s->end)return 0;
    use=emit&&(!row->depth||row->stack[row->depth-1].pending!=Q_IGNORE);
    if(*s->p=='{'||*s->p=='['){
        int object=*s->p++=='{';char close=object?'}':']';
        if(use)begin(row,object);whitespace(s);
        if(s->p<s->end&&*s->p==close){++s->p;result=1;}
        else while(s->p<s->end){
            if(object){
                Text text={0};int wanted=use&&row->stack[row->depth-1].context!=Q_OTHER;
                if(!string(s,wanted?&text:0))return 0;if(use)key(row,&text);
                whitespace(s);if(s->p==s->end||*s->p++!=':')return 0;
            }
            if(!value(s,depth+1,use))return 0;whitespace(s);if(s->p==s->end)return 0;
            if(*s->p==close){++s->p;result=1;break;}if(*s->p++!=',')return 0;whitespace(s);
        }
        if(result&&use)end(row);
    }else if(*s->p=='"'){
        Text text={0};result=string(s,use?&text:0);
        if(result&&use){Atom a={0};a.truth=!!text.length;a.header=text_is(&text,"header");scalar(row,a);}
    }else if(*s->p=='t'){result=literal(s,"true",4);if(result&&use)number(row,1.);}
    else if(*s->p=='f'){result=literal(s,"false",5);if(result&&use)number(row,0.);}
    else if(*s->p=='n'){result=literal(s,"null",4);if(result&&use){Atom a={0};scalar(row,a);}}
    else if(*s->p=='N'||*s->p=='I'||(*s->p=='-'&&s->p+1<s->end&&s->p[1]=='I')){
        double n;if(*s->p=='N'){result=literal(s,"NaN",3);n=NAN;}
        else{int negative=*s->p=='-';if(negative)++s->p;result=literal(s,"Infinity",8);n=negative?-INFINITY:INFINITY;}
        if(result&&use)number(row,n);
    }else{
        const char* start=s->p;if(*s->p=='-')++s->p;if(s->p==s->end)return 0;
        if(*s->p=='0')++s->p;else{if(*s->p<'1'||*s->p>'9')return 0;while(s->p<s->end&&*s->p>='0'&&*s->p<='9')++s->p;}
        if(s->p<s->end&&*s->p=='.'){const char* first=++s->p;while(s->p<s->end&&*s->p>='0'&&*s->p<='9')++s->p;if(s->p==first)return 0;}
        if(s->p<s->end&&(*s->p=='e'||*s->p=='E')){const char* first;++s->p;if(s->p<s->end&&(*s->p=='+'||*s->p=='-'))++s->p;first=s->p;while(s->p<s->end&&*s->p>='0'&&*s->p<='9')++s->p;if(s->p==first)return 0;}
        result=1;if(use)number(row,strtod(start,0));
    }
    if(result&&emit&&!use){Atom a={0};scalar(row,a);}return result;
}
int recording_io_quality(const wchar_t* path,uint64_t frames,uint8_t* output,uint64_t capacity,uint64_t* known){
    FILE* file=0;char* text=0;const char *cursor,*finish;long long size;uint64_t count=0;
    Quality row;int result=0;
    if(!path||!output||!known||frames>UINT64_MAX/2||capacity<frames*2)return -1;*known=0;
    file=_wfopen(path,L"rb");if(!file)return 0;
    if(_fseeki64(file,0,SEEK_END)||(size=_ftelli64(file))<=0||size>INT_MAX||_fseeki64(file,0,SEEK_SET))goto done;
    text=(char*)malloc((size_t)size+1);if(!text){result=-1;goto done;}
    if(fread(text,1,(size_t)size,file)!=(size_t)size)goto done;text[size]=0;
    if(!MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,text,(int)size,0,0))goto done;
    cursor=text;finish=text+size;if(size>=3&&!memcmp(text,"\xef\xbb\xbf",3))cursor+=3;
    while(cursor<finish){
        const char *first=cursor,*last;Parser parser;int v1=1,v2=1;
        while(cursor<finish&&*cursor!='\r'&&*cursor!='\n')++cursor;last=cursor;if(cursor<finish)++cursor;
        row.depth=0;row.root_object=row.header=row.frame=row.bad_rich=row.bad_sacch=row.parity=row.crc=0;row.mode=0;
        parser.p=first;parser.end=last;parser.row=&row;
        if(!value(&parser,0,1))continue;whitespace(&parser);if(parser.p!=last)continue;
        if(!row.root_object)goto done;if(row.header||!row.frame)continue;
        if(count>=frames||row.bad_rich||row.bad_sacch)goto done;
        if(row.parity){v1=!!(row.mode&12);v2=!!(row.mode&10);}
        output[count*2]=(uint8_t)row.crc;output[count*2+1]=(v1?3:0)|(v2?12:0);++count;
    }
    *known=count;
done:
    if(file)fclose(file);free(text);return result;
}
