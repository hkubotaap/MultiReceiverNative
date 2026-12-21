# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's keytool_csm.exe (keytool/call_csm.cpp) against core.analysis.call_csm on the real edu files."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "keytool_csm.exe", NATIVE / "build" / "keytool_csm.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="keytool_csm.exe is not built")
sys.path.insert(0, str(APP))

from core.analysis.call_csm import csm_segments, describe, describe_suspected, suspected_switches  # noqa: E402
from core.audio.offline_render import load_edu_rows  # noqa: E402


def edu_files(limit):
    files = sorted((APP.parent / "data" / "edu").glob("2026-12-1*/*.jsonl*"), reverse=True)
    if not files:
        files = sorted((APP.parent / "data" / "edu").glob("*/*"), reverse=True)
    return files[:limit]


def compare(edu, aliases):
    done = subprocess.run([str(EXE)], input=json.dumps(dict(edu=str(edu), aliases=aliases)).encode("utf-8"), capture_output=True, timeout=60)
    got = json.loads(done.stdout.decode("utf-8"))
    rows = load_edu_rows(str(edu))
    if rows is None:
        assert not got["ok"]
        return 0
    segments = csm_segments(rows)
    suspects = suspected_switches(rows, segments)
    assert got["ok"], got
    assert got["segments"] == [[s.csm, s.start, s.end] for s in segments], edu
    assert got["suspects"] == suspects, edu
    assert got["describe"] == describe(segments, aliases), edu
    assert got["describe_suspected"] == describe_suspected(suspects), edu
    return len(segments)


def test_recordings_with_station_changes_and_suspected_switches():
    base = APP.parent / "data" / "edu" / "2026-12-12"
    names = ["20261212_172233_048243_ch35_351243750_fa481af62908.jsonl", "20261212_115110_062914_ch78_351512500_d9f647da669b.jsonl",
             "20261212_212948_843092_ch49_351331250_5298c157cb42.jsonl", "20261212_212457_071327_ch36_351250000_820480d0433c.jsonl"]
    found = [base / n for n in names if (base / n).is_file()]
    if not found:
        pytest.skip("the recordings with station changes are not in data/edu")
    for edu in found:
        compare(edu, {})


def test_real_edu_files_have_the_same_station_changes():
    files = edu_files(400)
    assert files, "no edu files"
    switched = 0
    for edu in files:
        switched += compare(edu, {}) > 1
    print("files", len(files), "with several stations", switched)


def test_aliases_are_named_in_the_description():
    known = APP.parent / "data" / "edu" / "2026-12-12" / "20261212_172233_048243_ch35_351243750_fa481af62908.jsonl"
    for edu in ([known] if known.is_file() else []) + edu_files(400):
        rows = load_edu_rows(str(edu))
        segments = csm_segments(rows) if rows else []
        if len({s.csm for s in segments}) > 1:
            compare(edu, {segments[0].csm: "テスト局"})
            return
    pytest.skip("no recording with several stations")
