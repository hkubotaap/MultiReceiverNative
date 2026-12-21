/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The audio service's call-state machines in C (app/core/audio/call_boundary.py and the secret-key search
 * bookkeeping of std_t98_multi_audio_service.py), with the same results as those Python references. */
#ifndef T98_CALL_STATE_H
#define T98_CALL_STATE_H
#include <stdint.h>

#include "protocol_core.h"   /* PC_EXPORT */

#define CS_CHANNELS 1024     /* channel ids 0..1023 */
#define CS_KINDS 4           /* kinds 0..3 (the service uses codec, mode, uc) */
#define CS_WINDOW_MAX 10     /* SECRET_MAX_WINDOW_BURSTS */
#define CS_BURST_MAX 64      /* bytes of one burst's payload in the window */

typedef struct ChangeConfirm ChangeConfirm;
typedef struct SecretWindow SecretWindow;

/* ChangeConfirm: a value that differs from the adopted one is accepted only after `required` identical
 * observations in a row. has_value == 0 (no information) neither counts nor cancels. */
PC_EXPORT ChangeConfirm *cc_new(int required);
PC_EXPORT void cc_free(ChangeConfirm *cc);
PC_EXPORT int cc_observe(ChangeConfirm *cc, int channel, int kind, int has_current, int64_t current,
                         int has_value, int64_t value);
PC_EXPORT int cc_deviating(const ChangeConfirm *cc, int channel, int kind);
PC_EXPORT void cc_reset(ChangeConfirm *cc, int channel);   /* all kinds of the channel */

/* SecretWindow: one channel's secret session (id, active, key, pending request) and its last bursts. */
PC_EXPORT SecretWindow *sw_new(int min_bursts, int max_bursts, int recheck_interval);
PC_EXPORT void sw_free(SecretWindow *w);
PC_EXPORT void sw_start(SecretWindow *w);                   /* id++, active, no pending, window cleared */
PC_EXPORT void sw_stop(SecretWindow *w);
PC_EXPORT void sw_clear(SecretWindow *w);
PC_EXPORT int sw_push(SecretWindow *w, const uint8_t *data, int size);   /* oldest dropped beyond max; 0 if too long */
PC_EXPORT int sw_count(const SecretWindow *w);
PC_EXPORT int sw_burst(const SecretWindow *w, int index, uint8_t *out, int cap);   /* oldest first; size or -1 */
PC_EXPORT int64_t sw_get(const SecretWindow *w, int field);
PC_EXPORT void sw_set(SecretWindow *w, int field, int64_t value);
/* A key request is due: the last min (first request) or max (re-check) bursts, joined into out; returns the number of
 * bursts (0 = none due) with the bytes written to out (size in *size). */
PC_EXPORT int sw_request(const SecretWindow *w, int64_t burst_index, uint8_t *out, int cap, int *size);
PC_EXPORT void sw_sent(SecretWindow *w, int64_t burst_index);   /* pending, last request */
#endif
