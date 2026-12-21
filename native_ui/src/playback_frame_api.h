/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The playback core's per-frame entry for other native modules (the repair loop in _receiver_json), passed as the
 * capsule "t98.playback_frame_api" by _receive_core.playback_frame_api(). */
#ifndef T98_PLAYBACK_FRAME_API_H
#define T98_PLAYBACK_FRAME_API_H
#include <stdint.h>

#define T98_PLAYBACK_FRAME_API "t98.playback_frame_api"
#define T98_PLAYBACK_FRAME_API_VERSION 1

typedef struct {
    int version;
    /* NativePlayback.decode(packet, key, options) of the call `handle` (a playback_new capsule) with the options
     * tuple of option_values(). 1: decoded, out[640] / actions[*count] / *reason filled (strings static); 0: the C
     * path does not take this packet or key (the caller uses the Python decoder for this frame); -1: Python error. */
    int (*decode)(PyObject* handle, PyObject* packet, PyObject* key, PyObject* options, int16_t out[640],
                  const char* actions[4], int* count, const char** reason);
} T98PlaybackFrameApi;
#endif
