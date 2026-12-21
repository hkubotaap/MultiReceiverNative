# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RALCWI AI library playback: worker protocol, sessions, VoicePlayback routing, fallback label."""
import base64
import os
import sys
import textwrap

import numpy as np
import pytest

from core.audio import neural_ralcwi as nr
from core.audio.voice_playback import VoicePlayback

FAKE = textwrap.dedent('''
    import base64, json, sys
    sessions = {}
    for line in sys.stdin:
        r = json.loads(line); op = r["op"]
        if op == "capabilities":
            out = {"protocol": "ralcwi-ai-v1"}
        elif op == "shutdown":
            print(json.dumps({"ok": True}), flush=True); break
        elif op == "open":
            if len(sessions) >= 2:
                print(json.dumps({"ok": False, "error": "session limit reached"}), flush=True); continue
            sessions[r["session_id"]] = 0; out = {}
        elif op == "close":
            sessions.pop(r["session_id"]); out = {"pcm_s16le_b64": "", "samples": 0, "actions": [], "metadata": {}}
        elif op == "feed":
            if r["session_id"] not in sessions:
                print(json.dumps({"ok": False, "error": "unknown session"}), flush=True); continue
            sessions[r["session_id"]] += 1
            n = 1 + r.get("missed", 0)
            value = 0 if r["payload_hex"] is None else 100 * sessions[r["session_id"]]
            pcm = bytes(); pcm = (value).to_bytes(2, "little", signed=True) * (640 * n)
            acts = ["CONCEALED"] * (4 * r.get("missed", 0)) + ["RESEARCH_VOICE"] * 4
            out = {"pcm_s16le_b64": base64.b64encode(pcm).decode(), "samples": 640 * n, "actions": acts,
                   "metadata": {"packets": sessions[r["session_id"]], "valid": sessions[r["session_id"]], "lost": 0,
                                "check_failed": 0, "backend": "neural-cpu"}}
        print(json.dumps({"ok": True, **out}), flush=True)
''')


@pytest.fixture
def worker(tmp_path):
    script = tmp_path / "fake_stdio.py"
    script.write_text(FAKE, encoding="utf-8")
    w = nr.Worker(command=[sys.executable], root=tmp_path, arguments=[str(script)])
    yield w
    w.close()


def test_call_feeds_36_bytes_and_returns_640_samples(worker):
    call = nr.NeuralRalcwi(worker=worker)
    first = call.feed(bytes(36), missed=3)          # VoicePlayback inserts the first gap itself
    second = call.feed(bytes(36), missed=1)         # later gaps belong to the decoder
    assert len(first) == 640 and first[0] == 100
    assert len(second) == 1280 and second[-1] == 200
    meta = call.metadata
    assert meta["packets"] == 2 and meta["voiced_subframes"] == 8 and meta["label"] == nr.LABEL
    with pytest.raises(ValueError):
        call.feed(bytes(35))
    call.close()


def test_sessions_are_released_so_the_limit_is_never_reached(worker):
    for _ in range(5):                              # fake worker allows only 2 at a time
        nr.NeuralRalcwi(worker=worker).close()
    a, b = nr.NeuralRalcwi(worker=worker), nr.NeuralRalcwi(worker=worker)
    with pytest.raises(ValueError, match="limit"):
        nr.NeuralRalcwi(worker=worker)
    a.close(); b.close()


def test_voice_playback_uses_ralcwi_ai_only_when_asked(monkeypatch, worker):
    monkeypatch.setattr(nr, "shared_worker", lambda: worker)
    assert isinstance(VoicePlayback._new_ralcwi({"ralcwi_ai": True}), nr.NeuralRalcwi)
    assert not isinstance(VoicePlayback._new_ralcwi({}), nr.NeuralRalcwi)   # live receiver audio unchanged
    playback = VoicePlayback()
    playback.ralcwi = nr.NeuralRalcwi(worker=worker)
    session = playback.ralcwi.session
    playback._drop_ralcwi()
    assert playback.ralcwi is None
    with pytest.raises(ValueError):                 # its session was closed in the worker
        worker.request(dict(op="feed", session_id=session, payload_hex="00" * 36))


def test_missing_project_falls_back_to_the_test_synthesis(monkeypatch, tmp_path):
    monkeypatch.setenv("RALCWI_AI_ROOT", str(tmp_path / "nowhere"))
    monkeypatch.setattr(nr, "_available", (None, None))
    usable, problem = nr.available()
    assert not usable and "RALCWI_AI" in problem
    assert nr.library_options({"x": 1}) == {"x": 1, "ralcwi_ai": False}
    assert "RALCWI AI利用不可" in nr.library_label()


def test_receiver_correction_repairs_a_packet_before_the_network(worker, monkeypatch):
    from core.audio.independent_ralcwi import _table
    model = _table({}).model
    good = model.quiet_payload                      # passes every check
    bits = model.bits(good).copy()
    covered = np.flatnonzero(np.asarray(model.matrix).any(0))
    bits[covered[[3, 77]]] ^= 1                     # two errors on checked bits
    damaged = np.packbits(bits.astype(np.uint8)).tobytes()
    sent = []
    original = worker.request
    monkeypatch.setattr(worker, "request", lambda value, **kw: sent.append(value.get("payload_hex")) or original(value, **kw))
    call = nr.NeuralRalcwi(worker=worker)           # ralcwi_fec defaults to on
    call.feed(damaged)
    assert sent[-1] == good.hex()
    assert call.metadata["corrected"] == 1 and call.metadata["corrected_bits"] == 2
    off = nr.NeuralRalcwi({"ralcwi_fec": False}, worker=worker)
    off.feed(damaged)
    assert sent[-1] == damaged.hex() and off.metadata["receiver_fec"] is False
    call.close(); off.close()


def test_live_audio_uses_ralcwi_ai_only_once_its_worker_runs(monkeypatch):
    from core.audio import independent_ralcwi
    from core.audio.voice_playback import VoicePlayback
    monkeypatch.setenv("DCR_RALCWI_AI_LIVE", "1")
    monkeypatch.setattr(nr, "available", lambda: (True, None))
    monkeypatch.setattr(nr, "live_worker_ready", lambda: False)
    assert isinstance(VoicePlayback._new_ralcwi({}), independent_ralcwi.IndependentRalcwi)
    monkeypatch.setattr(nr, "live_worker_ready", lambda: True)
    monkeypatch.setattr(nr, "NeuralRalcwi", lambda options: ("neural", options))
    assert VoicePlayback._new_ralcwi({})[0] == "neural"
    assert isinstance(VoicePlayback._new_ralcwi({"ralcwi_ai_live": False}), independent_ralcwi.IndependentRalcwi)
    monkeypatch.setenv("DCR_RALCWI_AI_LIVE", "0")
    assert isinstance(VoicePlayback._new_ralcwi({}), independent_ralcwi.IndependentRalcwi)


def test_the_v6_weights_are_the_decoder_checkpoint(monkeypatch, tmp_path):
    monkeypatch.delenv("RALCWI_AI_CHECKPOINT", raising=False)
    monkeypatch.setenv("RALCWI_AI_ROOT", str(tmp_path))
    assert nr.checkpoint_path() == tmp_path / "tmp/wave_release_ja_v6/decoder.pt"
    (tmp_path / "tmp/wave_release_ja_v6").mkdir(parents=True)
    (tmp_path / "tmp/wave_release_ja_v6/decoder.pt").write_bytes(b"x")
    assert nr.checkpoint_path() == tmp_path / "tmp/wave_release_ja_v6/decoder.pt"
    monkeypatch.setattr(nr, "DISTRIBUTION", tmp_path)
    assert nr.bundle_files() == [tmp_path / "tmp/wave_release_ja_v6/decoder.pt"]


def test_comparison_codebook_row_stays_codebook_while_the_worker_runs(monkeypatch):
    from core.audio import independent_ralcwi
    from core.audio.voice_playback import VoicePlayback
    monkeypatch.setenv("DCR_RALCWI_AI_LIVE", "1")
    monkeypatch.setattr(nr, "available", lambda: (True, None))
    monkeypatch.setattr(nr, "live_worker_ready", lambda: True)
    monkeypatch.setattr(nr, "NeuralRalcwi", lambda options: ("neural", options))
    assert isinstance(VoicePlayback._new_ralcwi({"ralcwi_ai": False}), independent_ralcwi.IndependentRalcwi)


def test_default_playback_uses_neural_vocoder_v6(monkeypatch):
    """Recorded-WAV playback defaults to the neural vocoder v6 (tmp/wave_release_ja_v6) when it is usable."""
    monkeypatch.delenv("DCR_RALCWI_AI", raising=False)
    monkeypatch.delenv("DCR_RALCWI_AI_LIVE", raising=False)
    monkeypatch.setattr(nr, "checkpoint_path", lambda: nr.project_root() / "tmp/wave_release_ja_v6/decoder.pt")
    monkeypatch.setattr(nr, "available", lambda: (True, None))
    assert nr.library_options({})["ralcwi_ai"] is True
    assert nr.live_enabled({}) is True
    assert nr.CHECKPOINTS == ("tmp/wave_release_ja_v6/decoder.pt",)
    assert nr.LABEL.startswith("ニューラルボコーダv6")
