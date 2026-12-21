# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""The receiver stack as the Python follower sees it: owned by the C++ controller, mirrored here.

The native controller (native_ui/controller) runs the processes. It feeds this process the status packets of the services (kind 4) and
the state of the process chips (kind 5); the Python Controller reads them through ``RemoteSupervisor`` exactly as it reads a StackSupervisor, so the
features that watch a running stack (usage, notifications, performance, patrol, eye pattern, IQ capture ...) work unchanged. The controls
the stack's owner did not originate (band changes by the patrol, IQ capture, the eye channels ...) go back as kind 6 calls.
"""
from core.pipeline.multi_stack_dashboard import ProcessView
from core.pipeline.stack_supervisor import StatusAggregator
from ipc.message_schema import StatusPacket

KIND_PACKET, KIND_PROCESSES, KIND_CALL = 4, 5, 6


class RemoteSupervisor:
    services_only = False
    rf_mode = 'local'
    mode_label = 'full-stack'

    def __init__(self, backend_args, calls, inbox, **_options):
        self.backend_args = tuple(backend_args)
        self.aggregator = StatusAggregator()
        self.exit_message = ''
        self._calls, self._inbox = calls, inbox
        inbox.clear()   # packets of an earlier session

    @property
    def process_views(self):
        return self.aggregator.process_views

    @property
    def process_pids(self):
        return {view.name: view.pid for view in self.aggregator.process_views if view.pid}

    def start(self):
        pass

    def stop(self):
        self._inbox.clear()

    def poll(self, timeout_ms=0):
        changed = False
        while self._inbox:
            kind, body = self._inbox.popleft()
            if kind == KIND_PACKET:
                changed = self.aggregator.apply_packet(StatusPacket.decode(body)) or changed
            elif kind == KIND_PROCESSES:
                self.aggregator.set_process_views([ProcessView(**row) for row in body])
                changed = True
        return changed

    def _call(self, name, **arguments):
        self._calls.put(dict(call=name, **arguments))
        return True

    # What the C++ controller already sent itself (its own requests): nothing to do here.
    def set_squelch(self, *_):
        return True

    set_gain = set_hackrf_gain = set_call_channels = set_squelch

    # What only this process originates.
    def set_band(self, center_hz, num_channels, backend_args):
        self.backend_args = tuple(backend_args)
        return self._call('set_band', center=float(center_hz), count=int(num_channels), args=list(backend_args))

    def set_auto_gain_options(self, call_hold, max_gain_db):
        return self._call('set_auto_gain_options', call_hold=bool(call_hold), max_gain_db=float(max_gain_db))

    def set_freq_auto(self, enabled):
        return self._call('set_freq_auto', enabled=bool(enabled))

    def set_correct_iq(self, enabled):
        return self._call('set_correct_iq', enabled=bool(enabled))

    def set_eye_channels(self, channels, include_idle=False):
        return self._call('set_eye_channels', channels=[float(c) for c in channels], include_idle=bool(include_idle))

    def capture_iq(self, path, seconds):
        return self._call('capture_iq', path=str(path), seconds=float(seconds))
