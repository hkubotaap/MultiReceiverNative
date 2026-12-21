/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The RF program's control socket (rf_control.c). */
#ifndef T98_RF_CONTROL_H
#define T98_RF_CONTROL_H
#include "ipc_tcp.h"
#include "rf_eye.h"
#include "rf_gain_loop.h"
#include "rf_monitors.h"

/* commands the pipeline thread carries out between two batches (it owns the front end, bank and correlator) */
typedef struct {
    CRITICAL_SECTION lock;
    int band, capture;
    double band_center_hz, capture_seconds;
    int band_channels;
    char capture_path[1024];   /* UTF-8 */
} Requests;

typedef struct {
    struct sockaddr_in address;
    Requests *requests;
    HANDLE thread;
    GainControl *gain;      /* NULL on a capture */
    EyeMonitor *eye;
    Monitors *monitors;
    void *frontend;
    int replay;
} Control;

/* connect to the supervisor's control endpoint (host:port) and apply its commands on a thread of their own */
int control_start(Control *c, const char *endpoint);
#endif
