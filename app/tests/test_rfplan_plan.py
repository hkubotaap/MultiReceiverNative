# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's rfplan_plan.exe (rfplan/rf_plan.cpp) against the Python backend's --write-plan (app/tools/plan_reference.py: the same code with a stand-in radio),
on the same command lines. The Python side needs the bundled Python (GNU Radio's stand-ins and the C channel bank library), so it runs as a subprocess."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parent
NATIVE = ROOT / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "rfplan_plan.exe", NATIVE / "build" / "rfplan_plan.exe") if p.is_file()), None)
if os.environ.get("STD_T98_RFPLAN_TEST_EXE"):
    EXE = Path(os.environ["STD_T98_RFPLAN_TEST_EXE"])
PYTHON = ROOT / "python" / "python.exe"
REFERENCE = APP / "tools" / "plan_reference.py"
pytestmark = pytest.mark.skipif(EXE is None or not PYTHON.is_file(), reason="rfplan_plan.exe or the bundled Python is missing")

PROFILE = str(ROOT / "config" / "profiles" / "rtl-sdr.toml")
BASE = ["--c-chanbank", "--c-frontend"]

CASES = {
    "the running receiver": ["--config", PROFILE, "--band", "351", "--gain", "30.0", "--squelch", "-100.0", "--auto-gain", "--no-agc", "--auto-gain-call-hold", "--auto-gain-max", "55",
                              *BASE, "--ralcwi-frequencies", "351287500", "--control-socket", "127.0.0.1:48816"],
    "defaults": [*BASE],
    "the profile only": ["--config", PROFILE, *BASE],
    "band 467": ["--config", PROFILE, "--band", "467", *BASE, "--squelch", "-60"],
    "band 154": ["--config", PROFILE, "--band", "154", *BASE],
    "manual gain, agc, bias tee": ["--config", PROFILE, "--manual-gain", "--agc", "--bias-tee", "--gain", "42.5", *BASE],
    "frequency settings": ["--config", PROFILE, "--freq-err-offset", "-512.5", "--freq-correction", "1.5", "--freq-auto", *BASE],
    "device and buffers": ["--device-args", "serial=00000123,index=2", "--stream-args", "bufflen=32768,asyncBuffs=8", "--sample-rate", "2400000", *BASE],
    "bandwidth and antenna": ["--bandwidth", "800000", "--antenna", "RX", *BASE],
    "no bandwidth": ["--bandwidth", "0", *BASE],
    "call hold, ignore list": ["--auto-gain", "--auto-gain-call-hold", "--auto-gain-call-ignore", "351293750,351300000", *BASE],
    "call hold, only list": ["--auto-gain", "--auto-gain-call-only", "351293750,351306250", *BASE],
    "pfb channels": ["--pfb-channels", "256", "--sample-rate", "2400000", *BASE],
    "lo offset": ["--lo-offset", "100000", *BASE],
    "no fsk": ["--band", "351", "--no-fsk", *BASE],
    "no iq correction": ["--no-correct-iq", *BASE],
    "dqpsk, one frequency": ["--config", PROFILE, "--band", "351", *BASE, "--dqpsk-rtcm", "--dqpsk-frequencies", "351.2"],
    "dqpsk, defaults": ["--config", PROFILE, *BASE, "--dqpsk-rtcm"],
    "dqpsk, several frequencies": ["--config", PROFILE, "--band", "351", *BASE, "--dqpsk-rtcm", "--dqpsk-frequencies", "351.200,351.3125, 351.4,351.2"],
    "dqpsk, scan": ["--config", PROFILE, "--band", "351", *BASE, "--dqpsk-rtcm", "--dqpsk-frequencies", "", "--dqpsk-scan", "--dqpsk-scan-branches", "5"],
    "dqpsk, targets and scan": ["--config", PROFILE, "--band", "351", *BASE, "--dqpsk-rtcm", "--dqpsk-frequencies", "351.25", "--dqpsk-scan"],
    "dqpsk, no saving": ["--band", "351", *BASE, "--dqpsk-rtcm", "--dqpsk-no-save", "--dqpsk-dir", "data/other"],
    "dqpsk, no iq, full path": ["--band", "351", *BASE, "--dqpsk-rtcm", "--dqpsk-no-iq", "--dqpsk-dir", "D:/somewhere/dq"],
    "dqpsk, out of range": ["--band", "351", *BASE, "--dqpsk-rtcm", "--dqpsk-frequencies", "460.0"],
    "dqpsk, no frequency": ["--band", "351", *BASE, "--dqpsk-rtcm", "--dqpsk-frequencies", ""],
    "dqpsk, other sample rate": ["--sample-rate", "2400000", "--pfb-channels", "256", *BASE, "--dqpsk-rtcm", "--dqpsk-frequencies", "351.3"],
    "dqpsk, a bad scan count": [*BASE, "--dqpsk-rtcm", "--dqpsk-scan", "--dqpsk-scan-branches", "9"],
    "a HackRF": ["--driver", "hackrf", *BASE],
    "a HackRF, stages": ["--driver", "hackrf", "--lna-gain", "24", "--vga-gain", "30", "--amp", *BASE],
    "a HackRF, a total gain": ["--driver", "hackrf", "--gain", "61", *BASE, "--band", "351"],
    "a HackRF, fixed gain": ["--driver", "hackrf", "--manual-gain", "--lna-gain", "8", *BASE],
    "a HackRF, no amp, auto gain": ["--driver", "hackrf", "--no-amp", "--auto-gain", "--squelch", "-50", *BASE],
    "a HackRF, a bad LNA step": ["--driver", "hackrf", "--lna-gain", "5", *BASE],
    "a HackRF, a bad VGA": ["--driver", "hackrf", "--vga-gain", "64", *BASE],

    "no C front end": ["--c-chanbank"],
    "a bad band": ["--band", "nosuchband", *BASE],
    "a bad number": ["--gain", "loud", *BASE],
    "a missing profile": ["--config", str(ROOT / "config" / "profiles" / "missing.toml"), *BASE],
}


def reference(args, tmp_path, name, remote=None):
    plan = tmp_path / (name + ".json")
    environment = dict(os.environ, STD_T98_NO_GR="1", STD_T98_MULTI_FRAME_SOCKET="127.0.0.1:49812")
    if remote is not None:   # the RF IQ server is a stand-in that answers with this metadata
        (tmp_path / "remote.json").write_text(json.dumps(remote), encoding="utf-8")
        environment.update(STD_T98_FAKE_REMOTE=str(tmp_path / "remote.json"), STD_T98_RF_TOKEN="0123456789abcdef0123")
    done = subprocess.run([str(PYTHON), "-B", str(REFERENCE), *args, "--write-plan", str(plan)], capture_output=True, timeout=300, env=environment, cwd=str(APP))
    return done.returncode, (json.loads(plan.read_text(encoding="utf-8")) if done.returncode == 0 and plan.is_file() else None), done.stderr.decode("utf-8", "replace")


def native(args, remote=None):
    request = dict(args=args + ["--write-plan", "PLAN"], distribution_root=str(ROOT), custom_bands="", program_exists=True)
    if remote is not None:
        request["remote_metadata"] = json.dumps(remote)
    done = subprocess.run([str(EXE)], input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=120)
    return json.loads(done.stdout.decode("utf-8"))


def close(got, want, path=""):
    """equal: numbers within 1e-6 of the largest of their list (float32 values), everything else exactly"""
    if isinstance(want, dict):
        assert isinstance(got, dict) and set(got) == set(want), (path, sorted(set(got) ^ set(want)))
        for key in want:
            close(got[key], want[key], f"{path}/{key}")
    elif isinstance(want, list):
        assert isinstance(got, list) and len(got) == len(want), (path, len(got) if isinstance(got, list) else got, len(want))
        if want and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in want):
            scale = max(max(abs(v) for v in want), 1e-30)
            worst = max(abs(a - b) for a, b in zip(got, want))
            assert worst <= 2e-6 * scale, (path, worst, scale)
        else:
            for index, (a, b) in enumerate(zip(got, want)):
                close(a, b, f"{path}/{index}")
    elif isinstance(want, float):
        assert isinstance(got, (int, float)) and abs(got - want) <= 1e-9 * max(abs(want), 1.0), (path, got, want)
    else:
        assert got == want, (path, got, want)


@pytest.mark.parametrize("name", list(CASES))
def test_the_plan_follows_the_python(name, tmp_path):
    args = CASES[name]
    code, want, error = reference(args, tmp_path, "ref")
    got = native(args)
    if code == 0:
        assert got["kind"] == "plan", got
        # the plan names its own command line (the path of the plan file differs between the two runs)
        got["plan"]["monitors"]["args"][-1] = want["monitors"]["args"][-1] = "PLAN"
        close(got["plan"], want)
    elif code == 3:
        assert got["kind"] == "not_used", got
    elif name == "no C front end":   # the Python backend (without GNU Radio) refuses; here the program is just not used and the backend that starts says so
        assert got["kind"] == "not_used", got
    else:
        assert got["kind"] == "error", (got, error[-300:])


def test_integer_settings_in_the_profile_keep_their_form_in_the_dqpsk_metadata(tmp_path):
    """the recording metadata is JSON text: an integer in the profile stays an integer there, as in Python's json.dumps"""
    profile = tmp_path / "ints.toml"
    profile.write_text('[sdr]\ncenter_freq = 351293750\nfreq_offset = 0\ntuner_gain = 30\nfreq_err_offset = -340\nfreq_correction = 2\nsample_rate = 1200000\n'
                       '[channelizer]\nnum_channels = 97\npfb_num_channels = 128\n[demod]\nsquelch_threshold = -25\n', encoding="utf-8")
    args = ["--config", str(profile), *BASE, "--dqpsk-rtcm", "--dqpsk-frequencies", "351.2"]
    code, want, error = reference(args, tmp_path, "ints")
    assert code == 0, error[-400:]
    got = native(args)
    assert got["kind"] == "plan", got
    got["plan"]["monitors"]["args"][-1] = want["monitors"]["args"][-1] = "PLAN"
    assert json.loads(got["plan"]["dqpsk"]["metadata_json"]) == json.loads(want["dqpsk"]["metadata_json"])
    assert got["plan"]["dqpsk"]["metadata_json"] == want["dqpsk"]["metadata_json"]   # the text itself
    close(got["plan"], want)


SERVER = {"format": "cf32-le", "sample_rate": 800000.0, "center_freq": 351331250.0,
          "channelizer": {"channel_spacing": 6250, "num_channels": 97, "pfb_num_channels": 128, "resamp2_interp": 10},
          "demod": {"squelch_threshold": -100, "squelch_alpha": 1.0}}
REMOTE = ["--config", PROFILE, "--band", "351", *BASE, "--rf-remote", "192.168.0.5", "--rf-port", "9850"]
REMOTE_CASES = {
    "remote IQ": (REMOTE, SERVER),
    "remote IQ, 16 bit": (REMOTE, dict(SERVER, format="cs16-scaled-le")),
    "remote IQ, 8 bit": (REMOTE, dict(SERVER, format="cs8-scaled")),
    "remote IQ, a squelch of ours": ([*REMOTE, "--squelch", "-40"], SERVER),
    "remote IQ, dqpsk": ([*REMOTE, "--dqpsk-rtcm", "--dqpsk-frequencies", "351.2"], SERVER),
    "remote IQ, dqpsk out of range": ([*REMOTE, "--dqpsk-rtcm", "--dqpsk-frequencies", "460.0"], SERVER),
    "remote IQ, a server on another band": (["--config", PROFILE, "--band", "467", *BASE, "--rf-remote", "h", "--rf-port", "9850"], SERVER),
    "remote IQ, too many channels": (REMOTE, dict(SERVER, channelizer=dict(SERVER["channelizer"], num_channels=600))),
    "remote IQ, a rate that does not fit": (REMOTE, dict(SERVER, sample_rate=900000.0)),
    "remote IQ, no C front end": ([*REMOTE[:3], "--band", "351", "--c-chanbank", "--rf-remote", "h"], SERVER),
}


@pytest.mark.parametrize("name", list(REMOTE_CASES))
def test_a_remote_stream_follows_the_python(name, tmp_path):
    args, metadata = REMOTE_CASES[name]
    code, want, error = reference(args, tmp_path, "ref", metadata)
    got = native(args, metadata)
    if code == 0:
        assert got["kind"] == "plan", got
        assert got["plan"]["remote"] == {"host": args[args.index("--rf-remote") + 1], "port": int(args[args.index("--rf-port") + 1]) if "--rf-port" in args else 9850,
                                          "format": metadata["format"], "sample_rate": metadata["sample_rate"]}
        del got["plan"]["remote"]   # the program's own addition
        got["plan"]["monitors"]["args"][-1] = want["monitors"]["args"][-1] = "PLAN"
        close(got["plan"], want)
    elif code == 3:
        assert got["kind"] == "not_used", got
    else:
        assert got["kind"] == "error", (got, error[-300:])


def test_a_frame_server_is_relayed():
    """a server that demodulated: the plan only names it (the Python backend relays and writes no plan)"""
    got = native(REMOTE, dict(SERVER, format="frames-v1"))
    assert got == {"ok": True, "kind": "plan", "plan": {"version": 1, "relay": {"host": "192.168.0.5", "port": 9850}}}
    assert native([*REMOTE, "--dqpsk-rtcm"], dict(SERVER, format="frames-v1"))["kind"] == "error"


def python_stream_metadata(args, wire_format):
    code = ("import sys, json; sys.path.insert(0, '.'); sys.argv = ['x'] + sys.argv[1:]; import std_t98_30ch_multi_rf_backend as b; "
            "from core.rf.backend_config import load_config; from core.rf.remote_iq import stream_metadata; "
            "c = load_config(b._parse_args()); print(json.dumps(stream_metadata(c, %r), separators=(',', ':'), allow_nan=False))" % wire_format)
    done = subprocess.run([str(PYTHON), "-B", "-c", code, *args], capture_output=True, text=True, timeout=300, cwd=str(APP), env=dict(os.environ, STD_T98_NO_GR="1"))
    assert done.returncode == 0, done.stderr[-500:]
    return done.stdout.strip().splitlines()[-1]


@pytest.mark.parametrize("name,extra,wire,mode", [
    ("cs16", [], "cs16-scaled-le", "iq"), ("cs8", ["--rf-iq-format", "cs8"], "cs8-scaled", "iq"), ("cf32", ["--rf-iq-format", "cf32", "--rf-port", "9900"], "cf32-le", "iq"),
    ("frames", ["--rf-iq-format", "frames", "--rf-max-clients", "2", "--rf-listen", "127.0.0.1"], "frames-v1", "frames")])
def test_an_rf_server_plan(name, extra, wire, mode):
    base = ["--config", PROFILE, "--band", "351"]
    got = native(["--as-rf-server", *base, *BASE, *extra])
    assert got["kind"] == "plan", got
    server = got["plan"]["server"]
    assert server["mode"] == mode and server["format"] == wire
    assert server["metadata_json"] == python_stream_metadata([*base, *BASE], wire)
    assert server["port"] == (9900 if name == "cf32" else 9850) and server["max_clients"] == (2 if name == "frames" else 4)
    assert server["listen"] == ("127.0.0.1" if name == "frames" else "0.0.0.0")
    assert got["plan"]["monitors"]["unknown_signals"] == (mode == "frames")


def test_an_rf_server_needs_the_c_bank_only_for_frames():
    assert native(["--as-rf-server", "--config", PROFILE, "--band", "351"])["kind"] == "plan"
    assert native(["--as-rf-server", "--rf-iq-format", "frames", "--config", PROFILE, "--band", "351"])["kind"] == "not_used"
    assert native(["--as-rf-server", "--rf-iq-format", "frames", "--weak-demod", *BASE])["kind"] == "plan"
    assert native(["--as-rf-server", "--rf-max-clients", "40", *BASE])["kind"] == "error"
    assert native(["--as-rf-server", "--rf-iq-format", "cs12", *BASE])["kind"] == "error"
