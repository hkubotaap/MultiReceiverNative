# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's recording kind (音声 / データ / 制御 / 不明): the "kind" field the list's filter and column use, from the traffic and voice slots of a recording's edu rows.
C++ only: the Python key_tool has no such field, so the expectation is computed here from the jsonl rows."""
import json
from pathlib import Path
import random
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_keytool_browser_native as browser  # noqa: E402
import test_keytool_filters_native as base  # noqa: E402

pytestmark = pytest.mark.skipif(browser.EXE is None, reason="keytool_browser.exe is not built")


def expected_kind(edu_path):
    if not edu_path.is_file():
        return "不明"
    total = traffic = voice = 0
    for line in edu_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("type") == "header":
            continue
        total += 1
        if row.get("F") == 1 and (row.get("rich") or {}).get("parityOK"):
            traffic += 1
            if (row.get("rich") or {}).get("M") in (1, 2, 3):
                voice += 1
    if total == 0:
        return "不明"
    if traffic == 0:
        return "制御"
    return "データ" if voice * 5 < traffic else "音声"


def test_the_kind_values_and_filter(tmp_path):
    raws = base.build(tmp_path, random.Random(12))
    edu_of = {r: next((e for e in (tmp_path / "edu").rglob(Path(r).stem + ".jsonl")), tmp_path / "missing") for r in raws}
    frame = lambda mode, parity: json.dumps({"type": "frame", "F": 1, "seq": 1, "missed": 0, "rich": {"F": 1, "parityOK": parity, "M": mode}, "sacch": {"crcOK": True, "msgType": 2}})
    # a data call (few voice slots), a control-only recording (no traffic slot) and a voice call, written over the tree's own logs
    for path, rows in ((raws[0], [frame(0, True)] * 9 + [frame(1, True)]), (raws[1], [frame(0, False)] * 6), (raws[2], [frame(3, True)] * 3 + [frame(0, True)])):
        edu_of[path].write_text("\n".join(rows) + "\n", encoding="utf-8")
    want = {r: expected_kind(edu_of[r]) for r in raws}
    assert {"データ", "制御", "音声"} <= set(want.values())
    got = browser.run(dict(data=str(tmp_path), query={}, values=["kind"]))["values"]["kind"]
    counts = {e[0]: e[2] for e in got}
    assert counts == {k: list(want.values()).count(k) for k in set(want.values())}
    assert all(e[1] == e[0] for e in got)
    for kind in set(want.values()):
        query = {"filters": {"kind": {"mode": "inc", "values": [kind]}}}
        rows = browser.run(dict(data=str(tmp_path), query=query))["rows"]
        assert sorted(r["path"] for r in rows) == sorted(r for r in raws if want[r] == kind), kind
