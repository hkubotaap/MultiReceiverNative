/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* usage_monitor.OccupancyTracker in C: per-channel busy time in 1 s slots (the last minute) and 1 min slots (24 h), noise
 * kept apart, and the ChannelLoad table of a window. The same arithmetic, in the same order, as the numpy reference
 * (tests/test_occupancy.py compares them on random update sequences, including saved and restored state). */
#ifndef T98_OCCUPANCY_H
#define T98_OCCUPANCY_H
#include <stdint.h>

#include "protocol_core.h"   /* PC_EXPORT */

#define OC_SECOND_SLOTS 60
#define OC_MINUTE_SLOTS (24 * 60)

typedef struct Occupancy Occupancy;
typedef struct {
    int64_t channel_id;
    double now, average, peak, low, peak_minute, noise;
    int has_peak_minute;
    int64_t calls;
} OcLoad;

PC_EXPORT Occupancy *oc_new(void);
PC_EXPORT void oc_free(Occupancy *o);
PC_EXPORT void oc_reset(Occupancy *o, const int64_t *channel_ids, int count);
/* confirmed: NULL = every open channel is confirmed */
PC_EXPORT void oc_update(Occupancy *o, const int64_t *open_ids, int open_count, const int64_t *confirmed_ids, int confirmed_count,
                         double now);
PC_EXPORT void oc_pause(Occupancy *o);
PC_EXPORT int oc_started(const Occupancy *o, double *at);
/* the loads of the last `window` minutes: one OcLoad per channel and shares[channel * window + minute] (NaN = not observed);
 * returns the channel count */
PC_EXPORT int oc_loads(const Occupancy *o, double now, int window, OcLoad *loads, double *shares);
/* the minute history (for the .npz file): [channel][1440] arrays and the per-minute ones */
PC_EXPORT void oc_get(const Occupancy *o, double *busy, int32_t *calls, double *seen, int64_t *stamp, double *noise);
PC_EXPORT void oc_set(Occupancy *o, const double *busy, const int32_t *calls, const double *seen, const int64_t *stamp, const double *noise);
#endif
