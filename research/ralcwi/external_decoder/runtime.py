# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Bounded multi-call JSON protocol, with explicit call and quality metadata."""
import base64
from dataclasses import dataclass, field, replace
import json
from pathlib import Path
import re
import sys

import numpy as np

LAB = Path(__file__).resolve().parents[1]
ROOT = LAB.parents[1]
sys.path.insert(0, str(ROOT/"app"))
from core.protocol.voice_codec import VOICE_CONTROL_MSG_TYPES, trusted_voice_control
from decoder_lab.frames import EmpiricalFrameDecoder
from decoder_lab.receiver_parameters import ReceiverPitchParameterDecoder
from ralcwi_lab import sha256
from .render import StreamingPitchPreview

DEFAULT_MATRIX = LAB/"results/125740_empirical_constraints.npz"
DEFAULT_PROFILE = LAB/"results/20261030_022808_receiver_audio/receiver_pitch_profile.json"
MAX_INDEX = 1_080_000


class ProtocolError(ValueError):
    pass


def integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ProtocolError(f"{name} must be an integer in {low}..{high}")
    return value


def validate_packet(request):
    if request.get("codec") != "ralcwi":
        raise ProtocolError("codec must explicitly be ralcwi")
    index = integer(request.get("packet_index"), "packet_index", 0, MAX_INDEX)
    value = request.get("payload_hex")
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{72}", value):
        raise ProtocolError("payload_hex must be exactly 36 bytes (72 hex characters)")
    quality = request.get("quality")
    if not isinstance(quality, dict):
        raise ProtocolError("Explicit quality metadata is required")
    for name in ("crc_ok", "parity_ok"):
        if type(quality.get(name)) is not bool:
            raise ProtocolError(f"quality.{name} must explicitly be true or false")
    integer(quality.get("mode"), "quality.mode", 0, 7)
    sacch = quality.get("sacch")
    if not isinstance(sacch, dict):
        raise ProtocolError("quality.sacch is required")
    integer(sacch.get("MsgType"), "SACCH.MsgType", 0, 31)
    integer(sacch.get("CallStat"), "SACCH.CallStat", 0, 3)
    if "control_bit_errors" in quality:
        integer(quality["control_bit_errors"], "control_bit_errors", 0, 60)
    if "agreement" in request and type(request["agreement"]) is not bool:
        raise ProtocolError("agreement must be boolean when supplied")
    return index, np.frombuffer(bytes.fromhex(value), np.uint8).reshape(1, 36).copy(), quality


def json_numbers(values):
    return [float(v) if np.isfinite(v) else None for v in np.asarray(values).ravel()]


@dataclass
class Session:
    renderer: StreamingPitchPreview
    last_index: int = -1
    call_state: int | None = None
    pending: tuple | None = None
    packets: int = 0
    accepted: int = 0
    rendered: int = 0
    gaps: int = 0
    good_run: int = 0
    warmup_packets: int = 0
    reason_counts: dict = field(default_factory=dict)


class ExternalDecoder:
    def __init__(self, frame_decoder, parameter_decoder, *, pitch_preview=False, level_dbfs=-30., max_sessions=16,
                 renderer_factory=StreamingPitchPreview, min_good_packets=3):
        self.stage1, self.stage2 = frame_decoder, parameter_decoder
        self.preview, self.level = bool(pitch_preview), float(level_dbfs)
        self.renderer_factory = renderer_factory
        renderer_factory(self.level)  # validate before any session mutation
        self.max_sessions = max_sessions
        self.min_good = integer(min_good_packets, "min_good_packets", 1, 25)
        self.sessions = {}
        self.model_files = {}

    @classmethod
    def from_files(cls, matrix=DEFAULT_MATRIX, profile=DEFAULT_PROFILE, **options):
        matrix, profile = Path(matrix), Path(profile)
        h = np.load(matrix, allow_pickle=False)
        profile_value = json.loads(profile.read_text(encoding="utf-8"))
        if sha256(matrix) != profile_value["matrix_sha256"]:
            raise ProtocolError("Matrix hash does not match the parameter profile")
        runtime = cls(EmpiricalFrameDecoder(h["matrix"], h["expected_parity"], "check_only", sha256(matrix)),
                      ReceiverPitchParameterDecoder(profile_value), **options)
        runtime.model_files = {"matrix_sha256": sha256(matrix), "profile_sha256": sha256(profile)}
        return runtime

    def capabilities(self):
        return {"protocol": "ralcwi-external-v1", "codec": "ralcwi", "input_packet_bytes": 36,
            "packet_ms": 80, "parameter_frames_per_packet": 4, "sample_rate": 44100,
            "pcm_encoding": "s16le-base64", "audio_mode": "pitch_preview" if self.preview else "parameters_only",
            "preview_latency_packets": 1 if self.preview else 0, "max_sessions": self.max_sessions,
            "preview_min_consecutive_good_packets": self.min_good,
            "voice_control_msg_types": list(VOICE_CONTROL_MSG_TYPES),
            "frame_correction": "empirical_check_only", "soft_correction_enabled": False,
            "pitch_codes_observed": [int(code) for code in getattr(getattr(self.stage2, "table", None), "codes", [])],
            "stages": {"frame": type(self.stage1).__name__, "parameters": type(self.stage2).__name__,
                       "stream_renderer": getattr(self.renderer_factory, "__name__", type(self.renderer_factory).__name__)},
            "gain_voicing_envelope_available": False,
            "pitch_fine_structure_unresolved": True,
            "compatible_speech_decoder": False, "receiver_integration_enabled": False,
            "models": self.model_files}

    def _audio(self, session, next_parameters=None, next_index=None):
        if session.pending is None:
            return None
        index, parameters = session.pending
        next_valid = bool(next_parameters is not None and next_index == index+1
                          and session.renderer.mask(next_parameters)[0])
        pcm, metadata = session.renderer.render(parameters, index, next_valid)
        session.rendered += metadata["rendered_frames"]
        return {"packet_index": index, "start_sample": index*3528, "sample_count": len(pcm),
                "sample_rate": 44100, "encoding": "s16le-base64",
                "pcm": base64.b64encode(pcm.tobytes()).decode("ascii"), **metadata}

    def handle(self, request):
        if not isinstance(request, dict):
            raise ProtocolError("A request must be a JSON object")
        op = request.get("op")
        if op == "capabilities":
            return {"ok": True, **self.capabilities()}
        identity = request.get("session_id")
        if not isinstance(identity, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", identity):
            raise ProtocolError("A safe session_id of 1..80 characters is required")
        if op == "open":
            if identity in self.sessions:
                raise ProtocolError("Session is already open; close or reset it first")
            if len(self.sessions) >= self.max_sessions:
                raise ProtocolError("Session limit reached")
            self.sessions[identity] = Session(self.renderer_factory(self.level))
            return {"ok": True, "session_id": identity, "call_state": "pending", **self.capabilities()}
        if identity not in self.sessions:
            raise ProtocolError("Unknown session")
        session = self.sessions[identity]
        if op == "reset":
            discarded = session.pending is not None
            self.sessions[identity] = Session(self.renderer_factory(self.level))
            return {"ok": True, "session_id": identity, "pending_audio_discarded": discarded, "call_state": "pending"}
        if op == "close":
            audio = self._audio(session) if self.preview else None
            del self.sessions[identity]
            return {"ok": True, "session_id": identity, "audio": audio,
                    "statistics": {"packets": session.packets, "accepted_packets": session.accepted,
                        "gap_packets": session.gaps, "preview_rendered_frames": session.rendered,
                        "preview_quality_warmup_packets": session.warmup_packets,
                        "reason_counts": session.reason_counts}, "compatible_speech_decoder": False}
        if op != "packet":
            raise ProtocolError("Unknown operation")
        index, payload, quality = validate_packet(request)
        if index <= session.last_index:
            raise ProtocolError("packet_index must increase within a session")
        control_valid = (quality["crc_ok"] and quality["parity_ok"] and quality["mode"] == 3
                         and quality.get("control_bit_errors", 0) == 0)
        next_call_state = session.call_state
        if control_valid and trusted_voice_control(quality):
            next_call_state = quality["sacch"]["CallStat"]
        gate_reason = ("control_quality_rejected" if not control_valid else
                       "call_state_pending" if next_call_state is None else
                       "private_call_unsupported" if next_call_state == 1 else
                       "call_state_unsupported" if next_call_state != 0 else None)
        frames = self.stage1.decode(payload, np.array([index*.08]), control_ok=np.array([gate_reason is None]),
            agreement=np.array([request["agreement"]]) if "agreement" in request else None)
        parameters = self.stage2.restore(frames)
        parameters.pitch_hz[~parameters.valid] = np.nan
        good_run = ((session.good_run+1) if index == session.last_index+1 else 1) if frames.accepted[0] else 0
        preview_ready = bool(good_run >= self.min_good)
        audio_parameters = parameters
        if not preview_ready:
            audio_parameters = replace(parameters, valid=np.zeros(4, bool))
        response = {"ok": True, "session_id": identity, "packet_index": index,
            "start_sample": index*3528, "call_state": "pending" if next_call_state is None else next_call_state,
            "control_crc_valid": quality["crc_ok"],
            "control_bit_error_count": quality.get("control_bit_errors"),
            "frame_accepted": bool(frames.accepted[0]), "quality_reason": gate_reason or frames.reasons[0],
            "frame_correction_applied": False, "cross_demod_checked": "agreement" in request,
            "consecutive_good_packets": good_run, "preview_quality_ready": preview_ready,
            "preview_gate_reason": "quality_ready" if preview_ready else "waiting_for_quality_run" if good_run else "quality_rejected",
            "parameters": {"seconds": json_numbers(parameters.seconds), "pitch_hz": json_numbers(parameters.pitch_hz),
                "level_dbfs": json_numbers(parameters.level_dbfs), "voicing": json_numbers(parameters.voicing),
                "envelope_db": None, "valid": parameters.valid.tolist(), "reasons": parameters.reasons},
            "gap_packets_before": max(0, index-session.last_index-1) if session.last_index >= 0 else index,
            "compatible_speech_decoder": False}
        # Commit only after packet validation and both stages succeed.
        response["audio"] = self._audio(session, audio_parameters, index) if self.preview else None
        session.last_index, session.call_state = index, next_call_state
        session.pending = (index, audio_parameters) if self.preview else None
        session.good_run = good_run
        session.warmup_packets += int(bool(good_run) and not preview_ready)
        session.packets += 1
        session.accepted += int(frames.accepted[0])
        session.gaps += response["gap_packets_before"]
        reason = response["quality_reason"]
        session.reason_counts[reason] = session.reason_counts.get(reason, 0)+1
        return response
