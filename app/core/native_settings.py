# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The settings and key persistence library in C (native_ui/src/settings_store_py.c, key_store.c).

The build installs it under app/core/native as settings_store_<hash>.pyd with settings_store.json naming
it (native_ui/cmake/deploy_hashed.cmake). The modules it serves (core.crypto.secret_key, ...) use it by
default and keep their Python code as the reference for a distribution without it.
T98_SETTINGS_REFERENCE=1 selects the reference code (comparisons and benchmarks).
"""
from functools import lru_cache
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys

ABI = 1


def load_installed(manifest_name, module_name, reference_variable, abi=ABI):
    """A stable-ABI module installed under app/core/native by deploy_hashed.cmake, hash-checked against its
    manifest; None when not Windows CPython, not built, or the reference requested via the variable."""
    folder = Path(__file__).with_name('native')
    manifest = folder / manifest_name
    if (os.environ.get(reference_variable) == '1' or os.name != 'nt'
            or sys.implementation.name != 'cpython' or not manifest.is_file()):
        return None
    data = json.loads(manifest.read_text(encoding='utf-8'))
    name = data['library']
    if data.get('abi') != abi or Path(name).name != name or Path(name).suffix.lower() != '.pyd':
        raise ValueError(f'Invalid native manifest {manifest_name}')
    path = folder / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != data['sha256']:
        raise ValueError(f'Native library hash mismatch: {name}')
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if module.abi() != abi:
        raise ValueError(f'Unsupported native ABI: {name}')
    return module


@lru_cache(maxsize=1)
def library():
    """The loaded module, or None (not Windows CPython, not built, or the reference requested)."""
    return load_installed('settings_store.json', '_settings_store', 'T98_SETTINGS_REFERENCE')
