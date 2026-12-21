# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""ambe2-neurodec comparison codec: bundled files, provenance and real worker inference."""
import numpy as np
import pytest

from core.analysis import codec_comparison as cc, neurodec


def frames(count=60, seed=3):
    rng = np.random.default_rng(seed)
    return [cc.InputFrame(0, n % 4, b"\0" * 7, bytes(rng.integers(0, 2, 49, dtype=np.uint8)), 0, 0, False, n == 0)
            for n in range(count)]


def test_status_records_bundled_files():
    problem, provenance = neurodec.status()
    assert problem is None, problem
    assert provenance["profile"] == "AMBE2-NEURODEC-v1" and provenance["lookahead_frames"] == 1
    assert provenance["model"] == "ambe49_causal_v1" and len(provenance["model_sha256"]) == 64
    assert set(provenance["source_sha256"]) == set(neurodec.SOURCE_FILES)
    row = next(row for row in cc.codec_status() if row["id"] == "ambe2-neurodec")
    assert row["available"] and row["default_selected"]


def test_status_reports_missing_model(monkeypatch, tmp_path):
    monkeypatch.setattr(neurodec, "MODEL", tmp_path / "missing.pt")
    problem, _ = neurodec.status()
    assert "モデルがありません" in problem


def test_single_frame_requests_are_refused():
    worker = neurodec.Worker.__new__(neurodec.Worker)
    with pytest.raises(neurodec.transport.WorkerError):
        worker.decode(bytes(49))
    with pytest.raises(ValueError):
        worker.decode_many([bytes([2] * 49)])


@pytest.fixture(scope="module")
def worker():
    try:
        value = neurodec.Worker(device="cpu")
    except (neurodec.transport.WorkerError, OSError) as exc:
        pytest.skip(f"worker unavailable: {exc}")
    yield value
    value.close()


def test_real_inference_is_deterministic_and_frame_aligned(worker):
    bits = [f.bits for f in frames()]
    first, second = worker.decode_many(bits), worker.decode_many(bits)
    assert len(first) == len(bits)
    assert all(status == neurodec.transport.VOICE for _, status in first)
    for (a, _), (b, _) in zip(first, second):
        assert a.shape == (160,) and np.array_equal(a, b)
    pcm = neurodec.to_pcm16(np.concatenate([values for values, _ in first]))
    assert pcm.dtype == np.int16 and np.abs(pcm).max() > 0


def test_compare_runs_neurodec_with_reset_segments(worker, monkeypatch):
    monkeypatch.setattr(neurodec, "shared_worker", lambda: worker)
    prepared = frames(40)
    prepared[20] = cc.InputFrame(0, 0, b"\0" * 7, prepared[20].bits, 0, 0, False, True)   # control frame: new run
    monkeypatch.setattr(cc, "prepare", lambda *args, **kwargs: (prepared, {"duration_seconds": .8, "counts": {}}))
    result = cc.compare((), ["ambe2-neurodec"])
    row = result["codecs"][0]
    assert "error" not in row, row.get("error")
    assert len(row["pcm"]) == 40 * 160 and row["actions"] == {"VOICE": 40}
    assert row["label"] == "ambe2-neurodec (CPU)" and row["provenance"]["device_type"] == "cpu"
