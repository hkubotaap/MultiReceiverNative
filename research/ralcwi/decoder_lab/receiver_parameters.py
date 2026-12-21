# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Stage-2 plug-in for sparse observations of the actual radio's output pitch."""
from collections import Counter

import numpy as np

from .contracts import ParameterBatch
from .features import candidate_features
from .learning import MeanTable


class ReceiverPitchParameterDecoder:
    """Only measured indices are restored; gain, envelope and voicing stay unknown."""
    def __init__(self, profile):
        if profile.get("schema") != "ralcwi-receiver-pitch-observation-v1":
            raise ValueError("Unsupported receiver-observation profile")
        self.profile = profile
        self.table = MeanTable.from_dict(profile["pitch_table"])
        if self.table.units != "receiver_output_f0_hz":
            raise ValueError("Expected measured receiver-output pitch units")

    def restore(self, frames):
        if frames.metadata["matrix_sha256"] != self.profile["matrix_sha256"]:
            raise ValueError("Empirical matrix differs from receiver-observation profile")
        features = candidate_features(frames, self.profile["layout"])
        values, labels = self.table.predict(features["pitch_codes"])
        pitch = values[..., 0].ravel()
        quiet = np.frombuffer(bytes.fromhex(self.profile["quiet_input_payload_hex"]), np.uint8)
        is_quiet = np.repeat(np.all(frames.payloads == quiet, axis=1), 4)
        valid = np.repeat(frames.accepted, 4) & ~is_quiet
        reasons = []
        for i in range(len(pitch)):
            if not valid[i]:
                reasons.append("quality_rejected_or_measured_quiet")
            elif not np.isfinite(pitch[i]):
                reasons.append("receiver_pitch_code_not_observed")
            else:
                reasons.append("observed_receiver_pitch_mean_other_parameters_unknown")
        return ParameterBatch(frames.frame_seconds.ravel(), pitch, np.full(len(pitch), np.nan),
                              np.full(len(pitch), np.nan), valid, None, None, reasons,
                              {"parameter_decoder": "receiver_output_pitch_observations",
                               "pitch_sources": dict(Counter(labels.ravel())),
                               "reference_audio_role": "receiver_speaker_microphone",
                               "same_record_used_to_fit_table": True, "new_independent_transmission_validation": False,
                               "pitch_interpolation_used": False, "audio_gain_decoded": False,
                               "voicing_decoded": False, "envelope_decoded": False,
                               "manufacturer_codebook_recovered": False, "speech_decoder_complete": False})
