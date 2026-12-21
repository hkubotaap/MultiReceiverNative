/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Soft-decision C0/C1 decoding of one AMBE 3600x2450 block (core/protocol/ambe_soft.py soft_decode_block).
 *
 * The Python code scores all 4096 Golay codewords with a float32 matrix product and takes the first maximum.
 * The soft values the receiver makes are multiples of 1/16 (int8 soft symbols / 16, and 2 - |v|), so every
 * score is an exact sum whatever the order: here they are integers in 1/16 units, all 4096 of them from one
 * Walsh-Hadamard transform (the code is linear: codeword bit j of data d is the parity of d & g_j), and the
 * first maximum is taken as numpy.argmax takes it. Input that is not such a value answers -1 (the caller keeps
 * the NumPy code). The rest (PN whitening of C1, data-bit error counts, the corrected codewords written back
 * into the block) is the Python code's. */
#include <math.h>
#include <stddef.h>
#include <string.h>

#ifdef _WIN32
#define AS_EXPORT __declspec(dllexport)
#else
#define AS_EXPORT __attribute__((visibility("default")))
#endif

#define WORDS 4096

static const int RW[36] = {0,1,0,1,0,1,0,1,0,1,0,1,0,1,0,1,0,1,0,1,0,1,0,2,0,2,0,2,0,2,0,2,0,2,0,2};
static const int RX[36] = {23,10,22,9,21,8,20,7,19,6,18,5,17,4,16,3,15,2,14,1,13,0,12,10,11,9,10,8,9,7,8,6,7,5,6,4};
static const int RY[36] = {0,2,0,2,0,2,0,2,0,3,0,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3};
static const int RZ[36] = {5,3,4,2,3,1,2,0,1,13,0,12,22,11,21,10,20,9,19,8,18,7,17,6,16,5,15,4,14,3,13,2,12,1,11,0};
static const int GENERATOR[12] = {0x63a, 0x31d, 0x7b4, 0x3da, 0x1ed, 0x6cc, 0x366, 0x1b3, 0x6e3, 0x54b, 0x49f, 0x475};

static int ready;
static int c0_bits[24], c1_bits[23];            /* payload bit index of frame[0][0..23], frame[1][0..22] */
static unsigned golay[WORDS];                   /* bit i = codeword bit i (mbelib order) */
static unsigned c0_words[WORDS];                /* bit 0 = even parity, bits 1..23 = golay bits 0..22 */
static unsigned pn_mask[WORDS];                 /* C1 whitening bits for C0 data d */
static int c0_parity_of_data[24], c1_parity_of_data[23];   /* g_j: data bits that make codeword bit j */

static unsigned golay_word(unsigned d) {
    unsigned word = 0, parity = 0;
    int i;
    for (i = 0; i < 12; ++i) {
        const unsigned bit = (d >> (11 - i)) & 1;
        word |= bit << (22 - i);
        if (bit) parity ^= (unsigned)GENERATOR[i];
    }
    return word | (parity & 0x7ff);
}

static unsigned popcount(unsigned x) {
    unsigned n = 0;
    while (x) {
        x &= x - 1;
        ++n;
    }
    return n;
}

static void prepare(void) {
    int s, j, b, d;
    int position[4][24];
    for (s = 0; s < 36; ++s) {
        position[RW[s]][RX[s]] = 2 * s;
        position[RY[s]][RZ[s]] = 2 * s + 1;
    }
    for (j = 0; j < 24; ++j) c0_bits[j] = position[0][j];
    for (j = 0; j < 23; ++j) c1_bits[j] = position[1][j];
    for (d = 0; d < WORDS; ++d) {
        int k, pr = 16 * d;
        unsigned mask = 0;
        golay[d] = golay_word((unsigned)d);
        c0_words[d] = (popcount(golay[d]) & 1) | (golay[d] << 1);
        for (k = 1; k < 24; ++k) {
            pr = (173 * pr + 13849) % 65536;
            mask |= (unsigned)(pr / 32768) << (23 - k);
        }
        pn_mask[d] = mask;
    }
    /* codeword bit j is linear in the data: the data bits b whose unit word has bit j set */
    for (j = 0; j < 24; ++j) {
        int g = 0;
        for (b = 0; b < 12; ++b)
            if ((c0_words[(size_t)1 << b] >> j) & 1) g |= 1 << b;
        c0_parity_of_data[j] = g;
    }
    for (j = 0; j < 23; ++j) {
        int g = 0;
        for (b = 0; b < 12; ++b)
            if ((golay[(size_t)1 << b] >> j) & 1) g |= 1 << b;
        c1_parity_of_data[j] = g;
    }
    ready = 1;
}

/* the first d with the largest sum_j value[j] * (-1)^(codeword bit j of d) */
static int best_word(const int* values, const int* parity_of_data, int count) {
    static int f[WORDS];
    int j, h, i, best = 0;
    memset(f, 0, sizeof(f));
    for (j = 0; j < count; ++j) f[parity_of_data[j]] += values[j];
    for (h = 1; h < WORDS; h <<= 1)
        for (i = 0; i < WORDS; i += 2 * h) {
            int k;
            for (k = i; k < i + h; ++k) {
                const int a = f[k], c = f[k + h];
                f[k] = a + c;
                f[k + h] = a - c;
            }
        }
    for (i = 1; i < WORDS; ++i)
        if (f[i] > f[best]) best = i;
    return best;
}

/* soft value -> 1/16 units; 0 when it is not an exact multiple of 1/16 within +-1024 */
static int sixteenths(float v, int* out) {
    const float scaled = v * 16.0f;
    if (!isfinite(v) || fabsf(v) > 1024.0f || scaled != floorf(scaled)) return 0;
    *out = (int)scaled;
    return 1;
}

/* hard: the block's 9 bytes; soft: its 72 soft values (payload bit order, positive = 0).
 * out: the 9-byte block with the chosen codewords; errors[0] C0 data bits changed, errors[1] C0 + C1.
 * Returns 0, or -1 for soft values that are not multiples of 1/16 (the NumPy code then decides). */
AS_EXPORT int as_soft_block(const unsigned char* hard, const float* soft, unsigned char* out, int* errors) {
    int values[24], c1_values[23], scaled[72], j, c0, c1, c0_errors = 0, c1_errors = 0;
    unsigned char bits[72];
    unsigned pn;
    if (!ready) prepare();
    for (j = 0; j < 72; ++j) {
        if (!sixteenths(soft[j], &scaled[j])) return -1;
        bits[j] = (hard[j >> 3] >> (7 - (j & 7))) & 1;
    }
    for (j = 0; j < 24; ++j) values[j] = scaled[c0_bits[j]];
    c0 = best_word(values, c0_parity_of_data, 24);
    pn = pn_mask[c0];
    for (j = 0; j < 23; ++j) c1_values[j] = ((pn >> j) & 1) ? -scaled[c1_bits[j]] : scaled[c1_bits[j]];
    c1 = best_word(c1_values, c1_parity_of_data, 23);
    /* data bits of the codeword: golay bits 11..22 */
    for (j = 11; j < 23; ++j) {
        const unsigned hard_c0 = bits[c0_bits[j + 1]];
        const unsigned hard_c1 = bits[c1_bits[j]] ^ ((pn >> j) & 1);
        c0_errors += hard_c0 != ((golay[c0] >> j) & 1);
        c1_errors += hard_c1 != ((golay[c1] >> j) & 1);
    }
    for (j = 0; j < 24; ++j) bits[c0_bits[j]] = (c0_words[c0] >> j) & 1;
    for (j = 0; j < 23; ++j) bits[c1_bits[j]] = ((golay[c1] ^ pn) >> j) & 1;
    memset(out, 0, 9);
    for (j = 0; j < 72; ++j) out[j >> 3] |= (unsigned char)(bits[j] << (7 - (j & 7)));
    errors[0] = c0_errors;
    errors[1] = c0_errors + c1_errors;
    return 0;
}
