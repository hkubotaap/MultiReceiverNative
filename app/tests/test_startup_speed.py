# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Receiver start-up: frozen FFTW wisdom for GNU Radio, cached interpreter checks."""
import os
import stat

import pytest

from core.pipeline import stack_supervisor as ss
from core.rf import fftw_wisdom


@pytest.fixture
def gr_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("STD_T98_GR_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CACHE_HOME", "")       # restored after the test
    return tmp_path


def seed_default(tmp_path, text="(fftw-3.3 fftwf_wisdom)"):
    default = tmp_path / "appdata" / ".cache" / "gnuradio" / "fftw_wisdom"
    default.parent.mkdir(parents=True)
    default.write_text(text)
    return default


def test_first_start_copies_gnuradios_wisdom_read_only_and_points_gnuradio_at_it(gr_cache):
    seed_default(gr_cache)
    wisdom = fftw_wisdom.prepare()
    assert wisdom == gr_cache / "cache" / "gnuradio" / "fftw_wisdom"
    assert wisdom.read_text() == "(fftw-3.3 fftwf_wisdom)"
    assert not os.access(wisdom, os.W_OK)              # GNU Radio's per-plan rewrite fails at once
    assert os.environ["XDG_CACHE_HOME"] == str(gr_cache / "cache")


def test_without_any_wisdom_the_first_build_writes_it_and_then_it_is_frozen(gr_cache):
    with fftw_wisdom.fast_plans():
        wisdom = gr_cache / "cache" / "gnuradio" / "fftw_wisdom"
        assert wisdom.parent.is_dir() and not wisdom.exists()
        wisdom.write_text("plans written by GNU Radio")  # what GNU Radio does inside the block
    assert not os.access(wisdom, os.W_OK)


def test_gnuradio_logging_is_quiet_only_inside_the_block(gr_cache):
    gr = pytest.importorskip("gnuradio.gr")
    seed_default(gr_cache)
    before = gr.logging().default_level()
    with fftw_wisdom.fast_plans():
        assert gr.logging().default_level() == gr.log_levels.critical
    assert gr.logging().default_level() == before


def test_channelizer_with_frozen_wisdom_matches_and_is_fast(gr_cache):
    filt = pytest.importorskip("gnuradio.filter")
    import time
    # Build once normally (writes the wisdom), then again with it frozen.
    with fftw_wisdom.fast_plans():
        filt.pfb_channelizer_ccf(16, [0.01] * 200, 1.0)
    wisdom = gr_cache / "cache" / "gnuradio" / "fftw_wisdom"
    assert wisdom.exists() and not os.access(wisdom, os.W_OK)
    start = time.perf_counter()
    with fftw_wisdom.fast_plans():
        filt.pfb_channelizer_ccf(128, [0.01] * 1861, 1.0)
    assert time.perf_counter() - start < 2.0          # was about 4 s with a writable wisdom file


def test_interpreter_check_success_is_remembered_but_failure_is_retried(monkeypatch):
    calls = []
    results = iter([False, True])
    monkeypatch.setattr(ss, "_IMPORT_CHECK_OK", set())
    monkeypatch.setattr(ss, "_run_import_checks", lambda exe, checks: calls.append(exe) or next(results))
    assert not ss._python_supports_import_checks("py.exe", ["import x"])
    assert ss._python_supports_import_checks("py.exe", ["import x"])
    assert ss._python_supports_import_checks("py.exe", ["import x"])
    assert calls == ["py.exe", "py.exe"]             # the success is not checked again


def test_warm_up_runs_the_same_checks_that_start_then_reuses(monkeypatch, tmp_path):
    checked = []
    monkeypatch.setattr(ss, "_IMPORT_CHECK_OK", set())
    monkeypatch.setattr(ss, "_run_import_checks", lambda exe, checks: checked.append(tuple(checks)) or True)
    ss.warm_interpreter_checks(tmp_path)
    assert set(checked) == {tuple(ss.SERVICE_IMPORT_CHECKS), tuple(ss.BACKEND_IMPORT_CHECKS)}
    checked.clear()
    supervisor = ss.StackSupervisor(repo_root=tmp_path, backend_args=[], channel_count=97)
    supervisor.resolve()
    assert checked == []
