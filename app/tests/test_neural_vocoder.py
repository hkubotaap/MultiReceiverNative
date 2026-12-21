# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The ambe_ai neural vocoder as a comparison codec: availability, worker protocol, PCM conversion."""
import os
from pathlib import Path
import sys
import textwrap

import numpy as np
import pytest

from core.analysis import codec_comparison as cc
from core.analysis import neural_vocoder as nv
from test_ambe_voice_analysis import burst

FAKE_WORKER = textwrap.dedent('''
    import sys
    out, stdin = sys.stdout.buffer, sys.stdin.buffer
    out.write(b'{"ready": true, "device": "fake"}\\n'); out.flush()
    count = 0
    while True:
        op = stdin.read(1)
        if not op or op == b"Q":
            break
        if op == b"R":
            count = 0
            out.write(b"K")
        elif op in (b"D", b"C"):
            import struct
            n = struct.unpack("<I", stdin.read(4))[0] if op == b"C" else 1
            frames = [stdin.read(49) for _ in range(n)]
            status, samples = b"", b""
            for bits in frames:
                count += 1
                value = 2.0 if bits[0] else 0.25 * count      # 2.0 clips; otherwise counts frames since reset
                status += bytes([0 if bits[1] == 0 else 2])
                samples += struct.pack("<160f", *([value] * 160))
            out.write(status + samples if op == b"C" else status + samples)
        out.flush()
''')


@pytest.fixture
def fake_worker(tmp_path):
    script = tmp_path / "fake_worker.py"
    script.write_text(FAKE_WORKER, encoding="utf-8")
    worker = nv.Worker(command=[sys.executable], root=tmp_path, script=script)
    yield worker
    worker.close()


def test_missing_project_makes_the_codec_unavailable_without_starting_anything(monkeypatch, tmp_path):
    monkeypatch.setenv("AMBE_AI_ROOT", str(tmp_path / "nowhere"))
    monkeypatch.setattr(nv.Worker, "__init__", lambda *a, **k: pytest.fail("status must not start the worker"))
    row = next(r for r in cc.codec_status() if r["id"] == "neural-gpu")
    assert not row["available"] and "ambe_ai" in row["error"]
    assert row["default_selected"] is True          # checked by default whenever it is available


def test_worker_protocol_reset_and_pcm16_conversion(fake_worker):
    decoder = cc._NeuralDecoder(fake_worker)
    frame = cc.InputFrame(0, 0, bytes(7), bytes(49), 0, 0, False, True)
    first, action = decoder.decode(frame)
    second, _ = decoder.decode(frame)
    assert action == "VOICE" and first.dtype == np.int16 and first.shape == (160,)
    assert first[0] == 8192 and second[0] == 16384                  # 0.25 / 0.5 of full scale
    decoder = cc._NeuralDecoder(fake_worker)                         # a new decoder resets the stream
    assert decoder.decode(frame)[0][0] == 8192
    loud = cc.InputFrame(0, 1, bytes(7), bytes([1] + [0] * 48), 0, 0, False, False)
    assert decoder.decode(loud)[0][0] == 32767                       # clipped like PCM16 output
    odd = cc.InputFrame(0, 2, bytes(7), bytes([0, 1] + [0] * 47), 0, 0, False, False)
    assert decoder.decode(odd)[1] == "UNSUPPORTED"


def test_batch_decoding_matches_frame_by_frame_order_and_statuses(fake_worker):
    frames = [bytes(49), bytes([0, 1] + [0] * 47), bytes(49)]
    fake_worker.reset()
    batch = fake_worker.decode_many(frames)
    assert [kind for _, kind in batch] == [0, 2, 0]
    assert [float(values[0]) for values, _ in batch] == [.25, .5, .75]
    decoder = cc._NeuralDecoder(fake_worker)
    frame = cc.InputFrame(0, 0, bytes(7), bytes(49), 0, 0, False, True)
    pcm, action = decoder.decode_many([frame, frame])[1]
    assert action == "VOICE" and pcm[0] == 16384


def test_worker_rejects_bad_bits_and_reports_a_failed_start(tmp_path, fake_worker):
    with pytest.raises(ValueError):
        fake_worker.decode(bytes([2] * 49))
    with pytest.raises(ValueError):
        fake_worker.decode_many([bytes(49), bytes([2] * 49)])
    broken = tmp_path / "broken.py"
    broken.write_text('import sys; sys.stdout.write(\'{"error": "CUDAを使えません"}\\n\')', encoding="utf-8")
    with pytest.raises(nv.WorkerError, match="CUDA"):
        nv.Worker(command=[sys.executable], root=tmp_path, script=broken)


def test_comparison_runs_the_neural_codec_beside_the_others(monkeypatch, fake_worker):
    monkeypatch.setattr(nv, "shared_worker", lambda: fake_worker)
    monkeypatch.setattr(nv, "status", lambda: (None, {"profile": "fake"}))
    result = cc.compare([burst(), burst()], ["independent-python", "neural-gpu"])
    rows = {row["id"]: row for row in result["codecs"]}
    assert "error" not in rows["neural-gpu"], rows["neural-gpu"].get("error")
    assert len(rows["neural-gpu"]["pcm"]) == len(rows["independent-python"]["pcm"]) == 8 * 160
    assert rows["neural-gpu"]["provenance"] == {"profile": "fake"}


@pytest.mark.skipif(os.environ.get("DCR_NEURAL_GPU_TEST") != "1" or nv.status()[0] is not None,
                    reason="set DCR_NEURAL_GPU_TEST=1 with ambe_ai and CUDA PyTorch to run on the GPU")
def test_real_gpu_worker_is_deterministic_after_reset():
    worker = nv.Worker()
    try:
        bits = np.random.default_rng(1).integers(0, 2, (40, 49)).astype(np.uint8)
        bits[:, :4] = 0    # keep pitch indices in the speech range
        runs = []
        for _ in range(2):
            worker.reset()
            runs.append(np.concatenate([worker.decode(b)[0] for b in bits]))
        assert np.isfinite(runs[0]).all() and np.array_equal(runs[0], runs[1])
    finally:
        worker.close()
    assert worker.process.returncode == 0
