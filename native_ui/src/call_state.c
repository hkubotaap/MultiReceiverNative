/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "call_state.h"

#include <stdlib.h>
#include <string.h>

typedef struct {
    int active;
    int64_t value;
    int count;
} Pending;

struct ChangeConfirm {
    int required;
    Pending pending[CS_CHANNELS][CS_KINDS];
};

ChangeConfirm *cc_new(int required) {
    ChangeConfirm *cc = (ChangeConfirm *)calloc(1, sizeof *cc);
    if (cc) cc->required = required;
    return cc;
}

void cc_free(ChangeConfirm *cc) { free(cc); }

static Pending *slot(const ChangeConfirm *cc, int channel, int kind) {
    if (!cc || channel < 0 || channel >= CS_CHANNELS || kind < 0 || kind >= CS_KINDS) return NULL;
    return (Pending *)&cc->pending[channel][kind];
}

int cc_observe(ChangeConfirm *cc, int channel, int kind, int has_current, int64_t current, int has_value,
               int64_t value) {
    Pending *p = slot(cc, channel, kind);
    if (!p || !has_value) return 0;
    if (!has_current || value == current) {
        p->active = 0;
        return 0;
    }
    int count = (p->active && p->value == value) ? p->count + 1 : 1;
    if (count >= cc->required) {
        p->active = 0;
        return 1;
    }
    p->active = 1;
    p->value = value;
    p->count = count;
    return 0;
}

int cc_deviating(const ChangeConfirm *cc, int channel, int kind) {
    const Pending *p = slot(cc, channel, kind);
    return p ? p->active : 0;
}

void cc_reset(ChangeConfirm *cc, int channel) {
    if (!cc || channel < 0 || channel >= CS_CHANNELS) return;
    memset(cc->pending[channel], 0, sizeof cc->pending[channel]);
}

struct SecretWindow {
    int min_bursts, max_bursts, recheck;
    int64_t session_id, active_key, last_request;
    int active, pending;
    int head, count;
    int size[CS_WINDOW_MAX];
    uint8_t data[CS_WINDOW_MAX][CS_BURST_MAX];
};

SecretWindow *sw_new(int min_bursts, int max_bursts, int recheck_interval) {
    if (max_bursts < 1 || max_bursts > CS_WINDOW_MAX || min_bursts < 1) return NULL;
    SecretWindow *w = (SecretWindow *)calloc(1, sizeof *w);
    if (!w) return NULL;
    w->min_bursts = min_bursts;
    w->max_bursts = max_bursts;
    w->recheck = recheck_interval;
    w->last_request = -(int64_t)recheck_interval;
    return w;
}

void sw_free(SecretWindow *w) { free(w); }

void sw_clear(SecretWindow *w) {
    w->head = 0;
    w->count = 0;
}

static void reset_request(SecretWindow *w) {
    w->pending = 0;
    w->last_request = -(int64_t)w->recheck;
    sw_clear(w);
}

void sw_start(SecretWindow *w) {
    w->session_id++;
    w->active = 1;
    reset_request(w);
}

void sw_stop(SecretWindow *w) {
    w->active = 0;
    reset_request(w);
}

int sw_push(SecretWindow *w, const uint8_t *data, int size) {
    if (size < 0 || size > CS_BURST_MAX) return 0;
    if (w->count == w->max_bursts) {
        w->head = (w->head + 1) % w->max_bursts;
        w->count--;
    }
    int at = (w->head + w->count) % w->max_bursts;
    if (size) memcpy(w->data[at], data, (size_t)size);
    w->size[at] = size;
    w->count++;
    return 1;
}

int sw_count(const SecretWindow *w) { return w->count; }

int sw_burst(const SecretWindow *w, int index, uint8_t *out, int cap) {
    if (index < 0 || index >= w->count) return -1;
    int at = (w->head + index) % w->max_bursts;
    if (w->size[at] > cap) return -1;
    memcpy(out, w->data[at], (size_t)w->size[at]);
    return w->size[at];
}

/* fields: 0 session_id, 1 active, 2 active_key, 3 pending, 4 last_request */
int64_t sw_get(const SecretWindow *w, int field) {
    switch (field) {
    case 0: return w->session_id;
    case 1: return w->active;
    case 2: return w->active_key;
    case 3: return w->pending;
    case 4: return w->last_request;
    default: return 0;
    }
}

void sw_set(SecretWindow *w, int field, int64_t value) {
    switch (field) {
    case 0: w->session_id = value; break;
    case 1: w->active = value != 0; break;
    case 2: w->active_key = value; break;
    case 3: w->pending = value != 0; break;
    case 4: w->last_request = value; break;
    default: break;
    }
}

int sw_request(const SecretWindow *w, int64_t burst_index, uint8_t *out, int cap, int *size) {
    int take;
    *size = 0;
    if (w->pending || w->count < w->min_bursts) return 0;
    if (w->last_request < 0) {
        take = w->min_bursts;
    } else {
        if (burst_index - w->last_request < w->recheck || w->count < w->max_bursts) return 0;
        take = w->max_bursts;
    }
    int total = 0;
    for (int i = w->count - take; i < w->count; i++) {
        int n = sw_burst(w, i, out + total, cap - total);
        if (n < 0) return 0;
        total += n;
    }
    *size = total;
    return take;
}

void sw_sent(SecretWindow *w, int64_t burst_index) {
    w->pending = 1;
    w->last_request = burst_index;
}
