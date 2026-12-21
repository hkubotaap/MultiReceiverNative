# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's audio_settings_tool.exe (audio/service_settings.cpp) against core.audio.recordings.AudioSettings: the 0.5 s settings poll and manual_keys.csv."""
import json
from pathlib import Path
import random
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "audio_settings_tool.exe", NATIVE / "build" / "audio_settings_tool.exe",
                        NATIVE / "build" / "Release" / "audio_settings_tool.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="audio_settings_tool.exe is not built")
sys.path.insert(0, str(APP))

ODD = [None, True, False, 0, 1, 5, -3, 7.5, 150, 1e9, "7", " 12 ", "x", "", [], {}, [1, 2], 2.5]
VALID = {"playback_mode": ["simultaneous", "sequential", "x"], "playback_engine": ["auto", "mbelib", "neural-gpu", "zzz"], "ralcwi_playback_engine": ["auto", "neural_v6", "zzz"],
         "agc_speed": ["slow", "normal", "fast", "x"], "radio_input_channel": ["raw", "processed", "x"], "speaker_device": ["", "Speakers", "x"], "radio_input_device": ["respeaker", "default", "A|B"],
         "ralcwi_model_path": ["", "m.npz"], "radio_input_frequency": [0, 351200000, -1, 5.5], "volume": [0, 1, 1.5, 2, 3, -1, 0.25], "crc_min_percent": [0, 50, 85, 101, -5, 33.5],
         "playback_quality_min_percent": [0, 50, 85.5, 101, -5], "min_recording_seconds": [0, 1, 2.5, 5000, -3, "x"], "record_crc_min_percent": [0, 50, 101, "7", True],
         "max_recordings": [0, 4, 97, 98, "5", True], "priority_duck_percent": [0, 25, 100, 200], "max_playback_channels": [0, 2, 97, 120], "playback_buffer_frames": [1, 4, 16, 20, 0, True]}
BOOLEANS = ["speaker_agc", "noise_suppression", "crc_concealment", "fill_lost_frames", "voice_output", "recording", "record_frame_bits", "hq_resampler", "soft_voice_fec", "pitch_plc",
            "flywheel_recovery", "secret_live_buffer", "rich_undefined_as_voice", "ambe_high_band_shelf", "ai_denoise", "ralcwi_pitch_preview", "ralcwi_synth", "ralcwi_decode", "ralcwi_fec",
            "ralcwi_soft_fec", "ralcwi_short_conceal", "radio_input"]
LISTEN = ["agc_target_db", "agc_max_boost_db", "agc_floor_db", "listen_gain_db", "listen_noise_percent", "listen_low_cut_hz", "listen_high_cut_hz", "listen_clarity_db", "listen_compression"]
SETS = ["excluded_frequencies", "solo_frequencies", "priority_frequencies", "mute_frequencies"]


def random_file(rng, tmp):
    data = {}
    for name in BOOLEANS:
        if rng.random() < .3:
            data[name] = rng.choice([True, False, 1, None, "true"])
    for name in LISTEN:
        if rng.random() < .4:
            data[name] = rng.choice(ODD + [-40, -18, 30, 4000, 1500, 99.6])
    for name, choices in VALID.items():
        if rng.random() < .5:
            data[name] = rng.choice(choices + ODD[:6])
    for name in SETS:
        if rng.random() < .4:
            data[name] = rng.choice([[351200000, 351206250], [5, "351200000", 351200000.4, None, True, -4], [], "x", {"a": 1}, [351e6]])
    if rng.random() < .3:
        data["data_dir"] = rng.choice(["@TMP@/other", "", 5, "@TMP@/data", "@TMP@/a/.."])
        data["data_dir_mode"] = rng.choice(["relative", "absolute", None, 3])
    if rng.random() < .4:
        data["frequencies"] = rng.choice([{"1": 351200000, "2": 351206250, "3": "x"}, {}, [1], {"5": 467000000}])
    if rng.random() < .3:
        data["channel_codecs"] = rng.choice([{"1": "ralcwi"}, {}, "x"])
    text = json.dumps(data)
    return rng.choice([text, text, text, "{ broken", "[1, 2]", "null", ""]) if rng.random() < .15 else text


def random_csv(rng):
    rows = []
    for _ in range(rng.randrange(0, 8)):
        rows.append(rng.choice([
            f"{rng.choice(['200100002', '200512345', ''])},{rng.choice(['351200000', '', ' 351206250 '])},{rng.choice(['7', '10-12345', '0', 'x', '32768', '15-32767', ' 9 '])},{rng.choice(['', '12', '34'])}",
            '"200100002","351200000",5', "a,b", "", '"q,uoted",351200000,"6"', "200100002,,8,77"]))
    text = "\n".join(rows) + rng.choice(["", "\n", "\r\n"])
    return ("﻿" if rng.random() < .3 else "") + text


def queries(rng):
    out = []
    for _ in range(4):
        quality = {}
        if rng.random() < .7:
            quality["csm"] = rng.choice(["200100002", "200512345", "", 5])
        if rng.random() < .4:
            quality["crc_ok"] = rng.choice([True, False])
        if rng.random() < .3:
            quality["parity_ok"] = rng.choice([True, False])
        if rng.random() < .6:
            quality["sacch"] = rng.choice([{"UserCode": rng.choice([12, 34, "12", None])}, {}, {"UserCode": 77}])
        out.append(dict(quality=quality, channel_id=rng.choice([1, 2, 3, 5, 9])))
    return out


def python_values(values):
    return json.loads(json.dumps({k: (sorted(v) if isinstance(v, frozenset) else v) for k, v in values.items()}, default=list))


@pytest.mark.parametrize("seed", range(60))
def test_the_native_settings_follow_the_python(tmp_path, seed):
    from core.audio.recordings import AudioSettings
    rng = random.Random(seed)
    root_python, root_native = tmp_path / "py", tmp_path / "cpp"
    root_python.mkdir()
    root_native.mkdir()
    path_python, path_native = root_python / "settings.json", root_native / "settings.json"
    record_python, record_native = root_python / "rec", root_native / "rec"
    steps = []
    now = 0.0
    for _ in range(rng.randrange(2, 7)):
        now += rng.choice([0.0, 0.1, 0.4, 0.5, 0.6, 2.0])
        steps.append(dict(now=now, file=random_file(rng, tmp_path) if rng.random() < .9 else None, csv=random_csv(rng) if rng.random() < .7 else None, queries=queries(rng)))
    place = lambda text, root: text.replace("@TMP@", root.as_posix()) if isinstance(text, str) else text
    native_steps = [dict(step, file=place(step["file"], root_native)) for step in steps]
    reply = subprocess.run([str(EXE)], input=json.dumps(dict(path=str(path_native), record_dir=str(record_native), repo_root=str(APP), steps=native_steps)).encode("utf-8"), capture_output=True, timeout=60)
    reply = json.loads(reply.stdout.decode("utf-8"))
    assert reply["ok"], reply
    settings = AudioSettings(path_python, str(record_python), APP)
    for step, got in zip(steps, reply["steps"]):
        if step["file"] is None:
            path_python.unlink(missing_ok=True)
        else:
            path_python.write_text(place(step["file"], root_python), encoding="utf-8")
        csv_path = Path(settings.values["data_dir"]) / "manual_keys.csv"
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        if step["csv"] is None:
            csv_path.unlink(missing_ok=True)
        else:
            csv_path.write_bytes(step["csv"].encode("utf-8"))
        try:
            values = python_values(settings.poll(step["now"]))
        except AttributeError:
            return   # a settings file that is not an object stops the Python service (the C++ one keeps what it has)
        normal = lambda value, root: json.loads(json.dumps(value).replace(str(root).replace("\\", "\\\\"), "@"))
        assert normal(got["values"], root_native) == normal(values, root_python), (seed, step["file"])
        by_csm, by_freq, by_user = settings.keys
        assert got["keys"] == dict(csm=by_csm, frequency=by_freq, user=by_user), (seed, repr(step["csv"]), repr(step["file"])[:200])
        from types import SimpleNamespace
        assert got["key_for"] == [settings.key_for(SimpleNamespace(quality=q["quality"], channel_id=q["channel_id"])) for q in step["queries"]]


def test_the_engine_id_table_is_current():
    """audio/engine_ids.inc is generated by tools/export_engine_ids.py."""
    from tools import export_engine_ids
    assert export_engine_ids.OUTPUT.read_text(encoding="utf-8") == export_engine_ids.render(), "run app/tools/export_engine_ids.py"
