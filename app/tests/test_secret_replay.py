# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import dataclasses
import time

import numpy as np

from core.audio.secret_replay import SecretReplayCall
from ipc.message_schema import VoiceBurstPacket
import std_t98_multi_audio_service as service


def packet(index, channel=2):
    return VoiceBurstPacket(index, channel, 1, 0, index, 1, bytes([index])*36,
                            {"crc_ok":True,"parity_ok":True,"mode":3})


class Decoder:
    def decode(self, p, key, options):
        assert self.secret is True
        return np.full(640,p.burst_index,np.int16), []

    def upsample(self, pcm, hq=False):
        return np.repeat(pcm,6).astype("<i2").tobytes()


def test_waiting_history_survives_call_end_and_late_key():
    call = SecretReplayCall(2,7, Decoder)
    try:
        call.secret = True
        for i in range(1,20):
            call.append(packet(i),{})
        call.finish()
        assert call.pop() is None
        assert call.queued == 19
        call.set_key(123)
        for i in range(1,20):
            item = call.pop()
            assert item[0].sequence == i
            assert item[1] == 123
            pcm = np.frombuffer(call.render(item),"<i2")
            assert len(pcm) == 3840 and np.all(pcm == i)
        assert call.pop() is None and not call.queued
    finally:
        call.close()
    assert call._stream.closed


def test_new_call_does_not_inherit_previous_key():
    first = SecretReplayCall(2,7,Decoder)
    second = SecretReplayCall(2,8,Decoder)
    try:
        first.secret = second.secret = True
        first.append(packet(1),{})
        first.set_key(123)
        second.append(packet(2),{})
        assert first.ready and not second.ready
        assert second.pop() is None
    finally:
        first.close()
        second.close()


def test_output_decodes_history_in_order_without_half_second_trim(monkeypatch):
    written = []
    class Stream:
        def write(self, pcm):
            written.append(np.frombuffer(pcm,"<i2")[0])
            time.sleep(.004)
            return False
        def close(self): pass
    monkeypatch.setattr(service,"_open_audio_stream",lambda *_: Stream())
    call = SecretReplayCall(2,7,Decoder)
    call.secret = True
    for i in range(1,21):
        call.append(packet(i),{})
    output = service.AudioOutputWorker(None,None,True,1)
    output.enqueue_secret(call)
    output.start()
    try:
        time.sleep(.03)
        assert written == []
        call.set_key(123)
        output.enqueue_secret(call)
        for i in range(21,26):
            call.append(packet(i),{})
        call.finish()
        deadline = time.monotonic()+2
        while len(written) < 25 and time.monotonic() < deadline:
            time.sleep(.01)
        assert written == list(range(1,26))
        assert output.snapshot_metrics()["queue_trim_events"] == 0
    finally:
        output.close()
    assert call.closed


def test_finished_replay_uses_current_agc_switch(monkeypatch):
    written = []

    class AgcDecoder(Decoder):
        def decode(self, packet, key, options):
            return np.full(640, 1000 if options["speaker_agc"] else 2000, np.int16), []

    class Stream:
        def write(self, pcm):
            written.append(np.frombuffer(pcm, "<i2")[0])
            # Toggle while an already finished call still has buffered audio.
            output.speaker_agc = True
            return False

        def close(self):
            pass

    monkeypatch.setattr(service, "_open_audio_stream", lambda *_: Stream())
    call = SecretReplayCall(2, 7, AgcDecoder)
    call.secret = True
    for i in range(5):
        call.append(packet(i), {"speaker_agc": True})
    call.set_key(123)
    call.finish()
    output = service.AudioOutputWorker(None, None, True, 1)
    output.speaker_agc = False
    output.enqueue_secret(call)
    output.start()
    try:
        deadline = time.monotonic() + 2
        while len(written) < 5 and time.monotonic() < deadline:
            time.sleep(.01)
        # Already prepared PCM retains its settings; the change applies at the
        # next render, at most the bounded queue plus one in-flight render away.
        assert len(written) == 5 and written[0] == 2000 and written[-1] == 1000
        first_new = written.index(1000)
        assert first_new <= service.AUDIO_PREPARED_FRAMES + 1
        assert written[first_new:] == [1000] * (5 - first_new)
    finally:
        output.close()


def test_buffered_secret_speaker_uses_current_shelf_setting(monkeypatch):
    written = []

    class ShelfDecoder(Decoder):
        def decode(self, packet, key, options):
            return np.full(640, 2000 if options.get("ambe_high_band_shelf") else 1000, np.int16), []

    class Stream:
        def write(self, pcm):
            written.append(np.frombuffer(pcm, "<i2")[0])
            output.ambe_high_band_shelf = True
            return False

        def close(self):
            pass

    monkeypatch.setattr(service, "_open_audio_stream", lambda *_: Stream())
    call = SecretReplayCall(2, 7, ShelfDecoder)
    call.secret = True
    for i in range(5):
        call.append(packet(i), {"ambe_high_band_shelf": True})
    call.set_key(123)
    call.finish()
    output = service.AudioOutputWorker(None, None, True, 1)
    output.ambe_high_band_shelf = False
    output.enqueue_secret(call)
    output.start()
    try:
        deadline = time.monotonic() + 2
        while len(written) < 5 and time.monotonic() < deadline:
            time.sleep(.01)
        assert len(written) == 5 and written[0] == 1000 and written[-1] == 2000
        first_new = written.index(2000)
        assert first_new <= service.AUDIO_PREPARED_FRAMES + 1
        assert written[first_new:] == [2000] * (5 - first_new)
    finally:
        output.close()


class FillDecoder(Decoder):
    """Burst i renders as value i; a lost burst renders as -1."""

    def conceal_missing(self, frames, options=None):
        return np.full(640 * frames, -1, np.int16)


def lost_packet(index, missed):
    p = packet(index)
    return dataclasses.replace(p, quality={**p.quality, "missed": missed})


BUFFERED = {"secret_live_buffer": True}


def test_live_buffer_fills_lost_bursts_one_piece_at_a_time():
    call = SecretReplayCall(2, 7, FillDecoder)
    try:
        call.secret = True
        call.set_key(123)
        call.append(lost_packet(5, 2), BUFFERED)
        first = np.frombuffer(call.render(call.pop()), "<i2")
        assert len(first) == 3840 and np.all(first == -1)
        assert call.has_output
        second = np.frombuffer(call.take_pending(), "<i2")
        third = np.frombuffer(call.take_pending(), "<i2")
        assert len(second) == len(third) == 3840
        assert np.all(second == -1) and np.all(third == 5)
        assert not call.has_output
    finally:
        call.close()


def test_without_option_lost_bursts_are_not_filled():
    call = SecretReplayCall(2, 7, FillDecoder)
    try:
        call.secret = True
        call.set_key(123)
        call.append(lost_packet(5, 2), {})
        pcm = np.frombuffer(call.render(call.pop()), "<i2")
        assert len(pcm) == 3840 and np.all(pcm == 5) and not call.has_output
    finally:
        call.close()


def test_live_buffer_primes_before_playing_and_after_running_dry():
    call = SecretReplayCall(2, 7, FillDecoder)
    try:
        call.secret = True
        call.set_key(123)
        now = 100.0
        call.append(packet(1), BUFFERED)
        call.last_append_at = now
        assert not call.playable(now, 3, 0.25)          # 1 of 3 queued
        assert call.playable(now, 1, 0.25)              # unbuffered depth plays at once
        call.primed = False
        call.append(packet(2), BUFFERED)
        call.append(packet(3), BUFFERED)
        call.last_append_at = now
        assert call.playable(now, 3, 0.25)
        call.pop(); call.pop(); call.pop()
        call.primed = False                             # the worker un-primes when emptied
        call.append(packet(4), BUFFERED)
        call.last_append_at = now
        assert not call.playable(now, 3, 0.25)
        assert call.playable(now + 0.3, 3, 0.25)        # transmission went quiet: play the tail
    finally:
        call.close()


def test_output_plays_buffered_secret_call_in_order_with_fill(monkeypatch):
    written = []

    class Stream:
        def write(self, pcm):
            written.append(int(np.frombuffer(pcm, "<i2")[0]))
            time.sleep(.004)
            return False

        def close(self):
            pass

    monkeypatch.setattr(service, "_open_audio_stream", lambda *_: Stream())
    output = service.AudioOutputWorker(None, None, True, 1)
    output.prefill_frames = 3
    call = SecretReplayCall(2, 7, FillDecoder)
    call.secret = True
    call.set_key(123)
    output.enqueue_secret(call)
    output.start()
    try:
        call.append(packet(1), BUFFERED)
        output.enqueue_secret(call)
        time.sleep(.1)
        assert written == []                            # waiting for 3 bursts (flush is 0.25 s)
        call.append(lost_packet(2, 1), BUFFERED)
        call.append(packet(3), BUFFERED)
        output.enqueue_secret(call)
        call.finish()
        deadline = time.monotonic() + 2
        while len(written) < 4 and time.monotonic() < deadline:
            time.sleep(.01)
        assert written == [1, -1, 2, 3]
    finally:
        output.close()


def test_fill_goes_through_the_resampler_before_its_burst():
    """The resampler keeps history across calls: upsampling out of playing order
    clicks at every fill seam."""
    order = []

    class OrderDecoder(FillDecoder):
        def upsample(self, pcm, hq=False):
            order.append(int(pcm[0]))
            return super().upsample(pcm, hq)

    call = SecretReplayCall(2, 7, OrderDecoder)
    try:
        call.secret = True
        call.set_key(123)
        call.append(lost_packet(5, 2), BUFFERED)
        call.render(call.pop())
        assert order == [-1, 5]
    finally:
        call.close()
