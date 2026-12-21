# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import numpy as np
import pytest

import std_t98_multi_audio_service as service
from core.audio.ambe_adapter import FecResult
from core.audio.voice_playback import VoicePlayback
from core.protocol.voice_gaps import FRAME_NS, MAX_FILLED_FRAMES, VoiceGapTracker
from ipc.message_schema import FRAME_FLAG_FLYWHEEL, FRAME_FLAG_SYNC_DETECTED, FramePacket, VoiceBurstPacket, VOICE_FORMAT_RAW_3600


class Engine:
    """Independent-decoder interface: voice is 1000, the codec's lost-frame
    concealment (missing) is a constant non-zero waveform."""
    def decode_raw(self, block, soft_block=None):
        return np.full(160, 1000, np.int16), "VOICE"
    def decode_info(self, payload, raw_block, soft_block=None):
        return np.full(160, 1000, np.int16), "VOICE"
    def decode_clean(self, payload):
        return np.full(160, 1000, np.int16), "VOICE"
    def missing(self, frames20):
        return np.full(frames20 * 160, 500, np.int16)


def playback():
    return VoicePlayback(Engine(), lambda _: FecResult(b"\0" * 7, 0, 0))


def voice(missed=None):
    quality = {"crc_ok": True, "parity_ok": True, "mode": 3}
    if missed is not None:
        quality["missed"] = missed
    return VoiceBurstPacket(1, 2, 0, 0, 1, VOICE_FORMAT_RAW_3600, bytes(range(9)) * 4, quality)


def test_frame_packet_carries_missed_slots_and_old_packets_read_zero():
    symbols = np.zeros(192, np.int8)
    packet = FramePacket(5, 123, 7, FRAME_FLAG_SYNC_DETECTED, symbols, missed=3)
    assert FramePacket.decode(packet.encode()).missed == 3
    assert FramePacket.decode(FramePacket(5, 123, 7, 1, symbols).encode()).missed == 0


def test_gap_tracker_counts_skipped_and_non_voice_frames_within_a_call():
    tracker = VoiceGapTracker()
    assert tracker.voice(1, 0) == 0                       # first burst of the call
    tracker.frame(1, 0)
    assert tracker.voice(1, FRAME_NS) == 0                # contiguous
    tracker.frame(1, 2)                                   # correlator skipped two slots
    assert tracker.voice(1, 4 * FRAME_NS) == 2
    tracker.frame(1, 0)
    tracker.non_voice(1)                                  # e.g. a data/sync burst mid-call
    tracker.frame(1, 0)
    assert tracker.voice(1, 6 * FRAME_NS) == 1
    tracker.frame(2, 1)                                   # other channels are independent
    assert tracker.voice(1, 7 * FRAME_NS) == 0


def test_gap_tracker_starts_fresh_after_a_pause_and_caps_the_fill():
    tracker = VoiceGapTracker()
    tracker.voice(1, 0)
    for _ in range(40):
        tracker.non_voice(1)                              # long idle/data stretch
    assert tracker.voice(1, 40 * FRAME_NS) == 0           # new call, not a gap
    tracker.frame(1, 5)
    tracker.non_voice(1)
    assert tracker.voice(1, 47 * FRAME_NS) == 6           # six lost slots, burst seven slots later
    tracker.frame(1, 12)
    tracker.non_voice(1)
    tracker.non_voice(1)
    assert tracker.voice(1, 60 * FRAME_NS) == MAX_FILLED_FRAMES  # never more than the cap
    tracker.frame(1, 3)
    assert tracker.voice(1, 75 * FRAME_NS) == 0           # 15 slots later: too long, new call


def test_fill_returns_codec_concealment_per_lost_burst_and_respects_switches():
    # The codec conceals lost frames itself; _lost_frame_fill returns one upsampled
    # burst of that concealment per lost 80 ms, and honours the gating.
    decoder = playback()
    decoder.decode(voice(), options={"speaker_agc": False})
    options = {"speaker_agc": False}
    chunks = service._lost_frame_fill(decoder, {"missed": 2}, options)
    assert len(chunks) == 2
    assert all(len(chunk) == service.AUDIO_BURST_BYTES for chunk in chunks)
    assert np.any(np.frombuffer(chunks[0], np.int16))     # the codec's concealment waveform
    assert service._lost_frame_fill(decoder, {"missed": 2}, {"fill_lost_frames": False}) == []
    assert service._lost_frame_fill(decoder, {}, options) == []
    assert service._lost_frame_fill(decoder, {"missed": "x"}, options) == []
    assert len(service._lost_frame_fill(decoder, {"missed": 50}, options)) == MAX_FILLED_FRAMES


def test_fill_restores_the_jitter_buffer_without_adding_delay():
    output = service.AudioOutputWorker(None, None, True, 1)
    burst = np.zeros(3840, np.int16).tobytes()
    # Target 4: one burst just played, then two were lost -> one left queued.
    output.enqueue(1, burst)
    assert output.fill_room(1) == 2
    decoder = playback()
    chunks = service._lost_frame_fill(decoder, {"missed": 2}, {}, output.fill_room(1))
    assert len(chunks) == 2
    # Speaker already ran dry (empty queue): refill only up to the target.
    assert output.fill_room(9) == 3
    assert len(service._lost_frame_fill(decoder, {"missed": 10}, {}, output.fill_room(9))) == 3
    output.prefill_frames = 8
    assert output.fill_room(9) == 7


def test_correlator_reports_skipped_slots(monkeypatch, tmp_path):
    pytest.importorskip("gnuradio")
    import core.rf.sync_word_correlator as correlator_mod

    class Silent:
        def __init__(self, *args, **kwargs): pass
        def publish(self, *args, **kwargs): return False
        def close(self): pass

    monkeypatch.setattr(correlator_mod, "StatusPublisher", Silent)
    sent = []
    block = correlator_mod.SyncWordCorrelator(channel_count=1, error_threshold_ratio=0.2,
                                              socket_path=str(tmp_path / "f.sock"))
    block.transport.close()
    block.transport = type("T", (), {"send": lambda self, p: sent.append(FramePacket.decode(p)) or True,
                                     "close": lambda self: None})()
    rng = np.random.default_rng(1)
    stream = []
    for slot in range(12):
        body = rng.choice([-1.0, 1.0], 182) * 0.2       # no sync-like content
        sync = block.sync_word if slot not in (3, 7, 8) else rng.choice([-1.0, 1.0], 10) * 0.2
        stream += [*sync, *body]
    stream = np.asarray(stream, np.float32)
    for start in range(0, len(stream), 37):              # uneven scheduler chunks
        block.work([stream[start:start + 37]], [])
    # The flywheel probe (on by default) also sends each slot where no sync was found,
    # flagged FRAME_FLAG_FLYWHEEL; the missed counts belong to the real frames only.
    real = [p for p in sent if not p.flags & FRAME_FLAG_FLYWHEEL]
    assert [p.missed for p in real] == [0, 0, 0, 1, 0, 0, 2, 0, 0]
    assert sum(1 for p in sent if p.flags & FRAME_FLAG_FLYWHEEL) == 3     # slots 3, 7 and 8
    block.stop()


def test_recovered_bursts_are_not_counted_twice_as_lost():
    gaps = VoiceGapTracker()
    gaps.frame(3, 0)
    assert gaps.voice(3, 0) == 0
    # Slots 1 and 3 of a 3-frame gap were recovered; slot 2 stays lost.
    assert gaps.recovered(3, FRAME_NS) == 0
    gaps.recovered(3, 3 * FRAME_NS)          # (slot 2 is not recovered)
    gaps.frame(3, 3)                         # correlator: 3 slots missed
    assert gaps.voice(3, 4 * FRAME_NS) == 1


def _voice(missed=0, recovered=False):
    quality = {"crc_ok": True, "parity_ok": True, "mode": 3, "missed": missed, **({"recovered": True} if recovered else {})}
    return VoiceBurstPacket(1, 5, 0, 0, 0, VOICE_FORMAT_RAW_3600, bytes(36), quality)


def test_recovered_bursts_play_only_with_the_option():
    unplayed = {}
    burst = _voice(missed=1, recovered=True)
    assert service._gate_recovered(burst, {}, unplayed, 10.0) is burst          # on by default
    off = {"flywheel_recovery": False}
    # Off: dropped, and its slot plus its own gap return to the next burst.
    assert service._gate_recovered(burst, off, unplayed, 10.0) is None
    assert service._gate_recovered(_voice(missed=0, recovered=True), off, unplayed, 10.1) is None
    nxt = service._gate_recovered(_voice(missed=1), off, unplayed, 10.2)
    assert nxt.quality["missed"] == 1 + 2 + 1 and unplayed == {}
    # A dropped call tail does not become the next call's gap.
    service._gate_recovered(_voice(recovered=True), off, unplayed, 20.0)
    later = service._gate_recovered(_voice(missed=0), off, unplayed, 25.0)
    assert later.quality["missed"] == 0
