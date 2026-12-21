# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Packet-level identity and RICH state boundary; UI and codec owners stay unchanged."""
import ctypes as ct
from core.audio import listening_dsp
from core.protocol.voice_codec import VOICE_CONTROL_MSG_TYPES, trusted_voice_control


def _native_prepare(controller, quality, call_stat, key, listening, rich):
    dll = listening_dsp.library()
    if dll is None or not hasattr(dll, "listening_dsp_receive_prepare"):
        return None
    mode = quality.get("mode", 3)
    run = controller.data_run
    if (type(mode) not in (int, bool) or type(run) is not int or not 0 <= run < 2**63
            or (controller.secret is not None and controller.secret is not True and controller.secret is not False)):
        return None
    changed = key != controller.analysis_key
    crc, parity = quality.get("crc_ok", True), quality.get("parity_ok", True)
    # Match the reference's short circuit: malformed SACCH must remain unobserved
    # during explicit listening and when control CRC/parity are not trusted.
    trusted_type = False
    if not listening and crc and parity:
        trusted_type = (quality.get("sacch") or {}).get("MsgType", 0) in VOICE_CONTROL_MSG_TYPES
    flags = sum(int(bool(v)) << i for i, v in enumerate((listening, changed, key, crc,
                   parity, trusted_type, call_stat == 1, rich)))
    state = (ct.c_int64*4)(-1 if controller.secret is None else int(controller.secret), run,
                          bool(controller.in_data), bool(controller.key_mismatch))
    output = (ct.c_int32*4)()
    if dll.listening_dsp_receive_prepare(state, mode if 0 <= mode <= 3 else -1, flags, output):
        return None
    controller.secret = None if state[0] == -1 else bool(state[0])
    controller.data_run, controller.in_data, controller.key_mismatch = state[1], bool(state[2]), bool(state[3])
    return bool(output[0]), [bool(output[1])]*2+[bool(output[2])]*2, bool(output[3])


def prepare_packet(controller, packet, key, options):
    quality = packet.quality or {}
    listening = bool(options.get("listen_preserve_audio", False))
    rich = options.get("rich_undefined_as_voice", False)
    native = _native_prepare(controller, quality, packet.call_stat, key, listening, rich)
    if native is not None:
        parity, mask, changed = native
    else:
        changed = key != controller.analysis_key
        if changed:
            controller.key_mismatch = False
        if listening:
            controller.secret = bool(key)
            controller.key_mismatch = False
        elif trusted_voice_control(quality):
            controller.secret = packet.call_stat == 1
        parity, mode = quality.get("parity_ok", True), quality.get("mode", 3)
        if parity and mode not in (0, 1, 2, 3) and rich:
            parity = False
        mask = [mode in (2,3)]*2+[mode in (1,3)]*2 if parity else [True]*4
        if parity:
            controller.data_run = controller.data_run+1 if not any(mask) else 0
            if any(mask):
                controller.in_data = False
            elif controller.data_run >= 3:
                controller.in_data = True
    if changed:
        controller.analysis_key = key
        controller.voice_quality.clear()
        controller.last_good = None
        controller.conceal_run = 0
        controller.plc.reset()
    return quality, listening, quality.get("crc_ok", True), parity, mask
