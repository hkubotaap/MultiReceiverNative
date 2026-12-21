# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Optional C metadata JSON reader/writer with standard JSON reference behavior."""
from functools import lru_cache
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys


@lru_cache(maxsize=1)
def library():
    folder = Path(__file__).with_name("native")
    manifest = folder / "receiver_json.json"
    if os.name != "nt" or sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 12) or not manifest.is_file():
        return None
    data = json.loads(manifest.read_text(encoding="utf-8"))
    name = data["library"]
    if data.get("abi") != 1 or Path(name).name != name or Path(name).suffix.lower() != ".pyd":
        raise ValueError("Invalid native JSON manifest")
    path = folder / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != data["sha256"]:
        raise ValueError("Native JSON hash mismatch")
    spec = importlib.util.spec_from_file_location("_receiver_json", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if module.abi() != 1:
        raise ValueError("Unsupported native JSON ABI")
    return module


def loads(source, *, native=True):
    module = library() if native and type(source) is str else None
    if module is not None:
        try:
            payload = source.encode("utf-8")
        except UnicodeEncodeError:
            return json.loads(source)
        try:
            return module.loads(payload)
        except (ValueError, RecursionError):
            # Preserve JSONDecodeError positions and valid deep/large inputs.
            pass
    return json.loads(source)


def dumps(value, *, native=True):
    """Match json.dumps(value, ensure_ascii=False), including reference errors."""
    module = library() if native else None
    if module is not None and hasattr(module, "dumps"):
        try:
            result = module.dumps(value)
        except (ValueError, RecursionError):
            pass
        else:
            if result is not NotImplemented:
                return result
    return json.dumps(value, ensure_ascii=False)
