# SPDX-License-Identifier: MIT; see native/LICENSE.
"""ctypes boundary for the independent C privacy engine (no Python solver)."""
import ctypes as ct
from functools import lru_cache
import os
from pathlib import Path


class Candidate(ct.Structure):
    _fields_ = [("series", ct.c_uint32), ("code", ct.c_uint32),
                ("correlation", ct.c_int64), ("evidence", ct.c_double)]


class Counts(ct.Structure):
    _fields_ = [("bursts", ct.c_uint64), ("transition_pairs", ct.c_uint64),
                ("candidate_count", ct.c_uint32), ("reserved", ct.c_uint32)]


@lru_cache(maxsize=1)
def library():
    name = "t98_secret.dll" if os.name == "nt" else "libt98_secret.so"
    path = Path(__file__).with_name("native") / name
    try:
        lib = ct.CDLL(str(path))
        lib.t98_secret_abi.restype = ct.c_uint32
        if lib.t98_secret_abi() != 1:
            raise RuntimeError("Unsupported privacy engine ABI")
        byte_p = ct.POINTER(ct.c_uint8)
        word_p = ct.POINTER(ct.c_uint16)
        signatures = {
            "parameters": ([word_p, word_p], ct.c_int),
            "pn": ([ct.c_uint32, ct.c_uint32, byte_p], ct.c_int),
            "xor": ([byte_p, byte_p, byte_p], ct.c_int),
            "evidence": ([ct.c_int64, ct.c_uint64], ct.c_double),
            "create": ([], ct.c_void_p),
            "destroy": ([ct.c_void_p], None),
            "reset": ([ct.c_void_p], ct.c_int),
            "boundary": ([ct.c_void_p], ct.c_int),
            "add": ([ct.c_void_p, byte_p, ct.c_uint32, byte_p], ct.c_int),
            "rank": ([ct.c_void_p, ct.c_int32, ct.POINTER(Candidate), ct.POINTER(Counts)], ct.c_int),
        }
        for suffix, (args, result) in signatures.items():
            function = getattr(lib, "t98_secret_" + suffix)
            function.argtypes, function.restype = args, result
    except (OSError, AttributeError, RuntimeError) as exc:
        raise RuntimeError("C privacy engine unavailable; run python tools/build_secret.py "
                           "from the app directory") from exc
    return lib


def check(status):
    if status == -2:
        raise OverflowError("Privacy search counter overflow")
    if status:
        raise ValueError("Invalid C privacy engine input")


def parameters():
    masks, offsets = (ct.c_uint16 * 16)(), (ct.c_uint16 * 16)()
    check(library().t98_secret_parameters(masks, offsets))
    return tuple(masks), tuple(offsets)


def pn_bits(series, code):
    output = (ct.c_uint8 * 196)()
    check(library().t98_secret_pn(series, code, output))
    return list(output)


def xor_burst(payload, pn):
    if len(payload) != 28 or len(pn) != 196 or any(bit not in (0, 1) for bit in pn):
        raise ValueError("Expected 28 payload bytes and 196 binary PN bits")
    source = (ct.c_uint8 * 28).from_buffer_copy(payload)
    sequence = (ct.c_uint8 * 196)(*pn)
    output = (ct.c_uint8 * 28)()
    check(library().t98_secret_xor(source, sequence, output))
    return bytes(output)
