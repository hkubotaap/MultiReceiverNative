/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The auto gain's decisions for rf_backend.exe (rf_gain.c; core/rf/auto_gain.py). */
#ifndef T98_RF_GAIN_H
#define T98_RF_GAIN_H

#ifdef _WIN32
#define AG_EXPORT __declspec(dllexport)
#else
#define AG_EXPORT __attribute__((visibility("default")))
#endif

typedef struct {
    double saved;
    int has_saved, calm, block, watch;
} AgRestore;

typedef struct {
    double minimum_db, maximum_db, range_max_db, gain_db;
    int quiet_windows, hot_windows, call_hold;
    int decision;   /* index into DECISIONS (ag_decision_name), -1 = None */
    AgRestore restore;
} AgController;

/* HackRF's stage gains and its controller (core/rf/hackrf_gain.py): slow rises, immediate overload cuts, AMP hysteresis */
typedef struct { int lna, vga, amp; } HgGains;
typedef struct {
    HgGains saved;
    int has_saved, calm, block, watch;
} HgRestore;
typedef struct {
    HgGains gains;
    int quiet_windows, amp_cooldown;
    int decision;   /* index into DECISIONS, -1 = None */
    HgRestore restore;
} HgController;

AG_EXPORT double hg_total_db(HgGains gains);
/* HackRFGains.from_total: a total split over the IF and baseband stages (LNA on ties) */
AG_EXPORT HgGains hg_from_total(double total_db, int amp);
AG_EXPORT void hg_init(HgController *c, HgGains gains);
/* the backend calls this after every gain write with the read-back gains; reset_cooldown only for a manual change */
AG_EXPORT void hg_reset(HgController *c, HgGains gains, int reset_cooldown);
/* 1 with *next when the gains change */
AG_EXPORT int hg_update(HgController *c, double rms_dbfs, double clipped_fraction, HgGains *next);

#define CA_MAX_CHANNELS 512
typedef struct {
    long long last[CA_MAX_CHANNELS];
    int count, has_last, tail;
    double last_at;
} CallActivity;

const char *ag_decision_name(int decision);
AG_EXPORT void ag_init(AgController *c, double gain_db, double minimum_db, double maximum_db);
AG_EXPORT void ag_set_ceiling(AgController *c, int has_ceiling, double ceiling_db);
AG_EXPORT void ag_reset(AgController *c, double gain_db);
/* 1 with *gain when the gain changes */
AG_EXPORT int ag_fast_clip(AgController *c, double *gain);
AG_EXPORT int ag_update(AgController *c, double rms_dbfs, double clipped_fraction, int call_active, double *gain);
/* counted: 1 for the channels whose transmissions count, NULL for all */
AG_EXPORT int ca_update(CallActivity *a, const long long *counts, int n, double now, const unsigned char *counted);
#endif
