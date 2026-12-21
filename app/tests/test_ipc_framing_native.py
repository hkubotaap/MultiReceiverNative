# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import errno
import random
import socket
from unittest.mock import patch
from ipc.transport import _tcp as tcp
from ipc.transport import native_framing as native


def make(limit=tcp._MAX_MESSAGE_BYTES):
    buffer=native.receive_buffer(limit);assert isinstance(buffer,native.ReceiveBuffer);return buffer


def drain(buffer):
    result=[]
    while True:
        message=tcp._pop_message(buffer)
        if message is None:return result
        result.append(message)


def test_random_chunks_messages_and_owned_payloads_exact():
    rng=random.Random(819);messages=[rng.randbytes(rng.choice((0,1,9,36,160,500,8192))) for _ in range(3000)]
    wire=b''.join(tcp._frame(message) for message in messages)
    candidate,reference=make(),bytearray();a=[];b=[];offset=0
    while offset<len(wire):
        size=rng.randrange(1,65537);chunk=wire[offset:offset+size];offset+=len(chunk)
        candidate+=chunk;reference+=chunk
        a.extend(drain(candidate));b.extend(drain(reference))
        assert len(candidate)==len(reference)
    assert a==b==messages
    # Already returned payloads must survive subsequent native compaction.
    for _ in range(50):candidate+=tcp._frame(b'other');assert drain(candidate)==[b'other']
    assert a==messages


def test_fragmented_prefix_zero_frame_and_deferred_bad_length():
    candidate=make(8)
    with patch.object(tcp,'_MAX_MESSAGE_BYTES',8):
        reference=bytearray();wire=tcp._frame(b'')+tcp._frame(b'abc')+(9).to_bytes(4,'big')
        a=[];b=[]
        for byte in wire:
            chunk=bytes([byte]);candidate+=chunk;reference+=chunk
            for buffer,output in ((candidate,a),(reference,b)):
                try:output.extend(drain(buffer))
                except OSError as exc:assert exc.errno==errno.EMSGSIZE
        assert a==b==[b'',b'abc']
        candidate=make(8);candidate+=tcp._frame(b'valid')+(9).to_bytes(4,'big')
        assert candidate.pop_message()==b'valid'
        try:candidate.pop_message()
        except OSError as exc:assert exc.errno==errno.EMSGSIZE
        else:raise AssertionError('invalid prefix not reported')


def test_loopback_receiver_keeps_good_message_before_bad_prefix():
    receiver=tcp.UdsSeqpacketReceiver('127.0.0.1:0')
    client=socket.create_connection(receiver.listener.getsockname())
    try:
        client.sendall(tcp._frame(b'good')+(tcp._MAX_MESSAGE_BYTES+1).to_bytes(4,'big'))
        assert receiver.recv(timeout_ms=1000)==b'good'
        assert receiver.recv(timeout_ms=20) is None
        assert not receiver.clients
    finally:client.close();receiver.close()


def test_loopback_fragmented_messages_and_old_dll():
    receiver=tcp.UdsSeqpacketReceiver('127.0.0.1:0')
    client=socket.create_connection(receiver.listener.getsockname())
    try:
        wire=tcp._frame(b'')+tcp._frame(b'payload')+tcp._frame(b'next')
        for part in (wire[:2],wire[2:7],wire[7:]):client.sendall(part)
        assert [receiver.recv(timeout_ms=1000) for _ in range(3)]==[b'',b'payload',b'next']
        assert any(isinstance(buffer,native.ReceiveBuffer) for buffer in receiver._buffers.values())
    finally:client.close();receiver.close()
    with patch.object(native,'library',lambda:None):
        buffer=native.receive_buffer(8);assert isinstance(buffer,bytearray)
        buffer+=tcp._frame(b'old');assert drain(buffer)==[b'old']


def test_large_completed_frame_releases_native_storage():
    size=1024*1024;candidate=make(size);payload=b'x'*size
    wire=size.to_bytes(4,'big')+payload
    for offset in range(0,len(wire),65536):candidate+=wire[offset:offset+65536]
    assert candidate.dll.ipc_framing_storage(candidate.handle)<65536
    assert candidate.pop_message()==payload and candidate.pop_message() is None


def test_push_client_receives_native_frames_and_deferred_error():
    server=tcp.UdsSeqpacketServer('127.0.0.1:0')
    host,port=server.listener.getsockname()
    client=tcp.UdsSeqpacketClient(f'{host}:{port}',connect_timeout=2.)
    try:
        assert client.try_recv() is None
        assert server._accept_client()
        server.client.sendall(tcp._frame(b'')+tcp._frame(b'next')+(tcp._MAX_MESSAGE_BYTES+1).to_bytes(4,'big'))
        assert client.recv()==b'' and client.recv()==b'next'
        try:client.recv()
        except OSError as exc:assert exc.errno==errno.EMSGSIZE
        else:raise AssertionError('client swallowed malformed frame')
    finally:client.close();server.close()


if __name__=='__main__':
    test_random_chunks_messages_and_owned_payloads_exact()
    test_fragmented_prefix_zero_frame_and_deferred_bad_length()
    test_loopback_receiver_keeps_good_message_before_bad_prefix()
    test_loopback_fragmented_messages_and_old_dll()
    test_large_completed_frame_releases_native_storage()
    test_push_client_receives_native_frames_and_deferred_error()
    print('3000 IPC messages, fragmented prefixes, deferred errors, owned bytes and loopback: exact')
