# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""audio_mixer.exe (native_ui/audio/live_mixer.cpp) against the live path of std_t98_multi_audio_service.AudioOutputWorker."""
import json
import random
import subprocess
from pathlib import Path

import numpy as np
import pytest

NATIVE = Path(__file__).resolve().parents[2] / "native_ui"
MIXER = next((p for p in (NATIVE / "bin" / "audio_mixer.exe", NATIVE / "build" / "audio_mixer.exe") if p.is_file()), None)


def scenario(rng):
    channels = list(range(1, 7))
    settings = dict(solo=rng.choice([[], [], [1, 2], [3]]), mute=rng.choice([[], [], [4], [1, 5]]), priority=rng.choice([[], [], [2], [3, 6]]),
                    duck_gain=rng.choice([0.25, 0.5]), gain=rng.choice([1.0, 4.0, 0.7]), prefill=rng.choice([1, 2, 4, 6]), max_playback=rng.choice([0, 0, 1, 2, 3]), playback_mode=rng.choice(["simultaneous", "simultaneous", "sequential"]))
    ops, now = [], 1000.0
    for _ in range(rng.randrange(40, 160)):
        now += rng.choice([0.0, 0.02, 0.08, 0.08, 0.3, 1.0, 1.6, 2.0])
        if rng.random() < .55:
            n = rng.choice([7680, 7680, 7680, 3840, 15360, 7681, 92160])
            quiet = rng.random() < .1
            pcm = np.zeros(n // 2, np.int16) if quiet else np.array([rng.randrange(-30000, 30000) for _ in range(n // 2)], np.int16)
            ops.append(dict(op="enqueue", channel=rng.choice(channels), pcm=pcm.tobytes()[:n].hex(), preview=rng.random() < .1, now=now))
        elif rng.random() < .04:
            ops.append(dict(op="mode", mode=rng.choice(["sequential", "simultaneous"]), now=now))
        else:
            ops.append(dict(op="render", now=now))
    return settings, ops


@pytest.mark.skipif(MIXER is None, reason="audio_mixer.exe is not built")
@pytest.mark.parametrize("seed", range(60))
def test_live_mixing_follows_the_worker(monkeypatch, seed):
    import std_t98_multi_audio_service as svc
    rng = random.Random(seed)
    settings, ops = scenario(rng)
    clock = {"t": 0.0}
    monkeypatch.setattr(svc.time, "monotonic", lambda: clock["t"])
    worker = svc.AudioOutputWorker(None, "low", True, settings["gain"])
    worker.solo_ids, worker.mute_ids, worker.priority_ids = (frozenset(settings[k]) for k in ("solo", "mute", "priority"))
    worker.duck_gain, worker.prefill_frames, worker.max_playback = settings["duck_gain"], settings["prefill"], settings["max_playback"]
    worker.set_playback_mode(settings["playback_mode"])
    want = []
    for op in ops:
        clock["t"] = op["now"]
        if op["op"] == "mode":
            worker.set_playback_mode(op["mode"])
            continue
        if op["op"] == "enqueue":
            worker.enqueue(op["channel"], bytes.fromhex(op["pcm"]), preview=op["preview"])
            continue
        with worker.condition:
            while True:   # AudioOutputWorker._next_chunk: calls retired by the prune are released first, then the step goes on
                worker._prune_replays_locked()
                if not worker._retired_calls:
                    break
                worker._retired_calls.clear()
            ready = worker._ready_channels_locked(op["now"])
            if not (ready or worker._selected_replays_locked(op["now"])):
                want.append(None)
                continue
            chunks, tasks = worker._pop_mixed_chunk_locked(ready)
            audible = set(worker.chunk_channels)
            for call, _task in tasks:
                rendered = call.take_pending()
                chunks.append((call.channel_id, rendered))
                if np.any(np.frombuffer(rendered, dtype=np.int16)):
                    audible.add(call.channel_id)
        audible = set(audible)
        weights = worker._channel_weights([c for c, _ in chunks], audible)
        audible = {c for c in audible if weights.get(c, 1.0) > 0}
        pcm, _ = worker._speaker_chunk(chunks, weights)
        want.append(dict(pcm=pcm.hex(), channels=sorted(audible)))
    request = dict(settings=settings, ops=ops)
    reply = json.loads(subprocess.run([str(MIXER)], input=json.dumps(request).encode(), capture_output=True, timeout=60).stdout)
    assert reply["ok"], reply
    assert len(reply["out"]) == len(want)
    for i, (a, b) in enumerate(zip(reply["out"], want)):
        assert a == b, (seed, i, None if a is None else a["channels"], None if b is None else b["channels"])
