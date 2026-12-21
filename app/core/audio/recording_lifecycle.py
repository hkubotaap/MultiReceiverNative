# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Retention and owned-file publication; all file writers must already be closed."""
import ctypes as ct
import os
from core.audio.listening_dsp import library


def keep_recording(recording,discard):
    dll=library()
    values=(recording.samples_written,recording.minimum_samples,recording.frames,recording.crc_ok_frames)
    percent=recording.min_crc_percent
    if (dll is not None and hasattr(dll,'listening_dsp_record_keep')
            and all(type(n) is int and 0<=n<2**64 for n in values) and type(percent) is int and 0<=percent<=100):
        result=ct.c_int32()
        if not dll.listening_dsp_record_keep(*values,percent,bool(discard),ct.byref(result)):return bool(result.value)
    low=percent and recording.crc_ok_frames*100<percent*recording.frames
    return not (discard or recording.samples_written<recording.minimum_samples or low)


def finalize_recording(recording,kept):
    dll=library()
    if dll is None or not hasattr(dll,'listening_dsp_record_finalize'):return False
    publish=bool(kept and recording.pending_dir)
    if not kept:sources=list(recording._created_paths);destinations=[]
    elif publish:
        pairs=[(s,d) for s,d in zip((recording.path,recording.edu_path,recording.wav_path),recording.final_paths)
               if s in recording._created_paths]
        sources=[s for s,d in pairs];destinations=[d for s,d in pairs]
    else:sources=[];destinations=[]
    source_names=[os.path.abspath(os.fspath(p)) for p in sources]
    destination_names=[os.path.abspath(os.fspath(p)) for p in destinations]
    if len(sources)>0xffffffff:return False
    src=(ct.c_wchar_p*len(sources))(*source_names)
    dst=(ct.c_wchar_p*len(destinations))(*destination_names)
    pending=os.path.abspath(os.fspath(recording.pending_dir)) if recording.pending_dir else None
    completed=ct.c_uint32()
    error=dll.listening_dsp_record_finalize(src,dst,len(sources),publish,pending,20,50,ct.byref(completed))
    if publish and completed.value==len(sources):
        # The old path updated public filenames before removing the empty directory.
        recording.path,recording.edu_path,recording.wav_path=recording.final_paths
    if error:
        # Preserve the OS exception class (PermissionError/FileExistsError/etc.).
        exc=ct.WinError(error)
        if completed.value<len(sources):
            exc.filename=source_names[completed.value]
            if publish:exc.filename2=destination_names[completed.value]
        else:exc.filename=pending
        raise exc
    return True
