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
import functools
from collections import deque
from dataclasses import dataclass, field, replace
import importlib
import json
import math
import os
import select
import sys
import threading
import time

import numpy as np

from core.audio.ambe_adapter import fec_demod_with_errors
from core.audio.deepfilter import DeepFilter
from core.audio.health_log import AudioHealthLog
from core.audio.voice_playback import INITIAL_SPEECH_AGC_GAIN, VoicePlayback
from core.audio.native_playback import LivePlayback
from core.audio.pcm_queue import NativePcmBlock, NativePcmQueue, pcm_queue, queued_channels, queued_pcm_bytes
from core.audio.live_writer import NativeWriter, retry_control
from core.audio.listening_enhance import AGC_KEYS, CHAIN_KEYS, ListenEnhancer
from core.audio.secret_replay import SecretReplayCall
from core.audio.pcm_replay import PcmReplayCall
from core.audio.recordings import (AudioSettings, RecordingWorker, channel_frequencies, channel_ids_for,
                                   is_excluded_channel, DEFAULT_PLAYBACK_BUFFER_FRAMES)
from core.audio.recovery import gate_recovered
from core.protocol.voice_gaps import MAX_FILLED_FRAMES
from core.protocol.voice_codec import AMBE2, RALCWI, RALCWI_STATUS, voice_codec, trusted_voice_control
from core.audio.call_boundary import trusted_user_code
from core.audio.call_state import change_confirm, secret_state as make_secret_state
from core.audio.ralcwi_preview import LivePreview, prepare_backend
from core.audio.ralcwi_synth import LiveSynth
from core.audio.independent_ralcwi import enabled as ralcwi_decode_enabled
from core.audio.ralcwi_receiver import LiveRalcwi
from core.audio.tokuder_live import LiveTokuder
from core.protocol.voice_codec import TOKUDER
from core.rf.reception_plan import channel_codec
from core.audio.radio_reference import RadioInputSwitch, frequency_matches
from core.audio.radio_bench import resolve_output
from core.crypto.pn_sequence import generate_pn_sequence_196
from core.crypto.secret_voice import descramble_burst
from core.pipeline.runtime_status import StatusPublisher
from core.pipeline import profile_hook, stall_probe
from ipc.message_schema import (
    SECRET_RESULT_CURRENT_KEY,
    SECRET_RESULT_FULL_SEARCH,
    SECRET_RESULT_GLOBAL_CACHE,
    SECRET_RESULT_NONE,
    STATUS_SOURCE_AUDIO,
    VOICE_BURST_BLOCK_BYTES_AMBE_2450,
    VOICE_BURST_BLOCK_BYTES_RAW_3600,
    VOICE_FORMAT_RAW_3600,
    SecretCrackRequestPacket,
    SecretCrackResultPacket,
    VoiceBurstPacket,
)
from ipc.transport.compat_poll import POLLIN, Poller
from ipc.transport.uds_seqpacket import (
    UdsSeqpacketClient,
    resolve_secret_request_socket_path,
    resolve_secret_result_socket_path,
    resolve_voice_socket_path,
)


sd = importlib.import_module("sounddevice")


CHANNEL_COUNT = 30
DECRYPTION_KEY = 0
SAMPLE_RATE = 48000
AUDIO_CHANNELS = 1
AUDIO_DTYPE = "int16"
AUDIO_BYTES_PER_FRAME = 2
AUDIO_RECOVERY_DELAY_SEC = 0.5
# 無線機の受信音: channel status while the radio's audio is played, and how long after
# a RALCWI call's last frame its remaining audio is taken (the radio decodes later).
RADIO_INPUT_STATUS = "RALCWI（無線機の受信音）"
RADIO_INPUT_TAIL_SECONDS = 0.4
AUDIO_UNDERFLOW_RECOVERY_THRESHOLD = 8
# Live voice jitter buffer, per channel. One voice burst is 80 ms of PCM.
# A channel starts (and restarts after running dry) only with the configured
# number of bursts queued ("playback_buffer_frames", default 4), so uneven
# burst arrival does not cut the speech.
AUDIO_LIVE_PREFILL_FRAMES = DEFAULT_PLAYBACK_BUFFER_FRAMES
AUDIO_BURST_BYTES = int(SAMPLE_RATE * AUDIO_BYTES_PER_FRAME * 0.08)
# Ready-to-write PCM only. Backpressure preserves replay history and bounds
# preparation to at most 240 ms ahead of the device, plus the current render.
AUDIO_PREPARED_FRAMES = 3
# A transmission ending with fewer queued bursts plays after this silence.
AUDIO_LIVE_FLUSH_SECONDS = 0.25
# Queue limit: the prefill plus headroom for bursts arriving in clumps.
AUDIO_QUEUE_HEADROOM_FRAMES = 6
AUDIO_QUEUE_MAX_SECONDS = 0.8
AUDIO_QUEUE_MAX_BYTES = int(SAMPLE_RATE * AUDIO_BYTES_PER_FRAME * AUDIO_QUEUE_MAX_SECONDS)
UPSAMPLE_FACTOR = 6
DEFAULT_AUDIO_GAIN = 4.0
CALL_STAT_SECRET = 1
SECRET_MIN_WINDOW_BURSTS = 5
SECRET_MAX_WINDOW_BURSTS = 10
SECRET_RECHECK_INTERVAL_BURSTS = 10

SECRET_RESULT_LABELS = {
    SECRET_RESULT_NONE: "Search Miss",
    SECRET_RESULT_CURRENT_KEY: "Current Key Verified",
    SECRET_RESULT_GLOBAL_CACHE: "Global Cache Hit",
    SECRET_RESULT_FULL_SEARCH: "Full Search Hit",
}
DEBUG_REPORT_INTERVAL_SEC = 1.0
DEBUG_ACTIVE_WINDOW_SEC = 2.0


def _parse_audio_latency(value):
    if value is None:
        return None

    text = str(value).strip()
    if not text:
        return None

    lowered = text.lower()
    if lowered in ("low", "high"):
        return lowered

    try:
        return float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid audio latency value: {value}") from exc


def _parse_audio_gain(value):
    if value is None:
        return DEFAULT_AUDIO_GAIN

    text = str(value).strip()
    if not text:
        return DEFAULT_AUDIO_GAIN

    try:
        gain = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid audio gain value: {value}") from exc

    if gain <= 0.0:
        raise argparse.ArgumentTypeError(f"Audio gain must be greater than zero: {value}")

    return gain


@dataclass
class SecretChannelState:
    session_id: int = 0
    secret_active: bool = False
    active_key: int = 0
    pending_request: bool = False
    last_request_burst_index: int = -SECRET_RECHECK_INTERVAL_BURSTS
    burst_window: deque[bytes] = field(default_factory=lambda: deque(maxlen=SECRET_MAX_WINDOW_BURSTS))


@dataclass
class AudioChannelDebug:
    voice_packets: int = 0
    pcm_chunks: int = 0
    empty_decodes: int = 0
    filled_frames: int = 0
    pending_bytes: int = 0
    peak_pending_bytes: int = 0
    trim_events: int = 0
    trim_bytes: int = 0
    last_packet_at: float = 0.0


_TAP = None   # STD_T98_AUDIO_TAP=<file>: every voice packet and key result this service reads, with its arrival time (tools/replay_voice_tap.py plays it back)


def _tap(kind, payload):
    global _TAP
    path = os.environ.get("STD_T98_AUDIO_TAP")
    if not path:
        return
    if _TAP is None:
        _TAP = open(path, "ab")
    import struct
    _TAP.write(struct.pack("<cdI", kind, time.time(), len(payload)) + payload)
    _TAP.flush()


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run the split multi-channel audio service.")
    parser.add_argument("--headless", action="store_true", help="Suppress local startup logs.")
    parser.add_argument("--status-socket", help="Optional UDS socket path used to publish status events.")
    parser.add_argument("--audio-settings", help="Live audio settings JSON shared with the GUI.")
    parser.add_argument("--record-dir", help="SDR# compatible raw/rec/edu recording folder.")
    parser.add_argument("--stop-file", help="Supervisor-created graceful shutdown marker.")
    parser.add_argument("--rf-args-json", default="[]", help="RF configuration arguments for recording frequency labels.")
    parser.add_argument("--device", default=None if sys.platform == "win32" else "pipewire", help="Audio output device name passed to sounddevice.")
    parser.add_argument(
        "--latency",
        default=_parse_audio_latency(os.environ.get("STD_T98_AUDIO_LATENCY")),
        type=_parse_audio_latency,
        help="Optional sounddevice latency. Use 'high', 'low', or seconds. Default uses PortAudio's device default.",
    )
    parser.add_argument(
        "--gain",
        default=_parse_audio_gain(os.environ.get("STD_T98_AUDIO_GAIN")),
        type=_parse_audio_gain,
        help=f"Linear output gain applied after channel mixing. Default: {DEFAULT_AUDIO_GAIN}.",
    )
    return parser.parse_args(argv)


def _split_payload_blocks(payload: bytes, block_size: int):
    return [payload[index : index + block_size] for index in range(0, len(payload), block_size)]


def _ensure_key_sequence(key_sequences, key):
    if key not in key_sequences:
        key_sequences[key] = generate_pn_sequence_196(key)
    return key_sequences[key]


def _secret_burst_payload(payloads_2450):
    return b"".join(payloads_2450)


def _start_secret_session(secret_state):
    secret_state.session_id += 1
    secret_state.secret_active = True
    secret_state.pending_request = False
    secret_state.last_request_burst_index = -SECRET_RECHECK_INTERVAL_BURSTS
    secret_state.burst_window.clear()


def _stop_secret_session(secret_state):
    secret_state.secret_active = False
    secret_state.pending_request = False
    secret_state.last_request_burst_index = -SECRET_RECHECK_INTERVAL_BURSTS
    secret_state.burst_window.clear()


def _connect_secret(request_socket_path, result_socket_path, headless):
    """Connect to the secret service if it is up, else run without it.

    The secret key search needs onnxruntime; a machine that only wants clear
    traffic should not have to install it. When the service is absent the audio
    service still decodes everything unencrypted -- encrypted calls just stay
    scrambled -- instead of blocking forever on a socket that will never appear.
    """
    try:
        request_client = UdsSeqpacketClient(
            socket_path=request_socket_path, connect_timeout=5.0)
        result_client = UdsSeqpacketClient(
            socket_path=result_socket_path, connect_timeout=5.0)
        return request_client, result_client
    except TimeoutError:
        if not headless:
            print("Secret service not reachable; decoding clear traffic only "
                  "(encrypted calls will stay scrambled).")
        return None, None


def _maybe_send_secret_request(packet, secret_state, request_client, request_sequence):
    if hasattr(secret_state, "request_window"):       # the C window decides (core.audio.call_state)
        due = secret_state.request_window(packet.burst_index)
        if due is None:
            return request_sequence, False
        request_payload, request_count = due
    else:
        if secret_state.pending_request or len(secret_state.burst_window) < SECRET_MIN_WINDOW_BURSTS:
            return request_sequence, False

        if secret_state.last_request_burst_index < 0:
            window_bursts = list(secret_state.burst_window)[-SECRET_MIN_WINDOW_BURSTS:]
        else:
            burst_gap = packet.burst_index - secret_state.last_request_burst_index
            if burst_gap < SECRET_RECHECK_INTERVAL_BURSTS or len(secret_state.burst_window) < SECRET_MAX_WINDOW_BURSTS:
                return request_sequence, False
            window_bursts = list(secret_state.burst_window)[-SECRET_MAX_WINDOW_BURSTS:]
        request_payload, request_count = b"".join(window_bursts), len(window_bursts)

    if request_client is None:
        return request_sequence, False

    request_packet = SecretCrackRequestPacket(
        sequence=request_sequence,
        channel_id=packet.channel_id,
        session_id=secret_state.session_id,
        current_key=secret_state.active_key,
        burst_count=request_count,
        payload=request_payload,
    )
    if not request_client.try_send(request_packet.encode()):
        return request_sequence, False
    secret_state.pending_request = True
    secret_state.last_request_burst_index = packet.burst_index
    return request_sequence + 1, True


def _audio_stream_kwargs(device, latency):
    kwargs = {
        "samplerate": SAMPLE_RATE,
        "channels": AUDIO_CHANNELS,
        "dtype": AUDIO_DTYPE,
        "device": device,
    }
    if latency is not None:
        kwargs["latency"] = latency
    return kwargs


def _open_audio_stream(device, latency):
    from core.audio.live_writer import open_native
    native = open_native(sd, device, latency)
    if native is not None:
        return native
    audio_stream = sd.RawOutputStream(**_audio_stream_kwargs(device, latency))
    audio_stream.start()
    return audio_stream


_NATIVE_OPEN_ADAPTER = _open_audio_stream


def _close_audio_stream(audio_stream):
    if audio_stream is None:
        return

    try:
        audio_stream.close()
    except Exception:
        pass


def _open_audio_stream_with_retry(device, latency, headless, cancel=None):
    waiting_reported = False
    while True:
        if cancel is not None and cancel.is_set():
            return None
        try:
            return _open_audio_stream(device, latency)
        except sd.PortAudioError as exc:
            if not headless:
                if not waiting_reported:
                    print("Audio output unavailable; retrying until the device becomes ready...", file=sys.stderr)
                    waiting_reported = True
                print(f"Audio stream open failed: {exc}", file=sys.stderr)
            if cancel is None:
                time.sleep(AUDIO_RECOVERY_DELAY_SEC)
            elif cancel.wait(AUDIO_RECOVERY_DELAY_SEC):
                return None


def _trim_audio_backlog(audio_queue, queued_bytes, max_bytes):
    queued_bytes, _, _ = _trim_audio_backlog_with_stats(audio_queue, queued_bytes, max_bytes)
    return queued_bytes


def _trim_audio_backlog_with_stats(audio_queue, queued_bytes, max_bytes):
    if isinstance(audio_queue, NativePcmQueue):
        native = audio_queue.trim(queued_bytes, max_bytes)
        if native is not None:
            return native
    dropped_bytes = 0
    dropped_chunks = 0
    while audio_queue and queued_bytes > max_bytes:
        dropped = audio_queue.popleft()
        queued_bytes -= len(dropped)
        dropped_bytes += len(dropped)
        dropped_chunks += 1
    return queued_bytes, dropped_bytes, dropped_chunks


PRIORITY_HOLD_SEC = 1.5  # keep others ducked across short gaps between priority bursts
# A channel's call (for the simultaneous-playback limit) ends after this long
# without any of its audio reaching the mixer.
PLAYBACK_CALL_END_SEC = 1.5


def _mix_pcm_chunks(pcm_chunks, gain, weights=None):
    from core.audio.live_mixer import mix_chunks
    native = mix_chunks(pcm_chunks, gain, weights)
    if native is not None:
        return native
    weights = [1.0] * len(pcm_chunks) if weights is None else weights
    valid = [(chunk[: len(chunk) - (len(chunk) % AUDIO_BYTES_PER_FRAME)], weight)
             for chunk, weight in zip(pcm_chunks, weights) if chunk]
    valid_chunks = [chunk for chunk, _ in valid]
    if not valid_chunks:
        return b""

    mixed_length = max(len(chunk) for chunk in valid_chunks) // AUDIO_BYTES_PER_FRAME
    mixed = np.zeros(mixed_length, dtype=np.float32)

    for chunk, weight in valid:
        samples = np.frombuffer(chunk, dtype=np.int16).astype(np.float32)
        mixed[: samples.size] += samples * weight

    audible = sum(1 for _, weight in valid if weight > 0)
    if audible > 1:
        mixed /= math.sqrt(audible)

    mixed *= gain
    np.clip(mixed, np.iinfo(np.int16).min, np.iinfo(np.int16).max, out=mixed)
    return mixed.astype(np.int16).tobytes()


@dataclass
class ChannelAudioState:
    pending_pcm: deque[bytes] | NativePcmQueue = field(default_factory=pcm_queue)
    pending_bytes: int = 0
    primed: bool = False
    last_enqueue_at: float = 0.0
    first_enqueue_at: float = field(default_factory=time.monotonic)


class AudioOutputWorker:
    def __init__(self, device, latency, headless, gain):
        self.device = device
        self.default_device = device     # what --device chose; used when no speaker is selected
        self.speaker_key = None          # "name|api" of the 再生スピーカー setting (None = not applied yet)
        self.speaker_error = ""
        self._speaker_retry_at = 0.0
        self._reopen_stream = False
        self.latency = latency
        self.headless = headless
        self.gain = gain
        self.speaker_agc = None
        self.ambe_high_band_shelf = None
        self.playback_engine = None
        self.ralcwi_playback_engine = None
        self.ai_denoise = False          # AI noise suppression of the mixed speaker output
        self.enhancer = ListenEnhancer(SAMPLE_RATE, native=True)   # Same mix, C DSP on the render thread
        self.listen_values = {}          # its settings, written by the main loop
        self.agc_options = {}            # AGC target / boost / speed / floor for the secret replays
        self._denoiser = None            # DeepFilter, built in the background when switched on
        self._denoiser_loading = False
        self._denoiser_error = None
        self.audio_stream = None
        self.closed = False
        self.pending_channels = {}
        self.replay_calls = {}
        self._retired_calls = []
        self.queue_trim_events = 0
        self.queue_trim_bytes = 0
        self.max_total_pending_bytes = 0
        self.write_calls = 0
        self.write_bytes = 0
        self.underflow_count = 0
        self.write_failures = 0
        self.stream_open_count = 0
        self.stream_reopen_count = 0
        self.played_until = {}
        self.chunk_channels = set()
        self.preview_channels = frozenset()
        # Listening roles, refreshed from the audio settings by the main loop.
        self.solo_ids = frozenset()
        self.mute_ids = frozenset()
        self.priority_ids = frozenset()
        self.duck_gain = 0.25
        # Live jitter buffer depth in bursts, refreshed from the audio settings.
        self.prefill_frames = AUDIO_LIVE_PREFILL_FRAMES
        # Simultaneous playback limit (0 = no limit), refreshed from the settings.
        self.max_playback = 0
        self.playback_mode = "simultaneous"
        self._pcm_calls = {}
        self._sequential_active = None
        self._call_order = 0
        self.sequential_error = None
        # Bound disk-backed sequential PCM to ~93 minutes of 48 kHz mono.
        self.sequential_max_bytes = 512 * 1024 * 1024
        self.playback_admitted = {}   # channel -> last chunk time of its admitted call
        self.playback_refused = {}    # channel -> last chunk time of its refused call
        self.priority_active_until = 0.0
        self.health = AudioHealthLog()   # dropout + CPU log, see core/audio/health_log.py
        self.condition = threading.Condition()
        self._output_retry = retry_control()
        self.prepared = pcm_queue(records=True)
        self._writing_channels = set()
        self.render_finished = False
        self.render_error = None
        self.output_error = None
        self.render_calls = 0
        self.render_max_ms = 0.0
        self.max_prepared_frames = 0
        self.render_thread = threading.Thread(target=self._render, name="std-t98-audio-render", daemon=True)
        self.thread = threading.Thread(target=self._run, name="std-t98-audio-output", daemon=True)

    def start(self):
        self.render_thread.start()
        self.thread.start()

    @property
    def queue_max_bytes(self):
        """Per-channel limit: never below the prefill plus clump headroom."""
        return max(AUDIO_QUEUE_MAX_BYTES, (self.prefill_frames + AUDIO_QUEUE_HEADROOM_FRAMES) * AUDIO_BURST_BYTES)

    def fill_room(self, channel_id):
        """Bursts to insert so that, with the burst about to be queued, the
        channel is back at its jitter-buffer target (k after k lost bursts)."""
        with self.condition:
            state = self.pending_channels.get(channel_id)
            prepared = sum(channel_id in channels for channels in queued_channels(self.prepared))
            prepared += channel_id in self._writing_channels
            return max(0, self.prefill_frames - 1 - prepared - (len(state.pending_pcm) if state else 0))

    def note_arrival(self, channel_id, missed, rf_gap_ms=None):
        """A live voice burst arrived (before its lost-burst fill is queued)."""
        with self.condition:
            state = self.pending_channels.get(channel_id)
            in_buffer = (state is not None and state.pending_bytes > 0 or channel_id in self._writing_channels
                         or any(channel_id in channels for channels in queued_channels(self.prepared)))
            self.health.arrival(channel_id, missed, in_buffer, time.monotonic(),
                                None if rf_gap_ms is None else rf_gap_ms / 1000)

    def note_delivery(self, seconds):
        with self.condition:
            self.health.delivery(seconds)

    def note_secret_arrival(self, call, missed, rf_gap_ms=None):
        """A burst of a key-resolved encrypted call arrived (live buffer option only;
        without the buffer every burst empties the queue and would read as a dropout)."""
        with self.condition:
            in_buffer = (call.queued > 1 or call.has_output or call.channel_id in self._writing_channels
                         or any(call.channel_id in channels for channels in queued_channels(self.prepared)))
            self.health.arrival(call.channel_id, missed, in_buffer, time.monotonic(),
                                None if rf_gap_ms is None else rf_gap_ms / 1000)

    def write_health(self):
        with self.condition:
            line = self.health.collect(time.monotonic(), self.underflow_count, self.queue_trim_events)
        if line:
            from core.audio.worker_guard import system_memory
            memory = system_memory()
            line += f" | ready={len(self.prepared)} prep_max={self.render_max_ms:.0f}ms"
            if memory is not None:
                line += f" mem_free={memory[1] // (1024**2)}MB"
            if self.render_error or self.output_error or self.sequential_error:
                line += " error=" + (self.render_error or self.output_error or self.sequential_error)
            self.health.append(line)

    def enqueue(self, channel_id, pcm_out, *, preview=False):
        if not pcm_out:
            return None

        queue_max_bytes = self.queue_max_bytes
        with self.condition:
            if self.closed:
                return None
            channels = set(self.preview_channels)
            (channels.add if preview else channels.discard)(channel_id)
            self.preview_channels = frozenset(channels)

            pcm_history = any(isinstance(call, PcmReplayCall) and not call.closed
                              for call in self.replay_calls.get(channel_id, ()))
            if self.playback_mode == "sequential" or pcm_history:
                now = time.monotonic()
                pending = sum(item.pending_bytes for calls in self.replay_calls.values()
                              for item in calls if isinstance(item, PcmReplayCall))
                if pending + len(pcm_out) > self.sequential_max_bytes:
                    self.sequential_error = "順次再生の保存上限に達しました"
                    return None
                call = self._pcm_calls.get(channel_id)
                if call is None or call.closed or call.finished or now - call.last_append_at > PLAYBACK_CALL_END_SEC:
                    if call is not None:
                        call.finish()
                    call = self._pcm_calls[channel_id] = PcmReplayCall(channel_id)
                    self._add_replay_locked(call)
                call.append(pcm_out)
                self.condition.notify_all()
                return dict(pending_bytes=call.pending_bytes, total_pending_bytes=self._total_pending_bytes_locked(),
                            dropped_bytes=0, dropped_chunks=0)

            if len(pcm_out) > queue_max_bytes:
                pcm_out = pcm_out[-queue_max_bytes:]
            channel_state = self.pending_channels.setdefault(channel_id, ChannelAudioState())
            channel_state.pending_pcm.append(pcm_out)
            channel_state.pending_bytes += len(pcm_out)
            channel_state.last_enqueue_at = time.monotonic()
            channel_state.pending_bytes, dropped_bytes, dropped_chunks = _trim_audio_backlog_with_stats(
                channel_state.pending_pcm,
                channel_state.pending_bytes,
                queue_max_bytes,
            )
            self.queue_trim_events += dropped_chunks
            self.queue_trim_bytes += dropped_bytes
            total_pending_bytes = self._total_pending_bytes_locked()
            if total_pending_bytes > self.max_total_pending_bytes:
                self.max_total_pending_bytes = total_pending_bytes
            self.condition.notify_all()
        return {
            "pending_bytes": channel_state.pending_bytes,
            "total_pending_bytes": total_pending_bytes,
            "dropped_bytes": dropped_bytes,
            "dropped_chunks": dropped_chunks,
        }

    def close(self):
        with self.condition:
            self.closed = True
            native_loop = getattr(self, '_native_device_loop', None)
            if native_loop is not None:
                native_loop.stop()
            self._output_retry.set()
            self.pending_channels.clear()
            self.prepared.clear()
            for calls in self.replay_calls.values():
                for call in calls:
                    self._retire_call_locked(call)
            self.replay_calls.clear()
            self._pcm_calls.clear()
            self.condition.notify_all()

        for thread in (self.render_thread, self.thread):
            if thread.ident is not None:
                thread.join(timeout=1.0)
        self._release_retired_calls()

    def _retire_call_locked(self, call):
        # Waiting for a model process to exit must never hold the device
        # writer's condition lock, even though marking a call closed does.
        call.close(defer_decoder=True)
        self._retired_calls.append(call)

    def _release_retired_calls(self):
        with self.condition:
            calls, self._retired_calls = self._retired_calls, []
        for call in calls:
            call.release_decoder()

    def finish_channel(self, channel_id):
        with self.condition:
            call = self._pcm_calls.get(channel_id)
            if call is not None:
                call.finish()
            self.condition.notify_all()

    def set_playback_mode(self, mode):
        with self.condition:
            if mode == self.playback_mode:
                return
            if mode == 'sequential':
                pending = sum(call.pending_bytes for calls in self.replay_calls.values()
                              for call in calls if isinstance(call, PcmReplayCall))
                if pending + sum(state.pending_bytes for state in self.pending_channels.values()) > self.sequential_max_bytes:
                    self.sequential_error = "順次再生の保存上限に達しました"
                    return
                self.playback_mode = mode
                for channel, state in sorted(self.pending_channels.items(), key=lambda item: item[1].first_enqueue_at):
                    for pcm in state.pending_pcm:
                        self.enqueue(channel, pcm, preview=channel in self.preview_channels)
                self.pending_channels.clear()
            else:
                self.playback_mode = mode
            self.condition.notify_all()

    def enqueue_secret(self, call):
        with self.condition:
            if self.closed:
                self._retire_call_locked(call)
                return
            self._add_replay_locked(call)
            self.condition.notify_all()

    def _add_replay_locked(self, call):
        calls = self.replay_calls.setdefault(call.channel_id, [])
        if call not in calls:
            call._audio_order = self._call_order
            self._call_order += 1
            calls.append(call)

    def _selected_replays_locked(self, now):
        candidates = []
        for calls in self.replay_calls.values():
            for call in calls:
                if self._replay_playable_locked(call, now):
                    candidates.append(call)
                    break
                if call.ready or call.has_output:
                    break
        from core.audio.live_output import select_replays
        selected = select_replays(self, candidates)
        if selected is not None:
            return selected
        if self.playback_mode != "sequential":
            self._sequential_active = None
            return candidates
        candidates = [call for call in candidates if call.channel_id not in self.mute_ids
                      and (not self.solo_ids or call.channel_id in self.solo_ids)]
        active = self._sequential_active
        if active is not None and (active.channel_id in self.mute_ids
                                   or self.solo_ids and active.channel_id not in self.solo_ids):
            active = self._sequential_active = None
        if active is not None and not active.closed and not (active.finished and not active.queued and not active.has_output):
            return [active] if active in candidates else []
        # Key-waiting calls do not stall unrelated playable calls. Once a call
        # starts, keep its slot through temporary input gaps until its end.
        self._sequential_active = min(candidates, key=lambda call: call._audio_order, default=None)
        return [self._sequential_active] if self._sequential_active is not None else []

    def _has_pending_audio_locked(self):
        return (any(channel_state.pending_bytes > 0 for channel_state in self.pending_channels.values())
                or any(call.ready or call.has_output for calls in self.replay_calls.values() for call in calls))

    def _replay_playable_locked(self, call, now):
        return call.playable(now, self.prefill_frames, AUDIO_LIVE_FLUSH_SECONDS)

    def _total_pending_bytes_locked(self):
        return (sum(channel_state.pending_bytes for channel_state in self.pending_channels.values())
                + queued_pcm_bytes(self.prepared)
                + sum(call.queued * 7680 for calls in self.replay_calls.values() for call in calls if call.ready))

    def snapshot_metrics(self):
        with self.condition:
            return {
                "pending_bytes": self._total_pending_bytes_locked(),
                "active_channels": sum(1 for channel_state in self.pending_channels.values() if channel_state.pending_bytes > 0),
                "max_pending_bytes": self.max_total_pending_bytes,
                "queue_trim_events": self.queue_trim_events,
                "queue_trim_bytes": self.queue_trim_bytes,
                "write_calls": self.write_calls,
                "write_bytes": self.write_bytes,
                "underflows": self.underflow_count,
                "write_failures": self.write_failures,
                "stream_reopens": self.stream_reopen_count,
                "key_wait_bursts": sum(call.queued for calls in self.replay_calls.values() for call in calls if not call.ready and not call.closed),
                "prepared_frames": len(self.prepared),
                "max_prepared_frames": self.max_prepared_frames,
                "render_calls": self.render_calls,
                "render_max_ms": self.render_max_ms,
                "render_error": self.render_error,
                "output_error": self.output_error,
                "playback_mode": self.playback_mode,
                "sequential_error": self.sequential_error,
            }

    def snapshot_playing(self):
        with self.condition:
            now = time.monotonic()
            self.played_until = {ch: until for ch, until in self.played_until.items() if until > now}
            return set(self.played_until)

    def _ready_channels_locked(self, now):
        """Live channels allowed to play: primed by ``prefill_frames`` bursts,
        or holding a short transmission's tail after it went quiet."""
        from core.audio.live_output import ready_channels
        native = ready_channels(self, now, AUDIO_LIVE_FLUSH_SECONDS)
        if native is not None:
            return native
        ready = set()
        for channel_id, channel_state in self.pending_channels.items():
            if channel_state.pending_bytes <= 0:
                continue
            if not channel_state.primed and (
                    len(channel_state.pending_pcm) >= self.prefill_frames
                    or channel_id in self._writing_channels
                    or any(channel_id in channels for channels in queued_channels(self.prepared))
                    or now - channel_state.last_enqueue_at >= AUDIO_LIVE_FLUSH_SECONDS):
                channel_state.primed = True
            if channel_state.primed:
                ready.add(channel_id)
        return ready

    def _pop_mixed_chunk_locked(self, ready_channels=None):
        pcm_chunks = []
        self.chunk_channels = set()
        empty_channel_ids = []

        for channel_id, channel_state in self.pending_channels.items():
            if channel_state.pending_bytes <= 0:
                empty_channel_ids.append(channel_id)
                continue
            if ready_channels is not None and channel_id not in ready_channels:
                continue  # Still filling its jitter buffer.

            pcm_chunk = channel_state.pending_pcm.popleft()
            if np.any(np.frombuffer(pcm_chunk, dtype=np.int16)):
                self.chunk_channels.add(channel_id)
            channel_state.pending_bytes -= len(pcm_chunk)
            if channel_state.pending_bytes <= 0:
                empty_channel_ids.append(channel_id)
            pcm_chunks.append((channel_id, pcm_chunk))

        for channel_id in empty_channel_ids:
            if self.pending_channels[channel_id].pending_bytes <= 0:
                # Ran dry: the next burst refills the buffer before playing.
                self.pending_channels.pop(channel_id, None)
                if channel_id not in self._writing_channels and not any(channel_id in channels for channels in queued_channels(self.prepared)):
                    self.health.ran_dry(channel_id, time.monotonic())

        replay_tasks = []
        now = time.monotonic()
        selected = self._selected_replays_locked(now)
        for channel, calls in tuple(self.replay_calls.items()):
            for call in tuple(calls):
                if call.closed or (call.finished and not call.has_output
                                   and (not call.queued or (not call.key and not call.pending_search))):
                    calls.remove(call)
                    self._retire_call_locked(call)
            for call in calls:
                if call not in selected:
                    continue
                if not self._replay_playable_locked(call, now):
                    if call.ready or call.has_output:
                        break   # still filling its jitter buffer; keeps call order
                    continue
                if call.has_output:
                    replay_tasks.append((call, None))   # a rendered lost-burst piece first
                else:
                    replay_tasks.append((call, call.pop()))
                    if call.buffered and not call.queued and not call.finished:
                        # Its last burst (plus any fill it renders) is now playing:
                        # refill the jitter buffer before the next one, as live calls do.
                        call.primed = False
                        self.health.ran_dry(channel, now)
                break
            if not calls:
                del self.replay_calls[channel]
        return pcm_chunks, replay_tasks

    def _channel_weights(self, channels, audible):
        """Muted channels and (with solo) non-solo channels are silent; calls
        beyond the simultaneous-playback limit are silent; a talking priority
        channel ducks the rest. Recording is unaffected."""
        solo, priority = self.solo_ids, self.priority_ids
        weights = {channel: 0.0 for channel in channels if channel in self.mute_ids}
        if solo:
            weights.update({channel: 0.0 for channel in channels if channel not in solo})
        now = time.monotonic()
        if self.playback_mode != "sequential":
            self._apply_playback_limit([channel for channel in channels if channel not in weights], weights, now)
        from core.audio.live_output import apply_duck
        if apply_duck(self, channels, audible, weights, now, PRIORITY_HOLD_SEC):
            return weights
        if any(channel in priority and channel not in weights for channel in audible):
            self.priority_active_until = now + PRIORITY_HOLD_SEC
        if priority and now < self.priority_active_until:
            for channel in channels:
                if channel not in priority and channel not in weights:
                    weights[channel] = self.duck_gain
        return weights

    def _apply_playback_limit(self, candidates, weights, now):
        """Admit at most ``max_playback`` ordinary calls. A refused call stays
        silent until it ends, like the recording limit. Priority channels always
        play on top of the limit and do not use its slots."""
        from core.audio.live_output import apply_limit
        if apply_limit(self, candidates, weights, now, PLAYBACK_CALL_END_SEC):
            return
        for table in (self.playback_admitted, self.playback_refused):
            for channel, last in tuple(table.items()):
                if now - last > PLAYBACK_CALL_END_SEC:
                    del table[channel]   # call ended: its slot / refusal is released
        priority = self.priority_ids
        for channel in candidates:
            for table in (self.playback_admitted, self.playback_refused):
                if channel in table:
                    table[channel] = now
        limit = self.max_playback
        for channel in dict.fromkeys(candidates):
            if channel in priority or channel in self.playback_admitted or channel in self.playback_refused:
                continue
            used = sum(1 for admitted in self.playback_admitted if admitted not in priority)
            if not limit or used < limit:
                self.playback_admitted[channel] = now
            else:
                self.playback_refused[channel] = now
        for channel in candidates:
            if channel in self.playback_refused and channel not in priority:
                weights[channel] = 0.0

    def _prune_replays_locked(self):
        for channel, calls in tuple(self.replay_calls.items()):
            for call in tuple(calls):
                if isinstance(call, PcmReplayCall) and time.monotonic() - call.last_append_at > PLAYBACK_CALL_END_SEC:
                    call.finish()
                if call.closed or (call.finished and not call.has_output
                                   and (not call.queued or (not call.key and not call.pending_search))):
                    calls.remove(call)
                    self._retire_call_locked(call)
            if not calls:
                del self.replay_calls[channel]

    def _next_chunk(self):
        with self.condition:
            while True:
                if self.closed:
                    return None
                self._prune_replays_locked()
                if self._retired_calls:
                    return [], []   # release native resources outside this lock
                now = time.monotonic()
                ready = self._ready_channels_locked(now)
                if ready or self._selected_replays_locked(now):
                    return self._pop_mixed_chunk_locked(ready)
                if self._has_pending_audio_locked():
                    # Bursts are queued but still below the prefill.
                    self.condition.wait(timeout=0.02)
                    continue
                if self.closed:
                    return None
                self.condition.wait(timeout=0.1)

    def set_ai_denoise(self, enabled):
        """Switch the AI noise suppression. The model loads in the background so
        neither the audio loop nor the speaker stalls while it starts."""
        enabled = bool(enabled)
        self.ai_denoise = enabled
        if not enabled:
            self._denoiser = None
            return
        if self._denoiser is not None or self._denoiser_loading or self._denoiser_error:
            return
        self._denoiser_loading = True

        def build():
            try:
                self._denoiser = DeepFilter()
            except Exception as exc:
                self._denoiser_error = str(exc)
                if not self.headless:
                    print(f"AI noise suppression unavailable: {exc}", file=sys.stderr)
            finally:
                self._denoiser_loading = False
        threading.Thread(target=build, name="ai-denoise-load", daemon=True).start()

    def _denoise(self, pcm_out):
        """The speaker mix after the AI noise suppression and the 聞き取り補正 sliders."""
        denoiser = self._denoiser if self.ai_denoise else None
        if denoiser is not None:
            pcm_out = denoiser.process(pcm_out)
        self.enhancer.configure(self.listen_values)
        return self.enhancer.process(pcm_out)

    def _denoise_tail(self):
        """When the speaker goes idle, the last ~40 ms still inside the model."""
        denoiser = self._denoiser if self.ai_denoise else None
        if denoiser is None and not self.enhancer.active:
            return b""
        with self.condition:
            if self._has_pending_audio_locked() or self.replay_calls:
                return b""
        tail = self.enhancer.process(denoiser.flush()) if denoiser is not None else b""
        self.enhancer.reset()
        return tail

    def _speaker_chunk(self, chunks, weights):
        """Keep experimental tones out of the speech denoiser, preserving AMBE."""
        ordinary = [(ch, pcm) for ch, pcm in chunks if ch not in self.preview_channels]
        preview = [(ch, pcm) for ch, pcm in chunks if ch in self.preview_channels]
        if not preview:
            mixed = _mix_pcm_chunks([p for _, p in ordinary], self.gain,
                                    [weights.get(ch, 1.) for ch, _ in ordinary])
            return (self._denoise(mixed), True) if mixed else (b"", False)
        total = sum(weights.get(ch, 1.) > 0 for ch, _ in chunks)
        buses = []
        for group, denoise in ((ordinary, True), (preview, False)):
            count = sum(weights.get(ch, 1.) > 0 for ch, _ in group)
            gain = self.gain * (math.sqrt(count/total) if total > 1 and count else 1.)
            pcm = _mix_pcm_chunks([p for _, p in group], gain,
                                  [weights.get(ch, 1.) for ch, _ in group])
            if denoise and pcm:
                pcm = self._denoise(pcm)
            if pcm:
                buses.append(pcm)
        return _mix_pcm_chunks(buses, math.sqrt(len(buses)) if buses else 1.), bool(ordinary)

    def _render(self):
        """Decode replay, mix, and enhance away from the device writer."""
        try:
            self._render_loop()
        except Exception as exc:
            with self.condition:
                self.render_error = f"{type(exc).__name__}: {exc}"
            if not self.headless:
                print(f"Audio preparation failed: {self.render_error}", file=sys.stderr)
        finally:
            with self.condition:
                self.render_finished = True
                self.condition.notify_all()
            self._release_retired_calls()

    def _put_prepared(self, pcm, channels):
        # Even an unusually large burst is divided into bounded 80 ms pieces.
        for offset in range(0, len(pcm), AUDIO_BURST_BYTES):
            with self.condition:
                while len(self.prepared) >= AUDIO_PREPARED_FRAMES and not self.closed:
                    self.condition.wait()
                if self.closed:
                    return
                self.prepared.append((pcm[offset:offset + AUDIO_BURST_BYTES], frozenset(channels)))
                self.max_prepared_frames = max(self.max_prepared_frames, len(self.prepared))
                self.condition.notify_all()

    def _render_loop(self):
        while not self.closed:
            self._release_retired_calls()
            with self.condition:
                while len(self.prepared) >= AUDIO_PREPARED_FRAMES and not self.closed:
                    self.condition.wait()
                if self.closed:
                    break
            item = self._next_chunk()
            if item is None:
                if self.closed:
                    break
                continue
            started = time.perf_counter()
            pcm_chunks, replay_tasks = item
            output_channels = set(self.chunk_channels)
            for call, task in replay_tasks:
                if task is None:
                    rendered = call.take_pending()
                else:
                    packet, key, replay_options = task
                    if self.speaker_agc is not None:
                        replay_options["speaker_agc"] = self.speaker_agc
                    if self.ambe_high_band_shelf is not None:
                        replay_options["ambe_high_band_shelf"] = self.ambe_high_band_shelf
                    if self.playback_engine is not None:
                        replay_options["playback_engine"] = self.playback_engine
                    if self.ralcwi_playback_engine is not None:
                        replay_options["ralcwi_playback_engine"] = self.ralcwi_playback_engine
                    replay_options.update(self.agc_options)
                    task = packet, key, replay_options
                    rendered = call.render(task)
                pcm_chunks.append((call.channel_id, rendered))
                if np.any(np.frombuffer(rendered, dtype=np.int16)):
                    output_channels.add(call.channel_id)
            weights = self._channel_weights([channel for channel, _ in pcm_chunks], output_channels)
            output_channels = {channel for channel in output_channels if weights.get(channel, 1.0) > 0}
            pcm_out, denoised = self._speaker_chunk(pcm_chunks, weights)
            tail = self._denoise_tail() if denoised else b""
            with self.condition:
                self.render_calls += 1
                self.render_max_ms = max(self.render_max_ms, (time.perf_counter() - started) * 1000)
            self._put_prepared(pcm_out + tail, output_channels)

    def _run(self):
        """Device writer: consumes prepared PCM; never decodes or runs AI."""
        try:
            from core.audio.native_output_loop import run_native
            if not run_native(self, sd, _open_audio_stream is _NATIVE_OPEN_ADAPTER,
                              AUDIO_RECOVERY_DELAY_SEC, AUDIO_UNDERFLOW_RECOVERY_THRESHOLD):
                self._write_loop()
        except Exception as exc:
            with self.condition:
                self.output_error = f"{type(exc).__name__}: {exc}"
                self.condition.notify_all()
        finally:
            _close_audio_stream(self.audio_stream)
            self.audio_stream = None

    def _note_output(self, text):
        """One line in the audio health log: which output the service chose / opened (for 'is the speaker setting applied?')."""
        try:
            self.health.append(f"{time.strftime('%Y-%m-%d %H:%M:%S')} output {text}")
        except Exception:
            pass

    def _output_name(self):
        try:
            index = self.device if isinstance(self.device, int) else sd.default.device[1]
            info = sd.query_devices(index)
            return f"{info['name']} ({sd.query_hostapis(info['hostapi'])['name']}, #{index})"
        except Exception:
            return f"{self.device!r}"

    def set_speaker(self, key):
        """Follow the 再生スピーカー setting ("" = the default output). The write thread reopens the stream.

        A selected speaker that is not connected falls back to the default output and is looked for
        again every 5 s, so unplugging and replugging a USB speaker needs no restart."""
        key = key if isinstance(key, str) else ""
        now = time.monotonic()
        if key == self.speaker_key and not (self.speaker_error and now >= self._speaker_retry_at):
            return
        device, error = self.default_device, ""
        if key:
            try:
                device = resolve_output(sd, key)
            except Exception as exc:
                error = str(exc)
        self.speaker_key = key
        self._speaker_retry_at = now + 5.0
        if error != self.speaker_error or key and device != self.device:
            self._note_output(f"speaker setting {key!r}: " + (f"not found, using the default output ({error})" if error else "selected"))
        with self.condition:
            self.speaker_error = error
            if device != self.device:
                self.device = device
                self._reopen_stream = True
                native_loop = getattr(self, '_native_device_loop', None)
                if native_loop is not None:
                    native_loop.interrupt()
                self._output_retry.set()
                self.condition.notify_all()

    def _wait_output_retry(self):
        return self._output_retry.wait(AUDIO_RECOVERY_DELAY_SEC)

    def _open_writer_stream(self):
        while True:
            with self.condition:
                if self.closed:
                    return None
                self._output_retry.clear()
                self._reopen_stream = False
                device, latency = self.device, self.latency
            stream = _open_audio_stream_with_retry(device, latency, self.headless, self._output_retry)
            with self.condition:
                interrupted = self.closed or self._reopen_stream
                closed = self.closed
            if interrupted:
                _close_audio_stream(stream)
                if closed:
                    return None
                continue
            if stream is not None:
                return stream

    def _write_loop(self):
        from core.audio.output_control import OutputControl, OPEN, FAILURE, SUCCESS, CLEAR, PUBLISH, CLOSE, RETRY
        control = OutputControl()
        while True:
            block = None
            with self.condition:
                while not self.prepared and not self.closed and not self.render_finished:
                    self.condition.wait()
                if self.closed or not self.prepared:
                    break
                pcm_out, output_channels = (self.prepared.take_native() if isinstance(self.prepared, NativePcmQueue)
                                            else self.prepared.popleft())
                if isinstance(pcm_out, NativePcmBlock):
                    block = pcm_out
                self._writing_channels = set(output_channels)
                reopen, self._reopen_stream = self._reopen_stream, False
                self.condition.notify_all()
            try:
                if reopen and self.audio_stream is not None:
                    _close_audio_stream(self.audio_stream)   # the speaker changed: reopen on the new device
                    self.audio_stream = None
                if not pcm_out:
                    continue

                if self.audio_stream is None:
                    self.audio_stream = self._open_writer_stream()
                    if self.audio_stream is None:
                        return
                    with self.condition:
                        control.transition(self, OPEN)
                    self._note_output("opened " + self._output_name())

                try:
                    data = block.to_bytes() if block is not None and not isinstance(self.audio_stream, NativeWriter) else pcm_out
                    underflowed = self.audio_stream.write(data)
                except sd.PortAudioError as exc:
                    if not self.headless:
                        print(f"Audio write failed: {exc}", file=sys.stderr)
                    with self.condition:
                        action, _ = control.transition(self, FAILURE)
                    if action & CLOSE:
                        _close_audio_stream(self.audio_stream)
                        self.audio_stream = None
                    if action & RETRY:
                        self._wait_output_retry()
                    continue

                with self.condition:
                    action, until = control.transition(self, SUCCESS, len(pcm_out), underflowed,
                        AUDIO_UNDERFLOW_RECOVERY_THRESHOLD, time.monotonic() if self.gain > 0 else 0., self.gain)
                    if action & CLEAR:
                        self._writing_channels.clear()
                    if action & PUBLISH:
                        for channel_id in output_channels:
                            self.played_until[channel_id] = until

                if action & CLOSE:
                    if not self.headless:
                        print("Audio output kept underflowing; reopening the audio stream.", file=sys.stderr)
                    _close_audio_stream(self.audio_stream)
                    self.audio_stream = None

            finally:
                if block is not None:
                    block.close()

        _close_audio_stream(self.audio_stream)
        self.audio_stream = None


_gate_recovered = gate_recovered


def _lost_frame_fill(decoder, quality, options, room=MAX_FILLED_FRAMES):
    """48 kHz PCM chunks (one per lost 80 ms burst) to play before this burst.

    ``room`` is how many bursts the channel's jitter buffer is below its
    target: refilling exactly that restores the timing without adding delay
    (a gap longer than the buffer has already paused the speaker).
    """
    if not options.get("fill_lost_frames", True):
        return []
    try:
        missed = min(MAX_FILLED_FRAMES, max(0, int(room)), max(0, int((quality or {}).get("missed", 0))))
    except (TypeError, ValueError):
        return []
    if not missed:
        return []
    pcm = decoder.upsample(decoder.conceal_missing(missed, options), UPSAMPLE_FACTOR, options.get("hq_resampler", True))
    size = len(pcm) // missed
    # One chunk per burst: the jitter buffer counts queued bursts.
    return [pcm[i * size:(i + 1) * size] for i in range(missed)]


def _format_audio_channel_debug(debug_stats):
    return (
        f"rx={debug_stats.voice_packets} pcm={debug_stats.pcm_chunks} empty={debug_stats.empty_decodes} "
        f"fill={debug_stats.filled_frames} "
        f"q={debug_stats.pending_bytes}B peak={debug_stats.peak_pending_bytes}B "
        f"trim={debug_stats.trim_events}/{debug_stats.trim_bytes}B"
    )


def _format_audio_service_summary(audio_output, debug_by_channel, current_time):
    output_metrics = audio_output.snapshot_metrics()
    total_voice_packets = sum(debug_stats.voice_packets for debug_stats in debug_by_channel.values())
    active_channels = sum(
        1
        for debug_stats in debug_by_channel.values()
        if debug_stats.last_packet_at and (current_time - debug_stats.last_packet_at) <= DEBUG_ACTIVE_WINDOW_SEC
    )
    return (
        f"rx={total_voice_packets} q={output_metrics['pending_bytes']}B peak={output_metrics['max_pending_bytes']}B "
        f"trim={output_metrics['queue_trim_events']}/{output_metrics['queue_trim_bytes']}B "
        f"write={output_metrics['write_calls']} under={output_metrics['underflows']} "
        f"err={output_metrics['write_failures']} reopen={output_metrics['stream_reopens']} active={active_channels}"
        f" keywait={output_metrics.get('key_wait_bursts', 0)}"
        f" ready={output_metrics.get('prepared_frames', 0)} prep_max={output_metrics.get('render_max_ms', 0):.0f}ms"
        + (f" | {output_metrics['render_error']}" if output_metrics.get('render_error') else "")
        + (f" | {output_metrics['output_error']}" if output_metrics.get('output_error') else "")
        + (f" | {output_metrics['sequential_error']}" if output_metrics.get('sequential_error') else "")
        + (f" | {audio_output.recording_error}" if getattr(audio_output, "recording_error", "") else "")
    )


def _maybe_publish_audio_metrics(status_publisher, audio_output, debug_by_channel, next_report_at, current_time, decoders=None):
    if current_time < next_report_at:
        return next_report_at

    status_publisher.publish(
        payload_dict={
            "event": "service_metrics",
            "summary": _format_audio_service_summary(audio_output, debug_by_channel, current_time),
        }
    )

    for channel_id, debug_stats in debug_by_channel.items():
        if debug_stats.voice_packets <= 0:
            continue
        reception = getattr((decoders or {}).get(channel_id), "reception", None)
        unpublished = reception is not None and reception.revision != reception.published_revision
        if (current_time - debug_stats.last_packet_at) > DEBUG_ACTIVE_WINDOW_SEC and debug_stats.pending_bytes <= 0 and not unpublished:
            continue
        status_publisher.publish(
            channel_id=channel_id,
            payload_dict={
                "event": "channel_state",
                "audio_debug": _format_audio_channel_debug(debug_stats),
                **(_decoder_quality_payload(decoders.get(channel_id)) if decoders else {}),
            },
        )
        if reception is not None:
            reception.published_revision = reception.revision

    return current_time + DEBUG_REPORT_INTERVAL_SEC


def _decoder_quality_payload(decoder):
    if decoder is None:
        return {}
    values = decoder.crc_window
    reception = getattr(decoder, "reception", None)
    return {"crc_percent": 100.0 * sum(values) / len(values) if values else None,
            **({"audio_status": "Decoder unavailable: " + decoder.vocoder_error}
               if getattr(decoder, "vocoder_error", None) else {}),
            **({"reception_quality": reception.snapshot()} if reception is not None else {}),
            **({"audio_status": "Data"} if decoder.last_reason == "Data" else {})}


def main(argv=None):
    args = _parse_args(argv)
    voice_socket_path = resolve_voice_socket_path(channel_count=CHANNEL_COUNT)
    secret_request_socket_path = resolve_secret_request_socket_path(channel_count=CHANNEL_COUNT)
    secret_result_socket_path = resolve_secret_result_socket_path(channel_count=CHANNEL_COUNT)
    voice_client = UdsSeqpacketClient(socket_path=voice_socket_path)
    secret_request_client, secret_result_client = _connect_secret(
        secret_request_socket_path, secret_result_socket_path, args.headless)
    poller = Poller()
    poller.register(voice_client.fileno(), POLLIN)
    if secret_result_client is not None:
        poller.register(secret_result_client.fileno(), POLLIN)
    key_sequences = {DECRYPTION_KEY: generate_pn_sequence_196(DECRYPTION_KEY)}
    decoders = {}
    ralcwi_preview = LivePreview()
    ralcwi_upsamplers = {}
    ralcwi_synth = LiveSynth()   # RALCWI試験合成: played and recorded (opt-in)
    synth_upsamplers = {}
    ralcwi_decoder = LiveRalcwi()
    tokuder_decoder = LiveTokuder()   # STD-T99 channels (the profile's 受信方式): TOKUDER neural voice
    tokuder_prepared = False
    radio_switch = RadioInputSwitch()   # 無線機の受信音 (RALCWI): the radio's own decoded audio
    radio_error = ""
    secret_states = {}
    unplayed_recovered = {}  # channel -> (slots of dropped recovered bursts, time of the last)
    audio_debug = {}
    last_playing_publish = {}
    secret_replays = {}
    replay_sessions = {}
    secret_request_sequence = 0
    status_publisher = StatusPublisher(socket_path=args.status_socket, source=STATUS_SOURCE_AUDIO)
    stall_probe.start_status(STATUS_SOURCE_AUDIO, args.status_socket)
    profile_hook.start("audio")
    audio_output = AudioOutputWorker(args.device, args.latency, args.headless, args.gain)
    settings = AudioSettings(args.audio_settings, args.record_dir)
    settings.values["frequencies"] = channel_frequencies(json.loads(args.rf_args_json))
    audio_output.recording_error = ""
    def recording_error(message):
        audio_output.recording_error = message
        status_publisher.publish(payload_dict={"event":"service_metrics", "summary":message})
    record_worker = RecordingWorker(recording_error)
    last_burst = {}
    last_station = {}
    last_user = {}               # UC of each channel's current call (first CRC-good control frame's)
    # 秘話／平文・コーデック・UC の変化は続けて 2 回観測してから採用する(core/audio/call_boundary.py)。
    # 1 フレームの誤読で復号器と秘話セッションを作り直すと、録音もそこで 2 つに分かれていた。
    call_changes = change_confirm()   # C state machine (core.audio.call_state), the Python reference without it
    next_debug_report_at = time.time() + DEBUG_REPORT_INTERVAL_SEC
    next_playback_report_at = 0.0
    previously_playing = set()

    if not args.headless:
        print(f"Audio service waiting for voice bursts on {voice_socket_path}")
        print(f"Decryption Key (LFSR Init) set to: {DECRYPTION_KEY}")
        print(f"Secret request socket: {secret_request_socket_path}")
        print(f"Secret result socket: {secret_result_socket_path}")
        print(f"Audio output gain: {args.gain}x")

    status_publisher.publish(
        payload_dict={
            "event": "service_started",
            "service": "audio",
            "voice_socket": voice_socket_path,
            "secret_request_socket": secret_request_socket_path,
            "secret_result_socket": secret_result_socket_path,
            "device": args.device,
            "latency": args.latency if args.latency is not None else "default",
            "gain": args.gain,
        }
    )

    try:
        audio_output.start()

        loop_started = None
        while True:
            if audio_output.render_error or audio_output.output_error:
                raise RuntimeError("Audio worker stopped: " + (audio_output.render_error or audio_output.output_error))
            profile_hook.tick()
            if stall_probe.ENABLED and loop_started is not None:
                stall_probe.record("audio_loop", loop_started, time.perf_counter())
            if args.stop_file and os.path.exists(args.stop_file):
                break
            events = dict(poller.poll(100))
            loop_started = time.perf_counter()
            if secret_request_client is not None and hasattr(secret_request_client, "flush"):
                secret_request_client.flush()   # the rest of a key request the socket took only partly
            current_time = time.time()
            options = settings.poll(current_time)
            radio_input = radio_switch.update(options, time.monotonic())
            record_worker.radio_input = radio_input
            if radio_switch.error != radio_error:
                radio_error = radio_switch.error
                if radio_error:
                    status_publisher.publish(payload_dict={"event": "service_metrics", "summary": radio_error})
            if options.get("ralcwi_pitch_preview", False) and not ralcwi_decode_enabled(options):
                try:
                    prepare_backend()
                except RuntimeError:
                    pass  # reported with the affected channel, without stopping reception
            else:
                ralcwi_preview.forget()
                ralcwi_upsamplers.clear()
            if not options.get("ralcwi_synth", False) or ralcwi_decode_enabled(options):
                ralcwi_synth.forget()
                synth_upsamplers.clear()
            if not ralcwi_decode_enabled(options):
                ralcwi_decoder.forget()
            if not tokuder_prepared and any(channel_codec(options, channel) == TOKUDER
                                            for channel in options.get("frequencies", {})):
                tokuder_prepared = True
                tokuder_decoder.prepare()   # the worker loads while the first call is still to come
            audio_output.speaker_agc = options.get("speaker_agc", True)
            audio_output.ambe_high_band_shelf = options.get("ambe_high_band_shelf", True)
            audio_output.playback_engine = options.get("playback_engine", "auto")
            audio_output.ralcwi_playback_engine = options.get("ralcwi_playback_engine", "auto")
            audio_output.listen_values = {key: options[key] for key in CHAIN_KEYS if key in options}
            audio_output.agc_options = {key: options[key] for key in AGC_KEYS if key in options}
            if options.get("ai_denoise", False) != audio_output.ai_denoise:
                audio_output.set_ai_denoise(options.get("ai_denoise", False))
            audio_output.solo_ids = channel_ids_for(options, "solo_frequencies")
            audio_output.mute_ids = channel_ids_for(options, "mute_frequencies")
            audio_output.priority_ids = channel_ids_for(options, "priority_frequencies")
            audio_output.duck_gain = options.get("priority_duck_percent", 25) / 100
            audio_output.prefill_frames = options.get("playback_buffer_frames", AUDIO_LIVE_PREFILL_FRAMES)
            audio_output.max_playback = options.get("max_playback_channels", 0)
            audio_output.set_playback_mode(options.get("playback_mode", "simultaneous"))
            audio_output.set_speaker(options.get("speaker_device", ""))
            audio_output.gain = ((1.0 if options.get("speaker_agc", True) else args.gain) * options.get("volume", 1.0)
                                 if options.get("voice_output", True) else 0.0)

            if secret_result_client is not None and secret_result_client.fileno() in events:
                while True:
                    result_payload = secret_result_client.try_recv()
                    if not result_payload:
                        break
                    _tap(b"S", result_payload)

                    result_packet = SecretCrackResultPacket.decode(result_payload)
                    record_worker.note_key(result_packet.channel_id, result_packet.session_id,
                                           result_packet.resolved_key)
                    replay = replay_sessions.get((result_packet.channel_id, result_packet.session_id))
                    if replay is not None:
                        replay.pending_search = False
                    if replay is not None and result_packet.resolved_key > 0:
                        replay.set_key(result_packet.resolved_key)
                        audio_output.enqueue_secret(replay)
                    secret_state = secret_states.get(result_packet.channel_id)
                    if secret_state is not None and secret_state.session_id == result_packet.session_id:
                        secret_state.pending_request = False
                        if result_packet.resolved_key > 0:
                            secret_state.active_key = result_packet.resolved_key
                        status_publisher.publish(
                            channel_id=result_packet.channel_id,
                            payload_dict={
                                "event": "channel_state",
                                "audio_status": "Replaying from start" if result_packet.resolved_key > 0 else "Key required",
                                "secret_status": SECRET_RESULT_LABELS[result_packet.result_source],
                                "secret_key": secret_state.active_key,
                            },
                        )

            if voice_client.fileno() in events:
                while True:
                    voice_payload = voice_client.try_recv()
                    if not voice_payload:
                        break
                    _tap(b"V", voice_payload)

                    packet = VoiceBurstPacket.decode(voice_payload)
                    rf_ns = (packet.quality or {}).get("rf_ns")
                    if isinstance(rf_ns, int):
                        audio_output.note_delivery((time.monotonic_ns() - rf_ns) / 1e9)
                    packet = _gate_recovered(packet, options, unplayed_recovered, current_time)
                    if packet is None:
                        continue
                    if is_excluded_channel(options, packet.channel_id):
                        ralcwi_decoder.forget(packet.channel_id)
                        tokuder_decoder.forget(packet.channel_id)
                        # Excluded frequencies are neither played, recorded nor
                        # sent for key search; open calls end via the 2 s timeout.
                        if current_time - last_playing_publish.get(packet.channel_id, 0.0) >= 1.0:
                            status_publisher.publish(channel_id=packet.channel_id, payload_dict={
                                "event": "channel_state", "audio_status": "Excluded"})
                            last_playing_publish[packet.channel_id] = current_time
                        continue
                    debug_stats = audio_debug.setdefault(packet.channel_id, AudioChannelDebug())
                    debug_stats.voice_packets += 1
                    debug_stats.last_packet_at = current_time
                    if channel_codec(options, packet.channel_id) == TOKUDER:
                        # STD-T99: AMBE FEC, key search and descrambling never see these frames.
                        packet = replace(packet, quality={**(packet.quality or {}), "codec": TOKUDER})
                        previous_replay = secret_replays.pop(packet.channel_id, None)
                        if previous_replay is not None:
                            previous_replay.close()
                        previous_secret = secret_states.pop(packet.channel_id, None)
                        if previous_secret is not None:
                            _stop_secret_session(previous_secret)
                        decoders.pop(packet.channel_id, None)
                        ralcwi_decoder.forget(packet.channel_id)
                        pcm, reason = tokuder_decoder.feed(packet, current_time)
                        packet = replace(packet, quality={**packet.quality, **tokuder_decoder.call_quality(packet.channel_id)})
                        if len(pcm) and options.get("voice_output", True):
                            audio_output.note_arrival(packet.channel_id, int((packet.quality or {}).get("missed", 0) or 0))
                            audio_output.enqueue(packet.channel_id, tokuder_decoder.upsample(packet.channel_id, pcm, options))
                        record_worker.submit(packet, pcm, options, current_time,
                                             playback={"actions": ["VOICE"] * 4, "reason": reason})
                        if current_time - last_playing_publish.get(packet.channel_id, 0) >= 1.0:
                            status_publisher.publish(channel_id=packet.channel_id, payload_dict={
                                "event": "channel_state", "audio_status": "Playing" if len(pcm) else reason,
                                "secret_status": "Idle", "secret_key": 0})
                            last_playing_publish[packet.channel_id] = current_time
                        continue
                    tokuder_decoder.forget(packet.channel_id)
                    if (voice_codec(packet.quality) != AMBE2 and packet.channel_id in decoders
                            and current_time - last_burst.get(packet.channel_id, 0) <= 2
                            and not call_changes.observe((packet.channel_id, "codec"), AMBE2,
                                                         voice_codec(packet.quality))):
                        # One burst of another codec inside an AMBE+2 call (not a new call after it):
                        # not taken until it repeats.
                        continue
                    if voice_codec(packet.quality) != AMBE2:
                        # Codec-specific dispatch. RALCWI never enters AMBE FEC,
                        # AMBE key search, or AMBE descrambling.
                        previous_replay = secret_replays.pop(packet.channel_id, None)
                        if previous_replay is not None:
                            previous_replay.close()
                        previous_secret = secret_states.pop(packet.channel_id, None)
                        if previous_secret is not None:
                            _stop_secret_session(previous_secret)
                        decoders.pop(packet.channel_id, None)
                        reason = RALCWI_STATUS
                        if voice_codec(packet.quality) == RALCWI and not ralcwi_decode_enabled(options):
                            reason = 'RALCWI（再生OFF）'
                        record_pcm = np.zeros(640, dtype=np.int16)
                        playback = {"actions": ["UNAVAILABLE"]*4, "reason": reason}
                        if voice_codec(packet.quality) != RALCWI:
                            ralcwi_decoder.forget(packet.channel_id)
                        if (voice_codec(packet.quality) == RALCWI and radio_input is not None
                                and frequency_matches(options, packet.channel_id)
                                and not ralcwi_decode_enabled(options)):
                            # The radio decodes the call; its audio is this channel's voice.
                            reason = RADIO_INPUT_STATUS
                            ralcwi_decoder.forget(packet.channel_id)
                            pcm = radio_input.take(packet.channel_id)
                            if options.get("voice_output", True):
                                audio_output.enqueue(packet.channel_id, pcm, preview=True)
                            if options.get("ralcwi_synth", False) and not ralcwi_decode_enabled(options):
                                # Not played: the test synthesis is still recorded (_live.wav) beside the
                                # radio's own audio (_radio.wav), so the two can be compared.
                                synth_upsamplers.pop(packet.channel_id, None)   # its idle tail must not reach the speaker
                                synth_pcm, _ = ralcwi_synth.feed(packet, current_time)
                                record_pcm = synth_pcm if synth_pcm is not None else np.zeros(0, dtype=np.int16)
                        elif voice_codec(packet.quality) == RALCWI and ralcwi_decode_enabled(options):
                            pcm, reason = ralcwi_decoder.feed(packet, current_time, options)
                            playback = ralcwi_decoder.diagnostics(packet.channel_id)
                            record_pcm = pcm
                            if len(pcm) and options.get("voice_output", True):
                                audio_output.note_arrival(packet.channel_id, int((packet.quality or {}).get("missed", 0) or 0))
                                audio_output.enqueue(packet.channel_id, ralcwi_decoder.upsample(packet.channel_id, pcm, options))
                        elif voice_codec(packet.quality) == RALCWI and options.get("ralcwi_synth", False):
                            # Test synthesis: about one packet late; the recording gets the same audio.
                            pcm, reason = ralcwi_synth.feed(packet, current_time)
                            record_pcm = pcm if pcm is not None else np.zeros(0, dtype=np.int16)
                            if pcm is not None and len(pcm) and options.get("voice_output", True):
                                converter = synth_upsamplers.get(packet.channel_id)
                                if converter is None:
                                    converter = synth_upsamplers[packet.channel_id] = VoicePlayback()
                                audio_output.note_arrival(packet.channel_id, int((packet.quality or {}).get("missed", 0) or 0))
                                audio_output.enqueue(packet.channel_id, converter.upsample(pcm, UPSAMPLE_FACTOR,
                                                     options.get("hq_resampler", True)), preview=True)
                        elif voice_codec(packet.quality) == RALCWI and options.get("ralcwi_pitch_preview", False):
                            pcm, reason = ralcwi_preview.feed(packet, current_time)
                            if pcm is not None and options.get("voice_output", True):
                                converter = ralcwi_upsamplers.get(packet.channel_id)
                                if converter is None:
                                    converter = ralcwi_upsamplers[packet.channel_id] = VoicePlayback()
                                audio_output.note_arrival(packet.channel_id, int((packet.quality or {}).get("missed", 0) or 0))
                                audio_output.enqueue(packet.channel_id, converter.upsample(pcm, UPSAMPLE_FACTOR,
                                                     options.get("hq_resampler", True)), preview=True)
                        record_worker.submit(packet, record_pcm, options, current_time,
                                             playback={**playback, "reason": reason})
                        if current_time - last_playing_publish.get(packet.channel_id, 0) >= 1.0:
                            status_publisher.publish(channel_id=packet.channel_id, payload_dict={
                                "event": "channel_state", "audio_status": reason,
                                "secret_status": "Idle", "secret_key": 0})
                            last_playing_publish[packet.channel_id] = current_time
                        continue
                    ralcwi_preview.forget(packet.channel_id)
                    ralcwi_upsamplers.pop(packet.channel_id, None)
                    ralcwi_synth.forget(packet.channel_id)
                    synth_upsamplers.pop(packet.channel_id, None)
                    ralcwi_decoder.forget(packet.channel_id)
                    secret_state = secret_states.setdefault(packet.channel_id, make_secret_state(SecretChannelState, active_key=DECRYPTION_KEY))

                    station = str((packet.quality or {}).get("csm", ""))
                    station_changed = bool(station and last_station.get(packet.channel_id) and station != last_station[packet.channel_id])
                    incoming_quality = packet.quality or {}
                    trusted_control = trusted_voice_control(incoming_quality)
                    previous_decoder = decoders.get(packet.channel_id)
                    call_changes.observe((packet.channel_id, "codec"), AMBE2, AMBE2)   # an AMBE+2 burst ends a codec doubt
                    mode_changed = previous_decoder is not None and call_changes.observe(
                        (packet.channel_id, "mode"), previous_decoder.secret,
                        (packet.call_stat == CALL_STAT_SECRET) if trusted_control else None)
                    user = trusted_user_code(incoming_quality, trusted_control)
                    user_changed = previous_decoder is not None and call_changes.observe(
                        (packet.channel_id, "uc"), last_user.get(packet.channel_id), user)
                    if packet.channel_id not in decoders or current_time - last_burst.get(packet.channel_id, 0) > 2 or station_changed or mode_changed or user_changed:
                        audio_output.finish_channel(packet.channel_id)
                        if previous_decoder is not None:
                            previous_decoder.close()
                        call_changes.reset(packet.channel_id)
                        last_user.pop(packet.channel_id, None)
                        previous_replay = secret_replays.get(packet.channel_id)
                        if previous_replay is not None:
                            previous_replay.finish()
                        agc_gain = previous_decoder.agc.gain if previous_decoder is not None else INITIAL_SPEECH_AGC_GAIN
                        # Shared default: regenerated-phase independent AMBE+2.
                        # Recording and the speaker replay keep separate states.
                        # C decode core while it takes the call (core.audio.native_playback.LivePlayback);
                        # it hands the call to VoicePlayback, state and all, when it does not.
                        decoders[packet.channel_id] = LivePlayback(agc_gain=agc_gain)
                        _stop_secret_session(secret_state)
                        secret_state.session_id += 1
                        secret_state.active_key = DECRYPTION_KEY
                        secret_replays[packet.channel_id] = SecretReplayCall(
                            packet.channel_id, secret_state.session_id,
                            decoder_factory=functools.partial(LivePlayback, agc_gain=agc_gain))
                        last_station[packet.channel_id] = station
                        if not args.headless:
                            print(f"Opened audio decoder for channel {packet.channel_id:02d}")
                        status_publisher.publish(
                            channel_id=packet.channel_id,
                            payload_dict={
                                "event": "channel_state",
                                "audio_status": "Decoder Ready",
                            },
                        )

                    decoder = decoders[packet.channel_id]
                    if station:
                        last_station[packet.channel_id] = station
                    if user is not None and last_user.get(packet.channel_id) is None:
                        last_user[packet.channel_id] = user
                    if current_time - last_burst.get(packet.channel_id, current_time) > .3:
                        decoder.agc.new_segment()
                    last_burst[packet.channel_id] = current_time
                    quality = packet.quality or {}
                    trusted = trusted_voice_control(quality)
                    if trusted and not call_changes.deviating((packet.channel_id, "mode")):
                        decoder.secret = packet.call_stat == CALL_STAT_SECRET
                    is_secret = decoder.secret is True
                    replay = secret_replays[packet.channel_id]
                    if replay.closed and is_secret and options.get("voice_output", True):
                        replay = SecretReplayCall(packet.channel_id, secret_state.session_id,
                                                  decoder_factory=functools.partial(LivePlayback, agc_gain=decoder.agc.gain))
                        secret_replays[packet.channel_id] = replay
                        replay_sessions[(packet.channel_id, secret_state.session_id)] = replay
                    if decoder.secret is False:
                        replay.close()
                    elif options.get("voice_output", True):
                        replay.secret = is_secret
                        replay.append(packet, options)
                        audio_output.enqueue_secret(replay)
                    else:
                        replay.close()
                    manual_key = settings.key_for(packet)
                    search_fec_good = True
                    if packet.payload_format == VOICE_FORMAT_RAW_3600:
                        payloads_3600 = _split_payload_blocks(packet.payload, VOICE_BURST_BLOCK_BYTES_RAW_3600)
                        if is_secret:
                            reports = [fec_demod_with_errors(p) for p in payloads_3600]
                            payloads_2450 = [r.payload for r in reports]
                            search_fec_good = len(reports) == 4 and not any(r.bad for r in reports)
                        else:
                            payloads_2450 = None
                    else:
                        payloads_2450 = _split_payload_blocks(packet.payload, VOICE_BURST_BLOCK_BYTES_AMBE_2450)

                    if is_secret:
                        if not secret_state.secret_active:
                            _start_secret_session(secret_state)
                            replay.session_id = secret_state.session_id
                            replay_sessions[(packet.channel_id, secret_state.session_id)] = replay
                            status_publisher.publish(
                                channel_id=packet.channel_id,
                                payload_dict={
                                    "event": "channel_state",
                                    "audio_status": "Key required",
                                    "secret_status": "Collecting",
                                    "secret_key": secret_state.active_key,
                                },
                            )

                        search_good = trusted and quality.get("mode", 3) == 3 and search_fec_good
                        if not search_good or quality.get("missed", 0):
                            secret_state.burst_window.clear()
                        if search_good:
                            secret_state.burst_window.append(_secret_burst_payload(payloads_2450))
                        secret_request_sequence, request_sent = _maybe_send_secret_request(
                            packet,
                            secret_state,
                            None if manual_key else secret_request_client,
                            secret_request_sequence,
                        )
                        if request_sent:
                            replay.pending_search = True
                            status_publisher.publish(
                                channel_id=packet.channel_id,
                                payload_dict={
                                    "event": "channel_state",
                                    "audio_status": "Key required" if not secret_state.active_key else "Replaying from start",
                                    "secret_status": "Search Pending",
                                    "secret_key": secret_state.active_key,
                                },
                            )
                    elif secret_state.secret_active:
                        _stop_secret_session(secret_state)
                        status_publisher.publish(
                            channel_id=packet.channel_id,
                            payload_dict={
                                "event": "channel_state",
                                "audio_status": "Playing",
                                "secret_status": "Idle",
                                "secret_key": secret_state.active_key,
                            },
                        )

                    decryption_key = (manual_key or secret_state.active_key) if is_secret else DECRYPTION_KEY
                    if is_secret and decryption_key:
                        replay.set_key(decryption_key)
                        audio_output.enqueue_secret(replay)
                    pcm_8k, _ = decoder.decode(packet, decryption_key, options, payloads_2450)
                    record_worker.submit(packet, pcm_8k, options, current_time,
                                         playback={"actions": decoder.recording_actions, "reason": decoder.last_reason},
                                         key=decryption_key if is_secret else 0,
                                         session_id=secret_state.session_id)
                    if is_secret or decoder.secret is None:
                        # Speaker history is decoded on the output thread at
                        # playback speed, so releasing a key never floods the
                        # half-second live PCM queue and drops the call's head.
                        if is_secret and replay.ready and replay.buffered:
                            rf_gap_ms = (quality or {}).get("rf_gap_ms")
                            audio_output.note_secret_arrival(
                                replay, int((quality or {}).get("missed", 0) or 0),
                                rf_gap_ms if isinstance(rf_gap_ms, (int, float)) else None)
                        last_publish_time = last_playing_publish.get(packet.channel_id, 0.0)
                        if current_time - last_publish_time >= 1.0:
                            status_publisher.publish(channel_id=packet.channel_id, payload_dict={
                                "event": "channel_state",
                                "audio_status": "Replaying from start" if replay.ready else decoder.last_reason,
                                **({"secret_status":"Manual Key", "secret_key":manual_key} if is_secret and manual_key else {}),
                            })
                            last_playing_publish[packet.channel_id] = current_time
                        continue
                    if decoder.last_reason == "Data":
                        continue  # Data-channel silence must not attenuate the speech mix.
                    rf_gap_ms = (quality or {}).get("rf_gap_ms")
                    audio_output.note_arrival(packet.channel_id, int((quality or {}).get("missed", 0) or 0),
                                              rf_gap_ms if isinstance(rf_gap_ms, (int, float)) else None)
                    fill_chunks = _lost_frame_fill(decoder, quality, options, audio_output.fill_room(packet.channel_id))
                    pcm_out = decoder.upsample(pcm_8k, UPSAMPLE_FACTOR, options.get("hq_resampler", True))
                    if not options.get("voice_output", True):
                        continue
                    if not pcm_out:
                        debug_stats.empty_decodes += 1
                        continue
                    for chunk in fill_chunks:
                        # Lost bursts keep their 80 ms on the speaker, so the
                        # jitter buffer does not drain and stop to refill.
                        audio_output.enqueue(packet.channel_id, chunk)
                        debug_stats.filled_frames += 1

                    enqueue_result = audio_output.enqueue(packet.channel_id, pcm_out)
                    if enqueue_result is None:
                        continue
                    debug_stats.pcm_chunks += 1
                    debug_stats.pending_bytes = enqueue_result["pending_bytes"]
                    if debug_stats.pending_bytes > debug_stats.peak_pending_bytes:
                        debug_stats.peak_pending_bytes = debug_stats.pending_bytes
                    debug_stats.trim_events += enqueue_result["dropped_chunks"]
                    debug_stats.trim_bytes += enqueue_result["dropped_bytes"]

                    last_publish_time = last_playing_publish.get(packet.channel_id, 0.0)
                    if current_time - last_publish_time >= 1.0:
                        status_publisher.publish(
                            channel_id=packet.channel_id,
                            payload_dict={
                                "event": "channel_state",
                                "audio_status": decoder.last_reason,
                                **({"secret_status":"Manual Key", "secret_key":manual_key} if is_secret and manual_key else {}),
                            },
                        )
                        last_playing_publish[packet.channel_id] = current_time

            if radio_input is not None:
                for channel, pcm in radio_input.poll_monitors(RADIO_INPUT_TAIL_SECONDS):
                    # Keep radio audio continuous even between missing/batched RF packets.
                    # With native decoding on the radio remains a separate recording,
                    # never an overlapping or silently substituted speaker source.
                    if options.get("voice_output", True) and not ralcwi_decode_enabled(options):
                        audio_output.enqueue(channel, pcm, preview=True)
            for channel, pcm in ralcwi_synth.idle(current_time):
                converter = synth_upsamplers.get(channel)
                if converter is not None and options.get("voice_output", True):
                    audio_output.enqueue(channel, converter.upsample(pcm, UPSAMPLE_FACTOR,
                                         options.get("hq_resampler", True)), preview=True)
            for channel, pcm in ralcwi_decoder.idle(current_time):
                if options.get("voice_output", True) and not is_excluded_channel(options, channel):
                    audio_output.enqueue(channel, ralcwi_decoder.upsample(channel, pcm, options))
            for channel, pcm in tokuder_decoder.idle(current_time):
                if options.get("voice_output", True) and not is_excluded_channel(options, channel):
                    audio_output.enqueue(channel, tokuder_decoder.upsample(channel, pcm, options))
            for channel, pcm in ralcwi_preview.idle(current_time):
                converter = ralcwi_upsamplers.get(channel)
                if converter is not None and options.get("voice_output", True):
                    audio_output.enqueue(channel, converter.upsample(pcm, UPSAMPLE_FACTOR,
                                         options.get("hq_resampler", True)), preview=True)
            for channel, replay in secret_replays.items():
                if current_time - last_burst.get(channel, current_time) > 2:
                    replay.finish()
                    decoder = decoders.get(channel)
                    if decoder is not None:
                        decoder.close()
            for identity, replay in tuple(replay_sessions.items()):
                if replay.closed:
                    del replay_sessions[identity]
            if current_time >= next_playback_report_at:
                playing = audio_output.snapshot_playing()
                for channel_id in playing | previously_playing:
                    status_publisher.publish(channel_id=channel_id, payload_dict={
                        "event": "channel_state", "playback_active": channel_id in playing,
                    })
                previously_playing = playing
                next_playback_report_at = current_time + 0.2
            audio_output.write_health()
            next_debug_report_at = _maybe_publish_audio_metrics(
                status_publisher,
                audio_output,
                audio_debug,
                next_debug_report_at,
                current_time,
                decoders,
            )

    except KeyboardInterrupt:
        if not args.headless:
            sys.stdout.write("\n")
            print("Audio service stopped by user.")
    finally:
        record_worker.close()
        radio_switch.close()     # after the calls closed: their _radio.wav files are finished
        audio_output.close()
        ralcwi_decoder.forget()
        tokuder_decoder.close()
        for replay in (*secret_replays.values(), *replay_sessions.values()):
            replay.close()
        for decoder in decoders.values():
            decoder.close()
        status_publisher.close()
        voice_client.close()
        if secret_request_client is not None:
            secret_request_client.close()
        if secret_result_client is not None:
            secret_result_client.close()


if __name__ == "__main__":
    main()
