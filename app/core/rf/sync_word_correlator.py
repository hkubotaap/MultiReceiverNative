# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import os
import tempfile
import time
from collections import deque

import numpy as np
from core.rf.gr_compat import gr

from core.pipeline.runtime_status import StatusPublisher
from core.pipeline.stall_probe import timed
from core.protocol.dewhiten import dewhiten, dewhiten_soft
from core.protocol.frame_layout import (decode_soft_symbols, encode_soft_symbols, parse_frame_symbols,
                                        quantize_float_symbols, soft_bit_values, split_soft_bits)
from core.protocol.rich import decode_rich
from core.protocol.sacch import decode_sacch
from core.rf.sync_lookback import BurstCombiner, decode_sync_burst, find_sync_burst, synth_sync_burst
from ipc.message_schema import (FRAME_FLAG_BACKFILL, FRAME_FLAG_COMBINED, FRAME_FLAG_DUAL, FRAME_FLAG_FLYWHEEL, FRAME_FLAG_LOOKBACK, FRAME_FLAG_INVERTED,
                                FRAME_FLAG_SOFT_SYMBOLS, FRAME_FLAG_SYNC_DETECTED, STATUS_SOURCE_RF,
                                FramePacket)
from ipc.transport.uds_seqpacket import UdsSeqpacketServer, resolve_frame_socket_path, resolve_status_socket_path


RF_DEBUG_REPORT_INTERVAL_SEC = 1.0
RF_DEBUG_ACTIVE_WINDOW_SEC = 2.0
# Longest run of undetected frame slots still counted as the same
# transmission (12 x 80 ms); a longer gap starts a new one (missed = 0).
MAX_TRACKED_MISSED_FRAMES = 12
# Flywheel probe: symbols either side of the expected next-frame start.
FLYWHEEL_SLACK = 2
# After a live band switch, symbols still in the per-channel chains belong to
# the old band (~0.15 s of batching and filters); they are dropped this long.
# Longer than the protocol service's 0.5 s channel close and the audio
# service's 0.5 s settings poll, so a call on the new band never continues
# the old band's call on the same channel number.
BAND_SWITCH_SETTLE_SECONDS = 0.6
# 通話の頭の同期バースト探し (with a lookback_source, i.e. the C channel bank):
# at most one search (~15 ms) per channel per this many symbols (0.25 s of
# signal; counted in symbols so a faster-than-real-time replay behaves the
# same); noise false syncs and mid-call dropouts trigger it too.
LOOKBACK_MIN_INTERVAL_SYMBOLS = 600
# All channels together search at most this often per second (a search over the
# 2.5 s ring takes ~70 ms; the 2026-10-24 night peaked at 8 searches in a second).
LOOKBACK_MAX_PER_SECOND = 5
# A call start whose search the per-second limit held back stays pending: the
# following frames retry it (they continue the call, so they would not start one)
# while its head is still in the 2.5 s ring.
LOOKBACK_PENDING_SYMBOLS = 3600
# A frame this close (symbols) to the slot right after the previous frame
# continues the same transmission without a gap.
SAME_CALL_SLACK_SYMBOLS = 3
BAUD_RATE = 2400.0
# 他chへの混入 (ghost frames): a strong nearby transmitter also shows up on other
# channels as copies 20-32 dB down (RTL-SDR, 2026-10-23 capture: at multiples of
# 56.25 kHz = 28.8 MHz xtal / 512 from it, and around its mirror image about the
# tuned centre), and those copies decode as calls of their own. With channel
# powers (the C channel bank) a frame is dropped when a channel at least
# GHOST_MARGIN_DB stronger carries the same frame, or sits at a spur offset.
GHOST_MARGIN_DB = 15.0
GHOST_MATCH = 0.85              # share of equal hard symbols (noise: ~0.25)
GHOST_RECENT_SEC = 0.5
# Powers are compared as each channel's peak over this long: a lookback burst
# is up to 1 s old, and a batch at a transmission's edge must not let it pass.
GHOST_POWER_HOLD_SEC = 1.0
GHOST_SPUR_ORDERS = 8           # spur offsets k x step, k = 1..8
GHOST_SPUR_SLACK = 0.5          # the exact channel only (its spread into the neighbours is weaker)
RTL_SPUR_STEP_HZ = 56250.0
# 強い局の同期: the strict sync match that goes with the pre-discriminator filter
# (0.13, 弱い局向けの復調 0.10) keeps noise from making frames on idle channels, but a
# narrow pre-filter leaves even a clean strong signal close to the threshold (1600 Hz:
# an SSE of 4-6 against 6.4, 2026-10-23 own TX), so any disturbance missed a frame mid-call. A channel this far above the
# median channel power (the noise floor) is matched at STRONG_SYNC_RATIO.
STRONG_CHANNEL_DB = 20.0
STRONG_SYNC_RATIO = 0.2
# 頭探しの診断 (off unless STD_T98_LOOKBACK_DUMP=1): a search that found nothing
# on a channel at least LOOKBACK_DUMP_MIN_DB above the noise floor saves its
# samples (float32 .npy, ~625 KB, and the channel IQ) to %TEMP%/std-t98-lookback
# for offline study, at most one per channel per LOOKBACK_DUMP_INTERVAL_SEC (a
# transmission start always), the newest LOOKBACK_DUMP_KEEP kept, each attempt
# logged to lookback.log there (~150 MB and a few MB of log a day when on).
LOOKBACK_DUMP_MIN_DB = 3.0
LOOKBACK_DUMP_INTERVAL_SEC = 5.0
LOOKBACK_DUMP_KEEP = 200
# フレームの切り出し直し (core/rf/frame_refine.py): each frame read again from the
# matched-filter ring and sent as a further candidate; "0" turns it off.
FRAME_REFINE_ENV = "STD_T98_FRAME_REFINE"
# さかのぼり回収: when a transmission's first frame is detected (a call start, a reply
# off the previous slot grid, a timing jump), the slots before it are read again from
# the ring (frame_refine) and the traffic frames of the same station (RICH, SACCH CRC,
# UserCode/MakerCode of the detected frame) are sent ahead of it. On the 2026-10-01
# live capture: 31 more frames on 206 detected (+12 %), 1-4 per transmission start.
BACKFILL_ENV = "STD_T98_BACKFILL"            # "0" turns it off
BACKFILL_MAX_SLOTS = 8                       # slots read back at most
BACKFILL_STOP_FAILURES = 2                   # unreadable slots in a row end the search
BACKFILL_MATCH = 0.85                        # share of equal hard symbols = already sent
BACKFILL_MAX_PER_SECOND = 10                 # searches over all channels (~2-3 ms a slot)
SENT_FRAMES_KEPT = 40                        # per channel, compared against (~3 s of a call)


def traffic_identity(frame):
    """(UserCode, MakerCode) of a readable traffic frame (+-1/+-3, polarity normalized):
    RICH parity and F=1, SACCH CRC; else None."""
    fields = parse_frame_symbols(dewhiten(quantize_float_symbols(frame)))
    try:
        rich = decode_rich(fields["RICH"])
    except Exception:
        return None
    if not (rich.get("Parity_OK") and rich.get("F") == 1):
        return None
    soft = split_soft_bits(soft_bit_values(dewhiten_soft(np.asarray(frame, dtype=np.float32))))
    sacch = decode_sacch(fields["SACCH"], soft.get("SACCH"))
    if not sacch.get("CRC_OK"):
        return None
    return sacch.get("UserCode"), sacch.get("MakerCode")


def delivered(sent, frame, identity, polarity):
    """True when one of ``sent`` ((hard, float) frames sent recently on the channel) is the
    slot of ``frame`` (BACKFILL_MATCH of the hard symbols) and reads as this station's
    traffic frame. A sent copy that does not decode (e.g. a flywheel probe a few symbols
    off the slot) leaves the slot to the better reading."""
    hard = quantize_float_symbols(frame)
    for sent_hard, sent_frame in sent:
        if np.mean(hard == sent_hard) >= BACKFILL_MATCH and traffic_identity(sent_frame * polarity) == identity:
            return True
    return False


def _scan_library():
    """chanbank.dll when it has the C sync-word scan (sync_scan.c), else None (the NumPy scan)."""
    try:
        from core.rf.native import load_library
        lib = load_library()
    except (ImportError, OSError):
        return None
    return lib if hasattr(lib, "ss_scan_rows") else None


def lookback_diagnostics_enabled():
    """頭探しの診断 (dumps, IQ ring, lookback.log): only with STD_T98_LOOKBACK_DUMP=1."""
    return os.environ.get("STD_T98_LOOKBACK_DUMP", "0") == "1"


def _diagnostics_text(diagnostics):
    """lookback.log: the best sync-burst-like candidate of a failed search."""
    if not diagnostics or (not diagnostics.get("candidates") and "fit" not in diagnostics):
        return " (F=0候補なし)"
    text = f" F=0候補{diagnostics.get('candidates', 0)}"
    if "fit" in diagnostics:
        text += (f" 最良M4: fit={diagnostics['fit']} 終端の{diagnostics['before_end_s']}s前"
                 f" CSM={diagnostics['csm']}(CRC不合格) 予約0={diagnostics['reserve_zeros']}/44"
                 f" TCH2一致={diagnostics['tch2']}")
        if "odd_tch1" in diagnostics:
            text += (f" 綺麗なのに読めない: UC={diagnostics['odd_user']} 訂正{diagnostics['odd_pich_errors']}"
                     f" TCH1={diagnostics['odd_tch1']} TCH2={diagnostics['odd_tch2']}")
    else:
        text += " (M=4なし)"
    return text


class SystemClock:
    """The correlator's clock: time.monotonic() and time.monotonic_ns()."""

    monotonic = staticmethod(time.monotonic)
    monotonic_ns = staticmethod(time.monotonic_ns)


class SyncWordCorrelator(gr.basic_block):
    """Sync-word scanner for every channel; consumes each input independently.

    Each channel's symbol timing loop runs at a slightly different rate
    (~10 symbols/s apart on open-squelch noise). A sync block consumes the same
    count from every input, so the fastest channel's surplus piled up until its
    buffer filled and the whole flowgraph stopped (~20-30 min, CPU idle, no
    reception). Here every call takes everything each input has.
    """

    def __init__(
        self,
        channel_count,
        sync_word=None,
        packet_len=192,
        socket_path=None,
        abs_limit=None,
        threshold_ratio=None,
        error_threshold_ratio=None,
        input_gain=1.0,
        batch_symbols=1,
        transport=None,
        status_publisher=None,
        clock=None,
    ):
        self.channel_count = int(channel_count)
        # time.monotonic(_ns) by default; a replay can pass a clock driven by its samples, so the per-second
        # limits and the frame times do not depend on how fast it runs (tests compare whole runs).
        self.clock = clock if clock is not None else SystemClock()
        self.input_gain = float(input_gain)
        # Called once input 0 holds this many symbols; the Python gateway's
        # per-call cost with 97 inputs (~0.4 core at ~140 calls/s) drops with
        # the call rate. Other inputs never wait: whatever they hold is taken.
        self.batch_symbols = max(1, int(batch_symbols))
        gr.basic_block.__init__(
            self,
            name="Sync Word Correlator",
            in_sig=[np.float32] * self.channel_count,
            out_sig=None,
        )

        if threshold_ratio is None and error_threshold_ratio is None:
            raise ValueError("Either threshold_ratio or error_threshold_ratio must be provided.")
        if threshold_ratio is not None and error_threshold_ratio is not None:
            raise ValueError("threshold_ratio and error_threshold_ratio are mutually exclusive.")

        if sync_word is None:
            sync_word = [-3.0, +1.0, -3.0, +3.0, -3.0, -3.0, +3.0, +3.0, -1.0, +3.0]
        self.sync_word = np.asarray(sync_word, dtype=np.float32)
        self.sync_word_length = len(self.sync_word)

        self.packet_len = int(packet_len)
        if self.packet_len < self.sync_word_length:
            raise ValueError("packet_len must be >= length of sync_word")

        sync_word_energy = float(np.dot(self.sync_word, self.sync_word))
        self.sync_word_energy = sync_word_energy
        if threshold_ratio is not None:
            self.detection_mode = "correlation"
            self.match_threshold = sync_word_energy * float(threshold_ratio)
            self.abs_limit = float(abs_limit if abs_limit is not None else 4.0)
        else:
            self.detection_mode = "sse"
            self.threshold_ratio = float(error_threshold_ratio)
            self.match_threshold = sync_word_energy * float(error_threshold_ratio)
            self.abs_limit = None

        # One row per channel; shift_registers[ch] are views into it, so the
        # per-channel path and the all-channel fast path share the same state.
        self.shift_matrix = np.zeros((self.channel_count, self.sync_word_length), dtype=np.float32)
        self.shift_registers = [self.shift_matrix[channel] for channel in range(self.channel_count)]
        # False runs every channel through the per-channel scan (reference behaviour).
        self.vectorized = True
        # The SSE scan's window metrics in C (chanbank.dll, sync_scan.c): the same values as the
        # NumPy code below, which stays as the reference (native_scan = False) and for correlation.
        self._scan_lib = _scan_library() if self.detection_mode == "sse" else None
        self.native_scan = self._scan_lib is not None
        # The C channel bank's symbol rows (channels x capacity float32) while the batch it
        # produced is being scanned (ChannelBankSink sets it around process_symbols), else None.
        self.symbol_matrix = None
        if self._scan_lib is not None:
            self._scan_result = np.zeros(2, dtype=np.int32)
            self._scan_values = np.zeros(2, dtype=np.float32)
        self.collecting = [False] * self.channel_count
        self.packet_inverted = [False] * self.channel_count
        self.packet_bufs = [None] * self.channel_count
        self.samples_collected = [0] * self.channel_count
        # Per-channel symbol clock: absolute index of each detected sync start,
        # so a skipped frame slot is counted exactly, independent of timing jitter.
        self.symbols_seen = [0] * self.channel_count
        self.last_frame_start = [None] * self.channel_count
        self.frame_missed = [0] * self.channel_count
        self.sequence = 0

        # A second correlator (core/rf/dual_demod.py) passes its own stand-ins.
        if transport is None:
            resolved_socket_path = resolve_frame_socket_path(channel_count=self.channel_count, socket_path=socket_path)
            transport = UdsSeqpacketServer(resolved_socket_path)
        self.transport = transport
        self.status_publisher = status_publisher or StatusPublisher(
            socket_path=resolve_status_socket_path(channel_count=self.channel_count),
            source=STATUS_SOURCE_RF,
        )
        self.next_debug_report_at = self.clock.monotonic() + RF_DEBUG_REPORT_INTERVAL_SEC
        self.sync_detect_count = [0] * self.channel_count
        self.frame_send_ok = [0] * self.channel_count
        self.frame_send_fail = [0] * self.channel_count
        self.last_metric = [None] * self.channel_count
        self.best_metric = [None] * self.channel_count
        self.last_detect_metric = [None] * self.channel_count
        self.last_detect_at = [0.0] * self.channel_count
        # Flywheel probe: after each frame, the next MAX_TRACKED_MISSED_FRAMES
        # slots of a channel are cut out (best sync offset within
        # FLYWHEEL_SLACK) whenever no sync word was detected there, and sent
        # with FRAME_FLAG_FLYWHEEL so the protocol service can count how many
        # would have decoded. Only channels in a call keep a symbol history.
        self.flywheel_probe = os.environ.get("STD_T98_FLYWHEEL_PROBE", "1") != "0"
        self.fly_next = [None] * self.channel_count
        self.fly_left = [0] * self.channel_count
        self.fly_inverted = [False] * self.channel_count
        self.fly_hist = [None] * self.channel_count
        self.fly_hist_start = [0] * self.channel_count
        self.fly_sent = [0] * self.channel_count
        self.fly_chunk = [((), 0)] * self.channel_count  # this work call's (symbols, absolute start)
        # 通話の頭の同期バースト探し: callable(channel index) -> (matched-filter
        # samples oldest first, samples per symbol), set by the C channel bank.
        # When a call's first frame is not a sync burst, the samples are searched
        # for the call's sync burst (its CSM), which the timing loop often missed.
        self.lookback_source = None
        # フレームの切り出し直し: callable(channel index, symbols back from the last
        # symbol, inverted) -> re-extracted frame or None (core.rf.frame_refine.make_source).
        self.refine_source = None
        self.frame_refine = os.environ.get(FRAME_REFINE_ENV, "1") != "0"
        self.refine_sent = [0] * self.channel_count     # frames sent with a differing re-extraction
        self.backfill = os.environ.get(BACKFILL_ENV, "1") != "0"
        self.backfill_sent = [0] * self.channel_count
        self._backfill_times = []
        # Hard symbols of every candidate sent recently (detected, flywheel, backfill), so a
        # slot read back is not delivered twice; and the last frame time sent per channel.
        self._sent_hard = [deque(maxlen=SENT_FRAMES_KEPT) for _ in range(self.channel_count)]
        self._last_sent_ns = [0] * self.channel_count
        # Start (symbol index) of the frame being handed to the transport: the 両方式 and
        # 2台受信 selectors time each frame by it.
        self.send_start = [None] * self.channel_count
        # 頭探しの診断: callable(channel index) -> (input IQ complex64 oldest first, rate Hz).
        self.iq_source = None
        self.prev_frame_start = [None] * self.channel_count
        self.lookback_next_at = [None] * self.channel_count   # symbol index
        self.lookback_tried = [0] * self.channel_count
        self.lookback_found = [0] * self.channel_count
        self.lookback_last_ns = [None] * self.channel_count  # (received ns, CSM) of the last burst sent
        self.combiner = BurstCombiner()          # 同期バーストの重ね合わせ
        self.lookback_combined = [0] * self.channel_count
        # The current transmission's CSM is known (found, combined or detected): its
        # later dropouts start no search. Cleared when a new transmission starts.
        self.lookback_done = [False] * self.channel_count
        self.lookback_pending = [None] * self.channel_count   # start symbol of a held-back search
        self._search_times = []
        self.lookback_dump_dir = (os.path.join(tempfile.gettempdir(), "std-t98-lookback")
                                  if lookback_diagnostics_enabled() else None)
        self._lookback_dumped_at = [0.0] * self.channel_count
        # 他chへの混入: callable() -> per-channel input power of the current batch
        # (C channel bank), and the raster: {"spacing_hz", "center_index" (0-based
        # channel at the tuned centre), "num_channels", "spur_step_hz" or None}.
        self.power_source = None
        self.ghost_plan = None
        self._power_db = None           # per-channel peak power (dB) over GHOST_POWER_HOLD_SEC
        self._power_history = []        # (monotonic, dB per channel) of recent batches
        self._strong_peaks = None       # transmitter channels of this batch, strongest first
        self._recent_frames = []        # (monotonic, channel index, hard symbols) of kept frames
        self.ghost_dropped = [0] * self.channel_count
        # Per-channel SSE threshold (strong channels relaxed); None = match_threshold everywhere.
        self._thresholds = None
        self._reset_requested = False
        self._discard_until = 0.0

    def request_reset(self):
        """Forget every channel's scan state (band switch); safe from any thread.

        Applied at the start of the next work call, which then drops input for
        BAND_SWITCH_SETTLE_SECONDS.
        """
        self._reset_requested = True

    def _reset_channels(self):
        self.shift_matrix[:] = 0
        for channel_index in range(self.channel_count):
            self._sent_hard[channel_index].clear()
            self.collecting[channel_index] = False
            self.packet_inverted[channel_index] = False
            self.packet_bufs[channel_index] = None
            self.samples_collected[channel_index] = 0
            self.last_frame_start[channel_index] = None
            self.prev_frame_start[channel_index] = None
            self.lookback_next_at[channel_index] = None
            self.lookback_done[channel_index] = False
            self.lookback_pending[channel_index] = None
            self.frame_missed[channel_index] = 0
            self.fly_next[channel_index] = None
            self.fly_left[channel_index] = 0
            self.fly_inverted[channel_index] = False
            self.fly_hist[channel_index] = None
            self.last_detect_at[channel_index] = 0.0
            self.last_metric[channel_index] = None
            self.best_metric[channel_index] = None
        self._recent_frames = []
        self._power_history = []
        self._thresholds = None

    def stop(self):
        self.transport.close()
        self.status_publisher.close()
        return True

    def _start_collection(self, channel_index, initial_window):
        inverted = float(np.dot(initial_window, self.sync_word)) < 0
        if inverted != self.packet_inverted[channel_index]:
            self.combiner.failed.pop(channel_index, None)
            self.lookback_done[channel_index] = False
            self.lookback_pending[channel_index] = None
        self.packet_inverted[channel_index] = inverted
        self.packet_bufs[channel_index] = np.empty(self.packet_len, dtype=np.float32)
        self.packet_bufs[channel_index][: self.sync_word_length] = initial_window
        self.samples_collected[channel_index] = self.sync_word_length
        self.collecting[channel_index] = True

    def set_threshold_ratio(self, ratio):
        if not np.isfinite(ratio) or ratio <= 0:
            raise ValueError("Sync threshold ratio must be positive and finite")
        self.threshold_ratio = float(ratio)
        self.match_threshold = float(np.dot(self.sync_word, self.sync_word)) * self.threshold_ratio

    def _sync_metric(self, channel_index):
        if self.detection_mode == "correlation":
            return abs(float(np.dot(self.shift_registers[channel_index], self.sync_word)))

        values = self.shift_registers[channel_index]
        return float(min(np.sum((values - self.sync_word) ** 2),
                         np.sum((values + self.sync_word) ** 2)))

    def _update_metric_stats(self, channel_index, metric):
        self.last_metric[channel_index] = metric
        best_metric = self.best_metric[channel_index]
        if best_metric is None:
            self.best_metric[channel_index] = metric
            return

        if self.detection_mode == "correlation":
            if metric > best_metric:
                self.best_metric[channel_index] = metric
            return

        if metric < best_metric:
            self.best_metric[channel_index] = metric

    def _sync_detected(self, channel_index, metric=None):
        if metric is None:
            metric = self._sync_metric(channel_index)

        if self.detection_mode == "correlation":
            return metric >= self.match_threshold

        return metric <= self.match_threshold

    def _format_metric(self, metric):
        if metric is None:
            return "n/a"
        return f"{metric:.1f}"

    def _channel_debug_summary(self, channel_index):
        metric_name = "corr" if self.detection_mode == "correlation" else "sse"
        return (
            f"sync={self.sync_detect_count[channel_index]} ipc={self.frame_send_ok[channel_index]}/{self.frame_send_fail[channel_index]} "
            f"{metric_name}={self._format_metric(self.last_detect_metric[channel_index])} "
            f"thr={self.match_threshold:.1f} best={self._format_metric(self.best_metric[channel_index])}"
            + (f" 頭探し={self.lookback_found[channel_index]}/{self.lookback_tried[channel_index]}"
               if self.lookback_tried[channel_index] else "")
            + (f" 重ね合わせ={self.lookback_combined[channel_index]}" if self.lookback_combined[channel_index] else "")
            + (f" 混入除去={self.ghost_dropped[channel_index]}" if self.ghost_dropped[channel_index] else "")
            + (f" 切り出し直し={self.refine_sent[channel_index]}" if self.refine_sent[channel_index] else "")
            + (f" さかのぼり={self.backfill_sent[channel_index]}" if self.backfill_sent[channel_index] else "")
        )

    def _maybe_publish_debug_metrics(self):
        current_time = self.clock.monotonic()
        if current_time < self.next_debug_report_at:
            return

        active_channels = sum(
            1
            for last_detect_at in self.last_detect_at
            if last_detect_at and (current_time - last_detect_at) <= RF_DEBUG_ACTIVE_WINDOW_SEC
        )
        self.status_publisher.publish(
            payload_dict={
                "event": "service_metrics",
                "summary": (
                    f"sync={sum(self.sync_detect_count)} ipc={sum(self.frame_send_ok)}/{sum(self.frame_send_fail)} "
                    f"mode={self.detection_mode} thr={self.match_threshold:.1f} active={active_channels}"
                ),
            }
        )

        for channel_index in range(self.channel_count):
            if self.sync_detect_count[channel_index] <= 0 and self.frame_send_fail[channel_index] <= 0:
                continue
            if self.last_detect_at[channel_index] and (current_time - self.last_detect_at[channel_index]) > RF_DEBUG_ACTIVE_WINDOW_SEC:
                if self.frame_send_fail[channel_index] <= 0:
                    continue
            self.status_publisher.publish(
                channel_id=channel_index + 1,
                payload_dict={
                    "event": "channel_state",
                    "rf_debug": self._channel_debug_summary(channel_index),
                },
            )

        self.next_debug_report_at = current_time + RF_DEBUG_REPORT_INTERVAL_SEC

    def _append_symbol(self, channel_index, symbol):
        if not self.collecting[channel_index]:
            return

        collected = self.samples_collected[channel_index]
        if collected < self.packet_len:
            self.packet_bufs[channel_index][collected] = float(symbol)
            self.samples_collected[channel_index] += 1

        if self.samples_collected[channel_index] < self.packet_len:
            return

        self._finish_collection(channel_index)

    def _count_missed(self, channel_index, sync_start):
        previous = self.last_frame_start[channel_index]
        self.prev_frame_start[channel_index] = previous
        self.last_frame_start[channel_index] = sync_start
        missed = 0
        if previous is not None:
            missed = int(round((sync_start - previous) / self.packet_len)) - 1
            if not 0 < missed <= MAX_TRACKED_MISSED_FRAMES:
                missed = 0
        self.frame_missed[channel_index] = missed

    @timed("rf.frame")
    def _finish_collection(self, channel_index):
        start = self.last_frame_start[channel_index]
        if self.flywheel_probe and start is not None:
            if self.fly_next[channel_index] is not None:
                # Slots missed before this frame; the history may still lack
                # this work call's symbols if the probe was armed during it.
                self._flywheel_extend(channel_index, *self.fly_chunk[channel_index])
                self._flywheel_slots(channel_index, before=start)
            self.fly_next[channel_index] = start + self.packet_len
            self.fly_left[channel_index] = MAX_TRACKED_MISSED_FRAMES
            self.fly_inverted[channel_index] = self.packet_inverted[channel_index]
            self.fly_hist[channel_index] = self.packet_bufs[channel_index][-FLYWHEEL_SLACK:].copy()
            self.fly_hist_start[channel_index] = start + self.packet_len - FLYWHEEL_SLACK

        if self._ghost(channel_index, self.packet_bufs[channel_index]):
            self.ghost_dropped[channel_index] += 1
        else:
            if self.lookback_source is not None and start is not None:
                self._maybe_lookback(channel_index, start)
            if start is not None:
                self._send_backfill(channel_index, start)

            symbols, dual = self._with_refined(channel_index, start, self.packet_bufs[channel_index],
                                               self.packet_inverted[channel_index])
            packet = FramePacket(
                sequence=self.sequence,
                monotonic_ns=self._frame_ns(channel_index, self.clock.monotonic_ns()),
                channel_id=channel_index + 1,
                flags=(FRAME_FLAG_SYNC_DETECTED | FRAME_FLAG_SOFT_SYMBOLS | dual
                       | (FRAME_FLAG_INVERTED if self.packet_inverted[channel_index] else 0)),
                symbols=symbols,
                missed=self.frame_missed[channel_index],
            )
            self.sequence += 1
            if self._send(channel_index, packet, start):
                self.frame_send_ok[channel_index] += 1
            else:
                self.frame_send_fail[channel_index] += 1

        self.collecting[channel_index] = False
        self.packet_bufs[channel_index] = None
        self.samples_collected[channel_index] = 0

    def _frame_ns(self, channel_index, ns):
        """A frame time for the channel, never before the last one sent (the protocol
        service reads a step back in time as a new call)."""
        ns = max(int(ns), self._last_sent_ns[channel_index] + 1)
        self._last_sent_ns[channel_index] = ns
        return ns

    @timed("rf.send")
    def _send(self, channel_index, packet, start):
        """Hand a frame to the transport, remembering its start and its candidates."""
        self.send_start[channel_index] = start
        symbols = np.asarray(packet.symbols)
        for at in range(0, len(symbols) - self.packet_len + 1, self.packet_len):
            frame = decode_soft_symbols(symbols[at:at + self.packet_len])
            self._sent_hard[channel_index].append((quantize_float_symbols(frame), frame))
        try:
            return self.transport.send(packet.encode())
        finally:
            self.send_start[channel_index] = None

    def _backfill_allowed(self):
        now = self.clock.monotonic()
        self._backfill_times = [t for t in self._backfill_times if now - t < 1.0]
        if len(self._backfill_times) >= BACKFILL_MAX_PER_SECOND:
            return False
        self._backfill_times.append(now)
        return True

    def _traffic_identity(self, frame):
        return traffic_identity(frame)

    def _delivered(self, channel_index, frame, identity, polarity):
        return delivered(self._sent_hard[channel_index], frame, identity, polarity)

    def _backfill_frames(self, channel_index, start):
        """[(slot start, frame, missed)], oldest first: the frames of this station in the
        slots before the transmission's first detected frame at ``start``."""
        if not self.backfill or self.refine_source is None or not self._new_transmission(channel_index, start):
            return []
        inverted = self.packet_inverted[channel_index]
        polarity = -1 if inverted else 1
        identity = self._traffic_identity(self.packet_bufs[channel_index] * polarity)
        if identity is None or not self._backfill_allowed():
            return []
        previous = self.prev_frame_start[channel_index]
        earliest = previous + self.packet_len - SAME_CALL_SLACK_SYMBOLS if previous is not None else None
        found, failures = [], 0
        for slots in range(1, BACKFILL_MAX_SLOTS + 1):
            slot = start - slots * self.packet_len
            if earliest is not None and slot < earliest:
                break                     # the previous detected frame's slot or before it
            try:
                frame = self.refine_source(channel_index, self.symbols_seen[channel_index] - 1 - slot, inverted)
            except Exception as exc:
                print(f"backfill failed on ch{channel_index + 1}: {exc}", flush=True)
                break
            other = None if frame is None else self._traffic_identity(frame * polarity)
            if other is None:
                failures += 1
                if failures >= BACKFILL_STOP_FAILURES:
                    break
                continue
            if other != identity:
                break                     # another station's transmission
            failures = 0
            if self._delivered(channel_index, frame, identity, polarity):
                continue                  # delivered already (a flywheel slot, an earlier search)
            if self._ghost_quiet(channel_index, frame):
                continue
            found.append((slot, frame))
        found.reverse()
        result, before = [], None
        for slot, frame in found:
            missed = 0 if before is None else int(round((slot - before) / self.packet_len)) - 1
            result.append((slot, frame, missed))
            before = slot
        if before is not None:
            # The detected frame follows the last one read back.
            self.frame_missed[channel_index] = int(round((start - before) / self.packet_len)) - 1
        return result

    @timed("rf.backfill")
    def _send_backfill(self, channel_index, start):
        frames = self._backfill_frames(channel_index, start)
        if not frames:
            return
        now = self.clock.monotonic_ns()
        flags = (FRAME_FLAG_SYNC_DETECTED | FRAME_FLAG_SOFT_SYMBOLS | FRAME_FLAG_BACKFILL
                 | (FRAME_FLAG_INVERTED if self.packet_inverted[channel_index] else 0))
        for slot, frame, missed in frames:
            packet = FramePacket(
                sequence=self.sequence,
                monotonic_ns=self._frame_ns(channel_index, now - int((start - slot) / BAUD_RATE * 1e9)),
                channel_id=channel_index + 1,
                flags=flags,
                symbols=encode_soft_symbols(frame),
                missed=missed,
            )
            self.sequence += 1
            if self._send(channel_index, packet, slot):
                self.backfill_sent[channel_index] += 1

    @timed("rf.refine")
    def _with_refined(self, channel_index, start, frame, inverted):
        """(encoded symbols, FRAME_FLAG_DUAL or 0): the frame, followed by its re-extraction
        from the matched-filter ring when that decides any symbol differently."""
        symbols = encode_soft_symbols(frame)
        if self.refine_source is None or not self.frame_refine or start is None:
            return symbols, 0
        # Symbols from the frame's first one back to the last symbol of this batch.
        back = self.symbols_seen[channel_index] - 1 - start
        if back < self.packet_len - 1:
            return symbols, 0
        try:
            refined = self.refine_source(channel_index, back, inverted)
        except Exception as exc:  # never lose the frame itself over the re-extraction
            print(f"frame re-extraction failed on ch{channel_index + 1}: {exc}", flush=True)
            return symbols, 0
        if refined is None:
            return symbols, 0
        refined_symbols = encode_soft_symbols(refined)
        if np.array_equal(quantize_float_symbols(refined), quantize_float_symbols(frame)):
            return symbols, 0   # the same decisions: nothing for the protocol service to choose
        self.refine_sent[channel_index] += 1
        return np.concatenate((symbols, refined_symbols)), FRAME_FLAG_DUAL

    @timed("rf.powers")
    def _update_powers(self):
        self._power_db = None
        self._strong_peaks = None
        if self.power_source is None:
            return
        try:
            power = np.asarray(self.power_source(), dtype=np.float64)
        except Exception:
            return
        now = self.clock.monotonic()
        self._recent_frames = [entry for entry in self._recent_frames if now - entry[0] <= GHOST_RECENT_SEC]
        if len(power) != self.channel_count:
            return
        self._power_history = [entry for entry in self._power_history if now - entry[0] <= GHOST_POWER_HOLD_SEC]
        self._power_history.append((now, 10.0 * np.log10(power + 1e-20)))
        self._power_db = np.max([entry[1] for entry in self._power_history], axis=0)
        self._update_thresholds()

    def _update_thresholds(self):
        self._thresholds = None
        if self.detection_mode != "sse" or self._power_db is None:
            return
        relaxed = self.sync_word_energy * STRONG_SYNC_RATIO
        if relaxed <= self.match_threshold:
            return
        num_channels = min(int((self.ghost_plan or {}).get("num_channels", self.channel_count)), self.channel_count)
        floor = float(np.median(self._power_db[:num_channels]))
        strong = self._power_db >= floor + STRONG_CHANNEL_DB
        strong[num_channels:] = False
        if np.any(strong):
            self._thresholds = np.where(strong, relaxed, self.match_threshold).astype(np.float32)

    def _threshold(self, channel_index):
        return self.match_threshold if self._thresholds is None else float(self._thresholds[channel_index])

    def _transmitters(self):
        """Channels holding a transmitter, strongest first: local power maxima that are
        not themselves a spur of a stronger one (a strong signal also raises its
        neighbours, and its spurs are maxima too)."""
        if self._strong_peaks is not None:
            return self._strong_peaks
        power = self._power_db
        num_channels = min(int((self.ghost_plan or {}).get("num_channels", self.channel_count)), len(power))
        p = power[:num_channels]
        left = np.r_[-np.inf, p[:-1]]
        right = np.r_[p[1:], -np.inf]
        maxima = np.flatnonzero((p >= left) & (p >= right))
        peaks = []
        spur = self._spur_table()
        levels = p.tolist()
        for index in maxima[np.argsort(-p[maxima])].tolist():
            floor = levels[index] + GHOST_MARGIN_DB
            if not any(levels[kept] >= floor and spur[kept][index] for kept in peaks):
                peaks.append(index)
        self._strong_peaks = peaks
        return peaks

    def _spur_table(self):
        """_spur_related for every (strong, weak) channel pair as nested lists, made once per ghost
        plan with the same float operations as _spur_related_reference."""
        plan = self.ghost_plan or {}
        key = (plan.get("spur_step_hz"), plan.get("spacing_hz"), plan.get("center_index", self.channel_count // 2),
               plan.get("lo_channels", 0.0), self.channel_count)
        cached = getattr(self, "_spur_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        count = self.channel_count
        step_hz, spacing = key[0], key[1]
        if not step_hz or not spacing:
            table = [[False] * count for _ in range(count)]
        else:
            step = float(step_hz) / float(spacing)
            centre = float(key[2])
            a = (np.arange(count) - centre)[:, None]          # strong
            b = (np.arange(count) - centre)[None, :]          # weak
            orders = np.arange(-GHOST_SPUR_ORDERS, GHOST_SPUR_ORDERS + 1) * step
            lo = float(key[3])
            related = np.any(np.abs((b - a)[..., None] - orders[orders != 0]) <= GHOST_SPUR_SLACK, axis=-1)
            related |= np.any(np.abs((b + a - 2 * lo)[..., None] - orders) <= GHOST_SPUR_SLACK, axis=-1)
            related |= np.any(np.abs((b + 3 * a - 4 * lo)[..., None] - orders) <= GHOST_SPUR_SLACK, axis=-1)
            table = related.tolist()
        self._spur_cache = (key, table)
        return table

    def _spur_related(self, strong, weak):
        """True when channel ``weak`` sits where channel ``strong``'s spurs land."""
        if 0 <= strong < self.channel_count and 0 <= weak < self.channel_count:
            return self._spur_table()[strong][weak]
        return self._spur_related_reference(strong, weak)

    def _spur_related_reference(self, strong, weak):
        """_spur_related computed for one pair (the table's reference)."""
        plan = self.ghost_plan or {}
        step_hz, spacing = plan.get("spur_step_hz"), plan.get("spacing_hz")
        if not step_hz or not spacing:
            return False
        step = float(step_hz) / float(spacing)
        centre = float(plan.get("center_index", self.channel_count // 2))
        a, b = strong - centre, weak - centre
        orders = np.arange(-GHOST_SPUR_ORDERS, GHOST_SPUR_ORDERS + 1) * step
        if np.any(np.abs(b - a - orders[orders != 0]) <= GHOST_SPUR_SLACK):
            return True
        # mirror images about the LO at ``lo`` channels from the centre (IQ imbalance
        # 2 lo - a, third order 4 lo - 3a), with their own spurs
        lo = float(plan.get("lo_channels", 0.0))
        return bool(np.any(np.abs(b + a - 2 * lo - orders) <= GHOST_SPUR_SLACK) or
                    np.any(np.abs(b + 3 * a - 4 * lo - orders) <= GHOST_SPUR_SLACK))

    @timed("rf.ghost")
    def _ghost(self, channel_index, frame):
        """True when ``frame`` on this channel is a copy of a much stronger channel's signal.

        Frames that are not copies are remembered for GHOST_RECENT_SEC to compare against.
        """
        power = self._power_db
        if power is None:
            return False
        hard = quantize_float_symbols(frame)
        strong = [index for index in self._transmitters()
                  if index != channel_index and power[index] >= power[channel_index] + GHOST_MARGIN_DB]
        if strong:
            for _, other, other_hard in self._recent_frames:
                if other in strong and np.mean(other_hard == hard) >= GHOST_MATCH:
                    self._note_ghost_sync(channel_index, hard, power, other, "same frame")
                    return True
            spur = next((index for index in strong if self._spur_related(index, channel_index)), None)
            if spur is not None:
                self._note_ghost_sync(channel_index, hard, power, spur, "spur offset")
                return True
        self._recent_frames.append((self.clock.monotonic(), channel_index, hard))
        return False

    def _note_ghost_sync(self, channel_index, hard, power, source, why):
        """頭探しの診断: a dropped copy that is a sync burst (F=0) goes to lookback.log, so a
        call losing its CSM to the ghost check shows up there."""
        if self.lookback_dump_dir is None:
            return
        try:
            if decode_rich(parse_frame_symbols(dewhiten(hard))["RICH"]).get("F") != 0:
                return
            os.makedirs(self.lookback_dump_dir, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
            with open(os.path.join(self.lookback_dump_dir, "lookback.log"), "a", encoding="utf-8") as log:
                log.write(f"{stamp} ch{channel_index + 1} 混入除去で同期バーストを捨てた ({why}: ch{source + 1} "
                          f"{power[source] - power[channel_index]:+.1f}dB)\n")
        except Exception:
            pass

    def _ghost_quiet(self, channel_index, frame):
        """_ghost without remembering the frame (a failed burst is no reference for others)."""
        recent = list(self._recent_frames)
        ghost = self._ghost(channel_index, frame)
        self._recent_frames = recent
        return ghost

    def _call_start(self, channel_index, start):
        """True unless the frame at ``start`` directly follows the channel's previous frame.

        A gap of missed slots counts too: a quick re-key (same frame timing, new
        sync burst) or a burst the timing loop lost.
        """
        previous = self.prev_frame_start[channel_index]
        if previous is None:
            return True
        return abs(start - previous - self.packet_len) > SAME_CALL_SLACK_SYMBOLS

    def _new_transmission(self, channel_index, start):
        """True unless the frame at ``start`` keeps the previous frame's slot timing within
        MAX_TRACKED_MISSED_FRAMES slots: a reply from another radio (or a noise sync)
        is off the slot grid, so it starts a new search for its own CSM."""
        previous = self.prev_frame_start[channel_index]
        if previous is None:
            return True
        gap = start - previous
        if not 0 < gap <= (MAX_TRACKED_MISSED_FRAMES + 1) * self.packet_len:
            return True
        return abs(gap - round(gap / self.packet_len) * self.packet_len) > SAME_CALL_SLACK_SYMBOLS

    def _search_allowed(self):
        now = self.clock.monotonic()
        self._search_times = [t for t in self._search_times if now - t < 1.0]
        if len(self._search_times) >= LOOKBACK_MAX_PER_SECOND:
            return False
        self._search_times.append(now)
        return True

    @timed("rf.lb_detected")
    def _detected_sync_burst(self, channel_index, frame):
        """A sync burst the scan itself detected: note its CSM, or combine it when it fails."""
        decoded = decode_sync_burst(frame)
        now = self.clock.monotonic()
        if decoded is not None:
            self.combiner.learn(channel_index, decoded[1].get("CSM"), now)
            self.lookback_done[channel_index] = True
            self._note_detected_sync(channel_index, decoded[1])
            return
        fields = parse_frame_symbols(dewhiten(quantize_float_symbols(frame)))
        if decode_rich(fields["RICH"]).get("M") != 4:
            return
        soft = split_soft_bits(soft_bit_values(dewhiten_soft(np.asarray(frame, dtype=np.float32))))["TCH1"]
        combined = self.combiner.combine(channel_index, soft, 0.0, now)
        if combined is None:
            return
        self.lookback_done[channel_index] = True
        packet = FramePacket(
            sequence=self.sequence,
            monotonic_ns=self.clock.monotonic_ns() - 1_000_000,   # just before the frame itself
            channel_id=channel_index + 1,
            flags=(FRAME_FLAG_SYNC_DETECTED | FRAME_FLAG_SOFT_SYMBOLS | FRAME_FLAG_LOOKBACK | FRAME_FLAG_COMBINED
                   | (FRAME_FLAG_INVERTED if self.packet_inverted[channel_index] else 0)),
            symbols=encode_soft_symbols(synth_sync_burst(frame, combined)
                                        * (-1 if self.packet_inverted[channel_index] else 1)),
            missed=0,
        )
        self.sequence += 1
        if self.transport.send(packet.encode()):
            self.lookback_combined[channel_index] += 1

    def _skip_note(self, channel_index, why):
        """頭探しの診断: why a transmission start got no search."""
        if self.lookback_dump_dir is None:
            return
        try:
            os.makedirs(self.lookback_dump_dir, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
            with open(os.path.join(self.lookback_dump_dir, "lookback.log"), "a", encoding="utf-8") as log:
                log.write(f"{stamp} ch{channel_index + 1} 探索なし: {why}\n")
        except OSError:
            pass

    def _note_detected_sync(self, channel_index, pich):
        """頭探しの診断: a sync burst the scan detected and decoded (its reserve bits too)."""
        if self.lookback_dump_dir is None:
            return
        try:
            os.makedirs(self.lookback_dump_dir, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
            with open(os.path.join(self.lookback_dump_dir, "lookback.log"), "a", encoding="utf-8") as log:
                log.write(f"{stamp} ch{channel_index + 1} 検出 CSM {pich.get('CSM')} reserve={pich.get('Reserve')}\n")
        except OSError:
            pass

    @timed("rf.lookback")
    def _maybe_lookback(self, channel_index, start):
        """Send the call's sync burst first when this frame starts a call and is not one itself."""
        new = self._new_transmission(channel_index, start)
        if new:
            self.lookback_done[channel_index] = False
            self.lookback_pending[channel_index] = None
        if self.lookback_done[channel_index]:
            return
        pending = self.lookback_pending[channel_index]
        if pending is not None and start - pending > LOOKBACK_PENDING_SYMBOLS:
            self._skip_note(channel_index, "保留したまま通話の頭が範囲外に出た")
            pending = self.lookback_pending[channel_index] = None
        if pending is None and not self._call_start(channel_index, start):
            return
        polarity = -1 if self.packet_inverted[channel_index] else 1
        frame = self.packet_bufs[channel_index] * polarity
        try:
            rich = decode_rich(parse_frame_symbols(dewhiten(quantize_float_symbols(frame)))["RICH"])
        except Exception:
            rich = {}
        if rich.get("F") == 0 and rich.get("Parity_OK"):
            if self._ghost_quiet(channel_index, frame * polarity):
                self.lookback_pending[channel_index] = None
                return
            self._detected_sync_burst(channel_index, frame)
            if self.lookback_done[channel_index]:
                self.lookback_pending[channel_index] = None
                return          # the sync burst itself was detected and read
            # Detected but unreadable (67 times in 22 min on 2026-10-24): the ring is
            # searched as for any call start -- 32 timing phases, the reserve-bit and
            # list decodes, the slot before the voice -- which the scan's one sampling
            # of the burst does not try.
        if rich.get("F") == 1 and rich.get("M") == 0 and rich.get("Parity_OK"):
            return              # a data frame (RTK base etc.): its bursts carry no sync burst
        next_at = self.lookback_next_at[channel_index]
        if pending is None and next_at is not None and start < next_at:
            if new:
                self._skip_note(channel_index, "探索の間隔内")
            return
        if not self._search_allowed():
            if self.lookback_pending[channel_index] is None:
                self.lookback_pending[channel_index] = start
                self._skip_note(channel_index, "回数制限で保留")
            return
        self.lookback_pending[channel_index] = None
        self.lookback_next_at[channel_index] = start + LOOKBACK_MIN_INTERVAL_SYMBOLS
        self.lookback_tried[channel_index] += 1
        try:
            samples, sps = self.lookback_source(channel_index)
            # The combiner needs the best failed burst; the descriptive fields (plain
            # CSM, reserve bits, odd bursts) are computed only for the diagnostics log.
            diagnostics = {"verbose": self.lookback_dump_dir is not None}
            found = find_sync_burst(np.asarray(samples) * polarity, sps, self.input_gain, diagnostics)
        except Exception as exc:  # never lose the frame itself over the search
            print(f"sync lookback failed on ch{channel_index + 1}: {exc}", flush=True)
            return
        flags = FRAME_FLAG_SYNC_DETECTED | FRAME_FLAG_SOFT_SYMBOLS | FRAME_FLAG_LOOKBACK
        if self.packet_inverted[channel_index]:
            flags |= FRAME_FLAG_INVERTED
        if found is None:
            combined = None
            if "tch1_soft" in diagnostics and not self._ghost_quiet(channel_index, diagnostics["frame"] * polarity):
                combined = self.combiner.combine(channel_index, diagnostics["tch1_soft"], diagnostics["fit"],
                                                 self.clock.monotonic())
            if combined is None:
                self._lookback_note(channel_index, samples, sps, None, diagnostics, call_start=new)
                return
            burst = synth_sync_burst(diagnostics["frame"], combined)
            pich = {"CSM": combined, "Combined": True}
            age_ns = int(diagnostics["before_end_s"] * 1e9)
            flags |= FRAME_FLAG_COMBINED
        else:
            burst, burst_start, _rich, pich = found
            if self._ghost(channel_index, burst * polarity):
                self.ghost_dropped[channel_index] += 1
                return
            self.combiner.learn(channel_index, pich.get("CSM"), self.clock.monotonic())
            age_ns = int((len(samples) - burst_start) / (sps * BAUD_RATE) * 1e9)
        self._lookback_note(channel_index, samples, sps, pich)
        self.lookback_done[channel_index] = True
        received_ns = self.clock.monotonic_ns() - age_ns
        last = self.lookback_last_ns[channel_index]
        csm = str(pich.get("CSM"))
        if last is not None and last[1] == csm and abs(received_ns - last[0]) < 1_500_000_000:
            return          # the burst an overlapping earlier search already sent (its age
                            # estimate moves with the batch timing, so compare the CSM too)
        self.lookback_last_ns[channel_index] = (received_ns, csm)
        packet = FramePacket(
            sequence=self.sequence,
            monotonic_ns=received_ns,
            channel_id=channel_index + 1,
            flags=flags,
            symbols=encode_soft_symbols(burst * polarity),
            missed=0,
        )
        self.sequence += 1
        if self.transport.send(packet.encode()):
            self.lookback_found[channel_index] += 1
            if flags & FRAME_FLAG_COMBINED:
                self.lookback_combined[channel_index] += 1

    @timed("rf.lb_note")
    def _lookback_note(self, channel_index, samples, sps, pich, diagnostics=None, call_start=False):
        """頭探しの診断: log the attempt; keep the samples of a failed one on a live channel."""
        folder = self.lookback_dump_dir
        if folder is None:
            return
        above = None
        if self._power_db is not None:
            num_channels = min(int((self.ghost_plan or {}).get("num_channels", self.channel_count)),
                               self.channel_count)
            above = float(self._power_db[channel_index] - np.median(self._power_db[:num_channels]))
        stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
        saved = ""
        now = self.clock.monotonic()
        try:
            os.makedirs(folder, exist_ok=True)
            # A transmission's start is always kept (replies seconds apart are where the
            # interval used to skip the head that mattered); repeated mid-call searches are
            # kept at most every LOOKBACK_DUMP_INTERVAL_SEC.
            if (pich is None and above is not None and above >= LOOKBACK_DUMP_MIN_DB
                    and (call_start or now - self._lookback_dumped_at[channel_index] >= LOOKBACK_DUMP_INTERVAL_SEC)):
                self._lookback_dumped_at[channel_index] = now
                saved = f"ch{channel_index + 1}_{stamp}.npy"
                np.save(os.path.join(folder, saved), np.asarray(samples, dtype=np.float32))
                if self.iq_source is not None:
                    # The channel's input IQ (6.25 kHz) too: level and frequency at the call head.
                    iq, rate = self.iq_source(channel_index)
                    np.save(os.path.join(folder, saved[:-4] + f"_iq{int(round(rate))}.npy"),
                            np.asarray(iq, dtype=np.complex64))
                # Oldest first by the time in the name (chN_<time>.npy; sorting by
                # name alone deleted the low channel numbers first).
                dumps = sorted((name for name in os.listdir(folder) if name.endswith(".npy") and "_iq" not in name),
                               key=lambda name: name.split("_", 1)[-1])
                for name in dumps[:-LOOKBACK_DUMP_KEEP]:
                    os.remove(os.path.join(folder, name))
                    for iq_name in os.listdir(folder):
                        if iq_name.startswith(name[:-4] + "_iq"):
                            os.remove(os.path.join(folder, iq_name))
            with open(os.path.join(folder, "lookback.log"), "a", encoding="utf-8") as log:
                log.write(f"{stamp} ch{channel_index + 1} "
                          f"{'+%.1fdB' % above if above is not None else '?'} sps={sps:.4f} "
                          f"{'CSM ' + str(pich.get('CSM')) if pich else 'none'}"
                          f"{' combined' if pich and pich.get('Combined') else ''}"
                          f"{' 音声から逆算(' + str(pich.get('Extrapolated')) + '枠前)' if pich and pich.get('Extrapolated') else ''}"
                          f"{' reserve=' + str(pich.get('Reserve')) if pich and pich.get('Reserve') else ''}"
                          f"{_diagnostics_text(diagnostics) if not pich else ''}"
                          f"{' reserve0' if pich and pich.get('ReserveAssumed') else ''}"
                          f"{' saved ' + saved if saved else ''}\n")
        except OSError:
            pass

    def forecast(self, noutput_items, ninputs):
        # Wait only on input 0; every other input is taken as it is.
        required = [0] * ninputs
        required[0] = self.batch_symbols
        return required

    @timed("sync_correlator")
    def general_work(self, input_items, output_items):
        self.process_symbols(input_items)
        for channel_index in range(self.channel_count):
            self.consume(channel_index, len(input_items[channel_index]))
        return 0

    @timed("rf.sync")
    def process_symbols(self, symbols):
        """Scan one batch of symbols per channel (the flowgraph input, or the C channel bank)."""
        if self._reset_requested:
            self._reset_requested = False
            self._reset_channels()
            self._discard_until = self.clock.monotonic() + BAND_SWITCH_SETTLE_SECONDS
        if self._discard_until and self.clock.monotonic() >= self._discard_until:
            self._discard_until = 0.0
        if not self._discard_until:
            self.work(symbols, None)

    def work(self, input_items, output_items):
        """Scan every channel's available symbols (lengths may differ per channel)."""
        counts = [len(input_items[channel_index]) for channel_index in range(self.channel_count)]
        self._update_powers()
        bases = list(self.symbols_seen) if self.flywheel_probe else None
        if self.flywheel_probe:
            self.fly_chunk = [(input_items[index][:counts[index]], bases[index]) for index in range(self.channel_count)]
            for channel_index in range(self.channel_count):
                if self.fly_next[channel_index] is not None and counts[channel_index]:
                    self._flywheel_extend(channel_index, input_items[channel_index][:counts[channel_index]], bases[channel_index])
        scan_individually = range(self.channel_count)
        if self.vectorized:
            scan_individually = self._scan_all_channels(input_items, counts)

        for channel_index in scan_individually:
            if counts[channel_index]:
                self._scan_channel(channel_index, input_items, counts[channel_index])

        if self.flywheel_probe:
            for channel_index in range(self.channel_count):
                if self.fly_next[channel_index] is not None and counts[channel_index]:
                    # A frame finished in this chunk re-armed with a short history.
                    self._flywheel_extend(channel_index, input_items[channel_index][:counts[channel_index]], bases[channel_index])
                    self._flywheel_slots(channel_index)

        self._maybe_publish_debug_metrics()

        return counts[0]

    def _flywheel_extend(self, channel_index, chunk, base):
        """Append the part of this chunk (starting at absolute ``base``) that
        the channel's flywheel history does not hold yet."""
        history_end = self.fly_hist_start[channel_index] + len(self.fly_hist[channel_index])
        new = np.asarray(chunk[max(0, history_end - base):], dtype=np.float32)
        if not len(new):
            return
        if self.input_gain != 1.0:
            new = new * self.input_gain
        if self.abs_limit is not None:
            new = np.clip(new, -self.abs_limit, self.abs_limit)
        self.fly_hist[channel_index] = np.concatenate((self.fly_hist[channel_index], new))

    @timed("rf.flywheel")
    def _flywheel_slots(self, channel_index, before=None):
        """Send each due slot the history covers. A slot belongs to a frame
        being collected (or, with ``before``, the frame just finished) when
        its window reaches that frame's start; it is left to that frame."""
        limit = before
        if limit is None and self.collecting[channel_index]:
            limit = self.last_frame_start[channel_index]
        history = self.fly_hist[channel_index]
        start = self.fly_hist_start[channel_index]
        while self.fly_next[channel_index] is not None:
            expected = self.fly_next[channel_index]
            if limit is not None and expected + FLYWHEEL_SLACK >= limit:
                return
            if start + len(history) < expected + FLYWHEEL_SLACK + self.packet_len:
                return
            offsets = range(-FLYWHEEL_SLACK, FLYWHEEL_SLACK + 1)
            expected_sync = self.sync_word * (-1 if self.fly_inverted[channel_index] else 1)
            errors = [float(np.sum((history[expected + o - start:expected + o - start + self.sync_word_length]
                                    - expected_sync) ** 2)) for o in offsets]
            offset = offsets[int(np.argmin(errors))]
            frame = history[expected + offset - start:expected + offset - start + self.packet_len]
            slot = MAX_TRACKED_MISSED_FRAMES - self.fly_left[channel_index] + 1
            if np.any(frame) and self._ghost(channel_index, frame):
                self.ghost_dropped[channel_index] += 1
            elif np.any(frame):  # a closed squelch outputs exact zeros: nothing to count
                symbols, dual = self._with_refined(channel_index, expected + offset, frame,
                                                   self.fly_inverted[channel_index])
                packet = FramePacket(
                    sequence=self.sequence,
                    monotonic_ns=self._frame_ns(channel_index, self.clock.monotonic_ns()),
                    channel_id=channel_index + 1,
                    flags=(FRAME_FLAG_FLYWHEEL | FRAME_FLAG_SOFT_SYMBOLS | dual
                           | (FRAME_FLAG_INVERTED if self.fly_inverted[channel_index] else 0)),
                    symbols=symbols,
                    missed=slot,  # probe frames: slots after the last detected frame (1..12)
                )
                self.sequence += 1
                self._send(channel_index, packet, expected)
                self.fly_sent[channel_index] += 1
            self.fly_next[channel_index] = expected = expected + offset + self.packet_len
            self.fly_left[channel_index] -= 1
            history = self.fly_hist[channel_index] = history[expected - FLYWHEEL_SLACK - start:]
            start = self.fly_hist_start[channel_index] = expected - FLYWHEEL_SLACK
            if self.fly_left[channel_index] <= 0:
                self.fly_next[channel_index] = None
                self.fly_hist[channel_index] = None
                return

    @timed("rf.scan_all")
    def _scan_all_channels(self, input_items, counts):
        """One NumPy pass over every channel that is scanning (not collecting).

        Channels whose whole chunk has no sync match are fully updated here,
        exactly as the per-channel scan would (last/best metric, shift
        register). Returns the channels that still need the per-channel scan:
        those collecting a frame and those with a match in this chunk.
        Calling NumPy per channel on ~20-symbol chunks cost ~0.85 core at 97ch.
        Shorter inputs are padded with NaN, which never matches and is ignored
        by the minimum/maximum.
        """
        scanning = [index for index in range(self.channel_count) if not self.collecting[index] and counts[index]]
        individual = [index for index in range(self.channel_count) if self.collecting[index]]
        if not scanning:
            return individual
        if self.native_scan and self.detection_mode == "sse":
            return self._scan_all_native(input_items, counts, scanning, individual)
        rows = np.asarray(scanning)
        lengths = np.asarray([counts[index] for index in scanning])
        data = np.full((len(scanning), int(lengths.max())), np.nan, dtype=np.float32)
        for row, channel_index in enumerate(scanning):
            data[row, :lengths[row]] = input_items[channel_index][:lengths[row]]
        if self.input_gain != 1.0:
            data = data * self.input_gain
        if self.abs_limit is not None:
            data = np.clip(data, -self.abs_limit, self.abs_limit)
        joined = np.concatenate((self.shift_matrix[rows, 1:], data), axis=1)
        windows = np.lib.stride_tricks.sliding_window_view(joined, self.sync_word_length, axis=1)
        if self.detection_mode == "correlation":
            metrics = np.abs(np.einsum("cij,j->ci", windows, self.sync_word))
            matched = np.any(metrics >= self.match_threshold, axis=1)
            best = np.nanmax(metrics, axis=1)
        else:
            errors = windows - self.sync_word
            metrics = np.sum(errors * errors, axis=2)
            inverted_errors = windows + self.sync_word
            metrics = np.minimum(metrics, np.sum(inverted_errors * inverted_errors, axis=2))
            threshold = (self.match_threshold if self._thresholds is None
                         else self._thresholds[rows][:, None])
            matched = np.any(metrics <= threshold, axis=1)
            best = np.nanmin(metrics, axis=1)
        quiet = np.flatnonzero(~matched)
        ends = lengths - 1                       # each channel's last complete window
        self.shift_matrix[rows[quiet]] = windows[quiet, ends[quiet]]
        last = metrics[np.arange(len(scanning)), ends]
        for row in quiet:
            channel_index = scanning[row]
            self._update_metric_stats(channel_index, float(best[row]))
            self.last_metric[channel_index] = float(last[row])
            self.symbols_seen[channel_index] += int(lengths[row])
        individual += [scanning[row] for row in np.flatnonzero(matched)]
        return sorted(individual)

    def _scan_all_native(self, input_items, counts, scanning, individual):
        """_scan_all_channels' SSE pass in C (sync_scan.c ss_scan_rows): same metrics, matches,
        shift registers and statistics; matched channels go on to the per-channel scan."""
        rows = len(scanning)
        scratch = self._scan_scratch()
        channels, lengths, pointers, thresholds, matched, best, last = (part[:rows] for part in scratch[0])
        channels[:] = scanning
        for row, index in enumerate(scanning):
            lengths[row] = counts[index]
        matrix = self.symbol_matrix
        if (matrix is not None and matrix.dtype == np.float32 and matrix.flags.c_contiguous
                and matrix.shape[0] >= self.channel_count):
            # The C channel bank's output rows (the inputs are copies of them): no per-channel address.
            pointers[:] = matrix.ctypes.data + channels.astype(np.uintp) * np.uintp(matrix.strides[0])
            keep = None
        else:
            keep = [np.ascontiguousarray(input_items[index][:counts[index]], dtype=np.float32) for index in scanning]
            pointers[:] = [data.ctypes.data for data in keep]
        if self._thresholds is None:
            thresholds[:] = np.float32(self.match_threshold)
        else:
            thresholds[:] = self._thresholds[channels]
        addresses = scratch[1]
        if self._scan_lib.ss_scan_rows(
                rows, self.sync_word_length, self._address(self.sync_word), self.input_gain,
                int(self.input_gain != 1.0), self._address(self.shift_matrix), addresses[0], addresses[2],
                addresses[1], addresses[3], addresses[4], addresses[5], addresses[6]) != 0:
            raise ValueError("sync word too long for the C scan")
        del keep
        # _update_metric_stats (sse) and the shift/count updates for every channel without a match
        best_metric, last_metric, seen = self.best_metric, self.last_metric, self.symbols_seen
        hits = matched.tolist()
        for channel_index, hit, metric, final, length in zip(scanning, hits, best.tolist(), last.tolist(),
                                                             lengths.tolist()):
            if hit:
                individual.append(channel_index)
                continue
            previous = best_metric[channel_index]
            if previous is None or metric < previous:
                best_metric[channel_index] = metric
            last_metric[channel_index] = final
            seen[channel_index] += length
        return sorted(individual)

    def _scan_scratch(self):
        """Per-call arrays of the C all-channel scan (one row per channel) and their addresses."""
        scratch = getattr(self, "_scratch", None)
        if scratch is None or len(scratch[0][0]) < self.channel_count:
            size = self.channel_count
            parts = (np.zeros(size, np.int32), np.zeros(size, np.int32), np.zeros(size, np.uintp),
                     np.zeros(size, np.float32), np.zeros(size, np.uint8), np.zeros(size, np.float32),
                     np.zeros(size, np.float32))
            scratch = self._scratch = (parts, [part.ctypes.data for part in parts])
        return scratch

    def _address(self, array):
        """array.ctypes.data, remembered per array object (the sync word and the shift matrix persist)."""
        cache = getattr(self, "_addresses", None)
        if cache is None:
            cache = self._addresses = {}
        entry = cache.get(id(array))
        if entry is None or entry[0] is not array:
            entry = cache[id(array)] = (array, array.ctypes.data)
        return entry[1]

    @timed("rf.scan")
    def _scan_channel(self, channel_index, input_items, sample_count):
        """Per-channel scan and frame collection (the reference behaviour)."""
        base = self.symbols_seen[channel_index]
        self.symbols_seen[channel_index] += sample_count
        in_data = np.asarray(input_items[channel_index][:sample_count], dtype=np.float32)
        # Closed squelches settle to exact zero. Most of the 97 channels
        # are idle: their all-zero scan windows cannot match this sync word.
        if (sample_count and not self.collecting[channel_index]
                and not np.count_nonzero(in_data)
                and not np.count_nonzero(self.shift_registers[channel_index])):
            metric = 0.0 if self.detection_mode == "correlation" else self.sync_word_energy
            if not self._sync_detected(channel_index, metric):
                self._update_metric_stats(channel_index, metric)
                return
        if self.input_gain != 1.0:
            in_data = in_data * self.input_gain
        if self.abs_limit is not None:
            in_data = np.clip(in_data, -self.abs_limit, self.abs_limit)
        position = 0
        while position < sample_count:
            if self.collecting[channel_index]:
                collected = self.samples_collected[channel_index]
                count = min(self.packet_len - collected, sample_count - position)
                self.packet_bufs[channel_index][collected:collected + count] = in_data[position:position + count]
                self.samples_collected[channel_index] += count
                position += count
                if self.samples_collected[channel_index] == self.packet_len:
                    self._finish_collection(channel_index)
                continue

            if self.native_scan and self.detection_mode == "sse":
                # The window step below in C (sync_scan.c ss_scan_channel): same values.
                if not in_data.flags.c_contiguous or in_data.dtype != np.float32:
                    in_data = np.ascontiguousarray(in_data, dtype=np.float32)
                result, values = self._scan_result, self._scan_values
                self._scan_lib.ss_scan_channel(
                    self.shift_registers[channel_index].ctypes.data, self.sync_word_length,
                    self.sync_word.ctypes.data, in_data.ctypes.data + 4 * position, sample_count - position,
                    self._threshold(channel_index), result.ctypes.data, values.ctypes.data)
                last_index, found = int(result[0]), bool(result[1])
                self.last_metric[channel_index] = float(values[1])
                self._update_metric_stats(channel_index, float(values[0]))
                self.last_metric[channel_index] = float(values[1])
                sync_start = base + position + last_index - (self.sync_word_length - 1)
                position += last_index + 1
                if not found:
                    break
                self._count_missed(channel_index, sync_start)
                self.sync_detect_count[channel_index] += 1
                self.last_detect_metric[channel_index] = float(values[1])
                self.last_detect_at[channel_index] = self.clock.monotonic()
                self._start_collection(channel_index, self.shift_registers[channel_index].copy())
                continue

            # Batch the short sliding-window calculations. Calling NumPy
            # once per symbol per channel blocked 97ch IQ processing below
            # realtime. Keep precisely the same detection/collection rules,
            # including the scan history retained while collecting a frame.
            joined = np.concatenate((self.shift_registers[channel_index][1:], in_data[position:]))
            windows = np.lib.stride_tricks.sliding_window_view(joined, self.sync_word_length)
            if self.detection_mode == "correlation":
                metrics = np.abs(np.einsum("ij,j->i", windows, self.sync_word))
                matches = np.flatnonzero(metrics >= self.match_threshold)
            else:
                errors = windows - self.sync_word
                metrics = np.sum(errors * errors, axis=1)
                inverted_errors = windows + self.sync_word
                metrics = np.minimum(metrics, np.sum(inverted_errors * inverted_errors, axis=1))
                matches = np.flatnonzero(metrics <= self._threshold(channel_index))
            last_index = int(matches[0]) if len(matches) else len(metrics) - 1
            observed = metrics[:last_index + 1]
            self.last_metric[channel_index] = float(observed[-1])
            best = float(np.max(observed) if self.detection_mode == "correlation" else np.min(observed))
            self._update_metric_stats(channel_index, best)
            self.last_metric[channel_index] = float(observed[-1])
            self.shift_registers[channel_index][:] = windows[last_index]
            # Window i ends at in_data[position + i] (it starts with the
            # sync_word_length - 1 symbols of history).
            sync_start = base + position + last_index - (self.sync_word_length - 1)
            position += last_index + 1
            if not len(matches):
                break
            self._count_missed(channel_index, sync_start)
            self.sync_detect_count[channel_index] += 1
            self.last_detect_metric[channel_index] = float(observed[-1])
            self.last_detect_at[channel_index] = self.clock.monotonic()
            self._start_collection(channel_index, windows[last_index].copy())
