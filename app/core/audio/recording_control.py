# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""One batched recording-policy transition, with per-channel capability fallback."""
import ctypes as ct
from pathlib import Path
import struct
from core.audio.listening_dsp import library
from core.audio.call_boundary import trusted_user_code
from core.protocol.voice_codec import AMBE2,RALCWI,voice_codec,trusted_voice_control

_INPUT=struct.Struct('<ddqq7I16s16s')
_PENDING=struct.Struct('<qII')
_REJECTED=struct.Struct('<d16siI')
_CODECS={None:0,AMBE2:1,RALCWI:2}
REJECT,CLOSE,OPEN,CONFIRMED,SKIPPED=1,2,4,8,16


class RecordingControl:
    def __init__(self):
        dll=library()
        self.dll=None;self.states={};self.reference=set();self.paths={}
        if (dll is not None and hasattr(dll,'listening_dsp_record_control')
                and dll.listening_dsp_record_control_state_size()==80
                and dll.listening_dsp_record_control_input_size()==_INPUT.size):
            self.dll=dll
            self._transition=ct.PYFUNCTYPE(ct.c_uint32,ct.c_void_p,ct.c_void_p)(
                ct.cast(dll.listening_dsp_record_control,ct.c_void_p).value)

    def fallback(self,worker,channel):
        self.paths.pop(channel,None)
        state=self.states.pop(channel,None)
        if state is not None:
            for index,name in enumerate(('codec','uc','mode')):
                value,count,present=_PENDING.unpack_from(state.raw,index*16)
                if present:
                    if name=='codec':value=(None,AMBE2,RALCWI)[value]
                    worker.changes._pending[(channel,name)]=(value,count)
            at,csm,mode,present=_REJECTED.unpack_from(state.raw,48)
            if present:worker.rejected_calls[channel]=(at,(csm.rstrip(b'\0'),mode or None))
        self.reference.add(channel)
        return None

    def decide(self,worker,packet,options,now,previous,frequency,quality,limit,packet_session):
        channel=packet.channel_id
        if self.dll is None or channel in self.reference:return None
        codec=voice_codec(quality)
        trusted=trusted_voice_control(quality)
        user=trusted_user_code(quality,trusted)
        last=previous.last_at if previous else 0
        current_user=previous.user_code if previous else None
        current_codec=previous.voice_codec if previous else None
        # Unsupported public values preserve their Python equality semantics.
        if (type(codec) not in (str,type(None)) or codec not in _CODECS
                or type(current_codec) not in (str,type(None)) or current_codec not in _CODECS
                or worker.changes.required!=2
                or user is not None and not -(2**63)<=user<2**63
                or current_user is not None and (type(current_user) is not int or not -(2**63)<=current_user<2**63)
                or type(now) not in (float,int) or type(now) is int and abs(now)>2**53
                or previous is not None and (type(last) not in (float,int)
                    or type(last) is int and abs(last)>2**53)
                or len(worker.sessions)>0xffffffff):return self.fallback(worker,channel)
        csm=str(quality.get('csm','')).encode('utf-8')[:15]
        current_csm=bytes(previous.header[32:48]).rstrip(b'\0') if previous else b''
        if b'\0' in csm or b'\0' in current_csm:return self.fallback(worker,channel)
        mode=2 if packet.call_stat==1 else 1
        flags=bool(previous)|(4 if current_user is not None else 0)|(8 if user is not None else 0)
        if previous:
            path=options['data_dir']
            cached=self.paths.get(channel)
            if cached is not None and cached[0] is previous and cached[1] is path:
                changed=cached[2]
            else:
                changed=previous.data_dir!=Path(path)
                if type(path) in (str,Path):self.paths[channel]=(previous,path,changed)
            if changed:flags|=16
            if previous.frequency!=frequency:flags|=32
            if (previous.header[48]!=0 and packet_session is not None
                    and previous.secret_session_id not in (None,packet_session)):flags|=64
        try:
            payload=_INPUT.pack(now,last,current_user or 0,user or 0,
                flags,_CODECS[current_codec],_CODECS[codec],previous.header[48] if previous else 0,
                mode if trusted else 0,len(worker.sessions),limit,current_csm,csm)
        except (OverflowError,struct.error):return self.fallback(worker,channel)
        state=self.states.get(channel)
        if state is None:state=self.states[channel]=ct.create_string_buffer(80)
        return self._transition(state,ct.c_char_p(payload))
