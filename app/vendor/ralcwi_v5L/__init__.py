# Copyright (C) 2026 RALCWI test codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""ralcwi_v5L: fork of the RALCWI test codec for 符合表(v5L) (partial voicing: voicing-bit-0 subframes with a
voiced pitch code are rendered with a harmonic share read from the table npz, partial_voicing_mix).

RALCWI test codec (research state of the ALINCO DJ-DP10 measurements; not a RALCWI specification).

    from ralcwi import Encoder, CallSynth, load_model
    payload = Encoder().encode(pcm640)          # 8 kHz int16-scale PCM -> 36-byte STD-T98 voice payload
    call = CallSynth(); audio = call.feed(payload)

Encoder / CallSynth are the C port (ralcwi.fast) when the library is built and RALCWI_BACKEND is not
"python"; otherwise the Python reference (ralcwi.encoder, ralcwi.synth). backend() says which.
"""
import os

from .model import DATA_VERSION, PACKET, PAYLOAD_BYTES, RATE, SILENT_LEVEL, SUB, Model, Slot, idx_to_f0
from .model import model as load_model
from . import encoder as _ref_encoder, synth as _ref_synth
from .synth import CONCEAL_PACKETS

__version__ = "1.0.0"


def backend():
    if os.environ.get("RALCWI_BACKEND", "").strip().lower() == "python":
        return "python"
    from . import fast
    return "c" if fast.available() else "python"


if backend() == "c":
    from .fast import CallSynth, Encoder
else:
    CallSynth, Encoder = _ref_synth.CallSynth, _ref_encoder.Encoder
