/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The call-head search (core/rf/sync_lookback.py) for the C correlator (rf_correlator.c).
 *
 * find_sync_burst with _extrapolated_burst and what the correlator keeps of _note_best, decode_sync_burst,
 * BurstCombiner, csm_agreement / _beats_neighbours and synth_sync_burst, on sl_candidates (sync_lookback.c) and
 * protocol_core.c's decoders. Every rule and float operation is the Python code's (sort orders included:
 * Python's sorts are stable); tests/test_rf_correlator.py compares whole replays. */
#include "rf_lookback.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int sl_candidates(const double *x, int n, int span, double sps, int phases, double *rows, int row_stride, int *counts,
                  double fit_max, double gain_lo, double gain_hi, int cap, int *cand_phase, int *cand_pos,
                  double *cand_dc, double *cand_gain, double *cand_fit);

#define FRAME LB_FRAME
#define SEARCH_PHASES 32
#define FIT_RATIO 0.3
#define GAIN_LO 0.4
#define GAIN_HI 1.8
#define PHASES_PER_POSITION 3
#define MAX_PICH_DECODES 96
#define BAUD 2400.0
#define EXTRAPOLATE_FIT 6.0
#define EXTRAPOLATE_ANCHORS 12
#define EXTRAPOLATE_SLOTS 12
#define EXTRAPOLATED_FIT 10.0
#define VOICE_SLOT_FIT 12.0
#define COMBINE_AGREE 0.70
#define COMBINE_MAX_BURSTS 4
#define COMBINE_KEEP 12
#define COMBINE_MAX_AGE_S 1800.0
#define COMBINE_MAX_FIT 16.0
#define KNOWN_MAX_AGE_S (6 * 3600.0)

static const float SYNC_WORD[10] = {-3.0f, 1.0f, -3.0f, 3.0f, -3.0f, -3.0f, 3.0f, 3.0f, -1.0f, 3.0f};

/* ---- helpers ------------------------------------------------------------------------------------------------ */

double lb_py_round(double x, int digits) {   /* round(x, digits): the double of the correctly rounded decimal */
    char text[64];
    snprintf(text, sizeof text, "%.*f", digits, x);
    return strtod(text, NULL);
}

static double py_floordiv(double vx, double wx) {   /* float // float (CPython float_divmod) */
    double mod = fmod(vx, wx), div = (vx - mod) / wx, floordiv;
    if (mod) {
        if ((wx < 0) != (mod < 0)) div -= 1.0;
    }
    if (div) {
        floordiv = floor(div);
        if (div - floordiv > 0.5) floordiv += 1.0;
    } else
        floordiv = copysign(0.0, vx / wx);
    return floordiv;
}

static int all_digits(const char *csm) {
    int i;
    if (!*csm) return 0;
    for (i = 0; csm[i]; ++i)
        if (csm[i] < '0' || csm[i] > '9') return 0;
    return 1;
}

/* the frame's bits (dewhitened, polarity as given) and soft bits: parse_frame_symbols / soft_bit_values */
static void frame_fields(const float *frame, uint8_t *bits, double *soft) { pc_frame_float(frame, bits, soft); }

/* _sync_burst_rich: 1 when the RICH says sync burst (F=0) with good parity */
static int sync_burst_rich(const uint8_t *bits) {
    PcRich rich;
    pc_rich(bits + PC_RICH, &rich);
    return rich.f == 0 && rich.parity_ok;
}

int lb_decode_sync_burst(const float *frame, PcPich *pich) {   /* decode_sync_burst */
    uint8_t bits[PC_FRAME_BITS];
    double soft[PC_FRAME_BITS];
    frame_fields(frame, bits, soft);
    if (!sync_burst_rich(bits)) return 0;
    if (pc_sync_pich(bits, soft, pich) < 0) return 0;
    return pich->crc_ok && all_digits(pich->csm);
}

/* ---- CSM codewords ------------------------------------------------------------------------------------------- */

static void csm_code(const char *csm, uint8_t *code_is_zero) {   /* _csm_code: coded bit == 0 */
    uint8_t message[80] = {0}, coded[144];
    int i, k;
    for (i = 0; i < 9 && csm[i]; ++i) {
        const int digit = csm[i] >= 'A' ? csm[i] - 'A' + 10 : csm[i] - '0';
        for (k = 0; k < 4; ++k) message[4 * i + k] = (uint8_t)((digit >> (3 - k)) & 1);
    }
    pc_encode_tch(message, coded);
    for (i = 0; i < 144; ++i) code_is_zero[i] = coded[i] == 0;
}

static double agreement_with(const double *soft, const uint8_t *code_is_zero) {
    int i, same = 0;
    for (i = 0; i < 144; ++i) same += (soft[i] > 0) == code_is_zero[i];
    return (double)same / 144;
}

static double csm_agreement(const double *soft, const char *csm) {
    uint8_t code[144];
    csm_code(csm, code);
    return agreement_with(soft, code);
}

static int beats_neighbours(const double *soft, const char *csm) {   /* _beats_neighbours */
    const double mine = csm_agreement(soft, csm);
    const size_t n = strlen(csm);
    char other[16];
    int k;
    if (n < 2 || n >= sizeof other) return 1;
    memcpy(other, csm, n + 1);
    for (k = 0; k < 100; ++k) {
        other[n - 2] = (char)('0' + k / 10);
        other[n - 1] = (char)('0' + k % 10);
        if (!strcmp(other, csm)) continue;
        if (!(csm_agreement(soft, other) < mine)) return 0;
    }
    return 1;
}

/* ---- synth_sync_burst ---------------------------------------------------------------------------------------- */

static const int8_t LEVEL_OF_PAIR[4] = {1, 3, -1, -3};   /* "00", "01", "10", "11" */

void lb_synth(const float *frame, const char *csm, float *out) {
    uint8_t bits[PC_FRAME_BITS], coded[144], message[80] = {0};
    double soft[PC_FRAME_BITS];
    float levels[FRAME];
    static const uint8_t RICH_BITS[16] = {0, 0, 0, 0, 0, 0, 1, 1, 0, 0, 0, 0, 0, 0, 1, 1};
    int i, k;
    frame_fields(frame, bits, soft);   /* dewhiten(quantize(frame)) as bits */
    for (i = 0; i < 9 && csm[i]; ++i) {
        const int digit = csm[i] - '0';
        for (k = 0; k < 4; ++k) message[4 * i + k] = (uint8_t)((digit >> (3 - k)) & 1);
    }
    pc_encode_tch(message, coded);
    memcpy(bits + PC_TCH1, coded, 144);
    for (i = 0; i < 10; ++i) {   /* the sync word */
        const int v = (int)SYNC_WORD[i];
        const int pair = v == 1 ? 0 : v == 3 ? 1 : v == -1 ? 2 : 3;
        bits[2 * i] = (uint8_t)(pair >> 1), bits[2 * i + 1] = (uint8_t)(pair & 1);
    }
    memcpy(bits + PC_RICH, RICH_BITS, 16);
    /* the symbols of these (dewhitened) bits, whitened again (dewhiten is its own inverse): levels of a frame
     * whose dewhitened bits are ``bits`` -- pc_frame_float of +-1/+-3 levels gives back the same bits */
    for (i = 0; i < FRAME; ++i) levels[i] = (float)LEVEL_OF_PAIR[bits[2 * i] * 2 + bits[2 * i + 1]];
    pc_dewhiten_levels(levels, out);
}

/* ---- the search ---------------------------------------------------------------------------------------------- */

typedef struct {
    double fit, phase, dc, gain;
    int phase_index, position, order;
} Candidate;

static int by_fit(const void *a, const void *b) {   /* candidates.sort(key=fit): stable */
    const Candidate *x = (const Candidate *)a, *y = (const Candidate *)b;
    if (x->fit < y->fit) return -1;
    if (x->fit > y->fit) return 1;
    return x->order - y->order;
}

#ifdef _MSC_VER
#define RF_THREAD_LOCAL __declspec(thread)
#else
#define RF_THREAD_LOCAL _Thread_local
#endif
static RF_THREAD_LOCAL double g_sps;
static int by_time_desc(const void *a, const void *b) {   /* sorted(key=phase + position * sps, reverse=True) */
    const Candidate *x = (const Candidate *)a, *y = (const Candidate *)b;
    const double kx = x->phase + x->position * g_sps, ky = y->phase + y->position * g_sps;
    if (kx > ky) return -1;
    if (kx < ky) return 1;
    return x->order - y->order;
}

/* ((symbols[at:at + FRAME] - dc) / gain).astype(float32) */
static void cut_frame(const double *row, int at, double dc, double gain, float *frame) {
    int i;
    for (i = 0; i < FRAME; ++i) frame[i] = (float)((row[at + i] - dc) / gain);
}

static float sync_error(const float *frame) {   /* np.sum((frame[:10] - SYNC_WORD) ** 2) in float32 */
    float d[10], sum;
    int i;
    for (i = 0; i < 10; ++i) d[i] = (frame[i] - SYNC_WORD[i]) * (frame[i] - SYNC_WORD[i]);
    sum = ((d[0] + d[1]) + (d[2] + d[3])) + ((d[4] + d[5]) + (d[6] + d[7]));
    sum += d[8];
    sum += d[9];
    return 0.0f + sum;
}

int lb_find(LbWork *w, const double *x, int n, double sps, LbDiagnostics *diag, LbFound *found) {
    const int span = n - 1 - 8;
    const int stride = (int)((double)span / sps) > 0 ? (int)((double)span / sps) : 0;
    double fit_limit = 0.0;   /* _fit_limit(): float(SYNC_WORD @ SYNC_WORD) * FIT_RATIO */
    const double length_s = (double)n / (sps * BAUD);
    int total, i, decodes = 0;
    Candidate *cand;
    double *rows;
    int *counts;
    if ((double)span <= FRAME * sps) return 0;
    for (i = 0; i < 10; ++i) fit_limit += (double)SYNC_WORD[i] * SYNC_WORD[i];
    fit_limit *= FIT_RATIO;
    {   /* workspace */
        const size_t row_bytes = (size_t)SEARCH_PHASES * (stride > 1 ? stride : 1) * sizeof(double);
        if (row_bytes > w->rows_bytes) {
            double *grown = (double *)realloc(w->rows, row_bytes);
            if (!grown) return -1;
            w->rows = grown, w->rows_bytes = row_bytes;
        }
    }
    rows = w->rows;
    counts = w->counts;
    for (;;) {
        total = sl_candidates(x, n, span, sps, SEARCH_PHASES, rows, stride > 1 ? stride : 1, counts, fit_limit, GAIN_LO,
                              GAIN_HI, w->cap, w->phase, w->position, w->dc, w->gain, w->fit);
        if (total <= w->cap) break;
        {
            int cap = total, ok = 1;
            int *phase = (int *)realloc(w->phase, (size_t)cap * sizeof(int));
            if (phase) w->phase = phase; else ok = 0;
            if (ok) { int *p = (int *)realloc(w->position, (size_t)cap * sizeof(int)); if (p) w->position = p; else ok = 0; }
            if (ok) { double *p = (double *)realloc(w->dc, (size_t)cap * sizeof(double)); if (p) w->dc = p; else ok = 0; }
            if (ok) { double *p = (double *)realloc(w->gain, (size_t)cap * sizeof(double)); if (p) w->gain = p; else ok = 0; }
            if (ok) { double *p = (double *)realloc(w->fit, (size_t)cap * sizeof(double)); if (p) w->fit = p; else ok = 0; }
            if (!ok) return -1;
            w->cap = cap;
        }
    }
    if (total > w->cand_cap) {
        Candidate *grown = (Candidate *)realloc(w->cand, (size_t)total * sizeof(Candidate));
        if (!grown) return -1;
        w->cand = grown, w->cand_cap = total;
    }
    cand = w->cand;
    for (i = 0; i < total; ++i) {
        cand[i].fit = w->fit[i];
        cand[i].phase_index = w->phase[i];
        cand[i].phase = (double)w->phase[i] * (sps / SEARCH_PHASES);
        cand[i].position = w->position[i];
        cand[i].dc = w->dc[i];
        cand[i].gain = w->gain[i];
        cand[i].order = i;
    }
    qsort(cand, (size_t)total, sizeof(Candidate), by_fit);
    for (i = 0; i < total; ++i) cand[i].order = i;   /* the fit order, for the stable sort below */
    {   /* per_position: start // sps -> phases tried there */
        int *keys = w->keys, *tries = w->tries, used = 0;
        if (total > w->keys_cap) {
            int *k = (int *)realloc(w->keys, (size_t)total * sizeof(int)), *t;
            if (!k) return -1;
            w->keys = k;
            if (!(t = (int *)realloc(w->tries, (size_t)total * sizeof(int)))) return -1;
            w->tries = t, w->keys_cap = total;
            keys = w->keys, tries = w->tries;
        }
        for (i = 0; i < total; ++i) {
            const Candidate *c = &cand[i];
            const double *row = rows + (size_t)c->phase_index * (stride > 1 ? stride : 1);
            const long long start = (long long)nearbyint(c->phase + c->position * sps);
            const int key = (int)py_floordiv((double)start, sps);
            int sum = 0, j, at = -1;
            float frame[FRAME];
            uint8_t bits[PC_FRAME_BITS];
            double soft[PC_FRAME_BITS];
            PcPich pich;
            for (j = 0; j < used; ++j) {
                if (keys[j] >= key - 1 && keys[j] <= key + 1) sum += tries[j];
                if (keys[j] == key) at = j;
            }
            if (sum >= PHASES_PER_POSITION) continue;
            if (at < 0) keys[used] = key, tries[used] = 0, at = used++;
            ++tries[at];
            cut_frame(row, c->position, c->dc, c->gain, frame);
            frame_fields(frame, bits, soft);
            if (!sync_burst_rich(bits)) continue;
            ++decodes;
            if (lb_decode_sync_burst(frame, &pich)) {
                memcpy(found->frame, frame, sizeof frame);
                found->start = start;
                memcpy(found->csm, pich.csm, sizeof pich.csm);
                found->combined = 0;
                return 1;
            }
            if (diag) {   /* _note_best (what the combiner needs) */
                PcRich rich;
                pc_rich(bits + PC_RICH, &rich);
                if (rich.m == 4 && !diag->has_fit) {
                    diag->has_fit = 1;
                    diag->fit = lb_py_round(c->fit, 1);
                    diag->before_end_s = lb_py_round(length_s - (double)start / (sps * BAUD), 2);
                    memcpy(diag->frame, frame, sizeof frame);
                    memcpy(diag->tch1_soft, soft + PC_TCH1, 144 * sizeof(double));
                }
            }
            if (decodes >= MAX_PICH_DECODES) break;
        }
    }
    /* _extrapolated_burst */
    {
        int clean = 0, k;
        const Candidate *anchor = NULL;
        Candidate *sorted = w->clean;
        if (total > w->clean_cap) {
            Candidate *grown = (Candidate *)realloc(w->clean, (size_t)total * sizeof(Candidate));
            if (!grown) return -1;
            w->clean = sorted = grown, w->clean_cap = total;
        }
        for (i = 0; i < total; ++i)
            if (cand[i].fit < EXTRAPOLATE_FIT) sorted[clean++] = cand[i];
        g_sps = sps;
        qsort(sorted, (size_t)clean, sizeof(Candidate), by_time_desc);
        for (i = 0; i < clean && i < EXTRAPOLATE_ANCHORS && !anchor; ++i) {
            const double *row = rows + (size_t)sorted[i].phase_index * (stride > 1 ? stride : 1);
            float frame[FRAME];
            uint8_t bits[PC_FRAME_BITS];
            double soft[PC_FRAME_BITS];
            PcRich rich;
            cut_frame(row, sorted[i].position, sorted[i].dc, sorted[i].gain, frame);
            frame_fields(frame, bits, soft);
            pc_rich(bits + PC_RICH, &rich);
            if (rich.f == 1 && rich.parity_ok && rich.m != 0) anchor = &sorted[i];
        }
        if (!anchor) return 0;
        for (k = 1; k <= EXTRAPOLATE_SLOTS; ++k) {
            const int at = anchor->position - k * FRAME;
            const double *row = rows + (size_t)anchor->phase_index * (stride > 1 ? stride : 1);
            float frame[FRAME];
            uint8_t bits[PC_FRAME_BITS];
            double soft[PC_FRAME_BITS];
            PcRich rich;
            PcPich pich;
            long long start;
            int voice_rich;
            if (at < 0) return 0;
            cut_frame(row, at, anchor->dc, anchor->gain, frame);
            frame_fields(frame, bits, soft);
            pc_rich(bits + PC_RICH, &rich);
            voice_rich = rich.f == 1 && rich.parity_ok;
            if (voice_rich && (double)sync_error(frame) < VOICE_SLOT_FIT) continue;
            if (pc_sync_pich(bits, soft, &pich) < 0) return -1;
            start = (long long)nearbyint(anchor->phase + at * sps);
            if (pich.crc_ok && all_digits(pich.csm) &&
                (!pich.reserve_assumed || beats_neighbours(soft + PC_TCH1, pich.csm))) {
                lb_synth(frame, pich.csm, found->frame);
                found->start = start;
                memcpy(found->csm, pich.csm, sizeof pich.csm);
                found->combined = 0;
                return 1;
            }
            if (voice_rich) continue;
            if (diag && !diag->has_fit) {
                diag->has_fit = 1;
                diag->fit = EXTRAPOLATED_FIT;
                diag->before_end_s = lb_py_round((double)(n - start) / (sps * BAUD), 2);
                memcpy(diag->frame, frame, sizeof frame);
                memcpy(diag->tch1_soft, soft + PC_TCH1, 144 * sizeof(double));
            }
            return 0;
        }
    }
    return 0;
}

void lb_work_free(LbWork *w) {
    free(w->rows), free(w->phase), free(w->position), free(w->dc), free(w->gain), free(w->fit);
    free(w->cand), free(w->clean), free(w->keys), free(w->tries);
    memset(w, 0, sizeof *w);
}

/* ---- BurstCombiner ------------------------------------------------------------------------------------------- */

static LbChannel *channel_of(LbCombiner *b, int channel) { return &b->channels[channel]; }

void lb_learn(LbCombiner *b, int channel, const char *csm, double now) {
    LbChannel *c = channel_of(b, channel);
    int i;
    if (!all_digits(csm) || strlen(csm) >= sizeof c->known[0].csm) return;
    for (i = 0; i < c->known_count; ++i)
        if (!strcmp(c->known[i].csm, csm)) {
            c->known[i].at = now;
            return;
        }
    if (c->known_count == c->known_cap) {
        const int cap = c->known_cap ? 2 * c->known_cap : 8;
        LbKnown *grown = (LbKnown *)realloc(c->known, (size_t)cap * sizeof(LbKnown));
        if (!grown) return;
        c->known = grown, c->known_cap = cap;
    }
    memcpy(c->known[c->known_count].csm, csm, strlen(csm) + 1);
    c->known[c->known_count].at = now;
    ++c->known_count;
}

void lb_forget_failed(LbCombiner *b, int channel) { channel_of(b, channel)->failed_count = 0; }

typedef struct {
    double similarity;
    int index;
} Similar;

static int by_similarity(const void *a, const void *b) {   /* key = -similarity, stable */
    const Similar *x = (const Similar *)a, *y = (const Similar *)b;
    if (x->similarity > y->similarity) return -1;
    if (x->similarity < y->similarity) return 1;
    return x->index - y->index;
}

int lb_combine(LbCombiner *b, int channel, const double *soft, double fit, double now, char *csm_out) {
    LbChannel *c = channel_of(b, channel);
    Similar similar[COMBINE_KEEP + 1];
    int i, kept = 0, count, result = 0;
    char csm[16] = "";
    for (i = 0; i < c->failed_count; ++i)   /* kept: within COMBINE_MAX_AGE_S */
        if (now - c->failed[i].at <= COMBINE_MAX_AGE_S) {
            if (kept != i) c->failed[kept] = c->failed[i];
            ++kept;
        }
    c->failed_count = kept;
    for (i = 0; i < kept; ++i) {
        int same = 0, j;
        for (j = 0; j < 144; ++j) same += (c->failed[i].soft[j] > 0) == (soft[j] > 0);
        similar[i].similarity = (double)same / 144;
        similar[i].index = i;
    }
    qsort(similar, (size_t)kept, sizeof(Similar), by_similarity);
    for (count = 1; count <= (kept < COMBINE_MAX_BURSTS ? kept : COMBINE_MAX_BURSTS) && !result; ++count) {
        double summed[144], total[144], mine;
        int j, k, ok = 1;
        /* np.sum(parts, axis=0): the rows added in turn */
        for (j = 0; j < 144; ++j) summed[j] = c->failed[similar[0].index].soft[j];
        for (k = 1; k < count; ++k)
            for (j = 0; j < 144; ++j) summed[j] += c->failed[similar[k].index].soft[j];
        for (j = 0; j < 144; ++j) total[j] = soft[j] + summed[j];
        if (!pc_list_csm(total, csm)) continue;
        mine = csm_agreement(soft, csm);
        if (mine < COMBINE_AGREE) continue;
        for (k = 0; k < count && ok; ++k)
            if (csm_agreement(c->failed[similar[k].index].soft, csm) < COMBINE_AGREE) ok = 0;
        if (!ok) continue;
        for (k = 0; k < c->known_count && ok; ++k)
            if (now - c->known[k].at <= KNOWN_MAX_AGE_S && strcmp(c->known[k].csm, csm) &&
                csm_agreement(soft, c->known[k].csm) >= mine)
                ok = 0;
        if (!ok) continue;
        if (!beats_neighbours(soft, csm)) continue;
        result = 1;
    }
    if (fit <= COMBINE_MAX_FIT) {   /* this burst joins the kept ones, the newest COMBINE_KEEP stay */
        if (c->failed_count == COMBINE_KEEP) {
            memmove(c->failed, c->failed + 1, (COMBINE_KEEP - 1) * sizeof(LbFailed));
            --c->failed_count;
        }
        c->failed[c->failed_count].at = now;
        memcpy(c->failed[c->failed_count].soft, soft, 144 * sizeof(double));
        ++c->failed_count;
    }
    if (result) {
        lb_learn(b, channel, csm, now);
        memcpy(csm_out, csm, sizeof csm);
    }
    return result;
}

LbCombiner *lb_combiner_new(int channels) {
    LbCombiner *b = (LbCombiner *)calloc(1, sizeof(LbCombiner));
    if (!b) return NULL;
    if (!(b->channels = (LbChannel *)calloc((size_t)channels, sizeof(LbChannel)))) {
        free(b);
        return NULL;
    }
    b->count = channels;
    return b;
}

void lb_combiner_free(LbCombiner *b) {
    int i;
    if (!b) return;
    for (i = 0; i < b->count; ++i) free(b->channels[i].known);
    free(b->channels);
    free(b);
}

/* ---- test entry points (tests/test_rf_lookback_native.py) ----------------------------------------------------- */

#ifdef _WIN32
#define LB_EXPORT __declspec(dllexport)
#else
#define LB_EXPORT __attribute__((visibility("default")))
#endif

/* find_sync_burst(ring, sps, gain, {"verbose": False}): 1 found (frame, start, csm), 0 none, -1 out of memory;
 * diag_out[0] has_fit, then fit, before_end_s in values[0..1], diag_frame[192], tch1[144] */
LB_EXPORT int lb_test_find(const float *ring, int n, double sps, double gain, float *frame, long long *start,
                           char *csm, int *has_diag, double *values, float *diag_frame, double *tch1) {
    LbWork work;
    LbDiagnostics diag;
    LbFound found;
    double *x = (double *)malloc((size_t)(n > 0 ? n : 1) * sizeof(double));
    int i, result;
    if (!x) return -1;
    for (i = 0; i < n; ++i) x[i] = (double)ring[i] * gain;
    memset(&work, 0, sizeof work);
    memset(&diag, 0, sizeof diag);
    result = lb_find(&work, x, n, sps, &diag, &found);
    lb_work_free(&work);
    free(x);
    if (result == 1) {
        memcpy(frame, found.frame, sizeof found.frame);
        *start = found.start;
        memcpy(csm, found.csm, 16);
    }
    *has_diag = diag.has_fit;
    if (diag.has_fit) {
        values[0] = diag.fit, values[1] = diag.before_end_s;
        memcpy(diag_frame, diag.frame, sizeof diag.frame);
        memcpy(tch1, diag.tch1_soft, sizeof diag.tch1_soft);
    }
    return result;
}

LB_EXPORT LbCombiner *lb_test_combiner(int channels) { return lb_combiner_new(channels); }
LB_EXPORT void lb_test_combiner_free(LbCombiner *b) { lb_combiner_free(b); }
LB_EXPORT void lb_test_learn(LbCombiner *b, int channel, const char *csm, double now) { lb_learn(b, channel, csm, now); }
LB_EXPORT int lb_test_combine(LbCombiner *b, int channel, const double *soft, double fit, double now, char *csm) {
    return lb_combine(b, channel, soft, fit, now, csm);
}
LB_EXPORT void lb_test_synth(const float *frame, const char *csm, float *out) { lb_synth(frame, csm, out); }
