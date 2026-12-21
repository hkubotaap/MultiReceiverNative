# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import random
from core.audio import recordings
from core.audio import recording_control as native
from core.audio.call_boundary import ChangeConfirm,trusted_user_code
from core.protocol.voice_codec import voice_codec,trusted_voice_control
from ipc.message_schema import VoiceBurstPacket


class FakeRecording:
    def __init__(self,data_dir,packet,frequency,now,*args,**kwargs):
        self.data_dir=Path(data_dir);self.frequency=frequency;self.last_at=now
        self.voice_codec=voice_codec(packet.quality);self.user_code=None
        self.header=bytearray(52);self.secret_session_id=None;self.events=[]
    def write(self,packet,pcm,now,*,key,session_id,options,control_confirmed):
        self.last_at=now
        if session_id is not None:self.secret_session_id=session_id
        q=packet.quality
        csm=str(q.get('csm','')).encode('utf-8')[:15]
        if csm:self.header[32:48]=csm.ljust(16,b'\0')
        if trusted_voice_control(q) and control_confirmed:
            self.header[48]=2 if packet.call_stat==1 else 1
            if self.user_code is None:self.user_code=trusted_user_code(q,True)
        self.events.append((packet.sequence,control_confirmed))


def worker(use_native):
    obj=recordings.RecordingWorker.__new__(recordings.RecordingWorker)
    obj.sessions={};obj.rejected_calls={};obj.skipped_calls=0;obj.error=None
    obj.changes=ChangeConfirm();obj.control=native.RecordingControl() if use_native else None
    obj.closed=[];obj._safe_close=lambda channel,recording,**kw:obj.closed.append((channel,recording.events[:]))
    obj._attach_radio=lambda *args:None
    return obj


def state(obj):
    pending=dict(obj.changes._pending);rejected=dict(obj.rejected_calls)
    if obj.control:
        for channel,buffer in obj.control.states.items():
            for i,name in enumerate(('codec','uc','mode')):
                value,count,present=native._PENDING.unpack_from(buffer.raw,i*16)
                if present:pending[(channel,name)]=((None,'ambe2','ralcwi')[value] if name=='codec' else value,count)
            at,csm,mode,present=native._REJECTED.unpack_from(buffer.raw,48)
            if present:rejected[channel]=(at,(csm.rstrip(b'\0'),mode or None))
    sessions={ch:(r.data_dir,r.frequency,r.last_at,r.voice_codec,r.user_code,bytes(r.header),
                  r.secret_session_id,r.events[:]) for ch,r in obj.sessions.items()}
    return sessions,pending,rejected,obj.closed,obj.skipped_calls


def test_12000_worker_transitions_exact_and_capability_promotion():
    rng=random.Random(917)
    a,b=worker(True),worker(False)
    assert a.control.dll is not None
    now=1000.
    with patch.object(recordings,'CallRecording',FakeRecording):
        for i in range(12000):
            channel=rng.randrange(5);now+=rng.choice([0,.01,.08,2,2.001])
            uc=rng.choice([None,0,1,511])
            # Unsupported input on one channel exports pending/rejected state
            # to the Python reference without losing other channels' state.
            if i==5000:channel=1;uc=2**100
            csm=rng.choice(['','station-a','station-b','\u53d7\u4fe1'])
            q={'codec':rng.choice(['ambe2','ralcwi']), 'csm':csm,
               'crc_ok':rng.random()>.15,'parity_ok':rng.random()>.1,
               'sacch':{'UserCode':uc,'MsgType':rng.choice([0,1,2,10])}}
            if i==5000:q.update(crc_ok=True,parity_ok=True,sacch={'UserCode':uc,'MsgType':1})
            packet=VoiceBurstPacket(i,channel,rng.randrange(2),0,0,1,b'x'*36,q)
            options={'data_dir':rng.choice(['one','one','two']),
                     'max_recordings':rng.choice([0,1,2,3]),
                     'frequencies':{str(ch):rng.choice([100,200]) for ch in range(5)},
                     'recording':rng.random()>.005}
            item=(packet,None,options,now,0,rng.choice([None,1,2]))
            a._handle(item);b._handle(item)
            assert state(a)==state(b),(i,state(a),state(b))
    assert 1 in a.control.reference


def test_old_dll_and_required_override():
    with patch.object(native,'library',lambda:None):assert native.RecordingControl().dll is None
    obj=worker(True);obj.changes.required=3
    packet=VoiceBurstPacket(0,1,0,0,0,1,b'x'*36,{})
    assert obj.control.decide(obj,packet,{'data_dir':'one'},0,None,0,{},0,None) is None
    assert 1 in obj.control.reference


def test_actual_recordings_and_boundaries_byte_exact():
    import tempfile,time
    import numpy as np
    from types import SimpleNamespace
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder);now=time.time()
        a=recordings.RecordingWorker(native_control=True)
        b=recordings.RecordingWorker(native_control=False)
        assert a.control.dll is not None
        try:
            with patch.object(recordings.uuid,'uuid4',lambda:SimpleNamespace(hex='c'*32)):
                for i in range(240):
                    channel=2 if i%7 else 3
                    secret=1 if 40<=i<100 else 0
                    q={'codec':'ambe2','csm':'\u53d7\u4fe1' if i<170 else 'new station',
                       'crc_ok':i%11!=0,'parity_ok':True,
                       'sacch':{'UserCode':137 if i<120 else 138,'MsgType':1}}
                    packet=VoiceBurstPacket(i,channel,secret,0,0,1,bytes(range(36)),q)
                    pcm=np.arange(640,dtype=np.int16)
                    for obj,name in ((a,'native'),(b,'reference')):
                        obj.submit(packet,pcm,{'data_dir':str(root/name),
                            'frequencies':{'2':351200000,'3':351300000},'max_recordings':1},
                            now+i*.08,key=0,session_id=1 if i<150 else 2)
                a.close();b.close()
        finally:
            if a.thread.is_alive():a.close()
            if b.thread.is_alive():b.close()
        assert a.error is None and b.error is None
        assert not a.thread.is_alive() and not b.thread.is_alive()
        assert a.skipped_calls==b.skipped_calls
        def files(name):
            parent=root/name
            return {str(p.relative_to(parent)):p.read_bytes() for area in ('raw','edu','rec')
                    for p in (parent/area).rglob('*') if p.is_file()}
        assert files('native')==files('reference')
        assert len(list((root/'native'/'raw').rglob('*.t98raw')))>3


def test_pending_and_rejection_survive_channel_fallback():
    def burst(seq,uc=10,mode=0,codec='ambe2'):
        return VoiceBurstPacket(seq,1,mode,0,0,1,b'x'*36,
            {'codec':codec,'csm':'station','sacch':{'UserCode':uc,'MsgType':1}})
    a,b=worker(True),worker(False)
    options={'data_dir':'one','max_recordings':0}
    with patch.object(recordings,'CallRecording',FakeRecording):
        for i,packet in enumerate((burst(0),burst(1,11,1),burst(2,2**100,1))):
            item=(packet,None,options,1+i*.08,0,None)
            a._handle(item);b._handle(item)
            assert state(a)==state(b)
        assert 1 in a.control.reference
        a,b=worker(True),worker(False)
        for obj in (a,b):obj.sessions[2]=FakeRecording('one',burst(0),0,1)
        options={'data_dir':'one','max_recordings':1}
        for i,packet in enumerate((burst(0),burst(1,codec='unsupported'))):
            item=(packet,None,options,1+i*.08,0,None)
            a._handle(item);b._handle(item)
            assert state(a)==state(b)
        assert 1 in a.control.reference and 1 in a.rejected_calls


if __name__=='__main__':
    test_12000_worker_transitions_exact_and_capability_promotion()
    test_old_dll_and_required_override()
    test_actual_recordings_and_boundaries_byte_exact()
    test_pending_and_rejection_survive_channel_fallback()
    print('12000 native/reference worker transitions and fallback state: exact')
