/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The pi/4-DQPSK / RTCM3 data branches of the RF program (core/rf/dqpsk_receiver.py without Python):
 * a channel extractor per target frequency (frequency-translating FIR, rational resampler to 38.4 kHz) on the
 * corrected stream, an analysis thread each (the burst gate and demodulator of dqpsk_core.c) and the session
 * recorder (core.analysis.dqpsk_rtcm.SessionRecorder: channel.cf32, analysis.jsonl, validated.rtcm3,
 * metadata.json, the status snapshot). The plan's "dqpsk" block describes the targets. */
#ifndef T98_RF_DQPSK_H
#define T98_RF_DQPSK_H
#include <stddef.h>
#include <stdint.h>

#include "mini_json.h"

#ifdef RF_DQPSK_DLL
#define RFD_EXPORT __declspec(dllexport)
#else
#define RFD_EXPORT
#endif

typedef struct DqBranches DqBranches;

/* Builds the branches from the plan's "dqpsk" block; status_endpoint ("host:port") is where each one publishes.
 * NULL when the block has no targets or something failed (message on stderr). */
DqBranches *dqb_create(const Json *plan, const char *status_endpoint);
/* The corrected stream's next batch (complex floats, the branches' input rate) */
void dqb_feed(DqBranches *b, const float *iq, int n);
/* a band switch: fixed branches analyse only while tuned as they were built, the scan follows the new raster
 * (centre_hz = the new tuned centre, channel_count = its channels, now = the monotonic time) */
void dqb_retune_band(DqBranches *b, double centre_hz, int channel_count, double now);
/* the monitors' per-frame hook (MonPowers): the scan's detector; context = the DqBranches */
void dqb_on_powers(const double *powers_db, int channels, const double *last_detect, double now, void *context);
/* tests: the scan scheduler alone (see rf_dqpsk.c) */
RFD_EXPORT int dqb_scheduler_replay(int branches, int channels, const unsigned char *excluded, int frames, const double *powers,
                                    const unsigned char *sync_recent, const double *times, const int *confirm_branch,
                                    const double *confirm_time, int confirms, int *out, int out_cap);
void dqb_close(DqBranches *b);

/* tests: the fields of one RTCM3 packet as decode_packet's JSON (or the error row) into out; returns the length */
RFD_EXPORT int dqb_packet_fields_json(const uint8_t *packet, int size, char *out, int cap);
#endif
