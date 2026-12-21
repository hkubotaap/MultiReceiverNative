/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The RF program's gain control (rf_gain_loop.c). */
#ifndef T98_RF_GAIN_LOOP_H
#define T98_RF_GAIN_LOOP_H
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <stddef.h>

#include "mini_json.h"
#include "rf_gain.h"
#include "rf_radio.h"

typedef void (*GcPublish)(int channel_id, const char *json, size_t size, void *context);
typedef void (*GcCounts)(long long *sync_detect_count, void *context);

typedef struct {
    Radio *radio;
    void *bank;
    int channels;
    /* the status texts (a publisher of their own, as run_auto_gain's) and the correlator's sync counts */
    GcPublish publish;
    void *publish_context;
    GcCounts counts;
    void *counts_context;
    /* the level meter's two windows */
    CRITICAL_SECTION meter_lock;
    double power;
    long long clipped, count, fast_clipped, fast_count;
    /* the gain */
    CRITICAL_SECTION gain_lock;
    int auto_gain, hw_agc, has_agc, device_agc, hackrf;
    double current_gain, gain_value, reference_gain, base_squelch, squelch_db;
    AgController controller;
    HgController hg;   /* HackRF: the stage controller, and the stages the driver last reported (source.hackrf_gains) */
    HgGains stages;
    CallActivity calls;
    unsigned char *counted;
    /* set_call_channels: raster Hz and "only", turned into counted channels of the band (center, spacing) */
    double *call_freqs;
    int call_count, call_only, num_channels, replay;
    double center_hz, spacing;
    double channel_offsets[512];
    int sparse;
    long long *sync_counts;
    int has_fast_cut;
    double fast_cut_from;
    long long sequence;
    HANDLE stop, threads[2];
} GainControl;

/* the measured chunk (complex float32 pairs), from the pipeline thread */
void gc_measure(GainControl *g, const float *iq, int n);
/* from the plan's "gain" block; starts the 1 s and the 0.1 s loops (the callbacks set before) */
int gc_start(GainControl *g, const Json *plan, Radio *radio, void *bank, int channels);
void gc_stop(GainControl *g);
/* the control socket's commands (any thread) */
void gc_set_squelch(GainControl *g, double threshold_db);
void gc_set_gain_control(GainControl *g, int auto_gain, double gain_db, int hardware_agc);
/* MSG_HACKRF_GAIN (set_hackrf_gain_control): the stages are checked by the caller */
void gc_set_hackrf_gain_control(GainControl *g, int auto_gain, int lna, int vga, int amp);
void gc_set_auto_gain_options(GainControl *g, int call_hold, double max_gain_db);
void gc_set_call_channels(GainControl *g, const double *frequencies, int count, int only);
#endif
