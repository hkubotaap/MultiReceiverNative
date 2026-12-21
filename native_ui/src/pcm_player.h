/* SPDX-License-Identifier: MIT */
#ifndef T98_PCM_PLAYER_H
#define T98_PCM_PLAYER_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef struct T98PcmPlayer T98PcmPlayer;
typedef struct {
    uint64_t position, samples;
    unsigned rate;
    int playing, paused;
} T98PcmStatus;
/* One UI thread owns each instance. Samples are copied by load().
 * Return values are WinMM MMRESULT codes, zero indicates success. */
T98PcmPlayer *t98_pcm_create(void);
void t98_pcm_destroy(T98PcmPlayer *player);
unsigned t98_pcm_load(T98PcmPlayer *player,const int16_t *pcm,uint64_t samples,unsigned rate);
unsigned t98_pcm_device(T98PcmPlayer *player,unsigned device);
unsigned t98_pcm_play(T98PcmPlayer *player);
unsigned t98_pcm_pause(T98PcmPlayer *player);
unsigned t98_pcm_stop(T98PcmPlayer *player);
unsigned t98_pcm_seek(T98PcmPlayer *player,uint64_t sample);
unsigned t98_pcm_volume(T98PcmPlayer *player,double volume);
T98PcmStatus t98_pcm_status(T98PcmPlayer *player);
#ifdef __cplusplus
}
#endif
#endif
