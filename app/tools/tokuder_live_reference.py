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
"""Reference for the C++ live TOKUDER path: core.audio.tokuder_live.LiveTokuder with the C worker (bundled Python).

  python tokuder_live_reference.py <steps.json> <out.json>

steps.json as for audio_tokuder_live. out.json has the same shape.
"""
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.audio import tokuder_live  # noqa: E402
from ipc.message_schema import VoiceBurstPacket  # noqa: E402


def main(steps_path, out_path):
    request = json.loads(Path(steps_path).read_text())
    live = tokuder_live.LiveTokuder()
    live.prepare()
    time.sleep(1.5)                                    # the model has loaded
    heard, out, last = {}, [], 0.0

    def collect(now):
        for channel, pcm in live.idle(now):
            heard.setdefault(channel, []).append(pcm)

    for step in request["steps"]:
        if "sleep" in step:
            time.sleep(step["sleep"])
            out.append({})
        elif "idle" in step:
            last = step["idle"]
            collect(last)
            out.append({})
        else:
            packet = VoiceBurstPacket(1, step.get("channel", 0), 0, 0, 0, 1, bytes(36), step["quality"])
            last = step["now"]
            pcm, status = live.feed(packet, last)
            heard.setdefault(packet.channel_id, []).append(pcm)
            out.append(dict(status=status, call_quality=live.call_quality(packet.channel_id)))
    for i in range(4):
        time.sleep(0.3)
        collect(last + 10 + i)
    live.close()
    pcm = {str(channel): np.concatenate(parts).astype(np.int16).tolist() for channel, parts in sorted(heard.items())}
    Path(out_path).write_text(json.dumps(dict(ok=True, out=out, pcm=pcm), ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:3])
