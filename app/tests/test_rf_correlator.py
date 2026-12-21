# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The C sync-word correlator (core/rf/chanbank/rf_correlator.c) against SyncWordCorrelator on real captures.

tools/rf_replay_compare.py runs a capture through the C front end and channel bank once with each correlator,
in a fresh interpreter, with the sample count as the clock; the frame packets and the status texts must be the
same bytes, with everything the live receiver runs: the re-extraction, the backfill and the call-head search
(test_rf_lookback_native.py compares the search function by function).
The captures live in data/iq_capture of a receiver install (or STD_T98_IQ_CAPTURE_DIR); the test skips where
there are none. Run it with the bundled Python (FFTW, as for the channel bank tests)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
FOLDER = Path(os.environ.get("STD_T98_IQ_CAPTURE_DIR") or APP.parent / "data" / "iq_capture")
CAPTURES = [FOLDER / name for name in ("20261201_221814_trig_uc0_351.2563MHz.cf32", "20261118_130058.cf32")]


def replay(capture, seconds, native):
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    command = [sys.executable, "-B", str(APP / "tools" / "rf_replay_compare.py"), str(capture), str(seconds), "--json"]
    if native:
        command.append("--native-correlator")
    result = subprocess.run(command, capture_output=True, text=True, env=environment, timeout=600)
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("capture", CAPTURES, ids=lambda path: path.name[:15])
def test_the_c_correlator_sends_the_python_correlators_frames(capture):
    if not capture.is_file() or not Path(str(capture) + ".json").is_file():
        pytest.skip("capture not here")
    python = replay(capture, 30, native=False)
    native = replay(capture, 30, native=True)
    assert python["frames"] > 300 and all(python["kinds"].get(kind) for kind in ("flywheel", "inverted", "dual"))
    for key in ("frames", "frames_digest", "statuses", "statuses_digest", "kinds"):
        assert native[key] == python[key], key
