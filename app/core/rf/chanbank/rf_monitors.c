/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The RF program's monitors on the corrected wideband stream, after every batch as FrontEndBlock._feed_taps
 * calls them: the GUI spectrum (core/rf/spectrum.py), the unknown-signal marks (core/rf/unknown_signals.py with
 * core/rf/channel_energy.py) and the receiver's frequency error with its automatic correction
 * (core/rf/freq_error.py). Their status texts are written as json.dumps writes them (py_float.c). The FFTs are
 * FFTW's (the Python code uses NumPy's): the numbers agree within float rounding, which
 * tests/test_rf_monitors_native.py checks against the Python functions. */
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include "rf_monitors.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "py_float.h"

#define PI 3.14159265358979323846

/* ---- text ----------------------------------------------------------------------------------------------------- */

typedef struct {
    char *data;
    size_t size, capacity;
} Out;

static void out_put(Out *o, const char *s, size_t n) {
    if (o->size + n + 1 > o->capacity) {
        size_t capacity = o->capacity ? o->capacity : 4096;
        char *grown;
        while (capacity < o->size + n + 1) capacity *= 2;
        if (!(grown = (char *)realloc(o->data, capacity))) return;
        o->data = grown, o->capacity = capacity;
    }
    memcpy(o->data + o->size, s, n);
    o->size += n;
    o->data[o->size] = 0;
}

static void out_text(Out *o, const char *s) { out_put(o, s, strlen(s)); }

static void out_float(Out *o, double x) {
    char text[64];
    out_put(o, text, (size_t)pf_json(x, text, sizeof text));
}

static void out_int(Out *o, long long x) {
    char text[32];
    out_put(o, text, (size_t)snprintf(text, sizeof text, "%lld", x));
}

/* ---- float16 and base64 (spectrum.encode: db.astype("<f2"), base64) ------------------------------------------- */

uint16_t mon_half(float value) {   /* numpy's float32 -> float16: round to nearest even */
    uint32_t f;
    uint32_t sign, exponent, mantissa;
    memcpy(&f, &value, 4);
    sign = (f >> 16) & 0x8000u;
    exponent = (f >> 23) & 0xffu;
    mantissa = f & 0x7fffffu;
    if (exponent == 0xff) return (uint16_t)(sign | 0x7c00u | (mantissa ? 0x200u | (mantissa >> 13) : 0));
    if (exponent > 142) return (uint16_t)(sign | 0x7c00u);   /* overflow: inf */
    if (exponent < 113) {                                     /* subnormal half or zero */
        uint32_t shift, half, rest, halfway;
        if (exponent < 102) return (uint16_t)sign;
        mantissa |= 0x800000u;
        shift = 126 - exponent;
        half = mantissa >> shift;
        rest = mantissa & ((1u << shift) - 1);
        halfway = 1u << (shift - 1);
        if (rest > halfway || (rest == halfway && (half & 1))) ++half;
        return (uint16_t)(sign | half);
    }
    {
        uint32_t half = ((exponent - 112) << 10) | (mantissa >> 13);
        const uint32_t rest = mantissa & 0x1fffu;
        if (rest > 0x1000u || (rest == 0x1000u && (half & 1))) ++half;   /* may carry into the exponent: fine */
        return (uint16_t)(sign | half);
    }
}

static void out_base64(Out *o, const uint8_t *data, size_t n) {
    static const char table[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t i;
    char quad[4];
    for (i = 0; i + 2 < n; i += 3) {
        const uint32_t v = (uint32_t)data[i] << 16 | (uint32_t)data[i + 1] << 8 | data[i + 2];
        quad[0] = table[v >> 18], quad[1] = table[(v >> 12) & 63], quad[2] = table[(v >> 6) & 63], quad[3] = table[v & 63];
        out_put(o, quad, 4);
    }
    if (i < n) {
        const uint32_t v = (uint32_t)data[i] << 16 | (i + 1 < n ? (uint32_t)data[i + 1] << 8 : 0);
        quad[0] = table[v >> 18], quad[1] = table[(v >> 12) & 63];
        quad[2] = i + 1 < n ? table[(v >> 6) & 63] : '=';
        quad[3] = '=';
        out_put(o, quad, 4);
    }
}

/* ---- spectrum.measure ------------------------------------------------------------------------------------------ */

int mon_spectrum_measure(Monitors *m, const float *samples, int n, float *db) {
    const int size = MON_FFT_SIZE;
    int segments = n / size, s, k;
    double window_sum = 0.0;
    if (segments > MON_MAX_SEGMENTS) segments = MON_MAX_SEGMENTS;
    if (!segments) return 0;
    for (k = 0; k < size; ++k) window_sum += m->window[k];
    for (k = 0; k < size; ++k) m->power[k] = 0.0f;
    for (s = 0; s < segments; ++s) {
        const float *block = samples + 2 * (size_t)(n - (segments - s) * size);
        for (k = 0; k < size; ++k) {
            m->fft_in[k][0] = block[2 * k] * m->window[k];
            m->fft_in[k][1] = block[2 * k + 1] * m->window[k];
        }
        fftwf_execute(m->plan);
        for (k = 0; k < size; ++k) {
            const float re = m->fft_out[k][0], im = m->fft_out[k][1];
            m->power[k] += re * re + im * im;
        }
    }
    {
        const float scale = (float)(window_sum * window_sum);   /* float(np.sum(window)) ** 2 */
        for (k = 0; k < size; ++k) {
            float p = m->power[k] / (float)segments / scale;
            if (p < 1e-20f) p = 1e-20f;
            db[(k + size / 2) % size] = 10.0f * log10f(p);      /* fftshift */
        }
    }
    return 1;
}

/* ---- channel_energy -------------------------------------------------------------------------------------------- */

static void channel_powers(const float *db, int size, double rate, int count, double spacing, const double *offsets, double *out) {
    const double bin_hz = rate / size;
    int half = (int)nearbyint(2400.0 / bin_hz), i, k;
    if (half < 1) half = 1;
    for (i = 0; i < count; ++i) {
        const double offset = offsets ? offsets[i] : (double)(i - count / 2) * spacing;
        const int centre = size / 2 + (int)nearbyint(offset / bin_hz);
        const int lo = centre - half > 0 ? centre - half : 0, hi = centre + half + 1 < size ? centre + half + 1 : size;
        double sum = 0.0;
        if (hi <= lo) {
            out[i] = -INFINITY;
            continue;
        }
        for (k = lo; k < hi; ++k) sum += pow(10.0, (double)db[k] / 10);
        out[i] = 10 * log10(sum / (hi - lo));
    }
}

static int compare_double(const void *a, const void *b) {
    const double x = *(const double *)a, y = *(const double *)b;
    return x < y ? -1 : x > y;
}

static double median(const double *values, int n, double *scratch) {
    if (!n) return 0.0;
    memcpy(scratch, values, (size_t)n * sizeof(double));
    qsort(scratch, (size_t)n, sizeof(double), compare_double);
    return n % 2 ? scratch[n / 2] : (scratch[n / 2 - 1] + scratch[n / 2]) / 2.0;
}

/* loud_channels: the mask and the noise floor */
static double loud_channels(const double *powers, int n, unsigned char *loud, double *scratch) {
    const double floor = median(powers, n, scratch);
    int i, k;
    for (i = 0; i < n; ++i) loud[i] = powers[i] > floor + 8.0;
    for (i = 0; i < n; ++i) {
        double top = -INFINITY;
        if (!loud[i]) continue;
        for (k = i - 2 < 0 ? 0 : i - 2; k < n && k <= i + 2; ++k) top = powers[k] > top ? powers[k] : top;
        if (powers[i] < top - 10.0) loud[i] = 0;
    }
    return floor;
}

/* ---- unknown signals ------------------------------------------------------------------------------------------- */

static void unknown_signals(Monitors *m, const float *db, double now) {
    const int n = m->num_channels;
    int i, changed = 0;
    double floor;
    Out o = {0};
    channel_powers(db, MON_FFT_SIZE, m->rate, n, m->spacing, m->sparse ? m->channel_offsets : NULL, m->powers);
    floor = loud_channels(m->powers, n, m->loud, m->scratch);
    for (i = 0; i < n; ++i) {
        const int excluded = now - m->last_detect[i] <= 1.0;   /* SYNC_RECENT_SEC */
        if (excluded) m->loud[i] = 0;
        m->above[i] = m->loud[i] ? m->above[i] + 1 : 0;
    }
    for (i = 0; i < n; ++i)
        if (m->above[i] >= 3) m->has_last_loud[i] = 1, m->last_loud[i] = now;   /* ON_FRAMES */
    for (i = 0; i < n; ++i)
        if (m->loud[i] && m->has_last_loud[i]) m->last_loud[i] = now;
    for (i = 0; i < n; ++i)
        if (m->has_last_loud[i] && (now - m->last_detect[i] <= 1.0 || now - m->last_loud[i] > 0.5)) m->has_last_loud[i] = 0;
    for (i = 0; i < n; ++i) {
        const double value = m->has_last_loud[i] ? pf_round(m->powers[i] - floor, 1) : NAN;
        if (m->has_last_loud[i] != m->sent_has[i] || (m->has_last_loud[i] && value != m->sent_value[i])) changed = 1;
        m->marked[i] = value;
    }
    if (!changed && m->unknown_sent && now - m->unknown_sent_at < 1.0) return;   /* PUBLISH_SECONDS */
    out_text(&o, "{\"unknown_signals\":{");
    for (i = 0; i < n; ++i) {
        m->sent_has[i] = m->has_last_loud[i];
        m->sent_value[i] = m->marked[i];
        if (!m->has_last_loud[i]) continue;
        if (o.data[o.size - 1] != '{') out_text(&o, ",");
        out_text(&o, "\"");
        out_int(&o, i + 1);
        out_text(&o, "\":");
        out_float(&o, m->marked[i]);
    }
    out_text(&o, "}}");
    m->unknown_sent = 1, m->unknown_sent_at = now;
    if (o.data && m->publish) m->publish(0, o.data, o.size, m->publish_context);
    free(o.data);
}

/* ---- the spectrum tap ------------------------------------------------------------------------------------------ */

static void spectrum_tap(Monitors *m, const float *samples, int n, double now) {
    const int keep = MON_FFT_SIZE * MON_MAX_SEGMENTS;
    m->processed += n;
    if (now < m->next_at) return;
    {   /* pending.append(samples[-keep:]) */
        const int take = n < keep ? n : keep;
        if (m->pending_count + take > m->pending_cap) {
            const int cap = m->pending_count + take;
            float *grown = (float *)realloc(m->pending, (size_t)cap * 2 * sizeof(float));
            if (!grown) return;
            m->pending = grown, m->pending_cap = cap;
        }
        memcpy(m->pending + 2 * (size_t)m->pending_count, samples + 2 * (size_t)(n - take), (size_t)take * 2 * sizeof(float));
        m->pending_count += take;
    }
    if (m->pending_count >= keep || (m->pending_count >= MON_FFT_SIZE && now >= m->next_at + 0.1)) {
        float db[MON_FFT_SIZE];
        uint8_t halves[2 * MON_FFT_SIZE];
        Out o = {0};
        int k;
        mon_spectrum_measure(m, m->pending, m->pending_count, db);
        m->pending_count = 0;
        for (k = 0; k < MON_FFT_SIZE; ++k) {
            const uint16_t h = mon_half(db[k]);
            halves[2 * k] = (uint8_t)h, halves[2 * k + 1] = (uint8_t)(h >> 8);
        }
        out_text(&o, "{\"spectrum\":{\"seq\":");
        out_int(&o, m->sequence);
        out_text(&o, ",\"center_hz\":");
        out_float(&o, m->center_hz);
        out_text(&o, ",\"rate\":");
        out_float(&o, m->rate);
        out_text(&o, ",\"bins\":\"");
        out_base64(&o, halves, sizeof halves);
        out_text(&o, "\"");
        if (m->squelch_db && !isnan(*m->squelch_db)) {
            out_text(&o, ",\"squelch_db\":");
            out_float(&o, *m->squelch_db);
        }
        out_text(&o, ",\"count\":");
        out_int(&o, m->processed);
        out_text(&o, ",\"t\":");
        out_float(&o, now);
        if (m->overflows) {
            out_text(&o, ",\"ovf\":");
            out_int(&o, m->overflows(m->overflows_context));
        }
        out_text(&o, "}}");
        if (o.data && m->publish) m->publish(0, o.data, o.size, m->publish_context);
        free(o.data);
        if (m->unknown_on) {
            if (m->counts) m->counts(m->sync_counts, m->last_detect, m->counts_context);
            unknown_signals(m, db, now);
        }
        if (m->on_powers) {   /* the DQPSK scan's detector: the same channel powers, whether or not the marks are on */
            if (m->counts && !m->unknown_on) m->counts(m->sync_counts, m->last_detect, m->counts_context);
            channel_powers(db, MON_FFT_SIZE, m->rate, m->num_channels, m->spacing, m->sparse ? m->channel_offsets : NULL, m->scan_powers);
            m->on_powers(m->scan_powers, m->num_channels, m->last_detect, now, m->on_powers_context);
        }
        ++m->sequence;
        m->next_at = now + 0.1;   /* UPDATE_SECONDS */
    }
}

/* ---- frequency error ------------------------------------------------------------------------------------------- */

#define FE_RING (1 << 18)

/* freq_error.channel_offsets of the ring's block for count channels (raster offsets in Hz) */
static void channel_offsets(Monitors *m, const double *freqs, int count, double *out) {
    const int size = FE_RING;
    const int half = (int)(m->spacing / 2 * size / m->rate);
    int small = 1, i, k;
    double small_rate;
    while (small < 2 * half + 1) small <<= 1;
    small_rate = m->rate * small / size;
    fftwf_execute(m->fe_plan);   /* fe_in -> fe_out */
    if (small != m->small_size) {
        if (m->small_plan) fftw_destroy_plan(m->small_plan);
        fftw_free(m->small_in), fftw_free(m->small_out);
        m->small_in = (fftw_complex *)fftw_malloc(sizeof(fftw_complex) * small);
        m->small_out = (fftw_complex *)fftw_malloc(sizeof(fftw_complex) * small);
        m->small_plan = fftw_plan_dft_1d(small, m->small_in, m->small_out, FFTW_BACKWARD, FFTW_ESTIMATE);
        m->small_size = small;
    }
    for (i = 0; i < count; ++i) {
        const int centre = (int)nearbyint(freqs[i] * size / m->rate);
        const int trim = small / 20;
        double sum = 0.0;
        for (k = 0; k < small; ++k) m->small_in[k][0] = m->small_in[k][1] = 0.0;
        for (k = centre - half; k <= centre + half; ++k) {
            const int to = ((k - centre) % small + small) % small, from = ((k % size) + size) % size;
            m->small_in[to][0] = m->fe_out[from][0];
            m->small_in[to][1] = m->fe_out[from][1];
        }
        fftw_execute(m->small_plan);
        for (k = trim + 1; k < small - trim; ++k) {   /* angle(signal[1:] * conj(signal[:-1])) */
            const double ar = m->small_out[k][0], ai = m->small_out[k][1];
            const double br = m->small_out[k - 1][0], bi = m->small_out[k - 1][1];
            sum += atan2(ai * br - ar * bi, ar * br + ai * bi);
        }
        out[i] = sum / (small - 2 * trim - 1) * small_rate / (2 * PI) + centre * m->rate / size - freqs[i];
    }
}

static void fe_store(Monitors *m, const float *samples, int n) {   /* _store */
    if (n >= FE_RING) {
        memcpy(m->fe_ring, samples + 2 * (size_t)(n - FE_RING), (size_t)FE_RING * 2 * sizeof(float));
        m->fe_position = 0;
    } else {
        const int first = n < FE_RING - m->fe_position ? n : FE_RING - m->fe_position;
        memcpy(m->fe_ring + 2 * (size_t)m->fe_position, samples, (size_t)first * 2 * sizeof(float));
        memcpy(m->fe_ring, samples + 2 * (size_t)first, (size_t)(n - first) * 2 * sizeof(float));
        m->fe_position = (m->fe_position + n) % FE_RING;
    }
    m->fe_filled = m->fe_filled + n < FE_RING ? m->fe_filled + n : FE_RING;
}

typedef struct {
    double rate;
    int channel;
} Active;

static int by_rate(const void *a, const void *b) {   /* sorted(key=-rate): stable */
    const Active *x = (const Active *)a, *y = (const Active *)b;
    if (x->rate > y->rate) return -1;
    if (x->rate < y->rate) return 1;
    return x->channel - y->channel;
}

static void fe_check(Monitors *m, double now) {   /* _check */
    const double elapsed = now - m->fe_checked_at > 1e-3 ? now - m->fe_checked_at : 1e-3;
    Active active[MON_MAX_CHANNELS];
    int count = 0, i;
    if (m->counts) m->counts(m->sync_counts, m->last_detect, m->counts_context);
    for (i = 0; i < m->channels; ++i) m->rates[i] = (double)(m->sync_counts[i] - m->fe_last_counts[i]) / elapsed;
    memcpy(m->fe_last_counts, m->sync_counts, (size_t)m->channels * sizeof(long long));
    m->fe_checked_at = now;
    if (m->fe_filled < FE_RING) return;
    {
        const double detect_at = m->now(m->now_context);
        for (i = 0; i < m->channels; ++i)
            if (m->rates[i] >= 6.0 && detect_at - m->last_detect[i] <= 0.3)
                active[count].rate = m->rates[i], active[count].channel = i, ++count;
    }
    m->fe_active = count;
    if (now < m->fe_settle_until || !count) return;
    qsort(active, (size_t)count, sizeof(Active), by_rate);
    if (count > 4) count = 4;   /* MAX_CHANNELS_PER_CHECK */
    {
        double freqs[4], offsets[4];
        int used = 0, k;
        for (k = 0; k < count; ++k)
            if (active[k].channel < m->num_channels) {
                active[used] = active[k];
                freqs[used++] = m->sparse ? m->channel_offsets[active[k].channel] : (double)(active[k].channel - m->num_channels / 2) * m->spacing;
            }
        if (!used) return;
        for (k = 0; k < FE_RING; ++k) {   /* np.roll(ring, -position) */
            const int from = (k + m->fe_position) % FE_RING;
            m->fe_in[k][0] = m->fe_ring[2 * from], m->fe_in[k][1] = m->fe_ring[2 * from + 1];
        }
        channel_offsets(m, freqs, used, offsets);
        for (k = 0; k < used; ++k) {   /* tracker.add: per channel the newest SAMPLES_PER_CHANNEL */
            FeHistory *h = &m->fe_history[active[k].channel];
            if (h->count == MON_FE_SAMPLES) {
                memmove(h->at, h->at + 1, (MON_FE_SAMPLES - 1) * sizeof(double));
                memmove(h->offset, h->offset + 1, (MON_FE_SAMPLES - 1) * sizeof(double));
                --h->count;
            }
            if (!h->count && !h->seen) h->order = m->fe_order++, h->seen = 1;
            h->at[h->count] = now, h->offset[h->count] = offsets[k];
            ++h->count;
        }
    }
}

typedef struct {
    int channel, order;
    double median;
} Median;

static int by_order(const void *a, const void *b) { return ((const Median *)a)->order - ((const Median *)b)->order; }
static int by_channel(const void *a, const void *b) { return ((const Median *)a)->channel - ((const Median *)b)->channel; }

/* tracker.summary: 0 for None, else 1 with the parts */
static int fe_summary(Monitors *m, double now, double applied, Median *medians, int *count, double *estimate,
                      double *spread, int *samples) {
    double recent[MON_FE_SAMPLES], values[MON_MAX_CHANNELS], scratch[MON_MAX_CHANNELS > MON_FE_SAMPLES ? MON_MAX_CHANNELS : MON_FE_SAMPLES];
    int i, n = 0, k, top = 0;
    (void)applied;
    *samples = 0;
    for (i = 0; i < m->channels; ++i) {
        const FeHistory *h = &m->fe_history[i];
        int r = 0;
        if (!h->seen) continue;
        for (k = 0; k < h->count; ++k)
            if (now - h->at[k] <= 1800.0) recent[r++] = h->offset[k];
        if (r >= 3) {
            medians[n].channel = i, medians[n].order = h->order, medians[n].median = median(recent, r, scratch);
            ++n;
            *samples += r;
        }
    }
    if (!n) return 0;
    qsort(medians, (size_t)n, sizeof(Median), by_order);   /* the dict's order (first estimate) */
    for (i = 0; i < n; ++i) values[i] = medians[i].median;
    *estimate = median(values, n, scratch);
    {
        double lo = values[0], hi = values[0];
        for (i = 1; i < n; ++i) lo = values[i] < lo ? values[i] : lo, hi = values[i] > hi ? values[i] : hi;
        *spread = hi - lo;
    }
    (void)top;
    *count = n;
    return 1;
}

static void fe_publish(Monitors *m, double now) {
    Median medians[MON_MAX_CHANNELS];
    double estimate = 0, spread = 0;
    int count = 0, samples = 0, i;
    Out o = {0};
    if (m->fe_auto) {   /* _maybe_retune */
        if (fe_summary(m, now, m->fe_applied, medians, &count, &estimate, &spread, &samples) && count >= 3 && spread <= 80.0) {
            const double suggested = nearbyint(m->fe_applied + estimate);
            const double error = suggested - m->fe_applied;
            int go = 1;
            if (fabs(error) < 30.0 || now - m->fe_last_change_at < 180.0) {
                m->fe_has_waiting = 0;
                go = 0;
            } else {
                if (!m->fe_has_waiting) m->fe_has_waiting = 1, m->fe_waiting_since = now;
                if (now < m->fe_retry_after) go = 0;
                else if (m->fe_active > 1 && now - m->fe_waiting_since < 600.0) go = 0;
            }
            if (go) {
                const double step = error < -1500.0 ? -1500.0 : error > 1500.0 ? 1500.0 : error;
                double target = nearbyint(m->fe_applied + step);
                target = target < -20000.0 ? -20000.0 : target > 20000.0 ? 20000.0 : target;
                if (target != m->fe_applied) {
                    const double before = m->fe_applied;
                    if (m->retune && m->retune(target, m->retune_context) == 0) {
                        const double done = m->now(m->now_context);
                        FeHistory *h;
                        m->fe_applied = target, m->fe_last_change_at = done, ++m->fe_corrections;
                        m->fe_has_waiting = 0, m->fe_retry_after = 0.0;
                        for (i = 0; i < m->channels; ++i)   /* tracker.shift */
                            for (h = &m->fe_history[i]; h; h = NULL) {
                                int k;
                                for (k = 0; k < h->count; ++k) h->offset[k] -= target - before;
                            }
                        m->fe_filled = 0;
                        m->fe_settle_until = done + 1.0;
                        printf("Automatic frequency correction: %+.0f -> %+.0f Hz\n", before, target);
                        fflush(stdout);
                    } else {
                        m->fe_retry_after = m->now(m->now_context) + 15.0;
                        printf("Automatic frequency correction failed\n");
                        fflush(stdout);
                    }
                }
            }
        } else
            m->fe_has_waiting = 0;
    }
    if (!fe_summary(m, now, m->fe_applied, medians, &count, &estimate, &spread, &samples)) return;
    out_text(&o, "{\"freq_error\":{\"estimate_hz\":");
    out_float(&o, pf_round(estimate, 1));
    out_text(&o, ",\"applied_hz\":");
    out_float(&o, m->fe_applied);
    out_text(&o, ",\"suggested_hz\":");
    out_int(&o, (long long)nearbyint(m->fe_applied + estimate));
    out_text(&o, ",\"channels\":");
    out_int(&o, count);
    out_text(&o, ",\"samples\":");
    out_int(&o, samples);
    out_text(&o, ",\"spread_hz\":");
    out_float(&o, pf_round(spread, 1));
    out_text(&o, ",\"per_channel\":{");
    qsort(medians, (size_t)count, sizeof(Median), by_channel);
    for (i = 0; i < count; ++i) {
        if (i) out_text(&o, ",");
        out_text(&o, "\"");
        out_int(&o, medians[i].channel + 1);
        out_text(&o, "\":");
        out_float(&o, pf_round(medians[i].median, 1));
    }
    out_text(&o, "},\"auto\":");
    out_text(&o, m->fe_auto ? "true" : "false");
    out_text(&o, ",\"corrections\":");
    out_int(&o, m->fe_corrections);
    out_text(&o, "}}");
    if (o.data && m->publish) m->publish(0, o.data, o.size, m->publish_context);
    free(o.data);
}

static void freq_error(Monitors *m, const float *samples, int n, double now) {   /* FrequencyErrorMonitor.work */
    fe_store(m, samples, n);
    if (now - m->fe_checked_at >= 1.0) fe_check(m, now);
    if (now - m->fe_published_at >= 5.0) {
        m->fe_published_at = now;
        fe_publish(m, now);
    }
}

/* ---- API ------------------------------------------------------------------------------------------------------- */

int mon_init(Monitors *m, int channels, int num_channels, double rate, double spacing, double center_hz,
             double applied_hz, int fe_auto, double now) {
    int k;
    if (channels > MON_MAX_CHANNELS) return -1;
    m->channels = channels, m->num_channels = num_channels;
    m->rate = rate, m->spacing = spacing, m->center_hz = center_hz;
    for (k = 0; k < MON_FFT_SIZE; ++k)   /* np.blackman(4096).astype(float32) */
        m->window[k] = (float)(0.42 - 0.5 * cos(2.0 * PI * k / (MON_FFT_SIZE - 1)) +
                               0.08 * cos(4.0 * PI * k / (MON_FFT_SIZE - 1)));
    m->fft_in = (fftwf_complex *)fftwf_malloc(sizeof(fftwf_complex) * MON_FFT_SIZE);
    m->fft_out = (fftwf_complex *)fftwf_malloc(sizeof(fftwf_complex) * MON_FFT_SIZE);
    m->plan = fftwf_plan_dft_1d(MON_FFT_SIZE, m->fft_in, m->fft_out, FFTW_FORWARD, FFTW_ESTIMATE);
    m->fe_ring = (float *)calloc((size_t)FE_RING * 2, sizeof(float));
    m->fe_in = (fftwf_complex *)fftwf_malloc(sizeof(fftwf_complex) * FE_RING);
    m->fe_out = (fftwf_complex *)fftwf_malloc(sizeof(fftwf_complex) * FE_RING);
    m->fe_plan = fftwf_plan_dft_1d(FE_RING, m->fe_in, m->fe_out, FFTW_FORWARD, FFTW_ESTIMATE);
    m->fe_applied = applied_hz, m->fe_auto = fe_auto;
    m->fe_checked_at = m->fe_published_at = m->fe_last_change_at = now;
    return m->plan && m->fe_plan && m->fe_ring ? 0 : -1;
}

void mon_switch_band(Monitors *m, int num_channels, double center_hz, double applied_hz, double now) {
    m->num_channels = num_channels;
    m->sparse = 0;
    m->center_hz = center_hz;
    memset(m->fe_history, 0, sizeof m->fe_history);   /* estimates are per raster slot */
    m->fe_order = 0;
    m->fe_applied = applied_hz;
    m->fe_last_change_at = now;
    m->fe_filled = 0;
    m->fe_settle_until = now + 1.0;   /* RETUNE_SETTLE_SECONDS */
    memset(m->above, 0, sizeof m->above);   /* UnknownSignalTracker.reset (what was last sent stays) */
    memset(m->has_last_loud, 0, sizeof m->has_last_loud);
}

void mon_destroy(Monitors *m) {
    if(!m)return;
    if(m->plan)fftwf_destroy_plan(m->plan);
    if(m->fe_plan)fftwf_destroy_plan(m->fe_plan);
    if(m->small_plan)fftw_destroy_plan(m->small_plan);
    fftwf_free(m->fft_in);fftwf_free(m->fft_out);fftwf_free(m->fe_in);fftwf_free(m->fe_out);
    fftw_free(m->small_in);fftw_free(m->small_out);free(m->fe_ring);
    free(m);
}

void mon_feed(Monitors *m, const float *corrected, int n, double now) {
    if (n <= 0) return;
    if (m->spectrum_on) spectrum_tap(m, corrected, n, now);
    if (m->freq_error_on) freq_error(m, corrected, n, now);
}

/* ---- test entry points (tests/test_rf_monitors_native.py) -------------------------------------------------------- */

static Monitors *test_monitors(double rate, double spacing, int num_channels) {
    static Monitors *m;
    if (!m) {
        m = (Monitors *)calloc(1, sizeof(Monitors));
        if (!m || mon_init(m, num_channels, num_channels, rate, spacing, 0.0, 0.0, 0, 0.0)) return NULL;
    }
    m->rate = rate, m->spacing = spacing, m->num_channels = m->channels = num_channels;
    return m;
}

MON_EXPORT int mon_test_spectrum(const float *samples, int n, float *db) {
    Monitors *m = test_monitors(800000.0, 6250.0, 97);
    return m ? mon_spectrum_measure(m, samples, n, db) : -1;
}

MON_EXPORT void mon_test_channel_powers(const float *db, double rate, int count, double spacing, double *out) {
    channel_powers(db, MON_FFT_SIZE, rate, count, spacing, NULL, out);
}

/* freq_error.channel_offsets on a block of 2^18 samples */
MON_EXPORT int mon_test_offsets(const float *block, double rate, double spacing, const double *freqs, int count,
                                double *out) {
    Monitors *m = test_monitors(rate, spacing, 97);
    int k;
    if (!m) return -1;
    for (k = 0; k < FE_RING; ++k) m->fe_in[k][0] = block[2 * k], m->fe_in[k][1] = block[2 * k + 1];
    channel_offsets(m, freqs, count, out);
    return 0;
}

/* attach_unknown_signals' on_spectrum: one frame's db (MON_FFT_SIZE), the sync times, now; the text it publishes
 * (empty when none) into out */
static char *g_text;
static size_t g_size;
static void test_publish(int channel, const char *json, size_t size, void *context) {
    (void)channel, (void)context;
    free(g_text);
    g_text = (char *)malloc(size + 1);
    memcpy(g_text, json, size);
    g_text[size] = 0;
    g_size = size;
}

MON_EXPORT int mon_test_unknown(int reset, const float *db, double rate, int num_channels, double spacing,
                                const double *last_detect, double now, char *out, int capacity) {
    Monitors *m = test_monitors(rate, spacing, num_channels);
    if (!m) return -1;
    if (reset) {
        memset(m->above, 0, sizeof m->above);
        memset(m->has_last_loud, 0, sizeof m->has_last_loud);
        memset(m->sent_has, 0, sizeof m->sent_has);
        m->unknown_sent = 0;
    }
    memcpy(m->last_detect, last_detect, (size_t)num_channels * sizeof(double));
    m->publish = test_publish;
    free(g_text);
    g_text = NULL, g_size = 0;
    unknown_signals(m, db, now);
    out[0] = 0;
    if (g_text && (int)g_size < capacity) memcpy(out, g_text, g_size + 1);
    return (int)g_size;
}
