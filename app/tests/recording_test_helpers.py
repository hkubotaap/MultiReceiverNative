# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Standalone recording fixtures shared with the original receiver tests.

Keep these helpers independent of the legacy lite_app GUI so the native receiver
can exercise the existing library's key-search and playback behavior locally.
"""
import struct
from datetime import datetime

import numpy as np

from core.crypto.pn_sequence import generate_pn_sequence_196
from core.crypto.secret_voice import descramble_burst
from core.secret.onnx_cracker import SecretCracker
from vendor.ambe2 import bitio

DAY = "2026-10-24"
BASE = "20261024_120000_000000_ch31_351218750_alinco"

def write_recording(root, key, plain):
    """Independent 72-bit FEC encoding after scrambling the 49-bit parameters."""
    path = root / "raw" / DAY / (BASE + ".t98raw")
    path.parent.mkdir(parents=True, exist_ok=True)
    header = struct.pack("<8sqqII16sB3x", b"T98RAW03", 351218750, 0, 4, 9,
                         b"201234567", 2 if key else 1)
    pn = generate_pn_sequence_196(key)
    frames = []
    for burst in plain:
        t49 = [(int("".join(map(str, f)), 2) << 7).to_bytes(7, "big") for f in burst]
        cipher = descramble_burst(t49, pn)
        frames.extend(bitio.c_to_dibit36(bitio.encode_u(bitio.info49_to_u(
            bitio.t49_to_info49(p)))) for p in cipher)
    path.write_bytes(header + b"".join(frames))
    return dict(path=path, base=BASE, day=DAY, ch=31, freq=351218750,
                csm="201234567", uc=12, started=datetime(2026, 10, 24, 12),
                seconds=len(plain) * .08, secret=bool(key))

def speech(count):
    rng = np.random.default_rng(42)
    flips = rng.random((count * 4, 49)) < .08
    return np.logical_xor.accumulate(flips, axis=0).astype(np.uint8).reshape(count, 4, 49)

def cracker_for(plain):
    cracker = SecretCracker.__new__(SecretCracker)
    cracker.global_cache, cracker.global_cache_limit = [], 16
    cracker.model_calls = []
    windows = np.array([plain[i:i + 5].reshape(980) for i in range(len(plain) - 4)])

    def logits(inputs):
        cracker.model_calls.append(inputs.shape)
        assert inputs.shape[1] == 980
        good = np.any(np.all(inputs[:, None] == windows[None], axis=2), axis=1)
        return np.stack([np.where(good, 20., -20.), np.zeros(len(inputs))], axis=1)

    cracker._hybrid_logits = logits
    return cracker
