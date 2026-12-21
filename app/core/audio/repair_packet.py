# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Select a repair packet builder once, retaining all quality/codec metadata."""
from functools import partial
from core.audio import metadata_json


def builder(*, native=True):
    library = metadata_json.library() if native else None
    if library is not None and hasattr(library, "repair_packet_v2"):
        from ipc.message_schema import VoiceBurstPacket, VOICE_FORMAT_RAW_3600
        keys = ("rich", "sacch", "crcOK", "parityOK", "M", "missed", "codec",
                "soft_fec", "soft_bits", "recovered", "callStat", "crc_ok", "parity_ok", "mode")
        return partial(library.repair_packet_v2, VoiceBurstPacket, VOICE_FORMAT_RAW_3600, keys)
    from core.audio.offline_render import _packet
    return _packet
