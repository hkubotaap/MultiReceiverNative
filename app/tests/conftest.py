# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import os
import shutil

import pytest

# Comparison windows must not start the real GPU vocoder worker during tests.
os.environ.setdefault("DCR_NEURAL_PREWARM", "0")
# Live audio must not start the real RALCWI AI worker during tests (tests opt in explicitly).
os.environ.setdefault("DCR_RALCWI_AI_LIVE", "0")


class FakeRecycleBin:
    """Stands in for the Windows recycle bin so tests never fill the real one.

    `locked` paths fail like a file another process has open."""

    def __init__(self):
        self.locked = set()
        self.moved = []

    def __call__(self, paths):
        code = 0
        for path in paths:
            if path in self.locked:
                code = 32
                continue
            if os.path.isdir(path):
                shutil.rmtree(path)
            elif os.path.lexists(path):
                os.remove(path)
            self.moved.append(path)
        return code


@pytest.fixture(autouse=True)
def recycle_bin(monkeypatch):
    try:
        from core.audio import data_cleanup
    except ImportError:
        yield None
        return
    fake = FakeRecycleBin()
    monkeypatch.setattr(data_cleanup, "_shell_recycle", fake)
    yield fake


@pytest.fixture(autouse=True)
def no_leftover_exit_timer():
    """std_t98_rf_server.main arms faulthandler.dump_traceback_later(60, exit=True) before it opens the
    SDR and cancels it when samples arrive. A test that stops before that leaves it pending, and it ends
    the whole test run 60 s later, in whatever test is running then, with no message (pytest captures
    the output). Cancel it after every test."""
    yield
    import faulthandler
    faulthandler.cancel_dump_traceback_later()


@pytest.fixture(autouse=True)
def no_torch_in_process():
    """torch must stay in its worker processes. Its bundled OpenMP runtime
    (torch/lib/libiomp5md.dll) and numpy's MKL copy (Library/bin) cannot share a
    process: the next numpy BLAS/LAPACK call aborts the whole run with
    "OMP: Error #15". Name the test that imported it instead."""
    import sys
    loaded = "torch" in sys.modules
    yield
    if not loaded and "torch" in sys.modules:
        pytest.fail("this test imported torch into the test process; later numpy.linalg calls will abort")


@pytest.fixture(autouse=True)
def pid_file(monkeypatch, tmp_path):
    """Supervisor tests must not overwrite the running receiver's %TEMP%\\std-t98-pids.json
    (the audio health log and the perf monitor read CPU per process from it)."""
    try:
        from core.pipeline import stack_supervisor
    except ImportError:
        yield None
        return
    path = tmp_path / "std-t98-pids.json"
    monkeypatch.setattr(stack_supervisor, "PID_FILE", path)
    yield path


@pytest.fixture(scope="session")
def tk_root():
    """One Tk interpreter for the whole run.

    Creating many Tk roots is slow, and the Microsoft Store Python intermittently
    fails to re-read its Tcl library ("couldn't read file .../init.tcl") on
    repeated creation, which would turn real tests into skips.
    """
    tkinter = pytest.importorskip("tkinter")
    try:
        root = tkinter.Tk()
    except tkinter.TclError as exc:
        pytest.skip(f"Tk unavailable: {exc}")
    root.withdraw()
    yield root
    root.destroy()


# User-defined bands (custom_bands.json in the distribution) must not leak into tests.
os.environ["STD_T98_CUSTOM_BANDS"] = ""
# Auto-gain steps of test runs must not land in the real %TEMP%\std-t98-gain.log the user reads.
import tempfile as _tempfile
os.environ["STD_T98_GAIN_LOG"] = os.path.join(_tempfile.mkdtemp(prefix="std-t98-test-"), "gain.log")

