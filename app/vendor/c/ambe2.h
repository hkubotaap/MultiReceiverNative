/* Copyright (C) 2026 AMBE+2 PC reference codec contributors
 * SPDX-License-Identifier: GPL-3.0-only
 * See LICENSE and NOTICE.md at the project root.
 */

/*
 * ambe2 — independent AMBE+2 3600x2450 decoder, C port of the Python reference
 * (ambe2/decoder.py), profile HR-PUBLIC-ALLFRAMES-v1 of AMBE2_DECODER_SPEC.md v0.13.
 *
 * One ambe2_decoder is one stream: call ambe2_decode*() in time order, one 20 ms
 * frame per call. Every accepted event writes 160 samples (8 kHz, int16). On
 * AMBE2_INPUT_INVALID / AMBE2_NUMERIC_INVALID nothing is written and the state is
 * unchanged (atomic commit). Instances share no mutable state.
 */
#ifndef AMBE2_H
#define AMBE2_H

#include <stdint.h>

#ifdef _WIN32
#define AMBE2_API __declspec(dllexport)
#else
#define AMBE2_API
#endif

#ifdef __cplusplus
extern "C" {
#endif

#define AMBE2_OK 0
#define AMBE2_INPUT_INVALID (-1)
#define AMBE2_NUMERIC_INVALID (-2)

/* input formats (spec §2, §2.1) */
enum { AMBE2_DIBIT36 = 0, AMBE2_CODE72 = 1, AMBE2_INFO49 = 2, AMBE2_T49 = 3 };
/* quality of 49-bit input: upstream report, or explicit error-free declaration */
enum { AMBE2_Q_FROM_FEC = 0, AMBE2_Q_REPORTED = 1, AMBE2_Q_DECLARED_CLEAN = 2 };

enum { AMBE2_ACT_VOICE = 0, AMBE2_ACT_SILENCE, AMBE2_ACT_REPEAT, AMBE2_ACT_MUTED,
       AMBE2_ACT_TONE, AMBE2_ACT_ZERO_TONE };
enum { AMBE2_WIRE_VOICE = 0, AMBE2_WIRE_SILENCE, AMBE2_WIRE_TONE, AMBE2_WIRE_ZERO_TONE,
       AMBE2_WIRE_ERASURE, AMBE2_WIRE_INVALID_TONE_MARKER, AMBE2_WIRE_INVALID_TONE_ID,
       AMBE2_WIRE_INVALID_TONE_SYNTAX, AMBE2_WIRE_UNTRUSTED_FEC, AMBE2_WIRE_MISSING };
enum { AMBE2_ORIGIN_HARD_REPORT = 0, AMBE2_ORIGIN_DECLARED_CLEAN, AMBE2_ORIGIN_NOT_OBSERVED,
       AMBE2_ORIGIN_SOFT_REPORT };
enum { AMBE2_MUTE_NONE = 0, AMBE2_MUTE_R, AMBE2_MUTE_INVALID_RUN };

typedef struct {
    int action, wire, origin, mute_reason;
    int e0, e1, T;                 /* -1 when not observed (missing) */
    double R;
    int invalid_run;
    uint64_t frame_index;          /* index of this event */
    uint32_t u[4];
    int has_b, b[9];
    int has_tone, tone_ad, tone_ids[4], tone_copy_mismatch;
    int has_model;                 /* VOICE / SILENCE parameters below */
    double f, gamma, SE, VM, AM, aM;   /* VM = +inf when not finite-selected */
    int L;
    uint64_t tau;
    uint8_t v[56], vbar[56];
    int has_synth, luv;            /* speech synthesis ran (VOICE/SILENCE/REPEAT) */
    double uw_imag_max;
    int soft, soft_d0, soft_d1;    /* FEC-SOFT-ML-CODEWORD-v1: uncapped hard-bit distances */
} ambe2_meta;

/* Decoder state (spec §10.1 + §12.7.2), harmonic arrays indexed 1..56 (0 unused).
 * Exposed for tests and tracing; normal use never needs to touch it. */
typedef struct {
    double last_gamma;
    int last_L;
    double last_lambda[57];
    double prev_f;                 /* prevSynth omega = 2 pi prev_f */
    int prev_L, prev_K;
    double prev_v[57], prev_vbar[57], prev_M[57], prev_E[57];
    double phi[57], psi[57];
    double uw_prev[256];           /* uW(n), index n mod 256 */
    uint32_t noise_seed;           /* LCG value just before the next frame's window */
    double SE;
    uint64_t tau;
    double R;
    int invalid_run;
    uint64_t comfort_q;
    uint32_t tone_p1, tone_p2;
    uint64_t frame_index, sample_position;
} ambe2_state;

typedef struct ambe2_decoder ambe2_decoder;

AMBE2_API ambe2_decoder *ambe2_create(void);
/* Optional HR-HIGHBAND-SHELF-v1 rendering, independent of phase selection. */
#define AMBE2_HIGH_BAND_GAIN 1.33352143
#define AMBE2_SHELF_MAX_GAIN 4.0
AMBE2_API ambe2_decoder *ambe2_create_shelf(double gain);
AMBE2_API double ambe2_high_band_gain(void);
AMBE2_API void ambe2_destroy(ambe2_decoder *d);
AMBE2_API void ambe2_reset(ambe2_decoder *d);

/* One received frame. `len` must be 9 (DIBIT36/CODE72) or 7 (INFO49/T49).
 * 72-bit input: quality_mode must be AMBE2_Q_FROM_FEC. 49-bit input: REPORTED with
 * e0 0..4 / e1 0..3 / failure == (e0 == 4), or DECLARED_CLEAN.
 * pcm_float may be NULL; meta may be NULL. */
AMBE2_API int ambe2_decode(ambe2_decoder *d, const uint8_t *data, int len, int format,
                           int quality_mode, int e0, int e1, int failure,
                           int16_t pcm[160], double *pcm_float, ambe2_meta *meta);

/* Optional soft-decision input (spec §10, profile HR-PUBLIC-ALLFRAMES-SOFT-v1):
 * `soft` is the 9-byte soft-decision (e.g. ML) codeword of the received 72-bit `hard`
 * frame, same format. Parameters come from `soft`; e0/e1 are the hard-bit distances
 * to it capped at 4/3. `soft` must be a valid codeword with the same c2/c3. */
AMBE2_API int ambe2_decode_soft(ambe2_decoder *d, const uint8_t *hard, const uint8_t *soft, int len,
                                int format, int16_t pcm[160], double *pcm_float, ambe2_meta *meta);

/* MISSING_20MS event reported by the framing layer. */
AMBE2_API int ambe2_decode_missing(ambe2_decoder *d, int16_t pcm[160], double *pcm_float,
                                   ambe2_meta *meta);

/* FEC-HARD-P23-v1 on one 72-bit frame (stateless). u[4], e0, e1, failure out. */
AMBE2_API int ambe2_fec(const uint8_t *data, int len, int format, uint32_t u[4],
                        int *e0, int *e1, int *failure);

AMBE2_API void ambe2_get_state(const ambe2_decoder *d, ambe2_state *out);
AMBE2_API void ambe2_set_state(ambe2_decoder *d, const ambe2_state *in);

AMBE2_API const char *ambe2_spec_sha256(void);
/* Experimental phase DLL has an explicit identity; the default remains reference. */
AMBE2_API const char *ambe2_synthesis_profile(void);
AMBE2_API int ambe2_state_size(void);

#ifdef __cplusplus
}
#endif
#endif
