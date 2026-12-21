# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Replay a controller stream recording (core/pipeline/stream_recorder.py) through the Python StatusAggregator.

Prints the same JSON as native_ui's ``controller_replay``: whether each service packet changed the state, and the state at
every N-th packet and at the end. The two are compared by tests/test_controller_aggregator.py. Times come from the recording
(monotonic = the recorded seconds, wall = 1.7e9 + the recorded seconds)."""
import argparse
import json
from pathlib import Path
import sys
import time
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

WALL_BASE = 1.7e9


def state_of(aggregator):
    def plain(value):
        return json.loads(json.dumps(value))
    return dict(
        channels={str(cid): plain(vars(view)) for cid, view in sorted(aggregator.channels.items())},
        hackrf_gain=aggregator.hackrf_gain, gain_state=aggregator.gain_state, rf_network=aggregator.rf_network,
        spectrum=aggregator.spectrum, freq_error=aggregator.freq_error, iq_capture=aggregator.iq_capture,
        eye_serial=aggregator.eye_serial, eye={str(cid): [serial, payload] for cid, (serial, payload) in sorted(aggregator.eye.items())},
        dqpsk=[[key, value] for key, value in aggregator.dqpsk.items()],
        unknown_signals={str(cid): value for cid, value in sorted(aggregator.unknown_signals.items())},
        unknown_signals_at=aggregator.unknown_signals_at,
        timing={name: [at, report] for name, (at, report) in sorted(aggregator.timing.items())},
        process_views=[dict(name=v.name, state=v.state, detail=v.detail, silent_seconds=v.silent_seconds, pid=v.pid)
                       for v in aggregator.process_views])


def replay(path, every=0, frame_spec=None):
    from core.pipeline import stream_recorder
    from core.pipeline.multi_stack_dashboard import ProcessView
    from core.pipeline.stack_supervisor import SOURCE_PROCESS_NAMES, StatusAggregator
    from ipc.message_schema import StatusPacket
    clock = [0.0]
    def views():
        return [ProcessView("backend", "py", "rf"), ProcessView("protocol", "py", "protocol"),
                ProcessView("audio", "py", "audio"), ProcessView("secret", "py", "secret")]
    aggregator = StatusAggregator()
    aggregator.set_process_views(views())
    changes, checkpoints, packets, bad = [], {}, 0, 0
    with mock.patch.object(time, "monotonic", lambda: clock[0]), mock.patch.object(time, "time", lambda: WALL_BASE + clock[0]):
        for seconds, kind, data in stream_recorder.read_records(path):
            if kind == stream_recorder.UI_REQUEST:   # a start or a stop builds a new supervisor, so a new aggregator
                try:
                    action = json.loads(data).get("action")
                except (ValueError, AttributeError):
                    action = None
                if action in ("start", "stop"):
                    aggregator = StatusAggregator()
                    aggregator.set_process_views(views())
                continue
            if kind != stream_recorder.SERVICE_STATUS:
                continue
            clock[0] = seconds
            packets += 1
            try:
                packet = StatusPacket.decode(data)
            except ValueError:
                bad += 1
                changes.append(None)
                continue
            known = set(aggregator.channels)
            try:
                changed = aggregator.apply_packet(packet)
            except (AttributeError, TypeError, ValueError):
                # a payload that is not a JSON object (or not JSON): the supervisor's poll would stop on it; the C++ aggregator
                # ignores the packet, so the comparison counts it as "nothing changed"
                changed = False
            for channel_id in set(aggregator.channels) - known:
                # ChannelView's last_update default factory is the real time.time bound at class creation: the replay's clock
                aggregator.channels[channel_id].last_update = WALL_BASE + clock[0]
            view = aggregator._process_views_by_name.get(SOURCE_PROCESS_NAMES.get(packet.source))
            if view is not None and view.state in ("STARTING", "STALLED"):
                view.state, view.silent_seconds, changed = "RUNNING", 0.0, True
            changes.append(changed)
            if every and packets % every == 0:
                checkpoints[str(packets)] = state_of(aggregator)
    result = dict(packets=packets, bad=bad, changed=changes, checkpoints=checkpoints, final=state_of(aggregator))
    if frame_spec is not None:
        import base64
        from core.ui.controller import encode_snapshot
        from core.ui.replay import Channel, frame_from_aggregator
        channels = tuple(Channel(c["slot"], c["number"], c["group"], c["frequency"]) for c in frame_spec["channels"])
        try:
            sample = frame_from_aggregator(aggregator, channels, frame_spec["seconds"], frame_spec["now"], wall_now=frame_spec["wall"],
                                           call_stat_verified=frame_spec["verified"], no_spectrum=frame_spec.get("no_spectrum"))
            data = None if sample is None else encode_snapshot(channels, sample[0], sample[1], sample[2])
        except (ValueError, AttributeError, TypeError):
            data = None
        result["final_frame"] = None if data is None else base64.b64encode(data).decode("ascii")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--every", type=int, default=0)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(replay(args.recording, args.every), ensure_ascii=False))


if __name__ == "__main__":
    main()
