# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Opt-in pitch previews shared by reception and recorded-file listening.

The research backend restores three observed pitch codes, not speech. Models
load on a background thread; no AMBE decoder or source audio is used here.
"""
import base64
from pathlib import Path
import sys
import threading

import numpy as np

PREVIEW_LABEL = "RALCWI音程確認（試験・会話復号未対応）"
_lock = threading.Lock()
_ready = threading.Event()
_backend = None
_error = None
_loading = False


def _load():
    global _backend, _error
    try:
        lab = Path(__file__).resolve().parents[3]/"research/ralcwi"
        if not lab.is_dir():
            raise RuntimeError("RALCWI研究用モデルが見つかりません")
        if str(lab) not in sys.path:
            sys.path.append(str(lab))
        from external_decoder.runtime import ExternalDecoder
        from external_decoder.render import StreamingPitchPreview
        from external_decoder.recordings import read_recording
        runtime = ExternalDecoder.from_files()
        class Preview8k(StreamingPitchPreview):
            rate, frame_samples, packet_samples = 8000, 160, 640
        _backend = (ExternalDecoder, runtime.stage1, runtime.stage2, Preview8k, read_recording)
    except Exception as exc:
        _error = str(exc)
    finally:
        _ready.set()


def prepare_backend(wait=False):
    global _loading
    with _lock:
        if not _loading:
            _loading = True
            threading.Thread(target=_load, name="ralcwi-model-load", daemon=True).start()
    if wait and not _ready.wait(30):
        raise RuntimeError("RALCWIモデルの読み込みがタイムアウトしました")
    if _ready.is_set() and _error:
        raise RuntimeError(_error)
    return _backend


def _parameters(response):
    from decoder_lab.contracts import ParameterBatch
    values = response["parameters"]
    pitch = np.array([np.nan if x is None else x for x in values["pitch_hz"]])
    valid = np.asarray(values["valid"], bool) & response["preview_quality_ready"]
    return ParameterBatch(np.asarray(values["seconds"]), pitch, np.full(4, np.nan),
                          np.full(4, np.nan), valid, None, None, values["reasons"])


class PreviewCall:
    def __init__(self, backend):
        runtime, stage1, stage2, renderer, _ = backend
        self.runtime = runtime(stage1, stage2)
        self.runtime.handle({"op": "open", "session_id": "call"})
        self.renderer = renderer(-30.)
        self.index = -1
        self.pending = None
        self.last_reason = PREVIEW_LABEL+"・品質確認待ち"
        self.last_seen = 0.
        self.station = ""

    def feed(self, packet):
        quality = packet.quality or {}
        missed = quality.get("missed", 0)
        if type(missed) is not int or missed < 0:
            raise ValueError("RALCWIの欠落情報が不正です")
        index = 0 if self.index < 0 else self.index+1+missed
        q = {"crc_ok": quality.get("crc_ok"), "parity_ok": quality.get("parity_ok"),
             "mode": quality.get("mode"), "sacch": quality.get("sacch", {})}
        errors = (quality.get("sacch") or {}).get("BitErrors")
        if type(errors) is int:
            q["control_bit_errors"] = errors
        response = self.runtime.handle({"op": "packet", "session_id": "call", "codec": "ralcwi",
            "packet_index": index, "payload_hex": packet.payload.hex(), "quality": q})
        current = _parameters(response)
        pcm = np.zeros(640, np.int16)
        if self.pending is not None:
            previous_index, previous = self.pending
            contiguous = index == previous_index+1 and bool(self.renderer.mask(current)[0])
            pcm, _ = self.renderer.render(previous, previous_index, contiguous)
        self.pending = index, current
        self.index = index
        if response["quality_reason"] == "private_call_unsupported":
            detail = "秘話未対応"
        elif response["quality_reason"] == "call_state_pending":
            detail = "通話状態未確定"
        elif response["quality_reason"] == "control_quality_rejected":
            detail = "制御情報の品質不成立"
        elif not response["frame_accepted"]:
            detail = "研究用フレーム検査不成立"
        elif not response["preview_quality_ready"]:
            detail = "連続した品質成立待ち"
        elif not self.renderer.mask(current).any():
            detail = "未観測の音程"
        else:
            detail = "近似音"
        self.last_reason = PREVIEW_LABEL+"・"+detail
        return pcm

    def finish(self):
        if self.pending is None:
            return None
        index, parameters = self.pending
        self.pending = None
        return self.renderer.render(parameters, index, False)[0]


class LivePreview:
    def __init__(self):
        self.calls = {}

    def feed(self, packet, now):
        try:
            backend = prepare_backend()
            if backend is None:
                return None, PREVIEW_LABEL+"・モデル読込中"
            station = str((packet.quality or {}).get("csm", ""))
            call = self.calls.get(packet.channel_id)
            if call is None or now-call.last_seen > 2 or (station and call.station and station != call.station):
                call = self.calls[packet.channel_id] = PreviewCall(backend)
            call.last_seen, call.station = now, station or call.station
            return call.feed(packet), call.last_reason
        except (ValueError, RuntimeError, KeyError, TypeError) as exc:
            self.calls.pop(packet.channel_id, None)
            return None, PREVIEW_LABEL+"・"+str(exc)

    def idle(self, now):
        for channel, call in tuple(self.calls.items()):
            if now-call.last_seen > .25:
                pcm = call.finish()
                if pcm is not None:
                    yield channel, pcm
            if now-call.last_seen > 2:
                self.calls.pop(channel, None)

    def forget(self, channel=None):
        if channel is None:
            self.calls.clear()
        else:
            self.calls.pop(channel, None)


def render_recording(path, edu=None, cancelled=lambda: False):
    """Return a labelled preview and counts; never modify the recording library."""
    runtime_type, stage1, stage2, _, reader = prepare_backend(wait=True)
    requests, provenance = reader(path, edu)
    runtime = runtime_type(stage1, stage2, pitch_preview=True)
    runtime.handle({"op": "open", "session_id": "recording"})
    samples = np.zeros(round(provenance["duration_seconds"]*44100), "<i2")
    def add(response):
        audio = response.get("audio")
        if audio:
            pcm = np.frombuffer(base64.b64decode(audio["pcm"]), "<i2")
            start = audio["start_sample"]
            samples[start:start+len(pcm)] = pcm
    for request in requests:
        if cancelled():
            return None, None
        add(runtime.handle(request))
    closing = runtime.handle({"op": "close", "session_id": "recording"})
    add(closing)
    return samples, {**closing["statistics"], "sample_rate": 44100, "label": PREVIEW_LABEL,
                     "compatible_speech_decoder": False}
