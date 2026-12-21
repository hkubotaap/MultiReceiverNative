# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Reference for the C++ live RALCWI path: core.audio.ralcwi_receiver.LiveRalcwi with the neural worker (run in the bundled Python).

  python ralcwi_live_reference.py <steps.json> <out.json>

steps.json as for audio_ralcwi_live. out.json: per step {"pcm", "reason", "actions"} (8 kHz, after the speech AGC), {} for an idle step.
"""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.audio import neural_ralcwi  # noqa: E402
from core.audio.ralcwi_receiver import LiveRalcwi  # noqa: E402
from ipc.message_schema import VOICE_FORMAT_RAW_3600, VoiceBurstPacket  # noqa: E402


def main(steps_path, out_path):
    request = json.loads(Path(steps_path).read_text())
    options = request.get("options", {})
    neural_ralcwi.shared_worker()      # the worker runs before the first call, as in a service that has been up for a while
    live = LiveRalcwi()
    out = []
    try:
        for step in request["steps"]:
            if "idle" in step:
                list(live.idle(step["idle"]))
                out.append({})
                continue
            packet = VoiceBurstPacket(0, step.get("channel", 0), step.get("call_stat", 0), 0, 0, VOICE_FORMAT_RAW_3600,
                                      bytes.fromhex(step["payload_hex"]), step["quality"])
            pcm, reason = live.feed(packet, step["now"], options)
            actions = list(live.diagnostics(packet.channel_id)["actions"])
            out.append(dict(pcm=np.asarray(pcm, np.int16).tolist(), reason=reason, actions=actions))
    finally:
        neural_ralcwi.close_shared()
    Path(out_path).write_text(json.dumps(dict(ok=True, out=out)))


if __name__ == "__main__":
    main(*sys.argv[1:3])
