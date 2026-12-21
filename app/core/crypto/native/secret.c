/* SPDX-License-Identifier: MIT
 * Independent C implementation of the radio sequence/temporal search contract.
 * Protocol constants and design/provenance are documented in README.md.
 * Exhaustive Gray-code scan with small weighted-Hamming lookup tables.
 * No third-party solver, transform implementation, or runtime is linked. */
#include "secret.h"

#include <limits.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

static const uint16_t feedback_masks[16] = {
    0x8003, 0xFB8D, 0xDC6F, 0x8999, 0xF499, 0x9331, 0xAE1D, 0xCC85,
    0xF4F9, 0xE7AD, 0xD9A3, 0x944B, 0xC929, 0xDC71, 0xB62D, 0x8A7B
};
static const uint16_t code_offsets[16] = {
    0, 0x1B95, 0x741B, 0x3679, 0x4D57, 0x55E8, 0x3444, 0x3471,
    0x68A3, 0x7B2C, 0x76FD, 0x7B59, 0x0C53, 0x7769, 0x4597, 0x5748
};
static const uint8_t wire_order[49] = {
    0,18,36,1,19,37,2,20,38,3,21,39,4,22,40,5,23,41,
    6,24,42,7,25,43,8,26,44,9,27,45,10,28,46,11,29,47,
    12,30,48,13,31,14,32,15,33,16,34,17,35
};

struct t98_secret_context {
    int64_t agreement[4][49];
    uint64_t bursts, pairs;
    uint8_t previous[49];
    int have_previous;
};

static unsigned parity15(uint32_t value)
{
    value ^= value >> 8;
    value ^= value >> 4;
    return (0x6996u >> (value & 15u)) & 1u;
}

static void state_bits(unsigned series, uint32_t state, uint8_t bits[196])
{
    unsigned i;
    for (i = 0; i < 196; ++i) {
        bits[i] = (uint8_t)(state & 1u);
        state = (state >> 1) | (parity15(state & feedback_masks[series] & 32767u) << 14);
    }
}

uint32_t t98_secret_abi(void) { return 1; }

int t98_secret_parameters(uint16_t masks[16], uint16_t offsets[16])
{
    if (!masks || !offsets) return -1;
    memcpy(masks, feedback_masks, sizeof(feedback_masks));
    memcpy(offsets, code_offsets, sizeof(code_offsets));
    return 0;
}

int t98_secret_pn(uint32_t series, uint32_t code, uint8_t output[196])
{
    uint32_t state;
    if (series > 15 || code > 32767 || !output) return -1;
    state = code ? 1u + (code + code_offsets[series] - 1u) % 32767u : 0;
    state_bits(series, state, output);
    return 0;
}

int t98_secret_xor(const uint8_t input[28], const uint8_t pn[196], uint8_t output[28])
{
    unsigned f, b;
    if (!input || !pn || !output) return -1;
    for (b = 0; b < 196; ++b) if (pn[b] > 1) return -1;
    memmove(output, input, 28);
    for (f = 0; f < 4; ++f) {
        for (b = 0; b < 49; ++b)
            output[f*7 + b/8] ^= (uint8_t)(pn[f*49 + wire_order[b]] << (7 - b%8));
        output[f*7 + 6] &= 0x80u;
    }
    return 0;
}

double t98_secret_evidence(int64_t correlation, uint64_t bit_pairs)
{
    double fraction, divergence;
    if (!bit_pairs || correlation <= 0) return 0;
    if ((uint64_t)correlation > bit_pairs) return NAN;
    fraction = 0.5 + 0.5 * ((double)correlation / (double)bit_pairs);
    /* Bernoulli KL divergence in bits, with a 19-bit search-size penalty.
     * A heuristic evidence scale only: speech bits are correlated. */
    divergence = fraction * log(2 * fraction);
    if (fraction < 1) divergence += (1 - fraction) * log(2 * (1 - fraction));
    return fmax(0, (double)bit_pairs * divergence / log(2.0) - 19.0);
}

t98_secret_context *t98_secret_create(void)
{
    return (t98_secret_context *)calloc(1, sizeof(t98_secret_context));
}
void t98_secret_destroy(t98_secret_context *context) { free(context); }
int t98_secret_reset(t98_secret_context *context)
{
    if (!context) return -1;
    memset(context, 0, sizeof(*context));
    return 0;
}
int t98_secret_boundary(t98_secret_context *context)
{
    if (!context) return -1;
    context->have_previous = 0;
    return 0;
}

int t98_secret_add(t98_secret_context *context, const uint8_t *bursts,
                   uint32_t count, const uint8_t *valid)
{
    size_t n = (size_t)count * 196u, i;
    unsigned phase, bit;
    uint32_t burst;
    /* Bound every later weighted sum, pair count and table entry. */
    if (!context || (count && !bursts)) return -1;
    if (n / 196u != count || context->bursts + count > (uint64_t)INT64_MAX / 196u) return -2;
    for (i = 0; i < n; ++i) if (bursts[i] > 1) return -1;
    if (valid) for (i = 0; i < (size_t)count * 4u; ++i) if (valid[i] > 1) return -1;
    for (burst = 0; burst < count; ++burst) {
        for (phase = 0; phase < 4; ++phase) {
            const uint8_t *frame = bursts + (size_t)burst*196 + phase*49;
            int good = !valid || valid[(size_t)burst*4 + phase];
            if (good && context->have_previous) {
                for (bit = 0; bit < 49; ++bit)
                    context->agreement[phase][bit] += frame[bit] == context->previous[bit] ? 1 : -1;
                ++context->pairs;
            }
            if (good) memcpy(context->previous, frame, 49);
            context->have_previous = good;
        }
        ++context->bursts;
    }
    return 0;
}

static unsigned low_bit_index(uint32_t value)
{
    unsigned result = 0;
    while (!(value & 1u)) { value >>= 1; ++result; }
    return result;
}

/* Fifteen basis states define packed PN differences for all 32768 states.
 * The Gray scan changes one basis column at each step (no PN candidate table).
 * Adjacent-frame XOR cancels plaintext persistence; phase 0 follows phase 3. */
static void basis_differences(unsigned series, uint64_t basis[15][4])
{
    unsigned k, f, b;
    uint8_t pn[196];
    for (k = 0; k < 15; ++k) {
        state_bits(series, 1u << k, pn);
        for (f = 0; f < 4; ++f) {
            basis[k][f] = 0;
            for (b = 0; b < 49; ++b)
                basis[k][f] |= (uint64_t)(pn[f*49 + wire_order[b]] ^
                                       pn[((f + 3) % 4)*49 + wire_order[b]]) << b;
        }
    }
}

static int better(const t98_secret_candidate *a, const t98_secret_candidate *b)
{
    if (a->correlation != b->correlation) return a->correlation > b->correlation;
    if (a->series != b->series) return a->series < b->series;
    return a->code < b->code;
}

int t98_secret_rank(const t98_secret_context *context, int32_t series,
                    t98_secret_candidate output[5], t98_secret_counts *counts)
{
    int64_t lookup[4][7][128];
    uint64_t basis[15][4];
    unsigned f, g, v, s, step, used = 0;
    if (!context || !output || !counts || series < -1 || series > 15) return -1;
    memset(output, 0, 5 * sizeof(*output));
    memset(counts, 0, sizeof(*counts));
    counts->bursts = context->bursts;
    counts->transition_pairs = context->pairs;
    if (!context->pairs) return 0;
    /* A seven-bit lookup evaluates weighted agreement in seven accesses/frame. */
    for (f = 0; f < 4; ++f) for (g = 0; g < 7; ++g) {
        int64_t sum = 0;
        for (v = 0; v < 7; ++v) sum += context->agreement[f][g*7 + v];
        lookup[f][g][0] = sum;
        for (v = 1; v < 128; ++v) {
            unsigned bit = low_bit_index(v);
            lookup[f][g][v] = lookup[f][g][v & (v - 1u)] -
                             2 * context->agreement[f][g*7 + bit];
        }
    }
    for (s = 0; s < 16; ++s) {
        uint64_t difference[4] = {0, 0, 0, 0};
        if (series >= 0 && s != (unsigned)series) continue;
        basis_differences(s, basis);
        for (step = 0; step < 32768; ++step) {
            uint32_t state = step ^ (step >> 1);
            t98_secret_candidate candidate;
            unsigned position, j;
            if (step) {
                unsigned changed = low_bit_index(step);
                for (f = 0; f < 4; ++f) difference[f] ^= basis[changed][f];
            }
            if (!state && series < 0 && s) continue;
            candidate.correlation = 0;
            for (f = 0; f < 4; ++f) {
                uint64_t word = difference[f];
                for (g = 0; g < 7; ++g, word >>= 7)
                    candidate.correlation += lookup[f][g][word & 127u];
            }
            if (used == 5 && candidate.correlation < output[4].correlation) continue;
            candidate.series = s;
            candidate.code = state ? 1u + (state + 32767u - code_offsets[s] - 1u) % 32767u : 0;
            candidate.evidence = 0;
            position = 0;
            while (position < used && !better(&candidate, &output[position])) ++position;
            if (position == 5) continue;
            if (used < 5) ++used;
            for (j = used - 1; j > position; --j) output[j] = output[j-1];
            output[position] = candidate;
        }
    }
    for (v = 0; v < used; ++v)
        output[v].evidence = t98_secret_evidence(output[v].correlation, context->pairs * 49u);
    counts->candidate_count = used;
    return 0;
}
