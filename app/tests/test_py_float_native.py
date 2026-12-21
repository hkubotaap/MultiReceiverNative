# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Python's float repr, json.dumps floats and round() in C (core/rf/chanbank/py_float.c), for the RF program's
status texts, against Python on many doubles of every magnitude and on the edges of the formats."""
import ctypes
import json
import math
import struct

import numpy as np
import pytest

from core.rf import native


@pytest.fixture(scope="module")
def lib():
    try:
        library = native.load_library()
    except OSError:
        library = None
    if library is None or not hasattr(library, "pf_repr"):
        pytest.skip("chanbank.dll without py_float.c")
    library.pf_repr.argtypes = [ctypes.c_double, ctypes.c_char_p, ctypes.c_int]
    library.pf_json.argtypes = [ctypes.c_double, ctypes.c_char_p, ctypes.c_int]
    library.pf_round.argtypes = [ctypes.c_double, ctypes.c_int]
    library.pf_round.restype = ctypes.c_double
    return library


def c_text(function, value):
    out = ctypes.create_string_buffer(64)
    function(value, out, 64)
    return out.value.decode()


EDGES = [0.0, -0.0, 1.0, -1.0, 0.1, 0.5, 1e16, 9999999999999998.0, 1e15, 123456789012345678.0, 1e-4, 1e-5,
         0.0001, 0.00012345, 5e-324, 1.7976931348623157e308, 2.5, 100.0, 49.6, -18.0, 0.001, 1 / 3, 2 / 3,
         math.pi, 1e22, 1e23, 4.35, 0.3, -36.000000000000004]


def test_repr_and_json(lib):
    rng = np.random.default_rng(0)
    values = EDGES + [math.inf, -math.inf, math.nan]
    values += list(rng.uniform(-1e3, 1e3, 3000)) + list(10.0 ** rng.uniform(-320, 308, 3000))
    values += [struct.unpack("<d", rng.bytes(8))[0] for _ in range(3000)]
    values += [round(float(v), 2) for v in rng.uniform(-80, 10, 2000)]
    for value in map(float, values):
        if math.isfinite(value) or math.isinf(value):
            assert c_text(lib.pf_repr, value) == repr(value), value
        assert c_text(lib.pf_json, value) == json.dumps(value), value


def test_round(lib):
    rng = np.random.default_rng(1)
    for value in list(map(float, rng.uniform(-100, 100, 5000))) + [0.125, 0.375, 2.675, -1.005, 1e17, -0.0]:
        for digits in (0, 1, 2):
            assert lib.pf_round(value, digits) == round(value, digits), (value, digits)
