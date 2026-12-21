/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#pragma once
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
#ifdef RF_SELECT_DLL
#define RFS_API __declspec(dllexport)
#else
#define RFS_API
#endif
typedef struct RfSelector RfSelector;
typedef int (*RfsSend)(const uint8_t*, size_t, double, void*);
/* diversity=0: clocks already agree; diversity=1: learn the second clock from matching frames. */
RFS_API RfSelector* rfs_create(int channels, double input_rate, int diversity, RfsSend send, void* context);
RFS_API void rfs_destroy(RfSelector* s);
RFS_API int rfs_offer(RfSelector* s, int source, const uint8_t* packet, size_t size, double at, int has_at, double wall);
RFS_API void rfs_progress(RfSelector* s, int source, int channel, double floor);
RFS_API int rfs_flush(RfSelector* s, double now, double wall, int final);
RFS_API void rfs_reset(RfSelector* s);
RFS_API double rfs_floor(RfSelector* s, int channel);
RFS_API void rfs_stats(RfSelector* s, uint64_t* counts, double* mapping);
RFS_API const char* rfs_error(RfSelector* s);
RFS_API void rfs_enable_source(RfSelector* s, int source, int enabled);
RFS_API void rfs_fft_lock(void);
RFS_API void rfs_fft_unlock(void);
#ifdef __cplusplus
}
#endif
