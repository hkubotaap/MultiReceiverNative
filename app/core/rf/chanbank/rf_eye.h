/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The RF program's アイパターン (rf_eye.c). */
#ifndef T98_RF_EYE_H
#define T98_RF_EYE_H
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <stddef.h>
#include <stdint.h>

#define EYE_MAX_CHANNELS 512

typedef void (*EyePublish)(int channel_id, const char *json, size_t size, void *context);

typedef struct {
    void *bank;
    int count, lookback_samples, include_idle, head, tail_count, buffer_size;
    double sps, next;
    unsigned char *chosen, *active, *queued;
    int *queue;
    float *buffer;
    double *wide;
    CRITICAL_SECTION lock;
    EyePublish publish;
    void *publish_context;
} EyeMonitor;

int eye_init(EyeMonitor *e, void *bank, int channels, double sps, int lookback_samples);
/* from the control thread */
void eye_set_channels(EyeMonitor *e, const int *channels, int count, int include_idle);
/* after each channel-bank call; returns the images sent */
int eye_update(EyeMonitor *e, const double *last_detect, double now);
#endif
