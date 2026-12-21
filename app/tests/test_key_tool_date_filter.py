# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Listening tool: starts on today's date; the 解除 button keeps the date filter."""
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytest.importorskip("key_tool")

APP = Path(__file__).resolve().parents[1]
SCRIPT = r'''
import json, sys
import key_tool
tool = key_tool.KeyTool()
tool.withdraw()
tool.update()
result = {"start": sorted(tool._filters.get("date", ("", []))[1]),
          "start_other": sorted(k for k in tool._filters if k != "date"),
          "shown": tool.datevar.get(), "choices": list(tool.datecb["values"])}
tool._filters["freq"] = ("inc", {351200000})
tool.clear_filters_btn.invoke()
result["after_button"] = {k: sorted(v[1]) for k, v in tool._filters.items()}
result["shown_after_button"] = tool.datevar.get()
tool._clear_filters()                       # right-click "絞り込み解除 (全表示)"
result["after_full_clear"] = sorted(tool._filters)
result["shown_after_full_clear"] = tool.datevar.get()
tool.destroy()
print("RESULT" + json.dumps(result))
'''


def test_starts_on_today_and_clear_button_keeps_date(tmp_path):
    import key_tool
    today = datetime.date.today().strftime("%Y%m%d")
    (tmp_path / "raw" / "2026-01-01").mkdir(parents=True)
    # The previous session ended on another date with a frequency filter.
    saved = key_tool.serialize_filters({"date": ("inc", {"20260101"}), "freq": ("inc", {351275000})}, None)
    (tmp_path / "key_tool_config.json").write_text(json.dumps(saved), encoding="utf-8")
    env = dict(os.environ, STD_T98_DATA_DIR=str(tmp_path))
    done = subprocess.run([sys.executable, "-B", "-c", SCRIPT], cwd=APP, env=env,
                          capture_output=True, text=True, timeout=120)
    line = next((l for l in done.stdout.splitlines() if l.startswith("RESULT")), None)
    assert line, done.stdout + done.stderr
    result = json.loads(line[len("RESULT"):])
    shown_today = f"{today[:4]}-{today[4:6]}-{today[6:]}"
    assert result["start"] == [today]                      # not the saved 2026-01-01
    assert result["start_other"] == ["freq"]               # other saved filters still restored
    assert result["shown"] == shown_today
    assert shown_today in result["choices"]                # listed before any recording exists
    assert "2026-01-01" in result["choices"]
    assert result["after_button"] == {"date": [today]}     # 解除: frequency gone, date kept
    assert result["shown_after_button"] == shown_today
    assert result["after_full_clear"] == []                # 全表示 still clears everything
    assert result["shown_after_full_clear"] == "全日"
