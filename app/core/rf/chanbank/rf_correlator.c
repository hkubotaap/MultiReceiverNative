/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The sync-word correlator in C (core/rf/sync_word_correlator.py SyncWordCorrelator, SSE mode), towards an RF
 * backend without Python.
 *
 * Step 1 covers what every frame goes through: the all-channel and per-channel scans (sync_scan.c), frame
 * collection and the missed-slot count, the flywheel probe, the ghost check (power history, transmitters,
 * spur table, recent frames), the relaxed thresholds of strong channels, the frame times, the FramePacket
 * bytes, the 1-s debug status texts, and the band-switch reset. Step 2: the frame re-extraction from the
 * channel bank's matched-filter ring (frame_refine.make_source + _with_refined, fr_refine). Step 3: the backfill
 * (_backfill_frames / _send_backfill, with traffic_identity and delivered on protocol_core.c's decoders). Step 4:
 * the call-head search (_maybe_lookback, _detected_sync_burst; rf_lookback.c). Not carried over: the
 * diagnostics files (lookback.log and the saved rings, STD_T98_LOOKBACK_DIAGNOSTICS), correlation mode.
 *
 * Every rule and float operation is the Python code's; tests/test_rf_correlator.py runs both on the same
 * IQ capture through the C channel bank with one clock and compares every packet and status text. */
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "protocol_core.h"
#include "rf_lookback.h"

#ifdef _WIN32
#define RC_EXPORT __declspec(dllexport)
#else
#define RC_EXPORT __attribute__((visibility("default")))
#endif

/* sync_scan.c */
int ss_scan_rows(int rows, int length, const float *word, float gain, int use_gain, float *shift, const int *channels,
                 const float *const *data, const int *counts, const float *thresholds, unsigned char *matched,
                 float *best, float *last);
int ss_scan_channel(float *reg, int length, const float *word, const float *symbols, int n, float threshold,
                    int *result, float *values);
/* chanbank.c, frame_refine.c */
typedef struct cb_bank cb_bank;
int cb_lookback(const cb_bank *b, int index, float *out, int cap);
int cb_pending(const cb_bank *b, int index);
int fr_refine(const float *tail, int n, double start, double sps, double symbol_gain, int inverted, float *out);

#define WORD 10
#define PACKET 192
#define MAX_TRACKED_MISSED_FRAMES 12
#define FLYWHEEL_SLACK 2
#define BAND_SWITCH_SETTLE_SECONDS 0.6
#define RF_DEBUG_REPORT_INTERVAL_SEC 1.0
#define RF_DEBUG_ACTIVE_WINDOW_SEC 2.0
#define GHOST_MARGIN_DB 15.0
#define GHOST_MATCH 0.85
#define GHOST_RECENT_SEC 0.5
#define GHOST_POWER_HOLD_SEC 1.0
#define GHOST_SPUR_ORDERS 8
#define GHOST_SPUR_SLACK 0.5
#define STRONG_CHANNEL_DB 20.0
#define STRONG_SYNC_RATIO 0.2

#define FLAG_SYNC_DETECTED (1 << 0)
#define FLAG_SOFT_SYMBOLS (1 << 3)
#define FLAG_FLYWHEEL (1 << 4)
#define FLAG_DUAL (1 << 8)
#define FLAG_BACKFILL (1 << 9)
#define BAUD_RATE 2400.0
#define SAME_CALL_SLACK_SYMBOLS 3
#define BACKFILL_MAX_SLOTS 8
#define BACKFILL_STOP_FAILURES 2
#define BACKFILL_MATCH 0.85
#define BACKFILL_MAX_PER_SECOND 10
#define SENT_FRAMES_KEPT 40
#define FLAG_LOOKBACK (1 << 5)
#define FLAG_COMBINED (1 << 6)
#define LOOKBACK_MIN_INTERVAL_SYMBOLS 600
#define LOOKBACK_MAX_PER_SECOND 5
#define LOOKBACK_PENDING_SYMBOLS 3600
#define REFINE_WINDOW_SYMBOLS 3
#define MMSE_CENTRE 3.5
#define FLAG_INVERTED (1 << 7)

typedef int (*RcSend)(const uint8_t *payload, size_t size, void *context);
typedef void (*RcPublish)(int channel_id, const char *json, size_t size, void *context);
typedef double (*RcMonotonic)(void *context);
typedef long long (*RcMonotonicNs)(void *context);

typedef struct {
    double at;
    int channel;
    int8_t hard[PACKET];
} Recent;

typedef struct {
    double at;
    double *db;     /* channels */
} PowerEntry;

typedef struct rc_t {
    int channels;
    float word[WORD];
    double energy, ratio, match_threshold;
    float input_gain;
    int flywheel_probe;
    RcSend send;
    RcPublish publish;
    RcMonotonic monotonic;
    RcMonotonicNs monotonic_ns;
    void *context;

    float *shift;               /* channels x WORD */
    uint8_t *collecting, *inverted;
    float *bufs;                /* channels x PACKET */
    int *collected;
    long long *seen, *last_start, *prev_start;
    uint8_t *has_last, *has_prev;
    int *missed;
    uint32_t sequence;
    long long *last_sent_ns;
    /* statistics */
    long long *detect_count, *send_ok, *send_fail, *ghost_dropped;
    float *last_metric, *best_metric, *detect_metric;
    uint8_t *has_best, *has_detect_metric;
    double *last_detect_at;
    double next_debug_at;
    /* flywheel */
    long long *fly_next, *fly_hist_start;
    uint8_t *fly_armed, *fly_inverted;
    int *fly_left;
    float **fly_hist;
    int *fly_len, *fly_cap;
    const float **chunk;        /* this batch's symbols and their absolute start */
    long long *chunk_base;
    int *chunk_count;
    /* ghost */
    int has_plan;
    double plan_step_hz, plan_spacing_hz, plan_center, plan_lo;
    int plan_num_channels;
    uint8_t *spur;              /* channels x channels, 0 until made */
    int spur_ready;
    double *power_db;           /* NULL: none this batch */
    double *power_db_store;
    PowerEntry *history;
    int history_count, history_cap;
    Recent *recent;
    int recent_count, recent_cap;
    int *peaks;
    int peak_count, peaks_ready;
    float *thresholds;          /* NULL: match_threshold everywhere */
    float *threshold_store;
    /* the frame re-extraction (frame_refine.make_source over the channel bank's ring) */
    const cb_bank *bank;
    double sps, symbol_gain;
    int lookback_samples, frame_refine;
    float *tail;
    long long *refine_sent;
    /* the backfill: per channel the candidates sent recently (encoded symbols, oldest first) */
    int backfill;
    int8_t *sent;               /* channels x SENT_FRAMES_KEPT x PACKET */
    int *sent_head, *sent_count;
    double backfill_times[BACKFILL_MAX_PER_SECOND];
    int backfill_time_count;
    long long *backfill_sent;
    /* the call-head search */
    int lookback;
    LbCombiner *combiner;
    LbWork work;
    float *ring;
    double *ring_x;
    long long *lb_next_at, *lb_pending, *lb_last_ns;
    uint8_t *lb_has_next, *lb_has_pending, *lb_has_last, *lb_done;
    char (*lb_last_csm)[16];
    long long *lb_tried, *lb_found, *lb_combined;
    double search_times[LOOKBACK_MAX_PER_SECOND];
    int search_time_count;
    /* band switch */
    int reset_requested;
    struct rc_t *standard;
    double sending_start;
    int has_sending_start;
    double discard_until;
    /* scratch */
    int *rows_channels, *rows_counts, *individual;
    const float **rows_data;
    float *rows_thresholds, *rows_best, *rows_last, *scaled;
    int scaled_cap;
    uint8_t *rows_matched;
} rc_t;

/* ---- small helpers ----------------------------------------------------------------------------------------- */

static int8_t quantize(float v) {   /* quantize_float_symbols */
    if (v != v) return 0;
    return v > 0.0f ? (v > 2.0f ? 3 : 1) : (v <= -2.0f ? -3 : -1);
}

static int8_t encode_soft(float raw) {   /* encode_soft_symbols */
    float scaled = nearbyintf(raw * 16.0f);
    int soft;
    scaled = scaled < -127.0f ? -127.0f : scaled > 127.0f ? 127.0f : scaled;
    soft = (int)scaled;
    if (raw > 2.0f && soft <= 32) soft = 33;
    if (raw > 0.0f && raw <= 2.0f && soft < 1) soft = 1;
    if (raw > -2.0f && raw <= 0.0f && soft <= -32) soft = -31;
    if (raw <= 0.0f && soft > 0) soft = 0;
    return (int8_t)soft;
}

static double now_s(rc_t *c) { return c->monotonic(c->context); }

/* FramePacket(...).encode() */
static int send_frame(rc_t *c, int channel, long long ns, int flags, const float *const *frames, int frame_count,
                      int missed) {
    uint8_t packet[24 + 4 * PACKET];
    const int count = PACKET * frame_count;
    unsigned long long u = (unsigned long long)ns;
    int i, f;
    packet[0] = 1, packet[1] = 0, packet[2] = 1, packet[3] = 0;
    for (i = 0; i < 4; ++i) packet[4 + i] = (uint8_t)(c->sequence >> (8 * i));
    for (i = 0; i < 8; ++i) packet[8 + i] = (uint8_t)(u >> (8 * i));
    packet[16] = (uint8_t)(channel + 1), packet[17] = (uint8_t)((channel + 1) >> 8);
    packet[18] = (uint8_t)flags, packet[19] = (uint8_t)(flags >> 8);
    packet[20] = (uint8_t)count, packet[21] = (uint8_t)(count >> 8);
    missed = missed < 0 ? 0 : missed > 0xffff ? 0xffff : missed;
    packet[22] = (uint8_t)missed, packet[23] = (uint8_t)(missed >> 8);
    for (f = 0; f < frame_count; ++f)
        for (i = 0; i < PACKET; ++i) packet[24 + f * PACKET + i] = (uint8_t)encode_soft(frames[f][i]);
    ++c->sequence;
    return c->send(packet, (size_t)(24 + count), c->context);
}

/* _send: the transport, and each candidate kept (as sent: int8 / 16) for delivered() */
static int send_kept(rc_t *c, int channel, long long ns, int flags, const float *const *frames, int frame_count,
                     int missed, long long start) {
    int f, i;
    for (f = 0; f < frame_count; ++f) {
        int8_t *slot;
        const int at = (c->sent_head[channel] + c->sent_count[channel]) % SENT_FRAMES_KEPT;
        if (c->sent_count[channel] == SENT_FRAMES_KEPT) c->sent_head[channel] = (c->sent_head[channel] + 1) % SENT_FRAMES_KEPT;
        else ++c->sent_count[channel];
        slot = c->sent + ((size_t)channel * SENT_FRAMES_KEPT + at) * PACKET;
        for (i = 0; i < PACKET; ++i) slot[i] = encode_soft(frames[f][i]);
    }
    c->sending_start=(double)start;c->has_sending_start=1;
    const int result=send_frame(c, channel, ns, flags, frames, frame_count, missed);
    c->has_sending_start=0;return result;
}

static long long frame_ns(rc_t *c, int channel, long long ns) {   /* _frame_ns */
    if (ns < c->last_sent_ns[channel] + 1) ns = c->last_sent_ns[channel] + 1;
    c->last_sent_ns[channel] = ns;
    return ns;
}

/* ---- status texts (json.dumps with ensure_ascii) ------------------------------------------------------------- */

typedef struct {
    char *data;
    size_t size, capacity;
    int failed;
} Text;

static void put(Text *t, const char *s, size_t n) {
    if (t->failed) return;
    if (t->size + n + 1 > t->capacity) {
        size_t capacity = t->capacity ? t->capacity : 512;
        char *grown;
        while (capacity < t->size + n + 1) capacity *= 2;
        if (!(grown = (char *)realloc(t->data, capacity))) {
            t->failed = 1;
            return;
        }
        t->data = grown, t->capacity = capacity;
    }
    memcpy(t->data + t->size, s, n);
    t->size += n;
    t->data[t->size] = 0;
}

static void puts_(Text *t, const char *s) { put(t, s, strlen(s)); }

static void putf(Text *t, const char *format, ...) {
    char buffer[256];
    va_list args;
    int n;
    va_start(args, format);
    n = vsnprintf(buffer, sizeof buffer, format, args);
    va_end(args);
    if (n < 0 || n >= (int)sizeof buffer) t->failed = 1;
    else put(t, buffer, (size_t)n);
}

/* a JSON string of UTF-8 text, non-ASCII as \uXXXX (BMP; surrogate pairs above) */
static void put_json_string(Text *t, const char *s) {
    const unsigned char *p = (const unsigned char *)s;
    put(t, "\"", 1);
    while (*p) {
        unsigned code;
        int extra;
        if (*p < 0x80) {
            if (*p == '"') put(t, "\\\"", 2);
            else if (*p == '\\') put(t, "\\\\", 2);
            else if (*p < 0x20) putf(t, "\\u%04x", *p);
            else put(t, (const char *)p, 1);
            ++p;
            continue;
        }
        extra = *p >= 0xf0 ? 3 : *p >= 0xe0 ? 2 : 1;
        code = *p & (0x3f >> extra);
        ++p;
        while (extra-- && *p) code = code << 6 | (*p++ & 0x3f);
        if (code >= 0x10000) {
            code -= 0x10000;
            putf(t, "\\u%04x\\u%04x", 0xd800 + (code >> 10), 0xdc00 + (code & 0x3ff));
        } else putf(t, "\\u%04x", code);
    }
    put(t, "\"", 1);
}

static void put_metric(Text *t, int has, float metric) {   /* _format_metric */
    if (has) putf(t, "%.1f", (double)metric);
    else put(t, "n/a", 3);
}

static void publish_debug(rc_t *c) {   /* _maybe_publish_debug_metrics */
    const double now = now_s(c);
    long long detected = 0, ok = 0, fail = 0;
    int ch, active = 0;
    Text summary = {0}, json = {0};
    if (now < c->next_debug_at) return;
    for (ch = 0; ch < c->channels; ++ch) {
        detected += c->detect_count[ch], ok += c->send_ok[ch], fail += c->send_fail[ch];
        if (c->last_detect_at[ch] != 0.0 && now - c->last_detect_at[ch] <= RF_DEBUG_ACTIVE_WINDOW_SEC) ++active;
    }
    putf(&summary, "sync=%lld ipc=%lld/%lld mode=sse thr=%.1f active=%d", detected, ok, fail, c->match_threshold,
         active);
    puts_(&json, "{\"event\":\"service_metrics\",\"summary\":");
    put_json_string(&json, summary.data ? summary.data : "");
    put(&json, "}", 1);
    if (!json.failed && !summary.failed) c->publish(0, json.data, json.size, c->context);
    free(summary.data), free(json.data);
    for (ch = 0; ch < c->channels; ++ch) {
        Text text = {0}, out = {0};
        if (c->detect_count[ch] <= 0 && c->send_fail[ch] <= 0) continue;
        if (c->last_detect_at[ch] != 0.0 && now - c->last_detect_at[ch] > RF_DEBUG_ACTIVE_WINDOW_SEC &&
            c->send_fail[ch] <= 0)
            continue;
        putf(&text, "sync=%lld ipc=%lld/%lld sse=", c->detect_count[ch], c->send_ok[ch], c->send_fail[ch]);
        put_metric(&text, c->has_detect_metric[ch], c->detect_metric[ch]);
        putf(&text, " thr=%.1f best=", c->match_threshold);
        put_metric(&text, c->has_best[ch], c->best_metric[ch]);
        if (c->lb_tried[ch])   /* the call-head search: found/tried */
            putf(&text, " \xe9\xa0\xad\xe6\x8e\xa2\xe3\x81\x97=%lld/%lld", c->lb_found[ch], c->lb_tried[ch]);
        if (c->lb_combined[ch])   /* combined bursts */
            putf(&text, " \xe9\x87\x8d\xe3\x81\xad\xe5\x90\x88\xe3\x82\x8f\xe3\x81\x9b=%lld", c->lb_combined[ch]);
        if (c->ghost_dropped[ch]) putf(&text, " \xe6\xb7\xb7\xe5\x85\xa5\xe9\x99\xa4\xe5\x8e\xbb=%lld", c->ghost_dropped[ch]);
        if (c->refine_sent[ch])   /* the re-extraction count */
            putf(&text, " \xe5\x88\x87\xe3\x82\x8a\xe5\x87\xba\xe3\x81\x97\xe7\x9b\xb4\xe3\x81\x97=%lld",
                 c->refine_sent[ch]);
        if (c->backfill_sent[ch])   /* the backfill count */
            putf(&text, " \xe3\x81\x95\xe3\x81\x8b\xe3\x81\xae\xe3\x81\xbc\xe3\x82\x8a=%lld", c->backfill_sent[ch]);
        puts_(&out, "{\"event\":\"channel_state\",\"rf_debug\":");
        put_json_string(&out, text.data ? text.data : "");
        put(&out, "}", 1);
        if (!out.failed && !text.failed) c->publish(ch + 1, out.data, out.size, c->context);
        free(text.data), free(out.data);
    }
    c->next_debug_at = now + RF_DEBUG_REPORT_INTERVAL_SEC;
}

/* ---- ghost check ------------------------------------------------------------------------------------------- */

static int plan_channels(const rc_t *c, int limit) {
    int n = c->has_plan ? c->plan_num_channels : c->channels;
    return n < limit ? n : limit;
}

static void make_spur_table(rc_t *c) {   /* _spur_table */
    const int n = c->channels;
    int a, b, k;
    memset(c->spur, 0, (size_t)n * n);
    c->spur_ready = 1;
    if (!c->has_plan || !c->plan_step_hz || !c->plan_spacing_hz) return;
    {
        const double step = c->plan_step_hz / c->plan_spacing_hz, centre = c->plan_center, lo = c->plan_lo;
        double orders[2 * GHOST_SPUR_ORDERS + 1];
        for (k = 0; k <= 2 * GHOST_SPUR_ORDERS; ++k) orders[k] = (double)(k - GHOST_SPUR_ORDERS) * step;
        for (a = 0; a < n; ++a)
            for (b = 0; b < n; ++b) {
                const double x = (double)a - centre, y = (double)b - centre;
                int related = 0;
                for (k = 0; k <= 2 * GHOST_SPUR_ORDERS && !related; ++k) {
                    if (k != GHOST_SPUR_ORDERS && fabs((y - x) - orders[k]) <= GHOST_SPUR_SLACK) related = 1;
                    if (fabs((y + x - 2 * lo) - orders[k]) <= GHOST_SPUR_SLACK) related = 1;
                    if (fabs((y + 3 * x - 4 * lo) - orders[k]) <= GHOST_SPUR_SLACK) related = 1;
                }
                c->spur[(size_t)a * n + b] = (uint8_t)related;
            }
    }
}

static int compare_desc(const void *x, const void *y, void *power) {
    const double a = ((const double *)power)[*(const int *)x], b = ((const double *)power)[*(const int *)y];
    return a > b ? -1 : a < b ? 1 : (*(const int *)x - *(const int *)y);
}

#ifdef _MSC_VER
#define RF_THREAD_LOCAL __declspec(thread)
#else
#define RF_THREAD_LOCAL _Thread_local
#endif
static RF_THREAD_LOCAL const double *g_sort_power;
static int compare_desc_global(const void *x, const void *y) { return compare_desc(x, y, (void *)g_sort_power); }

static void transmitters(rc_t *c) {   /* _transmitters (the set of peaks does not depend on how ties sort) */
    const double *p = c->power_db;
    const int n = plan_channels(c, c->channels);
    int i, count = 0;
    if (c->peaks_ready) return;
    if (!c->spur_ready) make_spur_table(c);
    for (i = 0; i < n; ++i) {
        const double left = i ? p[i - 1] : -INFINITY, right = i + 1 < n ? p[i + 1] : -INFINITY;
        if (p[i] >= left && p[i] >= right) c->individual[count++] = i;
    }
    g_sort_power = p;
    qsort(c->individual, (size_t)count, sizeof(int), compare_desc_global);
    c->peak_count = 0;
    for (i = 0; i < count; ++i) {
        const int index = c->individual[i];
        const double floor = p[index] + GHOST_MARGIN_DB;
        int k, excluded = 0;
        for (k = 0; k < c->peak_count && !excluded; ++k) {
            const int kept = c->peaks[k];
            if (p[kept] >= floor && c->spur[(size_t)kept * c->channels + index]) excluded = 1;
        }
        if (!excluded) c->peaks[c->peak_count++] = index;
    }
    c->peaks_ready = 1;
}

static int add_recent(rc_t *c, int channel, const int8_t *hard, double at) {
    if (c->recent_count == c->recent_cap) {
        const int cap = c->recent_cap ? 2 * c->recent_cap : 64;
        Recent *grown = (Recent *)realloc(c->recent, (size_t)cap * sizeof(Recent));
        if (!grown) return -1;
        c->recent = grown, c->recent_cap = cap;
    }
    c->recent[c->recent_count].at = at;
    c->recent[c->recent_count].channel = channel;
    memcpy(c->recent[c->recent_count].hard, hard, PACKET);
    ++c->recent_count;
    return 0;
}

/* _ghost: 1 when frame is a copy of a much stronger channel's signal; else remembered (0) */
static int ghost(rc_t *c, int channel, const float *frame) {
    const double *power = c->power_db;
    int8_t hard[PACKET];
    int i, k, strong_any = 0;
    if (!power) return 0;
    for (i = 0; i < PACKET; ++i) hard[i] = quantize(frame[i]);
    transmitters(c);
    for (k = 0; k < c->peak_count; ++k) {
        const int index = c->peaks[k];
        if (index != channel && power[index] >= power[channel] + GHOST_MARGIN_DB) strong_any = 1;
    }
    if (strong_any) {
        for (i = 0; i < c->recent_count; ++i) {
            const int other = c->recent[i].channel;
            int strong = 0, same = 0, j;
            for (k = 0; k < c->peak_count && !strong; ++k)
                strong = c->peaks[k] == other && other != channel && power[other] >= power[channel] + GHOST_MARGIN_DB;
            if (!strong) continue;
            for (j = 0; j < PACKET; ++j) same += c->recent[i].hard[j] == hard[j];
            if ((double)same / PACKET >= GHOST_MATCH) return 1;
        }
        for (k = 0; k < c->peak_count; ++k) {
            const int index = c->peaks[k];
            if (index != channel && power[index] >= power[channel] + GHOST_MARGIN_DB &&
                c->spur[(size_t)index * c->channels + channel])
                return 1;
        }
    }
    add_recent(c, channel, hard, now_s(c));
    return 0;
}

static int compare_double(const void *x, const void *y) {
    const double a = *(const double *)x, b = *(const double *)y;
    return a < b ? -1 : a > b;
}

static void update_thresholds(rc_t *c) {   /* _update_thresholds */
    const double relaxed = c->energy * STRONG_SYNC_RATIO;
    const int n = plan_channels(c, c->channels);
    double *sorted, floor;
    int i, any = 0;
    c->thresholds = NULL;
    if (!c->power_db || relaxed <= c->match_threshold || n < 1) return;
    sorted = (double *)malloc((size_t)n * sizeof(double));
    if (!sorted) return;
    memcpy(sorted, c->power_db, (size_t)n * sizeof(double));
    qsort(sorted, (size_t)n, sizeof(double), compare_double);
    floor = n % 2 ? sorted[n / 2] : (sorted[n / 2 - 1] + sorted[n / 2]) / 2.0;   /* np.median */
    free(sorted);
    for (i = 0; i < c->channels; ++i) {
        const int strong = i < n && c->power_db[i] >= floor + STRONG_CHANNEL_DB;
        c->threshold_store[i] = strong ? (float)relaxed : (float)c->match_threshold;
        any |= strong;
    }
    if (any) c->thresholds = c->threshold_store;
}

static void update_powers(rc_t *c, const double *power) {   /* _update_powers */
    double now;
    int i, kept = 0;
    c->power_db = NULL;
    c->peaks_ready = 0;
    if (!power) return;
    now = now_s(c);
    for (i = 0; i < c->recent_count; ++i)
        if (now - c->recent[i].at <= GHOST_RECENT_SEC) c->recent[kept++] = c->recent[i];
    c->recent_count = kept;
    for (i = 0, kept = 0; i < c->history_count; ++i) {
        if (now - c->history[i].at <= GHOST_POWER_HOLD_SEC) {
            PowerEntry entry = c->history[i];
            c->history[i] = c->history[kept];
            c->history[kept++] = entry;
        }
    }
    c->history_count = kept;
    if (c->history_count == c->history_cap) {
        const int cap = c->history_cap ? 2 * c->history_cap : 32;
        PowerEntry *grown = (PowerEntry *)realloc(c->history, (size_t)cap * sizeof(PowerEntry));
        if (!grown) return;
        for (i = c->history_cap; i < cap; ++i) grown[i].db = NULL;
        c->history = grown, c->history_cap = cap;
    }
    {
        PowerEntry *entry = &c->history[c->history_count];
        if (!entry->db && !(entry->db = (double *)malloc((size_t)c->channels * sizeof(double)))) return;
        entry->at = now;
        for (i = 0; i < c->channels; ++i) entry->db[i] = 10.0 * log10(power[i] + 1e-20);
        ++c->history_count;
    }
    for (i = 0; i < c->channels; ++i) {
        double best = c->history[0].db[i];
        int k;
        for (k = 1; k < c->history_count; ++k)
            if (c->history[k].db[i] > best || c->history[k].db[i] != c->history[k].db[i]) best = c->history[k].db[i];
        c->power_db_store[i] = best;
    }
    c->power_db = c->power_db_store;
    update_thresholds(c);
}

/* ---- the frame re-extraction --------------------------------------------------------------------------------- */

/* frame_refine.make_source's source(index, symbols_back, inverted): 1 with out, 0 for None, -1 for an error */
static int refine_source(rc_t *c, int ch, long long back, int inverted, float *out) {
    const int pending = cb_pending(c->bank, ch);
    double want = ceil(((double)back + REFINE_WINDOW_SYMBOLS + 2) * c->sps + pending + c->sps);   /* tail_length */
    int size, count, status;
    if (want > 2e9) want = 2e9;
    size = (int)want + 16;
    if (size > c->lookback_samples) size = c->lookback_samples;
    if (size <= 0) return 0;
    count = cb_lookback(c->bank, ch, c->tail, size);
    if ((double)count < PACKET * c->sps) return 0;
    status = fr_refine(c->tail, count, (double)count - pending - (c->sps - MMSE_CENTRE) - (double)back * c->sps, c->sps,
                       c->symbol_gain, inverted, out);
    return status < 0 ? -1 : status ? 1 : 0;
}

/* _with_refined: the frame, and in refined its re-extraction when that decides any symbol differently (1) */
static int with_refined(rc_t *c, int ch, long long start, const float *frame, int inverted, float *refined) {
    long long back;
    int i;
    if (!c->bank || !c->frame_refine) return 0;
    back = c->seen[ch] - 1 - start;
    if (back < PACKET - 1) return 0;
    if (refine_source(c, ch, back, inverted, refined) != 1) return 0;
    for (i = 0; i < PACKET; ++i)
        if (quantize(refined[i]) != quantize(frame[i])) {
            ++c->refine_sent[ch];
            return 1;
        }
    return 0;
}

/* ---- flywheel ---------------------------------------------------------------------------------------------- */

static int fly_reserve(rc_t *c, int ch, int need) {
    if (need > c->fly_cap[ch]) {
        int cap = c->fly_cap[ch] ? c->fly_cap[ch] : 1024;
        float *grown;
        while (cap < need) cap *= 2;
        if (!(grown = (float *)realloc(c->fly_hist[ch], (size_t)cap * sizeof(float)))) return -1;
        c->fly_hist[ch] = grown, c->fly_cap[ch] = cap;
    }
    return 0;
}

static void fly_extend(rc_t *c, int ch, const float *chunk, int count, long long base) {   /* _flywheel_extend */
    const long long end = c->fly_hist_start[ch] + c->fly_len[ch];
    long long skip = end - base;
    int i, n;
    if (skip < 0) skip = 0;
    if (skip >= count) return;
    n = count - (int)skip;
    if (fly_reserve(c, ch, c->fly_len[ch] + n)) return;
    for (i = 0; i < n; ++i) {
        const float v = chunk[skip + i];
        c->fly_hist[ch][c->fly_len[ch] + i] = c->input_gain != 1.0f ? v * c->input_gain : v;
    }
    c->fly_len[ch] += n;
}

/* np.sum((history[a:a+WORD] - word) ** 2) in float32: NumPy's pairwise order for 8 <= n < 16 */
static float window_error(const float *x, const float *word) {
    float d[WORD], r[8], sum;
    int i;
    for (i = 0; i < WORD; ++i) d[i] = (x[i] - word[i]) * (x[i] - word[i]);
    for (i = 0; i < 8; ++i) r[i] = d[i];
    sum = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
    for (i = 8; i < WORD; ++i) sum += d[i];
    return 0.0f + sum;
}

static void fly_slots(rc_t *c, int ch, int has_before, long long before) {   /* _flywheel_slots */
    int has_limit = has_before;
    long long limit = before;
    if (!has_limit && c->collecting[ch]) has_limit = 1, limit = c->last_start[ch];
    while (c->fly_armed[ch]) {
        const long long expected = c->fly_next[ch], start = c->fly_hist_start[ch];
        float word[WORD], errors[2 * FLYWHEEL_SLACK + 1];
        const float *history = c->fly_hist[ch], *frame;
        int o, best = 0, slot, any = 0, i;
        long long next;
        if (has_limit && expected + FLYWHEEL_SLACK >= limit) return;
        if (start + c->fly_len[ch] < expected + FLYWHEEL_SLACK + PACKET) return;
        for (i = 0; i < WORD; ++i) word[i] = c->fly_inverted[ch] ? -c->word[i] : c->word[i];
        for (o = -FLYWHEEL_SLACK; o <= FLYWHEEL_SLACK; ++o) {
            errors[o + FLYWHEEL_SLACK] = window_error(history + (expected + o - start), word);
            if ((double)errors[o + FLYWHEEL_SLACK] < (double)errors[best]) best = o + FLYWHEEL_SLACK;
        }
        o = best - FLYWHEEL_SLACK;
        frame = history + (expected + o - start);
        slot = MAX_TRACKED_MISSED_FRAMES - c->fly_left[ch] + 1;
        for (i = 0; i < PACKET && !any; ++i) any = frame[i] != 0.0f;
        if (any && ghost(c, ch, frame)) ++c->ghost_dropped[ch];
        else if (any) {
            float refined[PACKET];
            const float *frames[2] = {frame, refined};
            const int dual = with_refined(c, ch, expected + o, frame, c->fly_inverted[ch], refined);
            const long long ns = frame_ns(c, ch, c->monotonic_ns(c->context));
            send_kept(c, ch, ns, FLAG_FLYWHEEL | FLAG_SOFT_SYMBOLS | (dual ? FLAG_DUAL : 0) |
                       (c->fly_inverted[ch] ? FLAG_INVERTED : 0), frames, 1 + dual, slot, expected);
        }
        next = expected + o + PACKET;
        c->fly_next[ch] = next;
        --c->fly_left[ch];
        {   /* history = history[next - SLACK - start:] */
            const long long drop = next - FLYWHEEL_SLACK - start;
            memmove(c->fly_hist[ch], c->fly_hist[ch] + drop, (size_t)(c->fly_len[ch] - drop) * sizeof(float));
            c->fly_len[ch] -= (int)drop;
            c->fly_hist_start[ch] = next - FLYWHEEL_SLACK;
        }
        if (c->fly_left[ch] <= 0) {
            c->fly_armed[ch] = 0;
            c->fly_len[ch] = 0;
            return;
        }
    }
}

/* ---- the backfill ------------------------------------------------------------------------------------------- */

/* traffic_identity(frame * polarity): 1 with the UserCode and MakerCode of a readable traffic frame, else 0 */
static int traffic_identity(const float *frame, int polarity, int identity[2]) {
    float symbols[PACKET];
    uint8_t bits[PC_FRAME_BITS];
    double soft[PC_FRAME_BITS];
    PcRich rich;
    PcSacch sacch;
    int i;
    for (i = 0; i < PACKET; ++i) symbols[i] = polarity < 0 ? -frame[i] : frame[i];
    pc_frame_float(symbols, bits, soft);
    pc_rich(bits + PC_RICH, &rich);
    if (!(rich.parity_ok && rich.f == 1)) return 0;
    if (pc_sacch(bits + PC_SACCH, soft + PC_SACCH, &sacch) < 0 || !sacch.crc_ok) return 0;
    identity[0] = sacch.user_code, identity[1] = sacch.maker_code;
    return 1;
}

static int delivered(rc_t *c, int ch, const float *frame, const int identity[2], int polarity) {   /* delivered */
    int8_t hard[PACKET];
    int k, i;
    for (i = 0; i < PACKET; ++i) hard[i] = quantize(frame[i]);
    for (k = 0; k < c->sent_count[ch]; ++k) {
        const int8_t *sent = c->sent + ((size_t)ch * SENT_FRAMES_KEPT + (c->sent_head[ch] + k) % SENT_FRAMES_KEPT) * PACKET;
        float decoded[PACKET];
        int same = 0, other[2];
        for (i = 0; i < PACKET; ++i) {
            decoded[i] = (float)sent[i] / 16.0f;      /* decode_soft_symbols */
            same += quantize(decoded[i]) == hard[i];
        }
        if ((double)same / PACKET >= BACKFILL_MATCH && traffic_identity(decoded, polarity, other) &&
            other[0] == identity[0] && other[1] == identity[1])
            return 1;
    }
    return 0;
}

static int ghost_quiet(rc_t *c, int ch, const float *frame) {   /* _ghost without remembering the frame */
    const int count = c->recent_count;
    const int result = ghost(c, ch, frame);
    c->recent_count = count;
    return result;
}

static int new_transmission(const rc_t *c, int ch, long long start) {   /* _new_transmission */
    long long gap;
    double slots;
    if (!c->has_prev[ch]) return 1;
    gap = start - c->prev_start[ch];
    if (!(0 < gap && gap <= (long long)(MAX_TRACKED_MISSED_FRAMES + 1) * PACKET)) return 1;
    slots = nearbyint((double)gap / PACKET);    /* round(gap / packet_len) */
    return fabs((double)gap - slots * PACKET) > SAME_CALL_SLACK_SYMBOLS;
}

static int backfill_allowed(rc_t *c) {   /* _backfill_allowed */
    const double now = now_s(c);
    int i, kept = 0;
    for (i = 0; i < c->backfill_time_count; ++i)
        if (now - c->backfill_times[i] < 1.0) c->backfill_times[kept++] = c->backfill_times[i];
    c->backfill_time_count = kept;
    if (kept >= BACKFILL_MAX_PER_SECOND) return 0;
    c->backfill_times[c->backfill_time_count++] = now;
    return 1;
}

/* _backfill_frames + _send_backfill */
static void send_backfill(rc_t *c, int ch, long long start) {
    const int inverted = c->inverted[ch], polarity = inverted ? -1 : 1;
    float frames[BACKFILL_MAX_SLOTS][PACKET];
    long long slots_found[BACKFILL_MAX_SLOTS], earliest = 0;
    int identity[2], found = 0, failures = 0, has_earliest = c->has_prev[ch], k;
    if (!c->backfill || !c->bank || !new_transmission(c, ch, start)) return;
    if (!traffic_identity(c->bufs + (size_t)ch * PACKET, polarity, identity) || !backfill_allowed(c)) return;
    if (has_earliest) earliest = c->prev_start[ch] + PACKET - SAME_CALL_SLACK_SYMBOLS;
    for (k = 1; k <= BACKFILL_MAX_SLOTS; ++k) {
        const long long slot = start - (long long)k * PACKET;
        float *frame = frames[found];
        int other[2], status;
        if (has_earliest && slot < earliest) break;
        status = refine_source(c, ch, c->seen[ch] - 1 - slot, inverted, frame);
        if (status < 0) break;
        if (status == 0 || !traffic_identity(frame, polarity, other)) {
            if (++failures >= BACKFILL_STOP_FAILURES) break;
            continue;
        }
        if (other[0] != identity[0] || other[1] != identity[1]) break;
        failures = 0;
        if (delivered(c, ch, frame, identity, polarity)) continue;
        if (ghost_quiet(c, ch, frame)) continue;
        slots_found[found++] = slot;
    }
    if (!found) return;
    {
        const long long now = c->monotonic_ns(c->context);
        const int flags = FLAG_SYNC_DETECTED | FLAG_SOFT_SYMBOLS | FLAG_BACKFILL | (inverted ? FLAG_INVERTED : 0);
        long long before = 0;
        int has_before = 0;
        for (k = found - 1; k >= 0; --k) {   /* oldest first */
            const float *one[1] = {frames[k]};
            const long long slot = slots_found[k];
            const int missed = has_before ? (int)nearbyint((double)(slot - before) / PACKET) - 1 : 0;
            const long long ns = frame_ns(c, ch, now - (long long)((double)(start - slot) / BAUD_RATE * 1e9));
            if (send_kept(c, ch, ns, flags, one, 1, missed, slot)) ++c->backfill_sent[ch];
            before = slot, has_before = 1;
        }
        /* the detected frame follows the last one read back */
        c->missed[ch] = (int)nearbyint((double)(start - before) / PACKET) - 1;
    }
}

/* ---- the call-head search ---------------------------------------------------------------------------------- */

static int call_start(const rc_t *c, int ch, long long start) {   /* _call_start */
    if (!c->has_prev[ch]) return 1;
    return llabs(start - c->prev_start[ch] - PACKET) > SAME_CALL_SLACK_SYMBOLS;
}

static int search_allowed(rc_t *c) {   /* _search_allowed */
    if(c->standard)return search_allowed(c->standard);
    const double now = now_s(c);
    int i, kept = 0;
    for (i = 0; i < c->search_time_count; ++i)
        if (now - c->search_times[i] < 1.0) c->search_times[kept++] = c->search_times[i];
    c->search_time_count = kept;
    if (kept >= LOOKBACK_MAX_PER_SECOND) return 0;
    c->search_times[c->search_time_count++] = now;
    return 1;
}

/* a lookback packet: FramePacket with the given time (not through _frame_ns) straight to the transport */
static int send_lookback(rc_t *c, int ch, long long ns, int flags, const float *burst, int polarity) {
    float symbols[PACKET];
    const float *frames[1] = {symbols};
    int i;
    for (i = 0; i < PACKET; ++i) symbols[i] = polarity < 0 ? -burst[i] : burst[i];
    return send_frame(c, ch, ns, flags, frames, 1, 0);
}

static void detected_sync_burst(rc_t *c, int ch, const float *frame) {   /* _detected_sync_burst */
    PcPich pich;
    const double now = now_s(c);
    uint8_t bits[PC_FRAME_BITS];
    double soft[PC_FRAME_BITS];
    PcRich rich;
    char csm[16];
    if (lb_decode_sync_burst(frame, &pich)) {
        lb_learn(c->combiner, ch, pich.csm, now);
        c->lb_done[ch] = 1;
        return;
    }
    pc_frame_float(frame, bits, soft);
    pc_rich(bits + PC_RICH, &rich);
    if (rich.m != 4) return;
    if (!lb_combine(c->combiner, ch, soft + PC_TCH1, 0.0, now, csm)) return;
    c->lb_done[ch] = 1;
    {
        float burst[PACKET];
        const int polarity = c->inverted[ch] ? -1 : 1;
        lb_synth(frame, csm, burst);
        if (send_lookback(c, ch, c->monotonic_ns(c->context) - 1000000,
                          FLAG_SYNC_DETECTED | FLAG_SOFT_SYMBOLS | FLAG_LOOKBACK | FLAG_COMBINED |
                              (c->inverted[ch] ? FLAG_INVERTED : 0),
                          burst, polarity))
            ++c->lb_combined[ch];
    }
}

static void maybe_lookback(rc_t *c, int ch, long long start) {   /* _maybe_lookback */
    if(c->standard && now_s(c)-c->standard->last_detect_at[ch]<1.0)return;
    const int new_ = new_transmission(c, ch, start);
    const int polarity = c->inverted[ch] ? -1 : 1;
    float frame[PACKET];
    uint8_t bits[PC_FRAME_BITS];
    double soft[PC_FRAME_BITS];
    PcRich rich;
    LbDiagnostics diag;
    LbFound found;
    int i, n, flags, result;
    long long age_ns, received_ns;
    const char *csm;
    char combined_csm[16];
    if (new_) {
        c->lb_done[ch] = 0;
        c->lb_has_pending[ch] = 0;
    }
    if (c->lb_done[ch]) return;
    if (c->lb_has_pending[ch] && start - c->lb_pending[ch] > LOOKBACK_PENDING_SYMBOLS) c->lb_has_pending[ch] = 0;
    if (!c->lb_has_pending[ch] && !call_start(c, ch, start)) return;
    for (i = 0; i < PACKET; ++i) frame[i] = polarity < 0 ? -c->bufs[(size_t)ch * PACKET + i] : c->bufs[(size_t)ch * PACKET + i];
    pc_frame_float(frame, bits, soft);
    pc_rich(bits + PC_RICH, &rich);
    if (rich.f == 0 && rich.parity_ok) {
        if (ghost_quiet(c, ch, c->bufs + (size_t)ch * PACKET)) {   /* frame * polarity: the frame as received */
            c->lb_has_pending[ch] = 0;
            return;
        }
        detected_sync_burst(c, ch, frame);
        if (c->lb_done[ch]) {
            c->lb_has_pending[ch] = 0;
            return;
        }
    }
    if (rich.f == 1 && rich.m == 0 && rich.parity_ok) return;   /* a data frame */
    if (!c->lb_has_pending[ch] && c->lb_has_next[ch] && start < c->lb_next_at[ch]) return;
    if (!search_allowed(c)) {
        if (!c->lb_has_pending[ch]) {
            c->lb_has_pending[ch] = 1;
            c->lb_pending[ch] = start;
        }
        return;
    }
    c->lb_has_pending[ch] = 0;
    c->lb_has_next[ch] = 1;
    c->lb_next_at[ch] = start + LOOKBACK_MIN_INTERVAL_SYMBOLS;
    ++c->lb_tried[ch];
    n = cb_lookback(c->bank, ch, c->ring, c->lookback_samples);   /* dsp.lookback(index) */
    for (i = 0; i < n; ++i) {   /* np.asarray(samples) * polarity (float32), then float64 * symbol_gain */
        const float v = polarity < 0 ? -c->ring[i] : c->ring[i];
        c->ring_x[i] = (double)v * c->symbol_gain;
    }
    memset(&diag, 0, sizeof diag);
    result = lb_find(&c->work, c->ring_x, n, c->sps, &diag, &found);
    if (result < 0) return;
    flags = FLAG_SYNC_DETECTED | FLAG_SOFT_SYMBOLS | FLAG_LOOKBACK | (c->inverted[ch] ? FLAG_INVERTED : 0);
    if (!result) {
        float received[PACKET];
        int combined = 0;
        if (diag.has_fit) {
            for (i = 0; i < PACKET; ++i) received[i] = polarity < 0 ? -diag.frame[i] : diag.frame[i];
            if (!ghost_quiet(c, ch, received))
                combined = lb_combine(c->combiner, ch, diag.tch1_soft, diag.fit, now_s(c), combined_csm);
        }
        if (!combined) return;
        lb_synth(diag.frame, combined_csm, found.frame);
        csm = combined_csm;
        age_ns = (long long)(diag.before_end_s * 1e9);
        flags |= FLAG_COMBINED;
    } else {
        float received[PACKET];
        for (i = 0; i < PACKET; ++i) received[i] = polarity < 0 ? -found.frame[i] : found.frame[i];
        if (ghost(c, ch, received)) {
            ++c->ghost_dropped[ch];
            return;
        }
        lb_learn(c->combiner, ch, found.csm, now_s(c));
        csm = found.csm;
        age_ns = (long long)((double)(n - found.start) / (c->sps * BAUD_RATE) * 1e9);
    }
    c->lb_done[ch] = 1;
    received_ns = c->monotonic_ns(c->context) - age_ns;
    if (c->lb_has_last[ch] && !strcmp(c->lb_last_csm[ch], csm) && llabs(received_ns - c->lb_last_ns[ch]) < 1500000000LL)
        return;   /* the burst an overlapping earlier search already sent */
    c->lb_has_last[ch] = 1;
    c->lb_last_ns[ch] = received_ns;
    memcpy(c->lb_last_csm[ch], csm, 16);
    if (send_lookback(c, ch, received_ns, flags, found.frame, polarity)) {
        ++c->lb_found[ch];
        if (flags & FLAG_COMBINED) ++c->lb_combined[ch];
    }
}

/* ---- frames ------------------------------------------------------------------------------------------------ */

static void finish_collection(rc_t *c, int ch) {   /* _finish_collection */
    const long long start = c->last_start[ch];
    float *buf = c->bufs + (size_t)ch * PACKET;
    if (c->flywheel_probe && c->has_last[ch]) {
        if (c->fly_armed[ch]) {
            fly_extend(c, ch, c->chunk[ch], c->chunk_count[ch], c->chunk_base[ch]);
            fly_slots(c, ch, 1, start);
        }
        c->fly_next[ch] = start + PACKET;
        c->fly_armed[ch] = 1;
        c->fly_left[ch] = MAX_TRACKED_MISSED_FRAMES;
        c->fly_inverted[ch] = c->inverted[ch];
        if (!fly_reserve(c, ch, FLYWHEEL_SLACK)) {
            memcpy(c->fly_hist[ch], buf + PACKET - FLYWHEEL_SLACK, FLYWHEEL_SLACK * sizeof(float));
            c->fly_len[ch] = FLYWHEEL_SLACK;
        }
        c->fly_hist_start[ch] = start + PACKET - FLYWHEEL_SLACK;
    }
    if (ghost(c, ch, buf)) ++c->ghost_dropped[ch];
    else {
        float refined[PACKET];
        if (c->lookback && c->bank && c->has_last[ch]) maybe_lookback(c, ch, start);
        if (c->has_last[ch]) send_backfill(c, ch, start);
        const float *frames[2] = {buf, refined};
        const int dual = c->has_last[ch] && with_refined(c, ch, start, buf, c->inverted[ch], refined);
        const long long ns = frame_ns(c, ch, c->monotonic_ns(c->context));
        if (send_kept(c, ch, ns, FLAG_SYNC_DETECTED | FLAG_SOFT_SYMBOLS | (dual ? FLAG_DUAL : 0) |
                       (c->inverted[ch] ? FLAG_INVERTED : 0), frames, 1 + dual, c->missed[ch], start))
            ++c->send_ok[ch];
        else
            ++c->send_fail[ch];
    }
    c->collecting[ch] = 0;
    c->collected[ch] = 0;
}

static void count_missed(rc_t *c, int ch, long long sync_start) {   /* _count_missed */
    int missed = 0;
    c->prev_start[ch] = c->last_start[ch];
    c->has_prev[ch] = c->has_last[ch];
    if (c->has_last[ch]) {
        missed = (int)nearbyint((double)(sync_start - c->last_start[ch]) / PACKET) - 1;
        if (!(0 < missed && missed <= MAX_TRACKED_MISSED_FRAMES)) missed = 0;
    }
    c->last_start[ch] = sync_start;
    c->has_last[ch] = 1;
    c->missed[ch] = missed;
}

static void start_collection(rc_t *c, int ch, const float *window) {   /* _start_collection */
    double dot = 0.0;
    int i;
    for (i = 0; i < WORD; ++i) dot += (double)window[i] * c->word[i];
    if ((dot < 0) != c->inverted[ch]) {   /* the other polarity: another transmission's bursts */
        lb_forget_failed(c->combiner, ch);
        c->lb_done[ch] = 0;
        c->lb_has_pending[ch] = 0;
    }
    c->inverted[ch] = dot < 0;
    memcpy(c->bufs + (size_t)ch * PACKET, window, WORD * sizeof(float));
    c->collected[ch] = WORD;
    c->collecting[ch] = 1;
}

static float threshold_of(const rc_t *c, int ch) {
    return c->thresholds ? c->thresholds[ch] : (float)c->match_threshold;
}

static void update_metric(rc_t *c, int ch, float metric) {   /* _update_metric_stats (sse) */
    c->last_metric[ch] = metric;
    if (!c->has_best[ch] || metric < c->best_metric[ch]) {
        c->best_metric[ch] = metric;
        c->has_best[ch] = 1;
    }
}

static void scan_channel(rc_t *c, int ch, const float *symbols, int count) {   /* _scan_channel */
    const long long base = c->seen[ch];
    float *data = c->scaled, *reg = c->shift + (size_t)ch * WORD;
    int position = 0, i;
    c->seen[ch] += count;
    if (!c->collecting[ch]) {   /* a closed squelch's exact zeros cannot match */
        int nonzero = 0;
        for (i = 0; i < count && !nonzero; ++i) nonzero = symbols[i] != 0.0f;
        for (i = 0; i < WORD && !nonzero; ++i) nonzero = reg[i] != 0.0f;
        if (!nonzero && !(c->energy <= c->match_threshold)) {   /* _sync_detected(metric) uses match_threshold */
            update_metric(c, ch, (float)c->energy);
            return;
        }
    }
    for (i = 0; i < count; ++i) data[i] = c->input_gain != 1.0f ? symbols[i] * c->input_gain : symbols[i];
    while (position < count) {
        int result[2];
        float values[2];
        long long sync_start;
        if (c->collecting[ch]) {
            const int collected = c->collected[ch];
            const int n = PACKET - collected < count - position ? PACKET - collected : count - position;
            memcpy(c->bufs + (size_t)ch * PACKET + collected, data + position, (size_t)n * sizeof(float));
            c->collected[ch] += n;
            position += n;
            if (c->collected[ch] == PACKET) finish_collection(c, ch);
            continue;
        }
        ss_scan_channel(reg, WORD, c->word, data + position, count - position, threshold_of(c, ch), result, values);
        c->last_metric[ch] = values[1];
        update_metric(c, ch, values[0]);
        c->last_metric[ch] = values[1];
        sync_start = base + position + result[0] - (WORD - 1);
        position += result[0] + 1;
        if (!result[1]) break;
        count_missed(c, ch, sync_start);
        ++c->detect_count[ch];
        c->detect_metric[ch] = values[1];
        c->has_detect_metric[ch] = 1;
        c->last_detect_at[ch] = now_s(c);
        start_collection(c, ch, reg);
    }
}

static int compare_int(const void *x, const void *y) { return *(const int *)x - *(const int *)y; }

static void reset_channels(rc_t *c) {   /* _reset_channels */
    int ch;
    memset(c->shift, 0, (size_t)c->channels * WORD * sizeof(float));
    for (ch = 0; ch < c->channels; ++ch) {
        c->collecting[ch] = c->inverted[ch] = 0;
        c->collected[ch] = 0;
        c->has_last[ch] = c->has_prev[ch] = 0;
        c->missed[ch] = 0;
        c->fly_armed[ch] = 0;
        c->fly_left[ch] = 0;
        c->fly_inverted[ch] = 0;
        c->fly_len[ch] = 0;
        c->last_detect_at[ch] = 0.0;
        c->has_best[ch] = 0;
    }
    c->recent_count = 0;
    c->history_count = 0;
    c->thresholds = NULL;
    memset(c->sent_count, 0, (size_t)c->channels * sizeof(int));
    memset(c->lb_has_next, 0, (size_t)c->channels);
    memset(c->lb_done, 0, (size_t)c->channels);
    memset(c->lb_has_pending, 0, (size_t)c->channels);
}

/* ---- API --------------------------------------------------------------------------------------------------- */

RC_EXPORT rc_t *rc_create(int channels, const float *word, int word_length, double error_threshold_ratio,
                          float input_gain, int flywheel_probe) {
    rc_t *c;
    int i;
    if (channels < 1 || word_length != WORD || !(c = (rc_t *)calloc(1, sizeof(rc_t)))) return NULL;
    c->channels = channels;
    for (i = 0; i < WORD; ++i) {
        c->word[i] = word[i];
        c->energy += (double)word[i] * word[i];   /* float(np.dot(sync_word, sync_word)): exact (integers) */
    }
    c->ratio = error_threshold_ratio;
    c->match_threshold = c->energy * error_threshold_ratio;
    c->input_gain = input_gain;
    c->flywheel_probe = flywheel_probe;
#define ALLOC(field, type, n) if (!(c->field = (type *)calloc((size_t)(n), sizeof(type)))) goto fail
    ALLOC(shift, float, channels * WORD);
    ALLOC(collecting, uint8_t, channels);
    ALLOC(inverted, uint8_t, channels);
    ALLOC(bufs, float, channels * PACKET);
    ALLOC(collected, int, channels);
    ALLOC(seen, long long, channels);
    ALLOC(last_start, long long, channels);
    ALLOC(prev_start, long long, channels);
    ALLOC(has_last, uint8_t, channels);
    ALLOC(has_prev, uint8_t, channels);
    ALLOC(missed, int, channels);
    ALLOC(last_sent_ns, long long, channels);
    ALLOC(detect_count, long long, channels);
    ALLOC(send_ok, long long, channels);
    ALLOC(send_fail, long long, channels);
    ALLOC(ghost_dropped, long long, channels);
    ALLOC(last_metric, float, channels);
    ALLOC(best_metric, float, channels);
    ALLOC(detect_metric, float, channels);
    ALLOC(has_best, uint8_t, channels);
    ALLOC(has_detect_metric, uint8_t, channels);
    ALLOC(last_detect_at, double, channels);
    ALLOC(fly_next, long long, channels);
    ALLOC(fly_hist_start, long long, channels);
    ALLOC(fly_armed, uint8_t, channels);
    ALLOC(fly_inverted, uint8_t, channels);
    ALLOC(fly_left, int, channels);
    ALLOC(fly_hist, float *, channels);
    ALLOC(fly_len, int, channels);
    ALLOC(fly_cap, int, channels);
    ALLOC(chunk, const float *, channels);
    ALLOC(chunk_base, long long, channels);
    ALLOC(chunk_count, int, channels);
    ALLOC(spur, uint8_t, (size_t)channels * channels);
    ALLOC(power_db_store, double, channels);
    ALLOC(peaks, int, channels);
    ALLOC(threshold_store, float, channels);
    ALLOC(rows_channels, int, channels);
    ALLOC(rows_counts, int, channels);
    ALLOC(individual, int, channels);
    ALLOC(rows_data, const float *, channels);
    ALLOC(rows_thresholds, float, channels);
    ALLOC(rows_best, float, channels);
    ALLOC(rows_last, float, channels);
    ALLOC(rows_matched, uint8_t, channels);
    ALLOC(refine_sent, long long, channels);
    ALLOC(sent, int8_t, (size_t)channels * SENT_FRAMES_KEPT * PACKET);
    ALLOC(sent_head, int, channels);
    ALLOC(sent_count, int, channels);
    ALLOC(backfill_sent, long long, channels);
    ALLOC(lb_next_at, long long, channels);
    ALLOC(lb_pending, long long, channels);
    ALLOC(lb_last_ns, long long, channels);
    ALLOC(lb_has_next, uint8_t, channels);
    ALLOC(lb_has_pending, uint8_t, channels);
    ALLOC(lb_has_last, uint8_t, channels);
    ALLOC(lb_done, uint8_t, channels);
    ALLOC(lb_tried, long long, channels);
    ALLOC(lb_found, long long, channels);
    ALLOC(lb_combined, long long, channels);
    if (!(c->lb_last_csm = (char (*)[16])calloc((size_t)channels, 16))) goto fail;
    if (!(c->combiner = lb_combiner_new(channels))) goto fail;
#undef ALLOC
    return c;
fail:
    return NULL;   /* (a failed allocation at start: the process does not run anyway) */
}

RC_EXPORT void rc_set_callbacks(rc_t *c, RcSend send, RcPublish publish, RcMonotonic monotonic,
                                RcMonotonicNs monotonic_ns, void *context) {
    c->send = send, c->publish = publish, c->monotonic = monotonic, c->monotonic_ns = monotonic_ns;
    c->context = context;
    c->next_debug_at = now_s(c) + RF_DEBUG_REPORT_INTERVAL_SEC;
}

/* the ghost plan ({"spur_step_hz", "spacing_hz", "center_index", "lo_channels", "num_channels"}); has 0 = None */
RC_EXPORT void rc_set_ghost_plan(rc_t *c, int has, double spur_step_hz, double spacing_hz, double center_index,
                                 double lo_channels, int num_channels) {
    c->has_plan = has;
    c->plan_step_hz = spur_step_hz, c->plan_spacing_hz = spacing_hz;
    c->plan_center = center_index, c->plan_lo = lo_channels, c->plan_num_channels = num_channels;
    c->spur_ready = 0;
}

/* the frame re-extraction over the C channel bank's matched-filter ring (lookback_samples per channel, set by
 * cb_set_lookback); bank NULL turns it off. frame_refine 0 = STD_T98_FRAME_REFINE=0. */
RC_EXPORT int rc_set_bank(rc_t *c, const cb_bank *bank, double sps, int lookback_samples, double symbol_gain,
                          int frame_refine) {
    float *tail = NULL;
    if (bank && lookback_samples > 0 && !(tail = (float *)malloc((size_t)lookback_samples * sizeof(float)))) return -1;
    free(c->tail);
    c->tail = tail;
    c->bank = tail ? bank : NULL;
    c->sps = sps, c->lookback_samples = lookback_samples, c->symbol_gain = symbol_gain;
    c->frame_refine = frame_refine;
    return 0;
}

/* backfill 0 = STD_T98_BACKFILL=0 (it also needs the channel bank: rc_set_bank) */
RC_EXPORT void rc_set_backfill(rc_t *c, int backfill) { c->backfill = backfill; }

/* the call-head search over the channel bank's ring (lookback 0: off, as a correlator without lookback_source) */
RC_EXPORT int rc_set_lookback(rc_t *c, int lookback) {
    c->lookback = 0;
    free(c->ring), free(c->ring_x);
    c->ring = NULL, c->ring_x = NULL;
    if (!lookback || !c->bank) return 0;
    c->ring = (float *)malloc((size_t)c->lookback_samples * sizeof(float));
    c->ring_x = (double *)malloc((size_t)c->lookback_samples * sizeof(double));
    if (!c->ring || !c->ring_x) return -1;
    c->lookback = 1;
    return 0;
}

RC_EXPORT void rc_request_reset(rc_t *c) { c->reset_requested = 1; }

RC_EXPORT void rc_set_threshold_ratio(rc_t *c, double ratio) {
    c->ratio = ratio;
    c->match_threshold = c->energy * ratio;
}

/* what the receiver's monitors read of the correlator: last_detect_at and sync_detect_count per channel */
RC_EXPORT void rc_stats(const rc_t *c, double *last_detect_at, long long *sync_detect_count) {
    memcpy(last_detect_at, c->last_detect_at, (size_t)c->channels * sizeof(double));
    memcpy(sync_detect_count, c->detect_count, (size_t)c->channels * sizeof(long long));
}

RC_EXPORT void rc_symbols_seen(const rc_t *c, long long *out) {
    memcpy(out, c->seen, (size_t)c->channels * sizeof(long long));
}

/* process_symbols: rows[ch] holds counts[ch] symbols; power: the batch's per-channel input power or NULL */
RC_EXPORT int rc_process(rc_t *c, const float *const *rows, const int *counts, const double *power) {
    int ch, scanning = 0, individual = 0, k;
    if (c->reset_requested) {
        c->reset_requested = 0;
        reset_channels(c);
        c->discard_until = now_s(c) + BAND_SWITCH_SETTLE_SECONDS;
    }
    if (c->discard_until != 0.0 && now_s(c) >= c->discard_until) c->discard_until = 0.0;
    if (c->discard_until != 0.0) return 0;

    update_powers(c, power);
    for (ch = 0; ch < c->channels; ++ch) {   /* this batch's chunks, for the flywheel */
        c->chunk[ch] = rows[ch];
        c->chunk_count[ch] = counts[ch];
        c->chunk_base[ch] = c->seen[ch];
        if (c->flywheel_probe && c->fly_armed[ch] && counts[ch])
            fly_extend(c, ch, rows[ch], counts[ch], c->chunk_base[ch]);
    }
    /* _scan_all_native */
    for (ch = 0; ch < c->channels; ++ch) {
        if (c->collecting[ch]) c->individual[individual++] = ch;
        else if (counts[ch]) {
            c->rows_channels[scanning] = ch;
            c->rows_counts[scanning] = counts[ch];
            c->rows_data[scanning] = rows[ch];
            c->rows_thresholds[scanning] = threshold_of(c, ch);
            ++scanning;
        }
    }
    if (scanning) {
        if (ss_scan_rows(scanning, WORD, c->word, c->input_gain, c->input_gain != 1.0f, c->shift, c->rows_channels,
                         c->rows_data, c->rows_counts, c->rows_thresholds, c->rows_matched, c->rows_best,
                         c->rows_last))
            return -1;
        for (k = 0; k < scanning; ++k) {
            const int index = c->rows_channels[k];
            if (c->rows_matched[k]) {
                c->individual[individual++] = index;
                continue;
            }
            if (!c->has_best[index] || c->rows_best[k] < c->best_metric[index]) {
                c->best_metric[index] = c->rows_best[k];
                c->has_best[index] = 1;
            }
            c->last_metric[index] = c->rows_last[k];
            c->seen[index] += c->rows_counts[k];
        }
        qsort(c->individual, (size_t)individual, sizeof(int), compare_int);
    }
    {   /* the per-channel scans (the scratch list is reused by transmitters(): copy it) */
        int *order = (int *)malloc((size_t)(individual ? individual : 1) * sizeof(int));
        if (!order) return -1;
        memcpy(order, c->individual, (size_t)individual * sizeof(int));
        {   /* scratch for one channel's scaled symbols */
            int longest = 0;
            for (ch = 0; ch < c->channels; ++ch) longest = counts[ch] > longest ? counts[ch] : longest;
            if (longest > c->scaled_cap) {
                float *grown = (float *)realloc(c->scaled, (size_t)longest * sizeof(float));
                if (!grown) {
                    free(order);
                    return -1;
                }
                c->scaled = grown, c->scaled_cap = longest;
            }
        }
        for (k = 0; k < individual; ++k)
            if (counts[order[k]]) scan_channel(c, order[k], rows[order[k]], counts[order[k]]);
        free(order);
    }
    if (c->flywheel_probe)
        for (ch = 0; ch < c->channels; ++ch)
            if (c->fly_armed[ch] && counts[ch]) {
                fly_extend(c, ch, rows[ch], counts[ch], c->chunk_base[ch]);
                fly_slots(c, ch, 0, 0);
            }
    publish_debug(c);
    return 0;
}

RC_EXPORT void rc_destroy(rc_t *c) {
    int i;
    if (!c) return;
    for (i = 0; i < c->channels; ++i) free(c->fly_hist[i]);
    for (i = 0; i < c->history_cap; ++i) free(c->history[i].db);
    free(c->history), free(c->recent), free(c->scaled);
    free(c->shift), free(c->collecting), free(c->inverted), free(c->bufs), free(c->collected), free(c->seen);
    free(c->last_start), free(c->prev_start), free(c->has_last), free(c->has_prev), free(c->missed);
    free(c->last_sent_ns), free(c->detect_count), free(c->send_ok), free(c->send_fail), free(c->ghost_dropped);
    free(c->last_metric), free(c->best_metric), free(c->detect_metric), free(c->has_best);
    free(c->has_detect_metric), free(c->last_detect_at), free(c->fly_next), free(c->fly_hist_start);
    free(c->fly_armed), free(c->fly_inverted), free(c->fly_left), free(c->fly_hist), free(c->fly_len);
    free(c->fly_cap), free((void *)c->chunk), free(c->chunk_base), free(c->chunk_count), free(c->spur);
    free(c->power_db_store), free(c->peaks), free(c->threshold_store), free(c->rows_channels);
    free(c->rows_counts), free(c->individual), free((void *)c->rows_data), free(c->rows_thresholds);
    free(c->rows_best), free(c->rows_last), free(c->rows_matched), free(c->refine_sent), free(c->tail);
    free(c->sent), free(c->sent_head), free(c->sent_count), free(c->backfill_sent);
    free(c->lb_next_at), free(c->lb_pending), free(c->lb_last_ns), free(c->lb_has_next), free(c->lb_has_pending);
    free(c->lb_has_last), free(c->lb_done), free(c->lb_tried), free(c->lb_found), free(c->lb_combined);
    free(c->lb_last_csm), free(c->ring), free(c->ring_x);
    lb_combiner_free(c->combiner);
    lb_work_free(&c->work);
    free(c);
}

RC_EXPORT void rc_set_standard(rc_t *weak, rc_t *standard) { if(weak)weak->standard=standard; }
RC_EXPORT void rc_symbol_counts(const rc_t *c,long long *seen) { if(c&&seen)memcpy(seen,c->seen,(size_t)c->channels*sizeof(long long)); }
RC_EXPORT int rc_sending_start(const rc_t *c,double *start) { if(!c||!c->has_sending_start)return 0;if(start)*start=c->sending_start;return 1; }
