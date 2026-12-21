# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import json

import numpy as np
import pytest

from core.audio import offline_render
from core.audio import independent_ambe
from core.audio.offline_render import LIVE_OPTION_DEFAULTS, LIVE_OPTIONS, available, load_edu_rows, render
from core.audio.recordings import AudioSettings

pytestmark = pytest.mark.skipif(not independent_ambe.available(),
                                reason="AMBE+2 decoder not available")

ALL_ON = {name: LIVE_OPTION_DEFAULTS.get(name, True) for name, _ in LIVE_OPTIONS}


def tone_frames(count, rng):
    """Random but fixed AMBE blocks (plain call); the content does not matter."""
    return [[bytes(rng.integers(0, 256, 9, dtype=np.uint8)) for _ in range(4)] for _ in range(count)]


def edu(rows):
    base = {"type": "frame", "F": 1, "rich": {"F": 1, "parityOK": True, "M": 3},
            "sacch": {"crcOK": True, "callStat": 0}, "missed": 0}
    return [{**base, **row} for row in rows]


def options(**override):
    values = dict(AudioSettings().values)
    values.update(ALL_ON)
    # Random 72-bit input is intentionally poor reception; isolate rendering
    # choices from the live reception threshold (covered in test_reception_quality).
    values["playback_quality_min_percent"] = 0
    values.update(override)
    return values


def test_render_is_deterministic_and_48k_is_six_times_8k():
    frames = tone_frames(30, np.random.default_rng(1))
    a8, a48 = render(frames, None, 0, options(), secret=False)
    b8, b48 = render(frames, None, 0, options(), secret=False)
    assert np.array_equal(a8, b8) and np.array_equal(a48, b48)
    assert len(a8) == 30 * 640 and len(a48) == 6 * len(a8)


def test_hq_resampler_changes_only_the_48k_output():
    frames = tone_frames(30, np.random.default_rng(2))
    rows = edu([{"missed": 2} if i == 10 else {} for i in range(30)])
    on8, on48 = render(frames, rows, 0, options(), secret=False)
    off8, off48 = render(frames, rows, 0, options(hq_resampler=False), secret=False)
    # hq_resampler is a resampling choice: the 8 kHz PCM is identical, the 48 kHz differs.
    assert np.array_equal(on8, off8) and not np.array_equal(on48, off48)
    assert len(on8) == 32 * 640                        # 30 received + 2 lost filled by the codec


def test_recovered_frames_are_dropped_and_filled_when_off():
    frames = tone_frames(20, np.random.default_rng(3))
    rows = edu([{"recovered": True} if i == 8 else {} for i in range(20)])
    with_rec, _ = render(frames, rows, 0, options(), secret=False)
    without, _ = render(frames, rows, 0, options(flywheel_recovery=False), secret=False)
    assert len(with_rec) == len(without) == 20 * 640   # the dropped slot is filled
    assert not np.array_equal(with_rec, without)
    assert available(rows) == {"soft_voice_fec": False, "flywheel_recovery": True, "pitch_plc": False}


def test_misaligned_edu_is_ignored_and_rows_load(tmp_path):
    path = tmp_path / "x.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in edu([{}, {}]) + [{"type": "frame", "F": 0}]), encoding="utf-8")
    rows = load_edu_rows(path)
    assert len(rows) == 2 and load_edu_rows(tmp_path / "missing.jsonl") is None
    frames = tone_frames(3, np.random.default_rng(4))
    assert len(render(frames, rows, 0, options(), secret=False)[0]) == 3 * 640


def test_engine_renders_with_lost_frames_deterministically():
    frames = tone_frames(30, np.random.default_rng(5))
    rows = edu([{"missed": 2} if i == 10 else {} for i in range(30)])
    out8, out48 = render(frames, rows, 0, options(), secret=False)
    again8, _ = render(frames, rows, 0, options(), secret=False)
    assert len(out8) == 32 * 640 and len(out48) == 6 * len(out8)   # 30 received + 2 lost filled
    assert np.array_equal(out8, again8)


def test_chunks_join_to_render_and_fit_the_bound():
    from core.audio.offline_render import max_frames, render_chunks
    frames = tone_frames(70, np.random.default_rng(6))
    rows = edu([{"missed": 3} if i == 20 else {"recovered": True} if i == 40 else {} for i in range(70)])
    opts = options(flywheel_recovery=False)
    whole8, whole48 = render(frames, rows, 0, opts, secret=False)
    parts = list(render_chunks(frames, rows, 0, opts, secret=False, chunk_frames=25))
    assert len(parts) >= 3
    assert np.array_equal(np.concatenate([p[0] for p in parts]), whole8)
    assert np.array_equal(np.concatenate([p[1] for p in parts]), whole48)
    assert len(whole8) <= max_frames(frames, rows) * 640


def test_small_first_chunk_preserves_audio_and_later_chunk_size():
    from core.audio.offline_render import render_chunks
    frames = tone_frames(60, np.random.default_rng(7))
    rows = edu([{} for _ in frames])
    opts = options()
    whole8, whole48 = render(frames, rows, 0, opts, secret=False)
    parts = list(render_chunks(frames, rows, 0, opts, secret=False,
                               chunk_frames=25, first_chunk_frames=2))
    assert len(parts[0][0]) == 2 * 640
    assert len(parts[1][0]) == 25 * 640
    np.testing.assert_array_equal(np.concatenate([p[0] for p in parts]), whole8)
    np.testing.assert_array_equal(np.concatenate([p[1] for p in parts]), whole48)
