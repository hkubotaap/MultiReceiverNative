/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The radio for rf_backend.exe (rf_radio.c). */
#ifndef T98_RF_RADIO_H
#define T98_RF_RADIO_H
#include "mini_json.h"

typedef struct {
    void *handle;
    int hackrf;
    double sample_rate;
} Radio;

/* open_source from the plan's "sdr" block; 0, or -1 with the reason in error */
int radio_open(Radio *r, const Json *sdr, const char *app_root, char *error, int size);
int radio_start(Radio *r);
/* up to count complex samples (waiting for all of them or the timeout): the count, 0, or -1 once the device failed */
int radio_read(Radio *r, float *out, int count, int timeout_ms);
void radio_failure(Radio *r, char *text, int size);
void radio_stats(Radio *r, unsigned long long out[4]);
int radio_set_tuner_gain(Radio *r, double db);
/* HackRF's stages {lna, vga, amp}: what the driver reports; and the writes (reductions first, AMP off first / on last) */
int radio_hackrf_stages(Radio *r, int out[3]);
int radio_set_hackrf_stages(Radio *r, const int want[3]);
/* the tuner's gain now (NaN when it cannot say) */
double radio_tuner_gain(Radio *r);
int radio_set_gain_mode(Radio *r, int agc);
int radio_set_frequency(Radio *r, double hz);
void radio_close(Radio *r);
#endif
