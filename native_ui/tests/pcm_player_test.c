/* SPDX-License-Identifier: MIT */
#define T98_PCM_TEST
#include "../src/pcm_player.c"
#include <stdio.h>

typedef struct { WAVEHDR *header; DWORD position; int paused; } FakeDevice;
static FakeDevice devices[32];
static unsigned device_count;
static FakeDevice *get(HWAVEOUT handle) {return devices+(uintptr_t)handle;}
#define REQUIRE(x) do {if (!(x)) {fprintf(stderr,"Failed at line %d: %s\n",__LINE__,#x);return 1;}} while(0)

MMRESULT test_open(LPHWAVEOUT out,UINT id,LPCWAVEFORMATEX format,DWORD_PTR cb,DWORD_PTR instance,DWORD flags) {
    (void)cb;(void)instance;(void)flags;
    if (id==99) return MMSYSERR_BADDEVICEID;
    if (format->nChannels!=1 || format->wBitsPerSample!=16) return WAVERR_BADFORMAT;
    *out=(HWAVEOUT)(uintptr_t)++device_count;return 0;
}
MMRESULT test_close(HWAVEOUT h) {(void)h;return 0;}
MMRESULT test_reset(HWAVEOUT h) {
    if (get(h)->header) get(h)->header->dwFlags|=WHDR_DONE;
    get(h)->position=0;get(h)->paused=0;return 0;
}
MMRESULT test_prepare(HWAVEOUT h,LPWAVEHDR header,UINT size) {(void)h;(void)size;header->dwFlags=WHDR_PREPARED;return 0;}
MMRESULT test_unprepare(HWAVEOUT h,LPWAVEHDR header,UINT size) {(void)size;header->dwFlags=0;get(h)->header=NULL;return 0;}
MMRESULT test_write(HWAVEOUT h,LPWAVEHDR header,UINT size) {(void)size;get(h)->header=header;return 0;}
MMRESULT test_pause(HWAVEOUT h) {get(h)->paused=1;return 0;}
MMRESULT test_restart(HWAVEOUT h) {get(h)->paused=0;return 0;}
MMRESULT test_position(HWAVEOUT h,LPMMTIME time,UINT size) {(void)size;time->wType=TIME_SAMPLES;time->u.sample=get(h)->position;return 0;}

int main(void) {
    int16_t pcm[1000];unsigned i;
    T98PcmPlayer *p=t98_pcm_create();
    REQUIRE(p);
    for (i=0;i<1000;++i) pcm[i]=(int16_t)(i+1);
    REQUIRE(!t98_pcm_load(p,pcm,1000,8000));
    REQUIRE(!t98_pcm_play(p) && t98_pcm_status(p).playing);
    get(p->device)->position=80;
    REQUIRE(t98_pcm_status(p).position==80);
    REQUIRE(!t98_pcm_pause(p) && t98_pcm_status(p).paused && get(p->device)->paused);
    REQUIRE(!t98_pcm_seek(p,400) && t98_pcm_status(p).position==400);
    REQUIRE(t98_pcm_status(p).paused && get(p->device)->paused);
    REQUIRE(*(int16_t *)get(p->device)->header->lpData==401);
    REQUIRE(!t98_pcm_play(p) && !get(p->device)->paused);
    get(p->device)->position=30;
    REQUIRE(!t98_pcm_volume(p,2) && t98_pcm_status(p).position==430);
    REQUIRE(*(int16_t *)get(p->device)->header->lpData==862);
    REQUIRE(t98_pcm_device(p,99)==MMSYSERR_BADDEVICEID && t98_pcm_status(p).playing);
    REQUIRE(!t98_pcm_device(p,1) && t98_pcm_status(p).position==430);
    REQUIRE(!t98_pcm_seek(p,UINT64_MAX) && t98_pcm_status(p).position==1000);
    REQUIRE(!t98_pcm_status(p).playing);
    REQUIRE(!t98_pcm_play(p) && t98_pcm_status(p).position==0);
    get(p->device)->header->dwFlags|=WHDR_DONE;
    REQUIRE(!t98_pcm_status(p).playing && t98_pcm_status(p).position==1000);
    REQUIRE(!t98_pcm_play(p) && t98_pcm_status(p).position==0);
    REQUIRE(t98_pcm_load(p,pcm,UINT32_MAX,8000)==MMSYSERR_INVALPARAM);
    REQUIRE(!t98_pcm_stop(p) && t98_pcm_status(p).position==0);
    REQUIRE(!t98_pcm_status(p).playing && !t98_pcm_status(p).paused);
    REQUIRE(t98_pcm_volume(p,NAN)==MMSYSERR_INVALPARAM);
    t98_pcm_destroy(p);
    puts("PCM player state/seek/volume/device/failure checks passed (no audio device opened)");
    return 0;
}
