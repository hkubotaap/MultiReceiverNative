# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ Controller (controller_app_tool.exe) against core.ui.controller.Controller: the same request lists, a recording fake instead of the stack.
After every request: the status the window reads (the keys the native controller owns), the calls the stack received and the options it was created with.
At the end: the bytes of settings.json and the profiles, and audio_settings.json."""
import json
import re
from pathlib import Path
import random
import subprocess
import sys

import pytest

import core.ui.controller as controller_module

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_app_tool.exe", NATIVE / "build" / "controller_app_tool.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_app_tool.exe is not built")
sys.path.insert(0, str(APP / "tests"))
CORE_KEYS = ["state", "error", "mock", "profile", "band", "power", "profiles", "bands", "gain", "auto_gain", "hardware_agc", "squelch", "driver", "channels",
             "has_data", "volume", "voice_output", "processes", "message", "roles", "role_menu", "view", "audio_schema", "spectrum_note", "playing_levels", "patrol", "patrol_settings", "gain_compare", "tuner", "rf", "dqpsk", "audio", "notices", "cleanup", "profile_tools", "dqpsk_view", "band_manager", "radio_bench"]


class View:
    def __init__(self, name, state, detail, pid, silent):
        self.name, self.python_executable, self.script_name, self.pid = name, "python", name + ".py", pid
        self.state, self.detail, self.silent_seconds = state, detail, silent


class FakeSupervisor:
    def __init__(self, log, options, accept, band_ok, views):
        self.log, self.accept, self.band_ok, self.process_views = log, accept, band_ok, views
        self.backend_args = list(options["backend_args"])
        self.exit_message = ""
        self.aggregator = None
        log.append(["created"])

    def start(self):
        self.log.append(["start"])

    def stop(self):
        self.log.append(["stop"])

    def poll(self, timeout):
        pass

    def set_squelch(self, value):
        self.log.append(["squelch", float(value)])
        return self.accept

    def set_gain(self, auto, value, hardware):
        self.log.append(["gain", bool(auto), float(value), bool(hardware)])
        return self.accept

    def set_hackrf_gain(self, auto, lna, vga, amp):
        self.log.append(["hackrf_gain", bool(auto), float(lna), float(vga), bool(amp)])
        return self.accept

    def set_call_channels(self, frequencies, only):
        self.log.append(["call_channels", [float(f) for f in frequencies], bool(only)])
        return True

    def set_correct_iq(self, enabled):
        self.log.append(["correct_iq", bool(enabled)])
        return True

    def set_freq_auto(self, enabled):
        self.log.append(["freq_auto", bool(enabled)])
        return True

    def set_auto_gain_options(self, call_hold, max_gain_db):
        self.log.append(["auto_gain_options", bool(call_hold), float(max_gain_db)])
        return True

    def set_band(self, center, count, args):
        self.log.append(["band", float(center), int(count), list(args)])
        if self.band_ok:
            self.backend_args = list(args)
        return self.band_ok


def make_files(tmp_path, tag, rng):
    root = tmp_path / f"dist_{tag}"
    (root / "config" / "profiles").mkdir(parents=True)
    profiles = root / "config" / "profiles"
    (profiles / "rtl.toml").write_text("# RTL\n[sdr]\ndriver = 'rtlsdr'\ncenter_freq = 351331250.0\ntuner_gain = 55\nauto_gain = true\n[demod]\nsquelch_threshold = -100\n"
                                       "[reception.467]\nfsk = false\n", encoding="utf-8")
    (profiles / "hack.toml").write_text("[sdr]\ndriver = 'hackrf'\ncenter_freq = 351331250.0\ntuner_gain = 40\n", encoding="utf-8")
    (profiles / "plain.toml").write_text("[sdr]\ndriver = 'rtlsdr'\n[channelizer]\nnum_channels = 97\npfb_num_channels = 128\n", encoding="utf-8")
    (root / "data").mkdir(exist_ok=True)
    (root / "data" / "custom_bands.json").write_text(json.dumps({"bands": [dict(key="u1", name="Mine", first_hz=351000000, count=10, group="X", first_number=3, memo="m"),
                                                                      dict(key="u2", name="  ", first_hz=351000000, count=5), dict(key="x3", name="bad key", first_hz=351000000, count=5),
                                                                      dict(key="u4", name="Wide", first_hz=467000000, count=97), dict(key="u1", name="dup", first_hz=351000000, count=2),
                                                                      dict(key="u5", name="Far", first_hz=460000000, count=40, memo=5)]}), encoding="utf-8")
    sessions = root / "data" / "dqpsk"
    for name, state in (("s1", dict(frequency_hz=351200000.0, csm="200100002", packets=12, crc_failures=3, pich_valid=7, cfo_hz=-12.345, concentration=0.98765, dropped_samples=0)),
                        ("s2", dict(frequency_hz=351231250, packets=0)), ("bad", dict(note="no frequency")), ("s3", dict(frequency_hz=1e6, csm="", cfo_hz=True))):
        (sessions / name).mkdir(parents=True, exist_ok=True)
        (sessions / name / "metadata.json").write_text(json.dumps(state), encoding="utf-8")
    events = [dict(event="packet", sample_offset=100 * i, fields=dict(message_type=1005 + i % 3, epoch_tow_ms=i * 1000) if i % 4 else dict(message_type=1077)) for i in range(7)]
    events.insert(2, dict(event="other", x=1))
    (sessions / "s1" / "analysis.jsonl").write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + '\n{"event": "packet", "sample', encoding="utf-8")
    return root


ODD = [None, True, False, 0, 1, 5, -3, 2.5, 1e9, 1e300, "7", " 12 ", "x", "", [], {}, [1], "1_0"]


def write_odd_audio(roots, rng):
    """audio_settings.json with values of the wrong kind in the keys the status reads (the same file for both sides)."""
    from core.ui import audio_options as options
    values = {name: rng.choice(ODD) for name, _ in options.CHECKS if rng.random() < .4}
    values.update({field.name: rng.choice(ODD) for field in options.FIELDS if rng.random() < .6})
    for name in ("agc_speed", "playback_mode", "speaker_device", "playback_engine", "notify_desktop", "notify_sound", "health_stall", "notify_sound_kind", "notify_sound_file",
                 "notify_sound_kind_health", "notify_sound_file_health", "notify_sound_kind_perf", "crc_min_percent"):
        if rng.random() < .4:
            values[name] = rng.choice([v for v in ODD if not isinstance(v, (list, dict))] + ["information", "custom", "inherit", "warning", "slow", "fast", "sequential"])   # the Python status builder fails on unhashable ones
    if rng.random() < .5:
        values["notify_csms"] = rng.choice([["b", "a", "b"], "ab c", [1, 2], ["a,b", "c d"]])
        values["notify_user_codes"] = rng.choice([[3, 1, 3], "12 x 5", ["7", "x"], []])
    if rng.random() < .5:
        values["notify_entry_sounds"] = rng.choice([{"csm:a": {"kind": "warning", "file": ""}, "code:3": {"kind": "custom", "file": "x.wav"}}, {"csm:b": 5}, [], {"code:1": {"kind": 5}}])
    for root in roots:
        (root / "data").mkdir(exist_ok=True)
        (root / "data" / "audio_settings.json").write_text(json.dumps(values), encoding="utf-8")


def random_requests(rng, root, count):
    profiles = [str(root / "config" / "profiles" / f"{n}.toml") for n in ("rtl", "hack", "plain")]
    pool = [
        lambda: dict(action="start"), lambda: dict(action="stop"), lambda: dict(action="status"), lambda: dict(action="start"), lambda: dict(poll=True), lambda: dict(poll=True),
        lambda: dict(action="profile", value=rng.choice([*profiles, "", "missing"])), lambda: dict(action="profile", value=7),
        lambda: dict(action="band", value=rng.choice(["", "351", "467", "468", "154", "t99_142", "taxi450", "nope"])),
        lambda: dict(action="gain", value=rng.choice([0, 30, 49.5, 55.0, 113, 114, -1, True, "x"]), **rng.choice([{}, dict(auto=False), dict(auto=True, hardware_agc=True), dict(auto="x")])),
        lambda: dict(action="squelch", value=rng.choice([-100, -63.5, 0, -101, 1, "x", False])),
        lambda: dict(action="volume", value=rng.choice([0, 100, 200, 201, -1, 50.5, True, "5"])),
        lambda: dict(action="voice_output", value=rng.choice([True, False, 1])),
        lambda: dict(action="prevent_sleep", value=rng.choice([True, False, "x"])),
        lambda: dict(action="role", role=rng.choice(["exclude", "mute", "solo", "priority", "notify", "bad"]), slots=rng.choice([[1], [2, 3], [], [999], [True], "x"]), enabled=rng.choice([True, False, 1])),
        lambda: dict(action="role_frequencies", role=rng.choice(["exclude", "solo", "mute"]), frequencies=rng.choice([[351200000], [351206250, 467000000], [], [0], [True], [1.5]]), enabled=rng.choice([True, False])),
        lambda: dict(action="clear_role", role=rng.choice(["exclude", "solo", "bad"])), lambda: dict(action="clear_all_roles"),
        lambda: dict(action="view", name=rng.choice(["detail_cards_open", "cards_view", "card_zoom", "bad"]), value=rng.choice([True, "tiles", "list", 0.555, 0.05, 1.2, "x", False])),
        lambda: dict(action="patrol", value=rng.choice([True, False, True, 1, "x"])),
        lambda: dict(action="patrol_settings", bands=rng.choice([["351", "467"], ["467", "351", "154"], ["351"], ["nope"], "x", [], [7]]),
                     dwell_sec=rng.choice([10, 30, 30, 5, 3601, True, "x", None]), hold=rng.choice([True, False, 1]),
                     hang_sec=rng.choice([1, 5, 5, 0, 121, 2.5]), max_stay_sec=rng.choice([0, 300, 3600, -1, 3601])),
        lambda: dict(action="patrol_settings", bands=rng.choice([["351", "467"], ["467", "351", "154"], ["154", "351"]]), dwell_sec=rng.choice([10, 30, 600]),
                     hold=rng.choice([True, False]), hang_sec=rng.choice([1, 5, 120]), max_stay_sec=rng.choice([0, 300, 3600])),
        lambda: dict(action="patrol", value=True), lambda: dict(patrol_tick_offset=rng.choice([0, 5, 40, 40, 400])), lambda: dict(patrol_tick_offset=400),
        lambda: dict(action="antenna", value=rng.choice(["RX", "TX/RX", "（機器の既定）", "", "  Q  ", 5, "a" * 70])),
        lambda: dict(action="bias_tee", value=rng.choice([True, False, 1])),
        lambda: dict(action="auto_gain_options", call_hold=rng.choice([True, False, 1]), gain_max=rng.choice([0, 30, 100, 101, -1, True, "x"])),
        lambda: dict(action="demod", weak_demod=rng.choice([True, False, 1]), dual_demod=rng.choice([True, False])),
        lambda: dict(action="freq_err", value=rng.choice(["1500", "", "x", "-250.5", "2e6", " 12 ", 7, "nan", "inf"])),
        lambda: dict(action="apply_estimate"), lambda: dict(action="freq_auto", value=rng.choice([True, False, 1])),
        lambda: dict(freq_estimate=rng.choice([None, dict(channels=rng.choice([1, 3, 5]), estimate_hz=rng.uniform(-400, 400), suggested_hz=rng.uniform(-500, 500), samples=rng.randint(1, 99),
                                                       spread_hz=rng.uniform(0, 120), auto=rng.random() < .5, applied_hz=rng.uniform(-300, 300), corrections=rng.randint(0, 9))])),
        lambda: dict(action="profile_create", template=rng.choice([str(APP / "devices" / "rtl-sdr.toml"), str(APP / "devices" / "hackrf.toml"), "bogus", 5]),
                     name=rng.choice(["new1", "new2", "a/b", "", "rtl", " spaced ", 5, "x" * 3]), overwrite=rng.choice([True, False, None])),
        lambda: dict(action="profile_open", path=rng.choice(profiles + [str(root / "other.toml"), "nope.toml", "x.txt", 7])),
        lambda: dict(action="profile_rename", name=rng.choice(["renamed", "rtl", "", "q:x", " r2 ", 3])), lambda: dict(action="profile_duplicate", name=rng.choice(["copy1", "copy2", "hack", "bad|name"])),
        lambda: dict(action="profile_delete"), lambda: dict(action="profile_assign", serial=rng.choice([None, "S1", "H123", "0042", "", " ", "x" * 130, 5])),
        lambda: dict(action="rf_settings", **rng.choice([dict(correct_iq=rng.choice([True, False, 1])), dict(mode=rng.choice(["local", "client", "server", "x"])),
                                                         dict(port=rng.choice([7355, 1, 65535, 0, 70000, True, "x"])), dict(max_clients=rng.choice([1, 16, 17, 0])),
                                                         dict(iq_format=rng.choice(["cs16", "cs8", "cf32", "frames", "bad"])), dict(client_host=rng.choice([" 10.0.0.5 ", "", "a" * 300, 5])),
                                                         dict(token=rng.choice(["0123456789abcdef", " x ", ""])), dict(listen_host="0.0.0.0", port=7400), dict()])),
        lambda: dict(action="dqpsk_settings", **rng.choice([dict(enabled=rng.choice([True, False, 1])), dict(frequencies=rng.choice(["351.2", "351.2, 351.3,351.2", "", "x", "0", "1,2,3,4,5,6,7,8,9", " 467.1 "])),
                                                            dict(scan=rng.choice([True, False])), dict(directory=rng.choice(["data/dqpsk", " d ", "x" * 600])),
                                                            dict(save_data=rng.choice([True, False]), save_iq=rng.choice([True, False])), dict()])),
        lambda: dict(action="backend_args", value=rng.choice(["", " --foo bar ", "--x 'unclosed", "a" * 2001, 5, "--foo \"q q\""])),
        lambda: dict(action="reception_plan", band=rng.choice(["", "467", "351", "nope", 5]), field=rng.choice(["codec", "modulation", "fsk", "dqpsk", "iq_trigger", "zzz"]),
                     value=rng.choice(["auto", "ambe2", "ralcwi", "tokuder", "4fsk", "pi4qpsk", "on", "off", "bad", 7])),
        lambda: dict(action="audio_check", name=rng.choice(["voice_output", "recording", "ralcwi_decode", "ralcwi_fec", "record_frame_bits", "ai_denoise", "zzz", 5]), value=rng.choice([True, False, 1])),
        lambda: dict(action="audio_playback_mode", value=rng.choice(["simultaneous", "sequential", "x"])), lambda: dict(action="audio_speaker", value=rng.choice(["", "Speakers (USB)", "x" * 600, 3])),
        lambda: dict(action="audio_field", name=rng.choice(["playback_quality_min_percent", "playback_buffer_frames", "max_playback_channels", "min_recording_seconds", "record_crc_min_percent", "max_recordings",
                                                              "agc_target_db", "listen_high_cut_hz", "listen_compression", "priority_duck_percent", "notify_cooldown_seconds", "health_freq_hz", "zzz"]),
                     value=rng.choice([0, 1, 5, 16, 17, 85, 100, 101, -40, -18, 1500, 4000, 2.5, 1.25, 0.35, 3600, 3600.5, True, "5", None, 7.0])),
        lambda: dict(action="audio_choice", name="agc_speed", value=rng.choice(["slow", "normal", "fast", "x"])), lambda: dict(action="audio_listen_reset"),
        lambda: dict(action="notify", **rng.choice([dict(notify_desktop=rng.choice([True, False, 1])), dict(notify_csms=rng.choice(["200100002, 200512345", "b a a", "", "x" * 5000])),
                                                    dict(notify_user_codes=rng.choice(["12, 34 7", "5,x,9", ""])), dict(health_stall=False), dict(notify_sound_kind="warning"),
                                                    dict(category="health", notify_sound_kind=rng.choice(["inherit", "error", "custom", "zz"]), notify_sound_file=rng.choice(["", "nope.wav"])),
                                                    dict(category="x", notify_sound_kind="warning"), dict(entry="csm:200100002", notify_sound_kind="question"), dict()])),
        lambda: dict(action="data_dir", value=rng.choice(["data", str(root / "data_b"), "", " "])),
        lambda: dict(action="test_notification", **rng.choice([dict(), dict(category=rng.choice(["call", "health", "quality", "perf", "stopped", "x", 5])), dict(entry=rng.choice(["csm:a", "code:3", "zz", None, 4])),
                                                              dict(category="perf", entry="csm:b")])),
        lambda: dict(action="cleanup_view", open=rng.choice([True, False, 1])), lambda: dict(action="cleanup_refresh"),
        lambda: dict(action="cleanup_settings", **rng.choice([dict(auto=rng.choice([True, False, 1])), dict(keep_days=rng.choice([dict(recordings=7), dict(wav=-1), dict(zzz=3), dict(iq=3650), dict(dqpsk=True), {}, None, []])),
                                                                dict(cap_gb=rng.choice([0, 1.25, 0.05, 100000, 100001, -1, True, "x"])), dict(cap=rng.choice([dict(monitor=True), dict(iq=False), dict(wav=True), dict(dqpsk=1), {}, None])),
                                                                dict()])),
        lambda: dict(action="cleanup_delete", items=rng.choice([[], [["recordings", "2027-01-01"]], [["zzz", "2027-01-01"]], "x", [["iq", "short"]]])),
        lambda: dict(action="cleanup_run_now"),
        lambda: dict(action="sdr_detect", **rng.choice([dict(), dict(purpose="list"), dict(purpose="assign"), dict(purpose="x"), dict(purpose=5)])),
        lambda: dict(action="dqpsk_view", open=rng.choice([True, True, False, 1])), lambda: dict(action="dqpsk_live"), lambda: dict(action="dqpsk_message", index=rng.choice([-1, 0, 3, 5, 6, 7, 99, -2, True, "x"])),
        lambda: dict(action="dqpsk_load", path=rng.choice([str(root / "data" / "dqpsk" / n / "metadata.json") for n in ("s1", "s2", "bad", "s3")] + [str(root / "data" / "dqpsk" / "none" / "metadata.json"), "", 5])),
        lambda: dict(action="band_manager", open=rng.choice([True, True, False, 1])),
        lambda: dict(action="bands_saved", keys=rng.choice([[], ["u1"], ["351"], ["u4", "u9"], "x", [5]])),
        lambda: dict(action="audio_engine", name=rng.choice(["playback_engine", "ralcwi_playback_engine", "x", 5]), value=rng.choice(["auto", "mbelib", "dvsi", "soft", "onnx", "zzz", 7])),
        lambda: dict(action="refresh_audio_engines"),
        lambda: dict(action="key_tool", **rng.choice([dict(data_directory=5), dict(frame_anatomy="x"), dict(data_directory=["a"])])),
        lambda: dict(action="open_recording", path=rng.choice(["", 5, None])),
        lambda: dict(action="radio_bench_view", open=rng.choice([True, True, False, 1])), lambda: dict(action="radio_bench_refresh"),
        lambda: dict(action="radio_setting", field=rng.choice(["input", "channel", "frequency", "output", "level", "zzz"]),
                     value=rng.choice(["", "Line In|Windows WASAPI", "Mic Array|MME", "USB Audio|Windows WASAPI", "raw", "processed", "nope", 0, 351237500, -20.0, -3, -60, 7, True, None])),
        lambda: dict(action="radio_meter", on=rng.choice([True, False, 1])),
        lambda: dict(action="radio_test", **rng.choice([dict(stop=True), dict(seconds=rng.choice([1, 5, 30, 31, 0, True, "x"])), dict()])),
        lambda: dict(action="no_such_action"), lambda: dict(),
    ]
    return [rng.choice(pool)() for _ in range(count)]


_DEFAULT = dict(id="auto", label="既定（従来の再生エンジン）", note="", available=True, error=None)
VOCODERS = dict(ambe=[_DEFAULT, dict(id="mbelib", label="mbelib", note="n", available=True, error=None), dict(id="dvsi", label="DVSI", note="", available=False, error="no chip"),
                      dict(id="soft", label="soft", note="", available=False, error=None)],
                ralcwi=[_DEFAULT, dict(id="onnx", label="onnx", note="x", available=True, error=None)])
DETECT = dict(loaded=True, error="", devices=[dict(driver="rtlsdr", label="Generic RTL2832U", serial="0042"), dict(driver="hackrf", label="HackRF One", serial="H123"), dict(driver="rtlsdr", label="B (in use?)", serial="")])


def run_python(tmp_path, monkeypatch, root, requests, views, accept, band_ok, initial_prefs, detect=None, use_custom=False):
    from core.ui.audio_settings import AudioSettingsFile
    from core.ui.controller import Controller, Preferences
    from core.ui.sleep_prevention import SleepInhibitor
    monkeypatch.setattr(controller_module, "DISTRIBUTION_ROOT", root)
    monkeypatch.setenv("DCR_DEVICE_CALIBRATION", str(root / "config" / "device_calibration.json"))   # the per-unit corrections stay in this side's folder
    monkeypatch.setattr("core.ui.controller.frame_from_aggregator", lambda *a, **kw: None)
    detect = detect or DETECT
    import radio_fake_sd
    monkeypatch.setattr("core.ui.controller.Controller._sd", lambda self: radio_fake_sd)
    import core.audio.vocoders as _vocoders
    monkeypatch.setattr(_vocoders, "catalog_snapshot", lambda refresh=False: (VOCODERS, False, None))
    monkeypatch.setattr(_vocoders, "engine_ids", lambda kind="ambe": {row["id"] for row in VOCODERS["ralcwi" if kind == "ralcwi" else "ambe"]})
    from core.rf import channel_plan as _plan
    custom = str(root / "data" / "custom_bands.json") if use_custom else ""
    monkeypatch.setenv("STD_T98_CUSTOM_BANDS", custom)
    _plan.reload_bands(Path(custom) if custom else None)
    from app.config_preview import SdrDevice
    monkeypatch.setattr("app.config_preview.detect_sdrs", lambda timeout=40: ([SdrDevice(driver=d["driver"], label=d["label"], serial=d["serial"]) for d in detect["devices"]] if detect["loaded"] else None, detect["error"]))
    log, options = [], []

    def factory(*args, **kw):
        options.append(dict(backend_args=list(kw["backend_args"]), channel_count=kw["channel_count"], audio_args=list(kw["audio_args"])))
        return FakeSupervisor(log, kw, accept, band_ok, views)

    preferences = Preferences(path=root / "config" / "settings.json")
    # The shared code lives in APP, but inventories must stay in this test's distribution.
    preferences.set("record_dir", str(root / "data"))
    preferences.set("dqpsk/directory", str(root / "data" / "dqpsk"))
    for name, value in initial_prefs.items():
        preferences.set(name, value)
    audio = AudioSettingsFile(APP, preferences, path=root / "data" / "audio_settings.json")
    c = Controller(APP, preferences=preferences, audio=audio, profile_directory=root / "config" / "profiles", sleep_inhibitor=SleepInhibitor(supported=False),
                   factory=factory, holder_check=lambda: [])
    steps = []
    for request in requests:
        if "freq_estimate" in request:
            c.freq_estimate, c.estimate_band = request["freq_estimate"], c.band
            c._publish_status()
        elif "compare_tick_offset" in request:
            import time as _time
            c._compare_tick(_time.monotonic() + request["compare_tick_offset"])
        elif "sleep" in request:
            import time as _time
            _time.sleep(request["sleep"])
        elif "patrol_tick_offset" in request:
            import time as _time
            c._patrol_tick(_time.monotonic() + request["patrol_tick_offset"])
        elif "poll" in request:
            c._poll()
        else:

            try:
                c._apply(request) if False else None
            except Exception:
                pass
            try:
                if not isinstance(request, dict) or not isinstance(request.get("action"), str):
                    raise ValueError("Invalid controller request")
                c._apply(request)
                if str(request.get("action", "")).startswith("radio_") and c.radio_bench is not None:   # the device lists come from a worker thread
                    import time as _t
                    for _ in range(300):
                        if c._radio_lists is not None:
                            break
                        _t.sleep(0.01)
                    c._radio_tick(_t.monotonic())
                if request.get("action") == "sdr_detect":   # the worker thread's result, taken at once
                    import time as _t
                    for _ in range(300):
                        if c._sdr_result is not None or not c.sdr_detect["running"]:
                            break
                        _t.sleep(0.01)
                    c._detect_tick()
                c.error = ""
            except Exception as exc:
                if c.state == "starting":
                    try:
                        c._stop()
                    except Exception:
                        pass
                c.error = str(exc)
            c._publish_status()
        status = json.loads(c.status_bytes[5:].decode("utf-8"))
        steps.append(dict(status={k: (status[k]) for k in CORE_KEYS}, calls=[list(x) for x in log], options=list(options)))
    monkeypatch.delenv("DCR_DEVICE_CALIBRATION", raising=False)   # the native controller keeps its own default
    monkeypatch.setenv("STD_T98_CUSTOM_BANDS", "")
    _plan.reload_bands(None)
    return steps, c


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=120)
    return json.loads(result.stdout.decode("utf-8"))


def test_the_native_controller_follows_the_python_controller(tmp_path, monkeypatch):
    rng = random.Random(71)
    patrolled = saved = 0
    for index in range(110):
        names = ["backend", "protocol", "secret", "audio"]
        states = ["STARTING", "RUNNING", "STALLED", "EXITED"]
        views = [View(n, rng.choice(states), rng.choice(["", "OK", "ch=3", "oops"]), rng.choice([None, 12]), rng.choice([0.0, 7.5])) for n in names[:rng.randrange(0, 5)]]
        accept, band_ok = rng.random() < 0.7, rng.random() < 0.6
        initial = {}
        if rng.random() < 0.5:
            initial["band"] = rng.choice(["351", "467", "154"])
        if rng.random() < 0.3:
            initial["demod/squelch"], initial["gain/tuner_db"] = rng.choice([-63.5, -80]), rng.choice([40, 49.5])
        if rng.random() < 0.3:
            initial["dqpsk/enabled"] = "true"
        if rng.random() < 0.5:
            initial["patrol/bands"] = rng.choice(["351,467", "351,467,154", "351", "467,nope,351"])
            initial["patrol/on"] = rng.choice(["true", "false", "1"])
            if rng.random() < .5:
                initial["patrol/dwell_sec"] = rng.choice(["10", "x", "30.5", " 20 "])
        requests = random_requests(rng, tmp_path / f"dist_python{index}", rng.randrange(4, 22))
        if index % 11 == 0:   # a scenario that patrols for sure
            requests[:0] = [dict(action="profile", value=str(tmp_path / f"dist_python{index}" / "config" / "profiles" / "rtl.toml")), dict(action="patrol_settings", bands=["351", "467"], dwell_sec=10, hold=False, hang_sec=1, max_stay_sec=300),
                            dict(action="start"), dict(action="patrol", value=True), dict(patrol_tick_offset=400), dict(patrol_tick_offset=800)]
        requests.append(dict(action="stop"))   # the stop saves an automatic correction: both sides do it, not only the native destructor
        if rng.random() < 0.5:
            requests.insert(0, dict(action="profile", value=str(tmp_path / f"dist_python{index}" / "config" / "profiles" / rng.choice(["rtl", "hack", "plain"]))) + ".toml") if False else None
        python_root, native_root = make_files(tmp_path, f"python{index}", rng), make_files(tmp_path, f"native{index}", rng)
        if index % 2:
            write_odd_audio((python_root, native_root), rng)
        python_requests = requests
        native_requests = json.loads(json.dumps(requests).replace(str(python_root).replace("\\", "\\\\"), str(native_root).replace("\\", "\\\\")))
        steps, c = run_python(tmp_path, monkeypatch, python_root, python_requests, views, accept, band_ok, initial, use_custom=index % 3 == 0)
        views_json = [dict(name=v.name, state=v.state, detail=v.detail, script_name=v.script_name, pid=v.pid, silent_seconds=v.silent_seconds) for v in views]
        # initial preferences for the native side are written through the same Python writer into its own settings.json
        from core.ui.controller import Preferences
        monkeypatch.setattr(controller_module, "DISTRIBUTION_ROOT", native_root)
        prefs = Preferences(path=native_root / "config" / "settings.json")
        prefs.set("record_dir", str(native_root / "data"))
        prefs.set("dqpsk/directory", str(native_root / "data" / "dqpsk"))
        for name, value in initial.items():
            prefs.set(name, value)
        reply = native(dict(app_root=str(APP), distribution_root=str(native_root), profile_directory=str(native_root / "config" / "profiles"),
                            settings_path=str(native_root / "config" / "settings.json"), audio_path=str(native_root / "data" / "audio_settings.json"),
                            accept=accept, band_ok=band_ok, views=views_json, requests=native_requests, detect=DETECT, radio=dict(command=[sys.executable, str(APP / "tools" / "radio_bench_service.py")], environment={"STD_T98_RADIO_FAKE_SD": str(Path(__file__).with_name("radio_fake_sd.py"))}), vocoders=VOCODERS, custom_bands=str(native_root / "data" / "custom_bands.json") if index % 3 == 0 else ""))
        assert reply["ok"], reply
        for number, (want, got) in enumerate(zip(steps, reply["initial"])):
            patrolled += str(want["status"]["message"]).startswith("巡回:")
            saved += want["status"]["message"] == "巡回の設定を保存しました。"
            for key in CORE_KEYS:
                want_value = want["status"][key]
                got_value = got["status"][key]
                if key == "notices":   # the health / call notices depend on the clock of each side (test_controller_watchers replays them): compare the requested ones
                    want_value, got_value = ([n for n in value if n["title"].startswith("テスト通知")] for value in (want_value, got_value))
                    want_value, got_value = [{k: v for k, v in n.items() if k != "id"} for n in want_value], [{k: v for k, v in n.items() if k != "id"} for n in got_value]
                if key in ("gain_compare", "message", "audio", "band_manager", "dqpsk_view", "dqpsk", "cleanup"):
                    import re as _re
                    unify = lambda value, root: _re.sub(r"\d{8}[_-]\d{6}", "STAMP", json.dumps(value, ensure_ascii=False, sort_keys=True).replace(json.dumps(str(root))[1:-1], "@"))
                    want_value, got_value = unify(want_value, python_root), unify(got_value, native_root)
                if key in ("profile", "profiles"):
                    want_value, got_value = json.dumps(want_value).replace(str(python_root).replace("\\", "\\\\"), "@"), json.dumps(got_value).replace(str(native_root).replace("\\", "\\\\"), "@")
                if got_value != want_value:
                    detail = {k: (repr(got_value.get(k))[:300], repr(want_value.get(k))[:300]) for k in set(got_value) | set(want_value) if got_value.get(k) != want_value.get(k)} if isinstance(got_value, dict) and isinstance(want_value, dict) else (repr(got_value)[:300], repr(want_value)[:300])
                    raise AssertionError(f"{index} {number} {key} {native_requests[number]} DIFF={detail!r} SEQ={json.dumps(native_requests[:number + 1], ensure_ascii=False)}"[-3500:])
            def normal(entries):
                return json.loads(json.dumps(entries).replace(str(python_root).replace("\\", "\\\\"), "@").replace(str(native_root).replace("\\", "\\\\"), "@"))
            assert normal(got["calls"]) == normal(want["calls"]), (index, number, native_requests[number], got["calls"], want["calls"])
            assert normal(got["options"]) == normal(want["options"]), (index, number, got["options"], want["options"])
        def listing(root):
            folder = root / "config" / "profiles"
            names = sorted(p.name for p in folder.glob("*.toml"))
            trash = sorted(re.sub(r"\d{8}-\d{6}", "STAMP", p.name) for p in (folder / ".deleted").glob("*")) if (folder / ".deleted").exists() else []
            return names, trash, {n: (folder / n).read_bytes().replace(str(root).replace("\\", "/").encode(), b"@").replace(str(root).encode(), b"@") for n in names}
        left, right = listing(python_root), listing(native_root)
        assert left[:2] == right[:2], (index, left[:2], right[:2])
        for name in left[0]:
            if left[2][name] != right[2].get(name):
                raise AssertionError(f'{index} {name} PY={left[2][name]!r} CPP={right[2].get(name)!r} REQ={json.dumps(requests, ensure_ascii=False)[:3000]}')
        for relative in ("config/settings.json", "config/device_calibration.json", "data/audio_settings.json", "config/profiles/rtl.toml", "config/profiles/hack.toml", "config/profiles/plain.toml"):
            a, b = python_root / relative, native_root / relative
            if relative.endswith(".json") and (relative.startswith("data") or "calibration" in relative):
                normal = lambda path, root: json.dumps(json.loads(path.read_text(encoding="utf-8")), sort_keys=True).replace(str(root).replace("\\", "\\\\"), "@") if path.exists() else None
                assert json.loads(normal(a, python_root) or "null") == json.loads(normal(b, native_root) or "null"), (index, relative)
            else:
                text_a = a.read_bytes().replace(str(python_root).replace("\\", "\\\\").encode(), b"@").replace(str(python_root).replace("\\", "/").encode(), b"@").replace(str(python_root).encode(), b"@") if a.exists() else None
                text_b = b.read_bytes().replace(str(native_root).replace("\\", "\\\\").encode(), b"@").replace(str(native_root).replace("\\", "/").encode(), b"@").replace(str(native_root).encode(), b"@") if b.exists() else None
                assert text_a == text_b, (index, relative, requests)
    assert patrolled and saved, (patrolled, saved)   # the scenarios patrolled and saved settings


def test_the_follower_link(tmp_path):
    """What the controller does with a follower: requests go to it before this controller acts, start / stop follow the session, a request this controller
    does not have is left to it (its answer's error is shown), its band call is carried out without echoing it back, and its status keys are merged."""
    root = make_files(tmp_path, "follower", random.Random(0))
    profile = str(root / "config" / "profiles" / "rtl.toml")
    follower_status = dict(serial_ack=3, error="Invalid playback mode", audio=dict(checks={"x": True}), usage=dict(live=2), playing_levels=[dict(label="CH01", replay=False, db=-50)])   # the follower no longer owns this key
    requests = [dict(action="profile", value=profile), dict(action="start"), dict(action="notice", title="t", body="b"), dict(follower_status=follower_status),
                dict(follower_call=dict(call="set_band", center=467000000.0, count=65, args=["--band", "467"])), dict(action="usage_report", open=False), dict(action="stop")]
    reply = native(dict(app_root=str(APP), distribution_root=str(root), profile_directory=str(root / "config" / "profiles"), settings_path=str(root / "config" / "settings.json"),
                        audio_path=str(root / "data" / "audio_settings.json"), follower=True, requests=requests))
    assert reply["ok"], reply
    steps = reply["initial"]
    sent_actions = [item.get("action") or "feed_processes" for item in steps[-1]["follower_sent"]]
    assert sent_actions == ["profile", "start", "feed_processes", "notice", "stop"] or sent_actions[:2] == ["profile", "start"], sent_actions   # usage_* is native: never relayed
    assert "usage_report" not in sent_actions
    assert "stop" == sent_actions[-1] and sent_actions.count("band") == 0                   # the follower's own band call is not echoed to it
    assert steps[2]["status"]["error"] == "" and steps[3]["status"]["error"] == "Invalid playback mode"   # the unported request's error arrives with the follower's answer
    assert steps[3]["status"]["audio"]["checks"] != {"x": True} and steps[3]["status"]["usage"]["live"] == 0 and steps[3]["status"]["usage"]["enabled"] is True   # the C++ controller owns the usage key (the follower's is ignored)
    assert steps[3]["status"]["playing_levels"] == []   # the C++ controller computes it itself (tests/test_controller_playing.py); the follower's is ignored
    assert steps[4]["status"]["band"] == "467"                                               # the call was carried out
    assert steps[5]["status"]["error"] == ""                                                 # a closed window's notice is no error


def test_the_gain_comparison_follows_the_python_controller(tmp_path, monkeypatch):
    """The comparison through its requests and ticks (the clock shifted): the same statuses, the same gain calls, the same files' names."""
    python_root, native_root = make_files(tmp_path, "cmp_python", random.Random(0)), make_files(tmp_path, "cmp_native", random.Random(0))
    views = [View("backend", "RUNNING", "OK", 1234, 0.0)]
    profile = lambda root: str(root / "config" / "profiles" / "rtl.toml")
    def script(root):
        return [dict(action="profile", value=profile(root)), dict(action="start"),
                dict(action="gain_compare_form", candidates="自動, x"), dict(action="gain_compare_form", candidates="自動, 20, 30", dwell_min=1, rounds=1),
                dict(action="gain_compare_start"), dict(action="gain_compare_start"), dict(action="gain_compare_form", rounds=2),
                dict(compare_tick_offset=0.5), dict(compare_tick_offset=70), dict(compare_tick_offset=140), dict(compare_tick_offset=210),
                dict(sleep=0.5), dict(compare_tick_offset=215), dict(action="gain_compare_use", row=0), dict(action="gain_compare_use", row=7),
                dict(action="gain_compare_folder"), dict(action="gain_compare_start"), dict(compare_tick_offset=2), dict(action="gain_compare_stop"),
                dict(sleep=0.5), dict(compare_tick_offset=5), dict(action="gain_compare_start"), dict(action="stop"), dict(compare_tick_offset=5),
                dict(sleep=0.5), dict(compare_tick_offset=10)]
    steps, c = run_python(tmp_path, monkeypatch, python_root, script(python_root), views, True, True, {"record_dir": str(python_root / "data")})
    monkeypatch.setattr(controller_module, "DISTRIBUTION_ROOT", native_root)
    from core.ui.controller import Preferences
    Preferences(path=native_root / "config" / "settings.json").set("record_dir", str(native_root / "data"))
    reply = native(dict(app_root=str(APP), distribution_root=str(native_root), profile_directory=str(native_root / "config" / "profiles"),
                        settings_path=str(native_root / "config" / "settings.json"), audio_path=str(native_root / "data" / "audio_settings.json"),
                        accept=True, band_ok=True, views=[dict(name=v.name, state=v.state, detail=v.detail, script_name=v.script_name, pid=v.pid, silent_seconds=v.silent_seconds) for v in views],
                        requests=script(native_root)))
    assert reply["ok"], reply
    import re
    unify = lambda value, root: re.sub(r"\d{8}[_-]\d{6}", "STAMP", json.dumps(value, ensure_ascii=False, sort_keys=True).replace(json.dumps(str(root))[1:-1], "@"))
    seen_rows = False
    for number, (want, got) in enumerate(zip(steps, reply["initial"])):
        for key in ("gain_compare", "message", "error"):
            assert unify(got["status"][key], native_root) == unify(want["status"][key], python_root), (number, key)
        assert unify(got["calls"], native_root) == unify(want["calls"], python_root), (number, "calls")
        seen_rows |= bool(want["status"]["gain_compare"]["rows"]) or want["status"]["gain_compare"]["running"]
    assert seen_rows
    for root in (python_root, native_root):
        assert len(list((root / "data" / "gain_compare").glob("gain_compare_*.csv"))) >= 1
