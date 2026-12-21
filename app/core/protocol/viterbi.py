# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Soft-decision Viterbi for the K=5 rate-1/2 code shared by SACCH and PICH/TCH.

Soft inputs are per coded bit, positive meaning 0 and larger magnitude meaning
more reliable; 0.0 marks a punctured bit. Decoding the received symbol levels
instead of hard bits recovered far more SACCH CRCs on weak signals (offline,
RTL capture with added noise sigma 0.5: 955 -> 1148 of 1183) without raising
the CRC false-pass rate on noise.
"""
import ctypes

import numpy as np

from core.protocol.sacch import TRELLIS

_STATES = 16
# Each next state n is reached from two states with input bit n >> 3.
_PREV = np.array([[((n & 7) << 1) | low for low in (0, 1)] for n in range(_STATES)])
_INPUT = np.array([n >> 3 for n in range(_STATES)])
_OUT = np.zeros((_STATES, 2, 2), dtype=np.int8)
for (_state, _bit), (_next, _g1, _g2) in TRELLIS.items():
    _OUT[_state, _bit] = (_g1, _g2)
# Coded bits on each (next state, predecessor) branch, as +-1 (+1 for a 1 bit).
_SIGNS = np.stack([2 * _OUT[_PREV[:, k], _INPUT, :] - 1 for k in (0, 1)], axis=1).astype(np.float64)

_NATIVE = []


def _native_library():
    """chanbank.dll when it has vt_decode (core/rf/chanbank/viterbi.c), with this module's
    trellis loaded into it, else None."""
    if not _NATIVE:
        lib = None
        try:
            from core.rf.native import load_library
            lib = load_library()
            if hasattr(lib, "vt_decode"):
                lib.vt_set_trellis(np.ascontiguousarray(_PREV, dtype=np.intc).ctypes.data_as(ctypes.POINTER(ctypes.c_int)),
                                   np.ascontiguousarray(_INPUT, dtype=np.intc).ctypes.data_as(ctypes.POINTER(ctypes.c_int)),
                                   np.ascontiguousarray(_OUT, dtype=np.int8).ctypes.data_as(ctypes.POINTER(ctypes.c_byte)))
            else:
                lib = None
        except OSError:
            lib = None
        _NATIVE.append(lib)
    return _NATIVE[0]


def _native_decode(lib, values, steps, info_steps, known_zero):
    """decode() in C: (bits, errors), or None when the C side declines (e.g. too many steps)."""
    values = np.ascontiguousarray(values, dtype=np.float64)
    known = np.ascontiguousarray(known_zero, dtype=np.uint8)
    bits = np.empty(steps, dtype=np.int8)
    errors = lib.vt_decode(values.ctypes.data_as(ctypes.POINTER(ctypes.c_double)), steps,
                           known.ctypes.data_as(ctypes.POINTER(ctypes.c_ubyte)),
                           bits.ctypes.data_as(ctypes.POINTER(ctypes.c_byte)))
    if errors < 0:
        return None
    return bits[:info_steps].tolist(), errors


def decode(soft, steps, info_steps, zero_steps=()):
    """Decode ``steps`` trellis steps (2 soft values each); returns (bits, errors).

    The trellis starts and ends in state 0; steps past ``info_steps`` are the
    zero tail. ``zero_steps``: further steps whose input bit is known to be 0
    (decoded as 0, which the bits around them profit from).
    ``errors`` counts non-punctured hard decisions that disagree with the
    decoded path, comparable to the hard decoder's BitErrors.
    """
    values = np.asarray(soft, dtype=np.float64).reshape(steps, 2)
    known_zero = np.zeros(steps, dtype=bool)
    known_zero[info_steps:] = True
    known_zero[list(zero_steps)] = True
    lib = _native_library()
    if lib is not None:
        native = _native_decode(lib, values, steps, info_steps, known_zero)
        if native is not None:
            return native
    cost = np.full(_STATES, np.inf)
    cost[0] = 0.0
    choices = np.zeros((steps, _STATES), dtype=np.int8)
    for step in range(steps):
        branch = cost[_PREV] + _SIGNS @ values[step]          # (next state, predecessor)
        if known_zero[step]:
            branch[_INPUT == 1] = np.inf
        choice = np.argmin(branch, axis=1)
        choices[step] = choice
        cost = branch[np.arange(_STATES), choice]
    bits = []
    errors = 0
    state = 0
    for step in range(steps - 1, -1, -1):
        previous = _PREV[state, choices[step, state]]
        bit = int(_INPUT[state])
        for value, coded in zip(values[step], _OUT[previous, bit]):
            if value != 0.0 and (value < 0) != bool(coded):
                errors += 1
        bits.append(bit)
        state = previous
    return bits[::-1][:info_steps], errors


def list_decode(soft, steps, info_steps, zero_steps=(), paths=32):
    """List Viterbi: the ``paths`` best (cost, info bits) ending in state 0, best first.

    Same trellis, soft convention and ``zero_steps`` as decode(); entry 0 is
    decode()'s path. A CRC-checked caller takes the first entry that passes
    (CRC-aided list decoding): it reads codes whose single best path is wrong
    in a bit or two, as a weak sync burst's PICH often is.
    """
    values = np.asarray(soft, dtype=np.float64).reshape(steps, 2)
    known_zero = np.zeros(steps, dtype=bool)
    known_zero[info_steps:] = True
    known_zero[list(zero_steps)] = True
    S, L = 16, paths
    cost = np.full((S, L), np.inf)
    cost[0, 0] = 0.0
    back = np.zeros((steps, S, L), dtype=np.int32)      # index into (predecessor k, list j) = k*L + j
    for step in range(steps):
        branch = _SIGNS @ values[step]                 # (S, 2) cost of branch from predecessor k
        cand = cost[_PREV] + branch[:, :, None]        # (S, 2, L)
        if known_zero[step]:
            cand[_INPUT == 1] = np.inf
        flat = cand.reshape(S, 2 * L)
        # A stable sort: paths of equal cost keep their order (predecessor, then rank). The default
        # quicksort ordered such ties by the CPU's SIMD kernel, so which of them survived the cut to L
        # was not defined; the C version (native_ui/src/protocol_core.c) keeps this same order.
        order = np.argsort(flat, axis=1, kind="stable")[:, :L]
        cost = np.take_along_axis(flat, order, axis=1)
        back[step] = order
    results = []
    for j in range(L):
        if not np.isfinite(cost[0, j]):
            break
        state, idx, bits = 0, j, []
        for step in range(steps - 1, -1, -1):
            o = back[step, state, idx]
            k, pj = divmod(int(o), L)
            bits.append(int(_INPUT[state]))
            state, idx = int(_PREV[state, k]), pj
        results.append((float(cost[0, j]), bits[::-1][:info_steps]))
    return results
