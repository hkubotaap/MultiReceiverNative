/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The radio for rf_backend.exe: sdrio.dll (core/rf/sdrio) loaded at run time, opened and set up as
 * core/rf/sdr_source.open_source does from the pipeline plan's "sdr" block. Windows. */
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include "rf_radio.h"

#include <math.h>
#include <stdio.h>
#include <string.h>
#include <windows.h>

typedef int (*FnLoad)(int, const char *);
typedef void *(*FnOpen)(int, const char *, int, unsigned, unsigned, char *, int);
typedef void (*FnClose)(void *);
typedef int (*FnSetDouble)(void *, double);
typedef double (*FnGetDouble)(void *);
typedef int (*FnSetBandwidth)(void *, double, double *);
typedef int (*FnSetInt)(void *, int);
typedef int (*FnSetStage)(void *, int, int);
typedef void (*FnGetStages)(void *, int *);
typedef int (*FnHandle)(void *);
typedef int (*FnRead)(void *, void *, int, int, int);
typedef void (*FnStats)(void *, unsigned long long *);
typedef int (*FnFailed)(void *, char *, int);

static struct {
    HMODULE module;
    FnLoad load;
    FnOpen open;
    FnClose close;
    FnSetDouble set_sample_rate, set_frequency, set_freq_correction, set_tuner_gain;
    FnGetDouble get_sample_rate, get_tuner_gain;
    FnSetBandwidth set_bandwidth;
    FnSetInt set_bias, set_gain_mode;
    FnSetStage set_hackrf_stage;
    FnGetStages get_hackrf_stages;
    FnHandle start, stop;
    FnRead read;
    FnStats stats;
    FnFailed failed;
} sio;

#define NOT_SUPPORTED (-100)

static int kind_of(const char *driver) {
    return !strcmp(driver, "rtlsdr") ? 0 : !strcmp(driver, "hackrf") ? 1 : !strcmp(driver, "test") ? 2 : -1;
}

static int load(const char *app_root, char *error, int size) {
    char path[1024];
    wchar_t wide[1024];
    if (sio.module) return 0;
    snprintf(path, sizeof path, "%s\\core\\rf\\sdrio\\sdrio.dll", app_root);
    MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 1024);
    if (!(sio.module = LoadLibraryExW(wide, NULL, LOAD_WITH_ALTERED_SEARCH_PATH)))
        return snprintf(error, (size_t)size, "cannot load %s", path), -1;
#define FN(field, type, name) if (!(sio.field = (type)(void *)GetProcAddress(sio.module, name))) \
        return snprintf(error, (size_t)size, "sdrio.dll has no %s", name), -1
    FN(load, FnLoad, "sdr_load");
    FN(open, FnOpen, "sdr_open");
    FN(close, FnClose, "sdr_close");
    FN(set_sample_rate, FnSetDouble, "sdr_set_sample_rate");
    FN(set_frequency, FnSetDouble, "sdr_set_frequency");
    FN(set_freq_correction, FnSetDouble, "sdr_set_freq_correction");
    FN(set_tuner_gain, FnSetDouble, "sdr_set_tuner_gain");
    FN(get_sample_rate, FnGetDouble, "sdr_get_sample_rate");
    FN(get_tuner_gain, FnGetDouble, "sdr_get_tuner_gain");
    FN(set_bandwidth, FnSetBandwidth, "sdr_set_bandwidth");
    FN(set_bias, FnSetInt, "sdr_set_bias");
    FN(set_gain_mode, FnSetInt, "sdr_set_gain_mode");
    FN(set_hackrf_stage, FnSetStage, "sdr_set_hackrf_stage");
    FN(get_hackrf_stages, FnGetStages, "sdr_get_hackrf_stages");
    FN(start, FnHandle, "sdr_start");
    FN(stop, FnHandle, "sdr_stop");
    FN(read, FnRead, "sdr_read");
    FN(stats, FnStats, "sdr_stats");
    FN(failed, FnFailed, "sdr_failed");
#undef FN
    return 0;
}

/* the vendor library (sdr_device._vendor_paths): next to the bundled Python's DLLs, or on the search path */
static int load_vendor(const char *app_root, int kind) {
    static const char *names[2] = {"rtlsdr.dll", "hackrf-0.dll"};
    char path[1024];
    wchar_t wide[1024];
    if (kind == 2) return 0;
    snprintf(path, sizeof path, "%s\\..\\python\\Library\\bin", app_root);
    MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 1024);
    SetDllDirectoryW(wide);   /* libusb and friends next to the vendor library */
    snprintf(path, sizeof path, "%s\\..\\python\\Library\\bin\\%s", app_root, names[kind]);
    if (sio.load(kind, path) == 0) return 0;
    return sio.load(kind, names[kind]);
}

static const char *text_of(const Json *j, const char *fallback) {
    return j && j->type == JSON_STRING && j->string ? j->string : fallback;
}

int radio_hackrf_stages(Radio *r, int out[3]) {
    if (!r->handle || !r->hackrf) return -1;
    sio.get_hackrf_stages(r->handle, out);
    return 0;
}

/* set_hackrf_gains: reductions first (AMP off first), increases after (AMP on last); 0, or -1 when a stage did not take */
int radio_set_hackrf_stages(Radio *r, const int want[3]) {
    int old[3], k;
    static const int down[3] = {2, 1, 0}, up[3] = {0, 1, 2};
    sio.get_hackrf_stages(r->handle, old);
    for (k = 0; k < 3; ++k)
        if (want[down[k]] < old[down[k]] && sio.set_hackrf_stage(r->handle, down[k], want[down[k]])) return -1;
    for (k = 0; k < 3; ++k)
        if (want[up[k]] > old[up[k]] && sio.set_hackrf_stage(r->handle, up[k], want[up[k]])) return -1;
    return 0;
}

int radio_open(Radio *r, const Json *sdr, const char *app_root, char *error, int size) {
    const char *driver = text_of(json_get(sdr, "driver"), "");
    const int kind = kind_of(driver);
    const double rate = json_number(json_get(sdr, "sample_rate"), 0);
    const Json *bandwidth = json_get(sdr, "bandwidth"), *hackrf = json_get(sdr, "hackrf");
    double actual;
    memset(r, 0, sizeof *r);
    if (kind < 0) return snprintf(error, (size_t)size, "SDR driver '%s' is not supported", driver), -1;
    if (load(app_root, error, size)) return -1;
    if (load_vendor(app_root, kind)) return snprintf(error, (size_t)size, "the %s library could not be loaded", driver), -1;
    r->handle = sio.open(kind, text_of(json_get(sdr, "serial"), ""), (int)json_number(json_get(sdr, "index"), 0),
                         (unsigned)json_number(json_get(sdr, "buf_len"), 0), (unsigned)json_number(json_get(sdr, "buf_num"), 0),
                         error, size);
    if (!r->handle) return -1;
    r->hackrf = kind == 1;
    /* open_source: rate (served exactly), bandwidth, frequency, correction, bias tee, gains */
    if (sio.set_sample_rate(r->handle, rate)) return snprintf(error, (size_t)size, "set sample rate failed"), -1;
    actual = sio.get_sample_rate(r->handle);
    if (fabs(actual - rate) > (1.0 > rate * 1e-6 ? 1.0 : rate * 1e-6))
        return snprintf(error, (size_t)size, "device serves %.0f Hz, not the requested %.0f Hz", actual, rate), -1;
    r->sample_rate = actual;
    if (bandwidth && bandwidth->type == JSON_NUMBER && bandwidth->number) {
        double applied = 0.0;
        sio.set_bandwidth(r->handle, bandwidth->number, &applied);
    }
    if (sio.set_frequency(r->handle, json_number(json_get(sdr, "frequency"), 0)))
        return snprintf(error, (size_t)size, "set frequency failed"), -1;
    if (json_number(json_get(sdr, "freq_correction"), 0)) {
        const int code = sio.set_freq_correction(r->handle, json_number(json_get(sdr, "freq_correction"), 0));
        if (code && code != NOT_SUPPORTED) return snprintf(error, (size_t)size, "set frequency correction failed"), -1;
    }
    if (sio.set_bias(r->handle, json_number(json_get(sdr, "bias_tee"), 0) != 0) && json_number(json_get(sdr, "bias_tee"), 0))
        fprintf(stderr, "Bias tee requested but this device has no bias-tee setting.\n");
    if (r->hackrf && hackrf && hackrf->type == JSON_OBJECT) {
        int want[3];
        want[0] = (int)json_number(json_get(hackrf, "lna"), 0), want[1] = (int)json_number(json_get(hackrf, "vga"), 0);
        want[2] = json_number(json_get(hackrf, "amp"), 0) != 0;
        if (radio_set_hackrf_stages(r, want)) return snprintf(error, (size_t)size, "set HackRF gain failed"), -1;
    } else if (kind == 0 || kind == 2) {
        /* ConfiguredSource.set_gain_mode(agc) then set_gain(tuner_gain): the manual gain only without AGC */
        const int agc = json_number(json_get(sdr, "agc"), 0) != 0;
        if (kind == 0 && sio.set_gain_mode(r->handle, agc)) return snprintf(error, (size_t)size, "set gain mode failed"), -1;
        if (!agc || kind == 2) sio.set_tuner_gain(r->handle, json_number(json_get(sdr, "tuner_gain"), 0));
    }
    return 0;
}

int radio_start(Radio *r) { return sio.start(r->handle); }

int radio_read(Radio *r, float *out, int count, int timeout_ms) {
    return sio.read(r->handle, out, count, count, timeout_ms);
}

void radio_failure(Radio *r, char *text, int size) {
    if (!sio.failed(r->handle, text, size) || !text[0]) snprintf(text, (size_t)size, "the device stopped streaming");
}

void radio_stats(Radio *r, unsigned long long out[4]) { sio.stats(r->handle, out); }

int radio_set_tuner_gain(Radio *r, double db) { return sio.set_tuner_gain(r->handle, db); }

double radio_tuner_gain(Radio *r) { return r->handle ? sio.get_tuner_gain(r->handle) : NAN; }

int radio_set_gain_mode(Radio *r, int agc) { return sio.set_gain_mode(r->handle, agc); }

int radio_set_frequency(Radio *r, double hz) { return sio.set_frequency(r->handle, hz); }

void radio_close(Radio *r) {
    if (r->handle) {
        sio.stop(r->handle);
        sio.close(r->handle);
        r->handle = NULL;
    }
}
