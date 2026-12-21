/* SPDX-License-Identifier: MIT
 * Buffer, gain, seek and progressive playback for the existing recording UI.
 * PortAudio is loaded from the same DLL used by sounddevice, preserving its
 * device indices and host APIs. No Python callback runs on the audio thread. */
#include <windows.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

#define EXPORT __declspec(dllexport)
#define INVALID (-20000)
typedef struct {double input,current,output;} PaTime;
typedef int PaCallback(const void*,void*,unsigned long,const PaTime*,unsigned long,void*);
typedef struct {int device,channels;unsigned long format;double latency;void* extra;} PaParameters;
typedef struct {
    int version;const char* name;int host,inputs,outputs;
    double low_input,low_output,high_input,high_output,rate;
} PaDevice;
typedef struct {
    uint64_t position,length,filled,token;
    unsigned rate;int playing,finished,streaming;
    double first_callback,first_audio;
} AudioStatus;
typedef struct {
    HMODULE module;
    int initialized;
    int (*initialize)(void);
    int (*terminate)(void);
    int (*default_output)(void);
    const PaDevice* (*device_info)(int);
    const char* (*error)(int);
    int (*open)(void**,const PaParameters*,const PaParameters*,double,unsigned long,unsigned long,PaCallback*,void*);
    int (*start)(void*);
    int (*stop)(void*);
    int (*abort)(void*);
    int (*close)(void*);
    int (*active)(void*);
    CRITICAL_SECTION lock;
    void* stream;
    int16_t* pcm;
    uint64_t capacity;
    AudioStatus status;
    double volume;
} LibraryAudio;

static double clock_seconds(void){LARGE_INTEGER now,freq;QueryPerformanceCounter(&now);QueryPerformanceFrequency(&freq);return (double)now.QuadPart/freq.QuadPart;}

EXPORT unsigned library_audio_abi(void){return 1;}

EXPORT int library_audio_callback(const void* in,void* out,unsigned long frames,const PaTime* time,unsigned long flags,void* context){
    LibraryAudio* c=(LibraryAudio*)context;int16_t* output=(int16_t*)out;
    uint64_t available,n,i;int result=0;float gain;
    (void)in;(void)time;(void)flags;
    if(!c||!out)return 2;
    EnterCriticalSection(&c->lock);
    if(!c->status.first_callback)c->status.first_callback=clock_seconds();
    available=c->status.filled>c->status.position?c->status.filled-c->status.position:0;
    n=available<frames?available:frames;gain=(float)c->volume;
    for(i=0;i<n;++i){
        float value=c->pcm[c->status.position+i]*gain;
        output[i]=(int16_t)(value>32767.f?32767.f:value<-32768.f?-32768.f:value);
        if(output[i]&&!c->status.first_audio)c->status.first_audio=clock_seconds();
    }
    c->status.position+=n;
    if(n<frames){memset(output+n,0,(size_t)(frames-n)*2);
        if(c->status.position>=c->status.length&&!c->status.streaming){c->status.playing=0;c->status.finished=1;result=1;}}
    LeaveCriticalSection(&c->lock);return result;
}

static void close_stream(LibraryAudio* c){
    if(c->stream){c->abort(c->stream);c->close(c->stream);c->stream=NULL;}
}

EXPORT void library_audio_destroy(LibraryAudio* c){
    if(!c)return;
    close_stream(c);
    if(c->initialized)c->terminate();
    if(c->module)FreeLibrary(c->module);
    DeleteCriticalSection(&c->lock);free(c->pcm);free(c);
}

EXPORT LibraryAudio* library_audio_create(const wchar_t* dll){
    LibraryAudio* c;
    if(!dll)return NULL;
    c=(LibraryAudio*)calloc(1,sizeof(*c));if(!c)return NULL;
    InitializeCriticalSection(&c->lock);c->volume=1.;c->module=LoadLibraryW(dll);
    if(!c->module){library_audio_destroy(c);return NULL;}
#define LOAD(member,name) *(FARPROC*)&c->member=GetProcAddress(c->module,name);if(!c->member){library_audio_destroy(c);return NULL;}
    LOAD(initialize,"Pa_Initialize");LOAD(terminate,"Pa_Terminate");LOAD(default_output,"Pa_GetDefaultOutputDevice");
    LOAD(device_info,"Pa_GetDeviceInfo");LOAD(error,"Pa_GetErrorText");LOAD(open,"Pa_OpenStream");
    LOAD(start,"Pa_StartStream");LOAD(stop,"Pa_StopStream");LOAD(abort,"Pa_AbortStream");LOAD(close,"Pa_CloseStream");LOAD(active,"Pa_IsStreamActive");
#undef LOAD
    if(c->initialize()){library_audio_destroy(c);return NULL;}
    c->initialized=1;return c;
}

EXPORT const char* library_audio_error(LibraryAudio* c,int error){
    return error==INVALID?"Invalid native audio buffer or stream":c&&c->error?c->error(error):"Native audio unavailable";
}

EXPORT int library_audio_status(LibraryAudio* c,AudioStatus* out){
    if(!c||!out)return INVALID;
    EnterCriticalSection(&c->lock);*out=c->status;LeaveCriticalSection(&c->lock);return 0;
}

EXPORT int library_audio_load(LibraryAudio* c,const int16_t* pcm,uint64_t filled,uint64_t length,unsigned rate,int streaming){
    int16_t* replacement;uint64_t token;
    if(!c||!length||length>SIZE_MAX/2||filled>length||(filled&&!pcm)||rate<1000||rate>192000)return INVALID;
    replacement=(int16_t*)malloc((size_t)length*2);if(!replacement)return INVALID;
    if(filled)memcpy(replacement,pcm,(size_t)filled*2);
    close_stream(c);
    EnterCriticalSection(&c->lock);token=c->status.token+1;
    free(c->pcm);c->pcm=replacement;c->capacity=length;
    memset(&c->status,0,sizeof(c->status));c->status.length=length;c->status.filled=filled;
    c->status.rate=rate;c->status.streaming=!!streaming;c->status.token=token;
    LeaveCriticalSection(&c->lock);return 0;
}

EXPORT int library_audio_append(LibraryAudio* c,const int16_t* pcm,uint64_t count,uint64_t token){
    uint64_t available;
    if(!c||(count&&!pcm))return INVALID;
    EnterCriticalSection(&c->lock);
    if(token==c->status.token){
        available=c->capacity-c->status.filled;if(count>available)count=available;
        if(count)memcpy(c->pcm+c->status.filled,pcm,(size_t)count*2);
        c->status.filled+=count;
    }
    LeaveCriticalSection(&c->lock);return 0;
}

EXPORT int library_audio_finish(LibraryAudio* c,uint64_t token){
    if(!c)return INVALID;
    EnterCriticalSection(&c->lock);
    if(token==c->status.token){c->status.streaming=0;c->status.length=c->status.filled;}
    LeaveCriticalSection(&c->lock);return 0;
}

EXPORT int library_audio_volume(LibraryAudio* c,double volume){
    if(!c||!isfinite(volume)||volume<0||volume>4)return INVALID;
    EnterCriticalSection(&c->lock);c->volume=volume;LeaveCriticalSection(&c->lock);return 0;
}

EXPORT int library_audio_seek(LibraryAudio* c,uint64_t position){
    uint64_t maximum;
    if(!c)return INVALID;
    EnterCriticalSection(&c->lock);
    maximum=c->status.filled?c->status.filled-1:0;
    c->status.position=position>maximum?maximum:position;
    LeaveCriticalSection(&c->lock);return 0;
}

EXPORT int library_audio_pause(LibraryAudio* c){
    int result=0;
    if(!c)return INVALID;
    if(c->stream&&c->active(c->stream)>0)result=c->stop(c->stream);
    EnterCriticalSection(&c->lock);c->status.playing=0;LeaveCriticalSection(&c->lock);return result;
}

EXPORT int library_audio_stop(LibraryAudio* c){
    if(!c)return INVALID;
    if(c->stream&&c->active(c->stream)>0)c->abort(c->stream);
    EnterCriticalSection(&c->lock);c->status.playing=0;c->status.finished=0;c->status.position=0;++c->status.token;
    LeaveCriticalSection(&c->lock);return 0;
}

EXPORT int library_audio_play(LibraryAudio* c,int device,int restart,double latency,unsigned long flags){
    PaParameters output;const PaDevice* info;int result;
    if(!c||!c->pcm)return INVALID;
    EnterCriticalSection(&c->lock);
    if(restart||c->status.position>=c->status.length)c->status.position=0;
    LeaveCriticalSection(&c->lock);
    if(c->stream&&c->status.finished)close_stream(c);
    if(!c->stream){
        if(device<0)device=c->default_output();
        info=c->device_info(device);if(!info||info->outputs<1)return INVALID;
        memset(&output,0,sizeof(output));output.device=device;output.channels=1;output.format=8;
        output.latency=latency==-2.?info->low_output:latency<0?info->high_output:latency;
        result=c->open(&c->stream,NULL,&output,c->status.rate,0,flags,library_audio_callback,c);
        if(result){c->stream=NULL;return result;}
    }
    if(c->active(c->stream)>0)return 0;
    EnterCriticalSection(&c->lock);c->status.playing=1;c->status.finished=0;LeaveCriticalSection(&c->lock);
    result=c->start(c->stream);
    if(result){EnterCriticalSection(&c->lock);c->status.playing=0;LeaveCriticalSection(&c->lock);}
    return result;
}
