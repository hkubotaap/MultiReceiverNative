# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The protocol service's per-frame decoding in C (native_ui/src/protocol_core.c) against app/core/protocol.

protocol_core is a plain C library (no Python API) for the coming C protocol service; these tests load it with
ctypes and compare it function by function with the Python code on random frames and on encoded sync bursts
and traffic frames with noise."""
import ctypes
import types
import json
from pathlib import Path

import numpy as np
import pytest

from core.protocol import viterbi
from core.protocol.dewhiten import WHITENING_SIGNS, dewhiten, dewhiten_soft
from core.protocol.frame_layout import (FRAME_STRUCTURE, decode_soft_symbols, parse_frame_symbols,
                                        quantize_float_symbols, soft_bit_values, split_soft_bits)
from core.protocol.pich import decode_pich, decode_sync_pich, encode_coded_tch
from core.protocol.rich import decode_rich
from core.protocol.sacch import decode_sacch
from core.protocol.tch import block_strings_to_payloads_3600, split_traffic_blocks

NATIVE = Path(__file__).resolve().parents[1] / "core" / "native"


class Rich(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int) for name in ("f", "res1", "res2", "m", "d", "parity", "parity_ok")]


class Sacch(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int) for name in ("f", "wr", "msg_type", "call_stat", "user_code", "maker_code",
                                                    "crc_ok")] + [
        ("crc_recv", ctypes.c_uint8 * 6), ("crc_calc", ctypes.c_uint8 * 6), ("bit_errors", ctypes.c_int)]


class Pich(ctypes.Structure):
    _fields_ = [("csm", ctypes.c_char * 10), ("reserve", ctypes.c_uint8 * 44), ("crc_ok", ctypes.c_int),
                ("crc_recv", ctypes.c_uint8 * 12), ("crc_calc", ctypes.c_uint8 * 12), ("bit_errors", ctypes.c_int),
                ("reserve_assumed", ctypes.c_int), ("list_rank", ctypes.c_int)]


@pytest.fixture(scope="module")
def lib():
    manifest = NATIVE / "protocol_core.json"
    if not manifest.is_file():
        pytest.skip("protocol_core not built")
    library = ctypes.CDLL(str(NATIVE / json.loads(manifest.read_text())["library"]))
    vp = ctypes.c_void_p
    library.pc_frame_soft.argtypes = [vp, ctypes.c_int, vp, vp]
    library.pc_frame_hard.argtypes = [vp, ctypes.c_int, vp]
    library.pc_rich.argtypes = [vp, vp]
    library.pc_sacch.argtypes = [vp, vp, vp]
    library.pc_pich.argtypes = [vp, vp, ctypes.c_int, vp]
    library.pc_sync_pich.argtypes = [vp, vp, vp]
    library.pc_tch_payloads.argtypes = [vp, vp]
    library.pc_viterbi.argtypes = [vp, ctypes.c_int, ctypes.c_int, vp, vp]
    library.pc_list_viterbi.argtypes = [vp, ctypes.c_int, ctypes.c_int, vp, ctypes.c_int, vp, vp]
    return library


def bit_array(text):
    return np.frombuffer(text.encode("ascii"), np.uint8) - 48


def bit_text(array):
    return "".join("1" if b else "0" for b in array)


def frame_soft(lib, symbols, inverted):
    bits, soft = np.zeros(384, np.uint8), np.zeros(384, np.float64)
    symbols = np.ascontiguousarray(symbols, np.int8)
    lib.pc_frame_soft(symbols.ctypes.data, int(inverted), bits.ctypes.data, soft.ctypes.data)
    return bits, soft


def python_frame(symbols, inverted):
    soft = decode_soft_symbols(symbols) * (-1 if inverted else 1)
    fields = parse_frame_symbols(dewhiten(quantize_float_symbols(soft)))
    soft_fields = split_soft_bits(soft_bit_values(dewhiten_soft(soft)))
    return fields, soft_fields


def sacch_dict(s):
    return {"F": s.f, "Wr": s.wr, "MsgType": s.msg_type, "CallStat": s.call_stat, "UserCode": s.user_code,
            "MakerCode": s.maker_code, "CRC_OK": bool(s.crc_ok), "CRC_Recv": bit_text(s.crc_recv),
            "CRC_Calc": bit_text(s.crc_calc), "BitErrors": s.bit_errors}


def pich_dict(p):
    out = {"CSM": p.csm.decode(), "Reserve": bit_text(p.reserve), "CRC_OK": bool(p.crc_ok),
           "CRC_Recv": bit_text(p.crc_recv), "CRC_Calc": bit_text(p.crc_calc),
           "BitErrors": None if p.bit_errors < 0 else p.bit_errors}
    if p.reserve_assumed:
        out["ReserveAssumed"] = True
    if p.list_rank >= 0:
        out["ListRank"] = p.list_rank
    return out


def same_sync(got, expected):
    """decode_sync_pich results equal, the list decode's rank included (both sort paths stably)."""
    return got == expected


def frame_symbols(bits, rng, noise):
    """Soft symbols (int8, 1/16 units) of a frame whose dewhitened bits are ``bits`` (384), with noise."""
    pairs = bits.reshape(192, 2)
    level = np.select([(pairs[:, 0] == 0) & (pairs[:, 1] == 0), (pairs[:, 0] == 0) & (pairs[:, 1] == 1),
                       (pairs[:, 0] == 1) & (pairs[:, 1] == 0)], [1, 3, -1], -3).astype(np.float64)
    level[10:] *= WHITENING_SIGNS
    return np.clip(np.round((level + rng.normal(0, noise, 192)) * 16), -127, 127).astype(np.int8)


def sync_burst_bits(rng, decimal=True):
    csm = rng.integers(0, 10 if decimal else 16, 9)
    message = [int(b) for digit in csm for b in format(int(digit), "04b")] + [0] * 44
    bits = rng.integers(0, 2, 384).astype(np.uint8)
    bits[20:36] = [0, 0, 0, 0, 0, 0, 1, 1, 0, 0, 0, 0, 0, 0, 1, 1]     # RICH F=0, M=4 (+ parity)
    bits[96:240] = bit_array(encode_coded_tch(message))
    bits[240:384] = bit_array(encode_coded_tch([0] * 80))
    return bits


@pytest.mark.parametrize("seed", range(4))
def test_frames_rich_sacch_pich_and_payloads(lib, seed):
    rng = np.random.default_rng(seed)
    for case in range(400):
        kind = case % 4
        if kind == 0:
            symbols = rng.integers(-127, 128, 192).astype(np.int8)
        else:
            bits = sync_burst_bits(rng, decimal=kind != 3) if kind != 2 else rng.integers(0, 2, 384).astype(np.uint8)
            symbols = frame_symbols(bits, rng, rng.choice([0.0, 0.3, 0.6, 0.9]))
        inverted = bool(case % 5 == 0)
        fields, soft_fields = python_frame(symbols, inverted)
        bits, soft = frame_soft(lib, symbols, inverted)
        assert bit_text(bits) == "".join(fields[name] for name, _ in FRAME_STRUCTURE)
        assert soft.tobytes() == np.concatenate([soft_fields[name] for name, _ in FRAME_STRUCTURE]).tobytes()
        rich = Rich()
        lib.pc_rich(np.ascontiguousarray(bits[20:36]).ctypes.data, ctypes.byref(rich))
        expected = decode_rich(fields["RICH"])
        assert (rich.f, rich.res1, rich.res2, rich.m, rich.d, rich.parity, bool(rich.parity_ok)) == tuple(
            expected[k] for k in ("F", "Res1", "Res2", "M", "D", "Parity", "Parity_OK"))
        for use_soft in (False, True):
            sacch = Sacch()
            s60 = np.ascontiguousarray(soft[36:96]) if use_soft else None
            assert lib.pc_sacch(np.ascontiguousarray(bits[36:96]).ctypes.data, s60.ctypes.data if use_soft else None,
                                ctypes.byref(sacch)) == 0
            assert sacch_dict(sacch) == decode_sacch(fields["SACCH"], soft_fields["SACCH"] if use_soft else None)
            for reserve_zero in ((False, True) if use_soft else (False,)):
                pich = Pich()
                s144 = np.ascontiguousarray(soft[96:240])
                assert lib.pc_pich(np.ascontiguousarray(bits[96:240]).ctypes.data, s144.ctypes.data if use_soft else None,
                                   int(reserve_zero), ctypes.byref(pich)) == 0
                assert pich_dict(pich) == decode_pich(fields["TCH1"], soft_fields["TCH1"] if use_soft else None,
                                                      reserve_zero)
        sync = Pich()
        assert lib.pc_sync_pich(bits.ctypes.data, soft.ctypes.data, ctypes.byref(sync)) == 0
        assert same_sync(pich_dict(sync), decode_sync_pich(fields, soft_fields))
        payloads = np.zeros(36, np.uint8)
        lib.pc_tch_payloads(bits.ctypes.data, payloads.ctypes.data)
        assert payloads.tobytes() == b"".join(block_strings_to_payloads_3600(split_traffic_blocks(fields)))


def test_sync_bursts_reach_the_assumed_and_list_decodes(lib):
    """Weak sync bursts: the reserve-zero and the list decode branches are taken, and agree."""
    rng = np.random.default_rng(11)
    seen = set()
    for case in range(1500):
        bits = sync_burst_bits(rng)
        symbols = frame_symbols(bits, rng, rng.choice([0.7, 0.85, 1.0]))
        fields, soft_fields = python_frame(symbols, False)
        cbits, soft = frame_soft(lib, symbols, False)
        sync = Pich()
        lib.pc_sync_pich(cbits.ctypes.data, soft.ctypes.data, ctypes.byref(sync))
        expected = decode_sync_pich(fields, soft_fields)
        got = pich_dict(sync)
        assert same_sync(got, expected)
        seen.add("list" if "ListRank" in expected else "assumed" if expected.get("ReserveAssumed") else
                 "plain ok" if expected["CRC_OK"] else "failed")
    assert {"plain ok", "assumed", "list"} <= seen


def test_viterbi_matches(lib):
    rng = np.random.default_rng(3)
    for case in range(300):
        steps = int(rng.integers(10, 120))
        info = int(rng.integers(1, steps + 1))
        values = (rng.integers(-40, 41, 2 * steps) / 16).astype(np.float64)
        values[rng.random(2 * steps) < 0.1] = 0.0
        zero = sorted(set(rng.integers(0, info, rng.integers(0, 4)).tolist()))
        expected_bits, expected_errors = viterbi.decode(values, steps, info, zero)
        flags = np.zeros(steps, np.uint8)
        flags[zero] = 1
        bits = np.zeros(steps, np.uint8)
        errors = lib.pc_viterbi(values.ctypes.data, steps, info, flags.ctypes.data, bits.ctypes.data)
        assert (bits[:info].tolist(), errors) == (expected_bits, expected_errors)


# ---- per-call state and candidate selection --------------------------------------------------------------

from core.protocol import dual_select, sacch_known  # noqa: E402
from core.protocol.sacch import _sacch_result  # noqa: E402
from core.protocol.voice_gaps import VoiceGapTracker  # noqa: E402


class Known(ctypes.Structure):
    _fields_ = [("key", ctypes.c_uint32 * 8), ("word", ctypes.c_uint64 * 8), ("seen", ctypes.c_int * 8),
                ("count", ctypes.c_int), ("matched", ctypes.c_int)]


def bind_state(lib):
    vp = ctypes.c_void_p
    lib.pc_known_clear.argtypes = [vp]
    lib.pc_sacch_known.argtypes = [vp, vp, vp, vp, vp]
    lib.pc_gaps_new.restype = vp
    lib.pc_gaps_free.argtypes = [vp]
    lib.pc_gaps_frame.argtypes = [vp, ctypes.c_int, ctypes.c_int]
    lib.pc_gaps_non_voice.argtypes = [vp, ctypes.c_int]
    lib.pc_gaps_voice.argtypes = [vp, ctypes.c_int, ctypes.c_longlong]
    lib.pc_gaps_recovered.argtypes = [vp, ctypes.c_int, ctypes.c_longlong]
    lib.pc_gaps_gap_ms.argtypes = [vp, ctypes.c_int, ctypes.c_longlong, vp]
    lib.pc_set_ralcwi_checks.argtypes = [vp, vp, ctypes.c_int]
    lib.pc_score.argtypes = [vp, ctypes.c_int, vp, vp]
    lib.pc_resolve.argtypes = [vp, ctypes.c_int, ctypes.c_int, vp]


def sacch_word(rng):
    """The 60 coded bits of a random SACCH message with a correct CRC."""
    message = rng.integers(0, 2, 26).tolist()
    crc = [int(b) for b in _sacch_result(message + [0] * 6, 0)["CRC_Calc"]]
    return bit_array(sacch_known.encode_sacch_bits(message + crc))


def known_state(known):
    return [(int(known.key[i]), int(known.word[i]), int(known.seen[i])) for i in range(known.count)], known.matched


def python_known_state(known):
    keys = [(int("".join(map(str, key)), 2), word, seen) for key, (word, seen) in known.words.items()]
    return keys, known.matched


@pytest.mark.parametrize("seed", range(4))
def test_known_sacch_matches(lib, seed):
    bind_state(lib)
    rng = np.random.default_rng(seed)
    native, python = Known(), sacch_known.KnownSacch()
    words = [sacch_word(rng) for _ in range(rng.integers(1, 12))]
    for step in range(600):
        bits = words[rng.integers(0, len(words))].copy() if rng.random() < 0.9 else rng.integers(0, 2, 60).astype(np.uint8)
        flips = rng.integers(0, 14)
        bits[rng.integers(0, 60, flips)] ^= 1
        soft = ((1 - 2.0 * bits) * rng.integers(1, 48, 60) / 16).astype(np.float64)
        use_soft = rng.random() < 0.5
        if rng.random() < 0.02:
            native.count = 0
            python.clear()
        out, matched = Sacch(), ctypes.c_int()
        lib.pc_sacch_known(np.ascontiguousarray(bits).ctypes.data, soft.ctypes.data if use_soft else None,
                           ctypes.byref(native), ctypes.byref(out), ctypes.byref(matched))
        expected = sacch_known.decode_sacch_known(bit_text(bits), soft if use_soft else None, python)
        got = sacch_dict(out)
        if matched.value:
            got["KnownMatch"] = True
        assert got == expected
        assert known_state(native) == python_known_state(python)


def test_voice_gaps_match(lib):
    bind_state(lib)
    rng = np.random.default_rng(1)
    gaps, python = lib.pc_gaps_new(), VoiceGapTracker()
    now = 10**12
    try:
        for step in range(20000):
            channel = int(rng.integers(1, 5))
            now += int(rng.choice([0, 40_000_000, 80_000_000, 400_000_000, 2_000_000_000, -1000]))
            action = rng.integers(0, 4)
            if action == 0:
                missed = int(rng.integers(0, 5))
                lib.pc_gaps_frame(gaps, channel, missed)
                python.frame(channel, missed)
            elif action == 1:
                lib.pc_gaps_non_voice(gaps, channel)
                python.non_voice(channel)
            elif action == 2:
                ms = ctypes.c_double()
                has = lib.pc_gaps_gap_ms(gaps, channel, now, ctypes.byref(ms))
                assert (ms.value if has else None) == python.gap_ms(channel, now)
                assert lib.pc_gaps_voice(gaps, channel, now) == python.voice(channel, now)
            else:
                assert lib.pc_gaps_recovered(gaps, channel, now) == python.recovered(channel, now)
    finally:
        lib.pc_gaps_free(gaps)


FEC_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_uint8), ctypes.c_void_p)


@pytest.fixture
def selection(lib):
    bind_state(lib)
    lib.pc_set_fec.argtypes = [FEC_CALLBACK, ctypes.c_void_p]
    from core.audio.ambe_adapter import fec_demod_with_errors

    def c0(block, _context):
        try:
            return fec_demod_with_errors(bytes(block[:9])).c0_errors
        except Exception:
            return -1
    callback = FEC_CALLBACK(c0)
    lib.pc_set_fec(callback, None)
    checks = dual_select._ralcwi_checks
    if checks is None:
        dual_select.ralcwi_check_errors({"TCH1": "0" * 144, "TCH2": "0" * 144})
        checks = dual_select._ralcwi_checks
    if checks:
        matrix = np.ascontiguousarray(checks[0], np.uint8)
        parity = np.ascontiguousarray(checks[1] % 2, np.uint8)
        lib.pc_set_ralcwi_checks(matrix.ctypes.data, parity.ctypes.data, matrix.shape[0])
    yield lib
    lib.pc_set_fec(FEC_CALLBACK(), None)
    lib.pc_set_ralcwi_checks(None, None, 0)


def traffic_bits(rng, word):
    bits = rng.integers(0, 2, 384).astype(np.uint8)
    rich = [1, 0, 0, 1, 0, 1, 1, 0] if rng.random() < 0.8 else rng.integers(0, 2, 8).tolist()   # F=1, M=3 ...
    rich[7] = sum(rich[:7]) % 2 if rng.random() < 0.9 else 1 - sum(rich[:7]) % 2
    bits[20:36] = np.repeat(rich, 2)
    bits[36:96] = word
    return bits


@pytest.mark.parametrize("seed", range(3))
def test_candidate_selection_matches(selection, seed):
    lib = selection
    rng = np.random.default_rng(seed)
    words = [sacch_word(rng) for _ in range(3)]
    native, python = Known(), sacch_known.KnownSacch()
    for step in range(300):
        count = int(rng.integers(1, 5))
        inverted = bool(rng.random() < 0.25)
        candidates = []
        for _ in range(count):
            bits = traffic_bits(rng, words[rng.integers(0, 3)]) if rng.random() < 0.85 else sync_burst_bits(rng)
            candidates.append(frame_symbols(bits, rng, rng.choice([0.0, 0.4, 0.8, 1.2])))
        symbols = np.ascontiguousarray(np.concatenate(candidates), np.int8)
        score = (ctypes.c_int * 3)()
        lib.pc_score(symbols.ctypes.data, int(inverted), ctypes.byref(native), score)
        assert tuple(score) == dual_select._score(candidates[0], inverted, python)
        best = lib.pc_resolve(symbols.ctypes.data, count, int(inverted), ctypes.byref(native))
        packet = types.SimpleNamespace(flags=dual_select.FRAME_FLAG_DUAL | (dual_select.FRAME_FLAG_INVERTED if inverted else 0),
                                       symbols=symbols, channel_id=1)
        expected = resolve_index(packet, python, candidates)
        assert best == expected
        assert known_state(native) == python_known_state(python)


def resolve_index(packet, known, candidates):
    """Which candidate dual_select.resolve keeps (it returns the packet with that candidate's symbols)."""
    import dataclasses

    @dataclasses.dataclass
    class P:
        flags: int
        symbols: np.ndarray
        channel_id: int
    chosen = dual_select.resolve(P(packet.flags, packet.symbols, packet.channel_id), known)
    matches = [i for i, c in enumerate(candidates) if np.array_equal(c, chosen.symbols)]
    return matches[0]
