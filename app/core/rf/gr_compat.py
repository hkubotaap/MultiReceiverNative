# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""GNU Radio's modules when they are there and wanted, core/rf/native_flow.py's stand-ins when not.

The receiver's modules import ``gr``, ``blocks``, ``filter``, ``window`` ... from here. Setting
STD_T98_NO_GR=1 (or having no GNU Radio) gives the native runtime: no GNU Radio is imported, so the
process starts faster and needs none of its DLLs. The C channel bank and front end are the only
demodulation path in that mode (core/rf/channel_bank.py, frontend.py).
"""
import os

NO_GR_ENV = "STD_T98_NO_GR"


def wanted():
    """False when the environment asks for the native runtime."""
    return os.environ.get(NO_GR_ENV, "") not in ("1", "true", "yes")


NATIVE = True
if wanted():
    try:
        from gnuradio import analog, blocks, digital, gr  # noqa: F401
        from gnuradio import filter  # noqa: F401,A004
        from gnuradio.fft import window  # noqa: F401
        from gnuradio.filter import pfb  # noqa: F401
        NATIVE = False
    except ImportError:
        pass
if NATIVE:
    from core.rf.native_flow import analog, blocks, digital, filter, gr, pfb, window  # noqa: F401,A004
