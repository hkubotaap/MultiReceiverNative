/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The RF program's gain control: the input level meter (_InputLevelMeter), run_auto_gain's 1 s loop and
 * run_fast_clip's 0.1 s loop of std_t98_30ch_multi_rf_backend.py, the gain writes (_set_gain,
 * _follow_hardware_gain), the squelch that follows the gain (_apply_squelch), the gain log and the gain_state
 * status texts. The decisions are rf_gain.c's: one-stage gain (RTL-SDR, the test device) and HackRF's three stages
 * (_set_hackrf_gains, the hackrf_gain status). Windows threads. */
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#define _CRT_SECURE_NO_WARNINGS   /* the gain log is opened, appended to and closed in place */
#include "rf_gain_loop.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/timeb.h>
#include <time.h>

#include "py_float.h"

int lm_measure(const float *iq, int n, int stride, float clip, double *out_power, long long *out_counts);
void cb_set_threshold(void *bank, double squelch_db);

#define FAST_CLIP_TICK_MS 100
#define FAST_CLIP_FRACTION (0.001 * 10)
#define FAST_CLIP_SETTLE_SECONDS 0.25
#define GAIN_LOG_MAX_BYTES (2 * 1024 * 1024)

static double now_monotonic(void) { return (double)((long long)GetTickCount64() * 1000000) / 1e9; }   /* time.monotonic() (Python 3.12) */

/* ---- the level meter ---------------------------------------------------------------------------------------- */

void gc_measure(GainControl *g, const float *iq, int n) {   /* _InputLevelMeter.measure: samples[::16] */
    double power = 0.0;
    long long counts[2] = {0, 0};
    lm_measure(iq, n, 16, 0.98f, &power, counts);
    if (!counts[1]) return;
    EnterCriticalSection(&g->meter_lock);
    g->power += power;
    g->clipped += counts[0], g->count += counts[1];
    g->fast_clipped += counts[0], g->fast_count += counts[1];
    LeaveCriticalSection(&g->meter_lock);
}

static int snapshot(GainControl *g, double *rms_dbfs, double *clip) {
    double power;
    long long clipped, count;
    EnterCriticalSection(&g->meter_lock);
    power = g->power, clipped = g->clipped, count = g->count;
    g->power = 0.0, g->clipped = g->count = 0;
    LeaveCriticalSection(&g->meter_lock);
    if (!count) return 0;
    *rms_dbfs = 10 * log10(power / count > 1e-12 ? power / count : 1e-12);
    *clip = (double)clipped / count;
    return 1;
}

static int fast_snapshot(GainControl *g, double *clip) {
    long long clipped, count;
    EnterCriticalSection(&g->meter_lock);
    clipped = g->fast_clipped, count = g->fast_count;
    g->fast_clipped = g->fast_count = 0;
    LeaveCriticalSection(&g->meter_lock);
    if (!count) return 0;
    *clip = (double)clipped / count;
    return 1;
}

static void meter_reset(GainControl *g) {
    EnterCriticalSection(&g->meter_lock);
    g->power = 0.0;
    g->clipped = g->count = g->fast_clipped = g->fast_count = 0;
    LeaveCriticalSection(&g->meter_lock);
}

/* ---- gain and squelch ----------------------------------------------------------------------------------------- */

static int counted_channels(GainControl *g);

static void apply_squelch(GainControl *g) {   /* _apply_squelch */
    double base = g->base_squelch < -100.0 ? -100.0 : g->base_squelch > 0.0 ? 0.0 : g->base_squelch;
    double threshold = base + g->current_gain - g->reference_gain;
    if (threshold > 0.0) threshold = 0.0;
    g->squelch_db = threshold;
    if (g->bank) cb_set_threshold(g->bank, threshold);
}

static void set_gain(GainControl *g, double gain_db) {   /* _set_gain with ConfiguredSource.set_gain (one stage) */
    double actual = NAN;
    g->gain_value = gain_db;
    if (!(g->has_agc && g->device_agc)) {
        if (radio_set_tuner_gain(g->radio, gain_db)) {
            fprintf(stderr, "Could not set SDR gain to %g dB\n", gain_db);
            ag_reset(&g->controller, g->current_gain);
            return;
        }
    }
    if (!(g->hw_agc && g->has_agc)) actual = radio_tuner_gain(g->radio);
    g->current_gain = isnan(actual) ? gain_db : actual;
    if (!isnan(actual) && fabs(g->current_gain - gain_db) >= .05) {
        /* keep the controller on the device's value (_clamp) */
        const double below = g->controller.maximum_db < g->current_gain ? g->controller.maximum_db : g->current_gain;
        g->controller.gain_db = g->controller.minimum_db > below ? g->controller.minimum_db : below;
    }
    apply_squelch(g);
}

static void follow_hardware_gain(GainControl *g) {   /* _follow_hardware_gain */
    const double actual = radio_tuner_gain(g->radio);
    if (isnan(actual) || fabs(actual - g->current_gain) < 0.05) return;
    g->current_gain = actual;
    apply_squelch(g);
}

static void set_hackrf_gains(GainControl *g, HgGains want) {   /* _set_hackrf_gains */
    int stages[3] = {want.lna, want.vga, want.amp != 0}, actual[3];
    if (radio_set_hackrf_stages(g->radio, stages))
        fprintf(stderr, "Could not set HackRF gains: lna %d, vga %d, amp %d\n", want.lna, want.vga, want.amp != 0);
    /* a failed multi-stage write can still have changed one stage: take what the driver reports */
    if (!radio_hackrf_stages(g->radio, actual)) g->stages.lna = actual[0], g->stages.vga = actual[1], g->stages.amp = actual[2] != 0;
    g->current_gain = hg_total_db(g->stages);
    hg_reset(&g->hg, g->stages, 0);
    apply_squelch(g);
}

static void log_gain(const char *decision, double before, double after, double clipped, const double *rms,
                     const int *call) {   /* _log_gain_event */
    char path[MAX_PATH * 3], old[MAX_PATH * 3 + 8], stamp[32], line[256];
    const char *custom = getenv("STD_T98_GAIN_LOG");
    FILE *f;
    struct __timeb64 now;
    struct tm local;
    if (custom && *custom) snprintf(path, sizeof path, "%s", custom);
    else {
        char temp[MAX_PATH];
        GetTempPathA(MAX_PATH, temp);
        snprintf(path, sizeof path, "%sstd-t98-gain.log", temp);
    }
    if ((f = fopen(path, "rb"))) {
        long size;
        fseek(f, 0, SEEK_END);
        size = ftell(f);
        fclose(f);
        if (size > GAIN_LOG_MAX_BYTES) {
            snprintf(old, sizeof old, "%s.old", path);
            MoveFileExA(path, old, MOVEFILE_REPLACE_EXISTING);
        }
    }
    _ftime64_s(&now);
    localtime_s(&local, &now.time);
    strftime(stamp, sizeof stamp, "%Y-%m-%d %H:%M:%S", &local);
    snprintf(line, sizeof line, "%s.%03d %s %g->%gdB clip=%.2f%%", stamp, now.millitm, decision, before, after,
             clipped * 100);
    if ((f = fopen(path, "a"))) {
        fputs(line, f);
        if (rms) fprintf(f, " rms=%.1fdBFS", *rms);
        if (call) fprintf(f, " call=%d", *call ? 1 : 0);
        fputs("\n", f);
        fclose(f);
    }
}

/* ---- the loops ------------------------------------------------------------------------------------------------ */

static void put_float(char **o, double x) { *o += pf_json(x, *o, 64); }

static void publish_state(GainControl *g, double rms, double clip, double before, int decision, int call) {
    char text[1024], *o = text;
    const int software = !g->hackrf;
    const int quiet = g->hackrf ? g->hg.quiet_windows : g->controller.quiet_windows;
    const char *name = ag_decision_name(decision);
    o += sprintf(o, "{\"gain_state\":{\"seq\":%lld,\"rms_dbfs\":", ++g->sequence);
    put_float(&o, pf_round(rms, 2));
    o += sprintf(o, ",\"clip\":");
    put_float(&o, clip);
    o += sprintf(o, ",\"gain_db\":");
    put_float(&o, g->current_gain);
    o += sprintf(o, ",\"step_db\":");
    put_float(&o, pf_round(g->current_gain - before, 2));
    o += sprintf(o, ",\"auto\":%s,\"hw_agc\":%s,\"hackrf\":%s,\"decision\":", g->auto_gain ? "true" : "false",
                 g->hw_agc ? "true" : "false", g->hackrf ? "true" : "false");
    o += name ? sprintf(o, "\"%s\"", name) : sprintf(o, "null");
    o += sprintf(o, ",\"quiet\":%d,\"restore_to\":", g->auto_gain ? quiet : 0);
    if (g->auto_gain && g->hackrf && g->hg.restore.has_saved) put_float(&o, hg_total_db(g->hg.restore.saved));
    else if (g->auto_gain && !g->hackrf && g->controller.restore.has_saved) put_float(&o, g->controller.restore.saved);
    else o += sprintf(o, "null");
    o += sprintf(o, ",\"squelch_db\":");
    put_float(&o, g->squelch_db);
    o += sprintf(o, ",\"call\":%s,\"call_hold\":%s,\"ceiling_db\":", call ? "true" : "false",
                 software && g->controller.call_hold ? "true" : "false");
    if (software && g->controller.maximum_db != g->controller.range_max_db) put_float(&o, g->controller.maximum_db);
    else o += sprintf(o, "null");
    o += sprintf(o, "}}");
    if (g->publish) g->publish(0, text, (size_t)(o - text), g->publish_context);
}

static DWORD WINAPI auto_gain_loop(LPVOID argument) {   /* run_auto_gain */
    GainControl *g = (GainControl *)argument;
    while (WaitForSingleObject(g->stop, 1000) == WAIT_TIMEOUT) {
        double rms = 0, clip = 0, before, gain;
        int measured = snapshot(g, &rms, &clip), call = 0, decision = -1;
        if (g->counts) {
            g->counts(g->sync_counts, g->counts_context);
            int counted;
            EnterCriticalSection(&g->gain_lock);
            counted = counted_channels(g);
            LeaveCriticalSection(&g->gain_lock);
            call = ca_update(&g->calls, g->sync_counts, g->channels, now_monotonic(), counted ? g->counted : NULL);
        }
        int fast;
        EnterCriticalSection(&g->gain_lock);
        /* a fast clip cut since the last window is reported as this window's step */
        fast = g->has_fast_cut;
        before = fast ? g->fast_cut_from : g->current_gain;
        g->has_fast_cut = 0;
        if (g->hw_agc) follow_hardware_gain(g);
        if (g->auto_gain && measured && g->hackrf) {
            HgGains next;
            g->hg.decision = -1;
            if (hg_update(&g->hg, rms, clip, &next)) {
                const double step_from = g->current_gain;
                decision = g->hg.decision;
                set_hackrf_gains(g, next);
                log_gain(ag_decision_name(decision), step_from, g->current_gain, clip, &rms, &call);
            }
            decision = g->hg.decision;
        } else if (g->auto_gain && measured) {
            int changed;
            g->controller.decision = -1;
            changed = ag_update(&g->controller, rms, clip, call, &gain);
            decision = g->controller.decision;
            if (changed) {
                const double step_from = g->current_gain;
                set_gain(g, gain);
                log_gain(ag_decision_name(decision), step_from, g->current_gain, clip, &rms, &call);
            }
        }
        if (fast && decision != 0 && decision != 1 && decision != 9) decision = 0;   /* clip, hot, ceiling */
        if (measured) publish_state(g, rms, clip, before, decision, call);
        if (g->hackrf && g->publish) {   /* {"hackrf_gain": the stages and the mode} every second */
            char text[160];
            const int n = snprintf(text, sizeof text, "{\"hackrf_gain\":{\"lna_gain\":%d,\"vga_gain\":%d,\"amp\":%s,\"auto\":%s}}",
                                   g->stages.lna, g->stages.vga, g->stages.amp ? "true" : "false", g->auto_gain ? "true" : "false");
            g->publish(0, text, (size_t)n, g->publish_context);
        }
        LeaveCriticalSection(&g->gain_lock);
    }
    return 0;
}

static DWORD WINAPI fast_clip_loop(LPVOID argument) {   /* run_fast_clip */
    GainControl *g = (GainControl *)argument;
    double settle_until = 0.0;
    while (WaitForSingleObject(g->stop, FAST_CLIP_TICK_MS) == WAIT_TIMEOUT) {
        double clipped, before, gain;
        if (!fast_snapshot(g, &clipped) || clipped < FAST_CLIP_FRACTION || now_monotonic() < settle_until) continue;
        EnterCriticalSection(&g->gain_lock);
        if (!(g->auto_gain && !g->hackrf && !g->hw_agc)) {
            LeaveCriticalSection(&g->gain_lock);
            continue;
        }
        before = g->current_gain;
        if (!ag_fast_clip(&g->controller, &gain)) {
            LeaveCriticalSection(&g->gain_lock);
            continue;
        }
        set_gain(g, gain);
        if (!g->has_fast_cut) g->has_fast_cut = 1, g->fast_cut_from = before;
        meter_reset(g);
        settle_until = now_monotonic() + FAST_CLIP_SETTLE_SECONDS;
        LeaveCriticalSection(&g->gain_lock);
        log_gain("clip_fast", before, g->current_gain, clipped, NULL, NULL);
    }
    return 0;
}

int gc_start(GainControl *g, const Json *plan, Radio *radio, void *bank, int channels) {
    const Json *counted = json_get(plan, "counted_channels"), *ceiling = json_get(plan, "ceiling_db"), *item;
    InitializeCriticalSection(&g->meter_lock);
    InitializeCriticalSection(&g->gain_lock);
    g->radio = radio, g->bank = bank, g->channels = channels;
    g->auto_gain = json_number(json_get(plan, "auto"), 0) != 0;
    g->hw_agc = json_number(json_get(plan, "hw_agc"), 0) != 0;
    g->has_agc = json_number(json_get(plan, "has_agc"), 0) != 0;
    g->device_agc = g->hw_agc;
    g->hackrf = json_number(json_get(plan, "hackrf"), 0) != 0;
    g->current_gain = g->gain_value = json_number(json_get(plan, "current_gain"), 0);
    g->reference_gain = json_number(json_get(plan, "reference_gain"), 0);
    g->base_squelch = json_number(json_get(plan, "base_squelch"), -100);
    ag_init(&g->controller, g->current_gain, json_number(json_get(plan, "minimum_db"), 0),
            json_number(json_get(plan, "maximum_db"), 100));
    g->controller.call_hold = json_number(json_get(plan, "call_hold"), 0) != 0;
    ag_set_ceiling(&g->controller, ceiling && ceiling->type == JSON_NUMBER, json_number(ceiling, 0));
    g->counted = (unsigned char *)calloc((size_t)channels, 1);
    if (counted && counted->type == JSON_ARRAY) {   /* as the plan had them: kept as an "only" list of indexes */
        g->call_freqs = (double *)malloc((size_t)(counted->count ? counted->count : 1) * sizeof(double));
        for (item = counted->child; item; item = item->next)
            if (g->call_freqs) g->call_freqs[g->call_count++] = g->center_hz + (g->sparse ? g->channel_offsets[(int)item->number] : (item->number - g->num_channels / 2) * g->spacing);
        g->call_only = 1;
    }
    g->sync_counts = (long long *)calloc((size_t)channels, sizeof(long long));
    if (g->hackrf) {   /* the gain starts from the stages the driver reports after the open */
        int stages[3];
        memset(&g->stages, 0, sizeof g->stages);
        if (!radio_hackrf_stages(radio, stages)) g->stages.lna = stages[0], g->stages.vga = stages[1], g->stages.amp = stages[2] != 0;
        g->current_gain = g->reference_gain = g->gain_value = hg_total_db(g->stages);
        hg_init(&g->hg, g->stages);
    }
    apply_squelch(g);
    g->stop = CreateEventW(NULL, TRUE, FALSE, NULL);
    g->threads[0] = CreateThread(NULL, 0, auto_gain_loop, g, 0, NULL);
    g->threads[1] = CreateThread(NULL, 0, fast_clip_loop, g, 0, NULL);
    return g->stop && g->threads[0] && g->threads[1] ? 0 : -1;
}

void gc_stop(GainControl *g) {
    if (g->stop) {
        SetEvent(g->stop);
        WaitForMultipleObjects(2, g->threads, TRUE, 3000);
    }
}

/* ---- the control socket's commands ------------------------------------------------------------------------- */

void gc_set_squelch(GainControl *g, double threshold_db) {   /* set_squelch_threshold */
    EnterCriticalSection(&g->gain_lock);
    g->base_squelch = threshold_db;
    apply_squelch(g);
    LeaveCriticalSection(&g->gain_lock);
}

void gc_set_gain_control(GainControl *g, int auto_gain, double gain_db, int hardware_agc) {   /* set_gain_control */
    int use_hardware;
    if (g->replay || !isfinite(gain_db)) return;
    if (g->hackrf) {   /* set_gain_control: the total split over the stages, AMP off */
        const HgGains split = hg_from_total(gain_db, 0);
        gc_set_hackrf_gain_control(g, auto_gain, split.lna, split.vga, split.amp);
        return;
    }
    EnterCriticalSection(&g->gain_lock);
    use_hardware = auto_gain && hardware_agc && g->has_agc;
    if (g->has_agc) {   /* ConfiguredSource.set_gain_mode */
        g->device_agc = use_hardware;
        radio_set_gain_mode(g->radio, use_hardware);
        if (!use_hardware) radio_set_tuner_gain(g->radio, g->gain_value);
    }
    g->hw_agc = use_hardware;
    g->auto_gain = auto_gain && !use_hardware;
    if (!auto_gain) set_gain(g, gain_db < 0.0 ? 0.0 : gain_db > 100.0 ? 100.0 : gain_db);
    else if (g->auto_gain) follow_hardware_gain(g);
    ag_reset(&g->controller, g->current_gain);
    LeaveCriticalSection(&g->gain_lock);
}

void gc_set_hackrf_gain_control(GainControl *g, int auto_gain, int lna, int vga, int amp) {   /* set_hackrf_gain_control */
    HgGains want;
    if (g->replay || !g->hackrf) return;
    want.lna = lna, want.vga = vga, want.amp = amp != 0;
    EnterCriticalSection(&g->gain_lock);
    g->auto_gain = auto_gain != 0;
    if (!auto_gain) set_hackrf_gains(g, want);
    hg_reset(&g->hg, g->stages, 1);
    LeaveCriticalSection(&g->gain_lock);
}

void gc_set_auto_gain_options(GainControl *g, int call_hold, double max_gain_db) {   /* set_auto_gain_options */
    EnterCriticalSection(&g->gain_lock);
    if (!g->hackrf) {
        g->controller.call_hold = call_hold;
        ag_set_ceiling(&g->controller, 1, max_gain_db);
    }
    LeaveCriticalSection(&g->gain_lock);
}

void gc_set_call_channels(GainControl *g, const double *frequencies, int count, int only) {   /* set_call_channels */
    double *copy = count ? (double *)malloc((size_t)count * sizeof(double)) : NULL;
    if (count && !copy) return;
    if (count) memcpy(copy, frequencies, (size_t)count * sizeof(double));
    EnterCriticalSection(&g->gain_lock);
    free(g->call_freqs);
    g->call_freqs = copy, g->call_count = count, g->call_only = only;
    LeaveCriticalSection(&g->gain_lock);
}

/* _counted_call_channels into g->counted; 0 when every channel counts (None) */
static int counted_channels(GainControl *g) {
    int i;
    if (!g->call_count && !g->call_only) return 0;
    if (!g->counted) return 0;
    for (i = 0; i < g->channels; ++i) g->counted[i] = g->call_only ? 0 : (i < g->num_channels);
    for (i = 0; i < g->call_count; ++i) {
        const long long hz = (long long)nearbyint(g->call_freqs[i]);
        int index = (int)nearbyint(((double)hz - g->center_hz) / g->spacing) + g->num_channels / 2;
        if (g->sparse) {
            index = -1;
            for (int ch = 0; ch < g->num_channels; ++ch)
                if (fabs((double)hz - g->center_hz - g->channel_offsets[ch]) < 1.0) { index = ch; break; }
        }
        if (index >= 0 && index < g->channels) g->counted[index] = (unsigned char)g->call_only;
    }
    return 1;
}
