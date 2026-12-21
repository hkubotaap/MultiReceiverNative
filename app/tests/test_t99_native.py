# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""STD-T99 in C (native_ui/src/t99_core.c) against the Python reference (core.protocol.t99, tokuder_fec)."""
import numpy as np
import pytest

from core.protocol import t99, t99_native, tokuder_fec

pytestmark = pytest.mark.skipif(not t99_native.available(), reason="protocol_core has no t99_* functions")

from tests.test_t99 import END, SACCH, TC1, TC2, air_frame, unhex   # noqa: E402

rng = np.random.default_rng(11)


def corrupt(bits, flips):
    bits = bits.copy()
    bits[20 + rng.choice(364, flips, replace=False)] ^= 1
    return bits


def frames_under_test():
    base = [air_frame("D5DF" + sacch + TC1 + TC2) for sacch in SACCH] + [air_frame(END)]
    out = list(base)
    for frame in base:
        for flips in (1, 3, 8, 20):
            out += [corrupt(frame, flips) for _ in range(6)]
    out += [rng.integers(0, 2, 384).astype(np.uint8) for _ in range(40)]
    return out


def same_frame(python, native):
    assert python.rich == native.rich
    assert python.voice == native.voice and python.control_only == native.control_only
    assert (python.sacch is None) == (native.sacch is None)
    if python.sacch is not None:
        assert python.sacch.crc_ok == native.sacch.crc_ok
        if python.sacch.crc_ok:
            assert python.sacch.bits == native.sacch.bits
    for a, b in zip(python.tch, native.tch):
        assert (a is None) == (b is None) and (a is None or np.array_equal(a, b))
    assert len(python.facch) == len(native.facch)
    for a, b in zip(python.facch, native.facch):
        assert a.crc_ok == b.crc_ok
        if a.crc_ok:
            assert a.bits == b.bits


def test_parse_matches_python_on_clean_noisy_and_random_frames():
    for bits in frames_under_test():
        same_frame(t99.parse(bits), t99_native.parse(bits))


def test_crc32_matches():
    for size in (0, 1, 12, 33):
        data = bytes(rng.integers(0, 256, size, dtype=np.uint8))
        assert t99_native.crc32(data) == t99.crc32(data)


def test_call_state_matches_python_through_the_standard_signals():
    python, native = t99.CallInfo(), t99_native.CallInfo()
    steps = []
    for frame_bits in [air_frame("D5DF" + sacch + TC1 + TC2) for sacch in SACCH] + [air_frame(END)]:
        steps.append(frame_bits)
    now = 10.0
    for bits in steps * 2:
        now += 0.08
        frame_py, frame_c = t99.parse(bits), t99_native.parse(bits)
        python.sacch(frame_py.sacch, frame_py.sacch_mode, now)
        for coded in frame_py.facch:
            python.facch(coded, now)
        native.apply(frame_c, now)
        for name in ("source", "destination", "kind", "group", "emergency", "codec", "last_message", "ended"):
            assert getattr(python, name) == getattr(native, name), name
    assert native.source == "127-0123456" and native.destination == "個別 127-0000654" and native.ended


def test_call_messages_names_and_destinations_match():
    python, native = t99.CallInfo(), t99_native.CallInfo()
    for halves in (("0D96B390FC8E8E8CB100", "8D4E6F2E39A7238A1C00"),     # a name, in order
                   ("8D4E6F2E39A7238A1C00", "0D96B390FC8E8E8CB100"),     # and in the other order
                   ("0D96B390FC8E8E8CB100", "8D4E6F2E39A7238A1D00")):    # CRC wrong
        python, native = t99.CallInfo(), t99_native.CallInfo()
        for index, half in enumerate(halves):
            python.message(unhex(half), 5.0 + index)
            native.message(unhex(half), 5.0 + index)
        assert python.name == native.name
    stale_py, stale_c = t99.CallInfo(), t99_native.CallInfo()
    stale_py.message(unhex("0D96B390FC8E8E8CB100"), 1.0)
    stale_c.message(unhex("0D96B390FC8E8E8CB100"), 1.0)
    stale_py.message(unhex("8D4E6F2E39A7238A1C00"), 9.0)      # the first half is too old
    stale_c.message(unhex("8D4E6F2E39A7238A1C00"), 9.0)
    assert stale_py.name == stale_c.name == ""
    # destinations: the group comes from the SACCH's W, the message from its four parts
    from core.protocol import t102
    for kind, group in ((0b001, 3), (0b001, 0), (0b100, 5), (0b010, 1)):
        python, native = t99.CallInfo(), t99_native.CallInfo()
        message = (list(map(int, f"{kind:03b}00001")) + [int(b) for b in f"{0x7F:07b}{123:021b}{0:07b}{654:021b}"]
                   + [1, 0] + [0] * 6)
        assert len(message) == 72
        for part, structure in enumerate((3, 2, 1, 0)):
            bits = tuple(map(int, f"{structure:02b}{group:06b}")) + tuple(message[18 * part:18 * part + 18])
            for info in (python, native):
                info.sacch(t102.Coded(bits, 0, True), 2, 3.0)
        for name in ("source", "destination", "kind", "group", "emergency", "codec", "last_message"):
            assert getattr(python, name) == getattr(native, name), (kind, group, name)
        assert python.destination


def test_tch_decoding_matches_python_hard_and_soft():
    voice = rng.integers(0, 2, (200, 48)).astype(np.uint8)
    frames = tokuder_fec.encode48(voice)
    noisy = frames.copy()
    for row in noisy:
        row[rng.choice(72, int(rng.integers(0, 9)), replace=False)] ^= 1
    for data in (frames, noisy):
        info_py, distance_py = tokuder_fec.frames_to_info48(data)
        info_c, distance_c = t99_native.frames_to_info48(data)
        assert np.array_equal(info_py, info_c) and np.array_equal(distance_py, distance_c)
    llr = (rng.normal(0, 1, (100, 72)) + np.where(frames[:100] > 0, 2.0, -2.0)).astype(np.float32)
    fixed, distance_py = tokuder_fec.soft_decode(llr)
    info_c, distance_c = t99_native.soft_info48(llr)
    assert np.array_equal(tokuder_fec.info48(fixed), info_c)
    assert np.array_equal(distance_py, distance_c)
