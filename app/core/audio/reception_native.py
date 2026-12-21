# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""C reception counters/ring; metadata and legacy mutable views stay in Python."""
import ctypes as ct
import math

from core.audio import listening_dsp


class State(ct.Structure):
    _fields_ = [("counts",ct.c_uint64*7),("max_gap_ms",ct.c_uint64),
                ("head",ct.c_uint32),("count",ct.c_uint32),("window",ct.c_uint8*100)]


class NativeReception:
    def __init__(self,dll):
        self.dll,self.state,self.rates=dll,State(),(ct.c_double*2)(math.nan,math.nan)
        dll.listening_dsp_reception_size.restype=ct.c_uint32
        if dll.listening_dsp_reception_size()!=ct.sizeof(State):
            raise ValueError("Reception state layout mismatch")
        dll.listening_dsp_reception.argtypes=[ct.POINTER(State),ct.c_int,ct.c_uint64,ct.c_int32,
            ct.c_int,ct.c_void_p,ct.c_uint32,ct.POINTER(ct.c_double)]
        dll.listening_dsp_reception.restype=ct.c_int

    def observe(self,quality,bad_blocks):
        missed=quality.get("missed")
        known=type(missed) is int and missed>=0
        if known and missed>=2**64:return False
        mode=quality.get("mode",3)
        mode=mode if type(mode) is int and mode in (0,1,2,3,4) else -1
        bad=(ct.c_uint8*len(bad_blocks))(*(2 if value is None else int(bool(value)) for value in bad_blocks))
        return self.dll.listening_dsp_reception(ct.byref(self.state),known,missed if known else 0,
            mode,bool(quality.get("parity_ok",True)),bad,len(bad),self.rates)==0

    def values(self):
        s=self.state
        return [None if s.window[(s.head+i)%100]==2 else int(s.window[(s.head+i)%100]) for i in range(s.count)]

    @property
    def percent(self):return None if math.isnan(self.rates[0]) else self.rates[0]

    @property
    def short_percent(self):return None if math.isnan(self.rates[1]) else self.rates[1]


def create():
    dll=listening_dsp.library()
    return NativeReception(dll) if dll is not None and hasattr(dll,"listening_dsp_reception") else None
