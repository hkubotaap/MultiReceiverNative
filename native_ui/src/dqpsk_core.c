/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The pi/4-DQPSK burst demodulator (4800 symbol/s, 38.4 kHz channel IQ) in C: core.analysis.dqpsk_rtcm.demodulate
 * without NumPy / SciPy, with the same steps and the same arithmetic (tests/test_dqpsk_core.py compares the
 * bits on recorded channels). STD-T61's SCPC/FDMA layer 1 is the same modulation and sync words.
 *
 *   Welch spectrum (4096, half overlap) -> centroid within +-4.5 kHz = the carrier offset -> shift to baseband
 *   -> root-raised-cosine (alpha 0.2, 129 taps, 8 samples/symbol) -> timing: the 1/8-sample phase with the
 *   largest 4th-power moment of the differential phases (dq_phase_search) -> remove the residual rotation
 *   -> nearest of -135/-45/45/135 degrees -> dibits [3, 2, 0, 1] -> bits. */
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "dqpsk_core.h"

/* chanbank/dqpsk.c, compiled into this library */
int dq_phase_search(const double* re, const double* im, int n, double margin, double sps, double phase_step,
                    int phases, double* delta_out, int cap, double* best_score, double* best_re, double* best_im,
                    double* best_phase);

#define FS 38400.0
#define BAUD 4800.0
#define NSEG 4096
#define MIN_SAMPLES 5760            /* FS * .15 */
#define RRC_TAPS 129
#define PI 3.14159265358979323846

static void fft_n(double* re, double* im, int n) {
    int i, j, bit, len, start, k;
    for (i = 1, j = 0; i < n; ++i) {
        bit = n >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) {
            double t = re[i];
            re[i] = re[j];
            re[j] = t;
            t = im[i];
            im[i] = im[j];
            im[j] = t;
        }
    }
    for (len = 2; len <= n; len <<= 1) {
        const double angle = -2.0 * PI / len;
        const int half = len / 2;
        for (start = 0; start < n; start += len)
            for (k = 0; k < half; ++k) {
                const double wr = cos(angle * k), wi = sin(angle * k);
                const int a = start + k, b = a + half;
                const double tr = re[b] * wr - im[b] * wi, ti = re[b] * wi + im[b] * wr;
                re[b] = re[a] - tr;
                im[b] = im[a] - ti;
                re[a] += tr;
                im[a] += ti;
            }
    }
}

static void rrc_taps(double* h) {
    const double a = 0.2;
    double norm = 0;
    int i;
    for (i = 0; i < RRC_TAPS; ++i) {
        const double x = (i - 64) / 8.0;
        if (fabs(x) < 1e-9)
            h[i] = 1 + a * (4 / PI - 1);
        else if (fabs(fabs(x) - 1 / (4 * a)) < 1e-9)
            h[i] = a / sqrt(2.0) * ((1 + 2 / PI) * sin(PI / (4 * a)) + (1 - 2 / PI) * cos(PI / (4 * a)));
        else
            h[i] = (sin(PI * x * (1 - a)) + 4 * a * x * cos(PI * x * (1 + a))) / (PI * x * (1 - (4 * a * x) * (4 * a * x)));
        norm += h[i] * h[i];
    }
    norm = sqrt(norm);
    for (i = 0; i < RRC_TAPS; ++i) h[i] /= norm;
}

/* iq: n complex samples (interleaved float I, Q). bits: room for cap bits.
 * info[0..3] = carrier offset (Hz, including the residual rotation), timing score, residual rotation (rad), phase rms (deg).
 * Returns the number of bits, -2 when the burst is shorter than 0.15 s, -1 on an allocation failure / small cap. */
DQC_EXPORT int dqc_demodulate(const float* iq, int n, uint8_t* bits, int cap, double* info) {
    static const int dibit_of[4] = {3, 2, 0, 1};
    double *power = NULL, *sre = NULL, *sim = NULL, *mre = NULL, *mim = NULL, *delta = NULL, window[NSEG];
    double h[RRC_TAPS], wsum = 0, psum = 0, fsum = 0, cfo;
    double score, moment_re, moment_im, phase, shift;
    int segments, step, count, i, k, result = -1;
    if (n < MIN_SAMPLES) return -2;
    power = (double*)calloc(NSEG, sizeof(double));
    sre = (double*)malloc(sizeof(double) * NSEG * 2);
    mre = (double*)malloc(sizeof(double) * (size_t)n);
    mim = (double*)malloc(sizeof(double) * (size_t)n);
    delta = (double*)malloc(sizeof(double) * ((size_t)n / 8 + 2));
    if (!power || !sre || !mre || !mim || !delta) goto done;
    sim = sre + NSEG;
    for (i = 0; i < NSEG; ++i) {
        window[i] = 0.5 - 0.5 * cos(2 * PI * i / NSEG);
        wsum += window[i] * window[i];
    }
    step = NSEG - NSEG / 2;
    segments = (n - NSEG) / step + 1;
    for (k = 0; k < segments; ++k) {
        const float* z = iq + 2 * (size_t)k * step;
        double mean_re = 0, mean_im = 0;
        for (i = 0; i < NSEG; ++i) mean_re += z[2 * i], mean_im += z[2 * i + 1];
        mean_re /= NSEG;
        mean_im /= NSEG;
        for (i = 0; i < NSEG; ++i) {
            sre[i] = (z[2 * i] - mean_re) * window[i];
            sim[i] = (z[2 * i + 1] - mean_im) * window[i];
        }
        fft_n(sre, sim, NSEG);
        for (i = 0; i < NSEG; ++i) power[i] += sre[i] * sre[i] + sim[i] * sim[i];
    }
    for (i = 0; i < NSEG; ++i) {
        const double f = (i < NSEG / 2 ? i : i - NSEG) * FS / NSEG;
        const double p = power[i] / segments / (FS * wsum);
        if (fabs(f) < 4500) fsum += f * p, psum += p;
    }
    cfo = fsum / (psum > 1e-30 ? psum : 1e-30);
    rrc_taps(h);
    {   /* baseband shift, then the 'same' convolution with the matched filter */
        double* shifted_re = (double*)malloc(sizeof(double) * (size_t)n);
        double* shifted_im = (double*)malloc(sizeof(double) * (size_t)n);
        if (!shifted_re || !shifted_im) {
            free(shifted_re);
            free(shifted_im);
            goto done;
        }
        for (i = 0; i < n; ++i) {
            const double a = -2.0 * PI * cfo * i / FS;
            const double c = cos(a), s = sin(a);
            shifted_re[i] = iq[2 * i] * c - iq[2 * i + 1] * s;
            shifted_im[i] = iq[2 * i] * s + iq[2 * i + 1] * c;
        }
        for (i = 0; i < n; ++i) {
            double acc_re = 0, acc_im = 0;
            const int lo = i - 64 > 0 ? i - 64 : 0, hi = i + 64 < n - 1 ? i + 64 : n - 1;
            for (k = lo; k <= hi; ++k) {
                const double tap = h[i + 64 - k];
                acc_re += shifted_re[k] * tap;
                acc_im += shifted_im[k] * tap;
            }
            mre[i] = acc_re;
            mim[i] = acc_im;
        }
        free(shifted_re);
        free(shifted_im);
    }
    count = dq_phase_search(mre, mim, n, 100.0, 8.0, 0.125, 64, delta, n / 8 + 2, &score, &moment_re, &moment_im, &phase);
    if (count <= 0 || 2 * count > cap) goto done;
    shift = atan2(-moment_im, -moment_re) / 4;   /* np.angle(-moment) / 4 */
    {
        double rms = 0;
        for (i = 0; i < count; ++i) {
            double corrected = fmod(delta[i] - shift + PI, 2 * PI);
            double best = 1e300, ideal_error;
            int label = 0, c;
            if (corrected < 0) corrected += 2 * PI;
            corrected -= PI;
            for (c = 0; c < 4; ++c) {
                const double ideal = (-135.0 + 90.0 * c) * PI / 180.0;
                const double e = fabs(atan2(sin(corrected - ideal), cos(corrected - ideal)));
                if (e < best) best = e, label = c;
            }
            bits[2 * i] = (uint8_t)(dibit_of[label] >> 1);
            bits[2 * i + 1] = (uint8_t)(dibit_of[label] & 1);
            ideal_error = atan2(-sin(4 * (delta[i] - shift)), -cos(4 * (delta[i] - shift))) / 4;   /* np.angle(-exp(4j x)) / 4 */
            rms += ideal_error * ideal_error;
        }
        if (info) {
            info[0] = cfo + shift * BAUD / (2 * PI);
            info[1] = score;
            info[2] = shift;
            info[3] = sqrt(rms / count) * 180 / PI;
        }
    }
    result = 2 * count;
done:
    free(power);
    free(sre);
    free(mre);
    free(mim);
    free(delta);
    return result;
}

/* ---- the bits -> identities and RTCM3 packets (dqpsk_rtcm.decode_bits) ------------------------------------ */


static uint32_t crc24q(const uint8_t* data, int size) {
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

static int popcount6(unsigned value) {
    int count = 0;
    while (value) value &= value - 1, ++count;
    return count;
}

/* the PICH: 120 received bits (8 x 15, read down the columns) -> 60 decoded bits, K=6 hard-decision Viterbi */
static void decode_pich(const uint8_t* rx, DqIdentity* id) {
    uint8_t pairs[60][2], paths[60][32], predecessors[60][32], decoded[60];
    int cost[32], next[32], step, state, bit, i, row, col;
    unsigned crc = 0x3F, received = 0;
    int digits_ok = 1, reserve_zero = 1;
    for (i = 0; i < 120; ++i) {   /* rx.reshape(8, 15).T.reshape(60, 2) */
        row = i / 15;
        col = i % 15;
        pairs[(col * 8 + row) / 2][(col * 8 + row) % 2] = rx[i];
    }
    for (state = 0; state < 32; ++state) cost[state] = 1000;
    cost[0] = 0;
    for (step = 0; step < 60; ++step) {
        for (state = 0; state < 32; ++state) next[state] = 1000;
        for (state = 0; state < 32; ++state)
            for (bit = 0; bit < 2; ++bit) {
                const unsigned reg = ((unsigned)state << 1) | (unsigned)bit;
                const int nxt = (int)(reg & 31);
                const int e0 = popcount6(reg & 0x2B) & 1, e1 = popcount6(reg & 0x3D) & 1;
                const int candidate = cost[state] + (e0 != pairs[step][0]) + (e1 != pairs[step][1]);
                if (candidate < next[nxt]) {
                    next[nxt] = candidate;
                    paths[step][nxt] = (uint8_t)bit;
                    predecessors[step][nxt] = (uint8_t)state;
                }
            }
        memcpy(cost, next, sizeof cost);
    }
    memset(decoded, 0, sizeof decoded);
    state = 0;
    for (step = 59; step >= 0; --step) {
        decoded[step] = paths[step][state];
        state = predecessors[step][state];
    }
    for (i = 0; i < 48; ++i) {
        const unsigned feedback = ((crc >> 5) & 1u) ^ decoded[i];
        crc = ((crc << 1) & 63u) ^ (feedback ? 3u : 0u);
    }
    for (i = 48; i < 54; ++i) received = (received << 1) | decoded[i];
    for (i = 0; i < 9; ++i) {
        const int digit = decoded[4 * i] << 3 | decoded[4 * i + 1] << 2 | decoded[4 * i + 2] << 1 | decoded[4 * i + 3];
        if (digit > 9) digits_ok = 0;
        id->csm[i] = (char)('0' + digit);
    }
    id->csm[9] = 0;
    for (i = 54; i < 60; ++i)
        if (decoded[i]) reserve_zero = 0;
    id->viterbi_errors = cost[0];
    id->crc6_ok = crc == received;
    id->validated = cost[0] == 0 && id->crc6_ok && digits_ok && reserve_zero;
    if (!id->validated) id->csm[0] = 0;
}

/* RtcmStream.feed on one buffer: the packets (concatenated) and the CRC failures */
static int rtcm_frames(const uint8_t* data, int size, uint8_t* out, int out_cap, int* sizes, int max_packets,
                       int* packets, int* failures) {
    int at = 0, used = 0;
    while (at < size) {
        int length;
        while (at < size && data[at] != 0xD3) ++at;
        if (at >= size || size - at < 3) break;
        if (data[at + 1] & 0xFC) {
            ++at;
            continue;
        }
        length = ((data[at + 1] & 3) << 8 | data[at + 2]) + 6;
        if (size - at < length) break;
        {
            const uint32_t crc = (uint32_t)data[at + length - 3] << 16 | (uint32_t)data[at + length - 2] << 8 | data[at + length - 1];
            if (crc24q(data + at, length - 3) != crc) {
                ++*failures;
                ++at;
                continue;
            }
        }
        if (*packets >= max_packets || used + length > out_cap) return -1;
        memcpy(out + used, data + at, (size_t)length);
        sizes[(*packets)++] = length;
        used += length;
        at += length;
    }
    return used;
}

static int find_sync(const uint8_t* bits, int n, uint32_t word, int width, int from) {
    int pos, k;
    for (pos = from; pos + width <= n; ++pos) {
        for (k = 0; k < width; ++k)
            if (bits[pos + k] != ((word >> (width - 1 - k)) & 1u)) break;
        if (k == width) return pos;
    }
    return -1;
}

/* ids/max_ids: the PICH identities; packets (bytes) / sizes: the RTCM3 packets of every sync.
 * Returns the packet bytes, or -1 when a buffer is too small; *identities, *packet_count and *failures are filled. */
DQC_EXPORT int dqc_decode_bits(const uint8_t* bits, int n, DqIdentity* ids, int max_ids, int* identities,
                               uint8_t* packets, int packet_cap, int* sizes, int max_packets, int* packet_count,
                               int* failures) {
    static uint8_t pn9[511];
    static int pn9_ready;
    int pos, total = 0, sync_at[4096], syncs = 0, i, k;
    *identities = *packet_count = *failures = 0;
    if (!pn9_ready) {
        for (i = 0; i < 9; ++i) pn9[i] = 1;
        for (i = 9; i < 511; ++i) pn9[i] = pn9[i - 9] ^ pn9[i - 5];
        pn9_ready = 1;
    }
    for (pos = find_sync(bits, n, 0x2F94D06Bu, 32, 0); pos >= 0; pos = find_sync(bits, n, 0x2F94D06Bu, 32, pos + 1))
        if (pos + 192 <= n) {
            if (*identities >= max_ids) return -1;
            memset(&ids[*identities], 0, sizeof(DqIdentity));
            decode_pich(bits + pos + 72, &ids[*identities]);
            ids[*identities].sync_bit_offset = pos;
            ++*identities;
        }
    for (pos = find_sync(bits, n, 0x1E56Fu, 20, 0); pos >= 0 && syncs < 4096; pos = find_sync(bits, n, 0x1E56Fu, 20, pos + 1))
        sync_at[syncs++] = pos;
    for (i = 0; i < syncs; ++i) {
        const int start = sync_at[i] + 40, end = i + 1 < syncs ? sync_at[i + 1] : n;
        int length = end - start, bytes, used;
        uint8_t* payload;
        if (start >= n || length <= 0) continue;
        bytes = length / 8;
        if (bytes == 0) continue;
        payload = (uint8_t*)calloc((size_t)bytes, 1);
        if (!payload) return -1;
        for (k = 0; k < bytes * 8; ++k)
            payload[k >> 3] |= (uint8_t)((bits[start + k] ^ pn9[(231 + k) % 511]) << (7 - (k & 7)));
        used = rtcm_frames(payload, bytes, packets + total, packet_cap - total, sizes, max_packets, packet_count, failures);
        free(payload);
        if (used < 0) return -1;
        total += used;
    }
    return total;
}

/* ---- the burst gate (dqpsk_rtcm.BurstReceiver) ------------------------------------------------------------ */

#define BLOCK 768
#define MAX_BURST_BLOCKS 500
#define MAX_IDS 512


struct DqReceiver {
    DqBurstFn on_burst;
    DqActivityFn on_activity;
    void* context;
    long long sample_offset;
    float* pending;                /* interleaved I, Q */
    int pending_count, pending_cap;
    double zi[6];
    float previous[2];
    int previous_is_zero;
    float* burst;                  /* the burst's samples, history included */
    int burst_count, burst_cap, in_burst;
    int quiet;
    float history[2 * BLOCK * 2];
    int history_blocks;
};

static const double BURST_SOS[3][6] = {
    {4.449776542292469e-05, 8.899553084584939e-05, 4.449776542292469e-05, 1.0, -0.7416505462720353, 0.0},
    {1.0, 2.0, 1.0, 1.0, -1.549895172248936, 0.6196361616035592},
    {1.0, 1.0, 0.0, 1.0, -1.7563325509522567, 0.8353626504920894},
};

void dq_sosfilt(const double* sos, int nsec, double* x, int n, double* zi);

DQC_EXPORT DqReceiver* dqr_new(DqBurstFn on_burst, DqActivityFn on_activity, void* context) {
    DqReceiver* r = (DqReceiver*)calloc(1, sizeof *r);
    if (!r) return NULL;
    r->on_burst = on_burst;
    r->on_activity = on_activity;
    r->context = context;
    r->previous_is_zero = 1;
    return r;
}

DQC_EXPORT void dqr_free(DqReceiver* r) {
    if (!r) return;
    free(r->pending);
    free(r->burst);
    free(r);
}

static void activity(DqReceiver* r, int active) {
    if (r->on_activity) r->on_activity(r->context, active);
}

/* BurstReceiver.reset(): drop a partial burst and the filter state */
DQC_EXPORT void dqr_reset(DqReceiver* r) {
    if (r->in_burst) activity(r, 0);
    r->pending_count = 0;
    memset(r->zi, 0, sizeof r->zi);
    r->previous[0] = r->previous[1] = 0;
    r->previous_is_zero = 1;
    r->burst_count = 0;
    r->in_burst = 0;
    r->history_blocks = 0;
    r->quiet = 0;
}

DQC_EXPORT void dqr_set_offset(DqReceiver* r, long long offset) { r->sample_offset = offset; }

static int burst_append(DqReceiver* r, const float* z, int samples) {
    if (r->burst_count + samples > r->burst_cap) {
        int cap = r->burst_cap ? r->burst_cap * 2 : 8 * BLOCK;
        float* grown;
        while (cap < r->burst_count + samples) cap *= 2;
        grown = (float*)realloc(r->burst, sizeof(float) * 2 * (size_t)cap);
        if (!grown) return -1;
        r->burst = grown;
        r->burst_cap = cap;
    }
    memcpy(r->burst + 2 * (size_t)r->burst_count, z, sizeof(float) * 2 * (size_t)samples);
    r->burst_count += samples;
    return 0;
}

static void finish(DqReceiver* r) {
    if (r->in_burst && r->burst_count > 0) {
        const int n = r->burst_count;
        uint8_t* bits = (uint8_t*)malloc((size_t)n / 4 + 16);
        double info[4];
        int count = bits ? dqc_demodulate(r->burst, n, bits, n / 4 + 16, info) : -1;
        if (count > 0) {
            DqIdentity* ids = (DqIdentity*)calloc(MAX_IDS, sizeof(DqIdentity));
            uint8_t* packets = (uint8_t*)malloc((size_t)count / 8 + 16);
            int* sizes = (int*)calloc((size_t)count / 48 + 4, sizeof(int));
            int identities = 0, packet_count = 0, failures = 0;
            const int total = (ids && packets && sizes)
                                  ? dqc_decode_bits(bits, count, ids, MAX_IDS, &identities, packets, count / 8 + 16, sizes,
                                                    count / 48 + 4, &packet_count, &failures)
                                  : -1;
            if (total >= 0 && r->on_burst) {
                DqBurst burst;
                burst.sample_offset = r->sample_offset;
                burst.duration_s = (double)n / FS;
                burst.bit_count = count;
                burst.bits = bits;
                burst.cfo_hz = info[0];
                burst.concentration = info[1];
                burst.phase_rms_deg = info[3];
                burst.identity_count = identities;
                burst.identities = ids;
                burst.packet_count = packet_count;
                burst.packets = packets;
                burst.packet_sizes = sizes;
                burst.crc_failures = failures;
                r->on_burst(r->context, &burst);
            }
            free(ids);
            free(packets);
            free(sizes);
        }
        free(bits);
    }
    r->burst_count = 0;
    if (r->in_burst) activity(r, 0);
    r->in_burst = 0;
    r->quiet = 0;
}

static void process_block(DqReceiver* r, const float* z) {
    double derivative[BLOCK], rms = 0, mean = 0;
    int i, active;
    r->sample_offset += BLOCK;
    /* np.angle(z * conj(np.r_[previous, z[:-1]])) * FS / (2 pi): double for the first block (previous = 0j),
     * float32 afterwards (previous is a complex64 scalar) */
    for (i = 0; i < BLOCK; ++i) {
        const float cr = i ? z[2 * (i - 1)] : r->previous[0], ci = i ? z[2 * (i - 1) + 1] : r->previous[1];
        if (r->previous_is_zero) {
            const double a = z[2 * i], b = z[2 * i + 1], c = i ? cr : 0.0, d = i ? -(double)ci : 0.0;
            derivative[i] = atan2(a * d + b * c, a * c - b * d) * FS / (2 * PI);
        } else {
            const float a = z[2 * i], b = z[2 * i + 1], c = cr, d = -ci;
            const float re = a * c - b * d, im = a * d + b * c;
            derivative[i] = (double)(atan2f(im, re) * (float)(FS / (2 * PI)));
        }
    }
    r->previous[0] = z[2 * (BLOCK - 1)];
    r->previous[1] = z[2 * (BLOCK - 1) + 1];
    r->previous_is_zero = 0;
    dq_sosfilt(&BURST_SOS[0][0], 3, derivative, BLOCK, r->zi);
    for (i = 0; i < BLOCK; ++i) mean += derivative[i];
    mean /= BLOCK;
    for (i = 0; i < BLOCK; ++i) rms += (derivative[i] - mean) * (derivative[i] - mean);
    active = sqrt(rms / BLOCK) > 200;
    if (active) {
        if (!r->in_burst) {
            const int blocks = r->history_blocks;
            r->burst_count = 0;
            r->in_burst = 1;
            if (blocks) burst_append(r, r->history + (2 - blocks) * 2 * BLOCK, blocks * BLOCK);
            activity(r, 1);
        }
        burst_append(r, z, BLOCK);
        r->quiet = 0;
    } else if (r->in_burst) {
        burst_append(r, z, BLOCK);
        if (++r->quiet >= 2) finish(r);
    }
    /* self.history = (self.history + [z])[-2:] */
    memmove(r->history, r->history + 2 * BLOCK, sizeof(float) * 2 * BLOCK);
    memcpy(r->history + 2 * BLOCK, z, sizeof(float) * 2 * BLOCK);
    if (r->history_blocks < 2) ++r->history_blocks;
    if (r->in_burst && r->burst_count >= MAX_BURST_BLOCKS * BLOCK) finish(r);   /* finite 10 s acquisition */
}

DQC_EXPORT int dqr_feed(DqReceiver* r, const float* iq, int n) {
    int taken = 0;
    if (r->pending_count + n > r->pending_cap) {
        int cap = r->pending_cap ? r->pending_cap : 4 * BLOCK;
        float* grown;
        while (cap < r->pending_count + n) cap *= 2;
        grown = (float*)realloc(r->pending, sizeof(float) * 2 * (size_t)cap);
        if (!grown) return -1;
        r->pending = grown;
        r->pending_cap = cap;
    }
    memcpy(r->pending + 2 * (size_t)r->pending_count, iq, sizeof(float) * 2 * (size_t)n);
    r->pending_count += n;
    while (r->pending_count - taken >= BLOCK) {
        process_block(r, r->pending + 2 * (size_t)taken);
        taken += BLOCK;
    }
    if (taken) {
        memmove(r->pending, r->pending + 2 * (size_t)taken, sizeof(float) * 2 * (size_t)(r->pending_count - taken));
        r->pending_count -= taken;
    }
    return 0;
}

/* BurstReceiver.close(): finish what is open */
DQC_EXPORT void dqr_close(DqReceiver* r) { finish(r); }
