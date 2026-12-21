# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The receive path's per-frame work in C (package 5; native_ui/src/receive_core_py.c).

Installed under app/core/native as receive_core_<hash>.pyd with receive_core.json naming it. The modules it
serves keep their Python code as the reference for a distribution without it.
T98_RECEIVE_REFERENCE=1 selects the reference code (comparisons and benchmarks).
"""
from functools import lru_cache

from core.native_settings import load_installed


@lru_cache(maxsize=1)
def library():
    """The loaded module, or None."""
    return load_installed('receive_core.json', '_receive_core', 'T98_RECEIVE_REFERENCE')
