# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Repair counts/header/timeline policy, combined with native staged-output calls."""
import ctypes as ct
from core.audio.repair_output import Wave


class RepairJob:
    def __init__(self,output,header,samples):
        self.output=None;self.frames=0;self.waiting=0;self.pending_wait=False;self.samples=samples
        if isinstance(output,Wave):
            owner=output.output;dll=owner.dll
            if (hasattr(dll,'listening_dsp_repair_job_begin') and type(samples) is int
                    and 0<=samples<2**64):
                if dll.listening_dsp_repair_job_begin(owner.handle,ct.c_char_p(header),len(header),samples):
                    raise ValueError('Expected a closed secret T98RAW03 recording')
                address=dll.listening_dsp_repair_job_progress(owner.handle)
                if not address:raise RuntimeError('Missing native repair job state')
                owner.job_status=(ct.c_uint64*3).from_address(address);owner.job_native=True
                self.output=owner
        if self.output is None:
            if len(header)!=52 or header[:8]!=b'T98RAW03' or header[48]!=2:
                raise ValueError('Expected a closed secret T98RAW03 recording')
    @property
    def index(self):
        if self.output is None:return self.frames
        values=self.output.job_status if self.output.handle else self.output.job_saved
        return values[0]
    @property
    def waited(self):
        if self.output is None:return bool(self.waiting)
        values=self.output.job_status if self.output.handle else self.output.job_saved
        return bool(values[1])
    def capture(self,previous):
        waited=previous.get('reason') in ('Key required','Call state pending')
        if self.output is None:self.pending_wait=waited
        else:self.output.job_waited=waited
    def complete_frame(self):
        # Native count commits with PCM+metadata, which immediately follows.
        if self.output is None:
            self.frames+=1;self.waiting+=self.pending_wait;self.pending_wait=False
    def check(self,tail):
        if self.output is None:
            bad=bool(tail) or self.frames*640!=self.samples
        else:bad=self.output.dll.listening_dsp_repair_job_check(self.output.handle,bool(tail))
        if bad:raise ValueError('Recording timeline changed')


_NATIVE_CAPTURE = RepairJob.capture
_NATIVE_COMPLETE = RepairJob.complete_frame
_NATIVE_INDEX = RepairJob.index
