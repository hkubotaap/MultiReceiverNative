# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Regression checks for recording rendering moved across the Python/C boundary."""
from pathlib import Path
import struct

import numpy as np
import pytest

from core.audio import native_recording
from core.audio.offline_render import render_chunks
from core.crypto.pn_sequence import generate_pn_sequence_196
from core.crypto.secret_voice import descramble_burst
from vendor.ambe2 import bitio


def recording(tmp_path, key):
    frames, rows = [], []
    pn = generate_pn_sequence_196(key)
    for i in range(32):
        info = [bitio.u_to_info49(bitio.b_to_u((30 + i % 10, 3, 12, 42, 5, 2, 1, 2, 3)))
                for _ in range(4)]
        t49 = [bitio.info49_to_t49(x) for x in info]
        if key:
            t49 = descramble_burst(t49, pn)
        clean = [bitio.c_to_dibit36(bitio.encode_u(bitio.info49_to_u(bitio.t49_to_info49(x))))
                 for x in t49]
        hard = []
        for j, block in enumerate(clean):
            words = bitio.dibit36_to_c(block)
            if (i + j) % 3 == 0:
                words[0] ^= 1 << 17
            hard.append(bitio.c_to_dibit36(words))
        frames.append(hard)
        mode = 0 if i in (5, 6, 7) else 2 if i == 12 else 1 if i == 13 else 3
        rows.append(dict(rich=dict(M=mode, parityOK=i != 8), sacch=dict(crcOK=True),
                         missed=2 if i == 20 else 0, recovered=i in (18, 19),
                         soft_fec=dict(blocks=b"".join(clean).hex(), errors=[[1, 1]] * 4)))
    header = bytearray(52)
    header[:8] = b"T98RAW03"
    struct.pack_into("<q", header, 8, 351212500)
    struct.pack_into("<II", header, 24, 4, 9)
    header[48] = 2 if key else 1
    path = tmp_path / "recording.t98raw"
    path.write_bytes(header + b"".join(b"".join(frame) for frame in frames))
    return path, frames, rows


@pytest.mark.parametrize("key,soft,hq,fill,recover", [
    (0, False, False, False, False),
    (0, True, True, True, True),
    (123, True, True, True, False),
    ((2 << 15) | 123, True, True, False, True),
    (123, False, False, True, True),
    (0, False, True, True, False),
])
def test_native_recording_matches_existing_listening_pipeline(tmp_path, key, soft, hq, fill, recover):
    options = dict(playback_engine="koeori-c", listen_preserve_audio=True, speaker_agc=False,
                   ai_denoise=False, soft_voice_fec=soft, hq_resampler=hq,
                   fill_lost_frames=fill, flywheel_recovery=recover)
    if not native_recording.supports(options):
        pytest.skip("Windows native recording renderer required")
    path, frames, rows = recording(tmp_path, key)
    before = list(render_chunks(frames, rows, key, options, bool(key)))
    after = list(render_chunks(frames, rows, key, options, bool(key), raw_path=path))
    for channel, tolerance in ((0, 0), (1, 1)):
        a = np.concatenate([chunk[channel] for chunk in before]).astype(np.int32)
        b = np.concatenate([chunk[channel] for chunk in after]).astype(np.int32)
        assert a.shape == b.shape
        assert np.max(np.abs(a - b)) <= tolerance


def test_truncated_raw_is_rejected(tmp_path):
    options = dict(playback_engine="koeori-c", listen_preserve_audio=True,
                   speaker_agc=False, ai_denoise=False)
    if not native_recording.supports(options):
        pytest.skip("Windows native recording renderer required")
    path, frames, rows = recording(tmp_path, 0)
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(RuntimeError):
        list(render_chunks(frames, rows, 0, options, False, raw_path=path))


@pytest.mark.parametrize("key", [0, 123, (2 << 15) | 123])
def test_cpp_recording_reader_matches_python_metadata_pipeline(tmp_path, key):
    import json
    import subprocess
    import wave
    from core.audio.vocoder_paths import DISTRIBUTION
    executable = DISTRIBUTION / "native_ui/build/native_recording_test.exe"
    if not executable.is_file():
        pytest.skip("Build the native UI recording test first")
    data = tmp_path / "data"
    raw_folder = data / "raw/test"
    raw_folder.mkdir(parents=True)
    path, frames, rows = recording(raw_folder, key)
    edu = data / "edu/test/recording.jsonl"
    edu.parent.mkdir(parents=True)
    edu.write_text("\n".join(json.dumps(dict(type="frame", F=1, **row)) for row in rows), encoding="utf-8")
    options = dict(playback_engine="koeori-c", listen_preserve_audio=True,
                   speaker_agc=False, ai_denoise=False, hq_resampler=True)
    expected = np.concatenate([chunk[1] for chunk in render_chunks(frames, rows, key, options, bool(key))])
    output = tmp_path / "native.wav"
    text_key = str(key & 32767) if key < 32768 else f"{key >> 15}-{key & 32767}"
    result = subprocess.run([str(executable), "--render", str(DISTRIBUTION), str(data), str(path), text_key, str(output)],
                            capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    with wave.open(str(output), "rb") as wav:
        assert wav.getframerate() == 48000 and wav.getnchannels() == 1
        actual = np.frombuffer(wav.readframes(wav.getnframes()), "<i2")
    np.testing.assert_array_equal(actual, expected)


@pytest.mark.parametrize("variant", ["aligned", "short", "extra", "missing", "nullable", "invalid_short"])
def test_file_metadata_matches_python_snapshot(tmp_path, variant):
    import json
    path, frames, rows = recording(tmp_path, 0)
    edu = tmp_path / "quality.jsonl"
    if variant == "short":
        rows = rows[:-1]
    elif variant == "extra":
        rows.append(rows[-1])
    elif variant == "nullable":
        rows[0] = dict(rich=None, missed=None)
    elif variant == "invalid_short":
        rows = rows[:-1]
        rows[0] = dict(rich=dict(M=99))
    if variant != "missing":
        lines = ['not json', '{"type":"summary"}', '{"type":3,"F":1}']
        lines += [json.dumps(dict(type="frame", F=1, **row)) for row in rows]
        edu.write_text("\ufeff" + "\n".join(lines), encoding="utf-8")
    output, expected = tmp_path / "native.bin", tmp_path / "expected.bin"
    mapping = native_recording.koeori_c.project_root() / native_recording.FOLDER / "interleave.bin"
    summary = {}
    used = native_recording.file_metadata_snapshot(output, path, edu, len(frames), mapping, summary)
    assert used, "Build and install the internal metadata adapter first"
    native_recording.metadata_snapshot(expected, None if variant == "missing" else rows, len(frames))
    assert output.read_bytes() == expected.read_bytes()
    from core.audio.offline_render import max_frames, available
    effective_rows = None if variant == "missing" else rows
    assert summary["max_frames"] == max_frames(frames, effective_rows)
    assert summary["available"] == available(effective_rows)


@pytest.mark.parametrize("key", [0, 123, (2 << 15) | 123])
def test_file_metadata_stream_preserves_pcm_and_early_first_block(tmp_path, key):
    import json
    path, frames, rows = recording(tmp_path, key)
    edu = tmp_path / "recording.jsonl"
    edu.write_text("\n".join(json.dumps(dict(type="frame", F=1, **row)) for row in rows), encoding="utf-8")
    options = dict(playback_engine="koeori-c", listen_preserve_audio=True,
                   speaker_agc=False, ai_denoise=False)
    expected = list(render_chunks(frames, rows, key, options, raw_path=path))
    prepared = native_recording.prepare_metadata(path, edu, len(frames))
    try:
        actual = list(render_chunks(frames, [], key, options, raw_path=path, prepared_metadata=prepared))
    finally:
        prepared.close()
    assert len(actual[0][0]) == 1280  # 160 ms, independent of recording length
    for channel in (0, 1):
        np.testing.assert_array_equal(np.concatenate([x[channel] for x in actual]),
                                      np.concatenate([x[channel] for x in expected]))


def test_file_metadata_rejects_changed_recording_count(tmp_path):
    path, frames, rows = recording(tmp_path, 0)
    mapping = native_recording.koeori_c.project_root() / native_recording.FOLDER / "interleave.bin"
    with pytest.raises(ValueError, match="changed"):
        native_recording.file_metadata_snapshot(tmp_path / "snapshot.bin", path,
                                                tmp_path / "absent.jsonl", len(frames) + 1, mapping)


@pytest.mark.parametrize("cancel", [False, True])
def test_existing_ui_reuses_native_metadata_without_python_edu_parse(tmp_path, monkeypatch, cancel):
    import json
    import key_tool
    from test_listening_agc import fake_tool, immediate_threads
    immediate_threads(monkeypatch)
    path, frames, rows = recording(tmp_path, 0)
    edu = tmp_path / "recording.jsonl"
    edu.write_text("\n".join(json.dumps(dict(type="frame", F=1, **row)) for row in rows), encoding="utf-8")
    tool = fake_tool()
    tool.curpath, tool.frames = str(path), frames
    tool._live_options = lambda: dict(playback_engine="koeori-c", listen_preserve_audio=True,
                                     speaker_agc=False, ai_denoise=False)
    tool._current_edu_rows = lambda *args: pytest.fail("EDU was parsed twice")
    monkeypatch.setattr(key_tool, "_edu_path", lambda base: str(edu))
    prepared = []
    original = native_recording.prepare_metadata
    def prepare(*args):
        result = original(*args)
        prepared.append(result)
        if cancel:
            tool._decode_gen += 1
        return result
    monkeypatch.setattr(native_recording, "prepare_metadata", prepare)
    def chunks(*args, **kwargs):
        assert kwargs["prepared_metadata"] is prepared[0]
        assert prepared[0].path.is_file()
        yield np.zeros(1280, np.int16), np.zeros(7680, np.int16)
    monkeypatch.setattr(key_tool, "live_render_chunks", chunks)
    tool._play_key_live(0, 1)
    assert len(prepared) == 1 and not prepared[0].path.exists()
    if not cancel:
        assert not tool._render_pending
        assert len(tool._cur_pcm) > 0


def test_metadata_abi_reports_bad_arguments_in_caller_buffer():
    import ctypes as ct
    import json
    from core.audio.recording_metadata import _metadata_library
    manifest_path = Path(native_recording.__file__).with_name("native") / "recording_metadata.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    library = _metadata_library(manifest["library"], manifest["sha256"])
    count, bound, flags = ct.c_uint(), ct.c_uint64(), ct.c_uint()
    for size in (1, 8, 1024):
        error = ct.create_string_buffer(size)
        result = library.recording_metadata_write(None, None, None, None, ct.byref(count),
                                                  ct.byref(bound), ct.byref(flags), error, size)
        assert result == -1 and error.raw[-1] == 0
        if size > 1:
            assert error.value.startswith(b"Invalid")


def test_metadata_compaction_preserves_validation_for_aligned_rows(tmp_path):
    import json
    path, frames, rows = recording(tmp_path, 0)
    rows[0]["rich"]["M"] = 99
    edu = tmp_path / "invalid.jsonl"
    edu.write_text("\n".join(json.dumps(dict(type="frame", F=1, **row)) for row in rows), encoding="utf-8")
    with pytest.raises(RuntimeError, match="out of range"):
        native_recording.prepare_metadata(path, edu, len(frames))


def test_metadata_calls_are_independent_and_accept_unicode_paths(tmp_path):
    import json
    from concurrent.futures import ThreadPoolExecutor
    folder = tmp_path / "録音と付帯情報"
    folder.mkdir()
    path, frames, rows = recording(folder, 0)
    edu = folder / "品質.jsonl"
    edu.write_text("\n".join(json.dumps(dict(type="frame", F=1, **row)) for row in rows), encoding="utf-8")
    expected = folder / "expected.bin"
    native_recording.metadata_snapshot(expected, rows, len(frames))
    def read(_):
        prepared = native_recording.prepare_metadata(path, edu, len(frames))
        try:
            return prepared.path.read_bytes(), prepared.summary
        finally:
            prepared.close()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(read, range(8)))
    assert all(data == expected.read_bytes() and summary == results[0][1] for data, summary in results)
