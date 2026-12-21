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
"""One channel-history column (slot, label, frequency) without Qt: the usage monitor and the
native controller use it as well as the Qt waterfall."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Column:
    channel_id: int
    number: int
    group: str = "CH"
    frequency_hz: float | None = None

    @property
    def label(self):
        return f"{self.group} CH{self.number:02d}" if self.group != "CH" else f"CH {self.number:02d}"
