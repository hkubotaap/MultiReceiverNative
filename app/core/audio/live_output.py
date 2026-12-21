# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Live output admission boundary; caller serializes access under its condition."""
import ctypes as ct
from core.audio.listening_dsp import library


class Slot(ct.Structure):
    _fields_=[("id",ct.c_int64),("last",ct.c_double),("kind",ct.c_uint32),("reserved",ct.c_uint32)]


def apply_limit(controller,candidates,weights,now,call_end):
    dll=library()
    if dll is None or not hasattr(dll,"listening_dsp_output_limit"):
        return False
    if not isinstance(candidates,(list,tuple)) or type(controller.max_playback) is not int:
        return False
    admitted,refused=controller.playback_admitted,controller.playback_refused
    priority=list(controller.priority_ids)
    identifiers=list(admitted)+list(refused)+list(candidates)+priority
    if (len(identifiers)>4096 or any(type(ch) is not int or not -(2**63)<=ch<2**63 for ch in identifiers)
            or not -(2**63)<=controller.max_playback<2**63):
        return False
    entries=[(ch,at,1,0) for ch,at in admitted.items()]+[(ch,at,2,0) for ch,at in refused.items()]
    capacity=len(entries)+len(candidates)
    slots=(Slot*max(1,capacity))()
    for i,entry in enumerate(entries):slots[i]=Slot(*entry)
    count=ct.c_uint32(len(entries))
    candidate_ids=(ct.c_int64*len(candidates))(*candidates)
    priority_ids=(ct.c_int64*len(priority))(*priority)
    if dll.listening_dsp_output_limit(slots,ct.byref(count),capacity,candidate_ids,len(candidates),
            priority_ids,len(priority),controller.max_playback,now,call_end):
        return False
    # Keep the public dict objects and their insertion order for existing callers.
    admitted.clear();refused.clear()
    for slot in slots[:count.value]:
        (admitted if slot.kind==1 else refused)[slot.id]=slot.last
    for ch in candidates:
        if ch in refused and ch not in controller.priority_ids:weights[ch]=0.
    return True


def apply_duck(controller,channels,audible,weights,now,hold):
    dll=library()
    if dll is None or not hasattr(dll,"listening_dsp_output_duck"):return False
    if not isinstance(channels,(list,tuple)) or len(channels)>4096 or len(audible)>4096:return False
    def flags(ch):return int(ch in weights)|(int(ch in controller.priority_ids)<<1)
    channel_flags=(ct.c_uint8*len(channels))(*map(flags,channels))
    audible_flags=(ct.c_uint8*len(audible))(*map(flags,audible))
    until=ct.c_double(controller.priority_active_until)
    result=(ct.c_uint8*len(channels))()
    if dll.listening_dsp_output_duck(channel_flags,len(channels),audible_flags,len(audible),
            bool(controller.priority_ids),now,hold,ct.byref(until),result):return False
    controller.priority_active_until=until.value
    for ch,duck in zip(channels,result):
        if duck:weights[ch]=controller.duck_gain
    return True


def select_replays(controller,candidates):
    dll=library()
    if dll is None or not hasattr(dll,"listening_dsp_output_select"):return None
    if len(candidates)>4096:return None
    sequential=controller.playback_mode=="sequential"
    # Simultaneous mode never inspected _audio_order in the reference path.
    def allowed(call):
        return call.channel_id not in controller.mute_ids and (not controller.solo_ids or call.channel_id in controller.solo_ids)
    eligibility=[bool(allowed(call)) for call in candidates] if sequential else [True]*len(candidates)
    active=controller._sequential_active
    held=False
    if sequential and active is not None and allowed(active):
        held=not active.closed and not (active.finished and not active.queued and not active.has_output)
    orders=[call._audio_order if eligible and sequential and not held else 0
            for call,eligible in zip(candidates,eligibility)]
    if any(type(n) is not int or not -(2**63)<=n<2**63 for n in orders):return None
    index=candidates.index(active) if held and active in candidates else -1
    order_array=(ct.c_int64*len(orders))(*orders)
    allowed_array=(ct.c_uint8*len(orders))(*eligibility)
    selected=(ct.c_uint8*len(orders))()
    next_index=ct.c_int64()
    if dll.listening_dsp_output_select(order_array,allowed_array,len(orders),sequential,held,index,
            selected,ct.byref(next_index)):return None
    if next_index.value==-2:
        return [active] if any(selected) else []
    controller._sequential_active=candidates[next_index.value] if next_index.value>=0 else None
    return [call for call,yes in zip(candidates,selected) if yes]


def ready_channels(controller,now,flush):
    dll=library()
    if dll is None or not hasattr(dll,"listening_dsp_output_ready"):return None
    entries=list(controller.pending_channels.items())
    if len(entries)>4096:return None
    from core.audio.pcm_queue import queued_channels
    prepared=set().union(*queued_channels(controller.prepared)) if controller.prepared else set()
    flags=[];elapsed=[]
    for ch,state in entries:
        pending=state.pending_bytes>0
        # Preserve short circuit for empty or already primed channels.
        other=0
        if pending and not state.primed:
            other=(int(len(state.pending_pcm)>=controller.prefill_frames)<<2
                   |int(ch in controller._writing_channels)<<3|int(ch in prepared)<<4)
        flags.append(int(pending)|(int(bool(state.primed))<<1)|other)
        elapsed.append(now-state.last_enqueue_at if pending and not state.primed else 0.)
    flag_array=(ct.c_uint8*len(entries))(*flags)
    times=(ct.c_double*len(entries))(*elapsed)
    result=(ct.c_uint8*len(entries))()
    if dll.listening_dsp_output_ready(flag_array,times,len(entries),flush,result):return None
    ready=set()
    for (ch,state),bits in zip(entries,result):
        if bits&2:state.primed=True
        if bits&1:ready.add(ch)
    return ready
