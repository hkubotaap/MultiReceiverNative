# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The C front end calls the blocks reading its corrected stream itself (spectrum, frequency error)."""
import numpy as np
import pytest

from core.rf import frontend

pytestmark = pytest.mark.skipif(not frontend.available(), reason="C front end not built")


class Tap:
    def __init__(self, fail_after=None):
        self.chunks, self.fail_after, self.stopped = [], fail_after, False

    def work(self, input_items, output_items):
        if self.fail_after is not None and len(self.chunks) >= self.fail_after:
            raise RuntimeError("tap broke")
        self.chunks.append(np.array(input_items[0]))
        return len(input_items[0])

    def stop(self):
        self.stopped = True
        return True


def make_block():
    from core.rf.frontend_block import FrontEndBlock
    taps = np.ones(64, dtype=np.float32) / 64
    return FrontEndBlock(32, taps, 1, 1, None, None, list(range(8)), 400000.0, batch_seconds=0.01)


def test_taps_get_exactly_the_corrected_output():
    block = make_block()
    first, second = Tap(), Tap()
    block.taps += [first, second]
    rng = np.random.default_rng(2)
    samples = (rng.normal(0, .3, 30000) + 1j * rng.normal(0, .3, 30000)).astype(np.complex64)
    corrected = []
    for start in range(0, len(samples), 2500):
        for port, chunk in block.feed(0, samples[start:start + 2500]):
            if port == 0:
                corrected.append(chunk)
    assert len(corrected) > 3
    for tap in (first, second):
        assert [c.tobytes() for c in tap.chunks] == [c.tobytes() for c in corrected]
    block.stop()
    assert first.stopped and second.stopped


def test_a_failing_tap_is_dropped_and_the_rest_go_on(capsys):
    block = make_block()
    broken, healthy = Tap(fail_after=1), Tap()
    block.taps += [broken, healthy]
    samples = np.full(20000, 0.1 + 0.1j, dtype=np.complex64)
    outputs = block.feed(0, samples)
    assert len(healthy.chunks) == len([o for o in outputs if o[0] == 0]) > 2
    assert block.taps == [healthy] and len(broken.chunks) == 1
    assert "stops reading the corrected stream" in capsys.readouterr().out
