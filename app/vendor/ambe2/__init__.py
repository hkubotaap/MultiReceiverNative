# Copyright (C) 2026 AMBE+2 PC reference codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""Independent AMBE+2 3600x2450 reference codec.

Profile HR-PUBLIC-ALLFRAMES-v1. Not a DVSI implementation; conformance to DVSI/TIA
products is unverified (spec §12.7, U-014). Encoder uses the same wire definition
and codebooks with separately documented PCM analysis (impl/ENCODER.md).
"""
from .bitio import InputInvalid, fec_decode, t49_to_info49, info49_to_t49
from .decoder import (HIGH_BAND_GAIN, PROFILE_ID, RULE_IDS, SHELF_PROFILE_ID, Decoder,
                      DecoderState, FrameResult, NumericInvalid)
from .encoder import ENCODER_PROFILE_ID, EncodedFrame, Encoder, EncoderState

__all__ = ["Decoder", "DecoderState", "FrameResult", "InputInvalid", "NumericInvalid",
           "PROFILE_ID", "RULE_IDS", "SHELF_PROFILE_ID", "HIGH_BAND_GAIN",
           "fec_decode", "t49_to_info49", "info49_to_t49",
           "Encoder", "EncoderState", "EncodedFrame", "ENCODER_PROFILE_ID"]
