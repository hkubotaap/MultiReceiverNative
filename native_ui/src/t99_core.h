/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* STD-T99 (デジタル小電力コミュニティ無線) in C: the frame parsing, the call's identity and the TOKUDER TCH code
 * of app/core/protocol/t99.py and tokuder_fec.py, with the same results (tests/test_t99_native.py compares them).
 * Built into protocol_core (no Python needed: a C audio service can call these directly).
 * Frames are the 384 dewhitened bits (SW first) the protocol service delivers as frame_dw_hex. */
#ifndef T98_T99_CORE_H
#define T98_T99_CORE_H
#include <stdint.h>

#include "protocol_core.h"   /* PC_EXPORT */

#define T99_SLOTS 4
#define T99_TCH_BITS 72
#define T99_INFO_BITS 48

typedef struct {
    int f, m, o, d, p, parity_ok;
    int valid;               /* t102.Rich.valid: parity ok, F=2, and M=0 only with O=0 */
    int voice;               /* an SC of the voice superframe: parity ok, F=2, M=2 */
    int control_only;        /* a non-superframe SC: parity ok, F=2, M=1, O=0 */
    int sacch_present;       /* the SACCH was decoded (F=2, M=1 or 2) */
    int sacch_crc_ok;
    int sacch_errors;
    uint8_t sacch_bits[26];
    int tch_mask;            /* bit i: slot i is a TCH */
    uint8_t tch[T99_SLOTS][T99_TCH_BITS];
    int facch_count;         /* FACCH halves, in time order */
    int facch_crc_ok[2];
    int facch_errors[2];
    uint8_t facch_bits[2][80];
} T99Frame;

/* 384 frame bits (0/1) -> 0, or -1 when out is NULL */
PC_EXPORT int t99_parse(const uint8_t* frame_bits, T99Frame* out);

/* a name CRC: x^32+x^26+...+1, init all ones, MSB first, no reflection or xorout */
PC_EXPORT uint32_t t99_crc32(const uint8_t* data, int size);

typedef struct {
    char source[16];         /* "127-0123456" or "" */
    char destination[40];    /* UTF-8, "" until known */
    char name[48];           /* the CRC-checked caller name, UTF-8 */
    int kind;                /* communication kind (3 bits) or -1 */
    int group;               /* SACCH group number or -1 */
    int emergency;           /* 0..3 */
    int codec;               /* voice format (3 bits; 0 = TOKUDER) or -1 */
    int last_message;        /* last message type or -1 */
    int ended;               /* an end-of-call message arrived */
} T99Info;

typedef struct T99Call T99Call;
PC_EXPORT T99Call* t99_call_new(void);
PC_EXPORT void t99_call_free(T99Call* call);
/* the SACCH of one frame (crc_ok 0 / bits NULL clears the assembly), mode = RICH M */
PC_EXPORT void t99_call_sacch(T99Call* call, int crc_ok, const uint8_t* bits26, int mode, double now);
/* a CRC-checked 72-bit SACCH message or 80-bit FACCH block */
PC_EXPORT void t99_call_message(T99Call* call, const uint8_t* bits, int count, double now);
/* t99_call_sacch + t99_call_message for each FACCH of a parsed frame */
PC_EXPORT void t99_call_frame(T99Call* call, const T99Frame* frame, double now);
PC_EXPORT void t99_call_info(const T99Call* call, T99Info* out);
/* a new voice interval of the call: forget the end-of-call mark */
PC_EXPORT void t99_call_set_ended(T99Call* call, int ended);

/* TCH frames (n x 72 bits 0/1) -> 48 voice bits each; distance[n][2] (or NULL): Golay words' Hamming distance */
PC_EXPORT void t99_tch_info48(const uint8_t* bits, int n, uint8_t* info48, int* distance);
/* ... from LLRs (n x 72, positive = 1) */
PC_EXPORT void t99_tch_info48_soft(const float* llr, int n, uint8_t* info48, int* distance);
#endif
