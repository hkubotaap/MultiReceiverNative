# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Recording discovery uses verified GNSS messages and excludes voice/no-fix data."""
import json
import subprocess

import pytest
from test_keytool_gps_native import EXE, GGA, nmea, write_recording, patch_rows, nav_pvt

pytestmark = pytest.mark.skipif(not EXE.exists(), reason="keytool_anatomy is not built")


def index(raw, edu, **filters):
    request = dict(raw=str(raw), edu=str(edu), indices=[], gps_index=True, **filters)
    result = subprocess.run([str(EXE)], input=json.dumps(request).encode(), capture_output=True, timeout=30)
    return json.loads(result.stdout)


@pytest.mark.parametrize("mode,expected", [(0, True), (1, False), (2, False)])
def test_non_gps_data_is_only_a_data_candidate(tmp_path, mode, expected):
    raw, edu = write_recording(tmp_path, b"ordinary payload" * 5)
    assert index(raw, edu, mode=mode)["matches"] is expected


def test_voice_is_excluded(tmp_path):
    raw, edu = write_recording(tmp_path, nmea(GGA), mode=3)
    assert not index(raw, edu, mode=0)["matches"]


def test_verified_position_and_protocol_filters(tmp_path):
    raw, edu = write_recording(tmp_path, nmea(GGA), name="20261216_ch13")
    result = index(raw, edu, mode=2, protocol="NMEA", query="20261216 CH13")
    assert result["matches"]
    assert result["gps_index"]["positions"] == 1
    assert result["gps_index"]["frame"] == 0
    assert not index(raw, edu, protocol="UBX")["matches"]
    assert not index(raw, edu, query="20261216 ch99")["matches"]


def test_bad_checksum_is_not_a_gps_match(tmp_path):
    stream = bytearray(nmea(GGA))
    stream[8] ^= 1
    raw, edu = write_recording(tmp_path, bytes(stream))
    assert not index(raw, edu)["matches"]


def test_no_fix_is_a_message_but_not_a_position(tmp_path):
    raw, edu = write_recording(tmp_path, nmea(GGA.replace(",4,12,", ",0,12,")))
    assert index(raw, edu, mode=1)["matches"]
    assert not index(raw, edu, mode=2)["matches"]


def test_alias_search_uses_recorded_csm(tmp_path):
    raw, edu = write_recording(tmp_path, nmea(GGA))
    patch_rows(edu, lambda i, row: row.update(csm="200000001"))
    assert index(raw, edu, query="検証局 NMEA", aliases={"200000001": "GPS検証局"})["matches"]
    assert not index(raw, edu, query="他の局", aliases={"200000001": "GPS検証局"})["matches"]


def test_position_filter_applies_to_the_selected_protocol(tmp_path):
    raw, edu = write_recording(tmp_path, nmea(GGA) + nav_pvt(fix=0))
    assert index(raw, edu, mode=1, protocol="UBX")["matches"]
    assert not index(raw, edu, mode=2, protocol="UBX")["matches"]
    assert index(raw, edu, mode=2, protocol="NMEA")["matches"]
