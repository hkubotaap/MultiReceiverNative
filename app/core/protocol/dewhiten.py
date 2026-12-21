# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import numpy as np


def _whitening_signs():
    lfsr = [0, 1, 1, 1, 0, 0, 1, 0, 0]
    whitening_seq = []
    for _ in range(182):
        s0 = lfsr[-1]
        s4 = lfsr[4]
        new_s8 = s4 ^ s0
        whitening_seq.append(s0)
        lfsr = [new_s8] + lfsr[:-1]
    return np.array([1 if bit == 0 else -1 for bit in whitening_seq], dtype=np.int8)


WHITENING_SIGNS = _whitening_signs()


def dewhiten(symbol_seq):
    if len(symbol_seq) < 192:
        return symbol_seq

    output_seq = np.asarray(symbol_seq, dtype=np.int8).copy()
    output_seq[10:] = output_seq[10:] * WHITENING_SIGNS
    return output_seq


def dewhiten_soft(values):
    """dewhiten for float (soft) symbol values."""
    output = np.array(values, dtype=np.float64)
    if len(output) >= 192:
        output[10:] *= WHITENING_SIGNS
    return output