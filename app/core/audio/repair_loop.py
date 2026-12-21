# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native repair iteration with an unchanged reference path for older installations."""
from core.audio import metadata_json


def run(source, raw, metadata, output, job, decoder, key, settings, packet, *, native=True):
    library = metadata_json.library() if native else None
    if library is not None and hasattr(library, "repair_loop_sink"):
        import numpy as np
        from core.audio.repair_output import sink_binding
        sink = sink_binding(library, metadata, output, job)
        return library.repair_loop_sink(source, raw, metadata, output, job, decoder,
                                        key, settings, packet, metadata_json.loads, metadata_json.dumps, np.ndarray, sink)
    if library is not None and hasattr(library, "repair_loop_pcm"):
        import numpy as np
        return library.repair_loop_pcm(source, raw, metadata, output, job, decoder,
                                       key, settings, packet, metadata_json.loads, metadata_json.dumps, np.ndarray)
    if library is not None and hasattr(library, "repair_loop"):
        # Never replay a partially executed repair on a different backend.
        return library.repair_loop(source, raw, metadata, output, job, decoder,
                                   key, settings, packet, metadata_json.loads, metadata_json.dumps)
    return reference(source, raw, metadata, output, job, decoder, key, settings, packet)


def reference(source, raw, metadata, output, job, decoder, key, settings, _packet):
    metadata_loads, metadata_dumps = metadata_json.loads, metadata_json.dumps
    for line in source:
        if not line.strip():
            continue
        row = metadata_loads(line)
        if not isinstance(row, dict):
            raise ValueError("Invalid recording metadata")
        if row.get("type") == "frame" and row.get("F") == 1:
            payload = raw.read(36)
            if len(payload) != 36:
                raise ValueError("RAW/EDU recording mismatch")
            previous = row.get("capture_playback", row.get("playback"))
            if isinstance(previous, dict):
                job.capture(previous)
                row["capture_playback"] = previous
            pcm, _ = decoder.decode(_packet(job.index, payload, row, True), key, settings)
            if len(pcm) != 640 or "UNAVAILABLE" in decoder.recording_actions:
                raise RuntimeError("Recording decoder did not produce one complete burst")
            output.writeframesraw(pcm.astype("<i2").tobytes())
            row["playback"] = {"actions": list(decoder.recording_actions),
                               "reason": decoder.last_reason, "scope": "saved_pcm", "key_restored": True}
            job.complete_frame()
        metadata.write(metadata_dumps(row) + "\n")
    job.check(raw.read(1))
