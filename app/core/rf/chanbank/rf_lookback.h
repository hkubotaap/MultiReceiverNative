/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The call-head search for the C correlator (rf_lookback.c). */
#ifndef T98_RF_LOOKBACK_H
#define T98_RF_LOOKBACK_H
#include <stddef.h>
#include <stdint.h>

#include "protocol_core.h"

#define LB_FRAME 192

typedef struct {   /* what the correlator keeps of find_sync_burst's diagnostics (for BurstCombiner) */
    int has_fit;
    double fit, before_end_s;
    float frame[LB_FRAME];
    double tch1_soft[144];
} LbDiagnostics;

typedef struct {
    float frame[LB_FRAME];   /* the burst (+-1/+-3, polarity normalized) */
    long long start;         /* its start sample in the searched samples */
    char csm[16];
    int combined;
} LbFound;

typedef struct {   /* find_sync_burst's scratch, kept between searches */
    double *rows, *dc, *gain, *fit;
    size_t rows_bytes;
    int counts[32];
    int *phase, *position, cap;
    void *cand, *clean;
    int cand_cap, clean_cap;
    int *keys, *tries, keys_cap;
} LbWork;

typedef struct {
    double at;
    double soft[144];
} LbFailed;

typedef struct {
    char csm[16];
    double at;
} LbKnown;

typedef struct {
    LbFailed failed[12];
    int failed_count;
    LbKnown *known;
    int known_count, known_cap;
} LbChannel;

typedef struct {
    LbChannel *channels;
    int count;
} LbCombiner;

double lb_py_round(double x, int digits);
/* decode_sync_burst: 1 with pich when frame is a sync burst with a good PICH and a decimal CSM */
int lb_decode_sync_burst(const float *frame, PcPich *pich);
/* find_sync_burst(x, sps, 1.0, diagnostics) on x (the symbol gain applied): 1 found, 0 none, -1 out of memory */
int lb_find(LbWork *w, const double *x, int n, double sps, LbDiagnostics *diag, LbFound *found);
void lb_work_free(LbWork *w);
/* synth_sync_burst(frame, csm) */
void lb_synth(const float *frame, const char *csm, float *out);

LbCombiner *lb_combiner_new(int channels);
void lb_combiner_free(LbCombiner *b);
void lb_learn(LbCombiner *b, int channel, const char *csm, double now);
void lb_forget_failed(LbCombiner *b, int channel);
/* BurstCombiner.combine: 1 with csm_out (16 bytes) when the burst plus kept ones decodes */
int lb_combine(LbCombiner *b, int channel, const double *soft, double fit, double now, char *csm_out);
#endif
