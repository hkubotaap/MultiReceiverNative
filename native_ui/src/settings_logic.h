/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The controller's connection settings in C (the pure parts of app/rf_settings.py, dqpsk_settings.py and
 * dqpsk_overlay.DqpskActivity), with the same results as those Python references (tests/test_settings_logic.py). */
#ifndef T98_SETTINGS_LOGIC_H
#define T98_SETTINGS_LOGIC_H
#include <stdint.h>

#include "protocol_core.h"   /* PC_EXPORT */

/* A stored preference as the controller's get(name, default) returns it: tag 0 none, 1 bool, 2 other (text = str(value)) */
typedef struct { int tag; int flag; char text[320]; } SlRaw;

typedef struct {
    char mode[16], client_host[256], listen_host[256], iq_format[16], token[320];
    int correct_iq;
    int64_t port, max_clients;
} SlRf;

/* raw[8] in rf_settings.DEFAULTS order: mode, correct_iq, client_host, listen_host, port, max_clients, iq_format, token */
PC_EXPORT void sl_rf_read(const SlRaw *raw, SlRf *out);
/* 0 = valid; 1 = token shorter than 16 bytes; 2 = empty host or a host with white space (local mode: always 0) */
PC_EXPORT int sl_rf_validate(const SlRf *values);
PC_EXPORT int sl_rf_hint(const char *mode, const char *iq_format, char *out, int cap);
PC_EXPORT int sl_rf_host_tip(const char *mode, char *out, int cap);
/* the RF part of the backend arguments, NUL-separated into out (count returned); squelch / remote_profile as text */
PC_EXPORT int sl_rf_start_arguments(const SlRf *values, const char *remote_profile, const char *squelch, char *out, int cap);

typedef struct {
    int enabled, scan, save_data, save_iq;
    char frequencies[320], directory[320];
} SlDqpsk;
/* raw[6] in dqpsk_settings.DEFAULTS order: enabled, frequencies, scan, directory, save_data, save_iq */
PC_EXPORT void sl_dqpsk_read(const SlRaw *raw, SlDqpsk *out);
/* The arguments (NUL-separated, count returned); -1 when the fixed frequencies are unusable (1..8 MHz values, finite, > 0;
 * needed unless only the scan is used); cap too small -2 */
PC_EXPORT int sl_dqpsk_backend_args(const SlDqpsk *values, char *out, int cap);

/* DqpskActivity: which DQPSK targets are on the air */
typedef struct SlActivity SlActivity;
PC_EXPORT SlActivity *sl_activity_new(void);
PC_EXPORT void sl_activity_free(SlActivity *a);
PC_EXPORT void sl_activity_clear(SlActivity *a);
/* states: count entries (frequency, confirmed bursts, burst seconds); on_air[i] = 1 for those on the air at now */
PC_EXPORT void sl_activity_update(SlActivity *a, const int64_t *frequencies, const int64_t *bursts, const double *seconds,
                                  int count, double now, int *on_air);
#endif
