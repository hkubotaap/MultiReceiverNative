# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""アイパターン: eye images from the matched-filter ring, the control path and the window."""
import os
import time

import numpy as np
import pytest

from core.rf import eye_pattern as eye

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SPS = 62500 / 2400


def raised_cosine(t, beta=0.2):
    den = 1 - (2 * beta * t) ** 2
    den = np.where(np.abs(den) < 1e-6, 1e-6, den)
    return np.sinc(t) * np.cos(np.pi * beta * t) / den


def fsk4(symbols=520, noise=0.0, centre=0.0, shift=7.3, seed=1):
    """A matched-filter-like 4FSK stretch: levels +-1/+-3 (x0.37), RC pulses, centre offset in inner levels."""
    rng = np.random.default_rng(seed)
    values = rng.choice([-3, -1, 1, 3], symbols)
    t = np.arange(int(symbols * SPS))
    x = np.zeros(len(t))
    for k, value in enumerate(values):
        tt = (t - k * SPS - shift) / SPS
        near = np.abs(tt) < 8
        x[near] += value * raised_cosine(tt[near])
    return ((x + centre + noise * rng.standard_normal(len(x))) * 0.37).astype(np.float32)


def tail(x):
    return x[-int(eye.TAIL_SYMBOLS * SPS):]


def test_a_clean_signal_has_an_open_eye_and_its_centre_offset_in_hz():
    result = eye.eye_image(tail(fsk4(centre=0.5)), SPS)
    assert result["opening"] > 0.9 and result["spread"] < 0.03
    assert result["offset_hz"] == pytest.approx(0.5 * eye.INNER_DEVIATION_HZ, abs=10)
    image = result["image"]
    assert image.shape == (eye.ROWS, eye.COLUMNS) and image.dtype == np.uint8 and image.max() == 255
    # The four levels show at the symbol instants (1/4 of the width): bright rows near +-1 and +-3.
    column = image[:, eye.COLUMNS // 4]
    rows = [int(round((eye.RANGE_UNITS - level) / (2 * eye.RANGE_UNITS) * eye.ROWS)) for level in (3, 1, -1, -3)]
    assert all(column[max(0, r - 2):r + 2].max() > 200 for r in rows)


def test_noise_closes_the_eye():
    openings = [eye.eye_image(tail(fsk4(noise=n)), SPS)["opening"] for n in (0.0, 0.2, 0.4, 1.0)]
    assert openings == sorted(openings, reverse=True)
    assert openings[0] > 0.9 and openings[-1] < 0.1


def test_the_sampling_phase_follows_the_symbol_instants():
    for shift in (3.0, 13.0, 21.0):
        phase = eye.sampling_phase(fsk4(symbols=300, shift=shift).astype(np.float64), SPS)
        assert min(abs(phase - shift), SPS - abs(phase - shift)) < SPS / 16


def test_silence_and_short_input_give_no_eye():
    assert eye.eye_image(np.zeros(int(eye.TAIL_SYMBOLS * SPS), dtype=np.float32), SPS) is None
    assert eye.eye_image(np.ones(100, dtype=np.float32), SPS) is None


def test_the_payload_survives_the_status_socket_round_trip():
    result = eye.eye_image(tail(fsk4()), SPS)
    from ipc.message_schema import STATUS_SOURCE_RF, StatusPacket
    packet = StatusPacket.decode(StatusPacket.from_dict(1, 0, STATUS_SOURCE_RF, 42, eye.eye_payload(result, True)).encode())
    image, figures = eye.decode_payload(packet.to_dict()["eye"])
    assert np.array_equal(image, result["image"]) and figures["active"] is True
    assert figures["open"] == pytest.approx(100 * result["opening"], abs=0.1)
    assert len(packet.encode()) < 6000     # zlib-compressed image
    assert eye.decode_payload({"w": 3, "h": 3, "img": "AAAA", "open": 1, "spread": 1, "offset_hz": 0}) is None


class FakeDsp:
    channels = 6
    sps = SPS
    lookback_samples = 100000   # the call-head search ring is on

    def __init__(self):
        self.signal = tail(fsk4())
        self.reads = []

    def lookback_tail(self, index, samples):
        self.reads.append(index)
        return self.signal[-samples:]


class FakePublisher:
    def __init__(self):
        self.sent = []

    def publish(self, channel_id=0, payload_dict=None):
        self.sent.append((channel_id, payload_dict))
        return True


def monitor(detect):
    clock = {"now": 100.0}
    dsp, publisher = FakeDsp(), FakePublisher()
    result = eye.EyeMonitor(dsp, [detect], publisher, clock=lambda: clock["now"])
    return result, dsp, publisher, clock


def test_only_chosen_channels_with_a_call_are_drawn_a_few_per_call():
    detect = [0.0, 99.9, 99.9, 0.0, 99.8, 99.9]          # channels 1, 2, 4, 5 carry calls
    mon, dsp, publisher, clock = monitor(detect)
    assert mon.update() == 0                              # nothing chosen yet
    mon.set_channels([1, 2, 3, 4, 5, 99])                 # 99 does not exist
    assert mon.update() == eye.PER_CALL and dsp.reads == [1, 2, 4, 5][:eye.PER_CALL]
    assert all(payload["eye"]["active"] for _c, payload in publisher.sent)
    assert mon.update() == 0                              # the round is done until INTERVAL_SEC
    clock["now"] += eye.INTERVAL_SEC
    mon.update()
    assert 3 not in dsp.reads and 0 not in dsp.reads      # idle / not chosen


def test_a_busy_round_leaves_no_channel_out():
    detect = [99.9] * 6
    mon, dsp, _publisher, clock = monitor(detect)
    mon.set_channels(range(6))
    mon.update()                                          # 0-3
    clock["now"] += eye.INTERVAL_SEC                      # the next round starts with the leftovers
    mon.update()
    assert dsp.reads[:eye.PER_CALL] == [0, 1, 2, 3] and dsp.reads[eye.PER_CALL:eye.PER_CALL + 2] == [4, 5]


def test_idle_channels_are_drawn_on_request_and_marked_so():
    detect = [0.0] * 6
    mon, _dsp, publisher, _clock = monitor(detect)
    mon.set_channels([2], include_idle=True)
    assert mon.update() == 1
    assert publisher.sent[0][0] == 2 and publisher.sent[0][1]["eye"]["active"] is False


def test_the_control_packet_round_trip():
    from ipc.message_schema import ControlEyeChannelsPacket, MSG_TYPE_CONTROL_EYE_CHANNELS
    payload = ControlEyeChannelsPacket((0, 5, 96), True).encode()
    assert int.from_bytes(payload[2:4], "little") == MSG_TYPE_CONTROL_EYE_CHANNELS
    assert ControlEyeChannelsPacket.decode(payload) == ControlEyeChannelsPacket((0, 5, 96), True)
    assert ControlEyeChannelsPacket.decode(ControlEyeChannelsPacket((), False).encode()).channels == ()
    with pytest.raises(ValueError):
        ControlEyeChannelsPacket.decode(payload[:-1])
    with pytest.raises(ValueError):
        ControlEyeChannelsPacket((-1,)).encode()


def test_the_aggregator_keeps_each_channels_newest_eye_with_a_serial():
    from core.pipeline.stack_supervisor import StatusAggregator
    from ipc.message_schema import STATUS_SOURCE_RF, StatusPacket
    aggregator = StatusAggregator()
    payload = eye.eye_payload(eye.eye_image(tail(fsk4()), SPS), True)
    for sequence, channel in enumerate((0, 7, 7)):
        aggregator.apply_packet(StatusPacket.from_dict(sequence, 0, STATUS_SOURCE_RF, channel, payload))
    assert set(aggregator.eye) == {0, 7} and aggregator.eye[7][0] == 3 and aggregator.eye[0][0] == 1


def test_the_c_bank_sinks_publish_eyes(monkeypatch):
    pytest.importorskip("gnuradio")
    from core.rf import channel_bank
    dsp = FakeDsp()
    dsp.lookback_samples = 0
    dsp.set_lookback = lambda samples: setattr(dsp, "lookback_samples", samples)
    correlator = type("C", (), {"last_detect_at": [0.0] * 6, "status_publisher": FakePublisher()})()
    made = channel_bank.make_eye_monitor(dsp, (correlator,))
    assert dsp.lookback_samples == 0                               # nothing made while nobody looks
    assert made.update() == 0 and dsp.lookback_samples == 0
    correlator.last_detect_at[3] = made.clock()
    made.set_channels([3])
    assert made.update() == 0 and dsp.lookback_samples >= eye.TAIL_SYMBOLS * SPS   # made when asked
    assert made.update() == 1 and correlator.status_publisher.sent[0][0] == 3


# ---- window ----
