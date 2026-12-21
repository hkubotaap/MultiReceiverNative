# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Keep preview artifacts away from receiver source and recording libraries."""
from pathlib import Path


def new_output_directory(path):
    path = Path(path).resolve()
    root = Path(__file__).resolve().parents[3]
    for protected in (root/"app", root/"data"):
        if path == protected or protected in path.parents:
            raise ValueError("Research output must stay outside receiver source and recording libraries")
    path.mkdir(parents=True, exist_ok=False)
    return path
