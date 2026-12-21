/* SPDX-License-Identifier: MIT; see LICENSE in this directory. */
#ifndef T98_SECRET_H
#define T98_SECRET_H

#include <stdint.h>

#ifdef _WIN32
#define T98_API __declspec(dllexport)
#else
#define T98_API __attribute__((visibility("default")))
#endif

/* All buffers belong to the caller, except the opaque search context.
 * Binary arrays use one byte per bit; PN is natural order, bursts ThumbDV.
 * Each context is confined to one caller; distinct contexts are independent.
 * Return 0 on success, -1 for invalid input, -2 for counter overflow. */
typedef struct t98_secret_context t98_secret_context;
typedef struct {
    uint32_t series;
    uint32_t code;
    int64_t correlation;
    double evidence;
} t98_secret_candidate;
typedef struct {
    uint64_t bursts;
    uint64_t transition_pairs;
    uint32_t candidate_count;
    uint32_t reserved;
} t98_secret_counts;

T98_API uint32_t t98_secret_abi(void);
T98_API int t98_secret_parameters(uint16_t masks[16], uint16_t offsets[16]);
T98_API int t98_secret_pn(uint32_t series, uint32_t code, uint8_t output[196]);
T98_API int t98_secret_xor(const uint8_t input[28], const uint8_t pn[196], uint8_t output[28]);
T98_API double t98_secret_evidence(int64_t correlation, uint64_t bit_pairs);
T98_API t98_secret_context *t98_secret_create(void);
T98_API void t98_secret_destroy(t98_secret_context *context);
T98_API int t98_secret_reset(t98_secret_context *context);
T98_API int t98_secret_boundary(t98_secret_context *context);
/* valid may be NULL (all good); otherwise four 0/1 flags per burst. */
T98_API int t98_secret_add(t98_secret_context *context, const uint8_t *bursts,
                         uint32_t count, const uint8_t *valid);
/* series=-1 searches all series. Returns up to five distinct candidates.
 * The all-zero mask is represented once (series 0) in an all-series search. */
T98_API int t98_secret_rank(const t98_secret_context *context, int32_t series,
                          t98_secret_candidate output[5], t98_secret_counts *counts);

#endif
