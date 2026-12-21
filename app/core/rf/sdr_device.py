# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RTL-SDR and HackRF without SoapySDR: ctypes binding of core/rf/sdrio (sdrio.dll).

No GNU Radio import here, so tools and tests can open a device (or the synthetic test
device) without it; core.rf.sdr_source puts the ring into a flowgraph block.
"""
import ctypes
import ctypes.util
import math
import os
import sys
from pathlib import Path

import numpy as np

DLL_DIR = Path(__file__).resolve().parent / "sdrio"
DLL_NAME = "sdrio.dll" if sys.platform == "win32" else "libsdrio.so"

KINDS = {"rtlsdr": 0, "hackrf": 1, "test": 2}
SUPPORTED_DRIVERS = ("rtlsdr", "hackrf")
NOT_SUPPORTED = -100          # what sdrio answers for a setting this device cannot do

# What each device accepts (Hz). RTL-SDR: two bands of its RTL2832U; HackRF: 2..20 MS/s.
SAMPLE_RATE_RANGES = {
    "rtlsdr": ((225_001.0, 300_000.0), (900_001.0, 3_200_000.0)),
    "hackrf": ((2_000_000.0, 20_000_000.0),),
    "test": ((1.0, 100_000_000.0),),
}
# Rates worth naming when a request is refused.
SAMPLE_RATE_EXAMPLES = {
    "rtlsdr": (250_000.0, 1_024_000.0, 1_200_000.0, 1_800_000.0, 1_920_000.0, 2_000_000.0, 2_048_000.0,
               2_400_000.0, 2_560_000.0, 2_800_000.0, 3_000_000.0, 3_200_000.0),
    "hackrf": tuple(float(mhz) * 1e6 for mhz in range(2, 21)),
    "test": (2_000_000.0,),
}
HACKRF_STAGES = {"lna": 0, "vga": 1, "amp": 2}


class SdrError(RuntimeError):
    pass


_lib = None
_loaded = {}      # kind -> True when its vendor library loaded


def _vendor_paths():
    """Candidate paths of librtlsdr and libhackrf, with the directory their dependencies live in."""
    if sys.platform == "win32":
        folders = []
        for base in (Path(sys.prefix), Path(sys.executable).resolve().parent):
            folders.append(base / "Library" / "bin")
        folders.append(DLL_DIR.parent.parent.parent.parent / "python" / "Library" / "bin")
        return folders, {"rtlsdr": "rtlsdr.dll", "hackrf": "hackrf-0.dll"}
    return [], {"rtlsdr": ctypes.util.find_library("rtlsdr") or "librtlsdr.so.0",
                "hackrf": ctypes.util.find_library("hackrf") or "libhackrf.so.0"}


def load_library():
    """sdrio.dll with the vendor libraries it could find loaded, or raise OSError."""
    global _lib
    if _lib is not None:
        return _lib
    path = DLL_DIR / DLL_NAME
    if not path.exists():
        raise OSError(f"{path} is missing; build it with {DLL_DIR / 'build_sdrio.bat'}")
    folders, names = _vendor_paths()
    existing = [folder for folder in folders if folder.is_dir()]
    if sys.platform == "win32":
        for folder in existing:
            os.add_dll_directory(str(folder))
    lib = ctypes.CDLL(str(path))
    c_char_p, c_double, c_int = ctypes.c_char_p, ctypes.c_double, ctypes.c_int
    c_void_p, c_uint = ctypes.c_void_p, ctypes.c_uint
    lib.sdr_load.argtypes = [c_int, c_char_p]
    lib.sdr_load.restype = c_int
    lib.sdr_list.argtypes = [c_int, c_char_p, c_int]
    lib.sdr_list.restype = c_int
    lib.sdr_open.argtypes = [c_int, c_char_p, c_int, c_uint, c_uint, c_char_p, c_int]
    lib.sdr_open.restype = c_void_p
    lib.sdr_close.argtypes = [c_void_p]
    lib.sdr_close.restype = None
    for name in ("sdr_set_sample_rate", "sdr_set_frequency", "sdr_set_freq_correction", "sdr_set_tuner_gain"):
        getattr(lib, name).argtypes = [c_void_p, c_double]
        getattr(lib, name).restype = c_int
    lib.sdr_get_sample_rate.argtypes = [c_void_p]
    lib.sdr_get_sample_rate.restype = c_double
    lib.sdr_get_tuner_gain.argtypes = [c_void_p]
    lib.sdr_get_tuner_gain.restype = c_double
    lib.sdr_set_bandwidth.argtypes = [c_void_p, c_double, ctypes.POINTER(c_double)]
    lib.sdr_set_bandwidth.restype = c_int
    for name in ("sdr_set_bias", "sdr_set_gain_mode"):
        getattr(lib, name).argtypes = [c_void_p, c_int]
        getattr(lib, name).restype = c_int
    lib.sdr_set_hackrf_stage.argtypes = [c_void_p, c_int, c_int]
    lib.sdr_set_hackrf_stage.restype = c_int
    lib.sdr_get_hackrf_stages.argtypes = [c_void_p, ctypes.POINTER(c_int)]
    lib.sdr_get_hackrf_stages.restype = None
    lib.sdr_start.argtypes = [c_void_p]
    lib.sdr_start.restype = c_int
    lib.sdr_stop.argtypes = [c_void_p]
    lib.sdr_stop.restype = c_int
    lib.sdr_read.argtypes = [c_void_p, c_void_p, c_int, c_int, c_int]
    lib.sdr_read.restype = c_int
    lib.sdr_stats.argtypes = [c_void_p, ctypes.POINTER(ctypes.c_uint64)]
    lib.sdr_stats.restype = None
    lib.sdr_failed.argtypes = [c_void_p, c_char_p, c_int]
    lib.sdr_failed.restype = c_int
    lib.sdr_test_fail_after.argtypes = [c_void_p, c_double]
    lib.sdr_test_fail_after.restype = None
    lib.sdr_test_push.argtypes = [c_void_p, c_void_p, c_int, c_int]
    lib.sdr_test_push.restype = None
    lib.sdr_test_fail_now.argtypes = [c_void_p]
    lib.sdr_test_fail_now.restype = None
    for driver, name in names.items():
        for folder in (existing or [None]):
            candidate = str(folder / name) if folder else name
            if folder is not None and not (folder / name).exists():
                continue
            try:
                ctypes.CDLL(candidate)         # resolves libusb and friends through add_dll_directory
            except OSError:
                continue
            if lib.sdr_load(KINDS[driver], candidate.encode()) == 0:
                _loaded[driver] = True
                break
    _lib = lib
    return lib


def available():
    try:
        load_library()
        return True
    except OSError:
        return False


def driver_available(driver):
    """True when the library behind ``driver`` ("rtlsdr", "hackrf" or "test") loaded."""
    load_library()
    return driver == "test" or _loaded.get(driver, False)


def list_devices(drivers=SUPPORTED_DRIVERS):
    """[{"driver", "index", "serial", "label"}] of the connected devices of ``drivers``.

    A device another program has open cannot be read for its serial and is listed
    without one, labelled "(in use?)"."""
    lib = load_library()
    found = []
    for driver in drivers:
        if not _loaded.get(driver) and driver != "test":
            continue
        buffer = ctypes.create_string_buffer(8192)
        if lib.sdr_list(KINDS[driver], buffer, len(buffer)) <= 0:
            continue
        for line in buffer.value.decode("utf-8", "replace").splitlines():
            index, _, rest = line.partition("\t")
            serial, _, label = rest.partition("\t")
            found.append({"driver": driver, "index": int(index), "serial": serial, "label": label})
    return found


def check_sample_rate(driver, requested):
    """ValueError naming the nearest supported rates when the device cannot sample at ``requested``."""
    for low, high in SAMPLE_RATE_RANGES.get(driver, ()):
        if low <= requested <= high:
            return
    from core.rf.backend_config import nearest_sample_rates
    suggestions = nearest_sample_rates(list(SAMPLE_RATE_EXAMPLES.get(driver, ())), requested)
    raise ValueError(
        f"This device cannot sample at {requested:.0f} Hz. "
        "Nearest rates this device supports: " + ", ".join(f"{rate:.0f}" for rate in suggestions))


class Device:
    """One opened RTL-SDR or HackRF (or the synthetic test device) streaming into a ring."""

    def __init__(self, driver, serial="", index=0, buf_len=0, buf_num=0):
        if driver not in KINDS:
            raise SdrError(f"unsupported SDR driver '{driver}' (supported: {', '.join(SUPPORTED_DRIVERS)})")
        self.driver = driver
        self._lib = load_library()
        if not driver_available(driver):
            raise SdrError(f"the {driver} library (rtlsdr.dll / hackrf-0.dll) could not be loaded")
        error = ctypes.create_string_buffer(256)
        self._handle = self._lib.sdr_open(KINDS[driver], (serial or "").encode(), int(index), int(buf_len),
                                          int(buf_num), error, len(error))
        if not self._handle:
            raise SdrError(error.value.decode("utf-8", "replace") or f"cannot open the {driver} device")
        self.streaming = False

    # -- settings ---------------------------------------------------------------
    def _check(self, name, code):
        if code != 0:
            raise SdrError(f"{name} failed ({code})")

    def set_sample_rate(self, rate):
        self._check("set sample rate", self._lib.sdr_set_sample_rate(self._handle, float(rate)))

    @property
    def sample_rate(self):
        return float(self._lib.sdr_get_sample_rate(self._handle))

    def set_frequency(self, hz):
        self._check("set frequency", self._lib.sdr_set_frequency(self._handle, float(hz)))

    def set_freq_correction(self, ppm):
        """False when this device has no crystal correction (HackRF)."""
        code = self._lib.sdr_set_freq_correction(self._handle, float(ppm))
        if code == NOT_SUPPORTED:
            return False
        self._check("set frequency correction", code)
        return True

    def set_bandwidth(self, hz):
        """The analog bandwidth applied in Hz (0 when unknown), or None when this device cannot be set."""
        applied = ctypes.c_double(0.0)
        code = self._lib.sdr_set_bandwidth(self._handle, float(hz), ctypes.byref(applied))
        return None if code != 0 else applied.value

    def set_bias(self, enabled):
        """False when this device or build has no bias tee."""
        code = self._lib.sdr_set_bias(self._handle, 1 if enabled else 0)
        return code == 0

    def set_gain_mode(self, agc):
        self._check("set gain mode", self._lib.sdr_set_gain_mode(self._handle, 1 if agc else 0))

    def set_tuner_gain(self, db):
        self._check("set tuner gain", self._lib.sdr_set_tuner_gain(self._handle, float(db)))

    def tuner_gain(self):
        value = float(self._lib.sdr_get_tuner_gain(self._handle))
        return None if math.isnan(value) else value

    def set_hackrf_stage(self, stage, value):
        self._check(f"set HackRF {stage.upper()} gain",
                    self._lib.sdr_set_hackrf_stage(self._handle, HACKRF_STAGES[stage], int(value)))

    def hackrf_stages(self):
        out = (ctypes.c_int * 3)()
        self._lib.sdr_get_hackrf_stages(self._handle, out)
        return int(out[0]), int(out[1]), bool(out[2])

    # -- streaming --------------------------------------------------------------
    def start(self):
        self._check("start streaming", self._lib.sdr_start(self._handle))
        self.streaming = True

    def stop(self):
        if self._handle:
            self._lib.sdr_stop(self._handle)
        self.streaming = False

    def read(self, out, minimum=1, timeout_ms=100):
        """Fill ``out`` (complex64) with up to len(out) samples: waits for ``minimum`` or the timeout.

        Returns the count (0 on timeout) or -1 once the device failed or was stopped and drained."""
        return int(self._lib.sdr_read(self._handle, out.ctypes.data, len(out), int(minimum), int(timeout_ms)))

    def stats(self):
        out = (ctypes.c_uint64 * 4)()
        self._lib.sdr_stats(self._handle, out)
        return {"overflows": int(out[0]), "dropped": int(out[1]), "waiting": int(out[2]), "ring": int(out[3])}

    def overflow_count(self):
        return self.stats()["overflows"]

    def failure(self):
        """Why the device stopped streaming, or None while it is fine."""
        text = ctypes.create_string_buffer(200)
        if self._lib.sdr_failed(self._handle, text, len(text)):
            return text.value.decode("utf-8", "replace") or "the device stopped streaming"
        return None

    def fail_after(self, seconds):
        """Test device: report a failure after this many seconds of streaming."""
        self._lib.sdr_test_fail_after(self._handle, float(seconds))

    def fail_now(self):
        """Test hook: the stream fails now, as when the dongle is unplugged."""
        self._lib.sdr_test_fail_now(self._handle)

    def push(self, raw, fmt):
        """Test hook: put raw samples into the ring as the USB callback would ("u8" RTL-SDR bytes,
        "i8" HackRF bytes or "f32" interleaved floats)."""
        data = np.ascontiguousarray(raw)
        code, width = {"u8": (0, 2), "i8": (1, 2), "f32": (2, 2)}[fmt]
        self._lib.sdr_test_push(self._handle, data.ctypes.data, data.size // width, code)

    def close(self):
        handle, self._handle = self._handle, None
        if handle:
            self._lib.sdr_close(handle)
        self.streaming = False

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def complex_buffer(samples):
    return np.empty(int(samples), dtype=np.complex64)
