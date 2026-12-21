# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RTL-SDR / HackRF without SoapySDR (core/rf/sdr_device.py, core/rf/sdrio/sdrio.c), on the synthetic device."""
import time

import numpy as np
import pytest

from core.rf import sdr_device

pytestmark = pytest.mark.skipif(not sdr_device.available(), reason="sdrio.dll not built")


@pytest.fixture
def device():
    with sdr_device.Device("test") as opened:
        opened.set_sample_rate(2_000_000)
        yield opened


def drain(device, seconds, chunk=65536):
    """Everything the ring delivers for `seconds`, as one array."""
    parts, buffer = [], sdr_device.complex_buffer(chunk)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        count = device.read(buffer, 4096, 50)
        if count < 0:
            break
        parts.append(buffer[:count].copy())
    return np.concatenate(parts) if parts else np.zeros(0, np.complex64)


def test_the_stream_runs_at_the_sample_rate_and_carries_the_tone(device):
    device.start()
    got = drain(device, 1.0)
    device.stop()
    assert 1_800_000 < len(got) < 2_200_000            # paced by the clock, 2 MS/s
    block = got[:65536]
    tone = np.fft.fftfreq(65536, 1 / 2e6)[np.argmax(np.abs(np.fft.fft(block)))]
    assert abs(tone - 100_000) < 100
    assert device.stats()["overflows"] == 0 and device.stats()["dropped"] == 0


def test_a_consumer_that_stops_reading_costs_one_overflow_per_episode_not_one_per_block():
    with sdr_device.Device("test") as dev:
        dev.set_sample_rate(2_000_000)
        dev.start()
        time.sleep(1.5)                                  # the ring (1.05 s) fills; blocks after that are dropped
        stats = dev.stats()
        assert stats["overflows"] == 1 and stats["dropped"] > 500_000      # ~120 blocks lost, one episode
        assert stats["waiting"] <= stats["ring"]
        dev.stop()


def test_stop_ends_the_stream_after_the_ring_is_drained_and_start_resumes(device):
    device.start()
    time.sleep(0.1)
    device.stop()
    buffer = sdr_device.complex_buffer(1 << 20)
    assert device.read(buffer, 1, 50) > 0                # what was already in the ring is still delivered
    assert device.read(buffer, 1, 50) == -1              # then the end
    device.start()
    assert drain(device, 0.2).size > 100_000             # a fresh stream
    device.stop()


def test_a_failing_device_ends_the_stream_with_its_reason(device):
    device.fail_after(0.15)
    device.start()
    got = drain(device, 1.0)
    assert 0 < len(got) < 1_000_000
    assert device.read(sdr_device.complex_buffer(1024), 1, 50) == -1
    assert device.failure() == "test device failure"


def test_raw_samples_are_converted_like_the_soapy_drivers_did(device):
    raw = np.array([0, 255, 127, 128, 200, 10], dtype=np.uint8)           # RTL-SDR: (u8 - 127.4) / 128
    device.push(raw, "u8")
    out = sdr_device.complex_buffer(8)
    assert device.read(out, 1, 50) == 3
    expected = (raw.astype(np.float32) - 127.4) / 128.0
    np.testing.assert_allclose(out[:3].view(np.float32), expected, rtol=0, atol=1e-6)
    signed = np.array([-128, 127, 0, 64], dtype=np.int8)                  # HackRF: int8 / 128
    device.push(signed, "i8")
    assert device.read(out, 1, 50) == 2
    np.testing.assert_allclose(out[:2].view(np.float32), signed / 128.0, rtol=0, atol=1e-7)
    floats = np.array([0.5, -0.25, 1.0, 2.0], dtype=np.float32)
    device.push(floats, "f32")
    assert device.read(out, 1, 50) == 2
    np.testing.assert_array_equal(out[:2].view(np.float32), floats)


def test_the_ring_wraps_without_losing_or_reordering_samples(device):
    ring = device.stats()["ring"]
    step = ring // 3 + 7                                   # several pushes that cross the ring's end
    counter = 0
    sink = sdr_device.complex_buffer(step)
    for round_ in range(7):
        samples = (np.arange(counter, counter + step, dtype=np.float32) % 100000)
        pairs = np.empty(2 * step, dtype=np.float32)
        pairs[0::2], pairs[1::2] = samples, -samples
        device.push(pairs, "f32")
        got = device.read(sink, step, 50)
        assert got == step, round_
        np.testing.assert_array_equal(sink.real, samples)
        np.testing.assert_array_equal(sink.imag, -samples)
        counter += step
    assert device.stats()["overflows"] == 0


def test_a_block_that_does_not_fit_is_dropped_whole_and_counted(device):
    ring = device.stats()["ring"]
    device.push(np.zeros(2 * (ring - 100), np.float32), "f32")
    device.push(np.ones(2 * 200, np.float32), "f32")      # 100 free: this block is refused
    device.push(np.ones(2 * 50, np.float32), "f32")       # fits again: the episode is over
    stats = device.stats()
    assert stats["overflows"] == 1 and stats["dropped"] == 200 and stats["waiting"] == ring - 100 + 50
    device.push(np.ones(2 * 100, np.float32), "f32")      # exactly the room that is left: refused (50 free)
    device.push(np.ones(2 * 100, np.float32), "f32")      # still the same episode
    assert device.stats()["overflows"] == 2 and device.stats()["dropped"] == 400
    sink = sdr_device.complex_buffer(ring)
    assert device.read(sink, 1, 50) == ring - 50
    device.push(np.ones(2 * 10, np.float32), "f32")        # accepted again after the consumer read
    assert device.stats()["overflows"] == 2 and device.stats()["waiting"] == 10


def test_sample_rate_limits_name_the_nearest_supported_rates():
    sdr_device.check_sample_rate("rtlsdr", 2_000_000)
    sdr_device.check_sample_rate("rtlsdr", 250_000)
    sdr_device.check_sample_rate("hackrf", 20_000_000)
    with pytest.raises(ValueError, match="cannot sample at 500000 Hz.*250000"):
        sdr_device.check_sample_rate("rtlsdr", 500_000)
    with pytest.raises(ValueError, match="cannot sample at 1000000 Hz.*2000000"):
        sdr_device.check_sample_rate("hackrf", 1_000_000)


def test_only_rtl_sdr_and_hackrf_are_drivers():
    with pytest.raises(sdr_device.SdrError, match="unsupported SDR driver 'uhd'"):
        sdr_device.Device("uhd")
    assert sdr_device.SUPPORTED_DRIVERS == ("rtlsdr", "hackrf")


def test_opening_a_unit_that_is_not_there_says_so():
    with pytest.raises(sdr_device.SdrError):
        sdr_device.Device("rtlsdr", serial="no-such-serial-0")
    with pytest.raises(sdr_device.SdrError):
        sdr_device.Device("hackrf", serial="ffffffffffffffffffffffffffffffff")


def test_the_test_device_is_listed_when_asked_for():
    found = sdr_device.list_devices(("test",))
    assert found == [{"driver": "test", "index": 0, "serial": "test", "label": "Synthetic test device"}]
    assert all(d["driver"] in sdr_device.SUPPORTED_DRIVERS for d in sdr_device.list_devices())
