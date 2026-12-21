# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import tempfile
from pathlib import Path
from unittest.mock import patch
import numpy as np
from core.audio import pcm_replay,secret_replay,replay_spool
from test_secret_replay import packet,Decoder


def test_pcm_replay_sequence_matches_reference():
    rng=np.random.default_rng(78)
    a=pcm_replay.PcmReplayCall(3)
    with patch.object(pcm_replay,'create_spool',return_value=None):b=pcm_replay.PcmReplayCall(3)
    assert a._spool is not None
    try:
        for i in range(4000):
            if rng.integers(3):
                pcm=rng.integers(0,256,int(rng.choice([0,2,160,7680])),dtype=np.uint8).tobytes()
                a.append(pcm);b.append(pcm)
                a.last_append_at=b.last_append_at=100.
            else:assert a.take_pending()==b.take_pending()
            assert (a.pending_bytes,a.queued,a.ready,a._read_offset)==(b.pending_bytes,b.queued,b.ready,b._read_offset)
            assert a.playable(100.5,4,.5)==b.playable(100.5,4,.5)
            assert a._stream.seek(0,2)==b._stream.seek(0,2)
        a.finish();b.finish()
        while a.ready:assert a.take_pending()==b.take_pending()
        assert a._stream.seek(0,2)==b._stream.seek(0,2)==0
        a.append(b'ignored');assert not a.ready
    finally:a.close();b.close()
    assert a._stream.closed and not a._spool.handle


def test_secret_packet_history_matches_reference():
    a=secret_replay.SecretReplayCall(2,7,Decoder)
    with patch.object(secret_replay,'create_spool',return_value=None):b=secret_replay.SecretReplayCall(2,7,Decoder)
    assert a._spool is not None
    a.secret=b.secret=True
    try:
        for index in range(1,201):
            options={'hq_resampler':bool(index%2),'secret_live_buffer':True}
            a.append(packet(index),options);b.append(packet(index),options)
        a.finish();b.finish()
        assert a.pop() is None and b.pop() is None
        a.set_key(123);b.set_key(123)
        for _ in range(200):
            assert a.pop()==b.pop()
            assert (a.queued,a.read_count,a._read_offset)==(b.queued,b.read_count,b._read_offset)
        assert a.pop() is None and b.pop() is None
        assert a._stream.seek(0,2)==b._stream.seek(0,2)
    finally:a.close();b.close()


def test_peek_commit_failure_fallback_and_file_format():
    with tempfile.TemporaryFile() as stream:
        spool=replay_spool.create_spool(stream,False);assert spool is not None
        spool.append(b'ab');spool.append(b'cdef')
        before=spool.stats()
        data,next_offset=spool.peek();assert data==b'ab' and spool.stats()==before
        assert spool.peek()==(data,next_offset)
        try:spool.commit(next_offset+1)
        except OSError:pass
        else:raise AssertionError('invalid commit accepted')
        assert spool.stats()==before
        spool.commit(next_offset)
        spool.close()
        stream.seek(0);assert stream.read()==b'\x02\x00\x00\x00ab\x04\x00\x00\x00cdef'
    call=pcm_replay.PcmReplayCall(3)
    try:
        call.append(b'ab');call.append(memoryview(b'cd'))
        assert call._spool is None
        assert call.take_pending()==b'ab' and call.take_pending()==b'cd'
    finally:call.close()
    call=secret_replay.SecretReplayCall(2,7,Decoder)
    try:
        call.secret=True;call.set_key(123);call._spool.append(b'bad');call.written=1
        before=call._spool.stats()
        for _ in range(2):
            try:call.pop()
            except ValueError:pass
            else:raise AssertionError('invalid packet was accepted')
            assert call._spool.stats()==before and call.read_count==0 and call._read_offset==0
    finally:call.close()
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'read-only.bin';path.write_bytes(b'')
        with path.open('rb') as stream:
            spool=replay_spool.create_spool(stream,False);assert spool is not None
            try:
                before=spool.stats()
                try:spool.append(b'x')
                except OSError:pass
                else:raise AssertionError('read-only write succeeded')
                assert spool.stats()==before and path.stat().st_size==0
            finally:spool.close()
    with tempfile.TemporaryFile() as stream,patch.object(replay_spool,'library',return_value=None):
        assert replay_spool.create_spool(stream,True) is None


if __name__=='__main__':
    test_pcm_replay_sequence_matches_reference()
    test_secret_packet_history_matches_reference()
    test_peek_commit_failure_fallback_and_file_format()
    print('4000 PCM operations, 200 secret packets, format/commit/IO/fallback: exact; normal exit')
