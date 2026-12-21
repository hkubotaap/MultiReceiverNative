/* Copyright (C) 2026 RALCWI test codec contributors
 * SPDX-License-Identifier: GPL-3.0-only
 * See LICENSE and NOTICE.md at the project root.
 */

/*
 * ralcwi — RALCWI test codec, C port of the Python reference (ralcwi/model.py, encoder.py, synth.py).
 *
 * Research state of the ALINCO DJ-DP10 measurements (research/ralcwi), not a RALCWI specification.
 * One 80-ms packet = 36 bytes = 4 subframes of 20 ms at 8 kHz. The model holds the bit layout, the
 * empirical check matrix and the bench-measured timbre table; the caller passes the arrays of
 * ralcwi_v1.npz once (ralcwi_model_create copies them). Encoders and synthesisers are independent
 * streams that share one read-only model.
 */
#ifndef RALCWI_H
#define RALCWI_H

#include <stdint.h>

#ifdef _WIN32
#define RALCWI_API __declspec(dllexport)
#else
#define RALCWI_API
#endif

#ifdef __cplusplus
extern "C" {
#endif

#define RALCWI_OK 0
#define RALCWI_INPUT_INVALID (-1)     /* wrong length / non-finite PCM / output buffer too small */
#define RALCWI_CHECK_CONFLICT (-2)    /* parameters break the check over field bits only */
#define RALCWI_NO_MEMORY (-3)

#define RALCWI_RATE 8000
#define RALCWI_SUB 160
#define RALCWI_PACKET 640
#define RALCWI_PAYLOAD 36

typedef struct {
    const float *table;            /* nA*nR*nQ*nb, dB re the base packet */
    const double *bands_hz;        /* nb+1 band edges */
    const double *base_abs_db;     /* nb */
    const double *floor_shape_db;  /* nb */
    const int16_t *pitch_positions, *pitch_weights;   /* 5x4, 5 */
    const int16_t *level_positions, *level_weights;   /* 5x4, 5 */
    const int16_t *fine1, *fine2, *voicing;           /* 4 each */
    const int16_t *group_A, *group_R, *group_Q;       /* nbitsx4 */
    const uint8_t *base_A, *base_R, *base_Q;          /* nbits */
    const uint8_t *check_matrix;   /* n_checks x 288 */
    const uint8_t *check_parity;   /* n_checks */
    const int16_t *pivots;         /* n_pivots */
    const uint8_t *base_payload;   /* 36 bytes */
    const uint8_t *quiet_payload;  /* 36 bytes: the radio's own silent packet */
    int nA, nR, nQ, nb;            /* table shape: 32, 16, 32, 33 */
    int bits_A, bits_R, bits_Q;    /* 5, 4, 5 */
    int n_checks, n_pivots;        /* 96, 95 */
    double partial_mix;            /* ralcwi_v5L: harmonic share of voicing-bit-0 subframes with a voiced pitch code (0 = off) */
} ralcwi_model_data;

typedef struct {
    int valid;                     /* every check holds */
    int idx[4];                    /* 7-bit pitch index (code*4 + fine bits) */
    int level[4];                  /* 5-bit level: 8 loudest .. 30 silent */
    int voiced[4];
    int A[4], R[4], Q[4];          /* timbre codeword */
} ralcwi_params;

typedef struct ralcwi_model ralcwi_model;
typedef struct ralcwi_encoder ralcwi_encoder;
typedef struct ralcwi_synth ralcwi_synth;

RALCWI_API int ralcwi_abi_version(void);
RALCWI_API ralcwi_model *ralcwi_model_create(const ralcwi_model_data *data);
RALCWI_API void ralcwi_model_free(ralcwi_model *m);

/* payload <-> parameters */
RALCWI_API int ralcwi_unpack(const ralcwi_model *m, const uint8_t payload[36], ralcwi_params *out);
RALCWI_API int ralcwi_pack(const ralcwi_model *m, const ralcwi_params *in, uint8_t out[36]);

/* encoder: 640 samples (8 kHz, int16 scale, as double) -> 36 bytes; params optional */
RALCWI_API ralcwi_encoder *ralcwi_encoder_create(const ralcwi_model *m);
RALCWI_API void ralcwi_encoder_reset(ralcwi_encoder *e);
RALCWI_API int ralcwi_encode(ralcwi_encoder *e, const double pcm[640], uint8_t out[36], ralcwi_params *params);
RALCWI_API void ralcwi_encoder_free(ralcwi_encoder *e);

/* test synthesis: feed a payload (NULL = a frame known to be lost) after `missed` lost frames; writes the
 * audio ready so far (a multiple of 640 samples, (missed+1)*640 at most) and returns its length. */
RALCWI_API ralcwi_synth *ralcwi_synth_create(const ralcwi_model *m, uint64_t seed, double background_db);
RALCWI_API int ralcwi_synth_feed(ralcwi_synth *s, const uint8_t *payload, int missed, int16_t *out, int cap);
RALCWI_API int ralcwi_synth_finish(ralcwi_synth *s, int16_t *out, int cap);
RALCWI_API int ralcwi_synth_pending(const ralcwi_synth *s);
/* packets, valid, concealed, lost, voiced_subframes */
RALCWI_API void ralcwi_synth_stats(const ralcwi_synth *s, int64_t out[5]);
RALCWI_API void ralcwi_synth_free(ralcwi_synth *s);

#ifdef __cplusplus
}
#endif
#endif
