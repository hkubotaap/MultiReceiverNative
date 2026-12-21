# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""利用監視ログの開始時刻: 速い読み取りが time.strptime と同じ値・同じ失敗になること。"""
import time

import pytest

from app.usage_monitor import LOG_STAMP_FORMAT, parse_log_stamp


@pytest.mark.parametrize("text", [
    "2026-10-12 01:02:03", "2026-01-01 00:00:00", "2026-12-31 23:59:59", "2024-02-29 12:00:00",
    "2026-10-12 23:59:60", "2026-1-2 3:04:05", "2026-10-12  01:02:03",
    "2026-02-30 00:00:00", "2026-13-01 00:00:00", "2026-10-12 24:00:00", "2026-10-12T01:02:03",
    "+026-10-12 01:02:03", "2026-10-12 01:02:0x", "２０２６-10-12 01:02:03", "", "x",
])
def test_same_result_as_strptime(text):
    try:
        expected = time.mktime(time.strptime(text, LOG_STAMP_FORMAT))
    except ValueError:
        with pytest.raises(ValueError):
            parse_log_stamp(text)
    else:
        assert parse_log_stamp(text) == expected
