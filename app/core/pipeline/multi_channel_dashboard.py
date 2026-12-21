# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
import sys
import time

from core.protocol.sacch_known import KnownSacch


class ChannelContext:
    def __init__(self, decoder=None, key_196=None):
        self.decoder = decoder
        self.key_196 = key_196
        self.rx_status = "CLOSE"
        self.csm = None
        self.sacch = None
        self.audio_status = "Idle"
        self.last_update = time.time()
        self.pending_sync = []   # sync bursts (PICH) waiting for the next voice burst of this channel
        # The UserCode seen with ``csm`` (first SACCH after its sync burst), and a run of
        # frames with another UserCode: a reply by another radio within 2 s must not
        # inherit the previous radio's CSM (std_t98_multi_protocol_service.csm_follows_user).
        self.csm_user = None
        self.csm_other_user = None
        self.csm_other_count = 0
        self.known_sacch = KnownSacch()   # this call's CRC-good SACCH words (core/protocol/sacch_known.py)


def print_dashboard(channels, num_lines_last_time, title="STD-T98 Multi-Channel Receiver"):
    if num_lines_last_time > 0:
        sys.stdout.write(f"\033[{num_lines_last_time}A")

    sys.stdout.write("\033[K" + "=" * 50 + "\n")
    sys.stdout.write(f"\033[K[{title}]\n")
    sys.stdout.write("\033[K" + "=" * 50 + "\n")
    lines = 3

    if not channels:
        sys.stdout.write("\033[K  Waiting for signals...\n")
        sys.stdout.write("\033[K" + "=" * 50 + "\n")
        lines += 2
    else:
        for channel_id in sorted(channels.keys()):
            ctx = channels[channel_id]
            if ctx.rx_status == "OPEN":
                rx_color = "\033[1;32m OPEN  \033[0m"
            else:
                rx_color = "\033[1;30m CLOSE \033[0m"

            sacch_str = "Waiting..."
            if ctx.sacch:
                stat_val = ctx.sacch.get("CallStat", 0)
                stat_desc = "Normal" if stat_val == 0 else "Secret" if stat_val == 1 else str(stat_val)
                sacch_str = (
                    f"UC: {ctx.sacch.get('UserCode', 0):03d} | "
                    f"Maker: {ctx.sacch.get('MakerCode', 0):03d} | "
                    f"Stat: {stat_desc}"
                )

            csm_str = ctx.csm if ctx.csm else "Waiting..."

            sys.stdout.write(f"\033[K[CH {channel_id:02d}] RX: [{rx_color}] | Audio: {ctx.audio_status}\n")
            sys.stdout.write(f"\033[K  > CSM (PICH) : {csm_str}\n")
            sys.stdout.write(f"\033[K  > SACCH      : {sacch_str}\n")
            sys.stdout.write("\033[K" + "-" * 50 + "\n")
            lines += 4

    sys.stdout.flush()
    return lines