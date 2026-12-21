# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Fast GNU Radio FFT plan creation at receiver start.

GNU Radio (gr-fft fft.cc) locks, re-reads and rewrites its FFTW wisdom file for
every FFT plan it creates. The PFB channelizer creates about 256 plans (its
polyphase filterbank also builds an fft_filter per arm, unused by the
channelizer), and on this Windows PC each small file write + close costs about
4 ms (about 15 ms per plan with the lock), so building the 128-bin channelizer
took about 4 s at every start. The plans themselves come from wisdom in 0.01 ms.

The receiver therefore gives GNU Radio its own cache folder (XDG_CACHE_HOME),
whose wisdom file is made read-only once it holds plans. The per-plan rewrite
then fails at once while the read still supplies the plans (measured: 3.7 s ->
0.2 s for the 128-bin channelizer). GNU Radio logs each failed rewrite, so its
logging is lowered to critical while those plans are made. A size missing from
the frozen file is simply measured once per process (about 13 ms).
"""
import os
import shutil
import stat
from contextlib import contextmanager
from pathlib import Path

WISDOM_NAME = "fftw_wisdom"


def cache_root():
    override = os.environ.get("STD_T98_GR_CACHE")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".cache")
    return Path(base) / "std-t98" / "gnuradio-cache"


def _default_wisdom():
    """GNU Radio's own wisdom file (gr::paths::cache() without XDG_CACHE_HOME), if any."""
    for base in (os.environ.get("APPDATA"), os.path.expanduser("~")):
        if base:
            path = Path(base) / ".cache" / "gnuradio" / WISDOM_NAME
            if path.is_file():
                return path
    return None


def _frozen(path):
    return path.is_file() and not os.access(path, os.W_OK)


def _freeze(path):
    try:
        if path.is_file() and path.stat().st_size > 0:
            path.chmod(stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
    except OSError:
        pass


def prepare():
    """Point GNU Radio at the receiver's cache folder; seed it from GNU Radio's own
    wisdom the first time. Returns the wisdom path."""
    root = cache_root()
    wisdom = root / "gnuradio" / WISDOM_NAME
    try:
        wisdom.parent.mkdir(parents=True, exist_ok=True)
        if not wisdom.exists():
            seed = _default_wisdom()
            if seed is not None:
                shutil.copyfile(seed, wisdom)
                _freeze(wisdom)
    except OSError:
        return None   # leave GNU Radio's default behaviour
    os.environ["XDG_CACHE_HOME"] = str(root)
    return wisdom


@contextmanager
def fast_plans():
    """Create GNU Radio FFT plans inside this block without rewriting the wisdom
    file per plan. The first run without any wisdom writes it normally, then
    freezes it for the next start."""
    wisdom = prepare()
    quiet = wisdom is not None and _frozen(wisdom)
    restore = None
    if quiet:
        try:
            from gnuradio import gr
            logging = gr.logging()
            restore = logging.default_level()
            logging.set_default_level(gr.log_levels.critical)
        except Exception:
            restore = None
    try:
        yield
    finally:
        if restore is not None:
            from gnuradio import gr
            gr.logging().set_default_level(restore)
        if wisdom is not None and not quiet:
            _freeze(wisdom)
