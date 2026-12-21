# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import numpy as np
import pytest

from core.rf.spectrum import FFT_SIZE, decode, encode, measure


def tone(offset_hz, rate=800000, amplitude=1.0, count=FFT_SIZE * 8):
    t = np.arange(count) / rate
    return (amplitude * np.exp(2j * np.pi * offset_hz * t)).astype(np.complex64)


def test_tone_lands_on_its_frequency_at_full_scale():
    rate = 800000
    offset = 100 * rate / FFT_SIZE  # exactly on a bin
    db = measure(tone(offset, rate))
    assert len(db) == FFT_SIZE
    assert np.argmax(db) == FFT_SIZE // 2 + 100  # DC centred
    assert db.max() == pytest.approx(0.0, abs=0.1)


def test_negative_offset_and_level_scale():
    rate = 800000
    db = measure(tone(-250 * rate / FFT_SIZE, rate, amplitude=0.1))
    assert np.argmax(db) == FFT_SIZE // 2 - 250
    assert db.max() == pytest.approx(-20.0, abs=0.1)


def test_too_few_samples():
    assert measure(np.zeros(FFT_SIZE - 1, np.complex64)) is None


def test_roundtrip_and_validation():
    db = measure(tone(5000))
    state = encode(db, 7, 351.33e6, 800000)
    decoded, center, rate = decode(state)
    assert (center, rate) == (351.33e6, 800000)
    # float16 on the wire: half a step is 0.0625 dB below -128 dBFS.
    assert np.max(np.abs(decoded - db)) <= 0.0625
    with pytest.raises(ValueError):
        decode({**state, "bins": "not base64!"})
    with pytest.raises(ValueError):
        decode({**state, "rate": 0})


def test_squelch_threshold_travels_with_the_spectrum():
    import numpy as np
    from core.rf.spectrum import encode
    db = np.full(64, -80.0, dtype=np.float32)
    assert "squelch_db" not in encode(db, 1, 351e6, 8e5)
    assert encode(db, 1, 351e6, 8e5, squelch_db=-42.5)["squelch_db"] == -42.5
