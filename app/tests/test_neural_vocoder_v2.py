# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Neural vocoder v2 as a comparison-only codec: availability, registration, worker protocol, real model."""
import os
import struct
import sys
import textwrap

import numpy as np
import pytest

from core.analysis import codec_comparison as cc
from core.analysis import neural_vocoder_v2 as v2
from test_ambe_voice_analysis import burst

FAKE_WORKER = textwrap.dedent('''
    import sys, struct
    out, stdin = sys.stdout.buffer, sys.stdin.buffer
    out.write(b'{"ready": true, "device": "fake", "device_type": "cpu", "backend": "fake"}\\n'); out.flush()
    while True:
        op = stdin.read(1)
        if not op or op == b"Q":
            break
        if op == b"R":
            out.write(b"K")
        elif op in (b"D", b"C"):
            n = struct.unpack("<I", stdin.read(4))[0] if op == b"C" else 1
            frames = [stdin.read(49) for _ in range(n)]
            out.write(bytes(len(frames)) + b"".join(struct.pack("<160f", *([.5] * 160)) for _ in frames))
        out.flush()
''')


@pytest.fixture
def fake_worker(tmp_path):
    script = tmp_path / "fake_worker.py"
    script.write_text(FAKE_WORKER, encoding="utf-8")
    worker = v2.Worker(command=[sys.executable], root=tmp_path, script=script, device="cpu")
    yield worker
    worker.close()


def test_registered_as_a_comparison_only_codec_that_is_not_the_default():
    codec = cc.BY_ID["neural-gpu-v2"]
    assert codec.default_selected is False and codec.live_supported is False
    assert cc.BY_ID["neural-gpu"].live_supported is True      # v1 untouched
    assert cc._WORKER_MODULES["neural-gpu-v2"] == "neural_vocoder_v2"
    with pytest.raises(ValueError):
        cc.create_decoder("neural-gpu-v2", isolated=True)


def test_missing_project_makes_v2_unavailable_without_starting_anything(monkeypatch, tmp_path):
    monkeypatch.setenv("AMBE_AI_ROOT", str(tmp_path / "nowhere"))
    monkeypatch.setattr(v2.Worker, "__init__", lambda *a, **k: pytest.fail("status must not start the worker"))
    row = next(r for r in cc.codec_status() if r["id"] == "neural-gpu-v2")
    assert not row["available"] and "ambe_ai" in row["error"]


def test_a_tampered_model_is_rejected_by_hash(monkeypatch, tmp_path):
    root = tmp_path / "ambe_ai"
    (root / "m").mkdir(parents=True)
    selection = {"architecture": "neural-vocoder-v2"}
    for name in v2.MODEL_KEYS:
        (root / "m" / name).write_bytes(b"x")
        selection[name] = f"m/{name}"
        selection[f"{name}_sha256"] = "0" * 64
    path = root / "selection_v2.json"
    path.write_text(__import__("json").dumps(selection), encoding="utf-8")
    monkeypatch.setenv("AMBE_AI_ROOT", str(root))
    with pytest.raises(ValueError, match="ハッシュ"):
        v2.read_selection(path)


def test_worker_protocol_and_comparison_row(monkeypatch, fake_worker):
    values, kind = fake_worker.decode(bytes(49))
    assert kind == 0 and values.shape == (160,) and values[0] == .5
    monkeypatch.setattr(v2, "shared_worker", lambda: fake_worker)
    monkeypatch.setattr(v2, "status", lambda: (None, {"profile": "fake"}))
    result = cc.compare([burst(), burst()], ["independent-python", "neural-gpu-v2"])
    rows = {row["id"]: row for row in result["codecs"]}
    assert "error" not in rows["neural-gpu-v2"], rows["neural-gpu-v2"].get("error")
    assert len(rows["neural-gpu-v2"]["pcm"]) == len(rows["independent-python"]["pcm"]) == 8 * 160


@pytest.mark.skipif(os.environ.get("DCR_NEURAL_V2_TEST") != "1" or v2.status()[0] is not None,
                    reason="set DCR_NEURAL_V2_TEST=1 (and AMBE_AI_ROOT) to run the real v2 model")
def test_real_worker_is_deterministic_and_batch_equals_frame_by_frame():
    worker = v2.Worker(device="cpu")
    try:
        bits = np.random.default_rng(1).integers(0, 2, (60, 49)).astype(np.uint8)
        bits[:, :4] = 0
        worker.reset()
        batch = np.concatenate([values for values, kind in worker.decode_many([bytes(b) for b in bits])])
        worker.reset()
        single = np.concatenate([worker.decode(bytes(b))[0] for b in bits])
        worker.reset()
        again = np.concatenate([values for values, kind in worker.decode_many([bytes(b) for b in bits])])
        assert np.isfinite(batch).all() and np.array_equal(batch, again)
        assert np.abs(batch - single).max() < 2e-3          # sliding-window float noise only
    finally:
        worker.close()
    assert worker.process.returncode == 0
