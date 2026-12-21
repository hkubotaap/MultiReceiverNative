/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_PLAYBACK_CORE_H
#define T98_PLAYBACK_CORE_H
/* The AMBE+2 voice playback of one call stream (core.audio.voice_playback.VoicePlayback for the default
 * codec path) with its own state: packet preparation, FEC and soft checks, reception quality, gates, lost-burst
 * feeding, privacy descrambling, per-block decode / statistics / policy / pitch concealment / decay, key
 * quality, speech AGC and the reception-quality gain. Each step calls the same C kernels VoicePlayback's
 * helpers call (listening_dsp.c, reception_stats.c, library_decode.c, secret.c, the codec DLL), in the same
 * order with the same conversions, so the PCM is the same. Plain C. */
#include <stddef.h>
#include <stdint.h>

/* Codec DLL entry points (vendor/c/ambe2.h) and NumPy's BLAS dot, bound once. */
typedef struct {
    void* (*create_shelf)(double gain);
    void (*destroy)(void* decoder);
    int (*decode)(void*, const uint8_t*, int, int, int, int, int, int, int16_t*, double*, void*);
    int (*decode_soft)(void*, const uint8_t*, const uint8_t*, int, int, int16_t*, double*, void*);
    int (*decode_missing)(void*, int16_t*, double*, void*);
    int (*fec)(const uint8_t*, int, int, uint32_t*, int*, int*, int*);
    void (*get_state)(const void* decoder, void* state);
    void (*set_state)(void* decoder, const void* state);
    int state_size, meta_size, dibit_format;
    double shelf_gain[2];   /* shelf off, on */
    void* dot;              /* BLAS ddot for the pitch estimate */
    unsigned dot_bits;
    unsigned char interleave[72][2], t49_q[49];
    double decay_gains[6];  /* listening_dsp._decay_gains(): .8 ** run, run 1..6, as Python computes them */
    int64_t max_filled;     /* core.protocol.voice_gaps.MAX_FILLED_FRAMES */
} T98PlaybackCodec;

/* Options of one call (VoicePlayback.decode's options dict, read by the caller). */
typedef struct {
    int listening, rich_as_voice, soft_voice_fec, noise_suppression, crc_concealment, pitch_plc, speaker_agc, shelf;
    double quality_minimum;   /* playback_quality_min_percent / crc_min_percent, "or 0" */
    int agc_set;              /* agc_params(options) is not None: agc[] are its 7 coefficients */
    double agc[7];
} T98PlaybackOptions;

/* One received burst (format RAW 3600: four 9-byte blocks) and its quality. */
typedef struct {
    const uint8_t* payload;          /* 36 bytes */
    int call_stat, crc, parity, mode, msg_trusted;
    int missed_known;                /* type(quality["missed"]) is int and >= 0 */
    uint64_t missed;                 /* that value */
    int64_t pending_missed;          /* int(quality.get("missed", 0) or 0) */
    const uint8_t* soft;             /* 36 bytes of soft-decision codewords, or NULL */
    int64_t soft_totals[4];          /* their error totals (soft_fec "errors") */
    int64_t key;
} T98PlaybackPacket;

typedef struct T98Playback T98Playback;

enum { T98PB_OK = 0, T98PB_NOMEM = -1, T98PB_INVALID = -2, T98PB_CODEC = -3, T98PB_NUMERIC = -4, T98PB_KEY = -5 };

T98Playback* t98pb_create(const T98PlaybackCodec* codec, double agc_gain);
void t98pb_destroy(T98Playback* p);

/* decode(): pcm out (640 samples), the four 2450 payloads (7 bytes each, NULL in *payloads_out when the call
 * was skipped: then the caller returns payloads_2450 or []). */
int t98pb_decode(T98Playback* p, const T98PlaybackPacket* packet, const T98PlaybackOptions* options,
                 int16_t pcm[640], uint8_t payloads[4][7], int* has_payloads);
/* the four blocks of a 36-byte burst through the hard-decision FEC: their 2450 payloads (7 bytes each) and *good = none is bad */
int t98pb_fec(const T98Playback* p, const uint8_t payload[36], uint8_t payloads[4][7], int* good);
/* conceal_missing(frames): *pcm (malloc'd, *count samples). */
int t98pb_conceal(T98Playback* p, int64_t frames, const T98PlaybackOptions* options, int16_t** pcm, size_t* count);

/* State shared with the Python object. */
int t98pb_secret(const T98Playback* p);            /* -1 none, 0, 1 */
void t98pb_set_secret(T98Playback* p, int secret);
const char* t98pb_last_reason(const T98Playback* p);
int t98pb_actions(const T98Playback* p, const char* actions[4]);   /* recording_actions of the last decode */
/* SpeechAgc: gain, env, fast_left; new_segment() resets env and fast_left. */
void t98pb_agc(const T98Playback* p, double agc[3]);
void t98pb_agc_new_segment(T98Playback* p);
/* ReceptionQuality's native counters and window: the bytes of reception_native.State (ReceptionState, up to
 * `size`; returns its size) and its two rates (full, short; NaN = None). */
size_t t98pb_reception(const T98Playback* p, void* state, size_t size, double rates[2]);

/* The call state VoicePlayback keeps when its engine changes (VoicePlayback._engine drops the codec, last_good,
 * the pitch concealer and the prefed count itself): a VoicePlayback given these continues the call identically. */
typedef struct {
    int secret;                     /* -1 None */
    int64_t data_run;
    int in_data, key_mismatch, has_analysis_key, quality_low;
    int64_t analysis_key, conceal_run;
    double voice_quality[80][2];    /* oldest first */
    unsigned voice_count;
    double quality_target, quality_gain;
} T98PlaybackHandoff;
void t98pb_handoff(const T98Playback* p, T98PlaybackHandoff* out);
/* The concealment state (borrowed pointers, valid until the next call): last_good (NULL = None, 160 samples),
 * the pitch concealer (history, lost, position, periods, period 0 = None), prefed and the lost PCM (NULL = None). */
typedef struct {
    const int16_t* last_good;
    const double* history;
    uint32_t history_size;
    uint64_t lost, position, periods, period;
    int64_t prefed;
    const int16_t* lost_pcm;
    size_t lost_count;
} T98PlaybackConcealment;
void t98pb_concealment(const T98Playback* p, T98PlaybackConcealment* out);
/* The codec's state (ambe2_get_state, codec.state_size bytes) and its shelf setting; 0 when no codec was made yet. */
int t98pb_codec_state(const T98Playback* p, void* state, int* shelf);
/* VoicePlayback.close(): drop the codec only; the call state stays and the next decode makes a new codec. */
void t98pb_close_codec(T98Playback* p);
#endif
