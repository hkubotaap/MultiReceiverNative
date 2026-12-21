/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The pi/4-DQPSK / RTCM3 data branches of the RF program (see rf_dqpsk.h). The recorder writes what
 * core.analysis.dqpsk_rtcm.SessionRecorder writes (same files, same keys); the RTCM3 field parser is
 * core.analysis.dqpsk_fields.decode_packet. */
#define _CRT_SECURE_NO_WARNINGS
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ipc_tcp.h"
#include "mini_json.h"
#include "py_float.h"
#include "rf_dqpsk.h"
#include "dqpsk_core.h"

#define FS 38400.0
#define PROFILE "observed_pi4dqpsk_pn9_rtcm"
#define STATUS_SOURCE_RF 5
#define QUEUE_MAX 24
#define PI_ 3.14159265358979323846

typedef struct sd_xl sd_xl;
typedef struct sd_rs sd_rs;
sd_xl *sd_xl_create(int decim, const float *taps, int ntaps, double center_hz, double rate_hz);
void sd_xl_set_center(sd_xl *f, double center_hz);
int sd_xl_process(sd_xl *f, const float *in_f, int n, float *out_f, int cap);
void sd_xl_destroy(sd_xl *f);
sd_rs *sd_rs_create(int interp, int decim, const float *taps, int ntaps);
int sd_rs_process(sd_rs *r, const float *in_f, int n, float *out_f, int cap);
void sd_rs_destroy(sd_rs *r);

/* ---- a growing text buffer and JSON pieces ----------------------------------------------------------------- */

typedef struct {
    char *p;
    size_t n, cap;
} Buf;

static int bput(Buf *b, const char *s, size_t n) {
    if (b->n + n + 1 > b->cap) {
        size_t cap = b->cap ? b->cap : 256;
        char *grown;
        while (cap < b->n + n + 1) cap *= 2;
        if (!(grown = (char *)realloc(b->p, cap))) return -1;
        b->p = grown;
        b->cap = cap;
    }
    memcpy(b->p + b->n, s, n);
    b->n += n;
    b->p[b->n] = 0;
    return 0;
}

static void bs(Buf *b, const char *s) { bput(b, s, strlen(s)); }

static void bf(Buf *b, const char *format, ...) {
    char text[512];
    va_list args;
    va_start(args, format);
    vsnprintf(text, sizeof text, format, args);
    va_end(args);
    bs(b, text);
}

static void jstr(Buf *b, const char *text) {   /* json.dumps(text, ensure_ascii=False) */
    const unsigned char *s = (const unsigned char *)text;
    bs(b, "\"");
    for (; *s; ++s) {
        if (*s == '"') bs(b, "\\\"");
        else if (*s == '\\') bs(b, "\\\\");
        else if (*s == '\n') bs(b, "\\n");
        else if (*s == '\r') bs(b, "\\r");
        else if (*s == '\t') bs(b, "\\t");
        else if (*s == '\b') bs(b, "\\b");
        else if (*s == '\f') bs(b, "\\f");
        else if (*s < 0x20) bf(b, "\\u%04x", *s);
        else bput(b, (const char *)s, 1);
    }
    bs(b, "\"");
}

static void jnum(Buf *b, double x) {
    char text[40];
    if (isnan(x) || isinf(x)) bs(b, "null");
    else {
        pf_json(x, text, sizeof text);
        bs(b, text);
    }
}

/* rewrites compact JSON: mode 0 = json.dumps' default separators (", " and ": "), mode 1 = indent=2 */
static void reformat(const char *in, Buf *out, int mode) {
    int depth = 0, in_string = 0;
    const char *p;
    for (p = in; *p; ++p) {
        const char c = *p;
        if (in_string) {
            bput(out, &c, 1);
            if (c == '\\' && p[1]) bput(out, ++p, 1);
            else if (c == '"') in_string = 0;
            continue;
        }
        if (c == '"') {
            in_string = 1;
            bput(out, &c, 1);
        } else if (c == '{' || c == '[') {
            bput(out, &c, 1);
            if (mode == 1 && p[1] != (c == '{' ? '}' : ']')) {
                ++depth;
                bs(out, "\n");
                bf(out, "%*s", 2 * depth, "");
            } else if (mode == 1) {
                bput(out, ++p, 1);
            }
        } else if (c == '}' || c == ']') {
            if (mode == 1) {
                --depth;
                bs(out, "\n");
                bf(out, "%*s", 2 * depth, "");
            }
            bput(out, &c, 1);
        } else if (c == ',') {
            bput(out, &c, 1);
            if (mode == 1) {
                bs(out, "\n");
                bf(out, "%*s", 2 * depth, "");
            } else {
                bs(out, " ");
            }
        } else if (c == ':') {
            bs(out, ": ");
        } else {
            bput(out, &c, 1);
        }
    }
}

/* ---- decode_packet: the RTCM3 fields ----------------------------------------------------------------------- */

typedef struct {
    const uint8_t *data;
    int nbits, at, error;
} Bits;

static uint64_t take(Bits *b, int n) {
    uint64_t value = 0;
    int i;
    if (n < 0 || b->at + n > b->nbits) {
        b->error = 1;
        return 0;
    }
    for (i = 0; i < n; ++i, ++b->at) value = (value << 1) | ((b->data[b->at >> 3] >> (7 - (b->at & 7))) & 1u);
    return value;
}

static int64_t take_signed(Bits *b, int n) {
    const uint64_t v = take(b, n);
    return (n > 0 && (v >> (n - 1)) & 1u) ? (int64_t)v - ((int64_t)1 << n) : (int64_t)v;
}

static void take_text(Bits *b, char *out, int cap) {   /* length byte, ASCII with errors='replace' */
    const int length = (int)take(b, 8);
    int at = 0, i;
    for (i = 0; i < length && !b->error; ++i) {
        const unsigned c = (unsigned)take(b, 8);
        if (c < 0x80) {
            if (at + 1 < cap) out[at++] = (char)c;
        } else if (at + 3 < cap) {
            out[at++] = (char)0xEF, out[at++] = (char)0xBF, out[at++] = (char)0xBD;
        }
    }
    out[at] = 0;
}

static const char *gps_signal(int id) {
    switch (id) {
    case 2: return "L1 C/A"; case 3: return "L1 P"; case 4: return "L1 Z-tracking"; case 8: return "L2 C/A";
    case 9: return "L2 P"; case 10: return "L2 Z-tracking"; case 15: return "L2C M"; case 16: return "L2C L";
    case 17: return "L2C M+L"; case 22: return "L5 I"; case 23: return "L5 Q"; case 24: return "L5 I+Q";
    }
    return NULL;
}

static const char *galileo_signal(int id) {
    switch (id) {
    case 2: return "E1 C"; case 3: return "E1 A"; case 4: return "E1 B"; case 5: return "E1 B+C"; case 6: return "E1 A+B+C";
    case 8: return "E6 C"; case 14: return "E5b I"; case 15: return "E5b Q"; case 16: return "E5b I+Q"; case 18: return "E5 I";
    case 19: return "E5 Q"; case 20: return "E5 I+Q"; case 22: return "E5a I"; case 23: return "E5a Q"; case 24: return "E5a I+Q";
    }
    return NULL;
}

static void signal_name(int galileo, int id, char *out, int cap) {
    const char *name = galileo ? galileo_signal(id) : gps_signal(id);
    if (name) snprintf(out, (size_t)cap, "%s", name);
    else snprintf(out, (size_t)cap, "Signal %d", id);
}

static void jbool(Buf *b, int v) { bs(b, v ? "true" : "false"); }

static void geodetic(Buf *o, double x, double y, double z) {
    const double a = 6378137.0, e2 = 6.6943799901413165e-3;
    const double p = hypot(x, y);
    if (p < 1e-9) {
        if (fabs(z) < 1e-9) {
            bs(o, "{\"latitude_deg\": null, \"longitude_deg\": null, \"ellipsoid_height_m\": null}");
        } else {
            bs(o, "{\"latitude_deg\": ");
            jnum(o, copysign(90.0, z));
            bs(o, ", \"longitude_deg\": 0, \"ellipsoid_height_m\": ");
            jnum(o, fabs(z) - a * sqrt(1 - e2));
            bs(o, "}");
        }
        return;
    }
    {
        double lat = atan2(z, p * (1 - e2)), n, height;
        int i;
        for (i = 0; i < 12; ++i) {
            n = a / sqrt(1 - e2 * sin(lat) * sin(lat));
            lat = atan2(z + e2 * n * sin(lat), p);
        }
        n = a / sqrt(1 - e2 * sin(lat) * sin(lat));
        height = p / cos(lat) - n;
        bs(o, "{\"latitude_deg\": ");
        jnum(o, lat * (180.0 / PI_));
        bs(o, ", \"longitude_deg\": ");
        jnum(o, atan2(y, x) * (180.0 / PI_));
        bs(o, ", \"ellipsoid_height_m\": ");
        jnum(o, height);
        bs(o, ", \"conversion_ellipsoid\": \"WGS84; source ITRF realization not resolved\"}");
    }
}

static uint32_t crc24q(const uint8_t *data, int size) {
    uint32_t crc = 0;
    int i, bit;
    for (i = 0; i < size; ++i) {
        crc ^= (uint32_t)data[i] << 16;
        for (bit = 0; bit < 8; ++bit) {
            crc <<= 1;
            if (crc & 0x1000000u) crc ^= 0x1864CFBu;
        }
    }
    return crc & 0xFFFFFFu;
}

static void error_row(Buf *o, int typ, int has_typ, const char *message) {
    bs(o, "{\"message_type\": ");
    if (has_typ) bf(o, "%d", typ);
    else bs(o, "null");
    bs(o, ", \"crc24q_ok\": true, \"field_layout_ok\": false, \"parse_error\": ");
    jstr(o, message);
    bs(o, "}");
}

/* decode_packet(packet) as JSON; a ValueError becomes the parse-error row SessionRecorder.consume makes */
static void packet_fields(const uint8_t *packet, int size, Buf *o) {
    const int has_typ = size >= 8;
    const int typ_guess = has_typ ? (packet[3] << 4 | packet[4] >> 4) : 0;
    Buf row = {0};
    Bits b;
    int length, typ, station_ok, remaining;
    char message[96];
    if (size < 8 || packet[0] != 0xD3 || (packet[1] & 0xFC)) { error_row(o, typ_guess, has_typ, "Invalid RTCM3 header"); return; }
    length = ((packet[1] & 3) << 8) | packet[2];
    if (size != length + 6) { error_row(o, typ_guess, has_typ, "RTCM3 length mismatch"); return; }
    if (crc24q(packet, size - 3) != ((uint32_t)packet[size - 3] << 16 | (uint32_t)packet[size - 2] << 8 | packet[size - 1]))
        { error_row(o, typ_guess, has_typ, "CRC24Q mismatch"); return; }
    b.data = packet + 3, b.nbits = (size - 6) * 8, b.at = 0, b.error = 0;
    typ = (int)take(&b, 12);
    station_ok = typ == 1005 || typ == 1033 || typ == 1074 || typ == 1094;
    bf(&row, "{\"message_type\": %d, \"station_id\": ", typ);
    if (station_ok) bf(&row, "%d", (int)take(&b, 12));
    else bs(&row, "null");
    bf(&row, ", \"payload_bytes\": %d, \"crc24q_ok\": true", length);
    if (typ == 1005) {
        double x, y, z;
        int realization;
        int gps, glonass, galileo, reference, oscillator, quarter;
        bs(&row, ", \"kind\": \"Reference station antenna reference point\"");
        realization = (int)take(&b, 6);
        gps = (int)take(&b, 1), glonass = (int)take(&b, 1), galileo = (int)take(&b, 1), reference = (int)take(&b, 1);
        x = (double)take_signed(&b, 38) * .0001;
        oscillator = (int)take(&b, 1);
        take(&b, 1);
        y = (double)take_signed(&b, 38) * .0001;
        quarter = (int)take(&b, 2);
        z = (double)take_signed(&b, 38) * .0001;
        bf(&row, ", \"itrf_realization\": %d, \"gps_indicator\": ", realization);
        jbool(&row, gps);
        bs(&row, ", \"glonass_indicator\": "), jbool(&row, glonass);
        bs(&row, ", \"galileo_indicator\": "), jbool(&row, galileo);
        bs(&row, ", \"reference_station_indicator\": "), jbool(&row, reference);
        bs(&row, ", \"single_receiver_oscillator\": "), jbool(&row, oscillator);
        bf(&row, ", \"quarter_cycle_indicator\": %d, \"ecef_m\": [", quarter);
        jnum(&row, x), bs(&row, ", "), jnum(&row, y), bs(&row, ", "), jnum(&row, z);
        bs(&row, "], \"geodetic\": ");
        geodetic(&row, x, y, z);
    } else if (typ == 1033) {
        char text[300];
        int setup;
        bs(&row, ", \"kind\": \"Receiver and antenna descriptors\", \"antenna_descriptor\": ");
        take_text(&b, text, sizeof text), jstr(&row, text);
        setup = (int)take(&b, 8);
        bf(&row, ", \"antenna_setup_id\": %d, \"antenna_serial\": ", setup);
        take_text(&b, text, sizeof text), jstr(&row, text);
        bs(&row, ", \"receiver_descriptor\": ");
        take_text(&b, text, sizeof text), jstr(&row, text);
        bs(&row, ", \"receiver_firmware\": ");
        take_text(&b, text, sizeof text), jstr(&row, text);
        bs(&row, ", \"receiver_serial\": ");
        take_text(&b, text, sizeof text), jstr(&row, text);
    } else if (typ == 1074 || typ == 1094) {
        const int galileo = typ == 1094;
        const char *system = galileo ? "Galileo" : "GPS", prefix = galileo ? 'E' : 'G';
        int sats[64], signals[32], nsat = 0, nsig = 0, cell_sat[2048], cell_sig[2048], ncell = 0, i, j;
        int ranges[64], fractions[64], pr[2048], cp[2048], locks[2048], half[2048], cnr[2048];
        int multiple, iods, steering, external, smoothing, interval;
        long long tow;
        char name[40];
        bf(&row, ", \"kind\": \"%s MSM4 observations\", \"constellation\": \"%s\"", system, system);
        tow = (long long)take(&b, 30);
        multiple = (int)take(&b, 1);
        iods = (int)take(&b, 3);
        take(&b, 7);
        steering = (int)take(&b, 2);
        external = (int)take(&b, 2);
        smoothing = (int)take(&b, 1);
        interval = (int)take(&b, 3);
        for (i = 1; i <= 64; ++i)
            if (take(&b, 1)) sats[nsat++] = i;
        for (i = 1; i <= 32; ++i)
            if (take(&b, 1)) signals[nsig++] = i;
        for (i = 0; i < nsat; ++i)
            for (j = 0; j < nsig; ++j)
                if (take(&b, 1)) cell_sat[ncell] = i, cell_sig[ncell++] = signals[j];
        for (i = 0; i < nsat; ++i) ranges[i] = (int)take(&b, 8);
        for (i = 0; i < nsat; ++i) fractions[i] = (int)take(&b, 10);
        for (i = 0; i < ncell; ++i) pr[i] = (int)take_signed(&b, 15);
        for (i = 0; i < ncell; ++i) cp[i] = (int)take_signed(&b, 22);
        for (i = 0; i < ncell; ++i) locks[i] = (int)take(&b, 4);
        for (i = 0; i < ncell; ++i) half[i] = (int)take(&b, 1);
        for (i = 0; i < ncell; ++i) cnr[i] = (int)take(&b, 6);
        bf(&row, ", \"epoch_tow_ms\": %lld, \"multiple_message\": ", tow);
        jbool(&row, multiple);
        bf(&row, ", \"issue_of_data_station\": %d, \"clock_steering\": %d, \"external_clock\": %d, \"smoothing\": ", iods,
           steering, external);
        jbool(&row, smoothing);
        bf(&row, ", \"smoothing_interval_indicator\": %d, \"satellite_ids\": [", interval);
        for (i = 0; i < nsat; ++i) bf(&row, "%s\"%c%02d\"", i ? ", " : "", prefix, sats[i]);
        bs(&row, "], \"signal_ids\": [");
        for (i = 0; i < nsig; ++i) bf(&row, "%s%d", i ? ", " : "", signals[i]);
        bs(&row, "], \"signals\": [");
        for (i = 0; i < nsig; ++i) {
            signal_name(galileo, signals[i], name, sizeof name);
            bs(&row, i ? ", " : "");
            jstr(&row, name);
        }
        bs(&row, "], \"observations\": [");
        for (i = 0; i < ncell; ++i) {
            const int s = cell_sat[i];
            const int unknown = ranges[s] == 255;
            const double coarse = (ranges[s] + fractions[s] / 1024.0) * 299792.458;
            signal_name(galileo, cell_sig[i], name, sizeof name);
            bf(&row, "%s{\"satellite\": \"%c%02d\", \"signal_id\": %d, \"signal\": ", i ? ", " : "", prefix, sats[s], cell_sig[i]);
            jstr(&row, name);
            bs(&row, ", \"pseudorange_m\": ");
            if (unknown || pr[i] == -16384) bs(&row, "null");
            else jnum(&row, coarse + pr[i] * 299792.458 / 16777216.0);
            bs(&row, ", \"phase_range_m\": ");
            if (unknown || cp[i] == -2097152) bs(&row, "null");
            else jnum(&row, coarse + cp[i] * 299792.458 / 536870912.0);
            bf(&row, ", \"lock_time_indicator\": %d, \"half_cycle_ambiguity\": ", locks[i]);
            jbool(&row, half[i]);
            bf(&row, ", \"cnr_dbhz\": %d}", cnr[i]);
        }
        bs(&row, "]");
    } else {
        bs(&row, ", \"kind\": \"Unparsed RTCM3 message\"}");
        bput(o, row.p, row.n);
        free(row.p);
        return;
    }
    if (b.error) {
        free(row.p);
        { error_row(o, typ_guess, has_typ, "Truncated RTCM field"); return; }
    }
    remaining = b.nbits - b.at;
    if (remaining > 7) {
        free(row.p);
        snprintf(message, sizeof message, "Unexpected payload remainder %d bits for type %d", remaining, typ);
        { error_row(o, typ_guess, has_typ, message); return; }
    }
    if (remaining && take(&b, remaining)) {
        free(row.p);
        { error_row(o, typ_guess, has_typ, "Nonzero RTCM padding"); return; }
    }
    bs(&row, ", \"field_layout_ok\": true}");
    bput(o, row.p, row.n);
    free(row.p);
}

RFD_EXPORT int dqb_packet_fields_json(const uint8_t *packet, int size, char *out, int cap) {
    Buf o = {0};
    int n;
    packet_fields(packet, size, &o);
    n = (int)o.n;
    if (n + 1 > cap) n = -1;
    else memcpy(out, o.p ? o.p : "", (size_t)n + 1);
    free(o.p);
    return n;
}

/* ---- the session recorder ---------------------------------------------------------------------------------- */

typedef struct {
    char key[16];
    int count;
} Count;

typedef struct {
    char name[24];
    char *json;   /* the value as JSON text */
} Latest;

typedef struct {
    double frequency_hz;
    char directory[1024];
    char *metadata_members;      /* the planner's metadata dict as JSON members, without braces */
    FILE *iq, *rtcm, *events;
    char path[1200];
    int has_path;
    long long packet_count, crc_failures, pich_count, samples, dropped, bursts, confirmed_bursts;
    char csm[10], burst_csm[10];
    int has_csm, has_burst_csm, active;
    double burst_seconds;
    Count counts[64];
    int n_counts;
    double cfo_hz, concentration, phase_rms_deg;
    int has_metrics;
    Latest latest[3];            /* fields, reference_station, receiver, in insertion order */
    int n_latest;
    char error[256];
    int scan;                    /* a scan visit: the published snapshot says so and adds the earlier visits' bursts */
    long long confirmed_base;
    char end_utc[48];
    char start_utc[48];
} Session;

static FILE *fopen_utf8(const char *path, const wchar_t *mode) {
    wchar_t wide[1300];
    if (!MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 1300)) return NULL;
    return _wfopen(wide, mode);
}

static int make_directories(const char *path) {   /* mkdir(parents=True, exist_ok=False) for the leaf */
    wchar_t wide[1300];
    int i;
    if (!MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 1300)) return -1;
    for (i = 3; wide[i]; ++i)
        if (wide[i] == L'\\' || wide[i] == L'/') {
            const wchar_t keep = wide[i];
            wide[i] = 0;
            CreateDirectoryW(wide, NULL);
            wide[i] = keep;
        }
    return CreateDirectoryW(wide, NULL) ? 0 : -1;
}

static void utc_now(char *out, int cap) {   /* datetime.now(timezone.utc).isoformat() */
    SYSTEMTIME t;
    FILETIME ft;
    ULARGE_INTEGER u;
    GetSystemTimePreciseAsFileTime(&ft);
    FileTimeToSystemTime(&ft, &t);
    u.LowPart = ft.dwLowDateTime, u.HighPart = ft.dwHighDateTime;
    snprintf(out, (size_t)cap, "%04d-%02d-%02dT%02d:%02d:%02d.%06d+00:00", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute,
             t.wSecond, (int)((u.QuadPart / 10) % 1000000));
}

static void snapshot_json(const Session *s, Buf *o, int published) {
    int i;
    bs(o, "{\"frequency_hz\": ");
    jnum(o, s->frequency_hz);
    bf(o, ", \"packets\": %lld, \"crc_failures\": %lld, \"pich_valid\": %lld, \"csm\": ", s->packet_count, s->crc_failures,
       s->pich_count);
    if (s->has_csm) jstr(o, s->csm);
    else bs(o, "null");
    bs(o, ", \"message_counts\": {");
    for (i = 0; i < s->n_counts; ++i) {
        bs(o, i ? ", " : "");
        jstr(o, s->counts[i].key);
        bf(o, ": %d", s->counts[i].count);
    }
    bs(o, "}, \"active\": ");
    jbool(o, s->active);
    bf(o, ", \"bursts\": %lld, \"confirmed_bursts\": %lld, \"burst_seconds\": ", s->bursts,
       s->confirmed_bursts + (published && s->scan ? s->confirmed_base : 0));
    jnum(o, s->burst_seconds);
    bs(o, ", \"burst_csm\": ");
    if (s->has_burst_csm) jstr(o, s->burst_csm);
    else bs(o, "null");
    bf(o, ", \"samples\": %lld, \"dropped_samples\": %lld, \"directory\": ", s->samples, s->dropped);
    if (s->has_path) jstr(o, s->path);
    else bs(o, "null");
    bs(o, ", \"error\": ");
    if (s->error[0]) jstr(o, s->error);
    else bs(o, "null");
    if (s->has_metrics) {
        bs(o, ", \"cfo_hz\": ");
        jnum(o, s->cfo_hz);
        bs(o, ", \"concentration\": ");
        jnum(o, s->concentration);
        bs(o, ", \"phase_rms_deg\": ");
        jnum(o, s->phase_rms_deg);
    }
    for (i = 0; i < s->n_latest; ++i) {
        bs(o, ", ");
        jstr(o, s->latest[i].name);
        bs(o, ": ");
        bs(o, s->latest[i].json);
    }
    if (published && s->scan) bs(o, ", \"scan\": true");
    bs(o, "}");
}

static void write_metadata(Session *s) {
    Buf compact = {0}, snapshot = {0}, pretty = {0};
    FILE *f;
    char tmp[1300], target[1300];
    wchar_t wtmp[1300], wtarget[1300];
    if (!s->has_path) return;
    snapshot_json(s, &snapshot, 0);
    /* dict(metadata, **snapshot): the metadata's keys first (a repeated key keeps its place with the snapshot's value);
     * here the repeated one is frequency_hz, written once with the snapshot's value */
    bs(&compact, "{");
    if (s->metadata_members && s->metadata_members[0]) {
        bs(&compact, s->metadata_members);
        bs(&compact, ",");
    }
    bf(&compact, "\"profile\":\"%s\",\"sample_rate_hz\":%d,\"format\":\"complex64_le_I+jQ\",\"start_utc\":\"%s\","
                 "\"time_basis\":\"PC clock; not GPS-disciplined\","
                 "\"scope\":\"Measured radio container; compatibility with other data modes is unverified\"",
       PROFILE, (int)FS, s->start_utc);
    if (s->end_utc[0]) bf(&compact, ",\"end_utc\":\"%s\"", s->end_utc);
    /* the snapshot's members (its frequency_hz first) */
    bs(&compact, ",");
    bput(&compact, snapshot.p + 1, snapshot.n - 2);
    bs(&compact, "}");
    reformat(compact.p, &pretty, 1);
    snprintf(tmp, sizeof tmp, "%s\\metadata.tmp", s->path);
    snprintf(target, sizeof target, "%s\\metadata.json", s->path);
    if ((f = fopen_utf8(tmp, L"wb"))) {
        fwrite(pretty.p, 1, pretty.n, f);
        fclose(f);
        MultiByteToWideChar(CP_UTF8, 0, tmp, -1, wtmp, 1300);
        MultiByteToWideChar(CP_UTF8, 0, target, -1, wtarget, 1300);
        MoveFileExW(wtmp, wtarget, MOVEFILE_REPLACE_EXISTING);
    }
    free(compact.p);
    free(snapshot.p);
    free(pretty.p);
}

/* directory: the sessions' folder; metadata_json: the extra metadata members as a compact JSON object (or NULL) */
static int session_open(Session *s, const char *directory, const char *metadata_json, int save_iq, int save_data,
                        double frequency_hz) {
    SYSTEMTIME local;
    FILETIME ft;
    ULARGE_INTEGER u;
    memset(s, 0, sizeof *s);
    s->frequency_hz = frequency_hz;
    snprintf(s->directory, sizeof s->directory, "%s", directory && directory[0] ? directory : "data\\dqpsk");
    if (metadata_json && metadata_json[0] == '{') {   /* the members between the braces */
        const size_t n = strlen(metadata_json);
        s->metadata_members = (char *)malloc(n + 1);
        if (s->metadata_members && n >= 2) {
            memcpy(s->metadata_members, metadata_json + 1, n - 2);
            s->metadata_members[n - 2] = 0;
        }
    }
    utc_now(s->start_utc, sizeof s->start_utc);
    if (save_iq || save_data) {
        char file[1300];
        GetLocalTime(&local);
        GetSystemTimePreciseAsFileTime(&ft);
        u.LowPart = ft.dwLowDateTime, u.HighPart = ft.dwHighDateTime;
        snprintf(s->path, sizeof s->path, "%s\\%04d%02d%02d_%02d%02d%02d_%06d_%.6fMHz", s->directory, local.wYear, local.wMonth,
                 local.wDay, local.wHour, local.wMinute, local.wSecond, (int)((u.QuadPart / 10) % 1000000), frequency_hz / 1e6);
        if (make_directories(s->path)) return -1;
        s->has_path = 1;
        if (save_iq) {
            snprintf(file, sizeof file, "%s\\channel.cf32", s->path);
            s->iq = fopen_utf8(file, L"wb");
        }
        if (save_data) {
            snprintf(file, sizeof file, "%s\\validated.rtcm3", s->path);
            s->rtcm = fopen_utf8(file, L"wb");
            snprintf(file, sizeof file, "%s\\analysis.jsonl", s->path);
            s->events = fopen_utf8(file, L"wb");
        }
        write_metadata(s);
    }
    return 0;
}

static void write_event(Session *s, const char *compact_json) {
    Buf spaced = {0};
    if (!s->events) return;
    reformat(compact_json, &spaced, 0);
    fwrite(spaced.p, 1, spaced.n, s->events);
    fputc('\n', s->events);
    fflush(s->events);
    free(spaced.p);
}

static void feed_iq(Session *s, const float *z, int n, long long gap) {
    if (gap) {
        char row[200];
        s->dropped += gap;
        snprintf(row, sizeof row, "{\"event\":\"gap\",\"sample_offset\":%lld,\"missing_samples\":%lld}", s->samples, gap);
        write_event(s, row);
    }
    if (s->iq && n) {
        fwrite(z, 2 * sizeof(float), (size_t)n, s->iq);
        fflush(s->iq);
    }
    s->samples += n;
}

static void set_latest(Session *s, const char *name, const char *json, size_t n) {
    int i;
    for (i = 0; i < s->n_latest; ++i)
        if (!strcmp(s->latest[i].name, name)) break;
    if (i == s->n_latest) {
        if (s->n_latest >= 3) return;
        snprintf(s->latest[i].name, sizeof s->latest[i].name, "%s", name);
        ++s->n_latest;
    }
    free(s->latest[i].json);
    s->latest[i].json = (char *)malloc(n + 1);
    if (s->latest[i].json) memcpy(s->latest[i].json, json, n), s->latest[i].json[n] = 0;
}

static void consume(Session *s, const DqBurst *burst) {
    Buf row = {0}, fields = {0};
    int i, confirmed_csm = 0;
    char hex[3], burst_csm[10] = "";
    s->crc_failures += burst->crc_failures;
    ++s->bursts;
    for (i = 0; i < burst->identity_count; ++i)
        if (burst->identities[i].validated) {
            ++s->pich_count;
            snprintf(s->csm, sizeof s->csm, "%s", burst->identities[i].csm);
            snprintf(burst_csm, sizeof burst_csm, "%s", burst->identities[i].csm);
            s->has_csm = confirmed_csm = 1;
        }
    if (confirmed_csm || burst->packet_count) {
        ++s->confirmed_bursts;
        s->burst_seconds = burst->duration_s;
        s->has_burst_csm = confirmed_csm;
        if (confirmed_csm) snprintf(s->burst_csm, sizeof s->burst_csm, "%s", burst_csm);
    }
    s->cfo_hz = burst->cfo_hz, s->concentration = burst->concentration, s->phase_rms_deg = burst->phase_rms_deg;
    s->has_metrics = 1;
    bf(&row, "{\"event\":\"burst\",\"sample_offset\":%lld,\"valid_bits\":%d,\"raw_bits_hex\":\"", burst->sample_offset,
       burst->bit_count);
    for (i = 0; i < (burst->bit_count + 7) / 8; ++i) {
        int v = 0, k;
        for (k = 0; k < 8; ++k) v = (v << 1) | (i * 8 + k < burst->bit_count ? burst->bits[i * 8 + k] : 0);
        snprintf(hex, sizeof hex, "%02x", v);
        bs(&row, hex);
    }
    bs(&row, "\",\"identities\":[");
    for (i = 0; i < burst->identity_count; ++i) {
        const DqIdentity *id = &burst->identities[i];
        bs(&row, i ? "," : "");
        bs(&row, "{\"validated\":");
        jbool(&row, id->validated);
        bs(&row, ",\"csm\":");
        if (id->validated) jstr(&row, id->csm);
        else bs(&row, "null");
        bf(&row, ",\"viterbi_errors\":%d,\"crc6_ok\":", id->viterbi_errors);
        jbool(&row, id->crc6_ok);
        bf(&row, ",\"sync_bit_offset\":%d}", id->sync_bit_offset);
    }
    bs(&row, "],\"cfo_hz\":");
    jnum(&row, burst->cfo_hz);
    bs(&row, ",\"concentration\":");
    jnum(&row, burst->concentration);
    bs(&row, ",\"phase_rms_deg\":");
    jnum(&row, burst->phase_rms_deg);
    bs(&row, "}");
    write_event(s, row.p);
    free(row.p);
    {
        const uint8_t *packet = burst->packets;
        for (i = 0; i < burst->packet_count; ++i) {
            const int size = burst->packet_sizes[i];
            char key[16];
            Buf event = {0};
            int j;
            snprintf(key, sizeof key, "%d", size >= 8 ? (packet[3] << 4 | packet[4] >> 4) : -1);
            if (size < 8) snprintf(key, sizeof key, "None");
            ++s->packet_count;
            for (j = 0; j < s->n_counts; ++j)
                if (!strcmp(s->counts[j].key, key)) break;
            if (j == s->n_counts && s->n_counts < 64) snprintf(s->counts[s->n_counts].key, sizeof s->counts[0].key, "%s", key), ++s->n_counts;
            if (j < 64) ++s->counts[j].count;
            fields.n = 0;
            if (fields.p) fields.p[0] = 0;
            packet_fields(packet, size, &fields);
            set_latest(s, "fields", fields.p, fields.n);
            if (size >= 8) {
                const int typ = packet[3] << 4 | packet[4] >> 4;
                if (typ == 1005) set_latest(s, "reference_station", fields.p, fields.n);
                if (typ == 1033) set_latest(s, "receiver", fields.p, fields.n);
            }
            if (s->rtcm) {
                fwrite(packet, 1, (size_t)size, s->rtcm);
                fflush(s->rtcm);
            }
            bf(&event, "{\"event\":\"packet\",\"sample_offset\":%lld,\"packet_hex\":\"", burst->sample_offset);
            for (j = 0; j < size; ++j) {
                snprintf(hex, sizeof hex, "%02x", packet[j]);
                bs(&event, hex);
            }
            bs(&event, "\",\"fields\":");
            bput(&event, fields.p, fields.n);
            bs(&event, "}");
            write_event(s, event.p);
            free(event.p);
            packet += size;
        }
    }
    free(fields.p);
    write_metadata(s);
}

static void session_close(Session *s) {
    utc_now(s->end_utc, sizeof s->end_utc);
    write_metadata(s);
    if (s->iq) fclose(s->iq);
    if (s->rtcm) fclose(s->rtcm);
    if (s->events) fclose(s->events);
    s->iq = s->rtcm = s->events = NULL;
}

static void session_free(Session *s) {   /* after the last snapshot was published */
    int i;
    for (i = 0; i < s->n_latest; ++i) free(s->latest[i].json);
    free(s->metadata_members);
    s->metadata_members = NULL;
    s->n_latest = 0;
}

/* ---- the all-channel scan's scheduler (core.rf.dqpsk_scan.ScanScheduler) -------------------------------------- */

#define SCAN_MAX_CHANNELS 512
#define SCAN_MAX_BRANCHES 8
#define CANDIDATE_FRAMES 2
#define SYNC_RECENT_SEC 1.0
#define MIN_DWELL_SEC 3.0
#define IDLE_RELEASE_SEC 3.0
#define MAX_UNCONFIRMED_SEC 15.0
#define CONFIRMED_HOLD_SEC 12.0
#define RETRY_SEC 30.0
#define STRIKES 3
#define BLOCK_SEC 600.0
#define SETTLE_SEC 0.1
#define BAND_SETTLE_SEC 0.5

typedef struct {
    int channel;                  /* -1: free */
    double assigned_at, energy_at, confirmed_at;
    int has_confirmed;
} SchedBranch;

typedef struct {
    int branch_count, channel_count;
    SchedBranch branch[SCAN_MAX_BRANCHES];
    int above[SCAN_MAX_CHANNELS], strikes[SCAN_MAX_CHANNELS];
    double blocked_until[SCAN_MAX_CHANNELS];
    unsigned char excluded[SCAN_MAX_CHANNELS];
} Scheduler;

typedef struct {
    int assign;                   /* 1 assign, 0 release */
    int branch, channel;
} SchedAction;

static void sched_reset(Scheduler *z, int channel_count, const unsigned char *excluded) {
    int i;
    z->channel_count = channel_count > SCAN_MAX_CHANNELS ? SCAN_MAX_CHANNELS : channel_count;
    for (i = 0; i < z->branch_count; ++i) z->branch[i].channel = -1, z->branch[i].has_confirmed = 0;
    memset(z->above, 0, sizeof z->above);
    memset(z->strikes, 0, sizeof z->strikes);
    for (i = 0; i < SCAN_MAX_CHANNELS; ++i) z->blocked_until[i] = -1e300;
    memset(z->excluded, 0, sizeof z->excluded);
    if (excluded) memcpy(z->excluded, excluded, (size_t)z->channel_count);
}

static int compare_double(const void *a, const void *b) {
    const double x = *(const double *)a, y = *(const double *)b;
    return x < y ? -1 : x > y;
}

/* channel_energy.loud_channels */
static void loud_channels(const double *powers, int n, unsigned char *loud) {
    double sorted[SCAN_MAX_CHANNELS], floor;
    int i, k;
    if (!n) return;
    memcpy(sorted, powers, sizeof(double) * (size_t)n);
    qsort(sorted, (size_t)n, sizeof(double), compare_double);
    floor = n % 2 ? sorted[n / 2] : (sorted[n / 2 - 1] + sorted[n / 2]) / 2.0;
    for (i = 0; i < n; ++i) loud[i] = powers[i] > floor + 8.0;
    for (i = 0; i < n; ++i) {
        double top = -INFINITY;
        if (!loud[i]) continue;
        for (k = i - 2 < 0 ? 0 : i - 2; k < n && k <= i + 2; ++k) top = powers[k] > top ? powers[k] : top;
        if (powers[i] < top - 10.0) loud[i] = 0;
    }
}

static void sched_confirmed(Scheduler *z, int branch, double now) {
    if (z->branch[branch].channel >= 0) z->branch[branch].confirmed_at = now, z->branch[branch].has_confirmed = 1;
}

static int sched_release(Scheduler *z, int index, double now, SchedAction *actions, int count) {
    SchedBranch *b = &z->branch[index];
    const int channel = b->channel;
    if (!b->has_confirmed) {
        int strikes = z->strikes[channel] + 1;
        z->blocked_until[channel] = now + RETRY_SEC;
        if (strikes >= STRIKES) z->blocked_until[channel] = now + BLOCK_SEC, strikes = 0;
        z->strikes[channel] = strikes;
    } else {
        z->strikes[channel] = 0;
    }
    b->channel = -1;
    b->has_confirmed = 0;
    actions[count].assign = 0, actions[count].branch = index, actions[count].channel = channel;
    return count + 1;
}

static double *g_order_powers;   /* qsort context for the candidate order */
static int by_power(const void *a, const void *b) {
    const int x = *(const int *)a, y = *(const int *)b;
    if (g_order_powers[x] > g_order_powers[y]) return -1;
    if (g_order_powers[x] < g_order_powers[y]) return 1;
    return x - y;
}

/* ScanScheduler.update: one spectrum frame's channel powers; sync_recent[ch] = an STD-T98 sync lately */
static int sched_update(Scheduler *z, const double *powers, const unsigned char *sync_recent, double now,
                        SchedAction *actions) {
    unsigned char loud[SCAN_MAX_CHANNELS];
    int order[SCAN_MAX_CHANNELS], count = 0, i, n = z->channel_count, watched[SCAN_MAX_CHANNELS] = {0}, candidates = 0;
    double copy[SCAN_MAX_CHANNELS];
    loud_channels(powers, n, loud);
    for (i = 0; i < n; ++i) z->above[i] = loud[i] ? z->above[i] + 1 : 0;
    for (i = 0; i < z->branch_count; ++i) {
        SchedBranch *b = &z->branch[i];
        int done;
        if (b->channel < 0) continue;
        if (loud[b->channel]) b->energy_at = now;
        if (sync_recent[b->channel]) done = 1;
        else if (b->has_confirmed) done = now - b->confirmed_at > CONFIRMED_HOLD_SEC;
        else done = (now - b->assigned_at >= MIN_DWELL_SEC && now - b->energy_at > IDLE_RELEASE_SEC) ||
                    now - b->assigned_at > MAX_UNCONFIRMED_SEC;
        if (done) count = sched_release(z, i, now, actions, count);
    }
    for (i = 0; i < z->branch_count; ++i)
        if (z->branch[i].channel >= 0) watched[z->branch[i].channel] = 1;
    memcpy(copy, powers, sizeof(double) * (size_t)n);
    g_order_powers = copy;
    for (i = 0; i < n; ++i) order[i] = i;
    qsort(order, (size_t)n, sizeof(int), by_power);
    for (i = 0; i < n; ++i) {
        const int channel = order[i];
        if (z->above[channel] >= CANDIDATE_FRAMES && !watched[channel] && !sync_recent[channel] && !z->excluded[channel] &&
            !(z->blocked_until[channel] > now))
            order[candidates++] = channel;
    }
    {
        int next = 0;
        for (i = 0; i < z->branch_count && next < candidates; ++i)
            if (z->branch[i].channel < 0) {
                const int channel = order[next++];
                z->branch[i].channel = channel;
                z->branch[i].assigned_at = z->branch[i].energy_at = now;
                z->branch[i].has_confirmed = 0;
                actions[count].assign = 1, actions[count].branch = i, actions[count].channel = channel;
                ++count;
            }
    }
    return count;
}

/* tests: the scheduler alone. Feeds the frames of powers [frames][channels] (dB) with sync_recent [frames][channels]
 * at the times given, and writes one row per action: frame, assign, branch, channel. */
RFD_EXPORT int dqb_scheduler_replay(int branches, int channels, const unsigned char *excluded, int frames, const double *powers,
                                    const unsigned char *sync_recent, const double *times, const int *confirm_branch,
                                    const double *confirm_time, int confirms, int *out, int out_cap) {
    Scheduler z;
    SchedAction actions[SCAN_MAX_BRANCHES * 2];
    int frame, rows = 0, c = 0, k, n;
    memset(&z, 0, sizeof z);
    z.branch_count = branches > SCAN_MAX_BRANCHES ? SCAN_MAX_BRANCHES : branches;
    sched_reset(&z, channels, excluded);
    for (frame = 0; frame < frames; ++frame) {
        while (c < confirms && confirm_time[c] <= times[frame]) sched_confirmed(&z, confirm_branch[c], confirm_time[c]), ++c;
        n = sched_update(&z, powers + (size_t)frame * channels, sync_recent + (size_t)frame * channels, times[frame], actions);
        for (k = 0; k < n; ++k) {
            if (rows + 4 > out_cap) return -1;
            out[rows++] = frame, out[rows++] = actions[k].assign, out[rows++] = actions[k].branch, out[rows++] = actions[k].channel;
        }
    }
    return rows / 4;
}

/* ---- a branch: extractor, queue, analysis thread ------------------------------------------------------------ */

enum { ITEM_IQ, ITEM_ASSIGN, ITEM_RELEASE };

typedef struct Chunk {
    int type;
    long long generation, offset;
    float *data;
    int n;
    double frequency, center;
    struct Chunk *next;
} Chunk;

typedef struct DqBranches DqBranches;

typedef struct {
    DqBranches *set;
    int index, scan;
    double frequency_hz, centre_hz;     /* a fixed target: its frequency and the centre it was built for */
    sd_xl *xl;
    sd_rs *rs;
    float *mid, *out;
    int mid_cap, out_cap;
    CRITICAL_SECTION lock;
    HANDLE wake, thread;
    Chunk *head, *tail;
    int queued, stopping, paused;
    volatile int assigned;
    long long offset, generation;
    int discard;
    /* the analysis thread's */
    Session session;
    int has_session;
    long long session_generation, expected;
    int expected_known, seen_confirmed;
    DqReceiver *receiver;
    Status status;
    ULONGLONG last_publish;
    double rate_unused;
} Branch;

struct DqBranches {
    Branch *branch;
    int count, fixed_count;
    /* the plan's */
    char directory[1024];
    int save_iq, save_data;
    double rate, centre_hz, spacing;
    /* the scan */
    int scan;
    Scheduler sched;
    CRITICAL_SECTION scan_lock;
    int channel_count;
    double offsets[SCAN_MAX_CHANNELS], ignore_until, last_now;   /* last_now: the scheduler's clock (the program's monotonic) */
    struct { double frequency; int count; } totals[256];
    int n_totals;
    unsigned char fixed_excluded[SCAN_MAX_CHANNELS];
    double fixed_frequencies[8];
    int n_fixed;
};

static int total_for(DqBranches *set, double frequency) {
    int i, total = 0;
    EnterCriticalSection(&set->scan_lock);
    for (i = 0; i < set->n_totals; ++i)
        if (set->totals[i].frequency == frequency) total = set->totals[i].count;
    LeaveCriticalSection(&set->scan_lock);
    return total;
}

static void add_total(DqBranches *set, double frequency, int count) {
    int i;
    EnterCriticalSection(&set->scan_lock);
    for (i = 0; i < set->n_totals; ++i)
        if (set->totals[i].frequency == frequency) break;
    if (i == set->n_totals && set->n_totals < 256) set->totals[set->n_totals++].frequency = frequency, set->totals[i].count = 0;
    if (i < set->n_totals) set->totals[i].count += count;
    LeaveCriticalSection(&set->scan_lock);
}

static void publish_snapshot(Branch *b) {
    Buf snapshot = {0}, message = {0};
    if (b->status.socket == INVALID_SOCKET || !b->has_session) return;
    snapshot_json(&b->session, &snapshot, 1);
    bs(&message, "{\"dqpsk\": ");
    bput(&message, snapshot.p, snapshot.n);
    bs(&message, "}");
    ipc_status_publish(0, message.p, message.n, &b->status);
    free(snapshot.p);
    free(message.p);
}

static void on_burst(void *context, const DqBurst *burst) {
    Branch *b = (Branch *)context;
    consume(&b->session, burst);
    if (b->scan && b->session.confirmed_bursts != b->seen_confirmed) {   /* the scheduler holds a branch that confirms */
        b->seen_confirmed = (int)b->session.confirmed_bursts;
        EnterCriticalSection(&b->set->scan_lock);
        sched_confirmed(&b->set->sched, b->index - b->set->fixed_count, b->set->last_now);
        LeaveCriticalSection(&b->set->scan_lock);
        publish_snapshot(b);
    }
}

static void on_activity(void *context, int active) {
    Branch *b = (Branch *)context;
    b->session.active = active;   /* published at once: the waterfall and the usage monitor see each burst's edges */
    publish_snapshot(b);
}

static void remove_session_files(Session *s) {   /* a visit that confirmed nothing leaves no files */
    static const char *names[] = {"channel.cf32", "validated.rtcm3", "analysis.jsonl", "metadata.json", "metadata.tmp"};
    char file[1400];
    wchar_t wide[1400];
    size_t i;
    if (!s->has_path) return;
    for (i = 0; i < sizeof names / sizeof *names; ++i) {
        snprintf(file, sizeof file, "%s\\%s", s->path, names[i]);
        if (MultiByteToWideChar(CP_UTF8, 0, file, -1, wide, 1400)) DeleteFileW(wide);
    }
    if (MultiByteToWideChar(CP_UTF8, 0, s->path, -1, wide, 1400)) RemoveDirectoryW(wide);
}

static void finish_session(Branch *b) {
    if (!b->has_session) return;
    dqr_close(b->receiver);
    dqr_free(b->receiver);
    b->receiver = NULL;
    b->session.active = 0;
    if (b->scan) {
        add_total(b->set, b->session.frequency_hz, (int)b->session.confirmed_bursts);
        printf("DQPSK scan: %.6f MHz done: %lld bursts, %lld confirmed, %lld packets\n", b->session.frequency_hz / 1e6,
               b->session.bursts, b->session.confirmed_bursts, b->session.packet_count);
        fflush(stdout);
    }
    session_close(&b->session);
    publish_snapshot(b);
    if (b->scan && !b->session.confirmed_bursts) remove_session_files(&b->session);
    session_free(&b->session);
    b->has_session = 0;
}

static int start_session(Branch *b, double frequency, double centre) {
    char metadata[256];
    if (b->scan)
        snprintf(metadata, sizeof metadata, "{\"center_hz\":%.17g,\"input_sample_rate_hz\":%.17g,\"source\":\"scan\",\"scan_branch\":%d}",
                 centre, b->set->rate, b->index - b->set->fixed_count);
    if (b->scan) {
        if (session_open(&b->session, b->set->directory, metadata, b->set->save_iq, b->set->save_data, frequency)) return -1;
        b->session.scan = 1;
        b->session.confirmed_base = total_for(b->set, frequency);
    }
    b->receiver = dqr_new(on_burst, on_activity, b);
    b->has_session = 1;
    b->expected_known = 0;
    b->seen_confirmed = 0;
    return b->receiver ? 0 : -1;
}

static DWORD WINAPI analysis_thread(void *context) {
    Branch *b = (Branch *)context;
    for (;;) {
        Chunk *chunk = NULL;
        EnterCriticalSection(&b->lock);
        if (b->head) {
            chunk = b->head;
            b->head = chunk->next;
            if (!b->head) b->tail = NULL;
            if (chunk->type == ITEM_IQ) --b->queued;
        }
        LeaveCriticalSection(&b->lock);
        if (!chunk) {
            if (b->stopping) break;
            WaitForSingleObject(b->wake, 100);
            continue;
        }
        if (chunk->type == ITEM_ASSIGN) {
            finish_session(b);
            if (start_session(b, chunk->frequency, chunk->center)) fprintf(stderr, "DQPSK scan: cannot start a visit\n");
            else {
                b->session_generation = chunk->generation;
                publish_snapshot(b);
            }
        } else if (chunk->type == ITEM_RELEASE) {
            finish_session(b);
        } else if (b->has_session && (!b->scan || chunk->generation == b->session_generation)) {
            const long long gap = b->expected_known ? chunk->offset - b->expected : 0;
            b->expected = chunk->offset + chunk->n;
            b->expected_known = 1;
            if (gap) {
                dqr_reset(b->receiver);
                if (!b->scan) dqr_set_offset(b->receiver, chunk->offset);
            }
            feed_iq(&b->session, chunk->data, chunk->n, gap);
            dqr_feed(b->receiver, chunk->data, chunk->n);
            if (GetTickCount64() - b->last_publish >= 1000) {
                write_metadata(&b->session);
                publish_snapshot(b);
                b->last_publish = GetTickCount64();
            }
        }
        free(chunk->data);
        free(chunk);
    }
    if (b->has_session && !b->scan && b->offset > b->expected) {
        dqr_reset(b->receiver);
        feed_iq(&b->session, NULL, 0, b->offset - b->expected);
    }
    finish_session(b);
    return 0;
}

static void post(Branch *b, Chunk *chunk) {   /* control items must not be lost: they ignore the queue's bound */
    chunk->next = NULL;
    EnterCriticalSection(&b->lock);
    if (b->tail) b->tail->next = chunk;
    else b->head = chunk;
    b->tail = chunk;
    LeaveCriticalSection(&b->lock);
    SetEvent(b->wake);
}

static void branch_assign(Branch *b, double frequency, double centre) {
    Chunk *chunk = (Chunk *)calloc(1, sizeof *chunk);
    if (!chunk) return;
    sd_xl_set_center(b->xl, frequency - centre);
    ++b->generation;
    b->discard = (int)(SETTLE_SEC * FS);   /* IQ right after a retune is dropped */
    b->assigned = 1;
    printf("DQPSK scan: branch %d -> %.6f MHz\n", b->index - b->set->fixed_count, frequency / 1e6);
    fflush(stdout);
    chunk->type = ITEM_ASSIGN, chunk->generation = b->generation, chunk->frequency = frequency, chunk->center = centre;
    post(b, chunk);
}

static void branch_release(Branch *b) {
    Chunk *chunk = (Chunk *)calloc(1, sizeof *chunk);
    if (!chunk) return;
    b->assigned = 0;
    ++b->generation;
    chunk->type = ITEM_RELEASE, chunk->generation = b->generation;
    post(b, chunk);
}

static void scan_apply(DqBranches *set, const SchedAction *actions, int count, double centre) {
    int i;
    for (i = 0; i < count; ++i) {
        Branch *b = &set->branch[set->fixed_count + actions[i].branch];
        if (actions[i].assign) branch_assign(b, centre + set->offsets[actions[i].channel], centre);
        else branch_release(b);
    }
}

/* the monitors' per-frame hook (MonPowers): the scan's detector */
void dqb_on_powers(const double *powers_db, int channels, const double *last_detect, double now, void *context) {
    DqBranches *set = (DqBranches *)context;
    unsigned char sync_recent[SCAN_MAX_CHANNELS];
    SchedAction actions[SCAN_MAX_BRANCHES * 2];
    int i, count;
    if (!set || !set->scan) return;
    EnterCriticalSection(&set->scan_lock);
    if (now < set->ignore_until || channels != set->sched.channel_count) {
        LeaveCriticalSection(&set->scan_lock);
        return;
    }
    set->last_now = now;
    for (i = 0; i < channels; ++i) sync_recent[i] = now - last_detect[i] <= SYNC_RECENT_SEC;
    count = sched_update(&set->sched, powers_db, sync_recent, now, actions);
    LeaveCriticalSection(&set->scan_lock);
    scan_apply(set, actions, count, set->centre_hz);
}

static void scan_retune(DqBranches *set, double centre, int channel_count, double now) {
    int i;
    unsigned char excluded[SCAN_MAX_CHANNELS] = {0};
    if (channel_count > SCAN_MAX_CHANNELS) channel_count = SCAN_MAX_CHANNELS;
    for (i = 0; i < channel_count; ++i) {
        int k;
        set->offsets[i] = (double)(i - channel_count / 2) * set->spacing;
        for (k = 0; k < set->n_fixed; ++k)
            if (fabs(centre + set->offsets[i] - set->fixed_frequencies[k]) < 1000) excluded[i] = 1;
    }
    for (i = 0; i < set->sched.branch_count; ++i)
        if (set->sched.branch[i].channel >= 0) branch_release(&set->branch[set->fixed_count + i]);
    EnterCriticalSection(&set->scan_lock);
    set->ignore_until = now + BAND_SETTLE_SEC;
    set->centre_hz = centre;
    sched_reset(&set->sched, channel_count, excluded);
    LeaveCriticalSection(&set->scan_lock);
}

static int init_branch(DqBranches *set, Branch *b, int index, int scan, const float *taps, int ntaps, const float *rs_taps, int nrs,
                       int decimation, int interp, int decim, double frequency, const char *status_endpoint) {
    b->set = set, b->index = index, b->scan = scan;
    b->frequency_hz = frequency;
    b->centre_hz = set->centre_hz;
    b->status.socket = INVALID_SOCKET;
    b->status.source = STATUS_SOURCE_RF;
    b->xl = sd_xl_create(decimation, taps, ntaps, scan ? 0.0 : frequency - set->centre_hz, set->rate);
    b->rs = sd_rs_create(interp, decim, rs_taps, nrs);
    if (!b->xl || !b->rs) return -1;
    if (status_endpoint) {
        struct sockaddr_in address;
        if (!ipc_parse_endpoint(status_endpoint, &address)) b->status.socket = ipc_connect(&address, 50, 1000);
    }
    InitializeCriticalSection(&b->lock);
    b->wake = CreateEventW(NULL, FALSE, FALSE, NULL);
    return 0;
}

DqBranches *dqb_create(const Json *plan, const char *status_endpoint) {
    const Json *targets = json_get(plan, "targets"), *scan = json_get(plan, "scan"), *t;
    const int fixed = targets ? targets->count : 0, scan_branches = scan ? (int)json_number(json_get(scan, "branches"), 3) : 0;
    DqBranches *set;
    int i = 0;
    if (fixed + scan_branches < 1) return NULL;
    if (!(set = (DqBranches *)calloc(1, sizeof *set))) return NULL;
    set->branch = (Branch *)calloc((size_t)(fixed + scan_branches), sizeof(Branch));
    if (!set->branch) return free(set), NULL;
    InitializeCriticalSection(&set->scan_lock);
    {
        const Json *dir = json_get(plan, "directory");
        snprintf(set->directory, sizeof set->directory, "%s", dir && dir->string ? dir->string : "data\\dqpsk");
    }
    set->save_iq = json_number(json_get(plan, "save_iq"), 1) != 0;
    set->save_data = json_number(json_get(plan, "save_data"), 1) != 0;
    set->rate = json_number(json_get(plan, "rate"), 800000.0);
    set->centre_hz = json_number(json_get(plan, "center_hz"), 0);
    set->spacing = json_number(json_get(plan, "spacing"), 6250.0);
    set->fixed_count = fixed;
    if (targets)
        for (t = targets->child; t; t = t->next, ++i) {
            Branch *b = &set->branch[i];
            int ntaps = 0, nrs = 0;
            float *taps = json_floats(json_get(t, "taps"), &ntaps), *rs_taps = json_floats(json_get(t, "rs_taps"), &nrs);
            const Json *meta = json_get(plan, "metadata_json");
            const double frequency = json_number(json_get(t, "frequency_hz"), 0);
            int bad;
            if (!taps || !rs_taps) return fprintf(stderr, "DQPSK: the plan lacks filter taps\n"), free(taps), free(rs_taps), dqb_close(set), NULL;
            bad = init_branch(set, b, i, 0, taps, ntaps, rs_taps, nrs, (int)json_number(json_get(t, "decimation"), 1),
                              (int)json_number(json_get(t, "interp"), 1), (int)json_number(json_get(t, "decim"), 1), frequency, status_endpoint);
            free(taps);
            free(rs_taps);
            if (bad) return fprintf(stderr, "DQPSK: the filters did not start\n"), dqb_close(set), NULL;
            if (session_open(&b->session, set->directory, meta && meta->string ? meta->string : NULL, set->save_iq, set->save_data, frequency))
                return fprintf(stderr, "DQPSK: cannot create the session folder\n"), dqb_close(set), NULL;
            b->receiver = dqr_new(on_burst, on_activity, b);
            b->has_session = 1;
            b->assigned = 1;
            if (set->n_fixed < 8) set->fixed_frequencies[set->n_fixed++] = frequency;
            b->thread = CreateThread(NULL, 0, analysis_thread, b, 0, NULL);
            if (!b->receiver || !b->thread) return dqb_close(set), NULL;
            ++set->count;
            printf("DQPSK/RTCM enabled: %.6f MHz\n", frequency / 1e6);
        }
    if (scan_branches) {
        int ntaps = 0, nrs = 0, k;
        float *taps = json_floats(json_get(scan, "taps"), &ntaps), *rs_taps = json_floats(json_get(scan, "rs_taps"), &nrs);
        if (!taps || !rs_taps) return fprintf(stderr, "DQPSK scan: the plan lacks filter taps\n"), free(taps), free(rs_taps), dqb_close(set), NULL;
        set->scan = 1;
        set->sched.branch_count = scan_branches > SCAN_MAX_BRANCHES ? SCAN_MAX_BRANCHES : scan_branches;
        for (k = 0; k < set->sched.branch_count; ++k) {
            Branch *b = &set->branch[fixed + k];
            if (init_branch(set, b, fixed + k, 1, taps, ntaps, rs_taps, nrs, (int)json_number(json_get(scan, "decimation"), 1),
                            (int)json_number(json_get(scan, "interp"), 1), (int)json_number(json_get(scan, "decim"), 1), 0.0, status_endpoint)) {
                free(taps);
                free(rs_taps);
                return fprintf(stderr, "DQPSK scan: the filters did not start\n"), dqb_close(set), NULL;
            }
            b->thread = CreateThread(NULL, 0, analysis_thread, b, 0, NULL);
            if (!b->thread) return free(taps), free(rs_taps), dqb_close(set), NULL;
            ++set->count;
        }
        free(taps);
        free(rs_taps);
        set->channel_count = (int)json_number(json_get(scan, "channels"), 0);
        scan_retune(set, set->centre_hz, set->channel_count, 0.0);
        printf("DQPSK scan enabled: %d confirmation branches over %d channels\n", set->sched.branch_count, set->channel_count);
    }
    fflush(stdout);
    return set;
}

void dqb_feed(DqBranches *set, const float *iq, int n) {
    int i;
    if (!set) return;
    for (i = 0; i < set->count; ++i) {
        Branch *b = &set->branch[i];
        int m, k, skip = 0;
        if (!b->assigned) continue;   /* an idle scan branch does no work */
        if (n * 2 > b->mid_cap) {
            free(b->mid);
            b->mid_cap = n * 2 + 1024;
            b->mid = (float *)malloc(sizeof(float) * (size_t)b->mid_cap);
            free(b->out);
            b->out_cap = n * 2 + 4096;
            b->out = (float *)malloc(sizeof(float) * (size_t)b->out_cap);
            if (!b->mid || !b->out) return;
        }
        m = sd_xl_process(b->xl, iq, n, b->mid, b->mid_cap / 2);
        if (m <= 0) continue;
        k = sd_rs_process(b->rs, b->mid, m, b->out, b->out_cap / 2);
        if (k <= 0) continue;
        if (b->scan) {
            skip = b->discard < k ? b->discard : k;
            b->discard -= skip;
            if (skip == k) continue;
        }
        EnterCriticalSection(&b->lock);
        if (!b->stopping && !b->paused && b->queued < QUEUE_MAX) {
            Chunk *chunk = (Chunk *)calloc(1, sizeof *chunk);
            if (chunk && (chunk->data = (float *)malloc(sizeof(float) * 2 * (size_t)(k - skip)))) {
                memcpy(chunk->data, b->out + 2 * (size_t)skip, sizeof(float) * 2 * (size_t)(k - skip));
                chunk->type = ITEM_IQ, chunk->n = k - skip, chunk->offset = b->offset, chunk->generation = b->generation;
                if (b->tail) b->tail->next = chunk;
                else b->head = chunk;
                b->tail = chunk;
                ++b->queued;
                SetEvent(b->wake);
            } else {
                free(chunk);
            }
        }
        b->offset += k - skip;   /* a skipped chunk is the gap the next accepted one records */
        LeaveCriticalSection(&b->lock);
    }
}

/* a band switch: the fixed branches analyse only while tuned as they were built; the scan follows the new raster */
void dqb_retune_band(DqBranches *set, double centre_hz, int channel_count, double now) {
    int i;
    if (!set) return;
    for (i = 0; i < set->fixed_count; ++i) {
        EnterCriticalSection(&set->branch[i].lock);
        set->branch[i].paused = fabs(centre_hz - set->branch[i].centre_hz) > 0.5;
        LeaveCriticalSection(&set->branch[i].lock);
    }
    if (set->scan) scan_retune(set, centre_hz, channel_count, now);
}

void dqb_close(DqBranches *set) {
    int i;
    if (!set) return;
    for (i = 0; i < set->count; ++i) {
        Branch *b = &set->branch[i];
        b->stopping = 1;
        SetEvent(b->wake);
    }
    for (i = 0; i < set->count; ++i) {
        Branch *b = &set->branch[i];
        if (b->thread) {
            if (WaitForSingleObject(b->thread, 15000) == WAIT_TIMEOUT) fprintf(stderr, "DQPSK worker did not finish within 15 seconds\n");
            CloseHandle(b->thread);
        }
        if (b->xl) sd_xl_destroy(b->xl);
        if (b->rs) sd_rs_destroy(b->rs);
        free(b->mid);
        free(b->out);
        if (b->status.socket != INVALID_SOCKET) {
            ipc_status_flush(&b->status);
            closesocket(b->status.socket);
        }
    }
    free(set->branch);
    free(set);
}
