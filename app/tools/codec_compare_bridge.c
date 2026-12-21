/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* STD-T98 comparison ABI. Each library is compiled into a separate DLL.
 * The original codec sources and their licenses are kept with the binaries.
 * This bridge feeds common INFO49 and FEC distances, bypassing library FEC.
 */
#include <stdlib.h>
#include <string.h>
#ifdef COMPARE_NEO
#include "mbelib-neo/mbelib.h"
#elif defined(COMPARE_AMBE2C)
#include "blip25.h"
#else
#include "mbelib.h"
#endif
#ifdef _WIN32
#define API __declspec(dllexport)
#else
#define API __attribute__((visibility("default")))
#endif
#ifdef COMPARE_AMBE2C
typedef struct { blip25_decoder dec; } stream;
#else
typedef struct { mbe_parms cur, prev, enhanced; } stream;
#endif

API void *cc_create(void) {
    stream *s = calloc(1, sizeof(stream));
    if (!s) return NULL;
#ifdef COMPARE_AMBE2C
    blip25_init(&s->dec);
    return s;
#else
    mbe_initMbeParms(&s->cur, &s->prev, &s->enhanced);
#endif
#if defined(COMPARE_NEO) || defined(COMPARE_OPENDMR)
    mbe_setThreadRngSeed(1);
#else
    srand(1);
#endif
    return s;
}
API void cc_free(void *p) { free(p); }
/* status uses the neo flags: TONE=16, ERASURE=32, REPEAT=64, MUTE=128,
 * SILENCE=256. Legacy flags describe its error string/output, not neo policy. */
API int cc_info(void *p, const char *bits, int e0, int e1, short *pcm, int *status) {
    stream *s = p;
    if (!s || !bits || !pcm || !status || e0 < 0 || e0 > 4 || e1 < 0 || e1 > 3) return -1;
    for (int i = 0; i < 49; ++i) if (bits[i] != 0 && bits[i] != 1) return -2;
#ifdef COMPARE_AMBE2C
    /* As blip25_decode_3600 maps FEC: an uncorrectable c0 (e0 == 4) is a lost frame, else the corrected-error count. */
    uint8_t unpacked[49];
    for (int i = 0; i < 49; ++i) unpacked[i] = (uint8_t)bits[i];
    int disposition = blip25_decode_bits(&s->dec, unpacked, e0 >= 4 ? BLIP25_LOST : e0 + e1, pcm);
    int flags = 0, audible = 0;
    for (int i = 0; i < 160; ++i) audible |= pcm[i] != 0;
    if (disposition & BLIP25_TONE) flags |= audible ? 16 : 256;
    else if (disposition & BLIP25_REPEAT) flags |= 64;
    else if (!audible) flags |= 256;
    *status = flags;
    return 0;
#elif defined(COMPARE_NEO)
    mbe_process_result r = {0};
    r.c0_errors = e0; r.protected_errors = e1; r.total_errors = e0 + e1;
    r.flags = MBE_PROCESS_FLAG_C0_VALID;
    int rc = mbe_processAmbe2450Data(pcm, &r, bits, &s->cur, &s->prev, &s->enhanced);
    *status = r.flags;
    return rc;
#else
    int errs = e0, total = e0 + e1;
    char message[128] = {0}, data[49];
    memcpy(data, bits, 49);
    mbe_processAmbe2450Data(pcm, &errs, &total, message, data,
                           &s->cur, &s->prev, &s->enhanced, 3);
    int flags = 0, audible = 0;
    for (int i = 0; i < 160; ++i) audible |= pcm[i] != 0;
    if (strchr(message, 'M')) flags |= 128;
    else if (strchr(message, 'R')) flags |= 64;
    else if (strchr(message, 'E')) flags |= 32;
    else if (strchr(message, 'T') && audible) flags |= 16;
    else if (!audible) flags |= 256;
    *status = flags;
    return 0;
#endif
}
