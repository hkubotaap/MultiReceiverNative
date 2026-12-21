/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "occupancy.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#define MAX_STEP_SEC 1.0
#define PENDING_LIMIT_SEC 60
#define PENDING_CAP 8192

typedef struct { int64_t *second; double *piece; int head, count; } Pending;

struct Occupancy {
    int n;
    int64_t *ids;
    double *sec_busy;      /* [n][60] */
    double sec_seen[OC_SECOND_SLOTS];
    int64_t sec_stamp[OC_SECOND_SLOTS];
    double *min_busy;      /* [n][1440] */
    int32_t *min_calls;    /* [n][1440] */
    double min_seen[OC_MINUTE_SLOTS];
    int64_t min_stamp[OC_MINUTE_SLOTS];
    double *min_noise;     /* [n][1440] */
    int has_last; double last;
    unsigned char *open_rows, *confirmed;   /* per row */
    Pending *pending;
    int has_started; double started;
};

static int64_t floor_div(int64_t a, int64_t b) { int64_t q = a / b; return (a % b != 0 && ((a < 0) != (b < 0))) ? q - 1 : q; }
static int64_t floor_mod(int64_t a, int64_t b) { int64_t m = a % b; return (m != 0 && ((m < 0) != (b < 0))) ? m + b : m; }

static void release(Occupancy *o) {
    int i;
    if (o->pending)
        for (i = 0; i < o->n; ++i) free(o->pending[i].second), free(o->pending[i].piece);
    free(o->ids); free(o->sec_busy); free(o->min_busy); free(o->min_calls); free(o->min_noise);
    free(o->open_rows); free(o->confirmed); free(o->pending);
    o->ids = NULL; o->sec_busy = o->min_busy = o->min_noise = NULL; o->min_calls = NULL;
    o->open_rows = o->confirmed = NULL; o->pending = NULL;
}

Occupancy *oc_new(void) { return (Occupancy *)calloc(1, sizeof(Occupancy)); }
void oc_free(Occupancy *o) { if (o) release(o), free(o); }

void oc_reset(Occupancy *o, const int64_t *ids, int count) {
    int i;
    release(o);
    o->n = count;
    o->ids = (int64_t *)malloc(sizeof(int64_t) * (size_t)(count ? count : 1));
    if (count) memcpy(o->ids, ids, sizeof(int64_t) * (size_t)count);
    o->sec_busy = (double *)calloc((size_t)(count ? count : 1) * OC_SECOND_SLOTS, sizeof(double));
    o->min_busy = (double *)calloc((size_t)(count ? count : 1) * OC_MINUTE_SLOTS, sizeof(double));
    o->min_calls = (int32_t *)calloc((size_t)(count ? count : 1) * OC_MINUTE_SLOTS, sizeof(int32_t));
    o->min_noise = (double *)calloc((size_t)(count ? count : 1) * OC_MINUTE_SLOTS, sizeof(double));
    o->open_rows = (unsigned char *)calloc((size_t)(count ? count : 1), 1);
    o->confirmed = (unsigned char *)calloc((size_t)(count ? count : 1), 1);
    o->pending = (Pending *)calloc((size_t)(count ? count : 1), sizeof(Pending));
    memset(o->sec_seen, 0, sizeof o->sec_seen);
    memset(o->min_seen, 0, sizeof o->min_seen);
    for (i = 0; i < OC_SECOND_SLOTS; ++i) o->sec_stamp[i] = -1;
    for (i = 0; i < OC_MINUTE_SLOTS; ++i) o->min_stamp[i] = -1;
    o->has_last = 0;
    o->has_started = 0;
}

static int row_of(const Occupancy *o, int64_t id) {
    int i;
    for (i = 0; i < o->n; ++i)
        if (o->ids[i] == id) return i;
    return -1;
}

/* _slot for the second arrays */
static int second_slot(Occupancy *o, int64_t index) {
    const int slot = (int)floor_mod(index, OC_SECOND_SLOTS);
    if (o->sec_stamp[slot] != index) {
        int r;
        o->sec_stamp[slot] = index;
        for (r = 0; r < o->n; ++r) o->sec_busy[r * OC_SECOND_SLOTS + slot] = 0;
        o->sec_seen[slot] = 0;
    }
    return slot;
}

/* _minute_slot */
static int minute_slot(Occupancy *o, int64_t second) {
    const int64_t index = floor_div(second, 60);
    const int slot = (int)floor_mod(index, OC_MINUTE_SLOTS);
    if (o->min_stamp[slot] != index) {
        int r;
        o->min_stamp[slot] = index;
        for (r = 0; r < o->n; ++r) {
            o->min_busy[(size_t)r * OC_MINUTE_SLOTS + slot] = 0;
            o->min_calls[(size_t)r * OC_MINUTE_SLOTS + slot] = 0;
            o->min_noise[(size_t)r * OC_MINUTE_SLOTS + slot] = 0;
        }
        o->min_seen[slot] = 0;
    }
    return slot;
}

static void credit(Occupancy *o, int row, int64_t second, double piece, int noise) {
    const int64_t minute = floor_div(second, 60);
    const int m = (int)floor_mod(minute, OC_MINUTE_SLOTS);
    int s;
    if (o->min_stamp[m] != minute) return;
    if (noise) { o->min_noise[(size_t)row * OC_MINUTE_SLOTS + m] += piece; return; }
    o->min_busy[(size_t)row * OC_MINUTE_SLOTS + m] += piece;
    s = (int)floor_mod(second, OC_SECOND_SLOTS);
    if (o->sec_stamp[s] == second) o->sec_busy[row * OC_SECOND_SLOTS + s] += piece;
}

static void end_run(Occupancy *o, int row) {
    Pending *p = &o->pending[row];
    while (p->count) {
        credit(o, row, p->second[p->head], p->piece[p->head], 1);
        p->head = (p->head + 1) % PENDING_CAP;
        --p->count;
    }
    o->confirmed[row] = 0;
}

static void confirm(Occupancy *o, int row, double now) {
    Pending *p = &o->pending[row];
    int64_t first;
    int count = p->count, i;
    o->confirmed[row] = 1;
    first = count ? p->second[p->head] : (int64_t)floor(now);
    for (i = 0; i < count; ++i) {
        const int at = (p->head + i) % PENDING_CAP;
        credit(o, row, p->second[at], p->piece[at], 0);
    }
    p->count = 0;
    p->head = 0;
    {
        const int64_t minute = floor_div(first, 60);
        const int m = (int)floor_mod(minute, OC_MINUTE_SLOTS);
        if (o->min_stamp[m] == minute) o->min_calls[(size_t)row * OC_MINUTE_SLOTS + m] += 1;
    }
}

void oc_pause(Occupancy *o) {
    int r;
    for (r = 0; r < o->n; ++r)
        if (o->open_rows[r]) end_run(o, r);
    o->has_last = 0;
    memset(o->open_rows, 0, (size_t)(o->n ? o->n : 1));
}

int oc_started(const Occupancy *o, double *at) { *at = o->started; return o->has_started; }

void oc_update(Occupancy *o, const int64_t *open_ids, int open_count, const int64_t *confirmed_ids, int confirmed_count, double now) {
    unsigned char *open_now = (unsigned char *)calloc((size_t)(o->n ? o->n : 1), 1), *confirmed_now = (unsigned char *)calloc((size_t)(o->n ? o->n : 1), 1);
    int i, r;
    for (i = 0; i < open_count; ++i) {
        const int row = row_of(o, open_ids[i]);
        if (row >= 0) open_now[row] = 1;
    }
    if (!confirmed_ids) memcpy(confirmed_now, open_now, (size_t)(o->n ? o->n : 1));
    else
        for (i = 0; i < confirmed_count; ++i) {
            const int row = row_of(o, confirmed_ids[i]);
            if (row >= 0 && open_now[row]) confirmed_now[row] = 1;
        }
    if (!o->has_started) o->has_started = 1, o->started = now;
    if (o->has_last && now > o->last) {
        double t = o->last, end = now < o->last + MAX_STEP_SEC ? now : o->last + MAX_STEP_SEC;
        while (t < end) {
            const int64_t second = (int64_t)floor(t);
            const double boundary = (double)(second + 1);
            const double piece = (end < boundary ? end : boundary) - t;
            const int s = second_slot(o, second);
            o->sec_seen[s] += piece;
            o->min_seen[minute_slot(o, second)] += piece;
            for (r = 0; r < o->n; ++r) {
                if (!o->open_rows[r]) continue;
                if (o->confirmed[r]) credit(o, r, second, piece, 0);
                else {
                    Pending *p = &o->pending[r];
                    if (!p->second) {
                        p->second = (int64_t *)malloc(sizeof(int64_t) * PENDING_CAP);
                        p->piece = (double *)malloc(sizeof(double) * PENDING_CAP);
                    }
                    if (p->count == PENDING_CAP) {   /* never reached at the polling rates; keep the newest */
                        credit(o, r, p->second[p->head], p->piece[p->head], 1);
                        p->head = (p->head + 1) % PENDING_CAP;
                        --p->count;
                    }
                    p->second[(p->head + p->count) % PENDING_CAP] = second;
                    p->piece[(p->head + p->count) % PENDING_CAP] = piece;
                    ++p->count;
                    while (p->count && second - p->second[p->head] > PENDING_LIMIT_SEC) {
                        credit(o, r, p->second[p->head], p->piece[p->head], 1);
                        p->head = (p->head + 1) % PENDING_CAP;
                        --p->count;
                    }
                }
            }
            t += piece;
        }
    }
    for (r = 0; r < o->n; ++r)
        if (o->open_rows[r] && !open_now[r]) end_run(o, r);
    minute_slot(o, (int64_t)floor(now));
    for (r = 0; r < o->n; ++r)
        if (confirmed_now[r] && !o->confirmed[r]) confirm(o, r, now);
    memcpy(o->open_rows, open_now, (size_t)(o->n ? o->n : 1));
    o->has_last = 1;
    o->last = now;
    free(open_now);
    free(confirmed_now);
}

/* numpy's pairwise sum of float64 */
static double pairwise(const double *a, int n) {
    int i;
    if (n < 8) {
        double r = 0.0;
        for (i = 0; i < n; ++i) r += a[i];
        return r;
    } else if (n <= 128) {
        double r[8], res;
        for (i = 0; i < 8; ++i) r[i] = a[i];
        for (i = 8; i < n - (n % 8); i += 8) {
            r[0] += a[i + 0]; r[1] += a[i + 1]; r[2] += a[i + 2]; r[3] += a[i + 3];
            r[4] += a[i + 4]; r[5] += a[i + 5]; r[6] += a[i + 6]; r[7] += a[i + 7];
        }
        res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        for (; i < n; ++i) res += a[i];
        return res;
    } else {
        int n2 = n / 2;
        n2 -= n2 % 8;
        return pairwise(a, n2) + pairwise(a + n2, n - n2);
    }
}

int oc_loads(const Occupancy *o, double now, int window, OcLoad *loads, double *shares) {
    const int64_t current = floor_div((int64_t)floor(now), 60);
    const int w = window;
    double *seen = (double *)malloc(sizeof(double) * (size_t)w), *busy = (double *)malloc(sizeof(double) * (size_t)w);
    double *noise = (double *)malloc(sizeof(double) * (size_t)w), *recent_busy_values = (double *)malloc(sizeof(double) * OC_SECOND_SLOTS);
    double recent_seen_values[OC_SECOND_SLOTS];
    unsigned char *valid = (unsigned char *)malloc((size_t)w), *judged = (unsigned char *)malloc((size_t)w);
    int slots_ok, i, r, any_judged = 0, recent_n = 0, second_slots[OC_SECOND_SLOTS], second_ok[OC_SECOND_SLOTS];
    int64_t *indices = (int64_t *)malloc(sizeof(int64_t) * (size_t)w);
    int *slots = (int *)malloc(sizeof(int) * (size_t)w);
    double recent_seen, total_seen;
    const int64_t second_now = (int64_t)floor(now);
    (void)slots_ok;
    for (i = 0; i < w; ++i) {
        indices[i] = current - w + 1 + i;
        slots[i] = (int)floor_mod(indices[i], OC_MINUTE_SLOTS);
        valid[i] = o->min_stamp[slots[i]] == indices[i];
        seen[i] = valid[i] ? o->min_seen[slots[i]] : 0.0;
    }
    for (i = 0; i < w; ++i) { judged[i] = seen[i] >= 30; any_judged |= judged[i]; }
    if (!any_judged) {
        for (i = 0; i < w; ++i) { judged[i] = seen[i] > 0; any_judged |= judged[i]; }
    }
    for (i = 0; i < OC_SECOND_SLOTS; ++i) {
        const int64_t index = second_now - OC_SECOND_SLOTS + 1 + i;
        second_slots[i] = (int)floor_mod(index, OC_SECOND_SLOTS);
        second_ok[i] = o->sec_stamp[second_slots[i]] == index;
    }
    for (i = 0, recent_n = 0; i < OC_SECOND_SLOTS; ++i)
        if (second_ok[i]) recent_seen_values[recent_n++] = o->sec_seen[second_slots[i]];
    recent_seen = pairwise(recent_seen_values, recent_n);
    total_seen = pairwise(seen, w);
    for (r = 0; r < o->n; ++r) {
        int64_t calls = 0;
        double recent_busy, peak = 0, low = 0, peak_minute = 0;
        int has_peak = 0, peak_at = -1, k;
        for (i = 0; i < w; ++i) {
            busy[i] = valid[i] ? o->min_busy[(size_t)r * OC_MINUTE_SLOTS + slots[i]] : 0.0;
            noise[i] = valid[i] ? o->min_noise[(size_t)r * OC_MINUTE_SLOTS + slots[i]] : 0.0;
            if (valid[i]) calls += o->min_calls[(size_t)r * OC_MINUTE_SLOTS + slots[i]];
            shares[(size_t)r * w + i] = seen[i] > 0 ? busy[i] / seen[i] : NAN;
        }
        for (i = 0, k = 0; i < OC_SECOND_SLOTS; ++i)
            if (second_ok[i]) recent_busy_values[k++] = o->sec_busy[r * OC_SECOND_SLOTS + second_slots[i]];
        recent_busy = pairwise(recent_busy_values, k);
        if (any_judged) {
            for (i = 0; i < w; ++i) {
                if (!judged[i]) continue;
                if (peak_at < 0 || shares[(size_t)r * w + i] > peak) peak_at = i, peak = shares[(size_t)r * w + i];
                if (!has_peak || shares[(size_t)r * w + i] < low) low = shares[(size_t)r * w + i];
                has_peak = 1;
            }
            peak_minute = (double)(indices[peak_at] * 60);
        }
        loads[r].channel_id = o->ids[r];
        loads[r].now = recent_seen ? recent_busy / recent_seen : 0.0;
        loads[r].average = total_seen ? pairwise(busy, w) / total_seen : 0.0;
        loads[r].peak = any_judged ? peak : 0.0;
        loads[r].low = any_judged ? low : 0.0;
        loads[r].peak_minute = peak_minute;
        loads[r].has_peak_minute = any_judged;
        loads[r].calls = calls;
        loads[r].noise = total_seen ? pairwise(noise, w) / total_seen : 0.0;
    }
    free(seen); free(busy); free(noise); free(recent_busy_values); free(valid); free(judged); free(indices); free(slots);
    return o->n;
}

void oc_get(const Occupancy *o, double *busy, int32_t *calls, double *seen, int64_t *stamp, double *noise) {
    memcpy(busy, o->min_busy, sizeof(double) * (size_t)o->n * OC_MINUTE_SLOTS);
    memcpy(calls, o->min_calls, sizeof(int32_t) * (size_t)o->n * OC_MINUTE_SLOTS);
    memcpy(seen, o->min_seen, sizeof o->min_seen);
    memcpy(stamp, o->min_stamp, sizeof o->min_stamp);
    memcpy(noise, o->min_noise, sizeof(double) * (size_t)o->n * OC_MINUTE_SLOTS);
}

void oc_set(Occupancy *o, const double *busy, const int32_t *calls, const double *seen, const int64_t *stamp, const double *noise) {
    memcpy(o->min_busy, busy, sizeof(double) * (size_t)o->n * OC_MINUTE_SLOTS);
    memcpy(o->min_calls, calls, sizeof(int32_t) * (size_t)o->n * OC_MINUTE_SLOTS);
    memcpy(o->min_seen, seen, sizeof o->min_seen);
    memcpy(o->min_stamp, stamp, sizeof o->min_stamp);
    memcpy(o->min_noise, noise, sizeof(double) * (size_t)o->n * OC_MINUTE_SLOTS);
}
