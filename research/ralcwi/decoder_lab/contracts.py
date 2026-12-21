# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Stage boundaries keep empirical coordinates, parameters and PCM distinct."""
from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np


@dataclass
class FrameBatch:
    payloads: np.ndarray
    original_payloads: np.ndarray
    packet_seconds: np.ndarray
    accepted: np.ndarray
    reasons: list[str]
    coordinates: np.ndarray
    coordinate_positions: np.ndarray
    protected_coordinate_count: int
    correction_reports: list[dict]
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def frame_seconds(self):
        return self.packet_seconds[:, None] + np.arange(4)[None, :] * .02


@dataclass
class ParameterBatch:
    seconds: np.ndarray
    pitch_hz: np.ndarray
    level_dbfs: np.ndarray
    voicing: np.ndarray
    valid: np.ndarray
    envelope_db: np.ndarray | None
    envelope_hz: np.ndarray | None
    reasons: list[str]
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class AudioResult:
    samples: np.ndarray
    sample_rate: int
    metadata: dict[str, Any]


class FrameDecoder(Protocol):
    def decode(self, payloads, packet_seconds, *, soft_values=None, control_ok=None, agreement=None) -> FrameBatch: ...


class ParameterDecoder(Protocol):
    def restore(self, frames: FrameBatch) -> ParameterBatch: ...


class Synthesizer(Protocol):
    def synthesize(self, parameters: ParameterBatch) -> AudioResult: ...

