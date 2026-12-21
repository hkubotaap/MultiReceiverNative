/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_RECORDING_METADATA_API_H
#define T98_RECORDING_METADATA_API_H
#include <stdint.h>
#include <wchar.h>

#ifdef RECORDING_METADATA_EXPORTS
#define T98_METADATA_API __declspec(dllexport)
#else
#define T98_METADATA_API __declspec(dllimport)
#endif
#ifdef __cplusplus
extern "C" {
#endif

/* ABI 1: UTF-16 paths, caller-owned output/error buffers. No exception crosses
 * this boundary. Return 0 on success, -1 on failure. On failure, outputs other
 * than the NUL-terminated error buffer are unspecified. A partial snapshot must
 * be discarded. Missing/misaligned EDU uses default quality for every frame.
 * available bits: 1 soft FEC, 2 recovered frames, 4 pitch concealment.
 * upper_bound counts 80-ms bursts, not PCM samples. Calls share no mutable state.
 */
T98_METADATA_API uint32_t recording_metadata_abi(void);
T98_METADATA_API int recording_metadata_write(const wchar_t* raw,const wchar_t* edu,
    const wchar_t* map,const wchar_t* output,uint32_t* count,uint64_t* upper_bound,
    uint32_t* available,char* error,uint32_t capacity);

#ifdef __cplusplus
}
#endif
#endif
