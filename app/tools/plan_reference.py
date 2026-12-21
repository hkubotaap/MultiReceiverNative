# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The Python backend's pipeline plan (--write-plan) without a radio: the reference the C++ planner is compared with.

  python app/tools/plan_reference.py <the backend's arguments> --write-plan PATH

The backend opens the SDR while it builds the receiver; here the radio is a stand-in that takes everything and answers nothing,
so the plan comes out from the configuration alone (the plan holds no value read from the device).
Exit codes are the backend's: 0 with the plan written, 3 when rf_backend.exe does not cover the receiver, anything else for an error.
"""
import os
from pathlib import Path
import sys

os.environ.setdefault("STD_T98_NO_GR", "1")
os.environ.setdefault("STD_T98_RF_PROGRAM", "1")
os.environ.setdefault("STD_T98_MULTI_FRAME_SOCKET", "127.0.0.1:49811")   # the backend listens for the frame consumer: not the running receiver's port
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class FakeDevice:
    sample_rate = 0.0

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def open_source(sdr_cfg, lo_offset_hz=0.0):
    from core.rf.sdr_source import ConfiguredSource
    configured = ConfiguredSource(FakeDevice(), sdr_cfg.driver, sdr_cfg.gain_element)
    if configured.is_hackrf:
        configured.hackrf_gains = sdr_cfg.resolved_hackrf_gains()
    return configured


class FakeIQClient:
    """An RF IQ server that is not there: the metadata comes from the file STD_T98_FAKE_REMOTE names."""
    bytes_received = 0
    samples_received = 0

    def __init__(self, host, port, token, metadata_only=False, timeout=5.0, defer_stream=False):
        import json
        self.metadata = json.loads(Path(os.environ["STD_T98_FAKE_REMOTE"]).read_text(encoding="utf-8"))
        from core.rf.remote_iq import client_config
        client_config(self.metadata)
        import threading
        self.closed = threading.Event()

    def close(self):
        self.closed.set()


if __name__ == "__main__":
    if os.environ.get("STD_T98_FAKE_REMOTE"):
        import core.rf.remote_iq as remote_iq
        remote_iq.IQClient = FakeIQClient
    import std_t98_30ch_multi_rf_backend as backend
    backend.open_source = open_source
    backend.main()
