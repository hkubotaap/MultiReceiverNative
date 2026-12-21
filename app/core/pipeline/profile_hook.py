# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""Opt-in cProfile of a service's main loop (diagnostics, off by default).

With STD_T98_PROFILE_DIR=<folder> a service that calls ``start(name)`` once and ``tick()`` in its loop has that
thread profiled; the stats go to <folder>/<name>.prof every 60 s. Without the variable both calls do nothing.
"""
import os
import time

_state = {}


def start(name):
    folder = os.environ.get("STD_T98_PROFILE_DIR")
    if not folder or _state:
        return
    import cProfile
    profiler = cProfile.Profile()
    _state.update(profiler=profiler, path=os.path.join(folder, f"{name}.prof"), due=time.monotonic() + 60)
    profiler.enable()


def tick():
    if not _state or time.monotonic() < _state["due"]:
        return
    profiler = _state["profiler"]
    profiler.disable()
    try:
        profiler.dump_stats(_state["path"])
    except OSError:
        pass
    profiler.enable()
    _state["due"] = time.monotonic() + 60
