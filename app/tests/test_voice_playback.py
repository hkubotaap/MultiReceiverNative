# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import json
from dataclasses import replace
import time
import wave

import numpy as np
import pytest

from core.audio.ambe_adapter import FecResult, fec_demod_with_errors, fec_demod_to_2450_payload
from core.audio.recordings import (DEFAULT_MIN_RECORDING_SECONDS, DEFAULT_RECORD_CRC_MIN_PERCENT, AudioSettings,
                                   CallRecording, RecordingWorker)
from core.audio.voice_playback import SpeechAgc, VoicePlayback
from ipc.message_schema import VoiceBurstPacket, VOICE_FORMAT_RAW_3600


def packet(**quality):
    return VoiceBurstPacket(1, 2, 0, 0, 1, VOICE_FORMAT_RAW_3600, bytes(range(9))*4,
                            {"crc_ok":True,"parity_ok":True,"mode":3, **quality})


class FakeEngine:
    """Stand-in for independent_ambe.IndependentAmbe. Plaintext blocks go to
    decode_raw (PCM 1000), secret blocks to decode_info (PCM 2000); `action` sets
    what the codec reports (VOICE/REPEAT/MUTED) so concealment logic can be tested."""
    def __init__(self):
        self.raw_calls = []     # plaintext 72-bit blocks (and their soft codeword)
        self.secret_calls = []  # (descrambled 2450 payload, raw block)
        self.clean_calls = []
        self.soft = []
        self.missing_calls = []
        self.action = "VOICE"
        self.last_meta = {"quality": "HARD_REPORT"}
        self.soft_rejects = 0
        self.input_errors = 0
    def decode_raw(self, block, soft_block=None):
        self.raw_calls.append(block)
        self.soft.append(soft_block)
        self.last_meta = {"quality": "SOFT_REPORT" if soft_block else "HARD_REPORT"}
        return np.full(160, 1000, np.int16), self.action
    def decode_info(self, payload_t49, raw_block, soft_block=None):
        self.secret_calls.append(payload_t49)
        self.soft.append(soft_block)
        self.last_meta = {"quality": "SOFT_REPORT" if soft_block else "HARD_REPORT"}
        return np.full(160, 2000, np.int16), self.action
    def decode_clean(self, payload):
        self.clean_calls.append(payload)
        return np.full(160, 3000, np.int16), "VOICE"
    def missing(self, frames20):
        self.missing_calls.append(frames20)
        return np.zeros(frames20 * 160, np.int16)


def playback(engine=None, errors=0):
    return VoicePlayback(engine or FakeEngine(), lambda _:FecResult(b"\0"*7,0,errors))


def test_quality_packet_roundtrip_and_legacy_compatibility():
    p = packet(csm="123456789")
    assert VoiceBurstPacket.decode(p.encode()) == p
    old = replace(p, quality=None)
    assert VoiceBurstPacket.decode(old.encode()) == old
    with pytest.raises(ValueError):
        VoiceBurstPacket.decode(p.encode()[:-1])


def test_plaintext_uses_decode_raw_and_ignores_stale_key():
    fake = FakeEngine()
    pcm,_ = playback(fake).decode(packet(), key=123,options={"speaker_agc":False})
    assert len(fake.raw_calls) == 4
    assert fake.secret_calls == []
    assert np.all(pcm == 1000)


def test_bad_control_before_identification_does_not_play_encrypted_noise():
    fake = FakeEngine()
    engine = playback(fake)
    pcm,_ = engine.decode(packet(crc_ok=False), options={"speaker_agc":False})
    assert not np.any(pcm)
    assert not fake.raw_calls
    assert engine.last_reason == "Call state pending"
    pcm,_ = engine.decode(packet(), options={"speaker_agc":False})
    assert np.all(pcm == 1000)
    assert engine.last_reason == "Playing"


def test_corrupt_user_identity_cannot_choose_manual_key(tmp_path):
    (tmp_path/"manual_keys.csv").write_text(",351306250,2945,123\n,351306250,777,\n",encoding="utf-8")
    settings = AudioSettings(data_dir=tmp_path)
    settings.values["frequencies"] = {"2":351306250}
    settings.poll(0)
    p = packet(sacch={"UserCode":123}, crc_ok=False)
    assert settings.key_for(p) == 777
    assert settings.key_for(packet(sacch={"UserCode":123})) == 2945


def test_data_slots_are_silent_and_never_enter_decoder():
    fake = FakeEngine()
    engine = playback(fake)
    pcm,_ = engine.decode(packet(mode=1), options={"speaker_agc":False})
    assert len(fake.raw_calls) == 2
    assert np.all(pcm[:320] == 0)
    assert np.all(pcm[320:] == 1000)
    for _ in range(3):
        engine.decode(packet(mode=0))
    # Damaged RICH cannot release a confirmed data transmission.
    pcm,_ = engine.decode(packet(parity_ok=False))
    assert not np.any(pcm)
    assert np.any(engine.decode(packet(),options={"speaker_agc":False})[0])


def test_unknown_secret_key_muted_and_valid_key_uses_decode_info():
    engine = playback()
    secret = replace(packet(),call_stat=1)
    pcm,_ = engine.decode(secret,options={"speaker_agc":False})
    assert not np.any(pcm)
    engine.engine = FakeEngine()
    pcm,_ = engine.decode(secret,key=2945,options={"speaker_agc":False})
    assert np.all(pcm == 2000)
    assert len(engine.engine.secret_calls) == 4
    # CRC failure cannot flip an ongoing secret call back to plaintext.
    engine.decode(packet(crc_ok=False),key=2945)
    assert engine.secret is True


def test_key_wait_is_mandatory_with_noise_suppression_disabled():
    fake = FakeEngine()
    engine = playback(fake)
    secret = replace(packet(), call_stat=1)
    pcm,_ = engine.decode(secret, options={"noise_suppression":False})
    assert not np.any(pcm)
    assert engine.last_reason == "Key required"
    assert not fake.raw_calls and not fake.secret_calls
    pcm,_ = engine.decode(secret, key=123, options={"noise_suppression":False, "speaker_agc":False})
    assert np.all(pcm == 2000)


def test_concealment_decays_and_stops_after_six_bad_blocks():
    fake = FakeEngine()
    engine = playback(fake)
    engine.decode(packet(),options={"speaker_agc":False})
    fake.action = "REPEAT"   # the codec reports it concealed these frames
    first,_ = engine.decode(packet(crc_ok=False),options={"speaker_agc":False, "pitch_plc":False})
    second,_ = engine.decode(packet(crc_ok=False),options={"speaker_agc":False, "pitch_plc":False})
    # First 3 bad blocks keep the codec's repeat waveform (pushed through the PLC);
    # beyond conceal_run 3 the last-good waveform fades and then silences.
    engine.decode(packet(crc_ok=False),options={"speaker_agc":False, "pitch_plc":False})
    fourth,_ = engine.decode(packet(crc_ok=False),options={"speaker_agc":False, "pitch_plc":False})
    assert fourth[0] == fourth[159] == 0
    for _ in range(3):
        last,_ = engine.decode(packet(crc_ok=False),options={"speaker_agc":False, "pitch_plc":False})
    assert not np.any(last)   # stops after six concealed blocks


def test_unidentified_call_remains_muted_with_noise_suppression_disabled():
    engine = playback()
    for _ in range(5):
        pcm,_ = engine.decode(packet(crc_ok=False),options={"noise_suppression":False})
    assert not np.any(pcm)
    assert engine.last_reason == "Call state pending"


def test_linear_upsampling_preserves_length_and_continuity():
    engine = playback()
    first = np.frombuffer(engine.upsample(np.array([600,1200],np.int16)),"<i2")
    second = np.frombuffer(engine.upsample(np.array([1800],np.int16)),"<i2")
    assert np.array_equal(first, np.arange(0,1200,100))
    assert np.array_equal(second,np.arange(1200,1800,100))


def test_speech_agc_silence_gate_and_limiter():
    agc = SpeechAgc()
    assert not np.any(agc.process(np.zeros(800,np.int16)))
    assert agc.gain == 1
    t = np.arange(8000)/8000
    quiet = (1200*np.sin(2*np.pi*300*t)).astype(np.int16)
    output = agc.process(quiet)
    assert np.sqrt(np.mean(output[-1000:].astype(float)**2)) > 2*np.sqrt(np.mean(quiet[-1000:].astype(float)**2))
    loud = agc.process(np.full(160,32767,np.int16))
    assert np.all(loud >= 0) and loud.max() <= 32767


def test_fec_helpers_agree_on_the_2450_payload():
    rng = np.random.default_rng(41)
    for _ in range(40):
        raw = rng.integers(0,256,9,dtype=np.uint8).tobytes()
        result = fec_demod_with_errors(raw)
        assert result.payload == fec_demod_to_2450_payload(raw)
        assert 0 <= result.c0_errors <= result.total_errors


def test_recording_is_readable_by_plugin_tool_and_wav_header_is_live(tmp_path):
    from post_decode import read_raw
    p = replace(packet(csm="123456789"),call_stat=1)
    session = CallRecording(tmp_path,p,351200000,time.time())
    pcm = np.arange(640,dtype=np.int16)
    session.write(p,pcm,time.time())
    frequency,frames,csm,secret = read_raw(session.path)
    assert frequency == 351200000 and csm == "123456789" and secret is True
    assert b"".join(frames[0]) == p.payload
    wav_path = next(tmp_path.rglob("*.wav"))
    with wave.open(str(wav_path),"rb") as stream:
        assert stream.getframerate() == 8000
        assert stream.getnframes() == 640
        assert stream.readframes(640) == pcm.astype("<i2").tobytes()
    session.close()


def test_recorder_finishes_queue_and_separates_channels(tmp_path):
    worker = RecordingWorker()
    options = {"recording":True,"data_dir":str(tmp_path),"frequencies":{"2":351200000}}
    now = time.time()
    for channel in (2,3,2):
        worker.submit(replace(packet(),channel_id=channel),np.zeros(640,np.int16),options,now)
    worker.close()
    assert worker.error is None
    raws = list(tmp_path.rglob("*.t98raw"))
    assert len(raws) == 2
    assert sorted((p.stat().st_size-52)//36 for p in raws) == [1,2]


def test_manual_keys_priority_and_live_reload(tmp_path):
    keys = tmp_path/"manual_keys.csv"
    keys.write_text("csm,freq_hz,key,user\n123456789,,2945\n,351200000,4321\n,,1234,7\n",encoding="utf-8")
    settings = AudioSettings(data_dir=tmp_path)
    settings.values["frequencies"] = {"2":351200000}
    settings.poll(time.time())
    assert settings.key_for(packet(csm="123456789")) == 2945
    assert settings.key_for(packet(sacch={"UserCode":7})) == 1234
    assert settings.key_for(packet()) == 4321


def test_station_and_encryption_changes_split_same_timestamp_recordings(tmp_path):
    worker = RecordingWorker()
    options = {"recording":True,"data_dir":str(tmp_path)}
    now = time.time()
    # A station change splits at once; a change of encryption once it repeats (core/audio/call_boundary.py).
    secret = replace(packet(csm="222222222"),call_stat=1)
    for p in (packet(csm="111111111"), packet(csm="222222222"), secret, secret):
        worker.submit(p,np.zeros(640,np.int16),options,now)
    worker.close()
    assert worker.error is None
    assert len(list(tmp_path.rglob("*.t98raw"))) == 3


def test_disk_error_is_reported_without_raising_in_audio_producer(tmp_path):
    destination = tmp_path/"file"
    destination.write_text("not a folder")
    errors = []
    worker = RecordingWorker(errors.append)
    worker.submit(packet(),np.zeros(640,np.int16),{"data_dir":str(destination)},time.time())
    worker.close()
    assert errors and worker.error


@pytest.mark.parametrize("bursts, minimum, saved", [(4, .4, False), (5, .4, True), (6, .4, True), (7, .56, True)])
def test_minimum_duration_discards_short_calls_and_keeps_equal_or_longer(tmp_path, bursts, minimum, saved):
    p = packet()
    now = time.time()
    session = CallRecording(tmp_path, p, 351200000, now, min_duration_seconds=minimum)
    for i in range(bursts):
        session.write(p, np.zeros(640, np.int16), now+i*.08)
    # Calls with a duration filter are not published before finalization.
    assert not list((tmp_path/"raw").rglob("*.t98raw"))
    assert not list((tmp_path/"rec").rglob("*.wav"))
    assert not list((tmp_path/"edu").rglob("*.jsonl"))
    session.close()
    session.close()  # finalizing twice must never remove a kept recording
    assert len(list((tmp_path/"raw").rglob("*.t98raw"))) == int(saved)
    assert len(list((tmp_path/"rec").rglob("*.wav"))) == int(saved)
    assert len(list((tmp_path/"edu").rglob("*.jsonl"))) == int(saved)
    assert not list((tmp_path/".pending").iterdir())
    if saved:
        with wave.open(str(session.wav_path), "rb") as stream:
            assert stream.getnframes() == bursts*640


def test_minimum_duration_uses_pcm_length_instead_of_elapsed_clock_time(tmp_path):
    now = time.time()
    session = CallRecording(tmp_path, packet(), 351200000, now, min_duration_seconds=1)
    session.write(packet(), np.zeros(640, np.int16), now+10)
    session.close()
    assert not any(path.is_file() for path in tmp_path.rglob("*"))


def test_worker_filters_channels_independently_at_shutdown(tmp_path):
    worker = RecordingWorker()
    options = {"recording":True,"data_dir":str(tmp_path),"min_recording_seconds":.4}
    now = time.time()
    for channel, bursts in ((2,4),(3,5)):
        for _ in range(bursts):
            worker.submit(replace(packet(), channel_id=channel), np.zeros(640,np.int16), options, now)
    worker.close()
    assert worker.error is None
    raws = list((tmp_path/"raw").rglob("*.t98raw"))
    assert len(raws) == 1 and "_ch03_" in raws[0].name
    assert len(list((tmp_path/"rec").rglob("*.wav"))) == 1
    assert len(list((tmp_path/"edu").rglob("*.jsonl"))) == 1
    assert not list((tmp_path/".pending").iterdir())


def test_recording_limit_skips_entire_busy_call_then_accepts_next_call(tmp_path):
    worker = RecordingWorker()
    options = {"recording":True,"data_dir":str(tmp_path),"max_recordings":1}
    now = time.time()
    pcm = np.zeros(640,np.int16)
    worker.submit(packet(csm="111"),pcm,options,now)
    worker.submit(replace(packet(csm="222"),channel_id=3),pcm,options,now)
    worker.submit(replace(packet(csm="222"),channel_id=3),pcm,options,now+1.8)
    # Slot is free; the already rejected call must still not start midway.
    worker.submit(replace(packet(csm="222"),channel_id=3),pcm,options,now+2.5)
    worker.submit(replace(packet(csm="333"),channel_id=3),pcm,options,now+3)
    worker.close()
    assert worker.error is None and worker.skipped_calls == 1
    raws = list((tmp_path/"raw").rglob("*.t98raw"))
    assert len(raws) == 2
    assert {p.read_bytes()[32:48].rstrip(b"\0") for p in raws} == {b"111",b"333"}


def test_station_boundary_finalizes_each_duration_separately(tmp_path):
    worker = RecordingWorker()
    options = {"recording":True,"data_dir":str(tmp_path),"min_recording_seconds":.4}
    now = time.time()
    for station, bursts in (("111111111",4),("222222222",5)):
        for _ in range(bursts):
            worker.submit(packet(csm=station), np.zeros(640,np.int16), options, now)
    worker.close()
    assert worker.error is None
    raws = list((tmp_path/"raw").rglob("*.t98raw"))
    assert len(raws) == 1
    assert raws[0].read_bytes()[32:48].rstrip(b"\0") == b"222222222"


def test_duration_change_applies_to_the_next_call(tmp_path):
    worker = RecordingWorker()
    options = {"recording":True,"data_dir":str(tmp_path),"min_recording_seconds":.4}
    now = time.time()
    worker.submit(packet(csm="111111111"), np.zeros(640,np.int16), options, now)
    options["min_recording_seconds"] = 0
    # A settings change does not change the rule for a call already in progress.
    worker.submit(packet(csm="111111111"), np.zeros(640,np.int16), options, now)
    worker.submit(packet(csm="222222222"), np.zeros(640,np.int16), options, now)
    worker.close()
    assert worker.error is None
    raws = list((tmp_path/"raw").rglob("*.t98raw"))
    assert len(raws) == 1
    assert raws[0].read_bytes()[32:48].rstrip(b"\0") == b"222222222"


def test_minimum_duration_setting_reload_and_validation(tmp_path):
    import json
    path = tmp_path/"settings.json"
    settings = AudioSettings(path, tmp_path)
    assert settings.values["min_recording_seconds"] == DEFAULT_MIN_RECORDING_SECONDS == 1.0   # MANUAL.md 17
    path.write_text(json.dumps({"min_recording_seconds":1.5}), encoding="utf-8")
    assert settings.poll(10)["min_recording_seconds"] == 1.5
    path.write_text(json.dumps({"min_recording_seconds":.5}), encoding="utf-8")
    assert settings.poll(10.1)["min_recording_seconds"] == 1.5
    assert settings.poll(10.6)["min_recording_seconds"] == .5
    path.write_text(json.dumps({"min_recording_seconds":float("nan")}), encoding="utf-8")
    assert settings.poll(11.2)["min_recording_seconds"] == .5


@pytest.mark.parametrize("ok_frames,saved", ((7, False), (8, True), (10, True)))
def test_crc_threshold_discards_low_quality_calls(tmp_path, ok_frames, saved):
    now = time.time()
    session = CallRecording(tmp_path, packet(), 351200000, now, min_crc_percent=80)
    for i in range(10):
        session.write(packet(crc_ok=i < ok_frames), np.zeros(640, np.int16), now+i*.08)
    # Calls are held in .pending until the CRC rate of the whole call is known.
    assert not list((tmp_path/"rec").rglob("*.wav"))
    session.close()
    for kind, pattern in (("raw","*.t98raw"),("rec","*.wav"),("edu","*.jsonl")):
        assert len(list((tmp_path/kind).rglob(pattern))) == int(saved)
    assert not list((tmp_path/".pending").iterdir())


def test_worker_applies_crc_threshold_per_channel(tmp_path):
    worker = RecordingWorker()
    options = {"recording":True,"data_dir":str(tmp_path),"record_crc_min_percent":50}
    now = time.time()
    for i in range(4):
        worker.submit(replace(packet(crc_ok=False), channel_id=2), np.zeros(640,np.int16), options, now)
        worker.submit(replace(packet(crc_ok=i > 0), channel_id=3), np.zeros(640,np.int16), options, now)
    worker.close()
    raws = list((tmp_path/"raw").rglob("*.t98raw"))
    assert len(raws) == 1 and "_ch03_" in raws[0].name


def test_crc_threshold_setting_reload_and_validation(tmp_path):
    import json
    path = tmp_path/"settings.json"
    settings = AudioSettings(path, tmp_path)
    assert settings.values["record_crc_min_percent"] == DEFAULT_RECORD_CRC_MIN_PERCENT == 50  # MANUAL.md 17
    for t, (value, expected) in enumerate(((60, 60), (150, 100), (-5, 0), ("x", 0), (True, 0))):
        path.write_text(json.dumps({"record_crc_min_percent":value}), encoding="utf-8")
        assert settings.poll(10 + t)["record_crc_min_percent"] == expected


def test_recording_keeps_the_per_channel_lost_frame_count(tmp_path):
    import json
    session = CallRecording(tmp_path, packet(missed=2), 351275000, time.time())
    session.write(packet(missed=0), np.zeros(640, np.int16), time.time())
    session.write(packet(missed=2), np.zeros(640, np.int16), time.time())
    session.close()
    lines = [json.loads(l) for l in next((tmp_path/"edu").rglob("*.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert [line["missed"] for line in lines] == [0, 2]


def test_hq_upsampling_is_chunk_independent_and_rejects_images():
    tone = (8000*np.sin(2*np.pi*3000*np.arange(4000)/8000)).astype(np.int16)
    whole = np.frombuffer(playback().upsample(tone, 6, hq=True), "<i2")
    engine = playback()
    parts = np.concatenate([np.frombuffer(engine.upsample(tone[i:i+160], 6, hq=True), "<i2")
                            for i in range(0, len(tone), 160)])
    assert len(whole) == 6*len(tone) and np.array_equal(whole, parts)
    y = whole[4800:].astype(float)*np.hanning(len(whole)-4800)
    spectrum = np.abs(np.fft.rfft(y))
    freqs = np.fft.rfftfreq(len(y), 1/48000)
    signal = spectrum[np.argmin(abs(freqs-3000))]
    image = spectrum[np.argmin(abs(freqs-5000))]
    assert 20*np.log10(image/signal) < -60


def test_soft_voice_fec_passes_soft_codewords_to_the_codec():
    soft_blocks = bytes(range(100, 136))
    fake = FakeEngine()
    engine = VoicePlayback(fake, lambda b: FecResult(b[:7], 0, 0))
    p = packet(soft_fec={"blocks": soft_blocks.hex(), "errors": [[0, 1], [0, 0], [1, 2], [5, 9]]})
    pcm, _ = engine.decode(p, options={"speaker_agc": False, "soft_voice_fec": True})
    # Each plaintext block is decoded with its soft-decision codeword.
    assert fake.raw_calls == [bytes(range(9))] * 4
    assert fake.soft == [soft_blocks[i:i+9] for i in range(0, 36, 9)]
    assert np.all(pcm == 1000)
    # Off, or a malformed field: no soft codeword is passed.
    for options, quality in (({"soft_voice_fec": False}, p.quality),
                             ({"soft_voice_fec": True}, {**p.quality, "soft_fec": {"blocks": "zz"}})):
        fake = FakeEngine()
        VoicePlayback(fake, lambda b: FecResult(b[:7], 0, 0)).decode(
            replace(p, quality={**quality, "crc_ok": True}), options={"speaker_agc": False, **options})
        assert fake.soft == [None] * 4


def test_conceal_missing_delegates_to_the_codec():
    # Lost bursts are concealed by the codec itself (REPEAT then comfort noise),
    # fed as missing frames; conceal_missing returns that output and keeps the timing.
    class Tone(FakeEngine):
        def missing(self, frames20):
            self.missing_calls.append(frames20)
            t = np.arange(frames20 * 160)
            return (6000 * np.sin(2 * np.pi * t / 80)).astype(np.int16)
    engine = VoicePlayback(Tone(), lambda _: FecResult(b"\0"*7, 0, 0))
    options = {"speaker_agc": False}
    for _ in range(3):
        engine.decode(packet(), options=options)
    fill = engine.conceal_missing(1, options).astype(float)
    assert len(fill) == 640                       # one 80 ms burst = 4 x 20 ms frames
    assert engine.engine.missing_calls[-1] == 4
    peaks = [np.abs(fill[i:i+40]).max() for i in range(0, 640, 40)]
    assert min(peaks) > 0.9 * max(peaks)          # the codec's held waveform, no block dips


def test_recording_keeps_soft_fec_and_recovered_for_the_listening_tool(tmp_path):
    soft = {"blocks": "00"*36, "errors": [[0, 0]]*4}
    worker = RecordingWorker()
    worker.submit(packet(soft_fec=soft, recovered=True), np.zeros(640, np.int16), {"data_dir": str(tmp_path)}, 1.0)
    worker.submit(packet(), np.zeros(640, np.int16), {"data_dir": str(tmp_path)}, 1.1)
    worker.close()
    rows = [json.loads(line) for path in tmp_path.rglob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines()]
    frames = [row for row in rows if row.get("type") == "frame"]
    assert frames[0]["soft_fec"] == soft and frames[0]["recovered"] is True
    assert "soft_fec" not in frames[1] and "recovered" not in frames[1]


def test_undefined_rich_mode_is_voice_only_with_the_option():
    """M is 3 bits but only 0-3 exist: M=5 is RICH bit errors that passed parity."""
    off = FakeEngine()
    pcm, _ = playback(off).decode(packet(mode=5), options={"speaker_agc": False})
    assert off.raw_calls == [] and not np.any(pcm)          # unchanged: muted as data
    on = FakeEngine()
    decoder = playback(on)
    pcm, _ = decoder.decode(packet(mode=5), options={"speaker_agc": False, "rich_undefined_as_voice": True})
    assert len(on.raw_calls) == 4 and np.all(pcm == 1000)
    assert decoder.last_reason != "Data"
    data = FakeEngine()
    pcm, _ = playback(data).decode(packet(mode=0), options={"speaker_agc": False, "rich_undefined_as_voice": True})
    assert data.raw_calls == [] and not np.any(pcm)         # a real data frame stays silent
