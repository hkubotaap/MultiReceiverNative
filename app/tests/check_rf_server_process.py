# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Verify the packaged server process, private IPC and live correction; no SDR."""
import os
import socket
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from core.pipeline.stack_supervisor import StackSupervisor
from core.rf.remote_iq import IQClient, stream_metadata, write_client_profile
from core.rf.backend_config import BackendConfig, ChannelizerConfig


def main():
    with socket.socket() as port_probe:
        port_probe.bind(("127.0.0.1", 0))
        port = port_probe.getsockname()[1]
    token = "process-test-access-key-0123456789"
    with tempfile.TemporaryDirectory(prefix="std-t98-rf-process-") as folder:
        directory = Path(folder)
        profile = directory / "remote.toml"
        metadata = stream_metadata(BackendConfig(channelizer=ChannelizerConfig(num_channels=97, pfb_num_channels=128)))
        write_client_profile(profile, metadata)
        raw = directory / "generated.cf32"
        sample = np.complex64(.1 - .02j)
        np.full(4000000, sample, dtype=np.complex64).tofile(raw)
        supervisor = StackSupervisor(ROOT, rf_mode="server", rf_token=token,
            service_python=sys.executable, backend_python=sys.executable,
            backend_args=("--config", str(profile), "--replay", str(raw), "--no-correct-iq",
                          "--rf-listen", "127.0.0.1", "--rf-port", str(port)))
        client = None
        try:
            supervisor.start()
            deadline = time.monotonic() + 10
            while supervisor.aggregator.rf_network is None:
                supervisor.poll(20)
                assert not supervisor.exit_message, supervisor.exit_message
                assert time.monotonic() < deadline, "RF server did not report ready"
            assert len(supervisor.process_views) == 1
            client = IQClient("127.0.0.1", port, token)
            assert client.metadata["format"] == "cs16-scaled-le"
            data = np.frombuffer(client.receive(), dtype="<c8")
            np.testing.assert_allclose(data, np.full(len(data), sample, dtype=np.complex64), atol=2e-6, rtol=0)
            assert supervisor.set_correct_iq(True)
            for _ in range(100):
                data = np.frombuffer(client.receive(), dtype="<c8")
                if abs(np.mean(data)) < .003:
                    break
            else:
                raise AssertionError("Live Correct IQ enable did not reach RF server")
            assert supervisor.set_correct_iq(False)
            for _ in range(100):
                data = np.frombuffer(client.receive(), dtype="<c8")
                if np.all(np.abs(data - sample) < 2e-6):
                    break
            else:
                raise AssertionError("Live Correct IQ bypass did not reach RF server")
            print("Packaged RF server process: authenticated TCP, private IPC, live Correct IQ ON/OFF verified; no SDR opened", flush=True)
        finally:
            if client is not None:
                client.close()
            supervisor.stop()


if __name__ == "__main__":
    main()
