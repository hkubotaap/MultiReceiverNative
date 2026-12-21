# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based on tokuder-neurodec (https://github.com/tallcat4/tokuder-neurodec, commit fcd92e9, GPL-3.0-or-later,
# Copyright (C) the tokuder-neurodec authors). Modified in 2026 for MultiReceiverNative:
#   connection of the model to the receiver (live playback).
# Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""The TOKUDER decoder in C (native_ui/src/tokuder_core.c) through core.audio.tokuder_live.NativeWorker."""
import subprocess
import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest

from core.audio import tokuder_live

pytestmark = pytest.mark.skipif(tokuder_live.native_status() is not None,
                                reason="tokuder_core.dll or its weights (.tkw) are missing")

RNG = np.random.default_rng(7)


def voice(frames):
    """Plausible info48: a repeated frame pattern with some change, 0/1."""
    base = RNG.integers(0, 2, (frames // 4 + 1, 48)).astype(np.uint8)
    return np.repeat(base, 4, axis=0)[:frames]


def decode(frames, chunk):
    worker = tokuder_live.NativeWorker()
    try:
        out = [worker.push(1, frames[a:a + chunk], a + chunk >= len(frames)) for a in range(0, len(frames), chunk)]
        return np.concatenate(out)
    finally:
        worker.close()


def test_length_and_chunking_do_not_change_the_audio():
    frames = voice(80)
    whole, by_rf, by_slot = decode(frames, 80), decode(frames, 4), decode(frames, 1)
    assert len(whole) == len(by_rf) == len(by_slot) == 160 * 80
    assert np.array_equal(whole, by_rf) and np.array_equal(whole, by_slot)
    assert np.abs(whole.astype(int)).max() > 100          # not silence
    assert np.array_equal(decode(frames, 4), by_rf)       # deterministic for a call id


def test_calls_are_independent_and_streams_reusable():
    first, second = voice(40), voice(40)
    worker = tokuder_live.NativeWorker()
    try:
        head = worker.push(1, first[:20], False)
        worker.push(2, second[:20], False)
        a = np.concatenate([head, worker.push(1, first[20:], True)])
        b = decode(first, 20)
        assert np.array_equal(a, b)                       # call 2 in between changes nothing of call 1
        again = np.concatenate([worker.push(1, first[:20], False), worker.push(1, first[20:], True)])
        assert np.array_equal(again, b)                   # the id is free again after the final push
        worker.push(5, first[:8], False)
        worker.forget(5)                                  # a dropped call frees its stream
    finally:
        worker.close()


def test_matches_pytorch_on_the_same_noise(tmp_path):
    runtime = Path(tokuder_live.python_command()[0])   # the bundled Python, or DCR_NEURAL_PYTHON
    reference_root = tokuder_live.project_root()
    if not runtime.is_file() or not (reference_root / "tokuder_neurodec" / "model.py").is_file():
        pytest.skip("PyTorch and the tokuder-neurodec reference are not available")
    frames = voice(60)
    noise = RNG.standard_normal(160 * 60).astype(np.float32)
    np.save(tmp_path / "info.npy", frames)
    np.save(tmp_path / "noise.npy", noise)
    script = textwrap.dedent(f"""
        import sys
        sys.path.insert(0, r"{reference_root}"); sys.path.insert(0, r"{Path(__file__).resolve().parents[1]}")
        import numpy as np, torch
        from tokuder_neurodec import load
        from core.audio import tokuder_worker
        model = load(r"{reference_root / tokuder_live.MODEL}")
        excitation = tokuder_worker.install(model, torch)
        excitation._window = dict(join=0, target=0.0, noise=torch.from_numpy(np.load(r"{tmp_path / 'noise.npy'}")))
        info = np.load(r"{tmp_path / 'info.npy'}").astype(np.float32)
        with torch.no_grad():
            np.save(r"{tmp_path / 'reference.npy'}", model(torch.from_numpy(info)[None])[0].float().clamp(-1, 1).numpy())
    """)
    done = subprocess.run([str(runtime), "-B", "-c", script], capture_output=True, text=True)
    if done.returncode != 0:
        pytest.skip("the PyTorch reference did not run: " + done.stderr[-300:])
    reference = np.load(tmp_path / "reference.npy")
    import ctypes
    lib = tokuder_live.native_library()
    model = lib.tk_model_load(str(tokuder_live.weights_path()).encode())
    lib.tk_stream_set_noise.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
    stream = lib.tk_stream_new(model, 1)
    lib.tk_stream_set_noise(stream, noise.ctypes.data, len(noise))
    buffer = np.zeros(160 * 60 + 1024, np.float32)
    count = lib.tk_stream_push(stream, np.ascontiguousarray(frames).ctypes.data, 60, buffer.ctypes.data, len(buffer))
    tail = np.zeros(1024, np.float32)
    more = lib.tk_stream_flush(stream, tail.ctypes.data, len(tail))
    got = np.concatenate([buffer[:count], tail[:more]])
    assert len(got) == len(reference)
    error = got - reference
    snr = 10 * np.log10((reference ** 2).sum() / max((error ** 2).sum(), 1e-20))
    assert snr > 50, snr
    lib.tk_stream_free(stream)
    lib.tk_model_free(model)
