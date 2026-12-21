# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Ordinary playback: native batching preserves the selected codec and its state."""
import ctypes as ct

import numpy as np
import pytest

from core.audio import library_decode
from post_decode import IndependentCodec
from test_native_recording import recording


@pytest.fixture(autouse=True)
def native_backend(monkeypatch):
    monkeypatch.setenv("STD_T98_AMBE2_BACKEND", "")
    if library_decode.library() is None:
        pytest.skip("Build native library decoder first")


def same_state(a, b):
    sa, sb = a.engine.decoder.state, b.engine.decoder.state
    for name in vars(sa):
        np.testing.assert_array_equal(getattr(sa, name), getattr(sb, name), err_msg=name)
    assert a.engine.last_meta == b.engine.last_meta
    assert a.engine.input_errors == b.engine.input_errors


@pytest.mark.parametrize("key", [0, 123, (2 << 15) | 123, (15 << 15) | 32767])
@pytest.mark.parametrize("backend", ["", "reference"])
def test_batch_pcm_metadata_and_all_state_match_existing_adapter(tmp_path, monkeypatch, key, backend):
    monkeypatch.setenv("STD_T98_AMBE2_BACKEND", backend)
    _, frames, _ = recording(tmp_path, key)
    # Include unusable parameters and extreme channel errors in the same stream.
    rng = np.random.default_rng(412)
    frames += [[rng.integers(0, 256, 9, dtype=np.uint8).tobytes() for _ in range(4)] for _ in range(6)]
    native, original = IndependentCodec(), IndependentCodec(native=False)
    got, expected = native.decode(frames, key), original.decode(frames, key)
    assert native.native_batches == 1
    assert got == expected and len(got) == len(frames) * 640
    same_state(native, original)


@pytest.mark.parametrize("key", [0, (2 << 15) | 123])
def test_progressive_chunks_and_diagnostics_share_continuous_state(tmp_path, key):
    _, frames, _ = recording(tmp_path, key)
    native, original = IndependentCodec(), IndependentCodec(native=False)
    got, expected = [], []
    for start, stop, diagnostics in [(0, 2, False), (2, 9, True), (9, 20, False), (20, 32, False)]:
        ma, mb = ([] if diagnostics else None), ([] if diagnostics else None)
        got.extend(native.decode(frames[start:stop], key, ma))
        expected.extend(original.decode(frames[start:stop], key, mb))
        assert ma == mb
        same_state(native, original)
    assert got == expected and native.native_batches == 3
    # The last event remains available through the original direct decoder API.
    block = frames[0][0]
    np.testing.assert_array_equal(native.engine.decode_raw(block)[0], original.engine.decode_raw(block)[0])
    same_state(native, original)


def test_shelf_switch_and_reset_keep_existing_codec_semantics(tmp_path):
    _, frames, _ = recording(tmp_path, 0)
    native, original = IndependentCodec(), IndependentCodec(native=False)
    for shelf in (True, False, True):
        native.engine.set_shelf(shelf)
        original.engine.set_shelf(shelf)
        assert native.decode(frames[:2], 0) == original.decode(frames[:2], 0)
        same_state(native, original)
    native.engine.decoder.reset()
    original.engine.decoder.reset()
    assert native.decode(frames[:2], 0) == original.decode(frames[:2], 0)
    same_state(native, original)


def test_invalid_block_uses_original_missing_frame_handling():
    frames = [[b"\0" * 8, b"\0" * 9]]
    native, original = IndependentCodec(), IndependentCodec(native=False)
    assert native.decode(frames, 0) == original.decode(frames, 0)
    assert native.native_batches == 0 and native.engine.input_errors == 1
    same_state(native, original)


def test_missing_optional_batch_dll_preserves_existing_output(tmp_path, monkeypatch):
    _, frames, _ = recording(tmp_path, 0)
    monkeypatch.setattr(library_decode, "library", lambda: None)
    native, original = IndependentCodec(), IndependentCodec(native=False)
    assert native.decode(frames[:2], 0) == original.decode(frames[:2], 0)
    assert native.native_batches == 0


def test_python_backend_override_is_preserved(tmp_path, monkeypatch):
    monkeypatch.setenv("STD_T98_AMBE2_BACKEND", "python")
    _, frames, _ = recording(tmp_path, 0)
    native, original = IndependentCodec(), IndependentCodec(native=False)
    assert native.decode(frames[:1], 0) == original.decode(frames[:1], 0)
    assert native.native_batches == 0


def test_abi_rejects_short_output_before_touching_codec(tmp_path):
    _, frames, _ = recording(tmp_path, 0)
    native = IndependentCodec()
    before = native.engine.decoder.state
    fast = native.engine.decoder._lib
    pointer = lambda f: ct.cast(f, ct.c_void_p).value
    functions = library_decode.Functions(pointer(fast.ambe2_decode), pointer(fast.ambe2_decode_missing),
                                         pointer(fast.ambe2_fec), None, None)
    output = np.full(160, 123, np.int16)
    error = ct.c_uint32()
    # A real buffer address is sufficient for metadata: validation must reject
    # this short PCM capacity before any opaque buffer is accessed.
    result = library_decode.library().library_decode_run(ct.byref(functions), native.engine.decoder._h,
        ct.c_char_p(frames[0][0]), 1, 0, output.ctypes.data, 159, output.ctypes.data, ct.byref(error))
    assert result == -1 and np.all(output == 123)
    after = native.engine.decoder.state
    for name in vars(before):
        np.testing.assert_array_equal(getattr(before, name), getattr(after, name))


@pytest.mark.parametrize("key", [0, 123, (2 << 15) | 123])
@pytest.mark.parametrize("mode", ["raw", "mute", "skip", "repeat"])
def test_existing_progressive_ui_preserves_crc_modes_and_original_pcm(tmp_path, monkeypatch, key, mode):
    import key_tool
    from test_listening_agc import fake_tool, immediate_threads
    _, frames, _ = recording(tmp_path, key)
    quality = [(i % 5 != 1, [True, True, i % 7 != 2, i % 7 != 2]) for i in range(len(frames))]
    monkeypatch.setattr(key_tool, "edu_frame_quality", lambda *args: quality)
    immediate_threads(monkeypatch)
    outputs = []
    for enabled in (False, True):
        tool = fake_tool()
        tool.frames, tool.curpath = frames, "chosen.t98raw"
        tool.normvar.value = tool.followvar.value = False
        codec = IndependentCodec(native=enabled)
        tool._codec = lambda: codec
        tool._crc_mode = lambda: mode
        tool._play_key_progressive(key, 1, start_frac=.25)
        outputs.append((tool._play.stream, tool._cur_raw_pcm, tool._cur_pcm, tool._cur_play[0]))
        assert not tool._render_pending
        assert bool(codec.native_batches) is enabled
    for native, original in zip(outputs[1], outputs[0]):
        np.testing.assert_array_equal(native, original)
