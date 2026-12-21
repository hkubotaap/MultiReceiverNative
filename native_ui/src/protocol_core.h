/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The protocol service's per-frame decoding in C (towards a C protocol service, no Python).
 *
 * Each function does what the named Python function of app/core/protocol does, with the same results;
 * tests/test_protocol_core.py compares them. Bits are 0/1 bytes; soft values are doubles (positive = 0). */
#ifndef T98_PROTOCOL_CORE_H
#define T98_PROTOCOL_CORE_H
#include <stdint.h>

#ifdef _WIN32
#define PC_EXPORT __declspec(dllexport)
#else
#define PC_EXPORT __attribute__((visibility("default")))
#endif

#define PC_FRAME_SYMBOLS 192
#define PC_FRAME_BITS 384
/* field offsets in the frame's bits (frame_layout.FRAME_STRUCTURE) */
#define PC_SW 0
#define PC_RICH 20
#define PC_SACCH 36
#define PC_TCH1 96
#define PC_TCH2 240

typedef struct {
    int f, res1, res2, m, d, parity, parity_ok;
} PcRich;

typedef struct {
    int f, wr, msg_type, call_stat, user_code, maker_code, crc_ok;
    uint8_t crc_recv[6], crc_calc[6];
    int bit_errors;
} PcSacch;

typedef struct {
    char csm[10];               /* 9 hex digits, upper case */
    uint8_t reserve[44];
    int crc_ok;
    uint8_t crc_recv[12], crc_calc[12];
    int bit_errors;             /* -1: None (a list decode's result) */
    int reserve_assumed;        /* decode_sync_pich's "ReserveAssumed" */
    int list_rank;              /* -1 when not from the list decode */
} PcPich;

/* _decode_frame_fields for FRAME_FLAG_SOFT_SYMBOLS: the frame's hard bits (after dewhitening) and its soft bits */
PC_EXPORT void pc_frame_soft(const int8_t* soft_symbols, int inverted, uint8_t* bits, double* soft);
/* ... and for float symbols (+-1/+-3 levels, polarity normalized; sync_word_correlator.traffic_identity) */
PC_EXPORT void pc_frame_float(const float* symbols, uint8_t* bits, double* soft);
/* ... and for hard symbols (int values; anything but +-1/+-3 reads as bits 00) */
PC_EXPORT void pc_frame_hard(const int32_t* symbols, int inverted, uint8_t* bits);
PC_EXPORT void pc_rich(const uint8_t* bits16, PcRich* out);
/* decode_sacch(bits, soft or NULL) */
PC_EXPORT int pc_sacch(const uint8_t* bits60, const double* soft60, PcSacch* out);
/* decode_pich(bits, soft or NULL, reserve_zero) */
PC_EXPORT int pc_pich(const uint8_t* bits144, const double* soft144, int reserve_zero, PcPich* out);
/* decode_sync_pich(fields, soft_fields or NULL): frame bits (384) and soft bits (384) or NULL */
PC_EXPORT int pc_sync_pich(const uint8_t* frame_bits, const double* frame_soft, PcPich* out);
/* dewhiten(levels) on float levels (symbols 10.. times the whitening signs; its own inverse) */
PC_EXPORT void pc_dewhiten_levels(const float* in, float* out);
/* pich.encode_coded_tch(message bits): the 144 coded PICH bits */
PC_EXPORT void pc_encode_tch(const uint8_t* message80, uint8_t* out144);
/* sync_lookback._list_decode_soft(soft144): 1 with the CSM (9 digits + NUL), or 0 */
PC_EXPORT int pc_list_csm(const double* soft144, char* csm10);
/* block_strings_to_payloads_3600(split_traffic_blocks(fields)): the four 9-byte AMBE blocks */
PC_EXPORT void pc_tch_payloads(const uint8_t* frame_bits, uint8_t* out36);
/* viterbi.decode(values, steps, info_steps, zero_steps): bits (info_steps), returns errors (or -1) */
PC_EXPORT int pc_viterbi(const double* values, int steps, int info_steps, const uint8_t* zero_steps, uint8_t* bits);
/* viterbi.list_decode: up to paths (cost, info bits) ending in state 0, best first; returns how many */
PC_EXPORT int pc_list_viterbi(const double* values, int steps, int info_steps, const uint8_t* zero_steps,
                              int paths, double* costs, uint8_t* bits);

/* ---- per-call state (sacch_known.KnownSacch, voice_gaps.VoiceGapTracker) ---- */

#define PC_KNOWN_WORDS 8
typedef struct {
    uint32_t key[PC_KNOWN_WORDS];      /* the 32 decoded bits (26 message + 6 CRC as received), MSB first */
    uint64_t word[PC_KNOWN_WORDS];     /* their 60-bit code words (received bit 0 = most significant) */
    int seen[PC_KNOWN_WORDS];
    int count;                         /* words held, in insertion order */
    int matched;
} PcKnownSacch;

PC_EXPORT void pc_known_clear(PcKnownSacch* known);
/* decode_sacch_known(bits, soft, known or NULL); *known_match = the result's "KnownMatch" */
PC_EXPORT int pc_sacch_known(const uint8_t* bits60, const double* soft60, PcKnownSacch* known, PcSacch* out,
                             int* known_match);

typedef struct PcVoiceGaps PcVoiceGaps;
PC_EXPORT PcVoiceGaps* pc_gaps_new(void);
PC_EXPORT void pc_gaps_free(PcVoiceGaps* gaps);
PC_EXPORT void pc_gaps_frame(PcVoiceGaps* gaps, int channel, int missed);
PC_EXPORT int pc_gaps_recovered(PcVoiceGaps* gaps, int channel, long long monotonic_ns);
PC_EXPORT void pc_gaps_non_voice(PcVoiceGaps* gaps, int channel);
/* gap_ms: 1 and *ms (rounded to 0.1 ms as Python's round(x, 1)) when the channel had a voice burst, else 0 */
PC_EXPORT int pc_gaps_gap_ms(PcVoiceGaps* gaps, int channel, long long monotonic_ns, double* ms);
PC_EXPORT int pc_gaps_voice(PcVoiceGaps* gaps, int channel, long long monotonic_ns);

/* ---- dual_select (the candidates of a FRAME_FLAG_DUAL packet) ---- */

/* the hard-decision C0 error count of one 9-byte AMBE block (ambe_adapter.fec_demod_with_errors(p).c0_errors);
 * a negative answer counts as the Python code's exception (the blocks add nothing) */
typedef int (*PcFecC0)(const uint8_t* block9, void* context);
PC_EXPORT void pc_set_fec(PcFecC0 fec, void* context);
/* the RALCWI packet checks: rows x 288 check matrix (0/1, row major) and rows parity values; rows 0 = none */
PC_EXPORT int pc_set_ralcwi_checks(const uint8_t* matrix, const uint8_t* parity, int rows);
/* dual_select.ralcwi_check_errors(fields) on a frame's bits */
PC_EXPORT int pc_ralcwi_check_errors(const uint8_t* frame_bits);
/* dual_select._score: (a, b, c), lower is better */
PC_EXPORT void pc_score(const int8_t* soft_symbols, int inverted, PcKnownSacch* known, int score[3]);
/* dual_select.resolve's choice among count candidates of 192 soft symbols each */
PC_EXPORT int pc_resolve(const int8_t* symbols, int count, int inverted, PcKnownSacch* known);
#endif
