# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Voice format identity shared by capture, audio, and recorded-file readers."""
AMBE2 = "ambe2"
RALCWI = "ralcwi"
RALCWI_STATUS = "RALCWI（音声復号未対応）"
RALCWI_RECORDING_MESSAGE = "RALCWI録音です。本体の研究版デコーダーで再生できます。実機評価は保留中です。"
# STD-T99 (デジタル小電力コミュニティ無線) voice; decoded live by core.audio.tokuder_live.
TOKUDER = "tokuder"
TOKUDER_RECORDING_MESSAGE = "TOKUDER（コミュニティ無線）の録音です。音声は受信時に保存したWAVを再生してください。"
# T98RAW03 reserves three bytes after the call-state byte. Byte 49 now stores
# the voice codec: old AMBE recordings keep zero, RALCWI uses one, TOKUDER two. Size stays 52.
RAW_CODEC_OFFSET = 49
RAW_CODEC_RALCWI = 1
RAW_CODEC_TOKUDER = 2
# SACCH message types whose UserCode/CallStat fields carry the call's identity.
# Live voice calls mostly send MsgType 1 for the whole call, and secret calls
# (CallStat 1) appear there; 0 is also seen. Other types (e.g. 10) reuse the
# field bits and never carried CallStat 1 on voice frames.
# MsgType 2 is the enhanced secret (拡張秘話) call: on CRC/RICH-valid M=3 voice frames of the
# recordings up to 2026-11-01 it carried CallStat 1 on 2,695 frames (36 calls, UC 191/212; the
# user's 拡張秘話 calls on CH19) against 112 frames of CallStat 0.
VOICE_CONTROL_MSG_TYPES = (0, 1, 2)
ENHANCED_SECRET_MSG_TYPE = 2


def voice_codec(quality):
    return (quality or {}).get("codec", AMBE2)


def trusted_voice_control(quality):
    quality = quality or {}
    return (quality.get("crc_ok", True) and quality.get("parity_ok", True)
            and (quality.get("sacch") or {}).get("MsgType", 0) in VOICE_CONTROL_MSG_TYPES)


def raw_voice_codec(header):
    if header[:8] == b"T98RAW03" and len(header) > RAW_CODEC_OFFSET:
        value = header[RAW_CODEC_OFFSET]
        return {0: AMBE2, RAW_CODEC_RALCWI: RALCWI, RAW_CODEC_TOKUDER: TOKUDER}.get(value, "unknown")
    return AMBE2


class UnsupportedVoiceCodecError(ValueError):
    pass
