# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""補助解析のRALCWIデコーダ比較: same recording through the codebook and the neural decoder."""
import json
import time

import numpy as np
import pytest

from core.analysis import ralcwi_comparison as rc
from core.audio import neural_ralcwi as nr


def fake_render(path, cancelled=lambda: False, options=None, *, trial_key=None):
    neural = (options or {}).get("ralcwi_ai")
    pcm = np.full(640 * 3, (500 if (options or {}).get("ralcwi_lut") else 1000) if neural else 2000, np.int16)
    actions = ["RESEARCH_VOICE"] * (4 if neural else 8) + ["CONCEALED"] * (8 if neural else 4)
    return pcm, {"packets": 3, "valid": 1 if neural else 2, "concealed": 2 if neural else 1, "voiced_subframes": 0,
                 "subframe_actions": actions, "label": nr.LABEL if neural else "試験合成"}


@pytest.fixture
def recording(tmp_path, monkeypatch):
    path = tmp_path / "20261106_120000_000000_ch42_351287500_aaaaaaaaaaaa_ralcwi.t98raw"
    path.write_bytes(b"T98" + bytes(100))
    monkeypatch.setattr("core.audio.ralcwi_receiver.render_recording", fake_render)
    monkeypatch.setattr(nr, "available", lambda: (True, None))
    monkeypatch.setattr(nr, "variant_available", lambda variant: (True, None))
    monkeypatch.setattr(nr, "status", lambda: (None, {"decoder": "ralcwi_ai"}))
    monkeypatch.setattr(nr, "shared_worker", lambda: None)
    return path


def test_both_decoders_run_the_same_recording(recording, tmp_path):
    result = rc.compare(recording, ["codebook_slots", "neural_v6"], {"ralcwi_fec": True})
    rows = {row["id"]: row for row in result["codecs"]}
    assert rows["codebook_slots"]["counts"]["valid"] == 2 and rows["neural_v6"]["counts"]["valid"] == 1
    assert rows["neural_v6"]["actions"]["RESEARCH_VOICE"] == 4 and rows["neural_v6"]["provenance"] == {"decoder": "ralcwi_ai"}
    assert result["summary"]["packets"] == 3 and result["summary"]["duration_seconds"] == pytest.approx(.24)
    saved = rc.export_comparison(result, tmp_path / "out")
    report = json.loads(saved.read_text(encoding="utf-8"))
    assert [row["wav"] for row in report["codecs"]] == ["codebook_slots.wav", "neural_v6.wav"]
    assert (tmp_path / "out/neural_v6.wav").stat().st_size > 44


def test_only_the_remaining_decoders_are_offered(recording):
    assert [d.id for d in rc.DECODERS] == ["codebook_slots", "codebook_radio", "neural_v6", "neural_v5b", "neural_v5c", "neural_v5d", "neural_v5e", "neural_v5f", "neural_v5g", "neural_v5h", "neural_v5i"]
    assert rc.decoder_status() == [("codebook_slots", True, None), ("codebook_radio", True, None), ("neural_v6", True, None), ("neural_v5b", True, None), ("neural_v5c", True, None), ("neural_v5d", True, None), ("neural_v5e", True, None), ("neural_v5f", True, None), ("neural_v5g", True, None), ("neural_v5h", True, None), ("neural_v5i", True, None)]
    for removed in ("codebook", "neural", "neural_v3", "neural_v4", "neural_v5", "cd_lut", "legacy_codebook"):
        with pytest.raises(ValueError):
            rc.decoder_options(removed)
        with pytest.raises(ValueError):
            rc.compare(recording, [removed])


def test_slot_rules_row_asks_the_codebook_decoder_for_the_radio_slot_rules(recording, monkeypatch):
    seen = []

    def render(path, cancelled, options, *, trial_key):
        seen.append(options)
        return fake_render(path, cancelled, options)

    monkeypatch.setattr("core.audio.ralcwi_receiver.render_recording", render)
    result = rc.compare(recording, ["codebook_slots"])
    assert [row["id"] for row in result["codecs"]] == ["codebook_slots"]
    assert seen[0]["ralcwi_slot_rules"] is True
    assert seen[0]["ralcwi_ai"] is False and "ralcwi_model_path" not in seen[0]


def test_trial_key_is_used_in_comparison(recording, monkeypatch):
    seen = []

    def render(path, cancelled, options, *, trial_key):
        seen.append((trial_key, options["ralcwi_model_path"]))
        return fake_render(path, cancelled, options)

    monkeypatch.setattr("core.audio.ralcwi_receiver.render_recording", render)
    result = rc.compare(recording, ["codebook_radio"], trial_key=2)
    assert seen == [(2, "app/vendor/ralcwi_v5L/ralcwi_radio_scan_a_20261119.npz")]
    assert result["summary"]["trial_key"] == 2 and result["summary"]["reference_key"] == 1


def test_neural_v6_row_selects_its_own_decoder(recording):
    assert rc.decoder_options("neural_v6") == dict(ralcwi_ai=True)
    assert rc.decoder_options("neural_v5b") == dict(ralcwi_ai=True, ralcwi_ai_variant="v5b")
    assert rc.decoder_options("neural_v5c") == dict(ralcwi_ai=True, ralcwi_ai_variant="v5c")
    assert rc.decoder_options("neural_v5d") == dict(ralcwi_ai=True, ralcwi_ai_variant="v5d")
    assert rc.decoder_options("neural_v5e") == dict(ralcwi_ai=True, ralcwi_ai_variant="v5e")
    assert rc.decoder_options("neural_v5f") == dict(ralcwi_ai=True, ralcwi_ai_variant="v5f")
    assert rc.decoder_options("neural_v5g") == dict(ralcwi_ai=True, ralcwi_ai_variant="v5g")
    assert rc.decoder_options("neural_v5h") == dict(ralcwi_ai=True, ralcwi_ai_variant="v5h")
    assert rc.decoder_options("neural_v5i") == dict(ralcwi_ai=True, ralcwi_ai_variant="v5i")


def test_unavailable_neural_v6_is_reported_not_raised(recording, monkeypatch):
    monkeypatch.setattr(nr, "available", lambda: (False, "v6の重みがありません"))
    rows = {row["id"]: row for row in rc.compare(recording, ["codebook_slots", "neural_v6"])["codecs"]}
    assert "pcm" in rows["codebook_slots"] and "v6" in rows["neural_v6"]["error"]


def test_window_shows_rows_and_plays_at_the_audition_volume(tk_root, recording):
    from ralcwi_compare_window import RalcwiCompareWindow
    from test_codec_compare_window import VolumePlayer
    window = RalcwiCompareWindow(tk_root, str(recording), player_factory=VolumePlayer)
    window.withdraw()
    try:
        for name, var in window.decoder_vars.items():
            var.set(name in ("codebook_slots", "codebook_radio"))
        window._request()
        deadline = time.monotonic() + 5
        while window._result is None and time.monotonic() < deadline:
            window.update()
            time.sleep(.01)
        assert window.table.get_children() == ("codebook_slots", "codebook_radio")
        window.volume_var.set(300)
        window._play()
        assert window._player.playing and window._player.volume == 3.0
        assert window.listening_button.instate(["!disabled"])
    finally:
        window.destroy()


def test_radio_table_row_uses_the_measured_table_with_the_slot_rules(recording, monkeypatch):
    seen = []

    def render(path, cancelled, options, *, trial_key):
        seen.append(options)
        return fake_render(path, cancelled, options)

    monkeypatch.setattr("core.audio.ralcwi_receiver.render_recording", render)
    rc.compare(recording, ["codebook_radio"])
    assert seen[0]["ralcwi_slot_rules"] is True and seen[0]["ralcwi_ai"] is False
    assert seen[0]["ralcwi_model_path"].endswith("ralcwi_radio_scan_a_20261119.npz")
    from pathlib import Path
    assert (Path(__file__).resolve().parents[1].parent/seen[0]["ralcwi_model_path"]).is_file()
