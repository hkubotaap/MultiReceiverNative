# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Count the SDR's host-side overflows in the RF backend.

The 処理状況モニタ sees lost samples (RF処理 < 100%) but not where they were lost. A ring that
was full and dropped a block (core/rf/sdrio, counted once per episode) means the flowgraph did
not read in time (host side). Samples missing with no overflow never reached the ring
(USB / dongle side).
"""

_counter = None


def use_counter(counter):
    """Count from ``counter()`` (the device layer's ring overflows, core.rf.sdr_device); None stops counting."""
    global _counter
    _counter = counter


def overflow_count():
    """Overflows so far, or None where no local SDR is counted (replay, remote IQ)."""
    if _counter is None:
        return None
    try:
        return int(_counter())
    except Exception:
        return None
