/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_RECEPTION_STATS_H
#define T98_RECEPTION_STATS_H
#include "listening_dsp.h"
#ifdef __cplusplus
extern "C" {
#endif
/* counts: received,lost,loss_unknown,voice,fec_bad,unknown,fec_unknown.
 * Ring codes: 0 bad/lost, 1 good, 2 unknown. State is caller-owned. All failures
 * precede commit, including uint64 overflow. percent[2] is full/short (NaN if
 * unknown). received and lost count 80-ms bursts; ring entries are 20-ms blocks. */
typedef struct {
    uint64_t counts[7],max_gap_ms;
    uint32_t head,count;
    uint8_t window[100];
} ReceptionState;
LISTENING_DSP_API uint32_t listening_dsp_reception_size(void);
LISTENING_DSP_API int listening_dsp_reception(ReceptionState*,int known,uint64_t missed,
    int32_t mode,int parity,const uint8_t* bad,uint32_t blocks,double* percent);
#ifdef __cplusplus
}
#endif
#endif
