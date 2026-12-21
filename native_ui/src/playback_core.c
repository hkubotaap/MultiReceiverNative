/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* AMBE+2 voice playback of one call stream (see playback_core.h). The comments name the Python each step
 * mirrors (core/audio/voice_playback.py VoicePlayback, receive_control.prepare_packet, plc.PitchConcealer,
 * listening_dsp.* wrappers, reception_quality.ReceptionQuality, independent_ambe.IndependentAmbe). */
#include "playback_core.h"
#ifndef LISTENING_DSP_EXPORTS   /* the kernels are compiled into this module (CMake defines it) */
#define LISTENING_DSP_EXPORTS
#endif
#include "listening_dsp.h"
#include "reception_stats.h"
#ifndef LIBRARY_DECODE_EXPORTS
#define LIBRARY_DECODE_EXPORTS
#endif
#include "library_decode.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

/* app/core/crypto/native/secret.c (compiled in) */
int t98_secret_pn(uint32_t series, uint32_t code, uint8_t output[196]);
int t98_secret_xor(const uint8_t input[28], const uint8_t pn[196], uint8_t output[28]);

#define HISTORY 580            /* plc.HISTORY */
#define VOICE_ROWS 80          /* voice_quality deque */
#define AGC_HOLD_ERRORS 5
#define QUALITY_RAMP_SAMPLES 240

static const char* const ACTIONS[] = {"VOICE", "SILENCE", "REPEAT", "MUTED", "TONE", "ZERO_TONE"};   /* ambe2.fast */
static const char* const GATE_REASONS[] = {"Data", "Reception muted", "Key mismatch", "Call state pending",
                                           "Key required", "Reception attenuated", "Playing", "Playing"};

struct T98Playback {
    T98PlaybackCodec codec;
    LibraryDecodeFunctions functions;
    void* decoder;                    /* the IndependentAmbe codec, created on first use */
    int shelf;
    unsigned char* meta;              /* the codec's metadata of the last event */
    /* VoicePlayback */
    int secret;                       /* -1 None */
    int64_t data_run;
    int in_data, key_mismatch, has_analysis_key, has_last_good, quality_low, has_key;
    int64_t analysis_key, key, conceal_run, prefed;
    int16_t last_good[160];
    double voice_quality[VOICE_ROWS][2];
    unsigned voice_head, voice_count;
    int16_t* lost_pcm;                /* ambe2_lost_pcm, NULL = None */
    size_t lost_count;
    double quality_target, quality_gain;
    uint8_t pn[196];
    const char* last_reason;
    const char* actions[4];
    int action_count;
    /* PitchConcealer */
    double history[HISTORY];
    uint32_t history_size;
    uint64_t lost, position, periods, period;   /* period 0 = None */
    /* SpeechAgc */
    double agc_state[3];              /* gain, env, fast_left */
    /* ReceptionQuality (native counters) */
    ReceptionState reception;
    double rates[2];
};

T98Playback* t98pb_create(const T98PlaybackCodec* codec, double agc_gain) {
    T98Playback* p = (T98Playback*)calloc(1, sizeof(T98Playback));
    if (!p) return NULL;
    if (!(p->meta = (unsigned char*)calloc(1, (size_t)codec->meta_size))) {
        free(p);
        return NULL;
    }
    p->codec = *codec;
    p->functions.decode = (LibraryDecodeFrame)codec->decode;
    p->functions.missing = (LibraryDecodeMissing)codec->decode_missing;
    p->functions.fec = (LibraryDecodeFec)codec->fec;
    p->secret = -1;
    p->quality_target = p->quality_gain = 1.0;
    p->last_reason = "Playing";
    p->periods = 1;
    p->agc_state[0] = agc_gain;   /* SpeechAgc(gain): env 0, fast_left 4000 */
    p->agc_state[2] = 4000;
    p->rates[0] = p->rates[1] = NAN;
    return p;
}

void t98pb_destroy(T98Playback* p) {
    if (!p) return;
    if (p->decoder) p->codec.destroy(p->decoder);
    free(p->lost_pcm);
    free(p->meta);
    free(p);
}

int t98pb_secret(const T98Playback* p) { return p->secret; }
void t98pb_set_secret(T98Playback* p, int secret) { p->secret = secret; }
const char* t98pb_last_reason(const T98Playback* p) { return p->last_reason; }
int t98pb_actions(const T98Playback* p, const char* actions[4]) {
    memcpy(actions, p->actions, sizeof(p->actions));
    return p->action_count;
}

void t98pb_agc(const T98Playback* p, double agc[3]) { memcpy(agc, p->agc_state, sizeof p->agc_state); }

void t98pb_agc_new_segment(T98Playback* p) {   /* SpeechAgc.new_segment */
    p->agc_state[1] = 0.0;
    p->agc_state[2] = 4000;
}

size_t t98pb_reception(const T98Playback* p, void* state, size_t size, double rates[2]) {
    if (state && size >= sizeof p->reception) memcpy(state, &p->reception, sizeof p->reception);
    rates[0] = p->rates[0];
    rates[1] = p->rates[1];
    return sizeof p->reception;
}

void t98pb_handoff(const T98Playback* p, T98PlaybackHandoff* out) {
    unsigned r;
    memset(out, 0, sizeof *out);
    out->secret = p->secret;
    out->data_run = p->data_run;
    out->in_data = p->in_data;
    out->key_mismatch = p->key_mismatch;
    out->has_analysis_key = p->has_analysis_key;
    out->analysis_key = p->analysis_key;
    out->conceal_run = p->conceal_run;
    out->quality_low = p->quality_low;
    out->quality_target = p->quality_target;
    out->quality_gain = p->quality_gain;
    out->voice_count = p->voice_count;
    for (r = 0; r < p->voice_count; ++r) {
        out->voice_quality[r][0] = p->voice_quality[(p->voice_head + r) % VOICE_ROWS][0];
        out->voice_quality[r][1] = p->voice_quality[(p->voice_head + r) % VOICE_ROWS][1];
    }
}

void t98pb_concealment(const T98Playback* p, T98PlaybackConcealment* out) {
    out->last_good = p->has_last_good ? p->last_good : NULL;
    out->history = p->history;
    out->history_size = p->history_size;
    out->lost = p->lost, out->position = p->position, out->periods = p->periods, out->period = p->period;
    out->prefed = p->prefed;
    out->lost_pcm = p->lost_pcm;
    out->lost_count = p->lost_count;
}

int t98pb_codec_state(const T98Playback* p, void* state, int* shelf) {
    if (!p->decoder) return 0;
    p->codec.get_state(p->decoder, state);
    *shelf = p->shelf;
    return 1;
}

void t98pb_close_codec(T98Playback* p) {
    if (p->decoder) p->codec.destroy(p->decoder);
    p->decoder = NULL;
}

/* ---- PitchConcealer ------------------------------------------------------------------------------- */
static void plc_reset(T98Playback* p) {
    p->history_size = 0;
    p->lost = p->period = p->position = 0;
    p->periods = 1;
}

/* push(pcm) -> the PCM to play as double (the cross-faded output right after a gap, else the input) */
static int plc_push(T98Playback* p, const int16_t* pcm, double out[160]) {
    double source[160], next[HISTORY];
    uint64_t state[4] = {p->lost, p->position, p->periods, p->period};
    uint32_t size = 0;
    int i;
    const int fading = p->lost && p->period;
    for (i = 0; i < 160; ++i) source[i] = pcm[i];
    if (listening_dsp_pitch_push(p->history, p->history_size, state, source, 160, out, next, &size)) return T98PB_INVALID;
    if (!fading) memcpy(out, source, sizeof(source));
    memcpy(p->history, next, size * sizeof(double));
    p->history_size = size;
    p->lost = 0;
    p->period = 0;
    return T98PB_OK;
}

/* conceal(count) -> filler as double (silence without enough history) */
static int plc_conceal(T98Playback* p, uint64_t count, double* out) {
    uint64_t state[4];
    if (p->history_size < HISTORY) {
        memset(out, 0, (size_t)count * sizeof(double));
        return T98PB_OK;
    }
    if (!p->period) {
        uint32_t lag = 0;
        if (listening_dsp_pitch_estimate(p->history, p->history_size, p->codec.dot, p->codec.dot_bits, 160, 20, 140, &lag))
            return T98PB_INVALID;
        p->period = lag;
        p->position = 0;
        p->periods = 1;
    }
    state[0] = p->lost, state[1] = p->position, state[2] = p->periods, state[3] = p->period;
    if (listening_dsp_pitch_fill(p->history, p->history_size, state, count, 1, out)) return T98PB_INVALID;
    p->lost = state[0], p->position = state[1], p->periods = state[2];
    return T98PB_OK;
}

static void to_pcm(const double* values, size_t count, int16_t* out) {   /* numpy .astype(np.int16) */
    size_t i;
    for (i = 0; i < count; ++i) out[i] = (int16_t)values[i];
}

/* ---- codec ------------------------------------------------------------------------------------------ */
/* VoicePlayback._engine: IndependentAmbe(shelf) on first use, set_shelf() keeping the codec state */
static int engine(T98Playback* p, int shelf) {
    shelf = !!shelf;
    if (!p->decoder) {
        if (!(p->decoder = p->codec.create_shelf(p->codec.shelf_gain[shelf]))) return T98PB_NOMEM;
        p->shelf = shelf;
    } else if (shelf != p->shelf) {
        void* replacement = p->codec.create_shelf(p->codec.shelf_gain[shelf]);
        void* state = malloc((size_t)p->codec.state_size);
        if (!replacement || !state) {
            if (replacement) p->codec.destroy(replacement);
            free(state);
            return T98PB_NOMEM;
        }
        p->codec.get_state(p->decoder, state);
        p->codec.set_state(replacement, state);
        free(state);
        p->codec.destroy(p->decoder);
        p->decoder = replacement;
        p->shelf = shelf;
    }
    return T98PB_OK;
}

static const char* action_name(const unsigned char* meta) {
    int action;
    memcpy(&action, meta, sizeof(int));   /* ambe2_meta starts with the action */
    return action >= 0 && action < 6 ? ACTIONS[action] : "VOICE";
}

/* IndependentAmbe.decode_raw / decode_info through library_decode (decode_frame) */
static int decode_block(T98Playback* p, const uint8_t* raw, const uint8_t* info, const uint8_t* soft, int16_t pcm[160],
                        const char** action) {
    uint32_t errors = 0, rejects = 0;
    int result;
    if (soft) {
        result = info ? library_decode_soft_info(&p->functions, p->decoder, raw, soft, info, pcm, p->meta, &errors, &rejects)
                      : library_decode_soft_frame(&p->functions, (LibraryDecodeSoft)p->codec.decode_soft, p->decoder, raw,
                                                  soft, pcm, p->meta, &errors, &rejects);
        if (result == -3) return T98PB_NUMERIC;
    } else {
        result = library_decode_frame(&p->functions, p->decoder, raw, info, info ? 1 : 0, pcm, p->meta, &errors);
    }
    if (result) return T98PB_CODEC;
    *action = action_name(p->meta);
    return T98PB_OK;
}

/* IndependentAmbe.missing(frames20) through library_decode_missing */
static int missing(T98Playback* p, uint64_t frames20, int16_t** pcm, size_t* count) {
    *pcm = NULL;
    *count = 0;
    if (!frames20) return T98PB_OK;
    if (frames20 > 0xffffffffu || !(*pcm = (int16_t*)malloc((size_t)frames20 * 160 * sizeof(int16_t)))) return T98PB_NOMEM;
    if (library_decode_missing(&p->functions, p->decoder, (uint32_t)frames20, *pcm, frames20 * 160, p->meta)) {
        free(*pcm);
        *pcm = NULL;
        return T98PB_CODEC;
    }
    *count = (size_t)frames20 * 160;
    return T98PB_OK;
}

/* FEC of one block: ambe_adapter.fec_demod_with_errors (T49 payload, c0, total) */
static void fec_report(const T98Playback* p, const uint8_t* block, uint8_t payload[7], int* c0, int* total) {
    static const int widths[4] = {12, 12, 11, 14};
    uint32_t u[4];
    unsigned char bits[49];
    int e0 = 0, e1 = 0, failure = 0, word, k, at = 0, j;
    p->codec.fec(block, 9, p->codec.dibit_format, u, &e0, &e1, &failure);
    for (word = 0; word < 4; ++word)
        for (k = widths[word] - 1; k >= 0; --k) bits[at++] = (unsigned char)((u[word] >> k) & 1);
    memset(payload, 0, 7);
    for (j = 0; j < 49; ++j)
        if (bits[p->codec.t49_q[j]]) payload[j >> 3] |= (uint8_t)(0x80 >> (j & 7));
    *c0 = e0;
    *total = e0 + e1;
}

/* The four blocks of a burst through the hard-decision FEC: their 2450 payloads, and whether none of them is bad
 * (the secret key search takes only such bursts: `not any(r.bad for r in reports)`). */
int t98pb_fec(const T98Playback* p, const uint8_t payload[36], uint8_t payloads[4][7], int* good) {
    int i, c0, total;
    if (!p || !payload || !payloads || !good || !p->codec.fec) return T98PB_INVALID;
    *good = 1;
    for (i = 0; i < 4; ++i) {
        fec_report(p, payload + 9 * i, payloads[i], &c0, &total);
        if (c0 >= 4 || (c0 >= 2 && total >= 6)) *good = 0;
    }
    return T98PB_OK;
}

static void deinterleave(const T98Playback* p, const uint8_t* data, uint32_t c[4]) {   /* bitio.dibit36_to_c */   /* bitio.dibit36_to_c */
    int i;
    c[0] = c[1] = c[2] = c[3] = 0;
    for (i = 0; i < 72; ++i)
        c[p->codec.interleave[i][0]] |= (uint32_t)((data[i >> 3] >> (7 - (i & 7))) & 1) << p->codec.interleave[i][1];
}

static int bits_set(uint32_t v) {
    int n = 0;
    while (v) v &= v - 1, ++n;
    return n;
}

/* IndependentAmbe.soft_quality_bad: 1 bad, 0 good, -1 None (not a codeword of this frame) */
static int soft_bad(const T98Playback* p, const uint8_t* raw, const uint8_t* soft) {
    uint32_t hard[4], code[4], u[4];
    int e0 = 0, e1 = 0, failure = 0, d0, d1;
    deinterleave(p, raw, hard);
    deinterleave(p, soft, code);
    if (p->codec.fec(soft, 9, p->codec.dibit_format, u, &e0, &e1, &failure) != 0 || e0 || e1 || code[2] != hard[2] ||
        code[3] != hard[3])
        return -1;
    d0 = bits_set(hard[0] ^ code[0]);
    d1 = bits_set(hard[1] ^ code[1]);
    e0 = d0 < 4 ? d0 : 4;
    e1 = d1 < 3 ? d1 : 3;
    return e0 >= 4 || (e0 >= 2 && e0 + e1 >= 6);
}

/* ---- gains ------------------------------------------------------------------------------------------- */
/* SpeechAgc.process(pcm, hold, params) via listening_dsp_speech */
static int speech_agc(T98Playback* p, int16_t* pcm, size_t count, const uint8_t* hold, size_t holds, const double agc[7]) {
    int16_t* out;
    int result;
    if (!count) return T98PB_OK;
    if (!(out = (int16_t*)malloc(count * sizeof(int16_t)))) return T98PB_NOMEM;
    result = listening_dsp_speech(p->agc_state, agc, pcm, count, hold, holds, out);
    if (!result) memcpy(pcm, out, count * sizeof(int16_t));
    free(out);
    return result ? T98PB_INVALID : T98PB_OK;
}

/* VoicePlayback._apply_quality_gain via listening_dsp_quality_gain */
static int quality_gain(T98Playback* p, int16_t* pcm, size_t count) {
    double state[3] = {(double)p->quality_low, p->quality_gain, p->quality_target}, *source;
    size_t i;
    int result;
    if ((p->quality_gain == 1.0 && p->quality_target == 1.0) || !count) return T98PB_OK;
    if (!(source = (double*)malloc(count * sizeof(double)))) return T98PB_NOMEM;
    for (i = 0; i < count; ++i) source[i] = pcm[i];
    result = listening_dsp_quality_gain(state, source, count, QUALITY_RAMP_SAMPLES, pcm);
    free(source);
    if (result) return T98PB_INVALID;
    p->quality_gain = state[1];
    return T98PB_OK;
}

/* VoicePlayback._update_quality_target */
static int update_quality_target(T98Playback* p, const T98PlaybackOptions* o) {
    if (!o->listening && o->quality_minimum > 0) {
        double state[3] = {(double)p->quality_low, p->quality_gain, p->quality_target};
        const double parameters[8] = {o->quality_minimum, p->rates[1], (double)p->reception.counts[0], 0, 10, 30, -6.0, -20.0};
        if (listening_dsp_quality_target(state, parameters)) return T98PB_INVALID;
        p->quality_low = state[0] != 0;
        p->quality_target = state[2];
        return T98PB_OK;
    }
    p->quality_low = 0;   /* listening, or no minimum */
    p->quality_target = 1.0;
    return T98PB_OK;
}

static void forget_audio(T98Playback* p) {   /* last_good = None; conceal_run = 0; plc.reset() */
    p->has_last_good = 0;
    p->conceal_run = 0;
    plc_reset(p);
}

/* ---- decode ------------------------------------------------------------------------------------------ */
int t98pb_decode(T98Playback* p, const T98PlaybackPacket* q, const T98PlaybackOptions* o, int16_t out[640],
                 uint8_t payloads[4][7], int* has_payloads) {
    int64_t state[4], lost;
    int32_t prepared[4];
    uint32_t flags, gate[2];
    int i, result, parity, mask[4], changed, squelch, mute, reset_audio, skip, use_soft, descrambled, any_voice;
    int c0[4], totals[4], bad[4];
    int64_t errors[4];
    uint8_t decoded[4][7], hold[4], codes[4];
    const char* names[4];
    p->action_count = 0;
    *has_payloads = 0;
    if ((result = engine(p, o->shelf))) return result;
    free(p->lost_pcm);   /* ambe2_lost_pcm = None */
    p->lost_pcm = NULL;
    p->lost_count = 0;

    /* receive_control.prepare_packet (listening_dsp_receive_prepare) */
    changed = !p->has_analysis_key || q->key != p->analysis_key;
    flags = (uint32_t)(!!o->listening) | (uint32_t)changed << 1 | (uint32_t)(q->key != 0) << 2 | (uint32_t)(!!q->crc) << 3 |
            (uint32_t)(!!q->parity) << 4 | (uint32_t)(!o->listening && q->crc && q->parity && q->msg_trusted) << 5 |
            (uint32_t)(q->call_stat == 1) << 6 | (uint32_t)(!!o->rich_as_voice) << 7;
    state[0] = p->secret, state[1] = p->data_run, state[2] = p->in_data, state[3] = p->key_mismatch;
    if (listening_dsp_receive_prepare(state, q->mode >= 0 && q->mode <= 3 ? q->mode : -1, flags, prepared)) return T98PB_INVALID;
    p->secret = state[0] == -1 ? -1 : !!state[0];
    p->data_run = state[1], p->in_data = !!state[2], p->key_mismatch = !!state[3];
    parity = !!prepared[0];
    mask[0] = mask[1] = !!prepared[1];
    mask[2] = mask[3] = !!prepared[2];
    if (prepared[3]) {   /* the key changed: forget the analysis */
        p->has_analysis_key = 1;
        p->analysis_key = q->key;
        p->voice_head = p->voice_count = 0;
        forget_audio(p);
    }

    /* FEC reports and the soft codewords */
    for (i = 0; i < 4; ++i) {
        fec_report(p, q->payload + 9 * i, payloads[i], &c0[i], &totals[i]);
        bad[i] = c0[i] >= 4 || (c0[i] >= 2 && totals[i] >= 6);
    }
    use_soft = q->soft && o->soft_voice_fec;
    if (use_soft)
        for (i = 0; i < 4; ++i) {
            const int b = soft_bad(p, q->payload + 9 * i, q->soft + 9 * i);
            if (b >= 0) bad[i] = b;
        }
    for (i = 0; i < 4; ++i) codes[i] = (uint8_t)bad[i];   /* reception codes: 0 good-bad flag, never unknown here */
    if (listening_dsp_reception(&p->reception, q->missed_known, q->missed_known ? q->missed : 0,
                                q->mode >= 0 && q->mode <= 4 ? q->mode : -1, !!q->parity, codes, 4, p->rates))
        return T98PB_INVALID;
    if ((result = update_quality_target(p, o))) return result;

    /* listening_dsp.packet_gate */
    any_voice = mask[0] || mask[1] || mask[2] || mask[3];
    flags = (uint32_t)(!!o->listening) | (uint32_t)(!!o->noise_suppression) << 1 | (uint32_t)p->in_data << 2 |
            (uint32_t)any_voice << 3 | (uint32_t)p->key_mismatch << 4 | (uint32_t)p->quality_low << 5;
    if (listening_dsp_packet_gate(p->secret, q->key != 0, p->quality_target, p->quality_gain, flags, gate)) return T98PB_INVALID;
    squelch = !!(gate[0] & 1), mute = !!(gate[0] & 2), reset_audio = !!(gate[0] & 4), skip = !!(gate[0] & 8);
    p->last_reason = GATE_REASONS[gate[1] & 7];
    if (reset_audio) forget_audio(p);
    if (listening_dsp_pending_loss(q->pending_missed, p->prefed, p->codec.max_filled, &lost)) return T98PB_INVALID;
    if (skip) {   /* muted: keep time without decoding; the lost bursts play as silence */
        for (i = 0; i < 4; ++i) p->actions[i] = mask[i] ? "FORCED_MUTE" : "NONVOICE";
        p->action_count = 4;
        if (lost) {
            if (!(p->lost_pcm = (int16_t*)calloc((size_t)lost * 640, sizeof(int16_t)))) return T98PB_NOMEM;
            p->lost_count = (size_t)lost * 640;
        }
        p->prefed = 0;
        memset(out, 0, 640 * sizeof(int16_t));
        return T98PB_OK;
    }
    if (lost > 0 && (result = missing(p, (uint64_t)lost * 4, &p->lost_pcm, &p->lost_count))) return result;
    p->prefed = 0;
    *has_payloads = 1;

    /* privacy: descramble the 2450 parameters with the key's PN */
    descrambled = p->secret == 1 && q->key != 0;
    if (descrambled) {
        uint8_t packed[28], plain[28];
        if (!p->has_key || p->key != q->key) {
            if (q->key < 0 || q->key > ((15 << 15) | 32767) || !(q->key & 32767)) return T98PB_KEY;
            if (t98_secret_pn((uint32_t)(q->key >> 15), (uint32_t)(q->key & 32767), p->pn)) return T98PB_KEY;
            p->has_key = 1;
            p->key = q->key;
        }
        for (i = 0; i < 4; ++i) memcpy(packed + 7 * i, payloads[i], 7);
        if (t98_secret_xor(packed, p->pn, plain)) return T98PB_KEY;
        for (i = 0; i < 4; ++i) memcpy(decoded[i], plain + 7 * i, 7);
    }
    for (i = 0; i < 4; ++i) errors[i] = use_soft ? q->soft_totals[i] : totals[i];

    /* the four 20 ms blocks */
    for (i = 0; i < 4; ++i) {
        int16_t* pcm = out + 160 * i;
        int64_t policy[3];
        double values[640];
        const char* action = NULL;
        if (!mask[i]) {
            names[i] = "NONVOICE";
            memset(pcm, 0, 160 * sizeof(int16_t));
            hold[i] = 1;
            continue;
        }
        result = decode_block(p, q->payload + 9 * i, descrambled ? decoded[i] : NULL, use_soft ? q->soft + 9 * i : NULL,
                              pcm, &action);
        if (result) return result;
        names[i] = mute ? "FORCED_MUTE" : action;
        if (q->crc && parity) {   /* RMS / ZCR history for the key check */
            double* row = p->voice_quality[(p->voice_head + p->voice_count) % VOICE_ROWS];
            if (listening_dsp_voice_statistics(pcm, row)) return T98PB_INVALID;
            if (p->voice_count < VOICE_ROWS) ++p->voice_count;
            else p->voice_head = (p->voice_head + 1) % VOICE_ROWS;
        }
        flags = (uint32_t)(!!mute) | (uint32_t)(!!squelch) << 1 | (uint32_t)(!!o->crc_concealment) << 2 |
                (uint32_t)(!!o->pitch_plc) << 3 | (uint32_t)p->has_last_good << 4 |
                (uint32_t)(errors[i] >= AGC_HOLD_ERRORS) << 5;
        {
            const int category = !strcmp(action, "REPEAT") || !strcmp(action, "MUTED") ? 1 : 0;
            if (listening_dsp_block_policy(flags, category, p->conceal_run, policy)) return T98PB_INVALID;
        }
        hold[i] = !!policy[1];
        p->conceal_run = policy[2];
        switch (policy[0]) {
        case 0:   /* mute */
            memset(pcm, 0, 160 * sizeof(int16_t));
            plc_reset(p);
            break;
        case 1:   /* feed only */
            if ((result = plc_push(p, pcm, values))) return result;
            break;
        case 2:   /* good */
        case 3:   /* repeat */
            if ((result = plc_push(p, pcm, values))) return result;
            to_pcm(values, 160, pcm);
            if (policy[0] == 2) {
                memcpy(p->last_good, pcm, sizeof(p->last_good));
                p->has_last_good = 1;
            }
            break;
        case 4:   /* pitch */
            if ((result = plc_conceal(p, 160, values))) return result;
            to_pcm(values, 160, pcm);
            break;
        case 5: { /* decay */
            int64_t run = p->conceal_run - 1;
            if (listening_dsp_decay(p->has_last_good ? p->last_good : NULL, p->codec.decay_gains, 1, 1, &run, pcm))
                return T98PB_INVALID;
            break;
        }
        default:
            memset(pcm, 0, 160 * sizeof(int16_t));
        }
    }
    for (i = 0; i < 4; ++i) p->actions[i] = names[i];
    p->action_count = 4;

    /* listening_dsp.key_quality */
    {
        double rows[VOICE_ROWS][2];
        int32_t mismatch = 0;
        unsigned r;
        for (r = 0; r < p->voice_count; ++r) {
            rows[r][0] = p->voice_quality[(p->voice_head + r) % VOICE_ROWS][0];
            rows[r][1] = p->voice_quality[(p->voice_head + r) % VOICE_ROWS][1];
        }
        if (listening_dsp_key_quality(&rows[0][0], p->voice_count, p->secret == 0, !!o->listening, p->key_mismatch, &mismatch))
            return T98PB_INVALID;
        p->key_mismatch = !!mismatch;
    }
    if (o->speaker_agc && (result = speech_agc(p, out, 640, hold, 4, o->agc))) return result;
    return quality_gain(p, out, 640);
}

/* ---- conceal_missing ----------------------------------------------------------------------------------- */
int t98pb_conceal(T98Playback* p, int64_t frames, const T98PlaybackOptions* o, int16_t** out, size_t* count) {
    int16_t* pcm = NULL;
    size_t n = 0, i;
    int result, any = 0;
    *out = NULL;
    *count = 0;
    if ((result = engine(p, o->shelf))) return result;
    if (frames > 0) {   /* the codec conceals lost frames itself (repeat, then comfort noise) */
        if (p->lost_pcm) {
            const size_t take = (size_t)frames * 640 < p->lost_count ? (size_t)frames * 640 : p->lost_count;
            pcm = p->lost_pcm;
            n = take;
            p->lost_pcm = NULL;
            p->lost_count = 0;
        } else {
            if ((result = missing(p, (uint64_t)frames * 4, &pcm, &n))) return result;
            p->prefed = frames;
        }
        p->conceal_run += frames * 4;
        frames = 0;
    }
    /* decay_blocks(last_good, conceal_run, 0 blocks, ...) emits nothing and keeps the run: nothing to do */
    for (i = 0; i < n && !any; ++i) any = pcm[i] != 0;
    if (o->speaker_agc && any) {
        uint8_t* hold = (uint8_t*)malloc(n / 160 + 1);
        if (!hold) {
            free(pcm);
            return T98PB_NOMEM;
        }
        memset(hold, 1, n / 160 + 1);   /* all concealment */
        result = speech_agc(p, pcm, n, hold, n / 160, o->agc);
        free(hold);
        if (result) {
            free(pcm);
            return result;
        }
    }
    if ((result = quality_gain(p, pcm, n))) {
        free(pcm);
        return result;
    }
    *out = pcm;
    *count = n;
    return T98PB_OK;
}
