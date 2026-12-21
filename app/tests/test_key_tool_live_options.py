# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Listening tool: re-render with the live options and the blind A/B test."""
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

pytest.importorskip("key_tool")

APP = Path(__file__).resolve().parents[1]
SCRIPT = r'''
import json, random
import numpy as np
import key_tool
tool = key_tool.KeyTool()
tool.withdraw()
tool.update()
def children(widget):
    for child in widget.winfo_children():
        yield child
        yield from children(child)
volume_labels = [w.cget("text") for w in children(tool) if w.winfo_class() in ("Checkbutton", "TCheckbutton")]
result = {"live": tool.livevar.get(), "opts": sorted(tool.live_opt_vars),
          "crc_state": str(tool.crccb.cget("state")),
          "mute_state_raw": str(tool.live_mutecb.cget("state")),
          "receiver_mute": tool.live_mutevar.get()}
result["fixed_volume_label"] = any("音量自動調整" in text for text in volume_labels)
result["following_volume_default"] = tool.followvar.get()
tool.followvar.set(True); tool._volume_changed()
result["following_bypasses_receiver_agc"] = not tool._live_options()["speaker_agc"]
tool.normvar.set(False); tool._volume_changed()
result["following_disabled_without_auto"] = str(tool.followcb.cget("state")) == "disabled"
tool.followvar.set(False); tool.normvar.set(True); tool._volume_changed()
tool.livevar.set(True); tool._sync_live_widgets()
result["crc_state_live"] = str(tool.crccb.cget("state"))
result["mute_state_live"] = str(tool.live_mutecb.cget("state"))
options = tool._live_options()
result["option_values"] = {k: options[k] for k in tool.live_opt_vars}
result["listen_preserve_audio"] = options["listen_preserve_audio"]
tool.live_mutevar.set(True)
result["receiver_mode_restored"] = not tool._live_options()["listen_preserve_audio"]
rng = np.random.default_rng(1)
tool.frames = [[bytes(rng.integers(0, 256, 9, dtype=np.uint8)) for _ in range(4)] for _ in range(20)]
tool.secret = False
tool.curpath = None
played = []
tool._play_plain = lambda pcm, rate: played.append((len(pcm), rate))
dialog = key_tool.BlindCompare(tool)
dialog.withdraw()
dialog.optvar.set("高品質変換")
versions = {s: key_tool.live_render(tool.frames, None, 0, {**options, "hq_resampler": s == "on"}, False)[1]
            for s in ("on", "off")}
random.seed(3)
dialog._ready(versions, 6)
dialog._play("A"); dialog._play("B")
for _ in range(6):                  # always pick whichever is "on"
    dialog._choose("A" if dialog._state("A") == "on" else "B")
result["played"] = played
result["choices"] = dialog.choices
result["text"] = dialog.result.cget("text")
same = {s: versions["off"] for s in ("on", "off")}
dialog._ready(same, 6)
result["same_text"] = dialog.result.cget("text")
dialog.destroy()
tool._cfg["unrelated_setting"] = "preserved"
tool.followvar.set(True)
tool._on_close()
with open(key_tool.CONFIG_PATH, encoding="utf-8") as stream:
    saved = json.load(stream)
result["following_saved"] = saved["volume_follow"]
result["existing_settings_preserved"] = saved["unrelated_setting"] == "preserved"
print("RESULT" + json.dumps(result, ensure_ascii=False))
'''


def test_live_mode_widgets_and_blind_compare(tmp_path):
    env = dict(os.environ, STD_T98_DATA_DIR=str(tmp_path), PYTHONIOENCODING="utf-8",
               PYTHONPATH=os.pathsep.join([str(APP), os.environ.get("PYTHONPATH", "")]))
    done = subprocess.run([sys.executable, "-B", "-c", SCRIPT], cwd=APP, env=env,
                          capture_output=True, text=True, timeout=180, encoding="utf-8")
    line = next((l for l in done.stdout.splitlines() if l.startswith("RESULT")), None)
    assert line, done.stdout + done.stderr
    result = json.loads(line[len("RESULT"):])
    assert result["live"] is False                                  # off until the user turns it on
    assert result["fixed_volume_label"] and not result["following_volume_default"]
    assert result["following_bypasses_receiver_agc"] and result["following_disabled_without_auto"]
    assert result["following_saved"] and result["existing_settings_preserved"]
    assert result["opts"] == sorted(["hq_resampler", "soft_voice_fec", "pitch_plc", "flywheel_recovery", "ambe_high_band_shelf",
                                     "ai_denoise"])
    assert result["crc_state"] == "readonly" and result["crc_state_live"] == "disabled"
    assert result["mute_state_raw"] == "disabled" and result["mute_state_live"] == "normal"
    assert not result["receiver_mute"] and result["listen_preserve_audio"] and result["receiver_mode_restored"]
    assert result["option_values"] == {name: name != "ai_denoise" for name in result["opts"]}   # AI雑音除去は試験中で既定オフ
    assert result["played"] == [[20 * 640 * 6, 48000]] * 2
    assert result["choices"] == [True] * 6
    assert "6/6" in result["text"] and "偶然ではなく" in result["text"]
    assert "音が変わりません" in result["same_text"]


def test_binomial_tail():
    import key_tool
    assert key_tool.binomial_tail(0, 10) == 1.0
    assert abs(key_tool.binomial_tail(10, 10) - 1 / 1024) < 1e-12
    assert abs(key_tool.binomial_tail(8, 10) - 56 / 1024) < 1e-12   # 8/10 is not yet p<0.05
