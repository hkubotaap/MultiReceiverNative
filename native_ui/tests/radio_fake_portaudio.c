/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Radio bench integration fixture. Does not open audio hardware. */
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define API __declspec(dllexport)
typedef struct {int version;const char* name;int host,inputs,outputs;double li,lo,hi,ho,rate;} Device;
typedef struct {int version,type;const char* name;int count,input,output;} Host;
typedef struct {int device,channels;unsigned long format;double latency;void* extra;} Params;
typedef int Callback(const void*,void*,unsigned long,const void*,unsigned long,void*);
typedef struct {Callback* cb;void* ctx;int output,channels,active;double rate;} Stream;
static const Device devices[]={
 {1,"ReSpeaker USB Mic Array",0,6,0,.01,.01,.1,.1,48000},
 {1,"Speakers (Realtek(R) Audio)",0,0,2,.01,.01,.1,.1,48000},
 {1,"USB Audio",0,0,2,.01,.01,.1,.1,44100},
 {1,"Speakers (Realtek(R) Audio)",1,0,2,.01,.01,.1,.1,48000},
 {1,"Sound Mapper",0,0,2,.01,.01,.1,.1,48000},
 {1,"ReSpeaker USB Mic Array",1,6,0,.01,.01,.1,.1,48000},
 {1,"入力テスト",1,1,0,.01,.01,.1,.1,44100}};
static const Host hosts[]={{1,2,"MME",5,0,1},{1,13,"Windows WASAPI",2,5,3}};
static void log_event(const char* event){const char* path=getenv("RADIO_FAKE_LOG");FILE* f;if(!path)return;f=fopen(path,"ab");if(f){fprintf(f,"%s\n",event);fclose(f);}}
API int Pa_Initialize(void){const char* ms=getenv("RADIO_FAKE_INIT_MS");if(ms)Sleep(atoi(ms));return 0;}
API int Pa_Terminate(void){return 0;}
API int Pa_GetDeviceCount(void){return sizeof devices/sizeof devices[0];}
API const Device* Pa_GetDeviceInfo(int i){return i>=0&&i<Pa_GetDeviceCount()?&devices[i]:0;}
API const Host* Pa_GetHostApiInfo(int i){return i>=0&&i<2?&hosts[i]:0;}
API int Pa_GetDefaultInputDevice(void){return 0;}
API int Pa_GetDefaultOutputDevice(void){return 1;}
API const char* Pa_GetErrorText(int code){(void)code;return "fake device failure";}
API int Pa_OpenStream(void** result,const Params* in,const Params* out,double rate,unsigned long frames,unsigned long flags,Callback* cb,void* ctx){
 const Params* p=out?out:in;Stream* s;(void)frames;(void)flags;
 if(getenv("RADIO_FAKE_OPEN_FAIL"))return -9999;
 if(!p||!cb||p->device<0||p->device>=Pa_GetDeviceCount())return -9998;
 if(p->format!=(out?1ul:8ul)||p->latency!=.1)return -9998;
 s=calloc(1,sizeof *s);if(!s)return -9999;s->cb=cb;s->ctx=ctx;s->output=out!=0;s->channels=p->channels;s->rate=rate;*result=s;log_event("open");return 0;
}
API int Pa_StartStream(void* stream){Stream* s=stream;int i,r=0;float out[256];int16_t in[256*6];FILE* file=0;const char* path;
 if(getenv("RADIO_FAKE_START_FAIL"))return -9999;s->active=1;
 if(s->output){if(getenv("RADIO_FAKE_HOLD"))return 0;path=getenv("RADIO_FAKE_WAVE");if(path)file=fopen(path,"wb");
  for(i=0;i<6000&&!r;++i){r=s->cb(0,out,256,0,0,s->ctx);if(file)fwrite(out,sizeof(float),256,file);}if(file)fclose(file);s->active=0;
 }else{for(i=0;i<256*s->channels;++i)in[i]=(int16_t)((i%s->channels+1)*4096);s->cb(in,0,256,0,0,s->ctx);}return 0;
}
API int Pa_IsStreamActive(void* stream){return ((Stream*)stream)->active;}
API int Pa_AbortStream(void* stream){((Stream*)stream)->active=0;log_event("abort");return 0;}
API int Pa_CloseStream(void* stream){free(stream);log_event("close");return 0;}
