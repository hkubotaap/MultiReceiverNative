# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Reference for the C++ RALCWI recording test: core.audio.recordings.CallRecording with the neural worker (bundled Python).

  python ralcwi_recording_reference.py <request.json> <result.json>

request.json is the audio_recording tool's ({"data_dir", "frequency", "id_suffix", "policy": {..., "ralcwi_decode", "ralcwi_audio"},
"discard", "steps": [{"packet": hex, "pcm": hex, "now", "key", "session_id", "options", "confirmed"}]}).
"""
import json
import sys
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.audio import neural_ralcwi, recordings  # noqa: E402
from ipc.message_schema import VoiceBurstPacket  # noqa: E402


def main(request_path, result_path):
    request = json.loads(Path(request_path).read_text())
    neural_ralcwi.shared_worker()
    recordings.uuid.uuid4 = lambda: types.SimpleNamespace(hex=request["id_suffix"] + "cdef0123")
    policy, recording = request["policy"], None
    try:
        for step in request["steps"]:
            packet = VoiceBurstPacket.decode(bytes.fromhex(step["packet"]))
            pcm = np.frombuffer(bytes.fromhex(step["pcm"]), np.int16)
            if recording is None:
                recording = recordings.CallRecording(request["data_dir"], packet, request["frequency"], step["now"], policy["min_seconds"], policy["min_crc"],
                                                     policy["frame_bits"], ralcwi_audio=policy.get("ralcwi_audio", False),
                                                     ralcwi_decode=policy.get("ralcwi_decode", False))
            recording.write(packet, pcm, step["now"], key=step["key"], session_id=step["session_id"], options=step["options"], control_confirmed=step["confirmed"])
        recording.close(request["discard"])
        result = dict(kept=recording.kept, frames=recording.frames, samples=recording.samples_written, user_code=recording.user_code)
    finally:
        neural_ralcwi.close_shared()
    Path(result_path).write_text(json.dumps(result))


if __name__ == "__main__":
    main(*sys.argv[1:3])
