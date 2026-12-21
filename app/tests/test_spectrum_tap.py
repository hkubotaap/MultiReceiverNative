# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""スペクトル表示の状態に、処理したサンプル数と時刻が載る(処理状況モニタの RF処理)。"""
import numpy as np
import pytest

gr = pytest.importorskip("gnuradio.gr")
from gnuradio import blocks  # noqa: E402

from core.rf.spectrum import FFT_SIZE, MAX_SEGMENTS, decode, make_tap  # noqa: E402


class Publisher:
    def __init__(self):
        self.states = []

    def publish(self, payload_dict):
        self.states.append(payload_dict["spectrum"])

    def close(self):
        pass


def test_the_tap_reports_every_sample_it_processed():
    publisher = Publisher()
    tap = make_tap(351e6, 800_000.0, publisher)
    samples = (np.random.default_rng(1).standard_normal(FFT_SIZE * MAX_SEGMENTS * 3) * 0.01).astype(np.complex64)
    top = gr.top_block()
    top.connect(blocks.vector_source_c(samples.tolist(), False), tap)
    top.run()
    assert tap.processed == len(samples)
    assert publisher.states and all("count" in s and "t" in s for s in publisher.states)
    counts = [s["count"] for s in publisher.states]
    assert counts == sorted(counts) and counts[-1] <= len(samples)
    decode(publisher.states[0])   # still a valid spectrum
