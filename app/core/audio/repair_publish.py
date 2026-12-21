# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Native closed-call repair policy and staged WAV/EDU publication."""
import ctypes as ct
import os
from core.audio.listening_dsp import library
from core.protocol.voice_codec import AMBE2


def reference_route(recording):
    if (recording.voice_codec!=AMBE2 or not recording.kept
            or not recording.key_waited or recording.header[48]!=2):return 0
    if recording.decryption_key:return 1
    return 2 if recording.secret_session_id is not None else 0


def repair_route(recording):
    dll=library()
    if dll is None or not hasattr(dll,'listening_dsp_repair_route'):return reference_route(recording)
    # Canonical recorder fields are safe to normalize together. Alternate
    # adapters retain the reference's lazy attribute/truth-value evaluation.
    try:
        codec,kept,waited,header,key,session=(recording.voice_codec,recording.kept,
            recording.key_waited,recording.header,recording.decryption_key,recording.secret_session_id)
    except AttributeError:return reference_route(recording)
    if (type(codec) is not str or type(kept) is not bool or type(waited) is not bool
            or type(header) not in (bytes,bytearray) or len(header)<49 or type(key) is not int
            or type(session) not in (int,type(None))):return reference_route(recording)
    flags=(codec==AMBE2)|(int(kept)<<1)|(int(waited)<<2)|(int(header[48]==2)<<3)
    flags|=(int(bool(key))<<4)|(int(session is not None)<<5)
    return dll.listening_dsp_repair_route(flags)


def publish_repair(wav,edu,wav_stage,edu_stage,backup,temporary):
    dll=library()
    if dll is None or not hasattr(dll,'listening_dsp_repair_publish'):return False
    paths=[os.fspath(p) for p in (wav,edu,wav_stage,edu_stage,backup)]
    if any(not isinstance(p,str) or '\0' in p for p in paths):return False
    paths=[os.path.abspath(p) for p in paths]
    phase,rollback=ct.c_uint32(),ct.c_uint32()
    error=dll.listening_dsp_repair_publish(*paths,ct.byref(phase),ct.byref(rollback))
    if phase.value==4:
        temporary.discard(backup)
        raise RuntimeError(f'Original WAV retained at {backup}; rollback failed') from ct.WinError(rollback.value)
    if error:
        exc=ct.WinError(error)
        source,target={1:(paths[0],paths[4]),2:(paths[2],paths[0]),3:(paths[3],paths[1])}.get(phase.value,(None,None))
        exc.filename=source;exc.filename2=target
        raise exc
    return True
