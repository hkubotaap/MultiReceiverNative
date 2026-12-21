/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The protocol service's per-frame decoding in C: app/core/protocol frame_layout / dewhiten / rich / sacch / pich /
 * tch / viterbi, function by function, with the same results (see protocol_core.h). */
#include "protocol_core.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define STATES 16
#define MAX_STEPS 256
#define MAX_PATHS 64

/* ---- tables (built once) ---------------------------------------------------------------------------------- */

static int ready;
static int8_t whitening[182];                 /* dewhiten.WHITENING_SIGNS */
static int prev_state[STATES][2];             /* viterbi._PREV */
static int input_bit[STATES];                 /* viterbi._INPUT */
static int next_of[STATES][2];                /* TRELLIS next state */
static int8_t out_bits[STATES][2][2];         /* TRELLIS (g1, g2) */
static double signs[STATES][2][2];            /* viterbi._SIGNS */
static int sacch_order[72];                   /* sacch.SACCH_CODED_ORDER (-1 = punctured) */
static int tch_order[192];                    /* pich.TCH_CODED_ORDER */
static uint8_t sync_tch2[144];                /* pich.SYNC_TCH2_CODED */

static void crc12(const uint8_t* msg, uint8_t* calc);

static void prepare(void) {
    int lfsr[9] = {0, 1, 1, 1, 0, 0, 1, 0, 0};
    int i, state, bit, n, k, g, col, row, index;
    for (i = 0; i < 182; ++i) {
        const int s0 = lfsr[8], s4 = lfsr[4];
        whitening[i] = s0 == 0 ? 1 : -1;
        memmove(lfsr + 1, lfsr, 8 * sizeof(int));
        lfsr[0] = s4 ^ s0;
    }
    for (state = 0; state < STATES; ++state)
        for (bit = 0; bit < 2; ++bit) {
            const int x1 = (state >> 3) & 1, x2 = (state >> 2) & 1, x3 = (state >> 1) & 1, x4 = state & 1;
            next_of[state][bit] = (bit << 3) | (state >> 1);
            out_bits[state][bit][0] = (int8_t)(bit ^ x3 ^ x4);
            out_bits[state][bit][1] = (int8_t)(bit ^ x1 ^ x2 ^ x4);
        }
    for (n = 0; n < STATES; ++n) {
        input_bit[n] = n >> 3;
        for (k = 0; k < 2; ++k) prev_state[n][k] = ((n & 7) << 1) | k;
    }
    for (n = 0; n < STATES; ++n)
        for (k = 0; k < 2; ++k)
            for (g = 0; g < 2; ++g) signs[n][k][g] = 2.0 * out_bits[prev_state[n][k]][input_bit[n]][g] - 1.0;
    {
        int deinterleaved[60], at = 0;
        for (col = 0; col < 12; ++col)
            for (row = 0; row < 5; ++row) deinterleaved[row * 12 + col] = col * 5 + row;
        index = 0;
        for (i = 0; i < 6; ++i)
            for (k = 0; k < 6; ++k) {
                sacch_order[at++] = deinterleaved[index++];
                sacch_order[at++] = (k == 2 || k == 5) ? -1 : deinterleaved[index++];
            }
    }
    {
        int deinterleaved[144], at = 0;
        for (col = 0; col < 16; ++col)
            for (row = 0; row < 9; ++row) deinterleaved[row * 16 + col] = col * 9 + row;
        index = 0;
        for (i = 0; i < 48; ++i) {
            tch_order[at++] = deinterleaved[index++];
            tch_order[at++] = -1;
            tch_order[at++] = deinterleaved[index++];
            tch_order[at++] = deinterleaved[index++];
        }
    }
    {   /* encode_coded_tch([0] * 80) */
        uint8_t msg[96] = {0}, crc[12], coded[96][2], punctured[144];
        int p = 0;
        crc12(msg, crc);
        memcpy(msg + 80, crc, 12);
        state = 0;
        for (i = 0; i < 96; ++i) {
            const int b = msg[i];
            coded[i][0] = (uint8_t)out_bits[state][b][0];
            coded[i][1] = (uint8_t)out_bits[state][b][1];
            state = next_of[state][b];
        }
        for (i = 0; i < 96; i += 2) {
            punctured[p++] = coded[i][0];
            punctured[p++] = coded[i + 1][0];
            punctured[p++] = coded[i + 1][1];
        }
        for (col = 0; col < 16; ++col)
            for (row = 0; row < 9; ++row) sync_tch2[col * 9 + row] = punctured[row * 16 + col];
    }
    ready = 1;
}

static void ensure(void) {
    if (!ready) prepare();
}

/* ---- frame layout ----------------------------------------------------------------------------------------- */

static int8_t quantize(float v) {         /* frame_layout.quantize_float_symbols (NaN -> 0) */
    if (v > 2.0f) return 3;
    if (v > 0.0f) return 1;
    if (v > -2.0f) return -1;
    if (v <= -2.0f) return -3;
    return 0;
}

static void symbol_bits(int8_t symbol, uint8_t* out) {   /* symbols_to_bit_values + the "%02b" string */
    int value = symbol == -3 ? 3 : symbol == -1 ? 2 : symbol == 3 ? 1 : 0;
    out[0] = (uint8_t)(value >> 1);
    out[1] = (uint8_t)(value & 1);
}

PC_EXPORT void pc_frame_soft(const int8_t* soft_symbols, int inverted, uint8_t* bits, double* soft) {
    int i;
    ensure();
    for (i = 0; i < PC_FRAME_SYMBOLS; ++i) {
        float value = (float)soft_symbols[i] / 16.0f;          /* decode_soft_symbols */
        double wide;
        int8_t symbol;
        if (inverted) value = -value;
        symbol = quantize(value);
        wide = (double)value;
        if (i >= 10) {                                          /* dewhiten / dewhiten_soft */
            symbol = (int8_t)(symbol * whitening[i - 10]);
            wide *= whitening[i - 10];
        }
        symbol_bits(symbol, bits + 2 * i);
        soft[2 * i] = wide;                                     /* soft_bit_values */
        soft[2 * i + 1] = 2.0 - fabs(wide);
    }
}

/* the same for float symbols (+-1/+-3 levels, polarity already normalized): parse_frame_symbols(dewhiten(
 * quantize_float_symbols(frame))) and soft_bit_values(dewhiten_soft(frame)) as sync_word_correlator.traffic_identity */
PC_EXPORT void pc_frame_float(const float* symbols, uint8_t* bits, double* soft) {
    int i;
    ensure();
    for (i = 0; i < PC_FRAME_SYMBOLS; ++i) {
        const float value = symbols[i];
        double wide = (double)value;
        int8_t symbol = quantize(value);
        if (i >= 10) {
            symbol = (int8_t)(symbol * whitening[i - 10]);
            wide *= whitening[i - 10];
        }
        symbol_bits(symbol, bits + 2 * i);
        soft[2 * i] = wide;
        soft[2 * i + 1] = 2.0 - fabs(wide);
    }
}

PC_EXPORT void pc_frame_hard(const int32_t* symbols, int inverted, uint8_t* bits) {
    int i;
    ensure();
    for (i = 0; i < PC_FRAME_SYMBOLS; ++i) {
        int8_t symbol = (int8_t)(inverted ? -symbols[i] : symbols[i]);     /* astype(int8) */
        if (i >= 10) symbol = (int8_t)(symbol * whitening[i - 10]);
        symbol_bits(symbol, bits + 2 * i);
    }
}

PC_EXPORT void pc_rich(const uint8_t* bits16, PcRich* out) {
    int b[8], i, sum = 0;
    for (i = 0; i < 8; ++i) b[i] = bits16[2 * i];    /* a pair "1x" decodes 1, "0x" 0 */
    out->f = b[0];
    out->res1 = b[1];
    out->res2 = b[2];
    out->m = (b[3] << 2) | (b[4] << 1) | b[5];
    out->d = b[6];
    out->parity = b[7];
    for (i = 0; i < 7; ++i) sum += b[i];
    out->parity_ok = (sum % 2) == b[7];
}

PC_EXPORT void pc_tch_payloads(const uint8_t* frame_bits, uint8_t* out36) {
    int block, i;
    memset(out36, 0, 36);
    for (block = 0; block < 4; ++block) {
        const uint8_t* bits = frame_bits + PC_TCH1 + 72 * block;   /* TCH1[:72], TCH1[72:], TCH2[:72], TCH2[72:] */
        for (i = 0; i < 72; ++i) out36[9 * block + (i >> 3)] |= (uint8_t)(bits[i] << (7 - (i & 7)));
    }
}

/* ---- Viterbi ---------------------------------------------------------------------------------------------- */

PC_EXPORT int pc_viterbi(const double* values, int steps, int info_steps, const uint8_t* zero_steps, uint8_t* bits) {
    double cost[STATES], next[STATES];
    static unsigned char choices[MAX_STEPS][STATES];
    int state = 0, errors = 0, step, n;
    uint8_t decoded[MAX_STEPS];
    ensure();
    if (steps < 1 || steps > MAX_STEPS) return -1;
    for (n = 0; n < STATES; ++n) cost[n] = INFINITY;
    cost[0] = 0.0;
    for (step = 0; step < steps; ++step) {
        const double v0 = values[2 * step], v1 = values[2 * step + 1];
        const int known = step >= info_steps || (zero_steps && zero_steps[step]);
        for (n = 0; n < STATES; ++n) {
            double b0, b1;
            if (known && input_bit[n] == 1) {
                choices[step][n] = 0;
                next[n] = INFINITY;
                continue;
            }
            b0 = cost[prev_state[n][0]] + (signs[n][0][0] * v0 + signs[n][0][1] * v1);
            b1 = cost[prev_state[n][1]] + (signs[n][1][0] * v0 + signs[n][1][1] * v1);
            if (b1 < b0) {
                choices[step][n] = 1;
                next[n] = b1;
            } else {
                choices[step][n] = 0;
                next[n] = b0;
            }
        }
        memcpy(cost, next, sizeof cost);
    }
    for (step = steps - 1; step >= 0; --step) {
        const int previous = prev_state[state][choices[step][state]], bit = input_bit[state];
        int g;
        for (g = 0; g < 2; ++g) {
            const double value = values[2 * step + g];
            if (value != 0.0 && (value < 0) != (out_bits[previous][bit][g] != 0)) ++errors;
        }
        decoded[step] = (uint8_t)bit;
        state = previous;
    }
    memcpy(bits, decoded, (size_t)info_steps);
    return errors;
}

typedef struct {
    double cost;
    int index;
} Candidate;

static int by_cost(const void* a, const void* b) {
    const Candidate *x = (const Candidate*)a, *y = (const Candidate*)b;
    if (x->cost < y->cost) return -1;
    if (x->cost > y->cost) return 1;
    return (x->index > y->index) - (x->index < y->index);   /* ties: the earlier entry (a stable order) */
}

PC_EXPORT int pc_list_viterbi(const double* values, int steps, int info_steps, const uint8_t* zero_steps,
                              int paths, double* costs, uint8_t* bits) {
    static double cost[STATES][MAX_PATHS], next[STATES][MAX_PATHS];
    static int back[MAX_STEPS][STATES][MAX_PATHS];
    int step, n, j, k, found = 0;
    const int L = paths;
    ensure();
    if (steps < 1 || steps > MAX_STEPS || L < 1 || L > MAX_PATHS) return -1;
    for (n = 0; n < STATES; ++n)
        for (j = 0; j < L; ++j) cost[n][j] = INFINITY;
    cost[0][0] = 0.0;
    for (step = 0; step < steps; ++step) {
        const double v0 = values[2 * step], v1 = values[2 * step + 1];
        const int known = step >= info_steps || (zero_steps && zero_steps[step]);
        for (n = 0; n < STATES; ++n) {
            Candidate flat[2 * MAX_PATHS];
            for (k = 0; k < 2; ++k) {
                const double branch = signs[n][k][0] * v0 + signs[n][k][1] * v1;
                for (j = 0; j < L; ++j) {
                    flat[k * L + j].cost = (known && input_bit[n] == 1) ? INFINITY : cost[prev_state[n][k]][j] + branch;
                    flat[k * L + j].index = k * L + j;
                }
            }
            qsort(flat, (size_t)(2 * L), sizeof(Candidate), by_cost);
            for (j = 0; j < L; ++j) {
                next[n][j] = flat[j].cost;
                back[step][n][j] = flat[j].index;
            }
        }
        memcpy(cost, next, sizeof cost);
    }
    for (j = 0; j < L; ++j) {
        int state = 0, idx = j;
        uint8_t path[MAX_STEPS];
        if (!isfinite(cost[0][j])) break;
        for (step = steps - 1; step >= 0; --step) {
            const int o = back[step][state][idx];
            path[step] = (uint8_t)input_bit[state];
            state = prev_state[state][o / L];
            idx = o % L;
        }
        costs[found] = cost[0][j];
        memcpy(bits + (size_t)found * info_steps, path, (size_t)info_steps);
        ++found;
    }
    return found;
}

/* the hard-decision Viterbi of decode_sacch / decode_coded_tch: Hamming costs, the first (state, bit) in
 * state order wins a tie (dict iteration with a strict <) */
static int hard_viterbi(const int* order, const uint8_t* received, int steps, int info_steps, uint8_t* out) {
    int cost[STATES], next_cost[STATES], from[MAX_STEPS][STATES], bit_of[MAX_STEPS][STATES];
    int step, state, bit, n;
    for (n = 0; n < STATES; ++n) cost[n] = -1;          /* -1 = infinite */
    cost[0] = 0;
    for (step = 0; step < steps; ++step) {
        const int i1 = order[2 * step], i2 = order[2 * step + 1];
        for (n = 0; n < STATES; ++n) next_cost[n] = -1;
        for (state = 0; state < STATES; ++state) {
            if (cost[state] < 0) continue;
            for (bit = 0; bit < (step < info_steps ? 2 : 1); ++bit) {
                const int target = next_of[state][bit];
                int dist = 0, total;
                if (i1 >= 0 && received[i1] != out_bits[state][bit][0]) ++dist;
                if (i2 >= 0 && received[i2] != out_bits[state][bit][1]) ++dist;
                total = cost[state] + dist;
                if (next_cost[target] < 0 || total < next_cost[target]) {
                    next_cost[target] = total;
                    from[step][target] = state;
                    bit_of[step][target] = bit;
                }
            }
        }
        memcpy(cost, next_cost, sizeof cost);
    }
    state = 0;
    for (step = steps - 1; step >= 0; --step) {
        out[step] = (uint8_t)bit_of[step][state];
        state = from[step][state];
    }
    return cost[0];
}

/* ---- SACCH ------------------------------------------------------------------------------------------------ */

static int bits_value(const uint8_t* bits, int count) {
    int v = 0, i;
    for (i = 0; i < count; ++i) v = (v << 1) | bits[i];
    return v;
}

static void sacch_result(const uint8_t* decoded, int errors, PcSacch* out) {
    int r[6] = {1, 1, 1, 1, 1, 1}, i;
    for (i = 0; i < 26; ++i) {
        const int fb = decoded[i] ^ r[5];
        const int n[6] = {fb, r[0] ^ fb, r[1] ^ fb, r[2], r[3], r[4] ^ fb};
        memcpy(r, n, sizeof r);
    }
    out->crc_ok = 1;
    for (i = 0; i < 6; ++i) {
        out->crc_calc[i] = (uint8_t)r[5 - i];
        out->crc_recv[i] = decoded[26 + i];
        if (out->crc_calc[i] != out->crc_recv[i]) out->crc_ok = 0;
    }
    out->f = decoded[0];
    out->wr = bits_value(decoded + 1, 2);
    out->msg_type = bits_value(decoded + 3, 5);
    out->call_stat = bits_value(decoded + 8, 2);
    out->user_code = bits_value(decoded + 10, 9);
    out->maker_code = bits_value(decoded + 19, 7);
    out->bit_errors = errors;
}

PC_EXPORT int pc_sacch(const uint8_t* bits60, const double* soft60, PcSacch* out) {
    uint8_t decoded[36];
    int errors;
    ensure();
    if (soft60) {
        double values[72];
        int i;
        for (i = 0; i < 72; ++i) values[i] = sacch_order[i] < 0 ? 0.0 : soft60[sacch_order[i]];
        errors = pc_viterbi(values, 36, 32, NULL, decoded);
    } else {
        errors = hard_viterbi(sacch_order, bits60, 36, 32, decoded);
    }
    if (errors < 0) return -1;
    sacch_result(decoded, errors, out);
    return 0;
}

/* ---- PICH ------------------------------------------------------------------------------------------------- */

static void crc12(const uint8_t* msg, uint8_t* calc) {
    int r[12], i, k;
    for (i = 0; i < 12; ++i) r[i] = 1;
    for (i = 0; i < 80; ++i) {
        const int fb = msg[i] ^ r[11];
        int n[12];
        n[0] = fb;
        n[1] = r[0] ^ fb;
        n[2] = r[1] ^ fb;
        n[3] = r[2] ^ fb;
        for (k = 4; k <= 10; ++k) n[k] = r[k - 1];
        n[11] = r[10] ^ fb;
        memcpy(r, n, sizeof r);
    }
    for (i = 0; i < 12; ++i) calc[i] = (uint8_t)r[11 - i];
}

static void pich_result(const uint8_t* decoded, int errors, PcPich* out) {
    int i;
    static const char hex[] = "0123456789ABCDEF";
    crc12(decoded, out->crc_calc);
    out->crc_ok = 1;
    for (i = 0; i < 12; ++i) {
        out->crc_recv[i] = decoded[80 + i];
        if (out->crc_recv[i] != out->crc_calc[i]) out->crc_ok = 0;
    }
    for (i = 0; i < 9; ++i) out->csm[i] = hex[bits_value(decoded + 4 * i, 4)];
    out->csm[9] = 0;
    memcpy(out->reserve, decoded + 36, 44);
    out->bit_errors = errors;
    out->reserve_assumed = 0;
    out->list_rank = -1;
}

static void tch_values(const double* soft144, double* values) {
    int i;
    for (i = 0; i < 192; ++i) values[i] = tch_order[i] < 0 ? 0.0 : soft144[tch_order[i]];
}

PC_EXPORT int pc_pich(const uint8_t* bits144, const double* soft144, int reserve_zero, PcPich* out) {
    uint8_t decoded[96];
    int errors;
    ensure();
    if (soft144) {
        double values[192];
        uint8_t zero[96] = {0};
        int i;
        tch_values(soft144, values);
        if (reserve_zero)
            for (i = 36; i < 80; ++i) zero[i] = 1;
        errors = pc_viterbi(values, 96, 92, zero, decoded);
    } else {
        errors = hard_viterbi(tch_order, bits144, 96, 92, decoded);
    }
    if (errors < 0) return -1;
    pich_result(decoded, errors, out);
    return 0;
}

static int all_decimal(const char* csm) {
    int i;
    for (i = 0; csm[i]; ++i)
        if (csm[i] < '0' || csm[i] > '9') return 0;
    return 1;
}

PC_EXPORT int pc_sync_pich(const uint8_t* frame_bits, const double* frame_soft, PcPich* out) {
    const uint8_t* tch1 = frame_bits + PC_TCH1;
    const double* soft = frame_soft ? frame_soft + PC_TCH1 : NULL;
    PcPich assumed;
    int i, matching = 0, zeros = 0;
    ensure();
    if (pc_pich(tch1, soft, 0, out) < 0) return -1;
    if (out->crc_ok || !soft) return 0;
    for (i = 0; i < 144; ++i) matching += frame_bits[PC_TCH2 + i] == sync_tch2[i];
    for (i = 0; i < 44; ++i) zeros += out->reserve[i] == 0;
    if (matching / 144.0 < 0.70 && zeros < 38) return 0;
    if (pc_pich(tch1, soft, 1, &assumed) < 0) return -1;
    if (assumed.crc_ok && all_decimal(assumed.csm)) {
        *out = assumed;
        out->reserve_assumed = 1;
        return 0;
    }
    {   /* _list_decode_pich: the best of 32 reserve-zero paths passing CRC12 with an all-decimal CSM */
        double values[192], costs[32];
        static uint8_t bits[32 * 92];
        uint8_t zero[96] = {0};
        int found, rank;
        tch_values(soft, values);
        for (i = 36; i < 80; ++i) zero[i] = 1;
        found = pc_list_viterbi(values, 96, 92, zero, 32, costs, bits);
        for (rank = 0; rank < found; ++rank) {
            PcPich listed;
            pich_result(bits + rank * 92, -1, &listed);
            if (listed.crc_ok && all_decimal(listed.csm)) {
                *out = listed;
                out->reserve_assumed = 1;
                out->list_rank = rank;
                return 0;
            }
        }
    }
    return 0;
}

/* dewhiten(levels) for float levels: symbols 10.. times the whitening signs (dewhiten is its own inverse) */
PC_EXPORT void pc_dewhiten_levels(const float* in, float* out) {
    int i;
    ensure();
    for (i = 0; i < PC_FRAME_SYMBOLS; ++i) out[i] = i >= 10 ? in[i] * (float)whitening[i - 10] : in[i];
}

/* pich.encode_coded_tch: the 144 coded bits of an 80-bit message (CRC12, K=5 code, 3/4 puncture, 9x16 interleave) */
PC_EXPORT void pc_encode_tch(const uint8_t* message80, uint8_t* out144) {
    uint8_t msg[96] = {0}, crc[12], coded[96][2], punctured[144];
    int i, p = 0, state = 0, col, row;
    ensure();
    memcpy(msg, message80, 80);
    crc12(msg, crc);
    memcpy(msg + 80, crc, 12);
    for (i = 0; i < 96; ++i) {
        const int b = msg[i];
        coded[i][0] = (uint8_t)out_bits[state][b][0];
        coded[i][1] = (uint8_t)out_bits[state][b][1];
        state = next_of[state][b];
    }
    for (i = 0; i < 96; i += 2) {
        punctured[p++] = coded[i][0];
        punctured[p++] = coded[i + 1][0];
        punctured[p++] = coded[i + 1][1];
    }
    for (col = 0; col < 16; ++col)
        for (row = 0; row < 9; ++row) out144[col * 9 + row] = punctured[row * 16 + col];
}

/* sync_lookback._list_decode_soft: the CSM of the best of 32 reserve-zero paths passing CRC12 with an all-decimal
 * CSM (1), or 0 */
PC_EXPORT int pc_list_csm(const double* soft144, char* csm10) {
    double values[192], costs[32];
    static uint8_t bits[32 * 92];
    uint8_t zero[96] = {0};
    int i, found, rank;
    ensure();
    tch_values(soft144, values);
    for (i = 36; i < 80; ++i) zero[i] = 1;
    found = pc_list_viterbi(values, 96, 92, zero, 32, costs, bits);
    for (rank = 0; rank < found; ++rank) {
        PcPich listed;
        pich_result(bits + rank * 92, -1, &listed);
        if (listed.crc_ok && all_decimal(listed.csm)) {
            memcpy(csm10, listed.csm, 10);
            return 1;
        }
    }
    return 0;
}

/* ---- sacch_known.KnownSacch -------------------------------------------------------------------------------- */

static uint64_t encode_sacch_word(uint32_t key) {   /* int(encode_sacch_bits(bits32), 2) */
    uint8_t coded[72], out[60] = {0};
    int state = 0, i;
    uint64_t word = 0;
    for (i = 0; i < 36; ++i) {
        const int bit = i < 32 ? (int)((key >> (31 - i)) & 1) : 0;
        coded[2 * i] = (uint8_t)out_bits[state][bit][0];
        coded[2 * i + 1] = (uint8_t)out_bits[state][bit][1];
        state = next_of[state][bit];
    }
    for (i = 0; i < 72; ++i)
        if (sacch_order[i] >= 0) out[sacch_order[i]] = coded[i];
    for (i = 0; i < 60; ++i) word = (word << 1) | out[i];
    return word;
}

static uint32_t message_key(const PcSacch* s) {      /* _message_bits as 32 bits, MSB first */
    uint32_t key = (uint32_t)s->f;
    int i;
    key = (key << 2) | (uint32_t)(s->wr & 3);
    key = (key << 5) | (uint32_t)(s->msg_type & 31);
    key = (key << 2) | (uint32_t)(s->call_stat & 3);
    key = (key << 9) | (uint32_t)(s->user_code & 511);
    key = (key << 7) | (uint32_t)(s->maker_code & 127);
    for (i = 0; i < 6; ++i) key = (key << 1) | s->crc_recv[i];
    return key;
}

PC_EXPORT void pc_known_clear(PcKnownSacch* known) { known->count = 0; }

static void known_learn(PcKnownSacch* known, const PcSacch* s) {
    const uint32_t key = message_key(s);
    int i;
    for (i = 0; i < known->count; ++i)
        if (known->key[i] == key) {
            ++known->seen[i];
            return;
        }
    if (known->count >= PC_KNOWN_WORDS) {   /* the oldest word goes */
        memmove(known->key, known->key + 1, (PC_KNOWN_WORDS - 1) * sizeof(uint32_t));
        memmove(known->word, known->word + 1, (PC_KNOWN_WORDS - 1) * sizeof(uint64_t));
        memmove(known->seen, known->seen + 1, (PC_KNOWN_WORDS - 1) * sizeof(int));
        --known->count;
    }
    known->key[known->count] = key;
    known->word[known->count] = encode_sacch_word(key);
    known->seen[known->count] = 1;
    ++known->count;
}

static int popcount64(uint64_t x) {
    int n = 0;
    while (x) {
        x &= x - 1;
        ++n;
    }
    return n;
}

PC_EXPORT int pc_sacch_known(const uint8_t* bits60, const double* soft60, PcKnownSacch* known, PcSacch* out,
                             int* known_match) {
    uint64_t received = 0;
    int i, best = -1, best_distance = 12;
    *known_match = 0;
    if (pc_sacch(bits60, soft60, out) < 0) return -1;
    if (!known) return 0;
    if (out->crc_ok) {
        known_learn(known, out);
        return 0;
    }
    for (i = 0; i < 60; ++i) received = (received << 1) | bits60[i];
    for (i = 0; i < known->count; ++i) {
        int distance;
        if (known->seen[i] < 2) continue;
        distance = popcount64(received ^ known->word[i]);
        if (distance < best_distance) {
            best = i;
            best_distance = distance;
        }
    }
    if (best < 0) return 0;
    {
        uint8_t decoded[32];
        for (i = 0; i < 32; ++i) decoded[i] = (uint8_t)((known->key[best] >> (31 - i)) & 1);
        sacch_result(decoded, best_distance, out);
    }
    *known_match = 1;
    ++known->matched;
    return 0;
}

/* ---- voice_gaps.VoiceGapTracker ----------------------------------------------------------------------------- */

#define GAP_CHANNELS 65536
#define FRAME_NS 80000000LL
#define MAX_FILLED_FRAMES 12
#define SAME_CALL_NS 1080000000LL      /* int((MAX_FILLED_FRAMES + 1.5) * FRAME_NS) */

struct PcVoiceGaps {
    int pending[GAP_CHANNELS];
    int recovered[GAP_CHANNELS];
    long long last_ns[GAP_CHANNELS];
    uint8_t has_last[GAP_CHANNELS];
};

PC_EXPORT PcVoiceGaps* pc_gaps_new(void) { return (PcVoiceGaps*)calloc(1, sizeof(PcVoiceGaps)); }
PC_EXPORT void pc_gaps_free(PcVoiceGaps* gaps) { free(gaps); }

PC_EXPORT void pc_gaps_frame(PcVoiceGaps* g, int channel, int missed) {
    const int recovered = g->recovered[channel & 0xffff];
    const int extra = missed - recovered;
    g->recovered[channel & 0xffff] = 0;
    g->pending[channel & 0xffff] += extra > 0 ? extra : 0;
}

PC_EXPORT void pc_gaps_non_voice(PcVoiceGaps* g, int channel) { ++g->pending[channel & 0xffff]; }

PC_EXPORT int pc_gaps_voice(PcVoiceGaps* g, int channel, long long monotonic_ns) {
    const int c = channel & 0xffff, pending = g->pending[c], had = g->has_last[c];
    const long long previous = g->last_ns[c];
    g->pending[c] = 0;
    g->last_ns[c] = monotonic_ns;
    g->has_last[c] = 1;
    if (!had || monotonic_ns - previous < 0 || monotonic_ns - previous > SAME_CALL_NS) return 0;
    return pending < MAX_FILLED_FRAMES ? pending : MAX_FILLED_FRAMES;
}

PC_EXPORT int pc_gaps_recovered(PcVoiceGaps* g, int channel, long long monotonic_ns) {
    ++g->recovered[channel & 0xffff];
    return pc_gaps_voice(g, channel, monotonic_ns);
}

PC_EXPORT int pc_gaps_gap_ms(PcVoiceGaps* g, int channel, long long monotonic_ns, double* ms) {
    const int c = channel & 0xffff;
    char text[64];
    if (!g->has_last[c]) return 0;
    /* round((ns - previous) / 1e6, 1): the correctly rounded one-decimal value of the double */
    snprintf(text, sizeof text, "%.1f", (double)(monotonic_ns - g->last_ns[c]) / 1e6);
    *ms = strtod(text, NULL);
    return 1;
}

/* ---- dual_select -------------------------------------------------------------------------------------------- */

static PcFecC0 fec_c0;
static void* fec_context;
static uint8_t* ralcwi_matrix;
static uint8_t* ralcwi_parity;
static int ralcwi_rows;

PC_EXPORT void pc_set_fec(PcFecC0 fec, void* context) {
    fec_c0 = fec;
    fec_context = context;
}

PC_EXPORT int pc_set_ralcwi_checks(const uint8_t* matrix, const uint8_t* parity, int rows) {
    free(ralcwi_matrix);
    free(ralcwi_parity);
    ralcwi_matrix = ralcwi_parity = NULL;
    ralcwi_rows = 0;
    if (rows <= 0) return 0;
    ralcwi_matrix = (uint8_t*)malloc((size_t)rows * 288);
    ralcwi_parity = (uint8_t*)malloc((size_t)rows);
    if (!ralcwi_matrix || !ralcwi_parity) return -1;
    memcpy(ralcwi_matrix, matrix, (size_t)rows * 288);
    memcpy(ralcwi_parity, parity, (size_t)rows);
    ralcwi_rows = rows;
    return 0;
}

PC_EXPORT int pc_ralcwi_check_errors(const uint8_t* frame_bits) {
    const uint8_t* bits = frame_bits + PC_TCH1;      /* the 36-byte payload's 288 bits: TCH1 then TCH2 */
    int row, j, failed = 0;
    for (row = 0; row < ralcwi_rows; ++row) {
        int sum = ralcwi_parity[row] & 1;
        for (j = 0; j < 288; ++j) sum ^= (ralcwi_matrix[row * 288 + j] & bits[j]) & 1;
        failed += sum;
    }
    return failed;
}

PC_EXPORT void pc_score(const int8_t* soft_symbols, int inverted, PcKnownSacch* known, int score[3]) {
    uint8_t bits[PC_FRAME_BITS];
    double soft[PC_FRAME_BITS];
    PcRich rich;
    PcSacch sacch;
    int matched, errors;
    pc_frame_soft(soft_symbols, inverted, bits, soft);
    pc_rich(bits + PC_RICH, &rich);
    if (!rich.parity_ok) {
        score[0] = 1, score[1] = 1, score[2] = 0;
        return;
    }
    if (rich.f == 0) {
        PcPich pich;
        pc_sync_pich(bits, soft, &pich);
        score[0] = 0, score[1] = pich.crc_ok ? 0 : 1, score[2] = 0;
        return;
    }
    pc_sacch_known(bits + PC_SACCH, soft + PC_SACCH, known, &sacch, &matched);
    errors = sacch.bit_errors;
    if (rich.f == 1 && inverted) {
        const int failed = pc_ralcwi_check_errors(bits);
        score[0] = 0, score[1] = (failed ? 2 : 0) + (sacch.crc_ok ? 0 : 1), score[2] = failed + errors;
        return;
    }
    if (rich.f == 1 && fec_c0) {
        uint8_t payloads[36];
        int i, sum = 0, failed = 0;
        pc_tch_payloads(bits, payloads);
        for (i = 0; i < 4 && !failed; ++i) {
            const int c0 = fec_c0(payloads + 9 * i, fec_context);
            if (c0 < 0) failed = 1;
            else sum += c0;
        }
        if (!failed) errors += sum;
    }
    score[0] = 0, score[1] = sacch.crc_ok ? 0 : 1, score[2] = errors;
}

static int score_less(const int* a, const int* b) {
    int i;
    for (i = 0; i < 3; ++i)
        if (a[i] != b[i]) return a[i] < b[i];
    return 0;
}

PC_EXPORT int pc_resolve(const int8_t* symbols, int count, int inverted, PcKnownSacch* known) {
    int best = 0, best_score[3], index;
    if (count <= 1) return 0;
    pc_score(symbols, inverted, known, best_score);
    for (index = 1; index < count; ++index) {
        int score[3];
        if (best_score[0] == 0 && best_score[1] == 0 && best_score[2] == 0) break;   /* PERFECT */
        pc_score(symbols + PC_FRAME_SYMBOLS * index, inverted, known, score);
        if (score_less(score, best_score)) {
            best = index;
            memcpy(best_score, score, sizeof score);
        }
    }
    return best;
}
