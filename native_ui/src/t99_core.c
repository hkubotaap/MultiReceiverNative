/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* STD-T99 frames, the call's identity and the TOKUDER TCH code in C (see t99_core.h). The SACCH / FACCH decoding
 * is protocol_core's: STD-T99 uses the same coded channels (rectangular interleave, puncturing, K=5 code, CRC-6 /
 * CRC-12) as STD-T98's SACCH and PICH. */
#include "t99_core.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
#endif

#define SW_BITS 20

static int bits_value(const uint8_t* bits, int count) {
    int value = 0, i;
    for (i = 0; i < count; ++i) value = (value << 1) | (bits[i] & 1);
    return value;
}

static void put_bits(uint8_t* bits, int count, int value) {
    int i;
    for (i = 0; i < count; ++i) bits[i] = (uint8_t)((value >> (count - 1 - i)) & 1);
}

/* ---- frames ------------------------------------------------------------------------------------------------ */

PC_EXPORT int t99_parse(const uint8_t* frame_bits, T99Frame* out) {
    uint8_t q[8];
    int i, half;
    if (!frame_bits || !out) return -1;
    memset(out, 0, sizeof *out);
    for (i = 0; i < 8; ++i) q[i] = frame_bits[SW_BITS + 2 * i] & 1;
    out->f = q[0] << 1 | q[1];
    out->m = q[2] << 1 | q[3];
    out->o = q[4] << 1 | q[5];
    out->d = q[6];
    out->p = q[7];
    out->parity_ok = ((q[0] ^ q[1] ^ q[2] ^ q[3]) == q[7]);
    out->valid = out->parity_ok && out->f == 2 && !(out->m == 0 && out->o != 0);
    out->voice = out->parity_ok && out->f == 2 && out->m == 2;
    out->control_only = out->parity_ok && out->f == 2 && out->m == 1 && out->o == 0;
    if (!(out->parity_ok && out->f == 2 && (out->m == 1 || out->m == 2))) return 0;
    {
        PcSacch sacch;
        if (pc_sacch(frame_bits + PC_SACCH, NULL, &sacch) == 0) {
            out->sacch_present = 1;
            out->sacch_crc_ok = sacch.crc_ok;
            out->sacch_errors = sacch.bit_errors;
            put_bits(out->sacch_bits, 1, sacch.f);
            put_bits(out->sacch_bits + 1, 2, sacch.wr);
            put_bits(out->sacch_bits + 3, 5, sacch.msg_type);
            put_bits(out->sacch_bits + 8, 2, sacch.call_stat);
            put_bits(out->sacch_bits + 10, 9, sacch.user_code);
            put_bits(out->sacch_bits + 19, 7, sacch.maker_code);
        }
    }
    for (half = 0; half < 2; ++half) {
        const int start = half ? PC_TCH2 : PC_TCH1;
        const int is_tch = out->m == 2 && ((out->o >> (1 - half)) & 1);
        if (is_tch) {
            memcpy(out->tch[2 * half], frame_bits + start, T99_TCH_BITS);
            memcpy(out->tch[2 * half + 1], frame_bits + start + T99_TCH_BITS, T99_TCH_BITS);
            out->tch_mask |= 3 << (2 * half);
        } else {
            PcPich pich;
            const int at = out->facch_count++;
            memset(out->facch_bits[at], 0, 80);
            if (pc_pich(frame_bits + start, NULL, 0, &pich) == 0) {
                static const char* hex = "0123456789ABCDEF";
                for (i = 0; i < 9; ++i) {
                    const char* digit = strchr(hex, pich.csm[i]);
                    put_bits(out->facch_bits[at] + 4 * i, 4, digit ? (int)(digit - hex) : 0);
                }
                memcpy(out->facch_bits[at] + 36, pich.reserve, 44);
                out->facch_crc_ok[at] = pich.crc_ok;
                out->facch_errors[at] = pich.bit_errors;
            }
        }
    }
    return 0;
}

PC_EXPORT uint32_t t99_crc32(const uint8_t* data, int size) {
    uint32_t reg = 0xFFFFFFFFu;
    int i, shift;
    for (i = 0; i < size; ++i)
        for (shift = 7; shift >= 0; --shift) {
            const uint32_t feedback = ((reg >> 31) ^ (uint32_t)(data[i] >> shift)) & 1u;
            reg <<= 1;
            if (feedback) reg ^= 0x04C11DB7u;
        }
    return reg;
}

/* ---- the call ---------------------------------------------------------------------------------------------- */

#define MSG_VOICE 0x01
#define MSG_END 0x02
#define MSG_REMOTE 0x08
#define MSG_POSITION_REQUEST 0x09
#define MSG_ID_REQUEST 0x0C
#define MSG_NAME 0x0D
#define KIND_GROUP 1
#define KIND_INDIVIDUAL 4
#define NAME_HOLD_SECONDS 2.0

struct T99Call {
    T99Info info;
    char dest_id[16];
    int sacch_count;
    uint8_t sacch_parts[4][18];
    int have_name0, have_name1;
    uint8_t name0[8], name1[4];
    uint32_t crc1;
    double at0, at1;
};

PC_EXPORT T99Call* t99_call_new(void) {
    T99Call* call = (T99Call*)calloc(1, sizeof *call);
    if (!call) return NULL;
    call->info.kind = call->info.group = call->info.codec = call->info.last_message = -1;
    return call;
}

PC_EXPORT void t99_call_free(T99Call* call) { free(call); }

static void device_id(const uint8_t* bits28, char* out) {
    const int raw_high = bits_value(bits28, 7);
    const int raw_low = bits_value(bits28 + 7, 21);
    snprintf(out, 16, "%03d-%07d", raw_high, raw_low);
}

static void refresh_destination(T99Call* call) {
    T99Info* info = &call->info;
    if (info->kind == KIND_INDIVIDUAL) {
        if (call->dest_id[0]) snprintf(info->destination, sizeof info->destination, "個別 %s", call->dest_id);
        else snprintf(info->destination, sizeof info->destination, "個別");
    } else if (info->kind == KIND_GROUP) {
        if (info->group < 0) snprintf(info->destination, sizeof info->destination, "グループ番号未取得");
        else if (info->group == 0) snprintf(info->destination, sizeof info->destination, "一斉");
        else snprintf(info->destination, sizeof info->destination, "グループ %02d", info->group);
    } else if (info->kind >= 0) {
        snprintf(info->destination, sizeof info->destination, "宛先種別不明");
    }
}

static void bytes_from_bits(const uint8_t* bits, int count, uint8_t* out) {
    int i;
    for (i = 0; i < count; ++i) out[i] = (uint8_t)bits_value(bits + 8 * i, 8);
}

/* Shift-JIS (CP932) -> UTF-8; without Windows only ASCII is kept */
static void name_text(const uint8_t* raw, int size, char* out, int capacity) {
    int length = size;
    while (length > 0 && (raw[length - 1] == ' ' || raw[length - 1] == 0)) --length;
#ifdef _WIN32
    {
        wchar_t wide[32];
        const int count = MultiByteToWideChar(932, 0, (const char*)raw, length, wide, 32);
        int written = 0;
        if (count > 0) written = WideCharToMultiByte(CP_UTF8, 0, wide, count, out, capacity - 1, NULL, NULL);
        out[written > 0 ? written : 0] = 0;
        /* the text's trailing spaces after decoding (a full-width space is not trimmed, as Python's rstrip(" \x00")) */
    }
#else
    {
        int i, at = 0;
        for (i = 0; i < length && at < capacity - 1; ++i) out[at++] = raw[i] < 0x80 ? (char)raw[i] : '?';
        out[at] = 0;
    }
#endif
}

static void take_name(T99Call* call, const uint8_t* bits, double now) {
    if (bits[0] == 0) {
        bytes_from_bits(bits + 8, 8, call->name0);
        call->have_name0 = 1;
        call->at0 = now;
    } else {
        bytes_from_bits(bits + 8, 4, call->name1);
        call->crc1 = (uint32_t)bits_value(bits + 40, 16) << 16 | (uint32_t)bits_value(bits + 56, 16);
        call->have_name1 = 1;
        call->at1 = now;
    }
    if (call->have_name0 && call->have_name1) {
        const double gap = call->at0 > call->at1 ? call->at0 - call->at1 : call->at1 - call->at0;
        uint8_t raw[12];
        if (gap > NAME_HOLD_SECONDS) return;
        memcpy(raw, call->name0, 8);
        memcpy(raw + 8, call->name1, 4);
        if (t99_crc32(raw, 12) == call->crc1) {
            name_text(raw, 12, call->info.name, (int)sizeof call->info.name);
            call->have_name0 = call->have_name1 = 0;
        }
    }
}

PC_EXPORT void t99_call_message(T99Call* call, const uint8_t* bits, int count, double now) {
    T99Info* info = &call->info;
    int kind_bits, type;
    if (!call || !bits || count < 72) return;
    kind_bits = bits_value(bits, 3);
    type = bits_value(bits + 3, 5);
    info->last_message = type;
    if (type == MSG_NAME) {
        take_name(call, bits, now);
        return;
    }
    if (type == MSG_VOICE || type == MSG_END || type == MSG_REMOTE || type == MSG_POSITION_REQUEST ||
        type == MSG_ID_REQUEST) {
        info->kind = kind_bits;
        device_id(bits + 8, info->source);
        device_id(bits + 36, call->dest_id);
        info->emergency = bits_value(bits + 64, 2);
        if (type == MSG_VOICE && count == 72) info->codec = bits_value(bits + 68, 4) & 7;
        if (type == MSG_END) info->ended = 1;
        refresh_destination(call);
    }
}

PC_EXPORT void t99_call_sacch(T99Call* call, int crc_ok, const uint8_t* bits26, int mode, double now) {
    int structure, group, expected;
    const uint8_t* data;
    if (!call) return;
    if (!crc_ok || !bits26) {
        call->sacch_count = 0;
        return;
    }
    structure = bits_value(bits26, 2);
    group = bits_value(bits26 + 2, 6);
    data = bits26 + 8;
    if (mode == 1) {   /* non-superframe: one 18-bit message (idle etc.); no identity in it */
        call->sacch_count = 0;
        return;
    }
    if (call->info.group != group) call->sacch_count = 0;
    call->info.group = group;
    expected = 3 - call->sacch_count;
    if (structure == 3) {
        memcpy(call->sacch_parts[0], data, 18);
        call->sacch_count = 1;
    } else if (structure == expected && call->sacch_count > 0) {
        memcpy(call->sacch_parts[call->sacch_count++], data, 18);
    } else {
        call->sacch_count = 0;
        return;
    }
    if (call->sacch_count == 4) {
        uint8_t message[72];
        int i;
        for (i = 0; i < 4; ++i) memcpy(message + 18 * i, call->sacch_parts[i], 18);
        call->sacch_count = 0;
        t99_call_message(call, message, 72, now);
        refresh_destination(call);
    }
}

PC_EXPORT void t99_call_frame(T99Call* call, const T99Frame* frame, double now) {
    int i;
    if (!call || !frame) return;
    t99_call_sacch(call, frame->sacch_present && frame->sacch_crc_ok, frame->sacch_bits, frame->m, now);
    for (i = 0; i < frame->facch_count; ++i)
        if (frame->facch_crc_ok[i]) t99_call_message(call, frame->facch_bits[i], 80, now);
}

PC_EXPORT void t99_call_info(const T99Call* call, T99Info* out) {
    if (call && out) *out = call->info;
}

PC_EXPORT void t99_call_set_ended(T99Call* call, int ended) {
    if (call) call->info.ended = ended != 0;
}

/* ---- the TOKUDER TCH code: two extended Golay [24,12] words (interleaved by 3) and 24 uncoded bits ---------- */

static const char* const h_rows[12] = {
    "100000010001011100100100", "010000010001010001001110", "001000010001001000011101",
    "000100010001000101111000", "000010010000011000111010", "000001010000010101100011",
    "000000110000001101010110", "000000001001011001101001", "000000000101010101010101",
    "000000000011001100110011", "000000000000111100001111", "000000000000000011111111",
};
static const int info_cols[12] = {7, 11, 13, 14, 15, 17, 18, 19, 20, 21, 22, 23};
static int codebook_ready;
static uint8_t codebook[4096][24];
static float signs[4096][24];
static uint32_t packed[4096];   /* each codeword as 24 bits, position 0 the most significant */

#ifdef _MSC_VER
#include <intrin.h>
static int popcount24(uint32_t value) { return (int)__popcnt(value); }
#else
static int popcount24(uint32_t value) { return __builtin_popcount(value); }
#endif

static void prepare_codebook(void) {
    int pivots[12], npivots = 0, col, k, i, r;
    if (codebook_ready) return;
    for (col = 0; col < 24; ++col) {
        int is_info = 0;
        for (i = 0; i < 12; ++i) is_info |= info_cols[i] == col;
        if (!is_info) pivots[npivots++] = col;
    }
    for (k = 0; k < 4096; ++k) {
        uint8_t* word = codebook[k];
        memset(word, 0, 24);
        for (i = 0; i < 12; ++i) word[info_cols[i]] = (uint8_t)((k >> (11 - i)) & 1);
        for (r = 0; r < 12; ++r) {
            int parity = 0;
            for (i = 0; i < 12; ++i) parity ^= (h_rows[r][info_cols[i]] - '0') & word[info_cols[i]];
            word[pivots[r]] = (uint8_t)parity;
        }
        packed[k] = 0;
        for (col = 0; col < 24; ++col) {
            signs[k][col] = word[col] ? 1.0f : -1.0f;
            packed[k] = packed[k] << 1 | word[col];
        }
    }
    codebook_ready = 1;
}

static void decode_frames(const float* llr, int n, uint8_t* info48, int* distance) {
    int frame, word, j, k;
    prepare_codebook();
    for (frame = 0; frame < n; ++frame) {
        const float* l = llr + 72 * frame;
        uint8_t* out = info48 + 48 * frame;
        for (word = 0; word < 2; ++word) {
            float values[24], best = 0;
            int best_k = -1, wrong = 0;
            for (j = 0; j < 24; ++j) values[j] = l[3 * j + word];
            for (k = 0; k < 4096; ++k) {
                float score = 0;
                for (j = 0; j < 24; ++j) score += values[j] * signs[k][j];
                if (best_k < 0 || score > best) best = score, best_k = k;
            }
            for (j = 0; j < 24; ++j) wrong += (codebook[best_k][j] != (values[j] > 0 ? 1 : 0));
            for (j = 0; j < 12; ++j) out[12 * word + j] = codebook[best_k][info_cols[j]];
            if (distance) distance[2 * frame + word] = wrong;
        }
        for (j = 0; j < 24; ++j) out[24 + j] = l[3 * j + 2] > 0 ? 1 : 0;
    }
}

PC_EXPORT void t99_tch_info48_soft(const float* llr, int n, uint8_t* info48, int* distance) {
    if (n > 0) decode_frames(llr, n, info48, distance);
}

/* Hard bits: the closest codeword in Hamming distance, the lowest index on ties (what the +-1 correlation's
 * first maximum is), with bits compared 24 at a time. */
PC_EXPORT void t99_tch_info48(const uint8_t* bits, int n, uint8_t* info48, int* distance) {
    int frame, word, j, k;
    if (n <= 0) return;
    prepare_codebook();
    for (frame = 0; frame < n; ++frame) {
        const uint8_t* b = bits + 72 * frame;
        uint8_t* out = info48 + 48 * frame;
        for (word = 0; word < 2; ++word) {
            uint32_t received = 0;
            int best_k = 0, best = 99;
            for (j = 0; j < 24; ++j) received = received << 1 | (b[3 * j + word] ? 1u : 0u);
            for (k = 0; k < 4096; ++k) {
                const int d = popcount24(received ^ packed[k]);
                if (d < best) best = d, best_k = k;
            }
            for (j = 0; j < 12; ++j) out[12 * word + j] = codebook[best_k][info_cols[j]];
            if (distance) distance[2 * frame + word] = best;
        }
        for (j = 0; j < 24; ++j) out[24 + j] = b[3 * j + 2] ? 1 : 0;
    }
}
