# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native dual/diversity selection against the existing packet selectors."""
import ctypes as C
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from core.rf.dual_demod import DualFrameSelector
from core.rf.diversity import DiversitySelector
from ipc.message_schema import FramePacket, FRAME_FLAG_SOFT_SYMBOLS, FRAME_FLAG_SYNC_DETECTED, FRAME_FLAG_FLYWHEEL, FRAME_FLAG_INVERTED

DLL = Path(__file__).resolve().parents[2] / "native_ui/build/rf_select_core.dll"
pytestmark = pytest.mark.skipif(not DLL.exists(), reason="rf_select_core not built")
RATE = 6250
CALLBACK = C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_size_t, C.c_double, C.c_void_p)


class Wire:
    def __init__(self): self.packets = []
    def send(self, packet): self.packets.append(packet); return True
    def close(self): pass


class Native:
    def __init__(self, diversity):
        self.lib = C.CDLL(str(DLL)); self.packets = []
        self.callback = CALLBACK(lambda p, n, at, ctx: self.packets.append(C.string_at(p, n)) or 1)
        lib = self.lib
        lib.rfs_create.argtypes = [C.c_int, C.c_double, C.c_int, CALLBACK, C.c_void_p]; lib.rfs_create.restype = C.c_void_p
        lib.rfs_offer.argtypes = [C.c_void_p, C.c_int, C.c_void_p, C.c_size_t, C.c_double, C.c_int, C.c_double]
        lib.rfs_progress.argtypes = [C.c_void_p, C.c_int, C.c_int, C.c_double]
        lib.rfs_flush.argtypes = [C.c_void_p, C.c_double, C.c_double, C.c_int]
        lib.rfs_reset.argtypes = [C.c_void_p]; lib.rfs_destroy.argtypes = [C.c_void_p]
        lib.rfs_stats.argtypes = [C.c_void_p, C.c_void_p, C.c_void_p]
        self.handle = lib.rfs_create(2, RATE, diversity, self.callback, None)
        assert self.handle
    def close(self):
        if self.handle: self.lib.rfs_destroy(self.handle); self.handle = None
    def offer(self, source, packet, at, wall):
        assert self.lib.rfs_offer(self.handle, source, packet, len(packet), at, 1, wall)
    def progress(self, source, channel, value): self.lib.rfs_progress(self.handle, source, channel, value)
    def flush(self, now, wall, final=False): assert self.lib.rfs_flush(self.handle, now, wall, final)


def packet(seed, channel=1, flags=FRAME_FLAG_SYNC_DETECTED, missed=0, ns=0):
    symbols = np.random.default_rng(seed).choice([-48, -16, 16, 48], 192).astype(np.int8)
    return FramePacket(sequence=99, monotonic_ns=ns, channel_id=channel,
                       flags=flags | FRAME_FLAG_SOFT_SYMBOLS, symbols=symbols, missed=missed).encode()


@pytest.mark.parametrize("diversity", [False, True])
def test_randomized_slot_selection_matches_reference(monkeypatch, diversity):
    from core.rf import diversity as module
    wall = [1000.0]; monkeypatch.setattr(module.time, "monotonic", lambda: wall[0])
    wire = Wire(); native = Native(diversity)
    ref = DiversitySelector(wire, 2, RATE, log=lambda *a, **kw: None) if diversity else DualFrameSelector(wire, 2, RATE)
    progress = [[0., 0.], [0., 0.]]
    if diversity: ref.floors = [lambda ch, s=s: progress[s][ch] for s in (0, 1)]
    rng = np.random.default_rng(451)
    try:
        for slot in range(120):
            wall[0] += .08
            for ch in range(2):
                for source in range(2):
                    if slot > 3 and rng.random() < .24: continue
                    flags = FRAME_FLAG_SYNC_DETECTED if rng.random() > .15 else FRAME_FLAG_FLYWHEEL
                    if not diversity and rng.random() < .12: flags |= FRAME_FLAG_INVERTED
                    payload = packet(slot*2+ch, ch+1, flags, int(rng.integers(0, 5)), slot*80000000)
                    at = slot * 500. + (10000. if diversity and source == 0 else 0)
                    if diversity: ref.offer_at(source, payload, at)
                    else:
                        fake = SimpleNamespace(last_frame_start=[at*2400/RATE]*2, fly_next=[at*2400/RATE]*2)
                        ref.offer(source, fake, payload)
                    native.offer(source, payload, at, wall[0])
            for source in range(2):
                for ch in range(2):
                    value = slot*500. + 1000. + (10000. if diversity and source == 0 else 0)
                    progress[source][ch] = value; native.progress(source, ch, value)
                    if not diversity: ref.progress[source][ch] = value
            ref.now = slot*500. + 1000.
            ref.flush(); native.flush(ref.now, wall[0])
            assert native.packets == wire.packets, (slot, diversity)
        ref.flush(final=True); native.flush(ref.now, wall[0], True)
        assert native.packets == wire.packets
    finally: native.close()


def test_stalled_source_and_reset():
    native = Native(False)
    try:
        native.offer(0, packet(1), 0, 1000)
        native.flush(0, 1000)
        assert not native.packets
        native.flush(4000, 1001)
        assert len(native.packets) == 1
        native.offer(0, packet(2), 5000, 1001)
        native.lib.rfs_reset(native.handle)
        native.flush(1e9, 1002, True)
        assert len(native.packets) == 1
    finally: native.close()


def test_invalid_packet_is_rejected():
    native = Native(False)
    try: assert not native.lib.rfs_offer(native.handle, 0, b"bad", 3, 0, 1, 1000)
    finally: native.close()


def test_diversity_tracks_clock_drift_and_usb_sample_loss(monkeypatch):
    from core.rf import diversity as module
    wall=[1000.0];monkeypatch.setattr(module.time,'monotonic',lambda:wall[0])
    wire=Wire();native=Native(True);ref=DiversitySelector(wire,2,RATE,log=lambda *a,**kw:None)
    progress=[[0.,0.],[0.,0.]]
    ref.floors=[lambda ch,s=s:progress[s][ch] for s in (0,1)]
    try:
        for slot in range(340):
            wall[0]=1000.+slot
            second=slot*RATE
            first=second*(1+40e-6)+10000+(1000 if slot>=180 else 0)
            payload=packet(slot,ns=slot*1000000000)
            for source,at in enumerate((first,second)):
                ref.offer_at(source,payload,at);native.offer(source,payload,at,wall[0])
                progress[source][0]=at+1000;native.progress(source,0,at+1000)
            ref.flush();native.flush(first,wall[0])
            assert native.packets==wire.packets,slot
        counts=np.zeros(7,dtype=np.uint64);mapping=np.zeros(3)
        native.lib.rfs_stats(native.handle,counts.ctypes.data,mapping.ctypes.data)
        assert counts[6]==1
        assert mapping[0]==1 and abs(mapping[1]-40e-6)<1e-10
    finally:native.close()


def test_disabled_secondary_does_not_hold_primary():
    native=Native(True)
    try:
        native.lib.rfs_enable_source.argtypes=[C.c_void_p,C.c_int,C.c_int]
        # Teach a mapping, then lose the partner after startup.
        for source in (0,1):native.offer(source,packet(1),0,1000)
        native.flush(0,1000,True);before=len(native.packets)
        native.offer(0,packet(2),500,1000.08)
        native.flush(500,1000.08);assert len(native.packets)==before
        native.lib.rfs_enable_source(native.handle,1,0)
        native.flush(500,1000.08);assert len(native.packets)==before+1
    finally:native.close()
