/* SPDX-License-Identifier: MIT
 * WinMM owns the queued header until reset/done. PCM and gain-adjusted storage
 * remain owned by this context for its entire queued lifetime. */
#include "pcm_player.h"
#include <windows.h>
#include <mmsystem.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#ifdef T98_PCM_TEST
#include "../tests/pcm_test_driver.h"
#endif

struct T98PcmPlayer {
    HWAVEOUT device;
    WAVEHDR header;
    int16_t *source,*scaled;
    uint64_t samples,base;
    unsigned rate,device_id;
    int queued,playing,paused;
    double volume;
};

static unsigned clear_queue(T98PcmPlayer *p) {
    unsigned result;
    if (!p->queued) return 0;
    result=waveOutReset(p->device);
    if (result) return result;
    result=waveOutUnprepareHeader(p->device,&p->header,sizeof(p->header));
    if (result) return result;
    p->queued=0;p->playing=0;p->paused=0;
    return 0;
}

T98PcmStatus t98_pcm_status(T98PcmPlayer *p) {
    T98PcmStatus status={0};
    MMTIME time;
    uint64_t offset=0;
    if (!p) return status;
    if (p->queued) {
        if (p->header.dwFlags&WHDR_DONE) {p->playing=0;p->paused=0;offset=p->samples-p->base;}
        else {
            memset(&time,0,sizeof(time));time.wType=TIME_SAMPLES;
            if (!waveOutGetPosition(p->device,&time,sizeof(time))) {
                if (time.wType==TIME_SAMPLES) offset=time.u.sample;
                else if (time.wType==TIME_BYTES) offset=time.u.cb/2;
                else if (time.wType==TIME_MS) offset=(uint64_t)time.u.ms*p->rate/1000;
            }
        }
    }
    status.position=p->base+offset;
    if (status.position>p->samples) status.position=p->samples;
    status.samples=p->samples;status.rate=p->rate;
    status.playing=p->playing;status.paused=p->paused;
    return status;
}

static unsigned open_device(unsigned id,unsigned rate,HWAVEOUT *out) {
    WAVEFORMATEX format;
    memset(&format,0,sizeof(format));
    format.wFormatTag=WAVE_FORMAT_PCM;format.nChannels=1;
    format.nSamplesPerSec=rate;format.wBitsPerSample=16;
    format.nBlockAlign=2;format.nAvgBytesPerSec=rate*2;
    return waveOutOpen(out,id,&format,0,0,CALLBACK_NULL);
}

static unsigned queue(T98PcmPlayer *p,int paused) {
    unsigned result;
    if (!p->samples || p->base>=p->samples) {p->playing=0;p->paused=0;return 0;}
    memset(&p->header,0,sizeof(p->header));
    p->header.lpData=(LPSTR)(p->scaled+p->base);
    p->header.dwBufferLength=(DWORD)((p->samples-p->base)*2);
    result=waveOutPrepareHeader(p->device,&p->header,sizeof(p->header));
    if (result) return result;
    p->queued=1;
    if (paused) result=waveOutPause(p->device);
    else result=waveOutRestart(p->device);
    if (!result) result=waveOutWrite(p->device,&p->header,sizeof(p->header));
    if (result) {clear_queue(p);return result;}
    p->playing=!paused;p->paused=paused;
    return 0;
}

static void scale(T98PcmPlayer *p) {
    uint64_t i;
    for (i=0;i<p->samples;++i) {
        double x=p->source[i]*p->volume;
        p->scaled[i]=(int16_t)(x>32767 ? 32767 : x<-32768 ? -32768 : x);
    }
}

T98PcmPlayer *t98_pcm_create(void) {
    T98PcmPlayer *p=(T98PcmPlayer *)calloc(1,sizeof(*p));
    if (p) {p->device_id=WAVE_MAPPER;p->volume=1.;}
    return p;
}

void t98_pcm_destroy(T98PcmPlayer *p) {
    if (!p) return;
    /* Keep storage alive if a broken driver refuses to release its header. */
    if (clear_queue(p)) return;
    if (p->device && waveOutClose(p->device)) return;
    free(p->source);free(p->scaled);free(p);
}

unsigned t98_pcm_load(T98PcmPlayer *p,const int16_t *pcm,uint64_t samples,unsigned rate) {
    int16_t *source,*scaled;
    HWAVEOUT device;
    unsigned result;
    if (!p || !pcm || !samples || samples>UINT32_MAX/2 || rate<1000 || rate>192000) return MMSYSERR_INVALPARAM;
    source=(int16_t *)malloc((size_t)samples*2);scaled=(int16_t *)malloc((size_t)samples*2);
    if (!source || !scaled) {free(source);free(scaled);return MMSYSERR_NOMEM;}
    memcpy(source,pcm,(size_t)samples*2);
    result=open_device(p->device_id,rate,&device);
    if (result) {free(source);free(scaled);return result;}
    result=clear_queue(p);
    if (!result && p->device) result=waveOutClose(p->device);
    if (result) {waveOutClose(device);free(source);free(scaled);return result;}
    free(p->source);free(p->scaled);
    p->source=source;p->scaled=scaled;p->samples=samples;p->rate=rate;
    p->device=device;p->base=0;p->playing=0;p->paused=0;
    scale(p);
    return 0;
}

unsigned t98_pcm_seek(T98PcmPlayer *p,uint64_t sample) {
    int playing,paused;
    unsigned result;
    T98PcmStatus before;
    if (!p || !p->device) return MMSYSERR_INVALPARAM;
    before=t98_pcm_status(p);playing=before.playing;paused=before.paused;
    result=clear_queue(p);
    if (result) return result;
    p->base=sample>p->samples ? p->samples : sample;
    return playing || paused ? queue(p,paused) : 0;
}

unsigned t98_pcm_play(T98PcmPlayer *p) {
    unsigned result;
    T98PcmStatus status;
    if (!p || !p->device) return MMSYSERR_INVALPARAM;
    status=t98_pcm_status(p);
    if (status.playing) return 0;
    if (status.paused) {
        result=waveOutRestart(p->device);
        if (!result) {p->playing=1;p->paused=0;}
        return result;
    }
    result=clear_queue(p);
    if (result) return result;
    if (status.position>=p->samples) p->base=0;
    return queue(p,0);
}

unsigned t98_pcm_pause(T98PcmPlayer *p) {
    unsigned result;
    if (!p || !p->device) return MMSYSERR_INVALPARAM;
    if (!t98_pcm_status(p).playing) return 0;
    result=waveOutPause(p->device);
    if (!result) {p->playing=0;p->paused=1;}
    return result;
}

unsigned t98_pcm_stop(T98PcmPlayer *p) {
    unsigned result;
    if (!p) return MMSYSERR_INVALPARAM;
    result=clear_queue(p);
    if (!result) p->base=0;
    return result;
}

unsigned t98_pcm_volume(T98PcmPlayer *p,double volume) {
    T98PcmStatus status;
    unsigned result;
    if (!p || !isfinite(volume) || volume<0 || volume>4) return MMSYSERR_INVALPARAM;
    if (p->volume==volume) return 0;
    status=t98_pcm_status(p);
    result=clear_queue(p);
    if (result) return result;
    p->volume=volume;p->base=status.position;scale(p);
    return status.playing || status.paused ? queue(p,status.paused) : 0;
}

unsigned t98_pcm_device(T98PcmPlayer *p,unsigned id) {
    HWAVEOUT device;
    T98PcmStatus status;
    unsigned result;
    if (!p) return MMSYSERR_INVALPARAM;
    if (p->device_id==id) return 0;
    if (!p->device) {p->device_id=id;return 0;}
    result=open_device(id,p->rate,&device);
    if (result) return result;
    status=t98_pcm_status(p);result=clear_queue(p);
    if (!result) result=waveOutClose(p->device);
    if (result) {waveOutClose(device);return result;}
    p->device=device;p->device_id=id;p->base=status.position;
    return status.playing || status.paused ? queue(p,status.paused) : 0;
}
