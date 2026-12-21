/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The RF program's monitors (rf_monitors.c): spectrum, unknown signals, frequency error. */
#ifndef T98_RF_MONITORS_H
#define T98_RF_MONITORS_H
#include <stddef.h>
#include <stdint.h>

#include <fftw3.h>

#ifdef _WIN32
#define MON_EXPORT __declspec(dllexport)
#else
#define MON_EXPORT __attribute__((visibility("default")))
#endif

#define MON_FFT_SIZE 4096
#define MON_MAX_SEGMENTS 8
#define MON_MAX_CHANNELS 512
#define MON_FE_SAMPLES 20

typedef void (*MonPublish)(int channel_id, const char *json, size_t size, void *context);
/* the correlator's sync_detect_count and last_detect_at */
typedef void (*MonCounts)(long long *sync_detect_count, double *last_detect_at, void *context);
typedef long long (*MonOverflows)(void *context);
typedef double (*MonNow)(void *context);
/* each spectrum frame: the channels' power in dB (the raster's num_channels) and the correlator's last_detect_at */
typedef void (*MonPowers)(const double *powers_db, int channels, const double *last_detect, double now, void *context);
/* move the applied frequency correction to offset_hz (the radio retuned); 0 when done */
typedef int (*MonRetune)(double offset_hz, void *context);

typedef struct {
    double at[MON_FE_SAMPLES], offset[MON_FE_SAMPLES];
    int count, seen, order;
} FeHistory;

typedef struct {
    int channels, num_channels;
    int spectrum_on, unknown_on, freq_error_on;
    double rate, spacing, center_hz;
    double channel_offsets[MON_MAX_CHANNELS];
    int sparse;
    const double *squelch_db;     /* the channels' squelch now, or NULL */
    MonPublish publish;
    void *publish_context;
    MonCounts counts;
    void *counts_context;
    MonOverflows overflows;       /* NULL without a radio (no "ovf") */
    void *overflows_context;
    MonNow now;
    void *now_context;
    MonPowers on_powers;          /* the DQPSK scan's detector; NULL: none */
    void *on_powers_context;
    double scan_powers[MON_MAX_CHANNELS];
    MonRetune retune;             /* NULL: no automatic correction possible */
    void *retune_context;
    long long sync_counts[MON_MAX_CHANNELS];
    double last_detect[MON_MAX_CHANNELS];
    /* spectrum */
    float window[MON_FFT_SIZE], power[MON_FFT_SIZE];
    fftwf_complex *fft_in, *fft_out;
    fftwf_plan plan;
    float *pending;
    int pending_count, pending_cap;
    long long processed, sequence;
    double next_at;
    /* unknown signals */
    double powers[MON_MAX_CHANNELS], scratch[MON_MAX_CHANNELS], last_loud[MON_MAX_CHANNELS];
    double marked[MON_MAX_CHANNELS], sent_value[MON_MAX_CHANNELS];
    unsigned char loud[MON_MAX_CHANNELS], has_last_loud[MON_MAX_CHANNELS], sent_has[MON_MAX_CHANNELS];
    int above[MON_MAX_CHANNELS];
    int unknown_sent;
    double unknown_sent_at;
    /* frequency error */
    float *fe_ring;
    int fe_position, fe_filled, fe_active, fe_order;
    fftwf_complex *fe_in, *fe_out;
    fftwf_plan fe_plan;
    fftw_complex *small_in, *small_out;
    fftw_plan small_plan;
    int small_size;
    long long fe_last_counts[MON_MAX_CHANNELS];
    double rates[MON_MAX_CHANNELS];
    FeHistory fe_history[MON_MAX_CHANNELS];
    double fe_checked_at, fe_published_at, fe_settle_until;
    int fe_auto, fe_corrections, fe_has_waiting;
    double fe_applied, fe_last_change_at, fe_retry_after, fe_waiting_since;
} Monitors;

/* channels: the correlator's chains; num_channels: the band's raster (the spectrum, marks and estimates) */
int mon_init(Monitors *m, int channels, int num_channels, double rate, double spacing, double center_hz,
             double applied_hz, int fe_auto, double now);
/* the corrected batch (complex float32 pairs) after each front-end call */
void mon_feed(Monitors *m, const float *corrected, int n, double now);
void mon_destroy(Monitors *m);
/* spectrum.measure into db (MON_FFT_SIZE values, DC centred); 0 for too few samples */
/* a band switch (switch_band / FrequencyErrorMonitor._apply_band / the unknown-signal tracker's reset) */
void mon_switch_band(Monitors *m, int num_channels, double center_hz, double applied_hz, double now);
MON_EXPORT int mon_spectrum_measure(Monitors *m, const float *samples, int n, float *db);
MON_EXPORT uint16_t mon_half(float value);
#endif
