# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Real AMBE + audio-process IPC: key wait, late key, replay from packet zero.

No SDR or speaker is opened; a paced output stream records the decoded PCM.
Run with the receiver's Python and --raw pointing to an SDR# recording.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
pass  # AMBE+2 decoder is bundled at app/vendor/ambe2


def endpoint():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        return f"127.0.0.1:{sock.getsockname()[1]}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", required=True)
    args = parser.parse_args()
    from post_decode import read_raw
    from ipc.message_schema import VoiceBurstPacket, SecretCrackRequestPacket, SecretCrackResultPacket, SECRET_RESULT_FULL_SEARCH
    from ipc.transport.uds_seqpacket import UdsSeqpacketServer, UdsSeqpacketReceiver
    _,frames,_,_ = read_raw(args.raw)
    assert len(frames) >= 30
    with tempfile.TemporaryDirectory(prefix="std98-replay-test-") as directory:
        data = Path(directory)
        env = os.environ.copy()
        for label in ("VOICE","STATUS","SECRET_REQUEST","SECRET_RESULT"):
            env[f"STD_T98_MULTI_{label}_SOCKET"] = endpoint()
        env["PYTHONPATH"] = str(ROOT)
        env["REPLAY_TEST_DIR"] = str(data)
        settings = data/"settings.json"
        settings.write_text(json.dumps({"voice_output":True,"recording":False,"speaker_agc":False,
                                        "noise_suppression":False,"volume":1,"crc_min_percent":0}),encoding="utf-8")
        child = data/"child.py"
        child.write_text('''import os,time
from pathlib import Path
import std_t98_multi_audio_service as service
from core.audio.secret_replay import SecretReplayCall
directory=Path(os.environ["REPLAY_TEST_DIR"])
original=SecretReplayCall.render
def render(self,item):
    with open(directory/"sequence.txt","a") as log:
        log.write(str(item[0].sequence)+"\\n")
    return original(self,item)
SecretReplayCall.render=render
class Stream:
    def write(self,pcm):
        with open(directory/"pcm.bin","ab") as stream:
            stream.write(pcm)
        time.sleep(len(pcm)/96000)
        return False
    def close(self): pass
service._open_audio_stream=lambda *_:Stream()
service.main()
''',encoding="utf-8")
        voice = UdsSeqpacketServer(env["STD_T98_MULTI_VOICE_SOCKET"])
        request = UdsSeqpacketReceiver(env["STD_T98_MULTI_SECRET_REQUEST_SOCKET"])
        result = UdsSeqpacketServer(env["STD_T98_MULTI_SECRET_RESULT_SOCKET"])
        status = UdsSeqpacketReceiver(env["STD_T98_MULTI_STATUS_SOCKET"])
        log = open(data/"child.log","w",encoding="utf-8")
        stop = data/"stop"
        process = subprocess.Popen([sys.executable,str(child),"--headless","--gain","1",
                                    "--audio-settings",str(settings),"--status-socket",env["STD_T98_MULTI_STATUS_SOCKET"],
                                    "--stop-file",str(stop)],env=env,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        try:
            for index in range(15):
                packet = VoiceBurstPacket(index,2,1,0,index,1,b"".join(frames[index]),
                                          {"crc_ok":True,"parity_ok":True,"mode":3})
                deadline = time.monotonic()+10
                while not voice.send(packet.encode()):
                    if time.monotonic() > deadline or process.poll() is not None:
                        raise AssertionError("Audio client did not connect: "+(data/"child.log").read_text())
                    time.sleep(.02)
                time.sleep(.015)
            payload = request.recv(timeout_ms=5000)
            assert payload, "No key-search request arrived."
            query = SecretCrackRequestPacket.decode(payload)
            time.sleep(2.2)  # The transmission ends before a late key arrives.
            assert not (data/"pcm.bin").exists(), "Encrypted audio played before a key was available."
            answer = SecretCrackResultPacket(query.sequence,2,query.session_id,2945,SECRET_RESULT_FULL_SEARCH)
            assert result.send(answer.encode())
            deadline = time.monotonic()+8
            while time.monotonic() < deadline:
                if (data/"pcm.bin").exists() and (data/"pcm.bin").stat().st_size == 15*7680:
                    break
                if process.poll() is not None:
                    raise AssertionError("Audio child exited: "+(data/"child.log").read_text())
                time.sleep(.02)
            assert (data/"pcm.bin").stat().st_size == 15*7680, "Buffered call was trimmed."
            assert [int(n) for n in (data/"sequence.txt").read_text().splitlines()] == list(range(15))
            stop.touch()
            assert process.wait(timeout=5) == 0
            print("Native audio IPC: no output before key; late key replayed all 15 bursts from packet zero in order.")
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            for connection in (voice,request,result,status):
                connection.close()
            log.close()


if __name__ == "__main__":
    main()
