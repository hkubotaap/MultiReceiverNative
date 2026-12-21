# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Package 5 in C (native_ui/src/receive_core_py.c via core.native_receive) against the Python reference."""
import random

import pytest

from core import native_receive
from core.audio import ambe_adapter
from core.audio.independent_ambe import _load as ambe2_module

bound = ambe_adapter._fec_library()
needs_native = pytest.mark.skipif(bound is None, reason='Build the native UI first; the AMBE+2 decoder is required')


def blocks(rng, count):
    """Random 9-byte blocks plus valid DIBIT36 codewords with 0..6 flipped bits (low error counts, every u)."""
    bitio = ambe2_module().bitio
    out = [bytes(rng.getrandbits(8) for _ in range(9)) for _ in range(count)]
    for _ in range(count):
        u = [rng.getrandbits(12), rng.getrandbits(12), rng.getrandbits(11), rng.getrandbits(14)]
        code = bytearray(bitio.c_to_dibit36(bitio.encode_u(u)))
        for bit in rng.sample(range(72), rng.randrange(0, 7)):
            code[bit >> 3] ^= 0x80 >> (bit & 7)
        out.append(bytes(code))
    return out


@needs_native
def test_fec_reports_match_the_reference():
    rng = random.Random(10)
    payloads = blocks(rng, 30000)
    errors = set()
    for payload in payloads:
        got = ambe_adapter.fec_demod_with_errors(payload)
        assert got == ambe_adapter._reference_fec_demod_with_errors(payload), payload.hex()
        assert type(got) is ambe_adapter.FecResult
        errors.add((got.c0_errors, got.total_errors))
    assert {(0, 0), (1, 1), (4, 4)} <= errors or len(errors) > 10   # low and high error counts both covered
    # the batch form, bytearray input, and input left to the reference
    assert ambe_adapter.fec_demod_blocks(payloads[:400]) == [
        ambe_adapter._reference_fec_demod_with_errors(p) for p in payloads[:400]]
    assert ambe_adapter.fec_demod_with_errors(bytearray(payloads[5])) == \
        ambe_adapter._reference_fec_demod_with_errors(payloads[5])
    assert ambe_adapter.fec_demod_with_errors(list(payloads[6])) == \
        ambe_adapter._reference_fec_demod_with_errors(payloads[6])
    for bad in (b'', bytes(8), bytes(10)):
        with pytest.raises(ValueError):
            ambe_adapter.fec_demod_with_errors(bad)
    assert bound.fec_reports([payloads[0], b'x']) is NotImplemented
    assert ambe_adapter.fec_demod_blocks([payloads[0], list(payloads[1])]) == [
        ambe_adapter._reference_fec_demod_with_errors(payloads[0]),
        ambe_adapter._reference_fec_demod_with_errors(payloads[1])]


@needs_native
def test_voice_playback_output_is_unchanged(monkeypatch):
    """The same packets decode to the same PCM, actions and payloads with and without the C FEC."""
    import numpy as np
    from core.audio.voice_playback import VoicePlayback
    from ipc.message_schema import VOICE_FORMAT_RAW_3600, VoiceBurstPacket
    rng = random.Random(11)
    stream = blocks(rng, 600)
    rng.shuffle(stream)
    packets = []
    for index in range(len(stream) // 4):
        quality = {"crc_ok": True, "parity_ok": True, "mode": 3, "missed": rng.choice([0, 0, 0, 1])}
        packets.append(VoiceBurstPacket(index, 1, 0, 0, index, VOICE_FORMAT_RAW_3600,
                                        b''.join(stream[4 * index:4 * index + 4]), quality))

    def run():
        decoder = VoicePlayback()
        outputs = []
        for packet in packets:
            pcm, payloads = decoder.decode(packet, 0, {})
            outputs.append((np.asarray(pcm).tobytes(), list(payloads), list(decoder.recording_actions),
                            decoder.last_reason))
        decoder.close()
        return outputs

    native = run()
    monkeypatch.setattr(ambe_adapter, '_native_fec', False)
    assert run() == native


@needs_native
def test_soft_quality_check_matches_the_reference(monkeypatch):
    from core.audio.independent_ambe import IndependentAmbe
    bitio = ambe2_module().bitio
    rng = random.Random(12)
    engine = IndependentAmbe()
    cases = []
    for _ in range(20000):
        u = [rng.getrandbits(12), rng.getrandbits(12), rng.getrandbits(11), rng.getrandbits(14)]
        soft = bytes(bitio.c_to_dibit36(bitio.encode_u(u)))
        raw = bytearray(soft)
        for bit in rng.sample(range(72), rng.randrange(0, 9)):
            raw[bit >> 3] ^= 0x80 >> (bit & 7)
        kind = rng.random()
        if kind < .1:
            soft = bytes(rng.getrandbits(8) for _ in range(9))   # not a codeword
        elif kind < .15:
            soft = bytes(raw)                                      # the raw block itself
        cases.append((bytes(raw), soft))
    native = [engine.soft_quality_bad(raw, soft) for raw, soft in cases]
    monkeypatch.setattr(ambe_adapter, '_native_fec', False)
    reference = [engine.soft_quality_bad(raw, soft) for raw, soft in cases]
    assert native == reference
    assert {True, False, None} <= set(native)
