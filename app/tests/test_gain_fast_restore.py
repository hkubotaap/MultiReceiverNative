# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""After a strong nearby signal forces the gain down, it returns quickly once the signal is gone."""
from core.rf.auto_gain import RESTORE_BLOCK_WINDOWS, AutoGainController
from core.rf.hackrf_gain import HackRFAutoGainController, HackRFGains

QUIET = (-40.0, 0.0)     # normal band level
CLIP = (-10.0, 0.01)     # strong nearby transmitter: clipping


def _run(controller, windows, apply=None):
    """Feed measurements; like the backend, write each new gain back via apply()."""
    for measurement in windows:
        new = controller.update(*measurement)
        if new is not None and apply is not None:
            apply(new)


def test_generic_gain_returns_to_pre_overload_value_within_two_windows():
    agc = AutoGainController(40.0)
    _run(agc, [CLIP, CLIP, CLIP])
    assert agc.gain_db == 16.0
    # Strong signal gone: the band level at 16 dB is ~24 dB lower than before.
    assert agc.update(-64.0, 0.0) is None          # first calm window: wait
    assert agc.update(-64.0, 0.0) == 40.0          # second: straight back
    assert agc.gain_db == 40.0


def test_no_restore_while_the_strong_signal_is_still_present():
    agc = AutoGainController(40.0)
    _run(agc, [CLIP, CLIP])
    # Level at the reduced gain would be over the line again at 40 dB.
    for _ in range(5):
        assert agc.update(-30.0, 0.0) is None
    assert agc.gain_db == 24.0


def test_failed_restore_blocks_fast_restore_for_a_while():
    agc = AutoGainController(40.0)
    _run(agc, [CLIP, CLIP, (-60.0, 0.0), (-60.0, 0.0)])
    assert agc.gain_db == 40.0                       # restored
    _run(agc, [CLIP])                                # ...but it clips again at once
    assert agc.gain_db == 32.0
    # -35 dBFS: calm enough to restore (≈-27 dBFS at 40 dB) but not quiet enough
    # for the slow climb, so only the block keeps the gain where it is.
    calm = (-35.0, 0.0)
    for _ in range(RESTORE_BLOCK_WINDOWS):
        assert agc.update(*calm) is None
    assert agc.gain_db == 32.0
    _run(agc, [calm, calm])                          # block over: restore again
    assert agc.gain_db == 40.0


def test_manual_change_forgets_the_saved_gain():
    agc = AutoGainController(40.0)
    _run(agc, [CLIP, CLIP])
    agc.reset(20.0)                                  # user set the gain by hand
    _run(agc, [(-60.0, 0.0)] * 2)
    assert agc.gain_db == 20.0


def test_quiet_band_without_overload_still_climbs_slowly():
    agc = AutoGainController(20.0)
    assert [agc.update(*QUIET) for _ in range(6)] == [None, None, 22.0, None, None, 24.0]


def test_hackrf_restores_stages_after_burst_despite_backend_resets():
    start = HackRFGains(40, 32, False)
    controller = HackRFAutoGainController(start)
    # The backend calls reset(actual) after every write; that must not lose the saved gains.
    apply = controller.reset
    _run(controller, [CLIP, CLIP, CLIP], apply)
    assert controller.gains.total_db == start.total_db - 24
    calm = (-40.0 - 24, 0.0)
    _run(controller, [calm, calm], apply)
    assert controller.gains == start


def test_hackrf_restore_leaves_amp_to_its_cooldown():
    start = HackRFGains(40, 32, True)
    controller = HackRFAutoGainController(start)
    _run(controller, [CLIP, CLIP, CLIP], controller.reset)   # AMP off, then stages down
    dip = start.total_db - controller.gains.total_db
    _run(controller, [(-40.0 - dip, 0.0)] * 2, controller.reset)
    # LNA/VGA are back at once; AMP stays off (15-window overload cooldown).
    assert controller.gains == HackRFGains(40, 32, False)


def test_hackrf_manual_change_forgets_saved_gains():
    controller = HackRFAutoGainController(HackRFGains(40, 32))
    _run(controller, [CLIP, CLIP], controller.reset)
    controller.reset(HackRFGains(16, 16), reset_cooldown=True)   # GUI manual change
    _run(controller, [(-70.0, 0.0)] * 2, controller.reset)
    assert controller.gains == HackRFGains(16, 16)
