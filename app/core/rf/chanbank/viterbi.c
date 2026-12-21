/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * core/protocol/viterbi.decode in C: the soft-decision Viterbi of the K=5 rate-1/2 code
 * shared by SACCH and PICH/TCH (16 states, up to VT_MAX_STEPS trellis steps).
 *
 * The NumPy version costs ~1 ms for the 96 steps of a PICH, almost all of it per-call
 * overhead on 16-element arrays, and the call-head search runs it ~45 times per search
 * (about 60 ms of every second on the receiver) on candidates that mostly fail.
 *
 * It does what the Python does, in the same order: a branch cost is cost[previous] plus
 * (s0 * v0 + s1 * v1) with s = +-1 (exact products, one rounding: the same double as
 * NumPy's), the lower predecessor wins ties (np.argmin takes the first minimum), and the
 * traceback counts non-punctured hard decisions that disagree with the path. The trellis
 * comes from Python (vt_set_trellis), so core/protocol/sacch.py stays the one definition.
 */
#include <math.h>
#include <string.h>

#ifdef _WIN32
#define VT_EXPORT __declspec(dllexport)
#else
#define VT_EXPORT __attribute__((visibility("default")))
#endif

#define VT_STATES 16
#define VT_MAX_STEPS 256

static int prev_state[VT_STATES][2];
static int input_bit[VT_STATES];
static signed char out_bits[VT_STATES][2][2];   /* [state][input bit][g1, g2] */
static double signs[VT_STATES][2][2];           /* coded bits on the branch (next state, predecessor), +-1 */
static int ready = 0;

/* prev: (16, 2) predecessor of each next state; inputs: (16,) its input bit; out: (16, 2, 2). */
VT_EXPORT void vt_set_trellis(const int *prev, const int *inputs, const signed char *out)
{
    for (int n = 0; n < VT_STATES; n++) {
        input_bit[n] = inputs[n];
        for (int k = 0; k < 2; k++)
            prev_state[n][k] = prev[n * 2 + k];
    }
    for (int s = 0; s < VT_STATES; s++)
        for (int b = 0; b < 2; b++)
            for (int g = 0; g < 2; g++)
                out_bits[s][b][g] = out[(s * 2 + b) * 2 + g];
    for (int n = 0; n < VT_STATES; n++)
        for (int k = 0; k < 2; k++)
            for (int g = 0; g < 2; g++)
                signs[n][k][g] = 2.0 * out_bits[prev_state[n][k]][input_bit[n]][g] - 1.0;
    ready = 1;
}

/*
 * values: steps x 2 soft values (positive = 0, 0.0 = punctured). known_zero: steps flags
 * (the zero tail and zero_steps). bits: room for `steps` decoded bits, oldest first.
 * Returns the disagreement count (>= 0), or -1 when the trellis was never set or steps is out of range.
 */
VT_EXPORT int vt_decode(const double *values, int steps, const unsigned char *known_zero, signed char *bits)
{
    double cost[VT_STATES], next[VT_STATES];
    unsigned char choices[VT_MAX_STEPS][VT_STATES];
    int state = 0, errors = 0;

    if (!ready || steps < 1 || steps > VT_MAX_STEPS)
        return -1;
    for (int n = 0; n < VT_STATES; n++)
        cost[n] = INFINITY;
    cost[0] = 0.0;
    for (int step = 0; step < steps; step++) {
        double v0 = values[2 * step], v1 = values[2 * step + 1];
        for (int n = 0; n < VT_STATES; n++) {
            double b0, b1;
            if (known_zero[step] && input_bit[n] == 1) {
                choices[step][n] = 0;
                next[n] = INFINITY;
                continue;
            }
            b0 = cost[prev_state[n][0]] + (signs[n][0][0] * v0 + signs[n][0][1] * v1);
            b1 = cost[prev_state[n][1]] + (signs[n][1][0] * v0 + signs[n][1][1] * v1);
            if (b1 < b0) {
                choices[step][n] = 1;
                next[n] = b1;
            } else {
                choices[step][n] = 0;
                next[n] = b0;
            }
        }
        memcpy(cost, next, sizeof cost);
    }
    for (int step = steps - 1; step >= 0; step--) {
        int previous = prev_state[state][choices[step][state]];
        int bit = input_bit[state];
        for (int g = 0; g < 2; g++) {
            double value = values[2 * step + g];
            if (value != 0.0 && (value < 0) != (out_bits[previous][bit][g] != 0))
                errors++;
        }
        bits[step] = (signed char)bit;
        state = previous;
    }
    return errors;
}
