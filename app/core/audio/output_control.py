# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""One output-loop state transition boundary. Caller holds the worker condition."""
import ctypes as ct
from pathlib import Path
from core.audio.library_audio import library

OPEN,FAILURE,SUCCESS=1,2,3
CLEAR,PUBLISH,CLOSE,RETRY=1,2,4,8
_FIELDS=('stream_open_count','stream_reopen_count','write_calls','write_bytes','write_failures','underflow_count')


class WriteState(ct.Structure):
    _fields_=[(name,ct.c_uint64) for name in ('opens','reopens','writes','bytes','failures','underflows','streak')]


class OutputControl:
    def __init__(self):
        self.streak=0
        self.state=WriteState()
        self.dll=None
        if (Path(__file__).with_name('native')/'library_audio.json').is_file():
            dll=library()
            if (hasattr(dll,'library_audio_write_transition')
                    and dll.library_audio_write_state_size()==ct.sizeof(WriteState)):self.dll=dll

    def transition(self,worker,event,bytes=0,underflow=False,threshold=1,now=0.,gain=0.):
        if event not in (OPEN,FAILURE,SUCCESS):raise ValueError('Invalid output event')
        values=[getattr(worker,name) for name in _FIELDS]+[self.streak]
        if (self.dll is not None and all(type(v) is int and 0<=v<2**64 for v in values)
                and type(bytes) is int and 0<=bytes<=2**53 and type(threshold) is int and -(2**63)<=threshold<2**63):
            for (name,_),value in zip(WriteState._fields_,values):setattr(self.state,name,value)
            action,until=ct.c_uint32(),ct.c_double()
            if not self.dll.library_audio_write_transition(ct.byref(self.state),event,bytes,bool(underflow),
                    threshold,now,gain,ct.byref(action),ct.byref(until)):
                for name,(field,_) in zip(_FIELDS,WriteState._fields_):setattr(worker,name,getattr(self.state,field))
                self.streak=self.state.streak
                return action.value,until.value
        # Preserve arbitrary-sized public counters and older distributions.
        if event==OPEN:
            if worker.stream_open_count>0:worker.stream_reopen_count+=1
            worker.stream_open_count+=1
            return 0,0.
        if event==FAILURE:
            worker.write_failures+=1;self.streak=0
            return CLOSE|RETRY,0.
        worker.write_calls+=1;worker.write_bytes+=bytes
        action,until=CLEAR,0.
        if gain>0:action|=PUBLISH;until=now+max(.3,bytes/96000)
        if underflow:
            worker.underflow_count+=1;self.streak+=1
            if self.streak>=threshold:action|=CLOSE;self.streak=0
        else:self.streak=0
        return action,until
