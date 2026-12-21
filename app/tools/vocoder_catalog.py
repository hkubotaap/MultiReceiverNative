# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Print the playback engine catalog of core/audio/vocoders.py as one JSON line: {"catalog": {...}, "error": null}.

The C++ controller runs this once at start (and for 再確認): the engines' availability comes from the analysis modules
(model files and their hashes), which only Python can read.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    from core.audio import vocoders
    try:
        result = {"catalog": vocoders.catalog(), "error": None}
    except Exception as exc:   # the same fallback as catalog_snapshot: the entries, unavailable
        result = {"catalog": vocoders._pending_catalog(), "error": str(exc)}
    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
