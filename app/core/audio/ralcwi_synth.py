# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RALCWI test synthesis (試験合成) for live reception and recorded-file listening.

Not a RALCWI speech decoder. The synthesis itself is the RALCWI test codec library bundled at
app/vendor/ralcwi (core.audio.ralcwi_codec; C port with a Python reference, D:/ai/ralcwi/impl):
7-bit pitch and 5-bit level per 20-ms subframe, voicing bits, and a timbre looked up from a bench-measured
per-harmonic table (the radio's own output through a speaker and microphone); invalid or lost packets repeat
the previous valid packet for up to 6 packets.

Streaming with one packet of look-ahead: the audio of a packet is produced when the next one arrives (or when
the call ends), so live output is about 80 ms later than the frames. The same code renders recordings, so live
and recorded listening sound the same. This module keeps the receiver's side: live calls per channel,
.t98raw reading and whole-recording rendering.
"""
import json
from pathlib import Path

import numpy as np

from core.audio import ralcwi_codec

SYNTH_LABEL = "RALCWI試験合成（音色は推定・会話の復号ではありません）"
RATE = 8000
SUB = 160                      # 20-ms subframe
PACKET = 4*SUB                 # 80-ms packet
CONCEAL_PACKETS = 6
MAX_GAP_PACKETS = 25           # longer gaps in a recording are shortened to 2 s of silence
# Background floor through the whole call (dBFS, 0 = off): the radio-output recordings never fall silent; their
# quietest frames sit about 42 dB under the speech peaks with a falling spectrum (results/asr_eval_20261101/floor_shape.json).
BACKGROUND_DB = 0.


def model():
    """The library's model: bit layout, check matrix (``matrix``) and ``analyse(payload)`` -> slot with ``valid``."""
    return ralcwi_codec.require().load_model()


def CallSynth(seed=0):
    """One call of the library's test synthesis: feed(payload, missed) / finish() -> int16 at 8 kHz, stats."""
    return ralcwi_codec.require().CallSynth(seed=seed, background_db=BACKGROUND_DB)


class LiveSynth:
    """Per-channel calls for the receiver; a new call after a 2-s gap or a station change."""

    def __init__(self):
        self.calls = {}

    def feed(self, packet, now):
        try:
            quality = packet.quality or {}
            missed = quality.get("missed", 0)
            if type(missed) is not int or missed < 0:
                raise ValueError("RALCWIの欠落情報が不正です")
            station = str(quality.get("csm", ""))
            call = self.calls.get(packet.channel_id)
            if call is None or now-call.last_seen > 2 or (station and call.station and station != call.station):
                call = self.calls[packet.channel_id] = CallSynth()
                call.station = ""
                missed = 0
            call.last_seen, call.station = now, station or call.station
            return call.feed(packet.payload, min(missed, MAX_GAP_PACKETS)), SYNTH_LABEL
        except (ValueError, OSError, KeyError) as exc:
            self.calls.pop(packet.channel_id, None)
            return None, SYNTH_LABEL+"・"+str(exc)

    def idle(self, now):
        for channel, call in tuple(self.calls.items()):
            if now-call.last_seen > .25 and call.pending:
                pcm = call.finish()
                if len(pcm):
                    yield channel, pcm
            if now-call.last_seen > 2:
                self.calls.pop(channel, None)

    def forget(self, channel=None):
        if channel is None:
            self.calls.clear()
        else:
            self.calls.pop(channel, None)


def paired_edu(raw_path):
    raw = Path(raw_path)
    candidates = [raw.with_suffix(".jsonl")]
    if raw.parent.parent.name == "raw":
        candidates.insert(0, raw.parent.parent.parent/"edu"/raw.parent.name/(raw.stem+".jsonl"))
    return next((p for p in candidates if p.is_file()), None)


def read_raw(raw_path):
    """Payloads of a codec-marked .t98raw and the frames lost before each (from its edu, 0 without one)."""
    data = Path(raw_path).read_bytes()
    if data[:6] != b"T98RAW" or (len(data)-52) % 36:
        raise ValueError("RALCWIの.t98rawとして読めません")
    payloads = [data[i:i+36] for i in range(52, len(data), 36)]
    missed = [0]*len(payloads)
    edu = paired_edu(raw_path)
    if edu is not None:
        rows = []
        with edu.open(encoding="utf-8-sig") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("type") == "frame" and row.get("F") == 1:
                    rows.append(row)
        if len(rows) == len(payloads):
            missed = [r.get("missed", 0) if type(r.get("missed", 0)) is int and r.get("missed", 0) >= 0 else 0
                      for r in rows]
    return payloads, missed, edu is not None


def render_recording(raw_path, cancelled=lambda: False):
    """Whole-call rendering for the listening tool (8 kHz int16) and counts. Never writes files."""
    payloads, missed, has_edu = read_raw(raw_path)
    call = CallSynth()
    out = []
    for i, (payload, lost) in enumerate(zip(payloads, missed)):
        if i % 64 == 0 and cancelled():
            return None, None
        out.append(call.feed(payload, min(lost, MAX_GAP_PACKETS) if i else 0))
    out.append(call.finish())
    pcm = np.concatenate(out) if out else np.zeros(0, np.int16)
    return pcm, {**call.stats, "sample_rate": RATE, "label": SYNTH_LABEL, "edu": has_edu,
                 "compatible_speech_decoder": False}
