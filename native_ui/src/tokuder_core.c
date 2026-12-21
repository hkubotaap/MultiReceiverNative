/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 *
 * Based on tokuder-neurodec (https://github.com/tallcat4/tokuder-neurodec, commit fcd92e9, GPL-3.0-or-later,
 * Copyright (C) the tokuder-neurodec authors). Modified in 2026 for MultiReceiverNative:
 *   C reimplementation of the causal model (inference without PyTorch).
 * Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
 */
/* The TOKUDER neural decoder in C (see tokuder_core.h). The architecture is tokuder-neurodec's causal model:
 *
 *   frame bits [48] -> read (48-1024-256) + burst embedding -> 6 x SpectralBlock(256) -> (1 frame look-ahead)
 *   -> norm -> mel [80], log F0, voicing, aperiodicity [5]
 *   mel -> bridge conv (80 -> 56, k5) -> transposed conv x2 (to 80-sample steps) -> input conv (56 -> 192, k7)
 *   + exc_proj(harmonic-plus-noise excitation spectra) -> norm -> 6 x SpectralBlock(192) -> norm
 *   -> log magnitude / phase [257] -> iSTFT (512, hop 80) overlap-add.
 *
 * SpectralBlock: x + scale * project(GELU(expand(LayerNorm(depthwise causal conv k7 (x))))).
 * Everything is causal, so each layer keeps its last 6 inputs and a frame costs the same however long the call is. */
#include "tokuder_core.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FRAME 160
#define HOP 80
#define NFFT 512
#define BINS 257
#define NBITS 48
#define FW 256
#define FE 768
#define GW 192
#define GE 576
#define NBLOCKS 6
#define MELS 80
#define COND 56
#define APB 5
#define FEATS 771
#define HARM 40
#define KSZ 7
#define TWO_PI 6.283185307179586

typedef struct {
    int width, expand;
    float *scale, *tw, *tb, *nw, *nb, *ew, *eb, *pw, *pb;   /* ew [in][out], pw [in][out] (transposed) */
} Block;

struct TkModel {
    float* arena;
    float *burst, *read0_w, *read0_b, *read2_w, *read2_b;
    Block fblocks[NBLOCKS];
    float *fnorm_w, *fnorm_b, *aux_w, *aux_b, *f0_w, *f0_b;
    float *bridge_w, *bridge_b;                  /* [5][80][56] */
    float *up_w, *up_b;                           /* [56][6] */
    float *in_w, *in_b;                           /* [7*56][192] */
    float *exc_w, *exc_b;                         /* [771][192] */
    float *inorm_w, *inorm_b;
    Block gblocks[NBLOCKS];
    float *onorm_w, *onorm_b, *spec_w, *spec_b;   /* spec_w [192][514] */
    float window[NFFT];
    double twiddle_re[NFFT / 2], twiddle_im[NFFT / 2];
    int bitrev[NFFT];
};

/* ---- loading ----------------------------------------------------------------------------------------------- */

typedef struct {
    FILE* file;
    float* next;
    int ok;
} Loader;

static float* take(Loader* l, size_t expected, int keep) {
    unsigned int count = 0;
    float* dst = l->next;
    if (!l->ok) return NULL;
    if (fread(&count, 4, 1, l->file) != 1 || count != expected) return l->ok = 0, NULL;
    if (fread(dst, 4, expected, l->file) != expected) return l->ok = 0, NULL;
    if (keep) l->next += expected;
    return dst;
}

/* the next tensor, as stored [out][in], kept as [in][out] */
static float* take_transposed(Loader* l, int out, int in) {
    float* raw = take(l, (size_t)out * in, 0);
    float* dst = l->next;
    int o, i;
    if (!raw) return NULL;
    /* raw sits at l->next; copy it behind itself, then transpose back over it */
    memcpy(dst + (size_t)out * in, raw, sizeof(float) * (size_t)out * in);
    {
        const float* src = dst + (size_t)out * in;
        for (o = 0; o < out; ++o)
            for (i = 0; i < in; ++i) dst[(size_t)i * out + o] = src[(size_t)o * in + i];
    }
    l->next += (size_t)out * in;
    return dst;
}

static void take_block(Loader* l, Block* b, int width, int expand) {
    b->width = width;
    b->expand = expand;
    b->scale = take(l, width, 1);
    b->tw = take(l, (size_t)width * KSZ, 1);
    b->tb = take(l, width, 1);
    b->nw = take(l, width, 1);
    b->nb = take(l, width, 1);
    b->ew = take_transposed(l, expand, width);
    b->eb = take(l, expand, 1);
    b->pw = take_transposed(l, width, expand);
    b->pb = take(l, width, 1);
}

TK_EXPORT TkModel* tk_model_load(const char* path) {
    TkModel* m = (TkModel*)calloc(1, sizeof *m);
    Loader l;
    char magic[4];
    unsigned int tensors = 0;
    int i, k, c, o;
    const size_t floats = 4424081 * 2 + 4096;   /* the file's tensors, and room to transpose one in place */
    if (!m) return NULL;
    l.file = fopen(path, "rb");
    if (!l.file) return free(m), NULL;
    m->arena = (float*)malloc(sizeof(float) * floats);
    l.next = m->arena;
    l.ok = m->arena != NULL;
    if (!l.ok || fread(magic, 1, 4, l.file) != 4 || memcmp(magic, "TKW1", 4) || fread(&tensors, 4, 1, l.file) != 1 ||
        tensors != 135 - 2) {
        fclose(l.file);
        free(m->arena);
        free(m);
        return NULL;
    }
    m->burst = take(&l, 4 * FW, 1);
    m->read0_w = take_transposed(&l, 1024, NBITS);
    m->read0_b = take(&l, 1024, 1);
    m->read2_w = take_transposed(&l, FW, 1024);
    m->read2_b = take(&l, FW, 1);
    for (i = 0; i < NBLOCKS; ++i) take_block(&l, &m->fblocks[i], FW, FE);
    m->fnorm_w = take(&l, FW, 1);
    m->fnorm_b = take(&l, FW, 1);
    m->aux_w = take_transposed(&l, MELS, FW);
    m->aux_b = take(&l, MELS, 1);
    m->f0_w = take_transposed(&l, 2 + APB, FW);
    m->f0_b = take(&l, 2 + APB, 1);
    {   /* bridge [56][80][5] -> [5][80][56] */
        float* raw = take(&l, (size_t)COND * MELS * 5, 0);
        float* dst = l.next;
        if (raw) {
            memcpy(dst + (size_t)COND * MELS * 5, raw, sizeof(float) * COND * MELS * 5);
            raw = dst + (size_t)COND * MELS * 5;
            for (c = 0; c < COND; ++c)
                for (i = 0; i < MELS; ++i)
                    for (k = 0; k < 5; ++k) dst[((size_t)k * MELS + i) * COND + c] = raw[((size_t)c * MELS + i) * 5 + k];
            m->bridge_w = dst;
            l.next += (size_t)COND * MELS * 5;
        }
    }
    m->bridge_b = take(&l, COND, 1);
    m->up_w = take(&l, COND * 6, 1);
    m->up_b = take(&l, COND, 1);
    {   /* input conv [192][56][7] -> [7*56][192] */
        float* raw = take(&l, (size_t)GW * COND * KSZ, 0);
        float* dst = l.next;
        if (raw) {
            memcpy(dst + (size_t)GW * COND * KSZ, raw, sizeof(float) * GW * COND * KSZ);
            raw = dst + (size_t)GW * COND * KSZ;
            for (o = 0; o < GW; ++o)
                for (c = 0; c < COND; ++c)
                    for (k = 0; k < KSZ; ++k) dst[((size_t)k * COND + c) * GW + o] = raw[((size_t)o * COND + c) * KSZ + k];
            m->in_w = dst;
            l.next += (size_t)GW * COND * KSZ;
        }
    }
    m->in_b = take(&l, GW, 1);
    m->exc_w = take_transposed(&l, GW, FEATS);
    m->exc_b = take(&l, GW, 1);
    m->inorm_w = take(&l, GW, 1);
    m->inorm_b = take(&l, GW, 1);
    for (i = 0; i < NBLOCKS; ++i) take_block(&l, &m->gblocks[i], GW, GE);
    m->onorm_w = take(&l, GW, 1);
    m->onorm_b = take(&l, GW, 1);
    m->spec_w = take_transposed(&l, 2 * BINS, GW);
    m->spec_b = take(&l, 2 * BINS, 1);
    fclose(l.file);
    if (!l.ok) {
        free(m->arena);
        free(m);
        return NULL;
    }
    for (i = 0; i < NFFT; ++i) m->window[i] = (float)(0.5 - 0.5 * cos(TWO_PI * i / NFFT));
    for (i = 0; i < NFFT / 2; ++i) {
        m->twiddle_re[i] = cos(TWO_PI * i / NFFT);
        m->twiddle_im[i] = -sin(TWO_PI * i / NFFT);
    }
    for (i = 0; i < NFFT; ++i) {
        int r = 0, bit;
        for (bit = 0; bit < 9; ++bit)
            if (i >> bit & 1) r |= 1 << (8 - bit);
        m->bitrev[i] = r;
    }
    return m;
}

TK_EXPORT void tk_model_free(TkModel* model) {
    if (!model) return;
    free(model->arena);
    free(model);
}

/* ---- the stream -------------------------------------------------------------------------------------------- */

#define OLA 1024

struct TkStream {
    const TkModel* m;
    uint64_t rng, seed;
    int have_gauss;
    double gauss;
    const float* noise;
    int noise_count;
    /* frontend */
    long frames;
    float fhist[NBLOCKS][6 * FW];
    float hprev[FW];
    /* generator */
    float mel_hist[4][MELS];
    float cond1[COND], cond2[COND];
    float f0prev;
    double phase;
    float uphist[6][COND];
    float lastup[COND], lastfeats[FEATS];
    float ghist[NBLOCKS][6 * GW];
    float pbuf[NFFT], nbuf[NFFT];
    long hop;                 /* the next 80-sample step */
    long gframes;             /* frames the generator has run */
    long generated;           /* samples whose excitation was drawn */
    float acc[OLA], env[OLA];
    long emitted;
    /* the caller's output */
    float* out;
    int out_n, out_cap, overflow;
    /* scratch */
    float s_conv[FE], s_ln[FE], s_big[FE], s_proj[FE];   /* the widest layer: the frontend's expand (768) */
};

static uint64_t next_random(TkStream* s) {
    uint64_t x = s->rng;
    x ^= x >> 12;
    x ^= x << 25;
    x ^= x >> 27;
    s->rng = x;
    return x * 0x2545F4914F6CDD1DULL;
}

static double gaussian(TkStream* s) {
    double u1, u2, r;
    if (s->have_gauss) {
        s->have_gauss = 0;
        return s->gauss;
    }
    do u1 = (double)(next_random(s) >> 11) * (1.0 / 9007199254740992.0);
    while (u1 <= 1e-300);
    u2 = (double)(next_random(s) >> 11) * (1.0 / 9007199254740992.0);
    r = sqrt(-2.0 * log(u1));
    s->gauss = r * sin(TWO_PI * u2);
    s->have_gauss = 1;
    return r * cos(TWO_PI * u2);
}

static void reset_stream(TkStream* s) {
    uint64_t rng = s->rng;
    const TkModel* m = s->m;
    uint64_t seed = s->seed;
    const float* noise = s->noise;
    int noise_count = s->noise_count;
    memset(s, 0, sizeof *s);
    s->m = m;
    s->rng = rng ? rng : 0x9E3779B97F4A7C15ULL;
    s->seed = seed;
    s->noise = noise;
    s->noise_count = noise_count;
}

TK_EXPORT TkStream* tk_stream_new(const TkModel* model, uint64_t seed) {
    TkStream* s = (TkStream*)calloc(1, sizeof *s);
    if (!s || !model) return free(s), NULL;
    s->m = model;
    s->seed = seed;
    s->rng = seed * 0x9E3779B97F4A7C15ULL + 0x1234567ULL;
    if (!s->rng) s->rng = 1;
    return s;
}

TK_EXPORT void tk_stream_free(TkStream* stream) { free(stream); }

TK_EXPORT void tk_stream_set_noise(TkStream* stream, const float* noise, int count) {
    if (!stream) return;
    stream->noise = noise;
    stream->noise_count = count;
}

TK_EXPORT int tk_stream_frames(const TkStream* stream) { return stream ? (int)stream->frames : 0; }

/* ---- layers ------------------------------------------------------------------------------------------------ */

/* y = b + x * W, W stored [in][out] */
static void linear(const float* w, const float* b, const float* x, int in, int out, float* y) {
    int i, o;
    memcpy(y, b, sizeof(float) * (size_t)out);
    for (i = 0; i < in; ++i) {
        const float xi = x[i];
        const float* row = w + (size_t)i * out;
        for (o = 0; o < out; ++o) y[o] += xi * row[o];
    }
}

static void layer_norm(const float* x, const float* w, const float* b, int n, float* y) {
    double mean = 0, var = 0;
    float inv;
    int i;
    for (i = 0; i < n; ++i) mean += x[i];
    mean /= n;
    for (i = 0; i < n; ++i) var += (x[i] - mean) * (x[i] - mean);
    var /= n;
    inv = (float)(1.0 / sqrt(var + 1e-6));
    for (i = 0; i < n; ++i) y[i] = (float)((x[i] - mean) * inv) * w[i] + b[i];
}

static void gelu(float* x, int n) {
    int i;
    for (i = 0; i < n; ++i) x[i] = 0.5f * x[i] * (1.0f + erff(x[i] * 0.70710678118654752f));
}

/* one SpectralBlock step on x (in place); hist holds the block's last 6 inputs, oldest first */
static void block_step(TkStream* s, const Block* b, float* hist, float* x) {
    const int w = b->width, e = b->expand;
    int c, k;
    for (c = 0; c < w; ++c) {
        float acc = b->tb[c];
        for (k = 0; k < 6; ++k) acc += b->tw[c * KSZ + k] * hist[k * w + c];
        s->s_conv[c] = acc + b->tw[c * KSZ + 6] * x[c];
    }
    memmove(hist, hist + w, sizeof(float) * 5 * (size_t)w);
    memcpy(hist + 5 * w, x, sizeof(float) * (size_t)w);
    layer_norm(s->s_conv, b->nw, b->nb, w, s->s_ln);
    linear(b->ew, b->eb, s->s_ln, w, e, s->s_big);
    gelu(s->s_big, e);
    linear(b->pw, b->pb, s->s_big, e, w, s->s_proj);
    for (c = 0; c < w; ++c) x[c] += s->s_proj[c] * b->scale[c];
}

/* in-place complex FFT (forward), 512 points */
static void fft(const TkModel* m, double* re, double* im) {
    int i, len, start, j;
    for (i = 0; i < NFFT; ++i) {
        const int r = m->bitrev[i];
        if (r > i) {
            double t = re[i];
            re[i] = re[r];
            re[r] = t;
            t = im[i];
            im[i] = im[r];
            im[r] = t;
        }
    }
    for (len = 2; len <= NFFT; len <<= 1) {
        const int half = len / 2, step = NFFT / len;
        for (start = 0; start < NFFT; start += len)
            for (j = 0; j < half; ++j) {
                const double wr = m->twiddle_re[j * step], wi = m->twiddle_im[j * step];
                const int a = start + j, b = a + half;
                const double tr = re[b] * wr - im[b] * wi, ti = re[b] * wi + im[b] * wr;
                re[b] = re[a] - tr;
                im[b] = im[a] - ti;
                re[a] += tr;
                im[a] += ti;
            }
    }
}

/* ---- the hop step: excitation -> features -> generator -> iSTFT ------------------------------------------- */

static void emit(TkStream* s, long limit) {
    const long count = limit - s->emitted;
    long i;
    if (count <= 0) return;
    if (count > OLA) return;
    for (i = 0; i < count; ++i) {
        float v = s->acc[i] / (s->env[i] > 1e-11f ? s->env[i] : 1e-11f);
        if (v > 1.0f) v = 1.0f;
        if (v < -1.0f) v = -1.0f;
        if (s->out_n < s->out_cap) s->out[s->out_n++] = v;
        else s->overflow = 1;
    }
    memmove(s->acc, s->acc + count, sizeof(float) * (size_t)(OLA - count));
    memmove(s->env, s->env + count, sizeof(float) * (size_t)(OLA - count));
    memset(s->acc + OLA - count, 0, sizeof(float) * (size_t)count);
    memset(s->env + OLA - count, 0, sizeof(float) * (size_t)count);
    s->emitted = limit;
}

/* up: the transposed conv's output step (56); step 0..1 of the frame; replicate: the padded last step */
static void hop_step(TkStream* s, const float* up, float f_prev, float f_cur, const float* ap, int step, int replicate) {
    const TkModel* m = s->m;
    float feats[FEATS], h[GW];
    float spectrum[2 * BINS];
    double re[NFFT], im[NFFT];
    int i, k, c;
    if (replicate) {
        memcpy(feats, s->lastfeats, sizeof feats);
    } else {
        /* 80 samples of the harmonic and noise excitation */
        memmove(s->pbuf, s->pbuf + HOP, sizeof(float) * (NFFT - HOP));
        memmove(s->nbuf, s->nbuf + HOP, sizeof(float) * (NFFT - HOP));
        for (i = 0; i < HOP; ++i) {
            const int at = step * HOP + i;
            const float fr = (float)(at + 1) / (float)FRAME;
            const float f = f_prev * (1.0f - fr) + f_cur * fr;
            double sum = 0, previous = 0, current, cosine;
            int harmonics = 0;
            s->phase += TWO_PI * (double)f / 8000.0;
            if (s->phase >= TWO_PI) s->phase -= TWO_PI * floor(s->phase / TWO_PI);
            while (harmonics < HARM && f * (float)(harmonics + 1) < 4000.0f) ++harmonics;
            current = sin(s->phase);
            cosine = 2.0 * cos(s->phase);
            for (k = 1; k <= harmonics; ++k) {
                double next;
                sum += current;
                next = cosine * current - previous;
                previous = current;
                current = next;
            }
            s->pbuf[NFFT - HOP + i] = (float)(sum / sqrt(harmonics > 1 ? (double)harmonics : 1.0));
            if (s->noise) {
                const long index = s->generated;
                s->nbuf[NFFT - HOP + i] = index < s->noise_count ? s->noise[index] : 0.0f;
            } else {
                s->nbuf[NFFT - HOP + i] = (float)gaussian(s);
            }
            ++s->generated;
        }
        for (i = 0; i < NFFT; ++i) {
            re[i] = (double)s->pbuf[i] * m->window[i];
            im[i] = (double)s->nbuf[i] * m->window[i];
        }
        fft(m, re, im);
        for (k = 0; k < BINS; ++k) {
            const int mirror = (NFFT - k) % NFFT;
            const double ar = re[k], ai = im[k], br = re[mirror], bi = -im[mirror];
            const double pr = (ar + br) / 2, pi = (ai + bi) / 2;
            const double nr = (ai - bi) / 2, ni = -(ar - br) / 2;
            const double a = 1.0 / (1.0 + exp(-(double)ap[(k * APB) / BINS]));
            const double sr = pr * (1 - a) + nr * a * 0.5, si = pi * (1 - a) + ni * a * 0.5;
            const double angle = atan2(si, sr);
            feats[k] = (float)log(sqrt(sr * sr + si * si) + 1e-5);
            feats[BINS + k] = (float)cos(angle);
            feats[2 * BINS + k] = (float)sin(angle);
        }
        memcpy(s->lastfeats, feats, sizeof feats);
    }
    /* input conv over the last 7 up steps (6 kept + this one) */
    memcpy(h, m->in_b, sizeof h);
    for (k = 0; k < KSZ; ++k) {
        const float* source = k < 6 ? s->uphist[k] : up;
        for (c = 0; c < COND; ++c) {
            const float x = source[c];
            const float* row = m->in_w + ((size_t)k * COND + c) * GW;
            for (i = 0; i < GW; ++i) h[i] += x * row[i];
        }
    }
    memmove(s->uphist[0], s->uphist[1], sizeof(float) * 5 * COND);
    memcpy(s->uphist[5], up, sizeof(float) * COND);
    {   /* + exc_proj(feats) */
        float proj[GW];
        linear(m->exc_w, m->exc_b, feats, FEATS, GW, proj);
        for (i = 0; i < GW; ++i) h[i] += proj[i];
    }
    layer_norm(h, m->inorm_w, m->inorm_b, GW, s->s_ln);
    memcpy(h, s->s_ln, sizeof h);
    for (i = 0; i < NBLOCKS; ++i) block_step(s, &m->gblocks[i], s->ghist[i], h);
    layer_norm(h, m->onorm_w, m->onorm_b, GW, s->s_ln);
    linear(m->spec_w, m->spec_b, s->s_ln, GW, 2 * BINS, spectrum);
    /* iSTFT frame */
    for (k = 0; k < NFFT; ++k) re[k] = im[k] = 0;
    for (k = 0; k < BINS; ++k) {
        float lm = spectrum[k];
        const float phase = spectrum[BINS + k];
        double mag, xr, xi;
        if (lm < -12.0f) lm = -12.0f;
        if (lm > 4.6f) lm = 4.6f;
        mag = exp((double)lm);
        xr = mag * cos((double)phase);
        xi = mag * sin((double)phase);
        if (k == 0 || k == NFFT / 2) xi = 0;
        re[k] = xr;
        im[k] = -xi;                       /* conjugated: the forward FFT then gives the inverse */
        if (k > 0 && k < NFFT / 2) {
            re[NFFT - k] = xr;
            im[NFFT - k] = xi;
        }
    }
    fft(m, re, im);
    {
        const long frame_start = s->hop * HOP - NFFT / 2;
        for (i = 0; i < NFFT; ++i) {
            const long position = frame_start + i;
            const float w = m->window[i];
            if (position < 0) continue;
            s->acc[position - s->emitted] += (float)(re[i] / NFFT) * w;
            s->env[position - s->emitted] += w * w;
        }
        emit(s, s->hop * HOP - (NFFT / 2 - HOP));   /* frame m + 1 starts at 80m - 176: earlier samples are final */
    }
    ++s->hop;
}

/* the generator for one frame, from the frontend's heads */
static void generator_frame(TkStream* s, const float* mel, const float* head) {
    const TkModel* m = s->m;
    float cond[COND], up[COND], f0, ap[APB];
    int i, k, c, p;
    memcpy(cond, m->bridge_b, sizeof cond);
    for (k = 0; k < 5; ++k) {
        const float* x = k < 4 ? s->mel_hist[k] : mel;
        for (i = 0; i < MELS; ++i) {
            const float v = x[i];
            const float* row = m->bridge_w + ((size_t)k * MELS + i) * COND;
            for (c = 0; c < COND; ++c) cond[c] += v * row[c];
        }
    }
    memmove(s->mel_hist[0], s->mel_hist[1], sizeof(float) * 3 * MELS);
    memcpy(s->mel_hist[3], mel, sizeof(float) * MELS);
    f0 = expf(head[0]);
    if (f0 < 1.0f) f0 = 1.0f;
    for (i = 0; i < APB; ++i) ap[i] = head[2 + i];
    for (p = 0; p < 2; ++p) {
        for (c = 0; c < COND; ++c)
            up[c] = m->up_b[c] + m->up_w[c * 6 + p] * cond[c] + m->up_w[c * 6 + p + 2] * s->cond1[c] +
                    m->up_w[c * 6 + p + 4] * s->cond2[c];
        hop_step(s, up, s->gframes == 0 ? f0 : s->f0prev, f0, ap, p, 0);
        memcpy(s->lastup, up, sizeof up);
    }
    memcpy(s->cond2, s->cond1, sizeof cond);
    memcpy(s->cond1, cond, sizeof cond);
    s->f0prev = f0;
    ++s->gframes;
}

static void frontend_heads(TkStream* s, const float* h, float* mel, float* head) {
    const TkModel* m = s->m;
    float normed[FW];
    layer_norm(h, m->fnorm_w, m->fnorm_b, FW, normed);
    linear(m->aux_w, m->aux_b, normed, FW, MELS, mel);
    linear(m->f0_w, m->f0_b, normed, FW, 2 + APB, head);
}

static void frontend_frame(TkStream* s, const uint8_t* bits) {
    const TkModel* m = s->m;
    float x[NBITS], hidden[1024], h[FW], mel[MELS], head[2 + APB];
    int i;
    for (i = 0; i < NBITS; ++i) x[i] = bits[i] ? 1.0f : -1.0f;
    linear(m->read0_w, m->read0_b, x, NBITS, 1024, hidden);
    gelu(hidden, 1024);
    linear(m->read2_w, m->read2_b, hidden, 1024, FW, h);
    for (i = 0; i < FW; ++i) h[i] += m->burst[(s->frames % 4) * FW + i];
    for (i = 0; i < NBLOCKS; ++i) block_step(s, &m->fblocks[i], s->fhist[i], h);
    if (s->frames > 0) {   /* the previous frame's features read this one: one frame of look-ahead */
        frontend_heads(s, h, mel, head);
        generator_frame(s, mel, head);
    }
    memcpy(s->hprev, h, sizeof h);
    ++s->frames;
}

TK_EXPORT int tk_stream_push(TkStream* s, const uint8_t* info48, int frames, float* out, int cap) {
    int f;
    if (!s || !info48 || frames < 0) return -1;
    s->out = out;
    s->out_n = 0;
    s->out_cap = cap;
    s->overflow = 0;
    for (f = 0; f < frames; ++f) frontend_frame(s, info48 + (size_t)f * NBITS);
    return s->overflow ? -1 : s->out_n;
}

TK_EXPORT int tk_stream_flush(TkStream* s, float* out, int cap) {
    if (!s) return -1;
    s->out = out;
    s->out_n = 0;
    s->out_cap = cap;
    s->overflow = 0;
    if (s->frames > 0) {
        float mel[MELS], head[2 + APB];
        long total;
        frontend_heads(s, s->hprev, mel, head);   /* the last frame is its own look-ahead */
        generator_frame(s, mel, head);
        hop_step(s, s->lastup, s->f0prev, s->f0prev, head + 2, 0, 1);   /* the padded step the centred iSTFT has */
        total = s->frames * FRAME;
        emit(s, total);
    }
    {
        const int produced = s->out_n, over = s->overflow;
        reset_stream(s);
        return over ? -1 : produced;
    }
}

/* tests: the frontend alone. mel [frames][80] and head [frames][7] of every frame (the last one is its own look-ahead) */
TK_EXPORT int tk_debug_frontend(const TkModel* model, const uint8_t* info48, int frames, float* mel_out, float* head_out) {
    TkStream* s = tk_stream_new(model, 1);
    float x[NBITS], hidden[1024], h[FW];
    const TkModel* m = model;
    int f, i;
    if (!s) return -1;
    for (f = 0; f < frames; ++f) {
        for (i = 0; i < NBITS; ++i) x[i] = info48[f * NBITS + i] ? 1.0f : -1.0f;
        linear(m->read0_w, m->read0_b, x, NBITS, 1024, hidden);
        gelu(hidden, 1024);
        linear(m->read2_w, m->read2_b, hidden, 1024, FW, h);
        for (i = 0; i < FW; ++i) h[i] += m->burst[(f % 4) * FW + i];
        for (i = 0; i < NBLOCKS; ++i) block_step(s, &m->fblocks[i], s->fhist[i], h);
        if (f > 0) frontend_heads(s, h, mel_out + (size_t)(f - 1) * MELS, head_out + (size_t)(f - 1) * (2 + APB));
        memcpy(s->hprev, h, sizeof h);
    }
    if (frames > 0) frontend_heads(s, s->hprev, mel_out + (size_t)(frames - 1) * MELS, head_out + (size_t)(frames - 1) * (2 + APB));
    tk_stream_free(s);
    return 0;
}

/* tests: the frontend's activations of the frames after stage 0 (read + burst) .. 6 (after block 6), [frames][256] */
TK_EXPORT int tk_debug_stage(const TkModel* model, const uint8_t* info48, int frames, int stage, float* out) {
    TkStream* s = tk_stream_new(model, 1);
    float x[NBITS], hidden[1024], h[FW];
    const TkModel* m = model;
    int f, i;
    if (!s) return -1;
    for (f = 0; f < frames; ++f) {
        for (i = 0; i < NBITS; ++i) x[i] = info48[f * NBITS + i] ? 1.0f : -1.0f;
        linear(m->read0_w, m->read0_b, x, NBITS, 1024, hidden);
        gelu(hidden, 1024);
        linear(m->read2_w, m->read2_b, hidden, 1024, FW, h);
        for (i = 0; i < FW; ++i) h[i] += m->burst[(f % 4) * FW + i];
        for (i = 0; i < stage; ++i) block_step(s, &m->fblocks[i], s->fhist[i], h);
        memcpy(out + (size_t)f * FW, h, sizeof h);
    }
    tk_stream_free(s);
    return 0;
}
