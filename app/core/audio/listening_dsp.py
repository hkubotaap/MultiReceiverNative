# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Caller-owned C DSP buffers behind the existing recording listening controls."""
import ctypes as ct
from functools import lru_cache
import hashlib
import json
import os
import math
from pathlib import Path

import numpy as np


@lru_cache(maxsize=1)
def library():
    folder = Path(__file__).with_name("native")
    manifest_path = folder / "listening_dsp.json"
    if os.name != "nt" or not manifest_path.is_file():
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    name = manifest["library"]
    if manifest.get("abi") != 1 or Path(name).name != name or Path(name).suffix.lower() != ".dll":
        raise ValueError("Invalid listening DSP manifest")
    path = folder / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"]:
        raise ValueError("Listening DSP hash mismatch")
    dll = ct.CDLL(str(path))
    dll.listening_dsp_abi.restype = ct.c_uint32
    if dll.listening_dsp_abi() != 1:
        raise ValueError("Unsupported listening DSP ABI")
    dll.listening_dsp_agc.argtypes = [ct.c_void_p, ct.c_uint32, ct.c_uint32, ct.c_void_p,
                                     ct.c_void_p, ct.c_uint64, ct.c_void_p]
    dll.listening_dsp_chain.argtypes = [ct.c_void_p, ct.c_uint32, ct.c_void_p, ct.c_uint32,
                                       ct.c_double, ct.c_void_p, ct.c_uint64, ct.c_void_p]
    dll.listening_dsp_noise.argtypes = [ct.c_uint32, ct.c_double, ct.c_double, ct.c_void_p,
        ct.POINTER(ct.c_uint32), ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_uint64, ct.c_void_p]
    dll.listening_dsp_noise.restype = ct.c_int
    dll.listening_dsp_agc.restype = dll.listening_dsp_chain.restype = ct.c_int
    if hasattr(dll, "listening_dsp_speech"):
        dll.listening_dsp_speech.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_uint64,
                                           ct.c_void_p, ct.c_uint64, ct.c_void_p]
        dll.listening_dsp_speech.restype = ct.c_int
    signatures = {
        "quality_target": [ct.c_void_p, ct.c_void_p],
        "quality_gain": [ct.c_void_p, ct.c_void_p, ct.c_uint64, ct.c_uint32, ct.c_void_p],
        "upsample": [ct.c_void_p, ct.c_uint64, ct.c_uint32, ct.c_void_p, ct.c_uint32,
                     ct.c_void_p, ct.POINTER(ct.c_int32), ct.c_void_p],
        "pitch_push": [ct.c_void_p, ct.c_uint32, ct.c_void_p, ct.c_void_p, ct.c_uint64,
                       ct.c_void_p, ct.c_void_p, ct.POINTER(ct.c_uint32)],
        "voice_statistics": [ct.c_void_p, ct.c_void_p],
        "key_quality": [ct.c_void_p, ct.c_uint32, ct.c_int, ct.c_int, ct.c_int, ct.POINTER(ct.c_int32)],
        "receive_prepare": [ct.c_void_p, ct.c_int, ct.c_uint32, ct.c_void_p],
        "output_duck": [ct.c_void_p, ct.c_uint32, ct.c_void_p, ct.c_uint32, ct.c_int,
                        ct.c_double, ct.c_double, ct.POINTER(ct.c_double), ct.c_void_p],
        "output_select": [ct.c_void_p, ct.c_void_p, ct.c_uint32, ct.c_int, ct.c_int,
                          ct.c_int64, ct.c_void_p, ct.POINTER(ct.c_int64)],
        "output_ready": [ct.c_void_p, ct.c_void_p, ct.c_uint32, ct.c_double, ct.c_void_p],
        "output_limit": [ct.c_void_p, ct.POINTER(ct.c_uint32), ct.c_uint32, ct.c_void_p, ct.c_uint32,
                         ct.c_void_p, ct.c_uint32, ct.c_int64, ct.c_double, ct.c_double],
        "mix": [ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_uint32, ct.c_float, ct.c_void_p, ct.c_void_p, ct.c_uint64],
        "block_policy": [ct.c_uint32, ct.c_int, ct.c_int64, ct.c_void_p],
        "packet_gate": [ct.c_int, ct.c_int, ct.c_double, ct.c_double, ct.c_uint32, ct.c_void_p],
        "pending_loss": [ct.c_int64, ct.c_int64, ct.c_int64, ct.POINTER(ct.c_int64)],
        "decay": [ct.c_void_p, ct.c_void_p, ct.c_uint64, ct.c_int, ct.POINTER(ct.c_int64), ct.c_void_p],
        "voice_policy": [ct.c_int, ct.c_int, ct.c_int, ct.c_int64, ct.c_int, ct.c_void_p],
        "pitch_fill": [ct.c_void_p, ct.c_uint32, ct.c_void_p, ct.c_uint64, ct.c_int, ct.c_void_p],
        "recovery": [ct.c_int, ct.c_int, ct.c_int, ct.c_int64, ct.c_int64, ct.c_double,
                     ct.c_double, ct.c_int64, ct.POINTER(ct.c_int64), ct.POINTER(ct.c_int32)],
        "pitch_estimate": [ct.c_void_p,ct.c_uint32,ct.c_void_p,ct.c_uint32,ct.c_uint32,
                           ct.c_uint32,ct.c_uint32,ct.POINTER(ct.c_uint32)],
    }
    for suffix, args in signatures.items():
        function = getattr(dll, "listening_dsp_" + suffix, None)
        if function is not None:
            function.argtypes, function.restype = args, ct.c_int
    if hasattr(dll, "listening_dsp_repair_stages_create"):
        dll.listening_dsp_repair_stages_create.argtypes=[]
        dll.listening_dsp_repair_stages_create.restype=ct.c_void_p
        dll.listening_dsp_repair_stages_add.argtypes=[ct.c_void_p,ct.c_wchar_p,ct.c_wchar_p,ct.POINTER(ct.c_uint32)]
        dll.listening_dsp_repair_stages_add.restype=ct.c_wchar_p
        dll.listening_dsp_repair_stages_keep.argtypes=[ct.c_void_p,ct.c_wchar_p]
        dll.listening_dsp_repair_stages_keep.restype=None
        dll.listening_dsp_repair_stages_destroy.argtypes=[ct.c_void_p]
        dll.listening_dsp_repair_stages_destroy.restype=None
    if hasattr(dll, "listening_dsp_repair_snapshot_create"):
        dll.listening_dsp_repair_snapshot_create.argtypes=[ct.POINTER(ct.c_wchar_p),ct.POINTER(ct.c_uint32)]
        dll.listening_dsp_repair_snapshot_create.restype=ct.c_void_p
        dll.listening_dsp_repair_snapshot_values.argtypes=[ct.c_void_p]
        dll.listening_dsp_repair_snapshot_values.restype=ct.c_void_p
        dll.listening_dsp_repair_snapshot_check.argtypes=[ct.c_void_p,ct.POINTER(ct.c_wchar_p),ct.POINTER(ct.c_uint32)]
        dll.listening_dsp_repair_snapshot_check.restype=ct.c_int
        dll.listening_dsp_repair_snapshot_destroy.argtypes=[ct.c_void_p]
        dll.listening_dsp_repair_snapshot_destroy.restype=None
    if hasattr(dll,"listening_dsp_repair_source_stamps"):
        dll.listening_dsp_repair_source_stamps.argtypes=[ct.POINTER(ct.c_wchar_p),ct.c_uint32,ct.POINTER(ct.c_uint64)]
        dll.listening_dsp_repair_source_stamps.restype=ct.c_uint32
        dll.listening_dsp_repair_wave_frames.argtypes=[ct.c_wchar_p,ct.POINTER(ct.c_uint64),ct.POINTER(ct.c_uint32)]
        dll.listening_dsp_repair_wave_frames.restype=ct.c_int
    if hasattr(dll,"listening_dsp_repair_job_begin"):
        dll.listening_dsp_repair_job_begin.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_uint64,ct.c_uint64]
        dll.listening_dsp_repair_job_begin.restype=ct.c_int
        dll.listening_dsp_repair_job_progress.argtypes=[ct.c_void_p];dll.listening_dsp_repair_job_progress.restype=ct.c_void_p
        dll.listening_dsp_repair_job_row.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_uint64,ct.c_void_p,ct.c_uint64,ct.c_uint32]
        dll.listening_dsp_repair_job_row.restype=ct.c_uint32
        dll.listening_dsp_repair_job_check.argtypes=[ct.c_void_p,ct.c_int];dll.listening_dsp_repair_job_check.restype=ct.c_int
    if hasattr(dll,"listening_dsp_file_read"):
        dll.listening_dsp_file_read.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_uint64,ct.POINTER(ct.c_uint64)]
        dll.listening_dsp_file_read.restype=ct.c_int
    if hasattr(dll,"listening_dsp_repair_output_create"):
        dll.listening_dsp_repair_output_create.argtypes=[ct.c_void_p,ct.c_void_p,ct.POINTER(ct.c_uint32)]
        dll.listening_dsp_repair_output_create.restype=ct.c_void_p
        dll.listening_dsp_repair_output_destroy.argtypes=[ct.c_void_p];dll.listening_dsp_repair_output_destroy.restype=None
        for suffix in ('pcm','text'):
            fn=getattr(dll,'listening_dsp_repair_output_'+suffix)
            fn.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_uint64];fn.restype=ct.c_uint32
        if hasattr(dll,'listening_dsp_repair_output_row'):
            dll.listening_dsp_repair_output_row.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_uint64,ct.c_void_p,ct.c_uint64]
            dll.listening_dsp_repair_output_row.restype=ct.c_uint32
        dll.listening_dsp_repair_output_finish.argtypes=[ct.c_void_p]
        dll.listening_dsp_repair_output_finish.restype=ct.c_uint32
    if hasattr(dll,"listening_dsp_repair_publish"):
        dll.listening_dsp_repair_publish.argtypes=[ct.c_wchar_p]*5+[ct.POINTER(ct.c_uint32),ct.POINTER(ct.c_uint32)]
        dll.listening_dsp_repair_publish.restype=ct.c_uint32
        dll.listening_dsp_repair_route.argtypes=[ct.c_uint32];dll.listening_dsp_repair_route.restype=ct.c_uint32
    if hasattr(dll,"listening_dsp_idle_create"):
        dll.listening_dsp_idle_create.argtypes=[ct.POINTER(ct.c_double)];dll.listening_dsp_idle_create.restype=ct.c_void_p
        dll.listening_dsp_idle_destroy.argtypes=[ct.c_void_p];dll.listening_dsp_idle_destroy.restype=None
        dll.listening_dsp_idle_add.argtypes=[ct.c_void_p,ct.c_uint64,ct.c_void_p]
        dll.listening_dsp_idle_drop.argtypes=[ct.c_void_p,ct.c_uint64]
        dll.listening_dsp_idle_expired.argtypes=[ct.c_void_p,ct.c_double,ct.POINTER(ct.c_void_p),ct.POINTER(ct.c_uint64)]
        for suffix in ('add','drop','expired'):getattr(dll,'listening_dsp_idle_'+suffix).restype=ct.c_int
    if hasattr(dll,"listening_dsp_repair_wait_create"):
        dll.listening_dsp_repair_wait_create.argtypes=[];dll.listening_dsp_repair_wait_create.restype=ct.c_void_p
        dll.listening_dsp_repair_wait_destroy.argtypes=[ct.c_void_p];dll.listening_dsp_repair_wait_destroy.restype=None
        dll.listening_dsp_repair_wait_add.argtypes=[ct.c_void_p,ct.c_uint64,ct.c_uint64,ct.c_double]
        dll.listening_dsp_repair_wait_drop.argtypes=[ct.c_void_p,ct.c_uint64]
        dll.listening_dsp_repair_wait_expire.argtypes=[ct.c_void_p,ct.c_double,ct.c_uint32,ct.POINTER(ct.c_void_p),ct.POINTER(ct.c_uint64)]
        for suffix in ('add','drop','expire'):getattr(dll,'listening_dsp_repair_wait_'+suffix).restype=ct.c_int
    if hasattr(dll,"listening_dsp_record_control"):
        for suffix in ('state_size','input_size'):
            fn=getattr(dll,'listening_dsp_record_control_'+suffix)
            fn.argtypes=[];fn.restype=ct.c_uint32
        dll.listening_dsp_record_control.argtypes=[ct.c_void_p,ct.c_void_p]
        dll.listening_dsp_record_control.restype=ct.c_uint32
    if hasattr(dll,"listening_dsp_task_create"):
        dll.listening_dsp_task_create.argtypes=[ct.c_uint32];dll.listening_dsp_task_create.restype=ct.c_void_p
        dll.listening_dsp_task_destroy.argtypes=[ct.c_void_p];dll.listening_dsp_task_destroy.restype=None
        dll.listening_dsp_task_transfer.argtypes=[ct.c_void_p,ct.POINTER(ct.c_uint64),ct.c_int,ct.c_uint32]
        dll.listening_dsp_task_transfer.restype=ct.c_int
        dll.listening_dsp_task_count.argtypes=[ct.c_void_p];dll.listening_dsp_task_count.restype=ct.c_uint32
    if hasattr(dll,"listening_dsp_raw_append"):
        dll.listening_dsp_raw_append.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_uint64,ct.c_void_p,ct.c_uint64]
        dll.listening_dsp_raw_append.restype=ct.c_int
    if hasattr(dll,"listening_dsp_index_read"):
        dll.listening_dsp_index_read.argtypes=[ct.c_wchar_p,ct.POINTER(ct.c_void_p),ct.POINTER(ct.c_uint64)]
        dll.listening_dsp_index_read.restype=ct.c_uint32
        dll.listening_dsp_index_save.argtypes=[ct.c_wchar_p,ct.c_void_p,ct.c_uint64];dll.listening_dsp_index_save.restype=ct.c_uint32
        dll.listening_dsp_index_release.argtypes=[ct.c_void_p];dll.listening_dsp_index_release.restype=None
        dll.listening_dsp_folder_stamp.argtypes=[ct.c_wchar_p,ct.POINTER(ct.c_uint64)];dll.listening_dsp_folder_stamp.restype=ct.c_uint32
        dll.listening_dsp_cache_reuse.argtypes=[ct.c_int64,ct.c_int64,ct.c_int64,ct.c_int,ct.c_int64];dll.listening_dsp_cache_reuse.restype=ct.c_int
    if hasattr(dll,"listening_dsp_scan_directory"):
        dll.listening_dsp_scan_directory.argtypes=[ct.c_wchar_p,ct.c_wchar_p,ct.POINTER(ct.c_void_p),ct.POINTER(ct.c_uint64),ct.POINTER(ct.c_uint32)]
        dll.listening_dsp_scan_directory.restype=ct.c_int
        dll.listening_dsp_scan_release.argtypes=[ct.c_void_p];dll.listening_dsp_scan_release.restype=None
    if hasattr(dll,"listening_dsp_record_keep"):
        dll.listening_dsp_record_keep.argtypes=[ct.c_uint64,ct.c_uint64,ct.c_uint64,ct.c_uint64,ct.c_uint32,ct.c_int,ct.POINTER(ct.c_int32)]
        dll.listening_dsp_record_keep.restype=ct.c_int
        dll.listening_dsp_record_finalize.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_uint32,ct.c_int,ct.c_wchar_p,ct.c_uint32,ct.c_uint32,ct.POINTER(ct.c_uint32)]
        dll.listening_dsp_record_finalize.restype=ct.c_uint32
    if hasattr(dll,"listening_dsp_file_create"):
        dll.listening_dsp_file_create.argtypes=[ct.c_void_p];dll.listening_dsp_file_create.restype=ct.c_void_p
        dll.listening_dsp_file_destroy.argtypes=[ct.c_void_p];dll.listening_dsp_file_destroy.restype=None
        signatures={
            "file_seek":[ct.c_void_p,ct.c_int64,ct.c_int,ct.POINTER(ct.c_uint64)],
            "file_write":[ct.c_void_p,ct.c_void_p,ct.c_uint64],
            "wav_write":[ct.c_void_p,ct.c_void_p,ct.c_uint64],"wav_finish":[ct.c_void_p],
        }
        for suffix,args in signatures.items():
            f=getattr(dll,"listening_dsp_"+suffix);f.argtypes=args;f.restype=ct.c_int
    if hasattr(dll,"listening_dsp_spool_create"):
        dll.listening_dsp_spool_create.argtypes=[ct.c_void_p,ct.c_int]
        dll.listening_dsp_spool_create.restype=ct.c_void_p
        for suffix in ("destroy","release"):
            f=getattr(dll,"listening_dsp_spool_"+suffix);f.argtypes=[ct.c_void_p];f.restype=None
        signatures={
            "append":[ct.c_void_p,ct.c_void_p,ct.c_uint32],
            "peek":[ct.c_void_p,ct.POINTER(ct.c_void_p),ct.POINTER(ct.c_uint32),ct.POINTER(ct.c_uint64)],
            "commit":[ct.c_void_p,ct.c_uint64],"stats":[ct.c_void_p,ct.c_void_p],
        }
        for suffix,args in signatures.items():
            f=getattr(dll,"listening_dsp_spool_"+suffix);f.argtypes=args;f.restype=ct.c_int
    if hasattr(dll, "listening_dsp_queue_create"):
        dll.listening_dsp_queue_create.argtypes=[]
        dll.listening_dsp_queue_create.restype=ct.c_void_p
        for suffix in ("destroy", "clear"):
            f=getattr(dll,"listening_dsp_queue_"+suffix)
            f.argtypes=[ct.c_void_p];f.restype=None
        for suffix in ("count", "bytes"):
            f=getattr(dll,"listening_dsp_queue_"+suffix)
            f.argtypes=[ct.c_void_p];f.restype=ct.c_uint64
        if hasattr(dll,"listening_dsp_queue_take"):
            dll.listening_dsp_queue_take.argtypes=[ct.c_void_p,ct.POINTER(ct.c_void_p),ct.POINTER(ct.c_uint64),ct.POINTER(ct.c_uint64)]
            dll.listening_dsp_queue_take.restype=ct.c_void_p
            dll.listening_dsp_queue_release.argtypes=[ct.c_void_p]
            dll.listening_dsp_queue_release.restype=None
        signatures={
            "append":[ct.c_void_p,ct.c_void_p,ct.c_uint64,ct.c_uint64],
            "view":[ct.c_void_p,ct.c_uint64,ct.POINTER(ct.c_void_p),ct.POINTER(ct.c_uint64),ct.POINTER(ct.c_uint64)],
            "drop":[ct.c_void_p],
            "trim":[ct.c_void_p,ct.c_int64,ct.c_int64,ct.POINTER(ct.c_int64),ct.POINTER(ct.c_uint64),ct.POINTER(ct.c_uint64)],
        }
        for suffix,args in signatures.items():
            f=getattr(dll,"listening_dsp_queue_"+suffix);f.argtypes=args;f.restype=ct.c_int
    return dll


@lru_cache(maxsize=1)
def _numpy_dot():
    """Borrow the BLAS selected by these supported NumPy distributions."""
    root=Path(np.__file__).resolve().parent
    config=getattr(np.__config__,"CONFIG",{}).get("Build Dependencies",{}).get("blas",{})
    name=config.get("name","")
    if name=="scipy-openblas" and "USE64BITINT" in config.get("openblas configuration",""):
        paths=list(root.parent.glob("numpy.libs/*openblas*.dll"))
        symbol,bits="scipy_cblas_ddot64_",64
    elif name=="blas":
        paths=[root.parent.parent.parent/"Library/bin/libblas.dll"]
        symbol,bits="cblas_ddot",32
    else:return None
    if len(paths)!=1 or not paths[0].is_file():return None
    module=ct.CDLL(str(paths[0]))
    function=getattr(module,symbol,None)
    if function is None:return None
    return module,ct.cast(function,ct.c_void_p),bits


def estimate_pitch(history,window,minimum,maximum):
    dll=library()
    if dll is None or not hasattr(dll,"listening_dsp_pitch_estimate"):return None
    provider=_numpy_dot()
    if provider is None:return None
    source=np.asarray(history,np.float64)
    if source.ndim!=1 or len(source)<window+maximum or not source.flags.c_contiguous or not source.flags.aligned:return None
    module,pointer,bits=provider
    result=ct.c_uint32()
    if dll.listening_dsp_pitch_estimate(source.ctypes.data,len(source),pointer,bits,window,minimum,maximum,ct.byref(result)):
        raise ValueError("Invalid native pitch estimation input")
    return result.value


def recovered_packet(packet, options, unplayed, now, window, maximum):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_recovery"):
        return False, None
    quality = packet.quality or {}
    recovered, enabled = bool(quality.get("recovered")), bool(options.get("flywheel_recovery", True))
    pending = packet.channel_id in unplayed
    if (recovered and enabled) or (not recovered and not pending):
        return True, packet
    slots, at = unplayed.get(packet.channel_id, (0, 0.0))
    elapsed = now-at
    missed = int(quality.get("missed", 0) or 0) if recovered or elapsed <= window else 0
    if any(not isinstance(n, int) or not -(2**63) <= n < 2**63 for n in (slots, missed)):
        return False, None
    result, action = ct.c_int64(), ct.c_int32()
    if dll.listening_dsp_recovery(recovered, enabled, pending, slots, missed, elapsed, window, maximum,
                                  ct.byref(result), ct.byref(action)):
        return False, None  # No state changed; preserve Python's arbitrary-sized integers.
    if action.value == 1:
        unplayed[packet.channel_id] = (result.value, now)
        return True, None
    unplayed.pop(packet.channel_id, None)
    if action.value == 2:
        import dataclasses
        return True, dataclasses.replace(packet, quality={**quality, "missed": result.value})
    return True, packet


def quality_target(controller, minimum, percent, received, listening, hysteresis, depth, top, bottom):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_quality_target"):
        return False
    state = np.array([controller.quality_low, controller.quality_gain, controller.quality_target], np.float64)
    params = np.array([minimum, np.nan if percent is None else percent, received, listening,
                       hysteresis, depth, top, bottom], np.float64)
    if dll.listening_dsp_quality_target(state.ctypes.data, params.ctypes.data):
        raise ValueError("Invalid native quality parameters")
    controller.quality_low, controller.quality_target = bool(state[0]), float(state[2])
    return True


def quality_gain(controller, pcm, ramp):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_quality_gain"):
        return None
    source = np.ascontiguousarray(pcm, np.float64)
    if source.ndim != 1 or not np.isfinite(source).all():
        return None
    state = np.array([controller.quality_low, controller.quality_gain, controller.quality_target], np.float64)
    output = np.empty(len(source), np.int16)
    if dll.listening_dsp_quality_gain(state.ctypes.data, source.ctypes.data, len(source), ramp, output.ctypes.data):
        raise ValueError("Invalid native quality gain input")
    controller.quality_gain = float(state[1])
    return output


def interpolate(pcm, factor, phases, history, previous):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_upsample"):
        return None
    raw = np.asarray(pcm)
    if (not isinstance(factor, (int, np.integer)) or not 1 <= factor <= 256 or raw.ndim != 1
            or not -32768 <= previous <= 32767):
        return None
    source = np.ascontiguousarray(raw, np.float64)
    if raw.dtype != np.int16 and (not np.isfinite(source).all() or np.any(source < -32768) or np.any(source > 32767)):
        return None
    phases = np.ascontiguousarray(phases, np.float64) if phases is not None else None
    taps = phases.shape[1] if phases is not None else 0
    history = np.array(history, np.float64, copy=True) if phases is not None else None
    if phases is not None and (phases.shape[0] != factor or not 2 <= taps <= 512 or history.shape != (taps-1,)):
        return None
    output = np.empty(len(source)*factor, np.int16)
    previous = ct.c_int32(previous)
    result = dll.listening_dsp_upsample(source.ctypes.data, len(source), factor,
        phases.ctypes.data if phases is not None else None, taps,
        history.ctypes.data if history is not None else None, ct.byref(previous), output.ctypes.data)
    if result:
        raise ValueError("Invalid native interpolation input")
    return output.astype('<i2', copy=False).tobytes(), history, previous.value


@lru_cache(maxsize=1)
def _decay_gains():
    return np.array([.8 ** run for run in range(1, 7)], np.float64)


def decay_blocks(previous, run, blocks, enabled):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_decay"):
        return None
    if (type(run) is not int or not 0 <= run < 2**63 or type(blocks) is not int
            or not 0 <= blocks <= np.iinfo(np.intp).max // 320):
        return None
    source = np.asarray(previous) if previous is not None else None
    if source is not None and (source.dtype != np.int16 or source.shape != (160,)):
        return None
    source = np.ascontiguousarray(source) if source is not None else None
    output = np.empty(blocks * 160, np.int16)
    state, gains = ct.c_int64(run), _decay_gains()
    if dll.listening_dsp_decay(source.ctypes.data if source is not None else None,
            gains.ctypes.data, blocks, bool(enabled), ct.byref(state), output.ctypes.data):
        return None
    return output, state.value


_GATE_REASONS = ("Data", "Reception muted", "Key mismatch", "Call state pending",
                 "Key required", "Reception attenuated", "Playing")


def voice_statistics(pcm):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_voice_statistics"):
        return None
    source = np.asarray(pcm)
    if source.dtype != np.int16 or source.shape != (160,):
        return None
    source = np.ascontiguousarray(source)
    result = (ct.c_double * 2)()
    if dll.listening_dsp_voice_statistics(source.ctypes.data, result):
        return None
    return result[0], result[1]


def key_quality(controller, listening):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_key_quality"):
        return False
    try:
        rows = np.asarray(list(controller.voice_quality), dtype=np.float64)
    except (TypeError, ValueError):
        return False
    if rows.size == 0:
        rows = np.empty((0, 2), np.float64)
    if rows.ndim != 2 or rows.shape[1] != 2 or len(rows) > 0xffffffff:
        return False
    rows = np.ascontiguousarray(rows)
    result = ct.c_int32()
    if dll.listening_dsp_key_quality(rows.ctypes.data, len(rows), controller.secret is False,
            bool(listening), bool(controller.key_mismatch), ct.byref(result)):
        return False
    controller.key_mismatch = bool(result.value)
    return True


def block_policy(controller, action, mute, squelch, crc, pitch, error_hold):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_block_policy"):
        return None
    run = controller.conceal_run
    if type(run) is not int or not 0 <= run < 2**63:
        return None
    category = (2 if action in ("UNAVAILABLE", "ERROR", "UNSUPPORTED") else
                1 if action in ("REPEAT", "MUTED", "ERASURE") else 0)
    flags = sum(int(bool(v)) << i for i, v in enumerate((mute, squelch, crc, pitch,
                     controller.last_good is not None, error_hold)))
    result = (ct.c_int64 * 3)()
    if dll.listening_dsp_block_policy(flags, category, run, result):
        return None
    return result[0], bool(result[1]), result[2]


def packet_gate(controller, listening, key, noise, mask):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_packet_gate"):
        return None
    if controller.secret is not None and controller.secret is not True and controller.secret is not False:
        return None
    secret = -1 if controller.secret is None else int(controller.secret)
    flags = sum(int(bool(v)) << i for i, v in enumerate((listening, noise, controller.in_data,
                    any(mask), controller.key_mismatch, controller.quality_low)))
    result = (ct.c_uint32 * 2)()
    if dll.listening_dsp_packet_gate(secret, bool(key), controller.quality_target,
                                    controller.quality_gain, flags, result):
        return None
    bits = result[0]
    return bool(bits & 1), bool(bits & 2), bool(bits & 4), bool(bits & 8), _GATE_REASONS[result[1]]


def pending_loss(missed, prefed, maximum):
    # Keep Python's conversion/exception rules and arbitrary-sized integer support.
    missed = int(missed or 0)
    dll = library()
    if (dll is not None and hasattr(dll, "listening_dsp_pending_loss")
            and type(prefed) is int and type(maximum) is int
            and -(2**63) <= missed < 2**63 and 0 <= prefed < 2**63 and 0 <= maximum < 2**63):
        result = ct.c_int64()
        if not dll.listening_dsp_pending_loss(missed, prefed, maximum, ct.byref(result)):
            return result.value
    return max(0, min(maximum, max(0, missed)) - prefed)


def voice_policy(controller, mode, parity, rich):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_voice_policy"):
        return None
    if type(mode) not in (int, bool) or type(controller.data_run) is not int or not 0 <= controller.data_run < 2**63:
        return None
    mode = mode if 0 <= mode <= 3 else -1
    result = np.empty(6, np.int64)
    if dll.listening_dsp_voice_policy(mode, bool(parity), bool(rich), controller.data_run,
            bool(controller.in_data), result.ctypes.data):
        return None
    controller.data_run, controller.in_data = int(result[3]), bool(result[4])
    return bool(result[0]), [bool(result[1])]*2 + [bool(result[2])]*2


def pitch_push(controller, pcm):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_pitch_push"):
        return None
    history = np.ascontiguousarray(controller.history, np.float64)
    source = np.asarray(pcm, dtype=np.float64)
    values = (controller.lost, controller.position, controller.periods, controller.period or 0)
    if (source.ndim != 1 or history.ndim != 1 or len(history) > 580
            or any(not isinstance(v, (int, np.integer)) or not 0 <= v < 2**64 for v in values)):
        return None
    source = np.ascontiguousarray(source)
    state = np.array(values, np.uint64)
    output, next_history = np.empty_like(source), np.empty(580, np.float64)
    size = ct.c_uint32()
    if dll.listening_dsp_pitch_push(history.ctypes.data, len(history), state.ctypes.data,
            source.ctypes.data, len(source), output.ctypes.data, next_history.ctypes.data, ct.byref(size)):
        return None
    controller.history = next_history[:size.value]
    controller.lost, controller.period = 0, None
    # Preserve the original no-crossfade return alias, including strided arrays.
    return output if values[0] and values[3] and len(source) else np.asarray(pcm, dtype=np.float64)


def pitch_fill(controller, count, advance):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_pitch_fill"):
        return None
    history = np.ascontiguousarray(controller.history, np.float64)
    if (not controller.period or controller.period*3 > len(history)
            or any(not 0 <= n < 2**64 for n in (controller.lost, controller.position, count))):
        return None
    state = np.array([controller.lost, controller.position, controller.periods, controller.period], np.uint64)
    output = np.empty(count, np.float64)
    if dll.listening_dsp_pitch_fill(history.ctypes.data, len(history), state.ctypes.data, count, advance, output.ctypes.data):
        raise ValueError("Invalid native pitch filler input")
    if advance:
        controller.lost, controller.position, controller.periods = map(int, state[:3])
    return output


def speech_process(controller, pcm, hold, params):
    dll = library()
    if dll is None or not hasattr(dll, "listening_dsp_speech"):
        return None
    source = np.asarray(pcm)
    if source.ndim != 1 or source.dtype != np.int16:
        return None
    source = np.ascontiguousarray(source)
    params = params or {}
    coefficients = np.array([params.get('target', .12), params.get('max_gain', 11.2), params.get('floor', .01)]
        + [1-math.exp(-1/(s*8000)) for s in (.05, .02, params.get('release', .8), .1)], np.float64)
    if not np.isfinite(coefficients).all():
        return None
    state = np.array([controller.gain, controller.env, controller.fast_left], np.float64)
    holds = np.array([bool(value) for value in hold] if hold else [], np.uint8)
    output = np.empty_like(source)
    if dll.listening_dsp_speech(state.ctypes.data, coefficients.ctypes.data, source.ctypes.data,
            len(source), holds.ctypes.data, len(holds), output.ctypes.data):
        raise ValueError("Invalid native speech AGC input")
    controller.gain, controller.env, controller.fast_left = float(state[0]), float(state[1]), int(state[2])
    return output


@lru_cache(maxsize=8)
def _curves(rate, frame):
    times = np.arange(frame, dtype=np.float64) / rate
    curves = np.array([np.exp(-times / tau) for tau in (.08, .18, .30, .001)])
    curves.flags.writeable = False
    return curves


def agc_process(controller, source):
    dll = library()
    if dll is None:
        return None
    state = np.array([controller.target_rms, controller.peak_limit, controller.gain,
        controller.started, controller.silence_floor, controller.relative_floor, controller.level_power,
        controller.speech_seconds, controller.weak_tau, controller.max_gain, controller.min_gain], np.float64)
    source = np.ascontiguousarray(source, dtype=np.int16)
    output = np.empty_like(source)
    curves = _curves(controller.sample_rate, controller.frame_samples)
    result = dll.listening_dsp_agc(state.ctypes.data, controller.sample_rate, controller.frame_samples,
        curves.ctypes.data, source.ctypes.data, len(source), output.ctypes.data)
    if result:
        raise ValueError("Invalid native listening AGC input")
    controller.gain, controller.started = float(state[2]), bool(state[3])
    controller.level_power, controller.speech_seconds = float(state[6]), float(state[7])
    return output


def chain_process(enhancer, samples):
    dll = library()
    if dll is None:
        return None
    stages = np.zeros((max(1, len(enhancer.stages)), 7), np.float64)
    for row, stage in zip(stages, enhancer.stages):
        row[:3], row[3:5], row[5:] = stage.b, stage.a[1:], stage.state
    comp = enhancer.compressor
    state = np.array([comp.ratio, comp.level, comp.gain, comp.attack, comp.release] if comp else [0]*5, np.float64)
    samples = np.array(samples, dtype=np.float64, order="C", copy=True)
    output = np.empty(len(samples), np.int16)
    result = dll.listening_dsp_chain(stages.ctypes.data, len(enhancer.stages), state.ctypes.data,
        comp.block if comp else 0, enhancer.gain, samples.ctypes.data, len(samples), output.ctypes.data)
    if result:
        raise ValueError("Invalid native listening chain input")
    for row, stage in zip(stages, enhancer.stages):
        stage.state = row[5:].copy()
    if comp:
        comp.level, comp.gain = float(state[1]), float(state[2])
    return output


@lru_cache(maxsize=1)
def _twiddles():
    angles = 2 * np.pi * np.arange(512) / 1024
    result = np.concatenate((np.cos(angles), np.sin(angles)))
    result.flags.writeable = False
    return result


def noise_process(reducer, samples):
    dll = library()
    if dll is None:
        return None
    state = np.zeros(2691, np.float64)
    state[:1024], state[1024:1152] = reducer.history, reducer.tail
    initialized = ct.c_uint32(reducer.noise is not None)
    if initialized.value:
        state[1152:1665], state[1665:2178], state[2178:] = reducer.noise, reducer.power, reducer.gain
    samples = np.ascontiguousarray(samples, dtype=np.float64)
    output = np.empty_like(samples)
    twiddles = _twiddles()
    result = dll.listening_dsp_noise(reducer.rate, reducer.alpha, reducer.floor, state.ctypes.data,
        ct.byref(initialized), reducer.window.ctypes.data, reducer.taper.ctypes.data,
        twiddles.ctypes.data, samples.ctypes.data, len(samples), output.ctypes.data)
    if result:
        raise ValueError("Invalid native listening noise input")
    reducer.history, reducer.tail = state[:1024], state[1024:1152]
    reducer.noise, reducer.power, reducer.gain = state[1152:1665], state[1665:2178], state[2178:]
    return output
