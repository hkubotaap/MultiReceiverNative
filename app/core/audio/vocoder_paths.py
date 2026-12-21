# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Identical in-project vocoder paths for development and installed copies."""
import os
from pathlib import Path

DISTRIBUTION = Path(__file__).resolve().parents[3]


def project_root(name, environment, legacy_name):
    override = os.environ.get(environment)
    if override:
        return Path(override).resolve()
    bundled = DISTRIBUTION / 'vocoders' / name
    return (bundled if bundled.is_dir() else DISTRIBUTION.parent / legacy_name).resolve()


def bundled_python():
    candidate = DISTRIBUTION / 'python' / 'python.exe'
    return candidate if candidate.is_file() else None
