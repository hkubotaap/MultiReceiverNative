/* Copyright (C) 2026 RALCWI test codec contributors
 * SPDX-License-Identifier: GPL-3.0-only
 * See LICENSE and NOTICE.md at the project root.
 */

/* C port of ralcwi/model.py, encoder.py, synth.py and rng.py. Every step follows the Python reference in
 * the same order, so integer decisions match and floats agree to rounding (tests/test_c_port.py). */
#include "ralcwi.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define NBITS 288
#define PITCH_A 8.644665
#define PITCH_B 0.023631
#define UNVOICED_MAX_CODE 3
#define LOUDEST_LEVEL 8
#define SILENT_LEVEL 30
/* encoder */
#define F0_MIN 60.0
#define F0_MAX 500.0           /* search; above the codec top (idx 0 = 400 Hz) the index stays at the top */
#define OCTAVE_KEEP 0.8
#define TIMBRE_CONTINUITY 0.5
#define VOICING_THRESHOLD 0.45
#define LEVEL_REF_DBFS (-13.0)       /* typical speech at the radio's own levels (encoder.py) */
#define MIN_LEVEL 0
#define LEVEL_STEP_DB 1.25
#define TIMBRE_RANGE_DB 45.0
#define TIMBRE_LO_HZ 200.0
#define TIMBRE_HI_HZ 3600.0
#define NFFT 512
/* synthesis */
#define CONCEAL_PACKETS 6
#define DESPIKE_STEPS 12.0
/* 2026-11-05: same-call donor-normalized DJ-DP10 whisper output; +14.4dB correction,
 * fitted on Zundamon, checked separately on Shikoku Metan. */
#define NOISE_DB (-0.6)
#define APER_START_HZ 1000.0
#define APER_DEPTH 2.0
#define ENV_SMOOTH 640
#define GAIN_SMOOTH 80
#define HARMONIC_NORM 0.1781
#define OUTPUT_GAIN 0.1926
#define HARMONICS 77               /* int((8000/2-200)/50)+1 */
#define NOISE_LEN (RALCWI_PACKET + GAIN_SMOOTH)
#define MAXB 64                    /* bands */
#define LOG2_300 8.228818690495881     /* log2(300) */
#define LOG2_3400 11.731319031025064   /* log2(3400) */
#define DB_TO_LN 0.11512925464970229   /* ln(10)/20: 10^(db/20) = exp(db*DB_TO_LN) */

int ralcwi_abi_version(void) { return 3; }   /* ralcwi_v5L fork: + partial_mix */

/* exp() and sin() for the harmonic synthesis, which calls them for every harmonic of every sample
 * (2026-11-08: two thirds of the synthesis time went to the C library's exp/sin). Both keep double
 * precision, so the output still agrees with the Python reference to 1 LSB (tests/test_c_port.py). */
static inline double fast_exp(double x)
{
    /* x = n ln2 + r with |r| <= ln2/2 (ln2 split in two, fdlibm); e^r by its Taylor series to r^13
     * (truncation < 5e-18 relative); 2^n assembled in the exponent field. */
    const double LN2_HI = 6.93147180369123816490e-01, LN2_LO = 1.90821492927058770002e-10,
                 INV_LN2 = 1.44269504088896338700e+00;
    union { double d; int64_t i; } scale;
    double n, r;
    if (!(x > -700.0)) return x != x ? x : 0.0;     /* NaN stays NaN; far below the smallest output */
    if (x > 700.0) return exp(x);
    n = floor(x * INV_LN2 + 0.5);
    r = (x - n * LN2_HI) - n * LN2_LO;
    scale.i = (int64_t)(n + 1023) << 52;
    return scale.d * (1 + r * (1 + r * (1 / 2. + r * (1 / 6. + r * (1 / 24. + r * (1 / 120. + r * (1 / 720.
        + r * (1 / 5040. + r * (1 / 40320. + r * (1 / 362880. + r * (1 / 3628800. + r * (1 / 39916800.
        + r * (1 / 479001600. + r * (1 / 6227020800.))))))))))))));
}

static inline double fast_sin(double x)
{
    /* x = k pi/2 + r with |r| <= pi/4: pi/2 in three 33-bit parts (fdlibm e_rem_pio2), so k * part is
     * exact for the |x| < 1e6 the synthesis produces; sin/cos of r by Taylor series to r^15 / r^16. */
    const double TWO_OVER_PI = 6.36619772367581382433e-01, PIO2_1 = 1.57079632673412561417e+00,
                 PIO2_2 = 6.07710050630396597660e-11, PIO2_3 = 2.02226624871116645580e-21;
    double k, r, r2, sr, cr;
    if (!(fabs(x) < 1e6)) return sin(x);
    k = floor(x * TWO_OVER_PI + 0.5);
    r = ((x - k * PIO2_1) - k * PIO2_2) - k * PIO2_3;
    r2 = r * r;
    sr = r + r * r2 * (-1 / 6. + r2 * (1 / 120. + r2 * (-1 / 5040. + r2 * (1 / 362880. + r2 * (-1 / 39916800.
        + r2 * (1 / 6227020800. + r2 * (-1 / 1307674368000.)))))));
    cr = 1 + r2 * (-1 / 2. + r2 * (1 / 24. + r2 * (-1 / 720. + r2 * (1 / 40320. + r2 * (-1 / 3628800.
        + r2 * (1 / 479001600. + r2 * (-1 / 87178291200. + r2 * (1 / 20922789888000.))))))));
    switch ((int64_t)k & 3) {
    case 0: return sr;
    case 1: return cr;
    case 2: return -sr;
    default: return -cr;
    }
}

/* ---- model ------------------------------------------------------------------------------------ */
struct ralcwi_model {
    int nA, nR, nQ, nb, ncell, nbm, n_checks, n_pivots;
    double partial_mix;
    int bits[3];
    float *table;
    double edges[MAXB + 1], log_centres[MAXB], density[MAXB], floor_shape[MAXB];
    int band_mask[MAXB];
    double *cells, *cell_norm;     /* encoder: mean-removed table rows over the masked bands */
    uint8_t *q2;                   /* per cell: Q bit 2 */
    int pitch_pos[5][4], pitch_w[5], level_pos[5][4], level_w[5], fine1[4], fine2[4], voicing[4];
    int group[3][8][4];
    int base[3][8];
    uint8_t *matrix;               /* n_checks x 288 */
    uint8_t *parity;
    int *pivots;
    uint8_t *solver;               /* n_checks x n_checks */
    uint8_t base_payload[NBITS];
    uint8_t quiet[RALCWI_PAYLOAD];
    ralcwi_params quiet_params;
    double env_w[RALCWI_PACKET][12], gain_w[RALCWI_PACKET][12];
};

static void subframe_weights(int width, double w[RALCWI_PACKET][12])
{
    /* np.convolve(indicator, hann/sum, "same")[640:1280] for each of the 12 subframes */
    double *k = malloc(sizeof(double) * width), sum = 0.0;
    int i, s, off = (width - 1) / 2;
    for (i = 0; i < width; i++) {
        k[i] = width > 1 ? 0.5 - 0.5 * cos(2.0 * M_PI * i / (width - 1)) : 1.0;
        sum += k[i];
    }
    for (i = 0; i < width; i++) k[i] /= sum;
    for (i = 0; i < RALCWI_PACKET; i++) {
        int n = i + RALCWI_PACKET + off;          /* index into the full convolution */
        for (s = 0; s < 12; s++) {
            double acc = 0.0;
            int a = s * RALCWI_SUB, b = a + RALCWI_SUB, j;
            for (j = a; j < b; j++) {
                int t = n - j;
                if (t >= 0 && t < width) acc += k[t];
            }
            w[i][s] = acc;
        }
    }
    free(k);
}

static int build_solver(ralcwi_model *m)
{
    int rows = m->n_checks, cols = m->n_pivots, width = cols + rows, r, c, i, j;
    uint8_t *a = calloc((size_t)rows * width, 1);
    if (!a) return 0;
    for (i = 0; i < rows; i++) {
        for (j = 0; j < cols; j++) a[i * width + j] = m->matrix[i * NBITS + m->pivots[j]] & 1;
        a[i * width + cols + i] = 1;
    }
    for (c = 0, r = 0; c < cols; c++, r++) {
        int p = -1;
        for (i = r; i < rows; i++) if (a[i * width + c]) { p = i; break; }
        if (p < 0) { free(a); return 0; }
        if (p != r) for (j = 0; j < width; j++) { uint8_t t = a[r * width + j]; a[r * width + j] = a[p * width + j]; a[p * width + j] = t; }
        for (i = 0; i < rows; i++)
            if (i != r && a[i * width + c]) for (j = 0; j < width; j++) a[i * width + j] ^= a[r * width + j];
    }
    m->solver = malloc((size_t)rows * rows);
    if (!m->solver) { free(a); return 0; }
    for (i = 0; i < rows; i++) for (j = 0; j < rows; j++) m->solver[i * rows + j] = a[i * width + cols + j];
    free(a);
    return 1;
}

void ralcwi_model_free(ralcwi_model *m)
{
    if (!m) return;
    free(m->table); free(m->cells); free(m->cell_norm); free(m->q2);
    free(m->matrix); free(m->parity); free(m->pivots); free(m->solver);
    free(m);
}

ralcwi_model *ralcwi_model_create(const ralcwi_model_data *d)
{
    ralcwi_model *m;
    int i, j, k, b;
    const int16_t *groups[3];
    const uint8_t *bases[3];
    if (!d || d->nb > MAXB || d->nb < 2 || d->bits_A > 8 || d->bits_R > 8 || d->bits_Q > 8) return NULL;
    m = calloc(1, sizeof(*m));
    if (!m) return NULL;
    m->nA = d->nA; m->nR = d->nR; m->nQ = d->nQ; m->nb = d->nb;
    m->partial_mix = d->partial_mix > 0.0 ? (d->partial_mix < 1.0 ? d->partial_mix : 1.0) : 0.0;
    m->ncell = d->nA * d->nR * d->nQ;
    m->n_checks = d->n_checks; m->n_pivots = d->n_pivots;
    m->bits[0] = d->bits_A; m->bits[1] = d->bits_R; m->bits[2] = d->bits_Q;
    m->table = malloc(sizeof(float) * (size_t)m->ncell * m->nb);
    m->matrix = malloc((size_t)m->n_checks * NBITS);
    m->parity = malloc((size_t)m->n_checks);
    m->pivots = malloc(sizeof(int) * (size_t)m->n_pivots);
    if (!m->table || !m->matrix || !m->parity || !m->pivots) { ralcwi_model_free(m); return NULL; }
    memcpy(m->table, d->table, sizeof(float) * (size_t)m->ncell * m->nb);
    for (i = 0; i < m->n_checks * NBITS; i++) m->matrix[i] = d->check_matrix[i] & 1;
    for (i = 0; i < m->n_checks; i++) m->parity[i] = d->check_parity[i] & 1;
    for (i = 0; i < m->n_pivots; i++) m->pivots[i] = d->pivots[i];
    for (i = 0; i <= m->nb; i++) m->edges[i] = d->bands_hz[i];
    for (b = 0; b < m->nb; b++) {
        m->log_centres[b] = log2(sqrt(m->edges[b] * m->edges[b + 1]));
        m->density[b] = d->base_abs_db[b] - 10.0 * log10(m->edges[b + 1] - m->edges[b]);
        m->floor_shape[b] = d->floor_shape_db[b];
        {
            double c = sqrt(m->edges[b] * m->edges[b + 1]);
            m->band_mask[b] = c >= TIMBRE_LO_HZ && c <= TIMBRE_HI_HZ;
            m->nbm += m->band_mask[b];
        }
    }
    for (i = 0; i < 5; i++) {
        m->pitch_w[i] = d->pitch_weights[i];
        m->level_w[i] = d->level_weights[i];
        for (j = 0; j < 4; j++) {
            m->pitch_pos[i][j] = d->pitch_positions[i * 4 + j];
            m->level_pos[i][j] = d->level_positions[i * 4 + j];
        }
    }
    for (j = 0; j < 4; j++) { m->fine1[j] = d->fine1[j]; m->fine2[j] = d->fine2[j]; m->voicing[j] = d->voicing[j]; }
    groups[0] = d->group_A; groups[1] = d->group_R; groups[2] = d->group_Q;
    bases[0] = d->base_A; bases[1] = d->base_R; bases[2] = d->base_Q;
    for (i = 0; i < 3; i++)
        for (k = 0; k < m->bits[i]; k++) {
            m->base[i][k] = bases[i][k];
            for (j = 0; j < 4; j++) m->group[i][k][j] = groups[i][k * 4 + j];
        }
    for (i = 0; i < RALCWI_PAYLOAD; i++)
        for (k = 0; k < 8; k++) m->base_payload[i * 8 + k] = (d->base_payload[i] >> (7 - k)) & 1;
    memcpy(m->quiet, d->quiet_payload, RALCWI_PAYLOAD);
    /* encoder cells */
    m->cells = malloc(sizeof(double) * (size_t)m->ncell * m->nbm);
    m->cell_norm = malloc(sizeof(double) * (size_t)m->ncell);
    m->q2 = malloc((size_t)m->ncell);
    if (!m->cells || !m->cell_norm || !m->q2) { ralcwi_model_free(m); return NULL; }
    for (i = 0; i < m->ncell; i++) {
        double mean = 0.0, norm = 0.0, *row = m->cells + (size_t)i * m->nbm;
        int n = 0;
        for (b = 0; b < m->nb; b++) if (m->band_mask[b]) { row[n] = (double)m->table[(size_t)i * m->nb + b]; mean += row[n]; n++; }
        mean /= n;
        for (b = 0; b < n; b++) { row[b] -= mean; norm += row[b] * row[b]; }
        m->cell_norm[i] = norm;
        m->q2[i] = (uint8_t)(((i % m->nQ) >> 2) & 1);
    }
    if (!build_solver(m)) { ralcwi_model_free(m); return NULL; }
    ralcwi_unpack(m, m->quiet, &m->quiet_params);
    subframe_weights(ENV_SMOOTH, m->env_w);
    subframe_weights(GAIN_SMOOTH, m->gain_w);
    return m;
}

/* ---- bits ------------------------------------------------------------------------------------- */
static void to_bits(const uint8_t *payload, uint8_t *bits)
{
    int i, k;
    for (i = 0; i < RALCWI_PAYLOAD; i++) for (k = 0; k < 8; k++) bits[i * 8 + k] = (payload[i] >> (7 - k)) & 1;
}

static void from_bits(const uint8_t *bits, uint8_t *payload)
{
    int i, k;
    for (i = 0; i < RALCWI_PAYLOAD; i++) {
        payload[i] = 0;
        for (k = 0; k < 8; k++) payload[i] = (uint8_t)(payload[i] | (bits[i * 8 + k] << (7 - k)));
    }
}

static int check_ok(const ralcwi_model *m, const uint8_t *bits)
{
    int i, j;
    for (i = 0; i < m->n_checks; i++) {
        int acc = 0;
        for (j = 0; j < NBITS; j++) acc ^= m->matrix[i * NBITS + j] & bits[j];
        if (acc != m->parity[i]) return 0;
    }
    return 1;
}

static int solve(const ralcwi_model *m, uint8_t *bits)
{
    int i, j, rows = m->n_checks;
    uint8_t syn[256], t[256];
    for (i = 0; i < m->n_pivots; i++) bits[m->pivots[i]] = 0;
    for (i = 0; i < rows; i++) {
        int acc = m->parity[i];
        for (j = 0; j < NBITS; j++) acc ^= m->matrix[i * NBITS + j] & bits[j];
        syn[i] = (uint8_t)acc;
    }
    for (i = 0; i < rows; i++) {
        int acc = 0;
        for (j = 0; j < rows; j++) acc ^= m->solver[i * rows + j] & syn[j];
        t[i] = (uint8_t)acc;
    }
    for (i = m->n_pivots; i < rows; i++) if (t[i]) return RALCWI_CHECK_CONFLICT;
    for (i = 0; i < m->n_pivots; i++) bits[m->pivots[i]] = t[i];
    return RALCWI_OK;
}

int ralcwi_unpack(const ralcwi_model *m, const uint8_t payload[36], ralcwi_params *out)
{
    uint8_t bits[NBITS];
    int s, k, g;
    if (!m || !payload || !out) return RALCWI_INPUT_INVALID;
    to_bits(payload, bits);
    out->valid = check_ok(m, bits);
    for (s = 0; s < 4; s++) {
        int code = 0, level = 0, v[3] = {0, 0, 0};
        for (k = 0; k < 5; k++) {
            code += bits[m->pitch_pos[k][s]] * m->pitch_w[k];
            level += bits[m->level_pos[k][s]] * m->level_w[k];
        }
        out->idx[s] = code * 4 + 2 * bits[m->fine1[s]] + bits[m->fine2[s]];
        out->level[s] = level;
        out->voiced[s] = bits[m->voicing[s]];
        for (g = 0; g < 3; g++)
            for (k = 0; k < m->bits[g]; k++) v[g] |= (bits[m->group[g][k][s]] ^ m->base[g][k]) << k;
        out->A[s] = v[0]; out->R[s] = v[1]; out->Q[s] = v[2];
    }
    return RALCWI_OK;
}

int ralcwi_pack(const ralcwi_model *m, const ralcwi_params *in, uint8_t out[36])
{
    uint8_t bits[NBITS];
    int s, k, g, rc;
    if (!m || !in || !out) return RALCWI_INPUT_INVALID;
    memcpy(bits, m->base_payload, NBITS);
    for (s = 0; s < 4; s++) {
        int code = in->idx[s] >> 2, vals[3];
        for (k = 0; k < 5; k++) {
            bits[m->pitch_pos[k][s]] = (uint8_t)((code / m->pitch_w[k]) & 1);
            bits[m->level_pos[k][s]] = (uint8_t)((in->level[s] / m->level_w[k]) & 1);
        }
        bits[m->fine1[s]] = (uint8_t)((in->idx[s] >> 1) & 1);
        bits[m->fine2[s]] = (uint8_t)(in->idx[s] & 1);
        bits[m->voicing[s]] = (uint8_t)(in->voiced[s] != 0);
        vals[0] = in->A[s]; vals[1] = in->R[s]; vals[2] = in->Q[s];
        for (g = 0; g < 3; g++)
            for (k = 0; k < m->bits[g]; k++) bits[m->group[g][k][s]] = (uint8_t)(((vals[g] >> k) & 1) ^ m->base[g][k]);
    }
    rc = solve(m, bits);
    if (rc != RALCWI_OK) return rc;
    from_bits(bits, out);
    return RALCWI_OK;
}

/* ---- encoder ---------------------------------------------------------------------------------- */
struct ralcwi_encoder {
    const ralcwi_model *m;
    double history[RALCWI_SUB];
    double prev_f0;                /* f0 of the previous subframe if it was voiced */
    int prev_cell;                 /* table index of the previous subframe's codeword, -1 none */
    double window[2 * RALCWI_SUB];
    double cosk[NFFT], sink[NFFT];
    double *score;
};

ralcwi_encoder *ralcwi_encoder_create(const ralcwi_model *m)
{
    ralcwi_encoder *e;
    int i;
    if (!m) return NULL;
    e = calloc(1, sizeof(*e));
    if (!e) return NULL;
    e->score = malloc(sizeof(double) * (size_t)m->ncell);
    if (!e->score) { free(e); return NULL; }
    e->m = m;
    e->prev_cell = -1;
    for (i = 0; i < 2 * RALCWI_SUB; i++) e->window[i] = 0.5 - 0.5 * cos(2.0 * M_PI * i / (2 * RALCWI_SUB - 1));
    for (i = 0; i < NFFT; i++) { e->cosk[i] = cos(2.0 * M_PI * i / NFFT); e->sink[i] = sin(2.0 * M_PI * i / NFFT); }
    return e;
}

void ralcwi_encoder_reset(ralcwi_encoder *e)
{
    if (!e) return;
    memset(e->history, 0, sizeof(e->history));
    e->prev_f0 = 0.0;
    e->prev_cell = -1;
}

void ralcwi_encoder_free(ralcwi_encoder *e)
{
    if (!e) return;
    free(e->score);
    free(e);
}

static int level_value(double rms_dbfs)
{
    double value = LOUDEST_LEVEL + (LEVEL_REF_DBFS - rms_dbfs) / LEVEL_STEP_DB, r;
    if (value >= SILENT_LEVEL - 0.5) return SILENT_LEVEL;
    r = nearbyint(value);
    if (r < MIN_LEVEL) r = MIN_LEVEL;
    if (r > SILENT_LEVEL - 1) r = SILENT_LEVEL - 1;
    return (int)r;
}

static int f0_to_idx(double f0)
{
    double r = nearbyint((PITCH_A - log2(f0)) / PITCH_B);
    int min_idx = 0;                  /* idx 0..15 are voiced pitches up to 400 Hz (bench 2026-11-03) */
    if (r < min_idx) r = min_idx;
    if (r > 127) r = 127;
    return (int)r;
}

static int peak3(const double *r, int nl, int c)
{
    int a = c - 1 > 0 ? c - 1 : 0, b = c + 2 < nl ? c + 2 : nl, j, arg = a;
    for (j = a; j < b; j++) if (r[j] > r[arg]) arg = j;
    return arg;
}

static void pitch(const double *window, int n, double prev_f0, double *f0, double *corr)
{
    double x[2 * RALCWI_SUB], mean = 0.0, energy = 0.0, r[200];
    int i, k, lo = (int)(RALCWI_RATE / F0_MAX), hi = (int)(RALCWI_RATE / F0_MIN), nl = hi - lo + 1, best = 0;
    double shift = 0.0;
    for (i = 0; i < n; i++) mean += window[i];
    mean /= n;
    for (i = 0; i < n; i++) { x[i] = window[i] - mean; energy += x[i] * x[i]; }
    if (energy <= 0) { *f0 = 0.0; *corr = 0.0; return; }
    for (k = 0; k < nl; k++) {
        int lag = lo + k;
        double ac = 0.0;
        for (i = 0; i < n - lag; i++) ac += x[i] * x[i + lag];
        r[k] = ac / energy * n / (n - lag);
        if (r[k] > r[best]) best = k;
    }
    {                                 /* the shortest-lag local peak within 85 % of the strongest */
        double top = r[best];
        for (k = 0; k < nl; k++)
            if (r[k] >= 0.85 * top && (k == 0 || r[k] >= r[k - 1]) && (k == nl - 1 || r[k] >= r[k + 1])) {
                best = k;
                break;
            }
    }
    if (prev_f0 > 0) {
        int cand[3], nc = 1, c, chosen = best;
        double floor_ = OCTAVE_KEEP * r[best], distance = INFINITY, mult[2] = {2.0, 0.5};
        cand[0] = best;
        for (c = 0; c < 2; c++) {
            int kk = (int)nearbyint((best + lo) * mult[c]) - lo;
            if (kk >= 0 && kk < nl) cand[nc++] = peak3(r, nl, kk);
        }
        for (c = 0; c < nc; c++) {
            double d = fabs(log2((double)RALCWI_RATE / (cand[c] + lo) / prev_f0));
            if (r[cand[c]] >= floor_ && d < distance) { chosen = cand[c]; distance = d; }
        }
        best = chosen;
    }
    k = best;
    if (k > 0 && k < nl - 1) {
        double a = r[k - 1], b = r[k], c = r[k + 1], den = a - 2 * b + c;
        shift = den != 0.0 ? 0.5 * (a - c) / den : 0.0;
    }
    *f0 = RALCWI_RATE / (k + lo + shift);
    *corr = r[k];
}

static int timbre(ralcwi_encoder *e, const double *win, int q2)
{
    const double *prow = e->prev_cell >= 0 ? e->m->cells + (size_t)e->prev_cell * e->m->nbm : NULL;
    double pnorm = e->prev_cell >= 0 ? e->m->cell_norm[e->prev_cell] : 0.0;
    const ralcwi_model *m = e->m;
    double power[MAXB], db[MAXB], target[MAXB], xw[2 * RALCWI_SUB], top = -INFINITY, mean = 0.0, best_score = INFINITY;
    int b, k, i, n = 0, best = 0;
    for (i = 0; i < 2 * RALCWI_SUB; i++) xw[i] = win[i] * e->window[i];
    for (b = 0; b < m->nb; b++) power[b] = 0.0;
    for (k = 0; k <= NFFT / 2; k++) {
        double re = 0.0, im = 0.0, hz = k * ((double)RALCWI_RATE / NFFT), p;
        for (i = 0; i < 2 * RALCWI_SUB; i++) {
            int t = (k * i) % NFFT;
            re += xw[i] * e->cosk[t];
            im -= xw[i] * e->sink[t];
        }
        p = re * re + im * im;
        for (b = 0; b < m->nb; b++) if (hz >= m->edges[b] && hz < m->edges[b + 1]) power[b] += p;
    }
    for (b = 0; b < m->nb; b++) {
        db[b] = 10.0 * log10(power[b] / (m->edges[b + 1] - m->edges[b]) + 1e-12);
        if (db[b] > top) top = db[b];
    }
    for (b = 0; b < m->nb; b++) {
        if (db[b] < top - TIMBRE_RANGE_DB) db[b] = top - TIMBRE_RANGE_DB;
        if (m->band_mask[b]) { target[n] = db[b] - m->density[b]; mean += target[n]; n++; }
    }
    mean /= n;
    for (b = 0; b < n; b++) target[b] -= mean;
    for (i = 0; i < m->ncell; i++) {
        const double *row = m->cells + (size_t)i * m->nbm;
        double dot = 0.0, score;
        if (q2 >= 0 && m->q2[i] != q2) continue;
        for (b = 0; b < n; b++) dot += row[b] * target[b];
        score = m->cell_norm[i] - 2 * dot;
        if (prow) {
            double pd = 0.0;
            for (b = 0; b < n; b++) pd += row[b] * prow[b];
            score = score + TIMBRE_CONTINUITY * (m->cell_norm[i] - 2 * pd + pnorm);
        }
        if (score < best_score) { best_score = score; best = i; }
    }
    e->prev_cell = best;
    return best;
}

int ralcwi_encode(ralcwi_encoder *e, const double pcm[640], uint8_t out[36], ralcwi_params *params)
{
    const ralcwi_model *m;
    double joined[RALCWI_SUB + RALCWI_PACKET];
    ralcwi_params p;
    int s, i;
    if (!e || !pcm || !out) return RALCWI_INPUT_INVALID;
    m = e->m;
    for (i = 0; i < RALCWI_PACKET; i++) if (!isfinite(pcm[i])) return RALCWI_INPUT_INVALID;
    memcpy(joined, e->history, sizeof(e->history));
    memcpy(joined + RALCWI_SUB, pcm, sizeof(double) * RALCWI_PACKET);
    memset(&p, 0, sizeof(p));
    for (s = 0; s < 4; s++) {
        const double *sub = joined + RALCWI_SUB + s * RALCWI_SUB, *win = joined + s * RALCWI_SUB;
        double sq = 0.0, rms, f0, r;
        int lv, v, cell;
        for (i = 0; i < RALCWI_SUB; i++) sq += sub[i] * sub[i];
        rms = sqrt(sq / RALCWI_SUB) / 32768;
        lv = level_value(rms > 0 ? 20 * log10(rms) : -200.0);
        p.level[s] = lv;
        if (lv == SILENT_LEVEL) {                     /* the radio's own silent subframe */
            const ralcwi_params *q = &m->quiet_params;
            p.idx[s] = q->idx[s];
            p.voiced[s] = q->voiced[s];
            p.A[s] = q->A[s];
            p.R[s] = q->R[s];
            p.Q[s] = s == 1 ? ((q->Q[s] & ~4) | (p.Q[0] & 4)) : q->Q[s];
            e->prev_f0 = 0.0;
            continue;
        }
        pitch(win, 2 * RALCWI_SUB, e->prev_f0, &f0, &r);
        v = r >= VOICING_THRESHOLD && F0_MIN <= f0 && f0 <= F0_MAX;
        p.idx[s] = v ? f0_to_idx(f0) : 0;
        p.voiced[s] = v;
        e->prev_f0 = v ? f0 : 0.0;
        cell = timbre(e, win, s == 1 ? (p.Q[0] >> 2) & 1 : -1);
        p.A[s] = cell / (m->nR * m->nQ);
        p.R[s] = (cell / m->nQ) % m->nR;
        p.Q[s] = cell % m->nQ;
    }
    memcpy(e->history, pcm + RALCWI_PACKET - RALCWI_SUB, sizeof(e->history));
    p.valid = 1;
    if (params) *params = p;
    for (s = 0; s < 4 && p.level[s] == SILENT_LEVEL; s++) {}
    if (s == 4) { memcpy(out, m->quiet, RALCWI_PAYLOAD); return RALCWI_OK; }
    return ralcwi_pack(m, &p, out);
}

/* ---- random numbers (ralcwi/rng.py) ------------------------------------------------------------ */
static double rng_unit(uint64_t seed, uint64_t counter)
{
    uint64_t z = seed + (counter + 1) * 0x9E3779B97F4A7C15ULL;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    z ^= z >> 31;
    return (double)(z >> 11) * (1.0 / 9007199254740992.0);
}

typedef struct { uint64_t seed, counter; } rng_t;

static double rng_uniform(rng_t *g, double low, double high) { return low + (high - low) * rng_unit(g->seed, g->counter++); }

static double rng_normal(rng_t *g)
{
    double u1 = rng_unit(g->seed, g->counter), u2 = rng_unit(g->seed, g->counter + 1);
    g->counter += 2;
    return sqrt(-2.0 * log(1.0 - u1)) * cos(2 * M_PI * u2);
}

/* ---- synthesis -------------------------------------------------------------------------------- */
typedef struct slot {
    int refs, valid, concealed;
    int code[4], level[4];
    double idx[4], mix[4];         /* harmonic share: 1 voiced, partial_mix partial, 0 unvoiced */
    double env[4][MAXB], noise_env[MAXB];
} slot;

struct ralcwi_synth {
    const ralcwi_model *m;
    double background_db;
    slot **pending;
    int npending, cap_pending;
    slot *prev, *last_valid;
    int lost_run;
    double hist[2];
    int nhist;
    double phase, last_f0;
    rng_t rng;
    double offsets[HARMONICS], log2h[HARMONICS];
    double *jit;                   /* HARMONICS rows x jit_cap columns (row-major) */
    int jit_cols, jit_cap;
    double jitter_pos;
    double noise_tail[GAIN_SMOOTH], background_tail[GAIN_SMOOTH];
    int64_t stats[5];
    double cosn[NOISE_LEN], sinn[NOISE_LEN];
};

static slot *slot_new(void) { slot *s = calloc(1, sizeof(slot)); if (s) s->refs = 1; return s; }
static slot *slot_ref(slot *s) { if (s) s->refs++; return s; }
static void slot_unref(slot *s) { if (s && --s->refs == 0) free(s); }

static slot *slot_silent(const ralcwi_model *m)
{
    slot *s = slot_new();
    int j;
    (void)m;
    if (!s) return NULL;
    for (j = 0; j < 4; j++) s->level[j] = SILENT_LEVEL;
    return s;
}

static slot *slot_analyse(const ralcwi_model *m, const uint8_t *payload)
{
    ralcwi_params p;
    slot *s = slot_new();
    int j, b;
    if (!s) return NULL;
    ralcwi_unpack(m, payload, &p);
    s->valid = p.valid;
    for (j = 0; j < 4; j++) {
        int code = p.idx[j] >> 2;
        if (p.voiced[j]) { s->code[j] = code > UNVOICED_MAX_CODE + 1 ? code : UNVOICED_MAX_CODE + 1; s->mix[j] = 1.0; }
        else if (m->partial_mix > 0.0 && code > UNVOICED_MAX_CODE) { s->code[j] = code; s->mix[j] = m->partial_mix; }
        else { s->code[j] = 0; s->mix[j] = 0.0; }
        s->idx[j] = (double)p.idx[j];
        s->level[j] = p.level[j];
        for (b = 0; b < m->nb; b++)
            s->env[j][b] = m->density[b] + (double)m->table[(((size_t)p.A[j] * m->nR + p.R[j]) * m->nQ + p.Q[j]) * m->nb + b];
    }
    for (b = 0; b < m->nb; b++) {
        double acc = 0.0;
        for (j = 0; j < 4; j++) acc += pow(10.0, s->env[j][b] / 10);
        s->noise_env[b] = 10 * log10(acc / 4);
    }
    return s;
}

static slot *slot_copy(const slot *src)
{
    slot *s = slot_new();
    if (!s) return NULL;
    memcpy(s, src, sizeof(slot));
    s->refs = 1;
    s->valid = 1;
    s->concealed = 1;
    return s;
}

static int slot_voiced(const slot *s, int j) { return s->valid && s->code[j] > UNVOICED_MAX_CODE && s->level[j] < SILENT_LEVEL; }

static void slot_gains(const slot *s, double gain[4], double noise[4])
{
    int j;
    for (j = 0; j < 4; j++) {
        double g = 0.0;
        if (s->valid && s->level[j] < SILENT_LEVEL) g = pow(10.0, (-1.25 * (s->level[j] - 8)) / 20);
        if (s->code[j] > UNVOICED_MAX_CODE) { gain[j] = g * s->mix[j]; noise[j] = g * sqrt(1.0 - s->mix[j] * s->mix[j] > 0.0 ? 1.0 - s->mix[j] * s->mix[j] : 0.0); }
        else { gain[j] = 0.0; noise[j] = g; }
    }
}

void ralcwi_synth_free(ralcwi_synth *s)
{
    int i;
    if (!s) return;
    for (i = 0; i < s->npending; i++) slot_unref(s->pending[i]);
    free(s->pending);
    slot_unref(s->prev);
    slot_unref(s->last_valid);
    free(s->jit);
    free(s);
}

static int jit_reserve(ralcwi_synth *s, int cols)
{
    if (cols > s->jit_cap) {
        int cap = cols * 2, h, c;
        double *n = malloc(sizeof(double) * (size_t)HARMONICS * cap);
        if (!n) return 0;
        for (h = 0; h < HARMONICS; h++) for (c = 0; c < s->jit_cols; c++) n[h * cap + c] = s->jit[h * s->jit_cap + c];
        free(s->jit);
        s->jit = n;
        s->jit_cap = cap;
    }
    return 1;
}

ralcwi_synth *ralcwi_synth_create(const ralcwi_model *m, uint64_t seed, double background_db)
{
    ralcwi_synth *s;
    int h, i;
    if (!m) return NULL;
    s = calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->m = m;
    s->background_db = background_db;
    s->prev = slot_silent(m);
    s->phase = 0.0;
    s->last_f0 = 120.0;
    s->rng.seed = seed;
    s->rng.counter = 0;
    for (h = 0; h < HARMONICS; h++) { s->offsets[h] = rng_uniform(&s->rng, -M_PI, M_PI); s->log2h[h] = log2((double)(h + 1)); }
    if (!s->prev || !jit_reserve(s, 16)) { ralcwi_synth_free(s); return NULL; }
    for (h = 0; h < HARMONICS; h++) for (i = 0; i < 2; i++) s->jit[h * s->jit_cap + i] = rng_normal(&s->rng);
    s->jit_cols = 2;
    for (i = 0; i < NOISE_LEN; i++) { s->cosn[i] = cos(2.0 * M_PI * i / NOISE_LEN); s->sinn[i] = sin(2.0 * M_PI * i / NOISE_LEN); }
    return s;
}

static int push_pending(ralcwi_synth *s, slot *x)
{
    if (!x) return 0;
    if (s->npending == s->cap_pending) {
        int cap = s->cap_pending ? s->cap_pending * 2 : 8;
        slot **n = realloc(s->pending, sizeof(slot *) * cap);
        if (!n) { slot_unref(x); return 0; }
        s->pending = n;
        s->cap_pending = cap;
    }
    s->pending[s->npending++] = x;
    return 1;
}

static int append(ralcwi_synth *s, const uint8_t *payload)
{
    slot *x = NULL;
    if (payload) {
        s->stats[0]++;
        x = slot_analyse(s->m, payload);
        if (!x) return 0;
        if (x->valid) {
            s->stats[1]++;
            slot_unref(s->last_valid);
            s->last_valid = slot_ref(x);
            s->lost_run = 0;
        }
    } else {
        s->stats[3]++;
    }
    if (!x || !x->valid) {
        s->lost_run++;
        if (s->last_valid && s->lost_run <= CONCEAL_PACKETS) {
            slot_unref(x);
            x = slot_copy(s->last_valid);
            s->stats[2]++;
        } else if (!x) {
            x = slot_silent(s->m);
        }
    }
    return push_pending(s, x);
}

static int cmp_double(const void *a, const void *b)
{
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

static void despike(ralcwi_synth *s, slot *cur, const slot *nxt)
{
    double ahead[8], window[5];
    int na = 0, j, k = 0;
    for (j = 0; j < 4; j++) if (slot_voiced(cur, j)) ahead[na++] = cur->idx[j];
    if (nxt) for (j = 0; j < 4; j++) if (slot_voiced(nxt, j)) ahead[na++] = nxt->idx[j];
    for (j = 0; j < 4; j++) {
        int nw = 0, i;
        double med;
        if (!slot_voiced(cur, j)) continue;
        for (i = 0; i < s->nhist; i++) window[nw++] = s->hist[i];
        for (i = k; i < k + 3 && i < na; i++) window[nw++] = ahead[i];
        qsort(window, nw, sizeof(double), cmp_double);
        med = nw % 2 ? window[nw / 2] : (window[nw / 2 - 1] + window[nw / 2]) / 2;
        if (fabs(cur->idx[j] - med) > DESPIKE_STEPS) cur->idx[j] = med;
        if (s->nhist < 2) s->hist[s->nhist++] = cur->idx[j];
        else { s->hist[0] = s->hist[1]; s->hist[1] = cur->idx[j]; }
        k++;
        s->stats[4]++;
    }
}

static double interp(double x, const double *xp, const double *fp, int n)
{
    int i;
    if (x <= xp[0]) return fp[0];
    if (x >= xp[n - 1]) return fp[n - 1];
    for (i = 0; i < n - 1; i++)
        if (x < xp[i + 1]) {
            double slope = (fp[i + 1] - fp[i]) / (xp[i + 1] - xp[i]);
            return slope * (x - xp[i]) + fp[i];
        }
    return fp[n - 1];
}

static void interpolate_pitch(double *f0, int n)
{
    int a = 0;
    while (a < n) {
        int b, i, na = 0;
        double xp[32], yp[32];
        if (f0[a] <= 0) { a++; continue; }
        for (b = a; b < n && f0[b] > 0; b++) {}
        for (i = a + RALCWI_SUB / 2; i < b; i += RALCWI_SUB) na++;
        if (na >= 2 && na + 2 <= 32) {
            int c = 0;
            double *orig = malloc(sizeof(double) * (size_t)(b - a));
            if (orig) {
                memcpy(orig, f0 + a, sizeof(double) * (size_t)(b - a));
                xp[c] = a; yp[c++] = log(orig[0]);
                for (i = a + RALCWI_SUB / 2; i < b; i += RALCWI_SUB) { xp[c] = i; yp[c++] = log(orig[i - a]); }
                xp[c] = b - 1; yp[c++] = log(orig[b - 1 - a]);
                for (i = a; i < b; i++) f0[i] = exp(interp((double)i, xp, yp, c));
                free(orig);
            }
        }
        a = b;
    }
}

/* Mixed-radix (2, 3, 5) decimation-in-time complex DFT, out[k] = sum x[n] e^{sign 2 pi i k n / N}.
 * tw holds e^{-2 pi i j / N} for the full length N (cos, sin); stride/step walk the sub-transforms. */
static void fft_rec(const double *xr, const double *xi, double *yr, double *yi, int n, int stride, int step,
                    int sign, const double *twc, const double *tws, int N)
{
    int p, m, k, q, r;
    if (n == 1) { yr[0] = xr[0]; yi[0] = xi[0]; return; }
    p = n % 2 == 0 ? 2 : n % 3 == 0 ? 3 : 5;
    m = n / p;
    for (r = 0; r < p; r++)
        fft_rec(xr + r * stride, xi + r * stride, yr + r * m, yi + r * m, m, stride * p, step * p, sign, twc, tws, N);
    {
        double tr[NOISE_LEN], ti[NOISE_LEN];         /* n <= NOISE_LEN */
        for (k = 0; k < m; k++)
            for (q = 0; q < p; q++) {
                double sr = 0.0, si = 0.0;
                for (r = 0; r < p; r++) {
                    long e = ((long)r * (k + q * m) * step) % N;
                    double c = twc[e], s_ = sign * tws[e], ar = yr[r * m + k], ai = yi[r * m + k];
                    sr += ar * c - ai * s_;
                    si += ar * s_ + ai * c;
                }
                tr[q * m + k] = sr;
                ti[q * m + k] = si;
            }
        memcpy(yr, tr, sizeof(double) * n);
        memcpy(yi, ti, sizeof(double) * n);
    }
}

/* 80 ms (+10-ms crossfade) of unit-rms noise shaped by a band envelope (synth.py _shaped_block) */
static void shaped_block(ralcwi_synth *s, const double *env_db, int rolloff, double *tail, double *out)
{
    const ralcwi_model *m = s->m;
    double x[NOISE_LEN], zi[NOISE_LEN], fr[NOISE_LEN], fi[NOISE_LEN], block[NOISE_LEN], mean = 0.0, var = 0.0, sd;
    int n = NOISE_LEN, k, i;
    for (i = 0; i < n; i++) { x[i] = rng_normal(&s->rng); zi[i] = 0.0; }
    fft_rec(x, zi, fr, fi, n, 1, 1, -1, s->cosn, s->sinn, n);
    for (k = 0; k <= n / 2; k++) {
        double hz = k * (1.0 / (n * (1.0 / RALCWI_RATE))), f = hz > 1.0 ? hz : 1.0, db, g;
        db = interp(log2(f), m->log_centres, env_db, m->nb);
        if (rolloff) {
            double lo = log2(300 / f), hi = log2(f / 3400);
            db -= 12 * (lo > 0 ? lo : 0) + 6 * (hi > 0 ? hi : 0);
        }
        g = pow(10.0, db / 20);
        fr[k] *= g;
        fi[k] *= g;
    }
    /* irfft: Hermitian spectrum (imaginary parts of bins 0 and N/2 dropped), inverse transform, 1/N */
    fi[0] = 0.0;
    fi[n / 2] = 0.0;
    for (k = 1; k < n / 2; k++) { fr[n - k] = fr[k]; fi[n - k] = -fi[k]; }
    fft_rec(fr, fi, x, zi, n, 1, 1, 1, s->cosn, s->sinn, n);
    for (i = 0; i < n; i++) {
        block[i] = x[i] / n;
        mean += block[i];
    }
    mean /= n;
    for (i = 0; i < n; i++) var += (block[i] - mean) * (block[i] - mean);
    sd = sqrt(var / n);
    for (i = 0; i < n; i++) block[i] /= sd + 1e-12;
    for (i = 0; i < GAIN_SMOOTH; i++) {
        double ramp = (double)i / (GAIN_SMOOTH - 1);
        block[i] *= ramp;
        block[n - GAIN_SMOOTH + i] *= (double)(GAIN_SMOOTH - 1 - i) / (GAIN_SMOOTH - 1);
    }
    for (i = 0; i < RALCWI_PACKET; i++) out[i] = block[i];
    for (i = 0; i < GAIN_SMOOTH; i++) { out[i] += tail[i]; tail[i] = block[RALCWI_PACKET + i]; }
}

static int render(ralcwi_synth *s, slot *cur, const slot *nxt, int16_t *pcm)
{
    const ralcwi_model *m = s->m;
    const slot *win[3];
    slot *silent = NULL;
    static const double step = (1 / 120.) * RALCWI_RATE;
    double f0[3 * RALCWI_PACKET], filled[RALCWI_PACKET], phase[RALCWI_PACKET], gain_sub[12], noise_sub[12];
    double gain[RALCWI_PACKET], noise_gain[RALCWI_PACKET], x[RALCWI_PACKET], noise[RALCWI_PACKET];
    double (*env)[MAXB] = malloc(sizeof(double) * RALCWI_PACKET * MAXB);
    double *jit = malloc(sizeof(double) * HARMONICS * RALCWI_PACKET);
    double knee = pow(10.0, -1 / 20.0), min_f = INFINITY, acc_phase;
    int p, j, i, b, h, count, need, drop;
    double nxt_pos;
    if (!env || !jit) { free(env); free(jit); return 0; }
    despike(s, cur, nxt);
    if (!nxt) { silent = slot_silent(m); if (!silent) { free(env); free(jit); return 0; } nxt = silent; }
    win[0] = s->prev; win[1] = cur; win[2] = nxt;
    for (i = 0; i < 3 * RALCWI_PACKET; i++) f0[i] = 0.0;
    for (p = 0; p < 3; p++) {
        double g[4], n[4];
        slot_gains(win[p], g, n);
        for (j = 0; j < 4; j++) {
            gain_sub[p * 4 + j] = g[j];
            noise_sub[p * 4 + j] = n[j];
            if (slot_voiced(win[p], j)) {
                double f = pow(2.0, PITCH_A - PITCH_B * win[p]->idx[j]);
                for (i = 0; i < RALCWI_SUB; i++) f0[p * RALCWI_PACKET + j * RALCWI_SUB + i] = f;
            }
        }
    }
    interpolate_pitch(f0, 3 * RALCWI_PACKET);
    for (i = 0; i < RALCWI_PACKET; i++) {
        double gs = 0.0, ns = 0.0;
        for (j = 0; j < 12; j++) { gs += m->gain_w[i][j] * gain_sub[j]; ns += m->gain_w[i][j] * noise_sub[j]; }
        gain[i] = gs;
        noise_gain[i] = ns;
        for (b = 0; b < m->nb; b++) {
            double e = 0.0;
            for (j = 0; j < 12; j++) if (m->env_w[i][j] != 0.0) e += m->env_w[i][j] * win[j / 4]->env[j % 4][b];
            env[i][b] = e;
        }
        filled[i] = f0[RALCWI_PACKET + i];
        if (filled[i] > 0) s->last_f0 = filled[i]; else filled[i] = s->last_f0;
    }
    acc_phase = 0.0;
    for (i = 0; i < RALCWI_PACKET; i++) {
        acc_phase += filled[i];
        phase[i] = s->phase + 2 * M_PI * acc_phase / RALCWI_RATE;
        if (filled[i] < min_f) min_f = filled[i];
    }
    s->phase = fmod(phase[RALCWI_PACKET - 1], 2 * M_PI);
    if (s->phase < 0) s->phase += 2 * M_PI;
    /* jitter for every harmonic (synth.py _jitter) */
    need = (int)floor(s->jitter_pos + (RALCWI_PACKET - 1) / step) + 2;
    if (s->jit_cols < need) {
        int add = need - s->jit_cols, c;
        if (!jit_reserve(s, need)) { free(env); free(jit); slot_unref(silent); return 0; }
        for (h = 0; h < HARMONICS; h++) for (c = 0; c < add; c++) s->jit[h * s->jit_cap + s->jit_cols + c] = rng_normal(&s->rng);
        s->jit_cols = need;
    }
    count = (int)((RALCWI_RATE / 2 - 200) / (min_f > 1.0 ? min_f : 1.0)) + 1;
    if (count > HARMONICS) count = HARMONICS;
    for (i = 0; i < RALCWI_PACKET; i++) {
        double pos = s->jitter_pos + i / step;
        int k = (int)floor(pos);
        double w = (1 - cos(M_PI * (pos - k))) / 2;
        for (h = 0; h < count; h++)
            jit[h * RALCWI_PACKET + i] = (s->jit[h * s->jit_cap + k] * (1 - w) + s->jit[h * s->jit_cap + k + 1] * w) / sqrt(.75);
    }
    nxt_pos = s->jitter_pos + RALCWI_PACKET / step;
    drop = (int)floor(nxt_pos);
    for (h = 0; h < HARMONICS; h++)
        memmove(s->jit + h * s->jit_cap, s->jit + h * s->jit_cap + drop, sizeof(double) * (size_t)(s->jit_cols - drop));
    s->jit_cols -= drop;
    s->jitter_pos = nxt_pos - drop;
    /* harmonics (count: set before the jitter above) */
    /* per sample, harmonics in ascending order: the band index only moves up, and log2(h f) = log2 h + log2 f
     * (agrees with the reference to rounding); harmonics at or above 3.8 kHz have amplitude 0 */
    for (i = 0; i < RALCWI_PACKET; i++) {
        const int nb = m->nb;
        const double *lc = m->log_centres, base = filled[i] > 0 ? log2(filled[i]) : 0.0;
        double acc = 0.0;
        int jj = 0;
        x[i] = 0.0;
        for (h = 0; h < count; h++) {
            double fh = (h + 1) * filled[i], lraw, lf, w, db, depth, lo, hi;
            int j;
            if (fh >= RALCWI_RATE / 2 - 200) break;
            lraw = fh > 1.0 ? s->log2h[h] + base : 0.0;                 /* log2(max(fh, 1)) */
            lf = lraw;
            if (lf < lc[0]) lf = lc[0];
            if (lf > lc[nb - 1]) lf = lc[nb - 1];
            while (jj < nb && lc[jj] < lf) jj++;                         /* searchsorted (left) */
            j = jj - 1;
            if (j < 0) j = 0;
            if (j > nb - 2) j = nb - 2;
            w = (lf - lc[j]) / (lc[j + 1] - lc[j]);
            db = env[i][j] * (1 - w) + env[i][j + 1] * w;
            lo = LOG2_300 - lraw;
            hi = lraw - LOG2_3400;
            db -= 12 * (lo > 0 ? lo : 0) + 12 * (hi > 0 ? hi : 0);
            depth = (fh - APER_START_HZ) / (4000 - APER_START_HZ);
            depth = APER_DEPTH * (depth > 0 ? depth : 0);
            acc += fast_exp(db * DB_TO_LN) * fast_sin((h + 1) * phase[i] + s->offsets[h] + depth * jit[h * RALCWI_PACKET + i]);
        }
        x[i] = acc;
    }
    shaped_block(s, cur->noise_env, 1, s->noise_tail, noise);
    for (i = 0; i < RALCWI_PACKET; i++)
        x[i] = x[i] * gain[i] / HARMONIC_NORM + noise[i] * noise_gain[i] * pow(10.0, NOISE_DB / 20);
    slot_unref(s->prev);
    s->prev = slot_ref(cur);
    for (i = 0; i < RALCWI_PACKET; i++) x[i] *= OUTPUT_GAIN;
    if (s->background_db != 0.0) {
        double bg[RALCWI_PACKET], scale = pow(10.0, s->background_db / 20);
        shaped_block(s, m->floor_shape, 0, s->background_tail, bg);
        for (i = 0; i < RALCWI_PACKET; i++) x[i] += bg[i] * scale;
    }
    for (i = 0; i < RALCWI_PACKET; i++) {
        double y = x[i], a = fabs(y), v;
        if (a > knee * .8) y = (y > 0 ? 1 : -1) * (knee * .8 + knee * .2 * tanh((a - knee * .8) / (knee * .2)));
        v = nearbyint(y * 32767);
        if (v > 32767) v = 32767;
        if (v < -32768) v = -32768;
        pcm[i] = (int16_t)v;
    }
    free(env);
    free(jit);
    slot_unref(silent);
    return 1;
}

static int drain(ralcwi_synth *s, int16_t *out, int cap, int keep)
{
    int written = 0;
    while (s->npending > keep) {
        slot *cur = s->pending[0];
        const slot *nxt = s->npending > 1 ? s->pending[1] : NULL;
        if (written + RALCWI_PACKET > cap) return RALCWI_INPUT_INVALID;
        if (!render(s, cur, nxt, out + written)) return RALCWI_NO_MEMORY;
        memmove(s->pending, s->pending + 1, sizeof(slot *) * (size_t)(s->npending - 1));
        s->npending--;
        slot_unref(cur);
        written += RALCWI_PACKET;
    }
    return written;
}

int ralcwi_synth_feed(ralcwi_synth *s, const uint8_t *payload, int missed, int16_t *out, int cap)
{
    int i;
    if (!s || (cap > 0 && !out)) return RALCWI_INPUT_INVALID;
    if ((s->npending + (missed > 0 ? missed : 0)) * RALCWI_PACKET > cap) return RALCWI_INPUT_INVALID;
    for (i = 0; i < missed; i++) if (!append(s, NULL)) return RALCWI_NO_MEMORY;
    if (!append(s, payload)) return RALCWI_NO_MEMORY;
    return drain(s, out, cap, 1);
}

int ralcwi_synth_finish(ralcwi_synth *s, int16_t *out, int cap)
{
    if (!s || (cap > 0 && !out)) return RALCWI_INPUT_INVALID;
    if (s->npending * RALCWI_PACKET > cap) return RALCWI_INPUT_INVALID;
    return drain(s, out, cap, 0);
}

int ralcwi_synth_pending(const ralcwi_synth *s) { return s ? s->npending : 0; }

void ralcwi_synth_stats(const ralcwi_synth *s, int64_t out[5])
{
    int i;
    for (i = 0; i < 5; i++) out[i] = s ? s->stats[i] : 0;
}
