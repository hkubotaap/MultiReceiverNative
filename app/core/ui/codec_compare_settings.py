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
"""Portable preferences for the offline codec comparison window."""
import json
from pathlib import Path

from core.ui.audio_settings import save_atomically

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "config/codec_compare.json"
REPEATS_RANGE = (1, 10)
DEFAULT_REPEATS = 3


class ComparePreferences:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else DEFAULT_PATH
        self.values = self._read()

    def _read(self):
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def checked(self, codec, default):
        choices = self.values.get("codecs", {})
        value = choices.get(codec, default) if isinstance(choices, dict) else default
        return value if isinstance(value, bool) else default

    @property
    def soft_fec(self):
        value = self.values.get("soft_fec", False)
        return value if isinstance(value, bool) else False

    @property
    def match_volume(self):
        value = self.values.get("match_volume", True)
        return value if isinstance(value, bool) else True

    @property
    def repeats(self):
        value = self.values.get("repeats", DEFAULT_REPEATS)
        ok = type(value) is int and REPEATS_RANGE[0] <= value <= REPEATS_RANGE[1]
        return value if ok else DEFAULT_REPEATS

    def update(self, *, codec=None, checked=None, soft_fec=None, match_volume=None, repeats=None):
        # Independent comparison windows may change different checkboxes.
        values = self._read()
        if codec is not None:
            choices = values.get("codecs", {})
            choices = dict(choices) if isinstance(choices, dict) else {}
            choices[codec] = bool(checked)
            values["codecs"] = choices
        if soft_fec is not None:
            values["soft_fec"] = bool(soft_fec)
        if match_volume is not None:
            values["match_volume"] = bool(match_volume)
        if repeats is not None:
            values["repeats"] = int(repeats)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        save_atomically(self.path, json.dumps(values, ensure_ascii=False, indent=2).encode("utf-8"))
        self.values = values
