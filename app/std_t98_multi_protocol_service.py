#!/usr/bin/env python3
# -*- coding: utf-8 -*-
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

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import select
import tempfile
import sys
import time

import numpy as np

from core.pipeline.multi_channel_dashboard import ChannelContext, print_dashboard
from core.pipeline.runtime_status import StatusPublisher
from core.pipeline import profile_hook, stall_probe
from core.protocol.ambe_soft import soft_decode_block
from core.protocol.voice_codec import RALCWI, VOICE_CONTROL_MSG_TYPES
from core.protocol.dewhiten import dewhiten, dewhiten_soft
from core.protocol import dual_select
from core.protocol.frame_layout import (decode_soft_symbols, parse_frame_symbols, quantize_float_symbols,
                                        soft_bit_values, split_soft_bits, pack_soft_bits, FRAME_STRUCTURE,
                                        symbols_to_binary_string)
from core.protocol.pich import decode_sync_pich
from core.protocol.rich import decode_rich
from core.protocol.sacch import decode_sacch
from core.protocol.sacch_known import decode_sacch_known
from core.protocol.tch import block_strings_to_payloads_3600, split_traffic_blocks
from core.protocol.voice_gaps import VoiceGapTracker
from ipc.message_schema import FRAME_FLAG_COMBINED, FRAME_FLAG_FLYWHEEL, FRAME_FLAG_LOOKBACK, FRAME_FLAG_INVERTED, FRAME_FLAG_SOFT_SYMBOLS, STATUS_SOURCE_PROTOCOL, VOICE_FORMAT_RAW_3600, FramePacket, VoiceBurstPacket
from ipc.transport.compat_poll import POLLIN, Poller
from ipc.transport.uds_seqpacket import (
    UdsSeqpacketClient,
    UdsSeqpacketServer,
    resolve_frame_socket_path,
    resolve_voice_socket_path,
)


CHANNEL_COUNT = 30


def _decode_frame_fields(packet):
    """Normalize the RF polarity while retaining original symbols in the packet."""
    polarity = -1 if packet.flags & FRAME_FLAG_INVERTED else 1
    if packet.flags & FRAME_FLAG_SOFT_SYMBOLS:
        soft = decode_soft_symbols(packet.symbols) * polarity
        return (parse_frame_symbols(dewhiten(quantize_float_symbols(soft))),
                split_soft_bits(soft_bit_values(dewhiten_soft(soft))))
    return parse_frame_symbols(dewhiten(packet.symbols * polarity)), {}


def _soft_voice_fec(blocks_payload, soft_fields):
    """Soft-decision C0/C1 decoding of the burst's four AMBE blocks, for the
    audio service's "soft_voice_fec" option. The packet payload itself stays
    the hard bits (recordings, remote clients and the secret search use it)."""
    tch = np.concatenate((soft_fields["TCH1"], soft_fields["TCH2"]))
    results = [soft_decode_block(blocks_payload[i*9:(i+1)*9], tch[i*72:(i+1)*72]) for i in range(len(blocks_payload)//9)]
    return {"blocks": b"".join(r.payload for r in results).hex(),
            "errors": [[r.c0_errors, r.total_errors] for r in results]}
CHANNEL_CLOSE_TIMEOUT = 0.5
VOICE_KEY_ID = 0
DEBUG_REPORT_INTERVAL_SEC = 1.0
DEBUG_ACTIVE_WINDOW_SEC = 2.0


@dataclass
class ProtocolDebugStats:
    frames_received: int = 0
    rich_decode_failures: int = 0
    sync_bursts: int = 0
    traffic_bursts: int = 0
    voice_sent: int = 0
    voice_send_blocked: int = 0
    sacch_crc_ok: int = 0
    sacch_crc_fail: int = 0
    ralcwi_rejected: int = 0
    last_frame_at: float = 0.0


FLYWHEEL_LOG_INTERVAL_SEC = 60.0
# Probes count only on channels in a confirmed call: a received traffic frame
# with a valid SACCH CRC this recently. Open-squelch noise syncs arm the probe
# too, and their probes would cost decoding and swamp the counts.
FLYWHEEL_CALL_WINDOW_SEC = 2.0


def flywheel_same_call(ctx, sacch):
    """A flywheel-recovered burst belongs to the call only with its identity: the
    UserCode and MakerCode of the channel's last good received SACCH. The 6-bit SACCH
    CRC lets ~1/64 noise frames through, and 1.3 % of the recovered bursts of
    2026-10-24 (830 in 535 of 4077 recordings) carried another UserCode -- noise
    played as voice, which the 記録確認ツール's re-render shows unmuted."""
    current = getattr(ctx, "sacch", None) or {}
    if not current:
        return False
    return (sacch.get("UserCode"), sacch.get("MakerCode")) == (current.get("UserCode"), current.get("MakerCode"))


class FlywheelStats:
    """Counts for the RF flywheel probe (FRAME_FLAG_FLYWHEEL): slots where a
    call's next frame was due but no sync word was detected. A probe frame
    with a valid SACCH CRC is one the receiver could have recovered. Appends
    cumulative totals to %TEMP%/std-t98-flywheel.log once a minute."""

    def __init__(self, path=None):
        self.path = Path(path) if path else Path(tempfile.gettempdir()) / "std-t98-flywheel.log"
        self.probes = self.rich_ok = self.traffic = self.sacch_ok = self.sync_bursts = 0
        self.frames = self.frames_sacch_ok = 0
        self.foreign = 0   # recoverable probes dropped for another identity (flywheel_same_call)
        self.by_slot = {}  # slot -> [probes, traffic_sacch_ok]
        self.call_at = {}  # channel -> time of its last SACCH-valid received frame
        self.next_log_at = 0.0

    def received(self, channel_id, sacch_ok, now):
        """A normal (sync-detected) traffic frame, for comparison."""
        self.frames += 1
        self.frames_sacch_ok += bool(sacch_ok)
        if sacch_ok:
            self.call_at[channel_id] = now

    def probe(self, packet, now=None, known=None):
        """Count a probe frame. Returns (fields, soft_fields, rich, sacch) for
        a traffic frame with valid RICH parity and SACCH CRC on a channel in
        a confirmed call (a flywheel-recoverable burst), else None."""
        if now is not None and now - self.call_at.get(packet.channel_id, -1e9) > FLYWHEEL_CALL_WINDOW_SEC:
            return
        self.probes += 1
        slot = self.by_slot.setdefault(packet.missed, [0, 0])
        slot[0] += 1
        fields, soft_fields = _decode_frame_fields(packet)
        try:
            rich = decode_rich(fields["RICH"])
        except Exception:
            return None
        if not rich.get("Parity_OK"):
            return None
        self.rich_ok += 1
        if rich["F"] == 0:
            self.sync_bursts += 1
        elif rich["F"] == 1:
            self.traffic += 1
            sacch = decode_sacch_known(fields["SACCH"], soft_fields.get("SACCH"), known)
            if sacch.get("CRC_OK"):
                self.sacch_ok += 1
                slot[1] += 1
                return fields, soft_fields, rich, sacch
        return None

    def maybe_log(self, now):
        if now < self.next_log_at or not self.probes:
            return
        self.next_log_at = now + FLYWHEEL_LOG_INTERVAL_SEC
        line = (f"{time.strftime('%Y-%m-%d %H:%M:%S')} probes={self.probes} rich_ok={self.rich_ok} "
                f"sync_bursts={self.sync_bursts} traffic={self.traffic} traffic_sacch_ok={self.sacch_ok} "
                f"foreign={self.foreign} | "
                f"received traffic={self.frames} sacch_ok={self.frames_sacch_ok} | by slot (probes/sacch_ok) "
                + " ".join(f"{k}:{v[0]}/{v[1]}" for k, v in sorted(self.by_slot.items())) + "\n")
        try:
            with open(self.path, "a", encoding="utf-8") as stream:
                stream.write(line)
        except OSError:
            pass


# Sync bursts (F=0) carry the CSM in their PICH. They are kept per channel and
# handed to the next voice burst, so the recording (edu) shows whether a call's
# opening sync burst was received and decoded. Only the last few seconds count.
SYNC_KEEP_NS = 2_000_000_000
SYNC_KEEP_MAX = 8


# A CSM is dropped after this many consecutive CRC-good SACCH frames with another
# UserCode than the one it came with (the 6-bit SACCH CRC lets ~1/64 noise frames
# through, so one frame proves nothing). 2026-10-24 3R ch27: UC 508's reply 0.5 s
# after UC 144 got UC 144's CSM 201200001.
CSM_USER_CHANGE_FRAMES = 2


def csm_follows_user(ctx, user_code):
    """Update ``ctx`` (ChannelContext) for a CRC-good SACCH UserCode; True when its CSM was dropped."""
    if ctx.csm is None or user_code is None:
        return False
    if ctx.csm_user is None:
        ctx.csm_user = user_code
        ctx.csm_other_user, ctx.csm_other_count = None, 0
        return False
    if user_code == ctx.csm_user:
        ctx.csm_other_user, ctx.csm_other_count = None, 0
        return False
    if user_code == ctx.csm_other_user:
        ctx.csm_other_count += 1
    else:
        ctx.csm_other_user, ctx.csm_other_count = user_code, 1
    if ctx.csm_other_count >= CSM_USER_CHANGE_FRAMES:
        ctx.csm = None
        ctx.csm_user = ctx.csm_other_user = None
        ctx.csm_other_count = 0
        return True
    return False


# A reversed-polarity traffic frame is RALCWI only when its payload passes the RALCWI
# packet checks. Frames that fail are held back, not dropped: when a frame of the same
# channel passes within RALCWI_CALL_HOLD_SECONDS the held ones belong to that call (its
# first frames of a weak station) and go out first, in order; otherwise they were noise.
# Inside a call that passed a check this recently, a frame with bit errors is kept at once.
RALCWI_CALL_HOLD_SECONDS = 1.0
RALCWI_HELD_MAX = 25


def ralcwi_release(ctx, entry, fields, now):
    """The frames to send now for a reversed-polarity traffic frame ``entry``: [] while it
    waits for proof, else the held frames of this call followed by ``entry``."""
    held = getattr(ctx, "ralcwi_held", None)
    if held is None:
        held = ctx.ralcwi_held = []
    held[:] = [item for item in held if now - item[0] <= RALCWI_CALL_HOLD_SECONDS]
    ok_at = getattr(ctx, "ralcwi_ok_at", None)
    if dual_select.ralcwi_check_errors(fields) == 0:
        ctx.ralcwi_ok_at = now
    elif ok_at is None or now - ok_at > RALCWI_CALL_HOLD_SECONDS:
        held.append((now, entry))
        del held[:-RALCWI_HELD_MAX]
        return []
    released = [item[1] for item in held] + [entry]
    held.clear()
    return released


def _sync_entry(rich_data, pich_data, monotonic_ns, lookback=False, combined=False):
    """What the recording keeps of one sync burst (the CSM only when its CRC passed).

    ``lookback``: found afterwards by the RF backend's 通話の頭の同期バースト探し.
    """
    crc = bool(pich_data.get("CRC_OK"))
    entry = {"ns": int(monotonic_ns), "parityOK": bool(rich_data.get("Parity_OK")),
             "M": rich_data.get("M"), "crcOK": crc, "errors": pich_data.get("BitErrors")}
    if crc:
        entry["csm"] = pich_data.get("CSM")
        if pich_data.get("ReserveAssumed"):
            entry["reserveAssumed"] = True   # read with the reserve bits taken as 0
    if lookback:
        entry["lookback"] = True
    if combined:
        entry["combined"] = True    # PICH decoded from two failed bursts added together
    return entry


def _note_sync(pending, entry):
    pending.append(entry)
    del pending[:-SYNC_KEEP_MAX]


def _take_sync(pending, monotonic_ns):
    """The sync bursts of the last SYNC_KEEP_NS before this voice burst, with their
    age in ms instead of the absolute time; the list is emptied."""
    taken = [{**{k: v for k, v in entry.items() if k != "ns"},
              "age_ms": round((monotonic_ns - entry["ns"]) / 1e6)}
             for entry in pending if 0 <= monotonic_ns - entry["ns"] <= SYNC_KEEP_NS]
    pending.clear()
    return taken


def _voice_burst(packet, channel_id, fields, soft_fields, rich_data, sacch_data, csm, missed, burst_index,
                 recovered=False, rf_gap_ms=None, sync=None):
    blocks_payload = b"".join(block_strings_to_payloads_3600(split_traffic_blocks(fields)))
    # Preserve the hard decisions before whitening removal and the exact bits
    # supplied to the protocol decoders. The 36-byte audio payload omits SW,
    # RICH and SACCH and cannot be used to reconstruct them later.
    frame_data = {}
    if all(isinstance(fields.get(name), str) and len(fields[name]) == length
           and set(fields[name]) <= {"0", "1"} for name, length in FRAME_STRUCTURE):
        bits = "".join(fields[name] for name, _length in FRAME_STRUCTURE)
        frame_data["frame_dw_hex"] = int(bits, 2).to_bytes(48, "big").hex()
        symbols = packet.symbols
        if packet.flags & FRAME_FLAG_SOFT_SYMBOLS:
            symbols = quantize_float_symbols(decode_soft_symbols(symbols))
        if len(symbols) == 192 and np.all(np.isin(symbols, (-3, -1, 1, 3))):
            bits = symbols_to_binary_string(symbols)
            frame_data["frame_rx_hex"] = int(bits, 2).to_bytes(48, "big").hex()
    return VoiceBurstPacket(
        sequence=packet.sequence,
        channel_id=channel_id,
        call_stat=sacch_data.get("CallStat", 0) if sacch_data.get("CRC_OK") else 0,
        key_id=VOICE_KEY_ID,
        burst_index=burst_index,
        payload_format=VOICE_FORMAT_RAW_3600,
        payload=blocks_payload,
        quality={"crc_ok": bool(sacch_data.get("CRC_OK")),
                 "parity_ok": bool(rich_data.get("Parity_OK")),
                 "mode": rich_data.get("M", 3),
                 "csm": csm or "",
                 "sacch": sacch_data,
                 # Lost 80 ms slots just before this burst.
                 "missed": missed,
                 # Time since the previous voice burst at the RF backend (VoiceGapTracker.gap_ms).
                 **({"rf_gap_ms": rf_gap_ms} if rf_gap_ms is not None else {}),
                 # The RF backend's frame time (time.monotonic_ns, shared by all
                 # processes): the audio service logs how late the burst arrived.
                 "rf_ns": packet.monotonic_ns,
                 **frame_data,
                 **({"soft_fec": _soft_voice_fec(blocks_payload, soft_fields)}
                    if soft_fields and not packet.flags & FRAME_FLAG_INVERTED else {}),
                 **({"codec": RALCWI, "codec_source": "inverted_sync", "polarity_inverted": True}
                    if packet.flags & FRAME_FLAG_INVERTED else {}),
                 # RALCWI: the payload's 288 soft values (TCH1+TCH2, payload bit order, polarity normalized,
                 # positive = 0) for the optional soft-decision correction and for recordings.
                 **({"soft_bits": pack_soft_bits(np.concatenate((soft_fields["TCH1"], soft_fields["TCH2"])))}
                    if soft_fields and packet.flags & FRAME_FLAG_INVERTED
                    and len(soft_fields["TCH1"]) + len(soft_fields["TCH2"]) == 8 * len(blocks_payload) else {}),
                 # Sync bursts (PICH / CSM) received just before this burst.
                 **({"sync": sync} if sync else {}),
                 # Flywheel: no sync word was detected for this frame. The
                 # audio service plays it only with "flywheel_recovery".
                 **({"recovered": True} if recovered else {})},
    )


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run the split multi-channel protocol service.")
    parser.add_argument("--headless", action="store_true", help="Disable the local dashboard UI.")
    parser.add_argument("--status-socket", help="Optional UDS socket path used to publish status events.")
    return parser.parse_args(argv)


def _publish_channel_state(status_publisher, channel_id, channel_context):
    if status_publisher is None:
        return
    status_publisher.publish(
        channel_id=channel_id,
        payload_dict={
            "event": "channel_state",
            "rx_status": channel_context.rx_status,
            "protocol_status": channel_context.audio_status,
            "csm": channel_context.csm,
            "sacch": channel_context.sacch,
        },
    )


def _format_protocol_debug(debug_stats):
    return (
        f"frm={debug_stats.frames_received} sync={debug_stats.sync_bursts} "
        f"traf={debug_stats.traffic_bursts} ipc={debug_stats.voice_sent}/{debug_stats.voice_send_blocked} "
        f"rich_fail={debug_stats.rich_decode_failures} sacch={debug_stats.sacch_crc_ok}/{debug_stats.sacch_crc_fail}"
    )


def _format_protocol_service_summary(debug_by_channel, current_time):
    totals = ProtocolDebugStats()
    active_channels = 0

    for debug_stats in debug_by_channel.values():
        totals.frames_received += debug_stats.frames_received
        totals.rich_decode_failures += debug_stats.rich_decode_failures
        totals.sync_bursts += debug_stats.sync_bursts
        totals.traffic_bursts += debug_stats.traffic_bursts
        totals.voice_sent += debug_stats.voice_sent
        totals.voice_send_blocked += debug_stats.voice_send_blocked
        totals.sacch_crc_ok += debug_stats.sacch_crc_ok
        totals.sacch_crc_fail += debug_stats.sacch_crc_fail
        if debug_stats.last_frame_at and (current_time - debug_stats.last_frame_at) <= DEBUG_ACTIVE_WINDOW_SEC:
            active_channels += 1

    return (
        f"frames={totals.frames_received} sync={totals.sync_bursts} traffic={totals.traffic_bursts} "
        f"ipc={totals.voice_sent}/{totals.voice_send_blocked} rich_fail={totals.rich_decode_failures} "
        f"sacch={totals.sacch_crc_ok}/{totals.sacch_crc_fail} active={active_channels}"
    )


def _maybe_publish_protocol_metrics(status_publisher, debug_by_channel, next_report_at, current_time):
    if current_time < next_report_at:
        return next_report_at

    status_publisher.publish(
        payload_dict={
            "event": "service_metrics",
            "summary": _format_protocol_service_summary(debug_by_channel, current_time),
        }
    )

    for channel_id, debug_stats in debug_by_channel.items():
        if debug_stats.frames_received <= 0:
            continue
        if (current_time - debug_stats.last_frame_at) > DEBUG_ACTIVE_WINDOW_SEC and debug_stats.voice_send_blocked <= 0:
            continue
        status_publisher.publish(
            channel_id=channel_id,
            payload_dict={
                "event": "channel_state",
                "protocol_debug": _format_protocol_debug(debug_stats),
            },
        )

    return current_time + DEBUG_REPORT_INTERVAL_SEC


def _close_idle_channels(channels, current_time, status_publisher):
    """Close every channel without a frame for CHANNEL_CLOSE_TIMEOUT; True if any closed."""
    closed = False
    for channel_id, ctx_ch in channels.items():
        if ctx_ch.rx_status == "OPEN" and (current_time - ctx_ch.last_update) > CHANNEL_CLOSE_TIMEOUT:
            ctx_ch.rx_status = "CLOSE"
            ctx_ch.audio_status = "Idle"
            closed = True
            _publish_channel_state(status_publisher, channel_id, ctx_ch)
    return closed


class ProtocolEngine:
    """The service's decisions without sockets or the clock, so the C protocol service
    (native_ui/src/protocol_service.c) can be checked against them on the same input.

    ``frame(payload, now)`` takes one frame packet as received, ``tick(now)`` runs after
    every poll; both return True when the console dashboard changed. Voice bursts go to
    ``send_voice(bytes) -> bool`` and status events to ``publisher.publish(channel_id=,
    payload_dict=)``. ``now`` is time.time().
    """

    def __init__(self, send_voice, publisher, now, flywheel=None):
        self.send_voice = send_voice
        self.publisher = publisher
        self.channels = {}
        self.debug_by_channel = {}
        self.voice_gaps = VoiceGapTracker()
        self.voice_burst_index = 0
        self.started_at = now
        self.next_debug_report_at = now + DEBUG_REPORT_INTERVAL_SEC
        self.flywheel = flywheel if flywheel is not None else FlywheelStats()

    def tick(self, current_time):
        # Every pass, not only when no frame arrived: frames of busy channels
        # (or flywheel probes) can arrive within every 100 ms poll, and a
        # channel that got one stray sync match then stayed OPEN for minutes.
        closed = _close_idle_channels(self.channels, current_time, self.publisher)
        self.next_debug_report_at = _maybe_publish_protocol_metrics(
            self.publisher, self.debug_by_channel, self.next_debug_report_at, current_time)
        return closed

    def _send(self, packet, channel_id, fields, soft_fields, rich_data, sacch_data, recovered=False):
        """One voice burst out; True when a client took it."""
        ctx_ch = self.channels[channel_id]
        rf_gap_ms = self.voice_gaps.gap_ms(channel_id, packet.monotonic_ns)
        missed = (self.voice_gaps.recovered if recovered else self.voice_gaps.voice)(channel_id, packet.monotonic_ns)
        voice_packet = _voice_burst(
            packet, channel_id, fields, soft_fields, rich_data, sacch_data, ctx_ch.csm, missed,
            self.voice_burst_index, recovered=recovered, rf_gap_ms=rf_gap_ms,
            # A weak call can open with recovered bursts only: they
            # carry its sync burst (CSM) on, or it ages out unseen.
            sync=_take_sync(ctx_ch.pending_sync, packet.monotonic_ns))
        self.voice_burst_index += 1
        return self.send_voice(voice_packet.encode())

    def frame(self, payload, current_time):
        channels, voice_gaps, flywheel = self.channels, self.voice_gaps, self.flywheel
        packet = FramePacket.decode(payload)
        known_ctx = channels.get(packet.channel_id)
        packet = dual_select.resolve(packet, getattr(known_ctx, "known_sacch", None))
        # How long after the RF backend built it the frame got here (a
        # lookback sync burst carries when it was received, up to 1.5 s back).
        if not packet.flags & FRAME_FLAG_LOOKBACK:
            stall_probe.note_max("frame_delay_ms", (time.monotonic_ns() - packet.monotonic_ns) / 1e6)
        if packet.flags & FRAME_FLAG_FLYWHEEL:
            # Never updates the channel state; a valid traffic
            # frame of a confirmed call goes on as a recovered burst.
            recovered = flywheel.probe(packet, current_time, getattr(known_ctx, "known_sacch", None))
            flywheel.maybe_log(current_time)
            if recovered and packet.channel_id in channels and not flywheel_same_call(
                    channels[packet.channel_id], recovered[3]):
                flywheel.foreign += 1      # another identity: noise passing the 6-bit CRC
                recovered = None
            if recovered and packet.channel_id in channels:
                self._send(packet, packet.channel_id, *recovered, recovered=True)
            return False
        channel_id = packet.channel_id
        channel_changed = False

        if channel_id not in channels:
            channels[channel_id] = ChannelContext()
            channel_changed = True

        ctx_ch = channels[channel_id]
        inverted = bool(packet.flags & FRAME_FLAG_INVERTED)
        if getattr(ctx_ch, "frame_inverted", False) != inverted:
            ctx_ch.csm = ctx_ch.csm_user = ctx_ch.sacch = None
            ctx_ch.pending_sync.clear()
            ctx_ch.ralcwi_ok_at = None
            ctx_ch.ralcwi_held = []
            ctx_ch.known_sacch.clear()
            ctx_ch.frame_inverted = inverted
            voice_gaps.non_voice(channel_id)
        if current_time - ctx_ch.last_update > 2:
            ctx_ch.csm = None
            ctx_ch.csm_user = None
            ctx_ch.sacch = None
            ctx_ch.known_sacch.clear()
        debug_stats = self.debug_by_channel.setdefault(channel_id, ProtocolDebugStats())
        debug_stats.frames_received += 1
        debug_stats.last_frame_at = current_time

        if ctx_ch.rx_status != "OPEN":
            ctx_ch.rx_status = "OPEN"
            channel_changed = True

        ctx_ch.last_update = current_time
        voice_gaps.frame(channel_id, packet.missed)

        fields, soft_fields = _decode_frame_fields(packet)

        try:
            rich_data = decode_rich(fields["RICH"])
        except Exception:
            debug_stats.rich_decode_failures += 1
            voice_gaps.non_voice(channel_id)
            return False

        if rich_data["F"] != 1:
            voice_gaps.non_voice(channel_id)

        if rich_data["F"] == 0:
            debug_stats.sync_bursts += 1
            pich_data = decode_sync_pich(fields, soft_fields)
            _note_sync(ctx_ch.pending_sync, _sync_entry(rich_data, pich_data, packet.monotonic_ns,
                                                      bool(packet.flags & FRAME_FLAG_LOOKBACK),
                                                      bool(packet.flags & FRAME_FLAG_COMBINED)))
            if rich_data.get("Parity_OK") and pich_data.get("CRC_OK") and ctx_ch.csm != pich_data.get("CSM"):
                ctx_ch.csm = pich_data.get("CSM")
                ctx_ch.csm_user = None       # learnt from the next good SACCH
                ctx_ch.known_sacch.clear()   # another call
                channel_changed = True

            if ctx_ch.audio_status != "Sync Burst":
                ctx_ch.audio_status = "Sync Burst"
                channel_changed = True

            if channel_changed:
                _publish_channel_state(self.publisher, channel_id, ctx_ch)
            return channel_changed

        if rich_data["F"] != 1:
            return False

        debug_stats.traffic_bursts += 1
        sacch_data = decode_sacch_known(fields["SACCH"], soft_fields.get("SACCH"), ctx_ch.known_sacch)
        flywheel.received(channel_id, sacch_data.get("CRC_OK"), current_time)
        if sacch_data.get("CRC_OK"):
            debug_stats.sacch_crc_ok += 1
            if rich_data.get("Parity_OK") and sacch_data.get("MsgType", 0) in VOICE_CONTROL_MSG_TYPES and ctx_ch.sacch != sacch_data:
                ctx_ch.sacch = sacch_data
                channel_changed = True
            if (rich_data.get("Parity_OK") and sacch_data.get("MsgType", 0) in VOICE_CONTROL_MSG_TYPES
                    and csm_follows_user(ctx_ch, sacch_data.get("UserCode"))):
                channel_changed = True
        else:
            debug_stats.sacch_crc_fail += 1

        batch = [(packet, fields, soft_fields, rich_data, sacch_data)]
        if inverted:
            # Reversed polarity alone is no proof of RALCWI: noise matching the
            # sync word either way must not open a RALCWI call.
            batch = ralcwi_release(ctx_ch, batch[0], fields, current_time)
            if not batch:
                debug_stats.ralcwi_rejected += 1
                return False

        for b_packet, b_fields, b_soft, b_rich, b_sacch in batch:
            if self._send(b_packet, channel_id, b_fields, b_soft, b_rich, b_sacch):
                debug_stats.voice_sent += 1
                next_audio_status = "Traffic->IPC"
            else:
                debug_stats.voice_send_blocked += 1
                next_audio_status = "Traffic (no client)"

        if ctx_ch.audio_status != next_audio_status:
            ctx_ch.audio_status = next_audio_status
            channel_changed = True

        if channel_changed:
            _publish_channel_state(self.publisher, channel_id, ctx_ch)
        return channel_changed


def main(argv=None):
    args = _parse_args(argv)
    frame_socket_path = resolve_frame_socket_path(channel_count=CHANNEL_COUNT)
    voice_socket_path = resolve_voice_socket_path(channel_count=CHANNEL_COUNT)
    status_publisher = StatusPublisher(socket_path=args.status_socket, source=STATUS_SOURCE_PROTOCOL)
    stall_probe.start_status(STATUS_SOURCE_PROTOCOL, args.status_socket)
    profile_hook.start("protocol")

    frame_client = UdsSeqpacketClient(socket_path=frame_socket_path)
    voice_server = UdsSeqpacketServer(socket_path=voice_socket_path)
    poller = Poller()
    poller.register(frame_client.fileno(), POLLIN)

    engine = ProtocolEngine(voice_server.send, status_publisher, time.time())
    shadow = None
    if os.environ.get("STD_T98_PROTOCOL_SHADOW") == "1":
        # The C protocol service alongside, on the same frames (core/protocol/native_shadow.py).
        try:
            from core.protocol.native_shadow import Shadow
            shadow = Shadow(engine, engine.started_at)   # the same first metrics time
        except Exception as exc:     # a missing or older protocol_core: run without the check
            print(f"protocol shadow check not started: {exc!r}", file=sys.stderr)

    if not args.headless:
        print(f"Protocol service listening to frames on {frame_socket_path}")
        print(f"Protocol service publishing voice bursts on {voice_socket_path}\n")
        print("\n" * 15, end="")
        printed_lines = print_dashboard(engine.channels, 0, title="STD-T98 Multi Protocol Service")
    else:
        printed_lines = 0

    status_publisher.publish(
        payload_dict={
            "event": "service_started",
            "service": "protocol",
            "frame_socket": frame_socket_path,
            "voice_socket": voice_socket_path,
        }
    )

    try:
        loop_started = None
        while True:
            profile_hook.tick()
            if stall_probe.ENABLED and loop_started is not None:
                stall_probe.record("protocol_loop", loop_started, time.perf_counter())
            events = dict(poller.poll(100))
            loop_started = time.perf_counter()
            current_time = time.time()
            dashboard_changed = False

            if frame_client.fileno() in events:
                while True:
                    payload = frame_client.try_recv()
                    if not payload:
                        break
                    changed = engine.frame(payload, current_time)
                    if shadow is not None:
                        shadow.frame(payload, current_time, changed)
                    dashboard_changed = changed or dashboard_changed
            changed = engine.tick(current_time)
            if shadow is not None:
                shadow.tick(current_time, changed)
            dashboard_changed = changed or dashboard_changed

            if dashboard_changed and not args.headless:
                printed_lines = print_dashboard(engine.channels, printed_lines, title="STD-T98 Multi Protocol Service")

    except KeyboardInterrupt:
        if not args.headless:
            sys.stdout.write("\n")
            print("Protocol service stopped by user.")
    finally:
        status_publisher.close()
        frame_client.close()
        voice_server.close()


if __name__ == "__main__":
    main()
