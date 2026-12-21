/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The pi/4-DQPSK burst receiver in C (dqpsk_core.c): demodulation, bit decoding and the burst gate. */
#ifndef T98_DQPSK_CORE_H
#define T98_DQPSK_CORE_H
#include <stdint.h>

#ifdef _WIN32
#define DQC_EXPORT __declspec(dllexport)
#else
#define DQC_EXPORT __attribute__((visibility("default")))
#endif

typedef struct {
    int sync_bit_offset;
    int validated;           /* PICH: zero Viterbi cost, CRC-6 good, decimal digits, zero reserve */
    char csm[10];            /* 9 digits when validated */
    int viterbi_errors;
    int crc6_ok;
} DqIdentity;

typedef struct {
    long long sample_offset;       /* where the receiver was when the burst ended, in samples */
    double duration_s;
    int bit_count;
    const uint8_t* bits;
    double cfo_hz, concentration, phase_rms_deg;
    int identity_count;
    const DqIdentity* identities;
    int packet_count;
    const uint8_t* packets;        /* concatenated */
    const int* packet_sizes;
    int crc_failures;
} DqBurst;

typedef void (*DqBurstFn)(void* context, const DqBurst* burst);
typedef void (*DqActivityFn)(void* context, int active);
typedef struct DqReceiver DqReceiver;

DQC_EXPORT int dqc_demodulate(const float* iq, int n, uint8_t* bits, int cap, double* info);
DQC_EXPORT int dqc_decode_bits(const uint8_t* bits, int n, DqIdentity* ids, int max_ids, int* identities,
                               uint8_t* packets, int packet_cap, int* sizes, int max_packets, int* packet_count,
                               int* failures);
DQC_EXPORT DqReceiver* dqr_new(DqBurstFn on_burst, DqActivityFn on_activity, void* context);
DQC_EXPORT void dqr_free(DqReceiver* r);
DQC_EXPORT void dqr_reset(DqReceiver* r);
DQC_EXPORT void dqr_set_offset(DqReceiver* r, long long offset);
DQC_EXPORT int dqr_feed(DqReceiver* r, const float* iq, int n);
DQC_EXPORT void dqr_close(DqReceiver* r);
#endif
