/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_LIBRARY_DECODE_H
#define T98_LIBRARY_DECODE_H
#include <stdint.h>

#ifdef LIBRARY_DECODE_EXPORTS
#define LIBRARY_DECODE_API __declspec(dllexport)
#else
#define LIBRARY_DECODE_API __declspec(dllimport)
#endif
#ifdef __cplusplus
extern "C" {
#endif

/* Borrowed functions from the selected existing codec/privacy DLLs. These are C
 * entry points, never Python callbacks. Decoder state and final metadata remain
 * opaque and caller-owned, using the selected codec's own ABI. One caller owns
 * a decoder at a time. Output is blocks*160 PCM16 samples at 8 kHz.
 * ABI 1: 0 success; -1 invalid arguments; -2 codec/privacy failure. A failure may
 * follow accepted events: never retry a failed batch against the same state.
 */
typedef int (*LibraryDecodeFrame)(void*,const uint8_t*,int,int,int,int,int,int,int16_t*,double*,void*);
typedef int (*LibraryDecodeMissing)(void*,int16_t*,double*,void*);
typedef int (*LibraryDecodeFec)(const uint8_t*,int,int,uint32_t*,int*,int*,int*);
typedef int (*LibraryDecodePn)(uint32_t,uint32_t,uint8_t*);
typedef int (*LibraryDecodeXor)(const uint8_t*,const uint8_t*,uint8_t*);
typedef struct {
    LibraryDecodeFrame decode;
    LibraryDecodeMissing missing;
    LibraryDecodeFec fec;
    LibraryDecodePn pn;
    LibraryDecodeXor xor_burst;
} LibraryDecodeFunctions;

LIBRARY_DECODE_API uint32_t library_decode_abi(void);
LIBRARY_DECODE_API int library_decode_run(const LibraryDecodeFunctions*,void* decoder,
    const uint8_t* input,uint32_t blocks,uint32_t key,int16_t* pcm,uint64_t capacity,
    void* final_meta,uint32_t* input_errors);
/* kind 0 raw DIBIT36, 1 T49 plus hard raw quality, 2 declared-clean T49.
 * No soft codeword: callers retain the existing soft-decision path. */
LIBRARY_DECODE_API int library_decode_frame(const LibraryDecodeFunctions*,void* decoder,
    const uint8_t* raw,const uint8_t* info,uint32_t kind,int16_t* pcm,
    void* final_meta,uint32_t* input_errors);
typedef int (*LibraryDecodeSoft)(void*,const uint8_t*,const uint8_t*,int,int,int16_t*,double*,void*);
/* Soft raw: -3 preserves a numeric exception from strict soft decode.
 * Rejected soft input returns to hard decoding exactly once. */
LIBRARY_DECODE_API int library_decode_soft_frame(const LibraryDecodeFunctions*,LibraryDecodeSoft,
    void* decoder,const uint8_t* raw,const uint8_t* soft,int16_t* pcm,void* meta,
    uint32_t* errors,uint32_t* rejects);
LIBRARY_DECODE_API int library_decode_soft_info(const LibraryDecodeFunctions*,void* decoder,
    const uint8_t* raw,const uint8_t* soft,const uint8_t* info,int16_t* pcm,void* meta,
    uint32_t* errors,uint32_t* rejects);
LIBRARY_DECODE_API int library_decode_missing(const LibraryDecodeFunctions*,void* decoder,
    uint32_t frames,int16_t* pcm,uint64_t capacity,void* final_meta);
#ifdef __cplusplus
}
#endif
#endif
