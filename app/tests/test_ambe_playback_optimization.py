# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Production optimization must preserve PCM, state, exceptions and diagnostics."""
import ctypes
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from vendor.ambe2 import bitio, fast
from vendor.ambe2_baseline import fast as baseline


def events():
    rng = np.random.default_rng(20261017)
    stream = []
    for index in range(160):
        b = [int(rng.integers(0, top)) for top in (120, 32, 32, 512, 128, 32, 16, 16, 8)]
        if index % 17 == 0:
            b[0] = 124
        if index % 23 == 0:
            b[0] = 120
        info = bitio.u_to_info49(bitio.b_to_u(b))
        mode = index % 4
        if mode == 0:
            stream.append(dict(data=info, fmt="INFO49", declared_clean=True))
        elif mode == 1:
            stream.append(dict(data=bitio.info49_to_t49(info), fmt="T49", quality=(0, 0, False)))
        else:
            words = bitio.encode_u(bitio.info49_to_u(info))
            words[0] ^= (1 << 13) if index % 7 else 0b1111
            fmt = "DIBIT36" if mode == 2 else "CODE72"
            data = bitio.c_to_dibit36(words) if mode == 2 else bitio.c_to_code72(words)
            stream.append(dict(data=data, fmt=fmt))
        if index % 29 == 0:
            stream.extend([dict(missing=True)] * 5)
    # Single, dual and zero tones, then voice, soft FEC and a mute run.
    for tone_id in (64, 128, 255):
        ad = 80
        u = ((63 << 6) | (ad >> 1), (tone_id << 4) | (tone_id >> 4),
             ((tone_id & 15) << 7) | (tone_id >> 1),
             ((tone_id & 1) << 13) | (tone_id << 5) | ((ad & 1) << 4))
        stream.append(dict(data=bitio.u_to_info49(u), fmt="INFO49", declared_clean=True))
    clean = bitio.c_to_dibit36(bitio.encode_u((0, 0, 0, 0)))
    damaged_words = bitio.dibit36_to_c(clean)
    damaged_words[0] ^= 1 << 17
    stream.append(dict(data=bitio.c_to_dibit36(damaged_words), soft_codeword=clean))
    stream.extend([dict(missing=True)] * 6)
    return stream


def state_bytes(decoder, state_class=fast.State):
    raw = state_class()
    decoder._lib.ambe2_get_state(decoder._h, ctypes.byref(raw))
    return bytes(raw)


def test_original_snapshot_is_unchanged():
    folder = Path(baseline.__file__).parent
    snapshot = json.loads((folder / "snapshot.json").read_text())
    for name, digest in snapshot["files_sha256"].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest, name


def test_playback_full_and_frozen_baseline_are_bit_identical_across_stream_events():
    old, diagnostic, playback = baseline.Decoder(), fast.Decoder(), fast.Decoder()
    retained = []
    for event in events():
        a, b, c = old.decode(**event), diagnostic.decode(**event), playback.decode_playback(**event)
        np.testing.assert_array_equal(a.pcm, b.pcm)
        np.testing.assert_array_equal(a.pcm, c.pcm)
        np.testing.assert_array_equal(a.pcm_float, b.pcm_float)
        assert a.meta == b.meta == c.meta
        assert c.action == a.meta["action"]
        assert state_bytes(old, baseline.State) == state_bytes(diagnostic) == state_bytes(playback)
        retained.append((c, c.pcm.copy(), dict(c.meta)))
    for result, pcm, metadata in retained:
        np.testing.assert_array_equal(result.pcm, pcm)
        assert result.meta == metadata
    assert playback._float is None


def test_lazy_metadata_is_only_built_when_read_and_buffers_are_owned(monkeypatch):
    d = fast.Decoder()
    info = bytes(7)
    result = d.decode_playback(info, "INFO49", declared_clean=True)
    original_pcm = result.pcm.copy()
    assert result._meta is None
    d.decode_playback(missing=True)
    np.testing.assert_array_equal(result.pcm, original_pcm)
    assert result.meta["frame_index"] == 0
    assert result.meta is result.meta
    assert d._float is None
    from core.audio.independent_ambe import IndependentAmbe
    engine = IndependentAmbe()
    raw = bitio.c_to_dibit36(bitio.encode_u((0, 0, 0, 0)))
    engine.decode_raw(raw)
    assert engine._last_result._meta is None
    assert engine.last_meta["action"] == "VOICE"
    assert engine._last_result._meta is not None


@pytest.mark.parametrize("event", [{"data": b"x"}, {"data": bytes(7), "fmt": "UNKNOWN"},
                                    {"data": bytes(9), "soft_codeword": b"x"}])
def test_rejected_playback_input_preserves_state(event):
    decoder = fast.Decoder()
    before = state_bytes(decoder)
    with pytest.raises(fast.InputInvalid):
        decoder.decode_playback(**event)
    assert before == state_bytes(decoder)


def phase_from_envelope(magnitude, length):
    def envelope(h):
        h = abs(h)
        if h == 0:
            return 0.0
        if h > length:
            return np.log2(max(magnitude[length], 1e-6)) - .72 * (h - length)
        return np.log2(max(magnitude[h], 1e-6))
    return np.array([0.0] + [.44 * sum((envelope(h + k) - envelope(h - k)) / k
                                      for k in range(1, 20, 2)) for h in range(1, 57)])


def test_phase_experiment_matches_its_equations_and_preserves_nonphase_state():
    reference, phase = fast.Decoder(), fast.Decoder(phase=True)
    changed = False
    for event in events():
        a = reference.decode_playback(**event)
        b = phase.decode_playback(**event)
        assert a.action == b.action
        assert b.meta["profile"] == fast.PHASE_PROFILE_ID
        assert b.meta["synthesis_experimental"] is True
        original, modified = reference.state, phase.state
        for name, _ctype in fast.State._fields_:
            if name not in ("phi", "psi"):
                np.testing.assert_array_equal(getattr(original, name), getattr(modified, name), err_msg=name)
        if b.meta.get("Luv") is not None:
            expected = phase_from_envelope(modified.prev_E, modified.prev_L)
            np.testing.assert_allclose(modified.phi[1:] - modified.psi[1:], expected[1:], atol=1e-10)
        if a.action in ("TONE", "ZERO_TONE", "MUTED"):
            np.testing.assert_array_equal(a.pcm, b.pcm)
        changed |= not np.array_equal(a.pcm, b.pcm)
    assert changed


def test_comparison_exposes_the_saved_and_adopted_versions():
    from core.analysis.codec_comparison import codec_status, compare
    from core.analysis.ambe_voice import VoiceBurst
    raw = bitio.c_to_dibit36(bitio.encode_u((0, 0, 0, 0)))
    rows = {row["id"]: row for row in codec_status()}
    assert rows["independent-phase"]["available"] and rows["independent-phase"]["default_selected"]
    assert not rows["independent-c"]["default_selected"]
    result = compare([VoiceBurst((raw,) * 4, 1, 3, True)],
                     ["independent-c", "independent-baseline", "independent-phase"])
    modern, old, candidate = result["codecs"]
    assert "error" not in candidate
    assert modern["pcm_sha256"] == old["pcm_sha256"]
    assert candidate["pcm_sha256"] != old["pcm_sha256"]


def test_reference_playback_adapter_preserves_raw_soft_t49_missing_and_rejection_fallback(monkeypatch):
    from core.audio.independent_ambe import IndependentAmbe
    monkeypatch.setenv("STD_T98_AMBE2_BACKEND", "c")
    current, previous = IndependentAmbe(shelf=False), baseline.Decoder()
    for event in events():
        if event.get("missing"):
            expected = previous.decode(missing=True)
            np.testing.assert_array_equal(current.missing(1), expected.pcm)
        elif event.get("soft_codeword"):
            expected = previous.decode(**event)
            actual, action = current.decode_raw(event["data"], event["soft_codeword"])
            np.testing.assert_array_equal(actual, expected.pcm)
            assert action == expected.meta["action"]
        elif event.get("fmt") in ("INFO49", "T49"):
            info = event["data"] if event["fmt"] == "INFO49" else bitio.t49_to_info49(event["data"])
            t49 = bitio.info49_to_t49(info)
            expected = previous.decode(t49, "T49", declared_clean=True)
            actual, action = current.decode_clean(t49)
            np.testing.assert_array_equal(actual, expected.pcm)
            assert action == expected.meta["action"]
        else:
            words = (bitio.dibit36_to_c(event["data"]) if event["fmt"] == "DIBIT36"
                     else bitio.code72_to_c(event["data"]))
            raw = bitio.c_to_dibit36(words)
            report = bitio.fec_decode(words)
            info = bitio.u_to_info49(report.u)
            t49 = bitio.info49_to_t49(info)
            expected = previous.decode(t49, "T49", quality=(report.e0, report.e1, report.failure))
            actual, action = current.decode_info(t49, raw)
            np.testing.assert_array_equal(actual, expected.pcm)
            assert action == expected.meta["action"]
        assert current.last_meta == expected.meta
    raw = bitio.c_to_dibit36(bitio.encode_u((0, 0, 0, 0)))
    expected = previous.decode(raw)
    actual, action = current.decode_raw(raw, b"x")
    np.testing.assert_array_equal(actual, expected.pcm)
    assert action == expected.meta["action"] and current.soft_rejects == 1
    assert current.last_meta["quality"] == "HARD_REPORT"
