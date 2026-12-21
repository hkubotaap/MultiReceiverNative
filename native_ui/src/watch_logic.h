/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The controller's watching logic in C (the pure parts of app/band_patrol.py, call_notifier.py, iq_trigger.py and
 * health_watch.py), with the same results as those Python references (tests/test_watch_logic.py compares them).
 * ASCII digits only in the channel/frequency lists; absurd numbers (inf, nan, thousands of digits) are ignored
 * where the Python code would raise. */
#ifndef T98_WATCH_LOGIC_H
#define T98_WATCH_LOGIC_H
#include <stdint.h>

#include "protocol_core.h"   /* PC_EXPORT */

#define WL_CHANNELS 1024
#define WL_RECENT 512
#define WL_TEXT 40           /* longest csm / audio text kept */

/* ---- the channel/frequency target lists (iq_trigger.parse_targets and friends) ---- */
/* slots / frequencies (Hz): sorted, unique, up to cap each; returns the counts through the pointers */
PC_EXPORT void wl_parse_targets(const char *text, int *slots, int slot_cap, int *slot_count, int64_t *hz, int hz_cap, int *hz_count);
PC_EXPORT int wl_format_targets(const char *text, char *out, int cap);
/* a comma/space separated list: numeric tokens only (call_notifier.parse_user_codes), sorted, unique */
PC_EXPORT int wl_parse_user_codes(const char *text, int64_t *codes, int cap);
/* labels[i] (NULL = none) names slots[i]; any of the three lists may be empty */
PC_EXPORT int wl_summary_text(const int64_t *user_codes, int uc_count, const int *slots, const char *const *labels, int slot_count,
                              const int64_t *hz, int hz_count, char *out, int cap);
PC_EXPORT int wl_warning_text(int on, int uc_count, int slot_count, int hz_count, char *out, int cap);
/* the file tag: "trig_uc98_351.2125MHz" (user_code only when has_uc) */
PC_EXPORT int wl_file_tag(int has_uc, int64_t user_code, int64_t frequency_hz, char *out, int cap);

/* ---- band patrol ---- */
typedef struct { double arrived, last_active; int has_last_active; } PatrolState;
PC_EXPORT void wl_patrol_reset(PatrolState *s, double now);
PC_EXPORT int wl_patrol_due(PatrolState *s, double now, int dwell_sec, int hold, int hang_sec, int max_stay_sec, int active);

/* ---- call notifier (and the IQ trigger that uses it) ---- */
typedef struct {
    int channel_id, open;                 /* open: rx_status == "OPEN" */
    int has_freq; int64_t freq_hz;        /* frequency_of(channel) */
    int has_csm; char csm[WL_TEXT];       /* view.csm (empty = none) */
    int has_uc; int64_t user_code;        /* sacch["UserCode"] */
    int call_stat_secret;                 /* sacch["CallStat"] == 1 */
    int audio_key_wait;                   /* audio_status in ("Key required", "Replaying from start") */
} WlView;
typedef struct {
    int channel_id, reasons;              /* 1 frequency, 2 CSM, 4 user code */
    int has_csm; char csm[WL_TEXT];
    int has_uc; int64_t user_code;
    int encrypted;
} WlNotice;
typedef struct WlNotifier WlNotifier;
PC_EXPORT WlNotifier *wl_notifier_new(void);
PC_EXPORT void wl_notifier_free(WlNotifier *n);
PC_EXPORT void wl_notifier_clear_calls(WlNotifier *n);
/* frequencies / user codes / csm strings are the rules; returns the notices written to out (up to out_cap) */
PC_EXPORT int wl_notifier_update(WlNotifier *n, const WlView *views, int view_count, const int64_t *freqs, int freq_count,
                                 const int64_t *codes, int code_count, const char *const *csms, int csm_count, double now,
                                 double cooldown, WlNotice *out, int out_cap);

/* ---- health watcher ---- */
typedef struct {
    int stalled, has_freq_since, freq_alerted, quiet_alerted;
    double freq_since, last_active;
} HealthState;
/* alert keys written to keys[i] / text to title+body: 1 stall, 2 stall_recovered, 3 freq, 4 quiet */
PC_EXPORT void wl_health_reset(HealthState *s, double now);
PC_EXPORT int wl_health_update(HealthState *s, double now, int stall_on, int freq_hz, int quiet_minutes, int backend_stalled,
                               int has_freq_error, int freq_channels, double freq_estimate_hz, int active, int *keys,
                               char (*titles)[96], char (*bodies)[256], int cap);
#endif
