/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_LIBRARY_POSTPROCESS_H
#define T98_LIBRARY_POSTPROCESS_H
#include <stdint.h>
#ifdef LIBRARY_POSTPROCESS_EXPORTS
#define POST_API __declspec(dllexport)
#else
#define POST_API __declspec(dllimport)
#endif
#ifdef __cplusplus
extern "C" {
#endif
/* ABI 1. Counts are mono samples unless explicitly named frames (640 samples).
 * CRC: mode 1=mute, 2=skip, 3=repeat. Quality is two bytes per frame: CRC OK,
 * voice bit mask (bits 0..3). Unknown quality must be normalized to 1,15.
 * Caller owns output/scratch; input is never modified. Return 0 or -1.
 * Each Fixed handle is one stream, accessed serially; destroy it exactly once.
 */
typedef struct {uint64_t written,bad,data;} PostCounts;
POST_API uint32_t library_postprocess_abi(void);
POST_API int library_postprocess_crc(const int16_t*,uint64_t frames,const uint8_t* quality,
    uint32_t mode,double* scratch,int16_t* output,uint64_t capacity,PostCounts* counts);
POST_API int library_postprocess_measure(const double*,uint64_t samples,double target,double limit,double* gain);
POST_API int library_postprocess_scale(const double*,uint64_t samples,double gain,int16_t* output);
POST_API void* library_postprocess_fixed_create(uint32_t rate,double minimum_seconds,double ramp_seconds);
POST_API void library_postprocess_fixed_destroy(void*);
POST_API int library_postprocess_fixed(void*,const int16_t*,uint64_t samples,double volume,int16_t* output,double* gain);
#ifdef __cplusplus
}
#endif
#endif
