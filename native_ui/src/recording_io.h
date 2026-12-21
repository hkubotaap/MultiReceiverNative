/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_RECORDING_IO_H
#define T98_RECORDING_IO_H
#include <stdint.h>
#include <wchar.h>
#ifdef RECORDING_IO_EXPORTS
#define REC_IO __declspec(dllexport)
#else
#define REC_IO __declspec(dllimport)
#endif
#ifdef __cplusplus
extern "C" {
#endif
typedef struct {
    int64_t frequency;
    uint64_t frames;
    uint32_t blocks;
    int32_t secret; /* -1 unknown, 0 plain, 1 secret */
    char csm[16];   /* original bytes; caller applies its existing UTF-8 display policy */
} RecordingRawInfo;
/* ABI 1. Open captures complete bursts, ignores trailing partial bursts as the
 * existing reader does. Status: 0 OK, -1 invalid header/layout, -2 other codec,
 * -3 file I/O (error_number set), -4 allocation. Handle owns captured bytes.
 * copy capacity is bytes; close exactly once, after the caller's copy completes.
 */
REC_IO uint32_t recording_io_abi(void);
REC_IO void* recording_io_open(const wchar_t*,RecordingRawInfo*,int* status,int* error_number);
REC_IO int recording_io_copy(void*,uint8_t*,uint64_t capacity);
/* Borrowed read-only view, valid only until close. Length is bytes. */
REC_IO const uint8_t* recording_io_data(void*,uint64_t* length);
REC_IO void recording_io_close(void*);
/* EDU quality: caller owns 2*frames bytes. Returns 0, or -1 on ABI failure.
 * known=0 means unavailable/misaligned. Otherwise first known rows are CRC flag
 * and voice mask; the remaining rows are unknown. Syntax-invalid lines skip;
 * semantically unusable rows invalidate the quality as in the original tool.
 */
REC_IO int recording_io_quality(const wchar_t*,uint64_t frames,uint8_t*,uint64_t capacity,uint64_t* known);
#ifdef __cplusplus
}
#endif
#endif
