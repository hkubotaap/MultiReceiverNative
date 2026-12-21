# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RF処理の「取りこぼし累計」は時刻のゆらぎで増えない(以前は正の側だけ足して毎分数秒増えた)。"""
import numpy as np

from app.perf_monitor import RfRate
from core.rf.spectrum import encode

RATE = 800_000.0


def state(count, at):
    return encode(np.zeros(16, dtype=np.float32), 0, 351e6, RATE, count, at)


def test_jitter_alone_loses_nothing():
    rate = RfRate()
    rng = np.random.default_rng(3)
    for step in range(1200):                       # 2 minutes, published every 0.1 s
        at = step / 10
        count = int((at + rng.uniform(-0.05, 0.05)) * RATE)   # 50 ms processing chunks
        rate.feed(state(max(0, count), at))
    assert rate.lost_sec == 0.0


def test_a_real_gap_is_counted_once():
    rate = RfRate()
    count = 0
    for step in range(600):
        at = step / 10
        count += int(RATE / 10) if not 200 <= step < 215 else 0   # 1.5 s that never arrived
        rate.feed(state(count, at))
    assert abs(rate.lost_sec - 1.5) < 0.15
