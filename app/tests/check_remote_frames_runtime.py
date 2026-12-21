# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Frame delivery: server-side frames reach a client's frame socket; idle links survive."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ROOT = Path(__file__).resolve().parents[1]
TOKEN = "frame-test-access-key-0123456789"


def free_endpoint():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"127.0.0.1:{probe.getsockname()[1]}"


def main():
    import numpy as np
    from core.rf.backend_config import BackendConfig, ChannelizerConfig
    from core.rf.remote_iq import IQServer, IQClient, FRAME_FORMAT, stream_metadata, write_client_profile
    from ipc.message_schema import FRAME_FLAG_SYNC_DETECTED, FramePacket
    from ipc.transport.uds_seqpacket import UdsSeqpacketClient, UdsSeqpacketReceiver

    config = BackendConfig(channelizer=ChannelizerConfig(num_channels=97, pfb_num_channels=128))
    metadata = stream_metadata(config, FRAME_FORMAT)
    server = IQServer("127.0.0.1", 0, metadata, TOKEN)

    def frame(channel, sequence):
        symbols = np.resize(np.array([3, 1, -1, -3], dtype=np.int8), 192)
        return FramePacket(sequence, time.monotonic_ns(), channel, FRAME_FLAG_SYNC_DETECTED, symbols).encode()

    try:
        # Direct client: frames arrive in order, keepalives cover a silent band.
        client = IQClient("127.0.0.1", server.port, TOKEN)
        deadline = time.monotonic() + 3
        while not server.snapshot()["clients"]:
            assert time.monotonic() < deadline, "client never subscribed"
            time.sleep(.02)
        sent = [frame(5, 0), frame(97, 1)]
        for payload in sent:
            assert server.send(payload)
        assert [client.receive_frame() for _ in sent] == sent
        time.sleep(6)  # Longer than the client's 5 s socket timeout.
        late = frame(1, 2)
        assert server.send(late)
        assert client.receive_frame() == late
        client.close()
        print("direct frame client: ok (ordered, survived 6 s idle)", flush=True)

        # Backend relay process: frames reach the local protocol-service socket.
        env = dict(os.environ, STD_T98_RF_TOKEN=TOKEN, PYTHONUNBUFFERED="1",
                   STD_T98_MULTI_FRAME_SOCKET=free_endpoint(), STD_T98_MULTI_STATUS_SOCKET=free_endpoint())
        status = UdsSeqpacketReceiver(env["STD_T98_MULTI_STATUS_SOCKET"])
        with tempfile.TemporaryDirectory(prefix="t98-frames-") as folder:
            profile = Path(folder) / "remote.toml"
            write_client_profile(profile, metadata)
            log = open(Path(folder) / "backend.log", "w+")
            backend = subprocess.Popen([sys.executable, str(ROOT / "std_t98_30ch_multi_rf_backend.py"),
                                        "--config", str(profile), "--rf-remote", "127.0.0.1", "--rf-port", str(server.port)],
                                       cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                consumer = UdsSeqpacketClient(env["STD_T98_MULTI_FRAME_SOCKET"], retry_interval=.05, connect_timeout=30)
                assert status.recv(timeout_ms=10000) is not None, "relay published no status"
                deadline = time.monotonic() + 10
                while server.snapshot()["clients"] < 1:
                    assert time.monotonic() < deadline and backend.poll() is None, "relay never subscribed"
                    time.sleep(.05)
                relayed = [frame(ch, 10 + i) for i, ch in enumerate((2, 50, 96))]
                for payload in relayed:
                    # The relay accepts the protocol consumer lazily on its first send.
                    server.send(payload)
                    time.sleep(.05)
                received = []
                deadline = time.monotonic() + 5
                while len(received) < len(relayed) and time.monotonic() < deadline:
                    message = consumer.try_recv()
                    if message is None:
                        time.sleep(.02)
                    else:
                        received.append(message)
                # The first frame may be sent before the consumer is accepted;
                # whatever arrives must be unmodified and in order.
                assert len(received) >= 2, len(received)
                start = relayed.index(received[0])
                assert received == relayed[start:start + len(received)], "relayed frames changed or reordered"
                consumer.close()
                print(f"backend frame relay: ok ({len(received)}/{len(relayed)} frames relayed, "
                      f"traffic {server.snapshot()['bytes']} bytes)", flush=True)
            finally:
                backend.terminate()
                backend.wait(10)
                log.seek(0)
                output = log.read()
                log.close()
                status.close()
                if "Receiving demodulated frames" not in output:
                    print(output)
                    raise AssertionError("backend did not enter frame relay mode")
    finally:
        server.close()


if __name__ == "__main__":
    main()
