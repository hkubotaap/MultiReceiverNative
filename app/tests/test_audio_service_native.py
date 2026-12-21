# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's audio_service_native.exe (step 1: connections, decoding, status, stop file) against a fake protocol service."""
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time

import pytest
sys.path.insert(0, str(Path(__file__).parent))

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in ((Path(os.environ["T98_AUDIO_SERVICE_EXE"]),) if os.environ.get("T98_AUDIO_SERVICE_EXE") else ()) + (NATIVE / "bin" / "audio_service_native.exe", NATIVE / "build" / "audio_service_native.exe",
                        NATIVE / "build" / "Release" / "audio_service_native.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="audio_service_native.exe is not built")
sys.path.insert(0, str(APP))

from ipc.message_schema import STATUS_SOURCE_AUDIO, StatusPacket, VoiceBurstPacket, VOICE_FORMAT_AMBE_2450, VOICE_FORMAT_RAW_3600


def listener():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(10)
    return server, server.getsockname()[1]


def framed(payload):
    return struct.pack(">I", len(payload)) + payload


def read_messages(connection, seconds):
    connection.settimeout(0.2)
    buffer, out, end = b"", [], time.time() + seconds
    while time.time() < end:
        try:
            chunk = connection.recv(65536)
            if not chunk:
                break
            buffer += chunk
        except socket.timeout:
            pass
        except ConnectionResetError:
            break
        while len(buffer) >= 4 and len(buffer) >= 4 + struct.unpack(">I", buffer[:4])[0]:
            size = struct.unpack(">I", buffer[:4])[0]
            out.append(buffer[4:4 + size])
            buffer = buffer[4 + size:]
    return out


def test_the_service_decodes_reports_and_stops(tmp_path):
    voice_server, voice_port = listener()
    status_server, status_port = listener()
    stop = tmp_path / "stop"
    environment = dict(os.environ, STD_T98_AUDIO_PCM_DUMP=str(tmp_path / "mix.pcm"), STD_T98_MULTI_VOICE_SOCKET=f"127.0.0.1:{voice_port}", STD_T98_AUDIO_REPORT_SEC="0.5")
    process = subprocess.Popen([str(EXE), "--headless", "--status-socket", f"127.0.0.1:{status_port}", "--stop-file", str(stop)], env=environment)
    try:
        voice, _ = voice_server.accept()
        status, _ = status_server.accept()
        good = [VoiceBurstPacket(i, 3, 0, 0, i, VOICE_FORMAT_AMBE_2450, bytes(7 * 4), {"codec": "ambe"} if i % 2 else None).encode() for i in range(5)]
        for packet in good:
            voice.sendall(framed(packet))
        voice.sendall(framed(b"\x01\x00\x02"))   # a broken packet
        messages = read_messages(status, 2.0)
        summaries = [StatusPacket.decode(m).to_dict() for m in messages]
        assert summaries and all(StatusPacket.decode(m).source == STATUS_SOURCE_AUDIO for m in messages)
        last = summaries[-1]
        assert last["event"] == "service_metrics" and last["voice_bursts"] == 5 and "1 bad" in last["summary"]
        stop.write_text("stop")
        assert process.wait(timeout=5) == 0
    finally:
        if process.poll() is None:
            process.kill()
        voice_server.close()
        status_server.close()


def test_the_service_ends_when_the_voice_connection_closes(tmp_path):
    voice_server, voice_port = listener()
    environment = dict(os.environ, STD_T98_AUDIO_PCM_DUMP=str(tmp_path / "mix.pcm"), STD_T98_MULTI_VOICE_SOCKET=f"127.0.0.1:{voice_port}")
    process = subprocess.Popen([str(EXE), "--headless"], env=environment)
    try:
        voice, _ = voice_server.accept()
        voice.close()
        assert process.wait(timeout=5) == 1
    finally:
        if process.poll() is None:
            process.kill()
        voice_server.close()


def free_port():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def test_a_tap_replays_into_the_service(tmp_path):
    """tools/replay_voice_tap.py plays what STD_T98_AUDIO_TAP recorded; the native service reads every packet."""
    from ipc.message_schema import SecretCrackResultPacket
    tap = tmp_path / "tap.bin"
    with open(tap, "wb") as stream:
        for i in range(6):
            payload = VoiceBurstPacket(i, 2, 0, 0, i, VOICE_FORMAT_AMBE_2450, bytes(7 * 4)).encode()
            stream.write(struct.pack("<cdI", b"V", 1000.0 + i * 0.05, len(payload)) + payload)
        result = SecretCrackResultPacket(1, 2, 3, 100, 1).encode()
        stream.write(struct.pack("<cdI", b"S", 1000.4, len(result)) + result)
    voice_port, secret_port = free_port(), free_port()
    status_server, status_port = listener()
    stop = tmp_path / "stop"
    environment = dict(os.environ, STD_T98_AUDIO_PCM_DUMP=str(tmp_path / "mix.pcm"), STD_T98_MULTI_VOICE_SOCKET=f"127.0.0.1:{voice_port}", STD_T98_MULTI_SECRET_RESULT_SOCKET=f"127.0.0.1:{secret_port}", STD_T98_AUDIO_REPORT_SEC="0.5")
    replay = subprocess.Popen([sys.executable, str(APP / "tools" / "replay_voice_tap.py"), str(tap), "--voice", f"127.0.0.1:{voice_port}", "--secret-result", f"127.0.0.1:{secret_port}", "--hold", "6"])
    time.sleep(0.5)
    service = subprocess.Popen([str(EXE), "--headless", "--status-socket", f"127.0.0.1:{status_port}", "--stop-file", str(stop)], env=environment)
    try:
        status, _ = status_server.accept()
        summaries = [StatusPacket.decode(m).to_dict() for m in read_messages(status, 3.0)]
        assert summaries and summaries[-1]["voice_bursts"] == 6 and "keys=1" in summaries[-1]["summary"].split()
        stop.write_text("stop")
        service.wait(timeout=5)
    finally:
        for process in (service, replay):
            if process.poll() is None:
                process.kill()
        status_server.close()


def test_one_plain_call_plays_what_the_python_decode_gives(tmp_path):
    """One channel, no lost bursts: the mix the service writes is the Python decode, interpolation and mix of the same bursts, sample for sample."""
    import random
    import numpy as np
    from core.audio.live_mixer import mix_chunks
    from core.audio.native_playback import LivePlayback
    from core.audio.recordings import AudioSettings
    from ipc.message_schema import VOICE_FORMAT_RAW_3600
    rng = random.Random(7)
    quality = {"mode": 3, "crc_ok": True, "parity_ok": True, "missed": 0, "csm": "200100002"}
    packets = [VoiceBurstPacket(i, 2, 0, 0, i, VOICE_FORMAT_RAW_3600, bytes(rng.randrange(256) for _ in range(36)), quality) for i in range(20)]
    tap = tmp_path / "tap.bin"
    with open(tap, "wb") as stream:
        for i, p in enumerate(packets):
            payload = p.encode()
            stream.write(struct.pack("<cdI", b"V", 1000.0 + i * 0.08, len(payload)) + payload)
    options = AudioSettings(str(tmp_path / "none.json"), None).values
    decoder = LivePlayback(agc_gain=3.2)
    want = b""
    for p in packets:
        pcm_8k, _ = decoder.decode(p, 0, options, None)
        want += mix_chunks([decoder.upsample(pcm_8k, 6, options.get("hq_resampler", True))], (1.0 if options.get("speaker_agc", True) else 4.0) * options.get("volume", 1.0))
    voice_port = free_port()
    stop = tmp_path / "stop"
    dump = tmp_path / "mix.pcm"
    environment = dict(os.environ, STD_T98_AUDIO_PCM_DUMP=str(dump), STD_T98_MULTI_VOICE_SOCKET=f"127.0.0.1:{voice_port}")
    replay = subprocess.Popen([sys.executable, str(APP / "tools" / "replay_voice_tap.py"), str(tap), "--voice", f"127.0.0.1:{voice_port}", "--hold", "6"])
    time.sleep(0.5)
    service = subprocess.Popen([str(EXE), "--headless", "--audio-settings", str(tmp_path / "none.json"), "--record-dir", str(tmp_path / "rec"), "--stop-file", str(stop)], env=environment)
    try:
        time.sleep(4.0)
        stop.write_text("stop")
        service.wait(timeout=10)
    finally:
        for process in (service, replay):
            if process.poll() is None:
                process.kill()
    got = dump.read_bytes()
    assert any(want), "the reference is silent"
    assert len(got) == len(want), (len(got), len(want))
    assert got == want


def test_a_ralcwi_call_plays_through_the_neural_vocoder(tmp_path):
    """RALCWI bursts on the voice socket: muted until the onnxruntime session has loaded, then decoded, played (the mix dump) and reported."""
    import numpy as np
    root = APP.parent
    model_dir = root / "vocoders" / "ralcwi_ai" / "tmp" / "wave_release_ja_v6"
    if not ((model_dir / "ralcwi_packet.onnx").is_file() and (model_dir / "ralcwi_layout.json").is_file()
            and (root / "python" / "Lib" / "site-packages" / "onnxruntime" / "capi" / "onnxruntime.dll").is_file()):
        pytest.skip("the RALCWI ONNX export is missing (app/tools/export_ralcwi_onnx.py)")
    recordings = sorted((root / "data" / "raw").glob("2026-11-15/*_ralcwi.t98raw"), key=lambda p: -p.stat().st_size)
    if not recordings:
        pytest.skip("no RALCWI recording in data/raw")
    data = recordings[0].read_bytes()
    payloads = [data[i:i + 36] for i in range(52, 52 + 36 * 200, 36)]
    voice_server, voice_port = listener()
    status_server, status_port = listener()
    dump, stop = tmp_path / "mix.pcm", tmp_path / "stop"
    environment = dict(os.environ, DCR_RALCWI_AI_LIVE="1", STD_T98_AUDIO_PCM_DUMP=str(dump), STD_T98_MULTI_VOICE_SOCKET=f"127.0.0.1:{voice_port}", STD_T98_AUDIO_REPORT_SEC="0.5")
    process = subprocess.Popen([str(EXE), "--headless", "--app-root", str(APP), "--record-dir", str(tmp_path / "data"), "--status-socket", f"127.0.0.1:{status_port}", "--stop-file", str(stop)], env=environment)
    try:
        voice, _ = voice_server.accept()
        status, _ = status_server.accept()
        quality = {"codec": "ralcwi", "crc_ok": True, "parity_ok": True, "mode": 3, "missed": 0, "sacch": {"MsgType": 1, "CallStat": 0, "UserCode": 0, "MakerCode": None}}
        reasons = []
        for i, payload in enumerate(payloads):
            voice.sendall(framed(VoiceBurstPacket(i, 3, 0, 0, i, VOICE_FORMAT_RAW_3600, payload, quality).encode()))
            time.sleep(0.08)
            if i % 20 == 19:
                reasons += [StatusPacket.decode(m).to_dict().get("audio_status") for m in read_messages(status, 0.05)]
        reasons += [StatusPacket.decode(m).to_dict().get("audio_status") for m in read_messages(status, 1.0)]
        reasons = [r for r in reasons if isinstance(r, str)]
        assert any("ニューラルボコーダ" in r for r in reasons), reasons
        stop.write_text("stop")
        assert process.wait(timeout=10) == 0
        mix = np.fromfile(dump, np.int16)
        assert len(mix) > 48000 and np.abs(mix).max() > 500      # speech reached the mix
        raw = list((tmp_path / "data" / "raw").glob("*/*_ralcwi.t98raw"))
        wav = list((tmp_path / "data" / "rec").glob("*/*_ralcwi_live.wav"))
        assert len(raw) == 1 and len(wav) == 1                      # the call was recorded and its WAV decoded
        assert raw[0].read_bytes()[49] == 1 and raw[0].stat().st_size == 52 + 36 * len(payloads)
        recorded = np.frombuffer(wav[0].read_bytes()[44:], np.int16)
        assert len(recorded) >= 640 * len(payloads) and np.abs(recorded).max() > 500
    finally:
        if process.poll() is None:
            process.kill()
        voice_server.close()
        status_server.close()


def test_a_tokuder_call_plays_and_is_recorded(tmp_path):
    """STD-T99 frames (the ARIB test signal) on a channel the settings give to TOKUDER: decoded by the C decoder, played, reported and recorded."""
    import numpy as np
    from test_t99 import SACCH, TC1, TC2, air_frame
    root = APP.parent
    if not (root / "vocoders" / "tokuder" / "tokuder48_causal_v1.tkw").is_file():
        pytest.skip("the TOKUDER weights are missing")
    settings = tmp_path / "audio_settings.json"
    settings.write_text(json.dumps({"channel_codecs": {"4": "tokuder"}}), encoding="utf-8")
    voice_server, voice_port = listener()
    status_server, status_port = listener()
    dump, stop = tmp_path / "mix.pcm", tmp_path / "stop"
    environment = dict(os.environ, STD_T98_AUDIO_PCM_DUMP=str(dump), STD_T98_MULTI_VOICE_SOCKET=f"127.0.0.1:{voice_port}", STD_T98_AUDIO_REPORT_SEC="0.5")
    process = subprocess.Popen([str(EXE), "--headless", "--app-root", str(APP), "--record-dir", str(tmp_path / "data"), "--audio-settings", str(settings),
                                "--status-socket", f"127.0.0.1:{status_port}", "--stop-file", str(stop)], env=environment)
    try:
        voice, _ = voice_server.accept()
        status, _ = status_server.accept()
        statuses = []
        for i in range(150):
            bits = air_frame("D5DF" + SACCH[i % 4] + TC1 + TC2)
            hex_text = int("".join(map(str, bits)), 2).to_bytes(48, "big").hex()
            voice.sendall(framed(VoiceBurstPacket(i, 4, 0, 0, i, VOICE_FORMAT_RAW_3600, bytes(36), {"frame_dw_hex": hex_text}).encode()))
            time.sleep(0.04)
            if i % 25 == 24:
                statuses += [StatusPacket.decode(m).to_dict().get("audio_status") for m in read_messages(status, 0.05)]
        statuses += [StatusPacket.decode(m).to_dict().get("audio_status") for m in read_messages(status, 1.0)]
        statuses = [s for s in statuses if isinstance(s, str)]
        assert any(s == "Playing" for s in statuses) or any("127-0123456" in s for s in statuses), statuses
        stop.write_text("stop")
        assert process.wait(timeout=10) == 0
        mix = np.fromfile(dump, np.int16)
        assert len(mix) > 48000 and np.abs(mix).max() > 100
        raw = list((tmp_path / "data" / "raw").glob("*/*_tokuder.t98raw"))
        wav = list((tmp_path / "data" / "rec").glob("*/*_tokuder_live.wav"))
        assert len(raw) == 1 and len(wav) == 1 and raw[0].read_bytes()[49] == 2
        assert len(wav[0].read_bytes()) > 44 + 2 * 8000
    finally:
        if process.poll() is None:
            process.kill()
        voice_server.close()
        status_server.close()


def plain_voice_payloads(count):
    """Real AMBE+2 bursts (their FEC passes), from a plain recording of data/raw."""
    root = APP.parent / "data" / "raw"
    for path in sorted(root.glob("2026-11-13/*.t98raw")):
        if path.name.endswith(("_ralcwi.t98raw", "_tokuder.t98raw")) or path.stat().st_size < 52 + 36 * count:
            continue
        data = path.read_bytes()
        if data[:8] == b"T98RAW03" and data[48] == 1 and data[49] == 0:
            return [data[52 + 36 * i:52 + 36 * (i + 1)] for i in range(count)]
    pytest.skip("no plain AMBE+2 recording with enough bursts in data/raw")


def test_a_secret_call_asks_the_secret_service_for_its_key(tmp_path):
    """The key search of the audio service against the Python's own bookkeeping (std_t98_multi_audio_service._maybe_send_secret_request) on real
    bursts (some fail the FEC and clear the window): which request is sent, its burst count, key and bytes; the status events of a result."""
    import std_t98_multi_audio_service as service
    from core.audio.ambe_adapter import fec_demod_with_errors
    from ipc.message_schema import SecretCrackRequestPacket, SecretCrackResultPacket
    total, result_before = 60, 20
    payloads = plain_voice_payloads(total)
    reports = [[fec_demod_with_errors(p[9 * i:9 * i + 9]) for i in range(4)] for p in payloads]
    quality = {"crc_ok": True, "parity_ok": True, "mode": 3, "missed": 0, "sacch": {"MsgType": 0, "CallStat": 1, "UserCode": 5}}

    class Capture:
        def __init__(self):
            self.sent = []

        def try_send(self, data):
            self.sent.append(SecretCrackRequestPacket.decode(data))
            return True

    state, capture, sequence = service.SecretChannelState(), Capture(), 0
    state.session_id += 1                                       # the call's new decoder, then the session of its first secret burst
    service._start_secret_session(state)
    for index in range(total):
        if index == result_before:
            state.pending_request, state.active_key = False, 12345
        good = not any(r.bad for r in reports[index])
        if not good:
            state.burst_window.clear()
        else:
            state.burst_window.append(b"".join(r.payload for r in reports[index]))
        packet = VoiceBurstPacket(index, 6, 1, 0, index, VOICE_FORMAT_RAW_3600, payloads[index], quality)
        sequence, _ = service._maybe_send_secret_request(packet, state, capture, sequence)
    expected = capture.sent
    assert len(expected) >= 2, "the recording must produce a first request and a re-check"

    voice_server, voice_port = listener()
    status_server, status_port = listener()
    request_server, request_port = listener()
    result_server, result_port = listener()
    stop = tmp_path / "stop"
    environment = dict(os.environ, STD_T98_AUDIO_PCM_DUMP=str(tmp_path / "mix.pcm"), STD_T98_MULTI_VOICE_SOCKET=f"127.0.0.1:{voice_port}",
                       STD_T98_MULTI_SECRET_RESULT_SOCKET=f"127.0.0.1:{result_port}", STD_T98_MULTI_SECRET_REQUEST_SOCKET=f"127.0.0.1:{request_port}")
    process = subprocess.Popen([str(EXE), "--headless", "--app-root", str(APP), "--record-dir", str(tmp_path / "data"), "--status-socket", f"127.0.0.1:{status_port}",
                                "--stop-file", str(stop)], env=environment)
    try:
        voice, _ = voice_server.accept()
        result, _ = result_server.accept()
        request, _ = request_server.accept()
        status, _ = status_server.accept()
        events, requests = [], []

        def collect(seconds=0.1):
            events.extend(StatusPacket.decode(m).to_dict() for m in read_messages(status, seconds))
            requests.extend(SecretCrackRequestPacket.decode(m) for m in read_messages(request, 0.02))

        for index in range(total):
            if index == result_before:
                collect(0.3)
                assert requests, "a request must have been sent before the result"
                result.sendall(framed(SecretCrackResultPacket(1, 6, requests[0].session_id, 12345, 3).encode()))
                time.sleep(0.3)
                collect(0.2)
            voice.sendall(framed(VoiceBurstPacket(index, 6, 1, 0, index, VOICE_FORMAT_RAW_3600, payloads[index], quality).encode()))
            time.sleep(0.03)
        collect(0.5)
        assert [(r.channel_id, r.session_id, r.current_key, r.burst_count, r.payload) for r in requests] ==                [(r.channel_id, r.session_id, r.current_key, r.burst_count, r.payload) for r in expected]
        assert any(e.get("secret_status") == "Collecting" for e in events) and any(e.get("secret_status") == "Search Pending" for e in events)
        assert any(e.get("secret_status") == "Full Search Hit" and e.get("secret_key") == 12345 and e.get("audio_status") == "Replaying from start" for e in events), events
        stop.write_text("stop")
        assert process.wait(timeout=10) == 0
    finally:
        if process.poll() is None:
            process.kill()
        for server in (voice_server, status_server, request_server, result_server):
            server.close()


def test_a_secret_recording_is_repaired_when_its_key_arrives(tmp_path):
    """A secret call is recorded while it waits for its key; after the call has ended and been closed, the secret service's result for its session
    makes the service decode the recording again with the key: the EDU rows say so and the WAV is replaced; the RAW stays."""
    from ipc.message_schema import SecretCrackRequestPacket, SecretCrackResultPacket
    payloads = plain_voice_payloads(40)
    quality = {"crc_ok": True, "parity_ok": True, "mode": 3, "missed": 0, "csm": "200100002", "sacch": {"MsgType": 0, "CallStat": 1, "UserCode": 5}}
    voice_server, voice_port = listener()
    status_server, status_port = listener()
    request_server, request_port = listener()
    result_server, result_port = listener()
    stop = tmp_path / "stop"
    data = tmp_path / "data"
    environment = dict(os.environ, STD_T98_AUDIO_PCM_DUMP=str(tmp_path / "mix.pcm"), STD_T98_MULTI_VOICE_SOCKET=f"127.0.0.1:{voice_port}",
                       STD_T98_MULTI_SECRET_RESULT_SOCKET=f"127.0.0.1:{result_port}", STD_T98_MULTI_SECRET_REQUEST_SOCKET=f"127.0.0.1:{request_port}")
    process = subprocess.Popen([str(EXE), "--headless", "--app-root", str(APP), "--record-dir", str(data), "--status-socket", f"127.0.0.1:{status_port}",
                                "--stop-file", str(stop)], env=environment)
    try:
        voice, _ = voice_server.accept()
        result, _ = result_server.accept()
        request, _ = request_server.accept()
        status, _ = status_server.accept()
        for index, payload in enumerate(payloads):
            voice.sendall(framed(VoiceBurstPacket(index, 6, 1, 0, index, VOICE_FORMAT_RAW_3600, payload, quality).encode()))
            time.sleep(0.03)
        read_messages(status, 0.2)
        requests = [SecretCrackRequestPacket.decode(m) for m in read_messages(request, 0.2)]
        assert requests, "the call must have asked for its key"
        session = requests[0].session_id
        deadline = time.time() + 12                              # the call is closed 2 s after its last burst
        while time.time() < deadline and not list((data / "raw").glob("*/*.t98raw")):
            time.sleep(0.2)
        raws, edus, wavs = (list((data / kind).glob(f"*/*.{ext}")) for kind, ext in (("raw", "t98raw"), ("edu", "jsonl"), ("rec", "wav")))
        assert len(raws) == len(edus) == len(wavs) == 1
        time.sleep(3.0)
        raw_before, wav_before = raws[0].read_bytes(), wavs[0].read_bytes()
        rows_before = [json.loads(line) for line in edus[0].read_text(encoding="utf-8").splitlines() if line.strip()]
        assert all(not r.get("playback", {}).get("key_restored") for r in rows_before if r.get("type") == "frame")
        result.sendall(framed(SecretCrackResultPacket(1, 6, session, 12345, 3).encode()))
        deadline = time.time() + 15
        rows = rows_before
        while time.time() < deadline:
            time.sleep(0.3)
            rows = [json.loads(line) for line in edus[0].read_text(encoding="utf-8").splitlines() if line.strip()]
            if all(r.get("playback", {}).get("key_restored") for r in rows if r.get("type") == "frame"):
                break
        frames = [r for r in rows if r.get("type") == "frame"]
        assert len(frames) == len(payloads) and all(r["playback"].get("key_restored") for r in frames)
        assert frames[0]["capture_playback"]["reason"] in ("Key required", "Call state pending")
        assert wavs[0].read_bytes() != wav_before and len(wavs[0].read_bytes()) == len(wav_before)
        assert raws[0].read_bytes() == raw_before
        assert not [p for p in data.rglob("*.tmp")]
        stop.write_text("stop")
        assert process.wait(timeout=10) == 0
    finally:
        if process.poll() is None:
            process.kill()
        for server in (voice_server, status_server, request_server, result_server):
            server.close()


def test_a_secret_call_replays_from_its_start_once_its_key_is_found(tmp_path):
    """The bursts of a secret call are kept; nothing plays while the key is unknown; the secret service's result makes the whole call play from its
    start: the mix is the Python SecretReplayCall's decode, interpolation and mix of the same bursts, sample for sample."""
    import functools
    import numpy as np
    from core.audio.live_mixer import mix_chunks
    from core.audio.native_playback import LivePlayback
    from core.audio.recordings import AudioSettings
    from core.audio.secret_replay import SecretReplayCall
    from ipc.message_schema import SecretCrackRequestPacket, SecretCrackResultPacket
    payloads = plain_voice_payloads(40)
    quality = {"crc_ok": True, "parity_ok": True, "mode": 3, "missed": 0, "csm": "200100002", "sacch": {"MsgType": 0, "CallStat": 1, "UserCode": 5}}
    packets = [VoiceBurstPacket(i, 6, 1, 0, i, VOICE_FORMAT_RAW_3600, payload, quality) for i, payload in enumerate(payloads)]
    options = AudioSettings(str(tmp_path / "none.json"), None).values
    call = SecretReplayCall(6, 1, decoder_factory=functools.partial(LivePlayback, agc_gain=3.2))
    call.secret = True
    call.set_key(12345)
    for packet in packets:
        call.append(packet, options)
    want = b""
    while call.ready:
        want += mix_chunks([call.render(call.pop())], (1.0 if options.get("speaker_agc", True) else 4.0) * options.get("volume", 1.0))
    call.close()
    assert any(want), "the reference is silent"

    voice_server, voice_port = listener()
    status_server, status_port = listener()
    request_server, request_port = listener()
    result_server, result_port = listener()
    stop, dump = tmp_path / "stop", tmp_path / "mix.pcm"
    environment = dict(os.environ, STD_T98_AUDIO_PCM_DUMP=str(dump), STD_T98_MULTI_VOICE_SOCKET=f"127.0.0.1:{voice_port}",
                       STD_T98_MULTI_SECRET_RESULT_SOCKET=f"127.0.0.1:{result_port}", STD_T98_MULTI_SECRET_REQUEST_SOCKET=f"127.0.0.1:{request_port}")
    process = subprocess.Popen([str(EXE), "--headless", "--app-root", str(APP), "--audio-settings", str(tmp_path / "none.json"), "--record-dir", str(tmp_path / "data"),
                                "--status-socket", f"127.0.0.1:{status_port}", "--stop-file", str(stop)], env=environment)
    try:
        voice, _ = voice_server.accept()
        result, _ = result_server.accept()
        request, _ = request_server.accept()
        status, _ = status_server.accept()
        for packet in packets:
            voice.sendall(framed(packet.encode()))
            time.sleep(0.03)
        requests = [SecretCrackRequestPacket.decode(m) for m in read_messages(request, 0.5)]
        assert requests
        time.sleep(1.0)
        assert not dump.exists() or dump.stat().st_size == 0, "nothing may play before the key is known"
        result.sendall(framed(SecretCrackResultPacket(1, 6, requests[0].session_id, 12345, 3).encode()))
        deadline = time.time() + 20
        while time.time() < deadline and (not dump.exists() or dump.stat().st_size < len(want)):
            time.sleep(0.2)
        events = [StatusPacket.decode(m).to_dict() for m in read_messages(status, 0.3)]
        stop.write_text("stop")
        assert process.wait(timeout=10) == 0
        got = dump.read_bytes()
        assert len(got) == len(want), (len(got), len(want))
        assert got == want
    finally:
        if process.poll() is None:
            process.kill()
        for server in (voice_server, status_server, request_server, result_server):
            server.close()


def test_the_ai_noise_suppression_changes_the_mix_and_adds_a_tail(tmp_path):
    """ai_denoise on: the model loads in the background, then the speaker mix goes through DeepFilterNet; when the speaker goes idle its delayed tail is played."""
    import random
    from core.audio import deepfilter
    from ipc.message_schema import VOICE_FORMAT_RAW_3600
    if not deepfilter.available():
        pytest.skip("DeepFilterNet is not available")
    rng = random.Random(7)
    quality = {"mode": 3, "crc_ok": True, "parity_ok": True, "missed": 0, "csm": "200100002"}
    packets = [VoiceBurstPacket(i, 2, 0, 0, i, VOICE_FORMAT_RAW_3600, bytes(rng.randrange(256) for _ in range(36)), quality) for i in range(120)]

    def run(ai):
        folder = tmp_path / ("ai" if ai else "plain")
        folder.mkdir()
        tap = folder / "tap.bin"
        with open(tap, "wb") as stream:
            for i, p in enumerate(packets):
                payload = p.encode()
                stream.write(struct.pack("<cdI", b"V", 1000.0 + i * 0.08, len(payload)) + payload)
        (folder / "settings.json").write_text(json.dumps({"ai_denoise": ai}))
        voice_port = free_port()
        stop, dump = folder / "stop", folder / "mix.pcm"
        environment = dict(os.environ, STD_T98_AUDIO_PCM_DUMP=str(dump), STD_T98_MULTI_VOICE_SOCKET=f"127.0.0.1:{voice_port}")
        replay = subprocess.Popen([sys.executable, str(APP / "tools" / "replay_voice_tap.py"), str(tap), "--voice", f"127.0.0.1:{voice_port}", "--hold", "6"])
        time.sleep(0.5)
        service = subprocess.Popen([str(EXE), "--headless", "--audio-settings", str(folder / "settings.json"), "--record-dir", str(folder / "rec"), "--stop-file", str(stop)], env=environment)
        try:
            time.sleep(14.0)
            stop.write_text("stop")
            service.wait(timeout=10)
        finally:
            for process in (service, replay):
                if process.poll() is None:
                    process.kill()
        return dump.read_bytes()

    plain, denoised = run(False), run(True)
    assert any(plain)
    assert denoised != plain and any(denoised)
    assert len(denoised) > len(plain), "the delayed tail is played when the speaker goes idle"
