# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Listening respects the explicitly selected plaintext/key without receiver mute."""
from pathlib import Path
import numpy as np
import pytest

from core.audio.offline_render import render
from post_decode import decode_to_pcm


def test_listener_retains_pcm_with_crc_failure_and_secret_header():
    app = Path(__file__).resolve().parents[1]
    workspace = next((p for p in app.parents if (p/"data/processed/jvs-pilot-v1").exists()), None)
    if workspace is None:
        pytest.skip("Local JVS regression fixture unavailable")
    raw = next((workspace/"data/processed/jvs-pilot-v1").glob("jvs007*/raw_frames.bin")).read_bytes()[:12*36]
    frames = [[raw[j:j+9] for j in range(i, i+36, 9)] for i in range(0, len(raw), 36)]
    rows = [{"type": "frame", "F": 1, "rich": {"parityOK": True, "M": 3},
             "sacch": {"crcOK": False, "callStat": 1}, "missed": 0} for _ in frames]
    options = {"speaker_agc": False, "noise_suppression": True, "crc_min_percent": 70,
               "pitch_plc": False, "hq_resampler": False, "soft_voice_fec": False}
    receiver = render(frames, rows, 0, options, secret=True)[0]
    assert not np.any(receiver)
    listener = render(frames, rows, 0, {**options, "listen_preserve_audio": True}, secret=True)[0]
    np.testing.assert_array_equal(listener, np.array(decode_to_pcm(frames, 0), np.int16))
    assert np.any(listener)
