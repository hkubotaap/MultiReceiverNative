/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The RF program's アイパターン: core/rf/eye_pattern.py EyeMonitor with eye_native/eye.c's eye_render (the
 * calculator the Python monitor uses too), after every batch between two channel-bank calls. The image goes as
 * zlib data in stored (uncompressed) blocks: what eye_pattern.decode_payload and the native window read,
 * without a compressor here. */
#define _CRT_SECURE_NO_WARNINGS   /* sprintf into the sized payload buffer */
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include "rf_eye.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "py_float.h"

typedef struct {
    double opening, spread, offset_hz;
    int symbols;
} EyeResult;

int eye_render(const double *x, int n, double sps, uint8_t *image, int size, EyeResult *result);
int cb_lookback(const void *bank, int index, float *out, int cap);
int cb_set_lookback(void *bank, int samples);

#define COLUMNS 96
#define ROWS 64
#define TAIL_SYMBOLS 480
#define INTERVAL_SEC 0.10
#define ACTIVE_SEC 0.6
#define PER_CALL 4

void eye_set_channels(EyeMonitor *e, const int *channels, int count, int include_idle) {   /* set_channels */
    int i;
    EnterCriticalSection(&e->lock);
    memset(e->chosen, 0, (size_t)e->count);
    for (i = 0; i < count; ++i)
        if (channels[i] >= 0 && channels[i] < e->count) e->chosen[channels[i]] = 1;
    e->include_idle = include_idle;
    LeaveCriticalSection(&e->lock);
}

static size_t zlib_stored(const uint8_t *data, size_t n, uint8_t *out) {   /* zlib header, stored blocks, adler32 */
    size_t at = 0, done = 0;
    uint32_t a = 1, b = 0;
    size_t i;
    out[at++] = 0x78, out[at++] = 0x01;
    do {
        const size_t block = n - done > 65535 ? 65535 : n - done;
        out[at++] = (uint8_t)(done + block == n);
        out[at++] = (uint8_t)block, out[at++] = (uint8_t)(block >> 8);
        out[at++] = (uint8_t)~block, out[at++] = (uint8_t)(~block >> 8);
        memcpy(out + at, data + done, block);
        at += block, done += block;
    } while (done < n);
    for (i = 0; i < n; ++i) a = (a + data[i]) % 65521, b = (b + a) % 65521;
    out[at++] = (uint8_t)(b >> 8), out[at++] = (uint8_t)b, out[at++] = (uint8_t)(a >> 8), out[at++] = (uint8_t)a;
    return at;
}

static size_t base64(const uint8_t *data, size_t n, char *out) {
    static const char table[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t i, at = 0;
    for (i = 0; i + 2 < n; i += 3) {
        const uint32_t v = (uint32_t)data[i] << 16 | (uint32_t)data[i + 1] << 8 | data[i + 2];
        out[at++] = table[v >> 18], out[at++] = table[(v >> 12) & 63], out[at++] = table[(v >> 6) & 63], out[at++] = table[v & 63];
    }
    if (i < n) {
        const uint32_t v = (uint32_t)data[i] << 16 | (i + 1 < n ? (uint32_t)data[i + 1] << 8 : 0);
        out[at++] = table[v >> 18], out[at++] = table[(v >> 12) & 63];
        out[at++] = i + 1 < n ? table[(v >> 6) & 63] : '=';
        out[at++] = '=';
    }
    out[at] = 0;
    return at;
}

/* eye_payload as json.dumps writes it */
static size_t payload(const uint8_t *image, const EyeResult *r, int active, char *out) {
    uint8_t packed[COLUMNS * ROWS + 64];
    char number[64];
    size_t at, n = zlib_stored(image, COLUMNS * ROWS, packed);
    at = (size_t)sprintf(out, "{\"eye\":{\"w\":%d,\"h\":%d,\"range\":4.5,\"img\":\"", COLUMNS, ROWS);
    at += base64(packed, n, out + at);
    at += (size_t)sprintf(out + at, "\",\"open\":");
    pf_json(pf_round(100 * r->opening, 1), number, sizeof number), at += (size_t)sprintf(out + at, "%s", number);
    at += (size_t)sprintf(out + at, ",\"spread\":");
    pf_json(pf_round(100 * r->spread, 1), number, sizeof number), at += (size_t)sprintf(out + at, "%s", number);
    at += (size_t)sprintf(out + at, ",\"offset_hz\":");
    pf_json(pf_round(r->offset_hz, 1), number, sizeof number), at += (size_t)sprintf(out + at, "%s", number);
    at += (size_t)sprintf(out + at, ",\"symbols\":%d,\"active\":%s}}", r->symbols, active ? "true" : "false");
    return at;
}

int eye_init(EyeMonitor *e, void *bank, int channels, double sps, int lookback_samples) {
    memset(e, 0, sizeof *e);
    InitializeCriticalSection(&e->lock);
    e->bank = bank, e->count = channels, e->sps = sps, e->lookback_samples = lookback_samples;
    e->chosen = (unsigned char *)calloc((size_t)channels, 1);
    e->active = (unsigned char *)calloc((size_t)channels, 1);
    e->queued = (unsigned char *)calloc((size_t)channels, 1);
    e->queue = (int *)calloc((size_t)channels, sizeof(int));
    return e->chosen && e->active && e->queued && e->queue ? 0 : -1;
}

/* EyeMonitor.update (last_detect: the correlator's last_detect_at) */
int eye_update(EyeMonitor *e, const double *last_detect, double now) {
    int i, sent = 0, any = 0, include_idle;
    unsigned char chosen[EYE_MAX_CHANNELS];
    if (e->count > EYE_MAX_CHANNELS) return 0;
    EnterCriticalSection(&e->lock);
    memcpy(chosen, e->chosen, (size_t)e->count);
    include_idle = e->include_idle;
    LeaveCriticalSection(&e->lock);
    for (i = 0; i < e->count; ++i) any |= chosen[i];
    if (!any || !e->publish) {   /* the window is closed */
        e->head = e->tail_count = 0;
        memset(e->queued, 0, (size_t)e->count);
        return 0;
    }
    if (e->lookback_samples <= 0) {   /* no call-head search ring: make a short one, it fills from the next batch */
        e->lookback_samples = (int)(TAIL_SYMBOLS * 1.25 * e->sps);
        cb_set_lookback(e->bank, e->lookback_samples);
        return 0;
    }
    if (now >= e->next) {
        e->next = now + INTERVAL_SEC;
        for (i = 0; i < e->count; ++i) e->active[i] = chosen[i] && now - last_detect[i] <= ACTIVE_SEC;
        for (i = 0; i < e->count; ++i)   /* channels a busy round left over go first */
            if ((include_idle ? chosen[i] : e->active[i]) && !e->queued[i]) {
                e->queue[(e->head + e->tail_count) % e->count] = i;
                ++e->tail_count;
                e->queued[i] = 1;
            }
    }
    {
        const int tail = (int)(TAIL_SYMBOLS * e->sps);
        int rounds = e->tail_count < PER_CALL ? e->tail_count : PER_CALL;
        if (tail > e->buffer_size) {
            float *grown = (float *)realloc(e->buffer, (size_t)tail * sizeof(float));
            double *wide = (double *)realloc(e->wide, (size_t)tail * sizeof(double));
            if (!grown || !wide) return 0;
            e->buffer = grown, e->wide = wide, e->buffer_size = tail;
        }
        while (rounds-- > 0) {
            const int channel = e->queue[e->head];
            uint8_t image[COLUMNS * ROWS];
            EyeResult result;
            int got, k;
            e->head = (e->head + 1) % e->count;
            --e->tail_count;
            e->queued[channel] = 0;
            if (!chosen[channel]) continue;
            got = cb_lookback(e->bank, channel, e->buffer, tail < e->lookback_samples ? tail : e->lookback_samples);
            for (k = 0; k < got; ++k) e->wide[k] = e->buffer[k];
            if (eye_render(e->wide, got, e->sps, image, sizeof image, &result) == 1) {
                char text[16384];
                const size_t size = payload(image, &result, e->active[channel], text);
                e->publish(channel, text, size, e->publish_context);
                ++sent;
            }
        }
    }
    return sent;
}
