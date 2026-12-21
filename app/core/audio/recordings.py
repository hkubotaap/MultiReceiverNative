# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""SDR# compatible per-call T98RAW03/quality/WAV recordings."""
import csv
import argparse
from datetime import datetime
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_CEILING
import json
import math
import os
from pathlib import Path
import queue
import struct
import tempfile
import threading
import time
import traceback
import wave
import uuid
from core.audio.data_paths import resolve_data_dir, restore_data_dir
from core.crypto.secret_key import parse_secret_key, valid_secret_key
from core.audio.radio_reference import PROCESSED, RAW, RESPEAKER_KEY, frequency_matches
from core.protocol.voice_codec import (AMBE2, RALCWI, RAW_CODEC_OFFSET, RAW_CODEC_RALCWI, RAW_CODEC_TOKUDER, TOKUDER,
                                        voice_codec, trusted_voice_control)
from core.audio.call_boundary import ChangeConfirm, trusted_user_code
from core.audio.recording_writer import native_file, recording_wave
from core.audio.idle_sessions import IdleClock, IdleSessions, reference_expired


MAX_MIN_RECORDING_SECONDS = 3600.0


def maximum_recordings(value):
    if isinstance(value, bool):
        return 0
    try:
        return min(97, max(0, int(value)))
    except (TypeError, ValueError, OverflowError):
        return 0


def excluded_frequencies(value):
    """Normalize persisted excluded channel frequencies (Hz) to a sorted list."""
    if not isinstance(value, (list, tuple)):
        return []
    result = set()
    for item in value:
        if isinstance(item, bool):
            continue
        try:
            frequency = int(round(float(item)))
        except (TypeError, ValueError, OverflowError):
            continue
        if frequency > 0:
            result.add(frequency)
    return sorted(result)


DEFAULT_PRIORITY_DUCK_PERCENT = 25
DEFAULT_CRC_MIN_PERCENT = 85
DEFAULT_PLAYBACK_QUALITY_MIN_PERCENT = 85
DEFAULT_MIN_RECORDING_SECONDS = 1.0
DEFAULT_RECORD_CRC_MIN_PERCENT = 50
DEFAULT_MAX_RECORDINGS = 4
DEFAULT_MAX_PLAYBACK_CHANNELS = 2
# Live playback jitter buffer: voice bursts (80 ms each) queued per channel
# before its speech starts.
DEFAULT_PLAYBACK_BUFFER_FRAMES = 4
MAX_PLAYBACK_BUFFER_FRAMES = 16


def maximum_playback_channels(value):
    """Normalize the simultaneous-playback limit; 0 means no limit."""
    return maximum_recordings(value)


def playback_buffer_frames(value):
    """Normalize the live-playback prefill to 1..MAX_PLAYBACK_BUFFER_FRAMES bursts."""
    if isinstance(value, bool):
        return DEFAULT_PLAYBACK_BUFFER_FRAMES
    try:
        return min(MAX_PLAYBACK_BUFFER_FRAMES, max(1, int(value)))
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_PLAYBACK_BUFFER_FRAMES


def priority_duck_percent(value):
    """Normalize the level (%) of other channels while a priority channel talks."""
    if isinstance(value, bool):
        return DEFAULT_PRIORITY_DUCK_PERCENT
    try:
        return min(100, max(0, int(value)))
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_PRIORITY_DUCK_PERCENT


def channel_ids_for(options, name):
    """Channel ids whose configured frequency is listed in ``options[name]``."""
    wanted = options.get(name)
    if not wanted:
        return frozenset()
    return frozenset(int(ch) for ch, freq in options.get("frequencies", {}).items() if int(freq) in wanted)


def is_excluded_channel(options, channel_id):
    """True when the channel's configured frequency is excluded from playback and recording."""
    excluded = options.get("excluded_frequencies")
    if not excluded:
        return False
    frequency = options.get("frequencies", {}).get(str(channel_id))
    return frequency is not None and int(frequency) in excluded


def minimum_recording_seconds(value):
    """Normalize a persisted threshold; 0 disables the duration filter."""
    if isinstance(value, bool):
        return 0.0
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return 0.0
    return min(MAX_MIN_RECORDING_SECONDS, max(0.0, seconds)) if math.isfinite(seconds) else 0.0


def recording_crc_percent(value):
    """Normalize the per-call CRC success threshold; 0 disables the filter."""
    if isinstance(value, bool):
        return 0
    try:
        return min(100, max(0, int(value)))
    except (TypeError, ValueError, OverflowError):
        return 0


def default_data_dir(repo_root):
    return resolve_data_dir("data", repo_root)


def channel_frequencies(backend_args=()):
    from core.rf.backend_config import add_config_arguments, load_config
    parser = argparse.ArgumentParser(add_help=False)
    add_config_arguments(parser)
    args,_ = parser.parse_known_args(backend_args)
    config = load_config(args)
    n = config.channelizer.num_channels
    centre = config.sdr.center_freq + config.sdr.freq_offset
    from core.rf.channel_plan import channel_frequency_offsets
    offsets = channel_frequency_offsets(config.sdr.center_freq, config.channelizer.channel_spacing, n)
    return {str(i + 1): round(centre + offset) for i, offset in enumerate(offsets)}


SYNC_FIELDS = ("parityOK", "M", "crcOK", "errors", "csm", "age_ms", "lookback", "reserveAssumed", "combined")


def sync_entries(value):
    """The protocol's sync-burst notes as stored in the edu (known keys only)."""
    if not isinstance(value, list):
        return []
    return [{key: entry[key] for key in SYNC_FIELDS if key in entry}
            for entry in value[:8] if isinstance(entry, dict)]


class AudioSettings:
    def __init__(self, path=None, data_dir=None, repo_root=None):
        self.path = Path(path) if path else None
        self.repo_root = Path(repo_root) if repo_root is not None else Path(__file__).parents[2]
        self.values = {"speaker_agc": True, "noise_suppression": True,
                       "crc_concealment": True, "fill_lost_frames": True, "crc_min_percent": DEFAULT_CRC_MIN_PERCENT,
                       "playback_quality_min_percent": DEFAULT_PLAYBACK_QUALITY_MIN_PERCENT,
                       "hq_resampler": True,
                       "ambe_high_band_shelf": True,
                       "playback_engine": "auto", "ralcwi_playback_engine": "auto",
                       "playback_mode": "simultaneous",
                       "soft_voice_fec": True, "pitch_plc": True,
                       "flywheel_recovery": True, "secret_live_buffer": False,
                       "ai_denoise": False,
                       "ralcwi_pitch_preview": False, "ralcwi_synth": False, "ralcwi_decode": True,
                       "ralcwi_fec": True, "ralcwi_soft_fec": False, "ralcwi_short_conceal": True,
                       "ralcwi_model_path": "",
                       "radio_input": False, "radio_input_device": RESPEAKER_KEY, "radio_input_frequency": 0,
                       "radio_input_channel": RAW,
                       "rich_undefined_as_voice": False,
                       "voice_output": True, "recording": True, "record_frame_bits": False,
                       "min_recording_seconds": DEFAULT_MIN_RECORDING_SECONDS, "record_crc_min_percent": DEFAULT_RECORD_CRC_MIN_PERCENT,
                       "max_recordings": DEFAULT_MAX_RECORDINGS, "excluded_frequencies": frozenset(),
                       "solo_frequencies": frozenset(), "priority_frequencies": frozenset(),
                       "mute_frequencies": frozenset(),
                       "priority_duck_percent": DEFAULT_PRIORITY_DUCK_PERCENT,
                       "playback_buffer_frames": DEFAULT_PLAYBACK_BUFFER_FRAMES,
                       "max_playback_channels": DEFAULT_MAX_PLAYBACK_CHANNELS,
                       "speaker_device": "",
                       "volume": 1.0, "data_dir": str(resolve_data_dir(data_dir, self.repo_root))}
        self.next_check = 0.0
        self.keys = ({}, {}, {})

    def poll(self, now):
        if now < self.next_check:
            return self.values
        self.next_check = now + .5
        if self.path:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if data.get("playback_mode") in ("simultaneous", "sequential"):
                    self.values["playback_mode"] = data["playback_mode"]
                from core.audio.vocoders import engine_ids
                for name, kind in (("playback_engine", "ambe"), ("ralcwi_playback_engine", "ralcwi")):
                    if isinstance(data.get(name), str) and data[name] in engine_ids(kind):
                        self.values[name] = data[name]
                for name in ("speaker_agc", "noise_suppression", "crc_concealment", "fill_lost_frames",
                             "voice_output", "recording", "record_frame_bits", "hq_resampler",
                             "soft_voice_fec", "pitch_plc", "flywheel_recovery", "secret_live_buffer",
                             "rich_undefined_as_voice", "ambe_high_band_shelf", "ai_denoise", "ralcwi_pitch_preview",
                             "ralcwi_synth", "ralcwi_decode", "ralcwi_fec", "ralcwi_soft_fec", "ralcwi_short_conceal",
                             "radio_input"):
                    if isinstance(data.get(name), bool):
                        self.values[name] = data[name]
                from core.audio.listening_enhance import LISTEN_RANGES, clean_speed, clean_value
                for name in LISTEN_RANGES:
                    if name in data:
                        self.values[name] = clean_value(name, data[name])
                if "agc_speed" in data:
                    self.values["agc_speed"] = clean_speed(data["agc_speed"])
                if isinstance(data.get("ralcwi_model_path"), str):
                    self.values["ralcwi_model_path"] = data["ralcwi_model_path"]
                if isinstance(data.get("speaker_device"), str):
                    self.values["speaker_device"] = data["speaker_device"]
                if isinstance(data.get("radio_input_device"), str):
                    self.values["radio_input_device"] = data["radio_input_device"]
                if type(data.get("radio_input_frequency")) is int and data["radio_input_frequency"] >= 0:
                    self.values["radio_input_frequency"] = data["radio_input_frequency"]
                if data.get("radio_input_channel") in (RAW, PROCESSED):
                    self.values["radio_input_channel"] = data["radio_input_channel"]
                for name, lo, hi in (("volume",0,2),("crc_min_percent",0,100)):
                    if isinstance(data.get(name), (int,float)):
                        self.values[name] = min(hi, max(lo, data[name]))
                threshold = data.get("playback_quality_min_percent", data.get("crc_min_percent"))
                if type(threshold) in (int, float) and math.isfinite(threshold):
                    self.values["playback_quality_min_percent"] = min(100, max(0, threshold))
                minimum = data.get("min_recording_seconds")
                if "record_crc_min_percent" in data:
                    self.values["record_crc_min_percent"] = recording_crc_percent(data["record_crc_min_percent"])
                if "max_recordings" in data:
                    self.values["max_recordings"] = maximum_recordings(data["max_recordings"])
                for name in ("excluded_frequencies", "solo_frequencies", "priority_frequencies", "mute_frequencies"):
                    if name in data:
                        self.values[name] = frozenset(excluded_frequencies(data[name]))
                if "priority_duck_percent" in data:
                    self.values["priority_duck_percent"] = priority_duck_percent(data["priority_duck_percent"])
                if "max_playback_channels" in data:
                    self.values["max_playback_channels"] = maximum_playback_channels(data["max_playback_channels"])
                if "playback_buffer_frames" in data:
                    self.values["playback_buffer_frames"] = playback_buffer_frames(data["playback_buffer_frames"])
                if isinstance(minimum, (int, float)) and not isinstance(minimum, bool) and math.isfinite(minimum):
                    self.values["min_recording_seconds"] = minimum_recording_seconds(minimum)
                if isinstance(data.get("data_dir"), str) and data["data_dir"]:
                    self.values["data_dir"] = str(restore_data_dir(data["data_dir"], self.repo_root, data.get("data_dir_mode")))
                if isinstance(data.get("frequencies"), dict):
                    self.values["frequencies"] = data["frequencies"]
                if isinstance(data.get("channel_codecs"), dict):
                    self.values["channel_codecs"] = data["channel_codecs"]
            except (OSError, ValueError, TypeError):
                pass
        self.keys = load_keys(Path(self.values["data_dir"]) / "manual_keys.csv")
        return self.values

    def key_for(self, packet):
        csm = str((packet.quality or {}).get("csm", ""))
        quality = packet.quality or {}
        trusted = quality.get("crc_ok", True) and quality.get("parity_ok", True)
        # CRC-failed control bits are random and can select someone else's
        # manual key by user code. CSM/frequency mappings remain usable.
        user = quality.get("sacch", {}).get("UserCode") if trusted else None
        frequency = self.values.get("frequencies", {}).get(str(packet.channel_id), 0)
        by_csm, by_freq, by_user = self.keys
        return by_csm.get(csm, by_user.get(str(user), by_freq.get(str(frequency), 0)))


def load_keys(path):
    by_csm, by_freq, by_user = {}, {}, {}
    try:
        with open(path, encoding="utf-8-sig", newline="") as stream:
            for row in csv.reader(stream):
                if len(row) < 3:
                    continue
                try:
                    key = parse_secret_key(row[2])
                except ValueError:
                    continue
                if key <= 0:
                    continue
                csm, freq = row[0].strip(), row[1].strip()
                user = row[3].strip() if len(row) > 3 else ""
                if csm:
                    by_csm[csm] = key
                elif user:
                    by_user[user] = key
                elif freq:
                    by_freq[freq] = key
    except OSError:
        pass
    return by_csm, by_freq, by_user


def _retry_sharing(operation, *args, attempts=20, wait=.05):
    """Windows refuses to rename or remove a file another process has open (a viewer, a virus
    scanner, a tool polling .pending). Such a PermissionError is brief; it is not a disk failure,
    so retry for up to a second before treating it as one (2026-11-08: it stopped all recording)."""
    for attempt in range(attempts):
        try:
            return operation(*args)
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(wait)


class CallRecording(IdleClock):
    def __init__(self, data_dir, packet, frequency, now, min_duration_seconds=0.0, min_crc_percent=0,
                 record_frame_bits=False, ralcwi_audio=False, ralcwi_decode=False):
        date = datetime.fromtimestamp(now)
        day = date.strftime("%Y-%m-%d")
        base = date.strftime("%Y%m%d_%H%M%S_%f") + f"_ch{packet.channel_id:02d}_{frequency}_" + uuid.uuid4().hex[:12]
        self.voice_codec = voice_codec(packet.quality)
        self.user_code = None    # UC of the call (the first CRC-good control frame's)
        if self.voice_codec == RALCWI:
            base += "_ralcwi"
        elif self.voice_codec == TOKUDER:
            base += "_tokuder"
        root = Path(data_dir)
        seconds = minimum_recording_seconds(min_duration_seconds)
        self.minimum_samples = int((Decimal(str(seconds)) * 8000).to_integral_value(rounding=ROUND_CEILING))
        self.samples_written = 0
        self.min_crc_percent = recording_crc_percent(min_crc_percent)
        self.frames = self.crc_ok_frames = 0
        # Keep one policy for the entire call, even if settings change midway.
        self.record_frame_bits = record_frame_bits is True
        self._closed = False
        self.kept = False
        self.secret_session_id = None
        self.decryption_key = 0
        self.key_waited = False
        self.repair_options = {}
        self._created_paths = []
        # Filtered calls stay out of raw/rec/edu until they pass at close().
        self.pending_dir = root/".pending"/base if self.minimum_samples or self.min_crc_percent else None
        self.final_paths = (root/"raw"/day/(base+".t98raw"),
                            root/"edu"/day/(base+".jsonl"),
                            root/"rec"/day/(base+"_live.wav"))
        for kind in ("raw", "rec", "edu"):
            (root/kind/day).mkdir(parents=True, exist_ok=True)
        if self.pending_dir:
            self.pending_dir.mkdir(parents=True, exist_ok=False)
        paths = tuple(self.pending_dir/path.name for path in self.final_paths) if self.pending_dir else self.final_paths
        self.raw = self.edu = self.wav = None
        self._ralcwi_synth = None
        self._ralcwi_synth_error = None
        self._ralcwi_decoder = None
        self.path, self.edu_path, self.wav_path = paths
        self._first_row = True   # the first edu row always has "sync" (also empty): marks the format
        # For the monitor/sync_<day>.jsonl summary written when the call is kept.
        self._summary_root, self._started, self._frequency = root, now, frequency
        self._sync_first, self._sync_later = [], []
        self.header = bytearray(struct.pack("<8sqqII16sB3x", b"T98RAW03", int(frequency), int(now*1000), 4, 9, b"", 0))
        if self.voice_codec == RALCWI:
            self.header[RAW_CODEC_OFFSET] = RAW_CODEC_RALCWI
        elif self.voice_codec == TOKUDER:
            self.header[RAW_CODEC_OFFSET] = RAW_CODEC_TOKUDER
        try:
            self.raw = open(self.path, "xb")
            self._created_paths.append(self.path)
            self.raw = native_file(self.raw)
            self.raw.write(self.header)
            self.edu = open(self.edu_path, "x", encoding="utf-8")
            self._created_paths.append(self.edu_path)
            self.edu = native_file(self.edu, text=True)
            # Exclusive creation prevents accidental replacement of an earlier call.
            # RALCWI calls get a WAV only with the test synthesis on (its audio, not a decoded voice).
            if self.voice_codec == RALCWI and ralcwi_decode is True:
                from core.audio.voice_playback import VoicePlayback
                self._ralcwi_decoder = VoicePlayback()
            elif self.voice_codec == RALCWI and ralcwi_audio is True:
                try:
                    from core.audio.ralcwi_synth import CallSynth
                    # Independent from live playback: idle flushes must not remove
                    # packets from the recording or leave its final 80ms unwritten.
                    self._ralcwi_synth = CallSynth()
                except (ImportError, OSError, ValueError) as exc:
                    self._ralcwi_synth_error = str(exc)
            if self.voice_codec in (AMBE2, TOKUDER) or self._ralcwi_synth is not None or self._ralcwi_decoder is not None:
                self.wav_file = open(self.wav_path, "xb")
                self._created_paths.append(self.wav_path)
                self.wav_file = native_file(self.wav_file)
                self.wav = recording_wave(self.wav_file)
                self.wav.setnchannels(1)
                self.wav.setsampwidth(2)
                self.wav.setframerate(8000)
        except Exception:
            self.close(discard=True)
            raise
        self.last_at = now
        self.data_dir = Path(data_dir)
        self.frequency = frequency
        # 無線機の受信音 (core/audio/radio_reference.py): (RadioInput, its saved file) or None.
        self.radio = None

    def write(self, packet, pcm, now, *, key=0, session_id=None, options=None, control_confirmed=True):
        """control_confirmed=False: this burst's call state / UC differ from the call's and are not
        confirmed yet (core.audio.call_boundary): its audio is kept, its control fields are not taken."""
        if packet.payload_format != 1 or len(packet.payload) != 36:
            return
        q = packet.quality or {}
        lost = 0
        if self.voice_codec == RALCWI:
            missed = q.get("missed", 0)
            lost = min(missed, 25) if self.frames and type(missed) is int and missed > 0 else 0
            if self._ralcwi_decoder is not None:
                native_options = {**(options or {}), 'ralcwi_decode': True, 'speaker_agc': False, 'fill_lost_frames': True}
                pcm, _ = self._ralcwi_decoder.decode(packet, options=native_options)
                q = {**q, 'playback': {'actions': self._ralcwi_decoder.recording_actions,
                                     'reason': self._ralcwi_decoder.last_reason, 'scope': 'packet_model',
                                     'source': 'ralcwi_decoder', 'decoder': self._ralcwi_decoder.ralcwi_metadata}}
            elif self._ralcwi_synth is not None:
                pcm = self._ralcwi_synth.feed(packet.payload, lost)
            # No per-subframe synthesis actions are available. Never describe the
            # radio's independently captured WAV as muted by the software decoder.
            if self._ralcwi_decoder is None:
                q = {**q, "playback": {**(q.get("playback") or {}), "actions": [],
                                  "scope": "saved_pcm",
                                  "source": "ralcwi_synth" if self._ralcwi_synth is not None else "none",
                                  **({"error": self._ralcwi_synth_error} if self._ralcwi_synth_error else {})}}
        if session_id is not None:
            self.secret_session_id = session_id
        if key and valid_secret_key(key):
            self.decryption_key = key
        if not self.frames and options is not None:
            self.repair_options = dict(options)
        playback = q.get("playback")
        self.key_waited |= (isinstance(playback, dict)
                            and playback.get("reason") in ("Key required", "Call state pending"))
        csm = str(q.get("csm", "")).encode("utf-8")[:15]
        if csm:
            self.header[32:48] = csm.ljust(16, b"\0")
        if trusted_voice_control(q) and control_confirmed:
            self.header[48] = 2 if packet.call_stat == 1 else 1
            if self.user_code is None:
                self.user_code = trusted_user_code(q, True)
        from core.audio.recording_writer import write_raw_burst
        write_raw_burst(self.raw, self.header, packet.payload)
        sacch = q.get("sacch",{})
        # "missed": frames of this channel lost just before this one (per-channel
        # symbol clock). "seq" is a counter shared by all channels, so its jumps
        # also count other channels' frames and cannot show losses.
        self.edu.write(json.dumps({"type":"frame", "F":1, "seq":packet.sequence,
                                  "missed":int(q.get("missed", 0) or 0),
                                  "rich":{"F":1, "parityOK":q.get("parity_ok", True), "M":q.get("mode",3)},
                                  "sacch":{"crcOK":q.get("crc_ok",True), "userCode":sacch.get("UserCode"),
                                           "makerCode":sacch.get("MakerCode"), "callStat":sacch.get("CallStat"),
                                           **({"msgType":sacch["MsgType"]} if "MsgType" in sacch else {})},
                                  **({"codec": self.voice_codec, "polarity_inverted": bool(q.get("polarity_inverted"))}
                                     if self.voice_codec != AMBE2 else {}),
                                  # Full frames for the debugger, including the
                                  # fields absent from the raw audio recording.
                                  **{key:q[key] for key in ("frame_rx_hex", "frame_dw_hex")
                                     if self.record_frame_bits and isinstance(q.get(key), str) and len(q[key]) == 96
                                     and all(c in "0123456789abcdefABCDEF" for c in q[key])},
                                  # For re-rendering with options in the listening tool:
                                  # soft-decision blocks, and flywheel-recovered frames.
                                  **({"soft_fec":q["soft_fec"]} if q.get("soft_fec") else {}),
                                  **({"soft_bits":q["soft_bits"]} if isinstance(q.get("soft_bits"), str)
                                     and len(q["soft_bits"]) == 576 else {}),
                                  # Sync bursts (PICH: CSM) received just before this frame.
                                  **({"sync":self._note_sync(sync_entries(q.get("sync")))}
                                     if self._first_row or sync_entries(q.get("sync")) else {}),
                                  **({"playback":q["playback"]} if isinstance(q.get("playback"), dict) else {}),
                                  **({"recovered":True} if q.get("recovered") else {})},
                                 ensure_ascii=False)+"\n")
        self._first_row = False
        self.edu.flush()
        if self.wav is not None:
            self.wav.writeframes(pcm.astype("<i2").tobytes())
            self.wav_file.flush()  # valid header even if Windows terminates the process
        self.samples_written += (1 + lost) * 640 if self.voice_codec == RALCWI else len(pcm)
        if self.radio is not None:
            self.radio[1].note_burst(self.frames, q.get("rf_ns"))
        self.frames += 1
        self.crc_ok_frames += bool(q.get("crc_ok", True))
        self.last_at = now

    def _note_sync(self, entries):
        (self._sync_first if self._first_row else self._sync_later).extend(entries)
        return entries

    def _write_sync_summary(self):
        """One line per kept recording for the usage monitor's 通話の頭 tab."""
        from core.analysis import sync_bursts
        csm = bytes(self.header[32:48]).rstrip(b"\0").decode("utf-8", "replace")
        try:
            sync_bursts.append(self._summary_root, sync_bursts.summary_record(
                self._started, self._frequency, csm, self._sync_first, self._sync_later,
                self.samples_written / 8000))
        except OSError:
            pass   # the recording itself is fine; only the statistics line is missing

    def close(self, discard=False):
        if self._closed:
            return
        self._closed = True
        try:
            if self.wav is not None and self._ralcwi_synth is not None and not discard:
                self.wav.writeframes(self._ralcwi_synth.finish().astype("<i2").tobytes())
            if self.wav is not None and self._ralcwi_decoder is not None and not discard:
                self.wav.writeframes(self._ralcwi_decoder.finish_ralcwi({'speaker_agc': False}).astype('<i2').tobytes())
        finally:
            for stream in (self.wav, getattr(self,"wav_file",None), self.edu, self.raw):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
        from core.audio.recording_lifecycle import keep_recording, finalize_recording
        kept = keep_recording(self, discard)
        self.kept = kept
        if not finalize_recording(self, kept):
            if not kept:
                # Only remove files exclusively created by this recording instance.
                for path in self._created_paths:
                    path.unlink(missing_ok=True)
            elif self.pending_dir:
                # Windows requires closing the writers before publishing the files.
                # Short or low-CRC calls never appear in the raw/rec/edu library.
                for source, destination in zip((self.path, self.edu_path, self.wav_path), self.final_paths):
                    if source in self._created_paths:
                        _retry_sharing(source.rename, destination)
                self.path, self.edu_path, self.wav_path = self.final_paths
            if self.pending_dir:
                _retry_sharing(self.pending_dir.rmdir)
        if kept and not self._first_row:
            self._write_sync_summary()


@dataclass(frozen=True)
class _RecordingKeyNotice:
    channel_id: int
    session_id: int
    key: int


# Unexpected recorder exceptions (the call is closed and recording continues), with tracebacks.
RECORDER_ERROR_LOG = Path(tempfile.gettempdir()) / "std-t98-recorder-errors.log"


class RecordingWorker:
    """Keep file I/O off the decoder thread; report disk errors without killing audio."""
    def __init__(self, error_callback=None, *, repair_function=None, native_queue=False, native_control=True, native_repair_wait=True, native_idle=True):
        from core.audio.task_queue import task_queue
        self.queue = task_queue(1000) if native_queue else queue.Queue(maxsize=1000)
        self.error_callback = error_callback or (lambda message: None)
        from core.audio.recording_repair import RecordingRepairWorker
        self.repairs = RecordingRepairWorker(self.error_callback, repair_function)
        from core.audio.repair_wait import RepairWait
        self.pending_repairs = RepairWait(native=native_repair_wait)
        self.sessions = IdleSessions(native=native_idle)
        from core.audio.recording_control import RecordingControl
        self.control = RecordingControl() if native_control else None
        self.changes = ChangeConfirm()   # 確認中の秘話／平文・コーデック・UC の変化(ch ごと)
        self.rejected_calls = {}
        self.skipped_calls = 0
        self.error = None
        self.radio_input = None   # set by the audio service while 無線機の受信音 is on
        self.thread = threading.Thread(target=self._run, name="voice-recorder", daemon=True)
        self.thread.start()

    def submit(self, packet, pcm, options, now, playback=None, *, key=0, session_id=None):
        if self.error:
            return
        if playback is not None:
            # Snapshot the decoder's event list before it handles the next burst.
            packet = replace(packet, quality={**(packet.quality or {}), "playback": {
                "actions": list(playback.get("actions", [])), "reason": playback.get("reason", ""),
                "scope": "saved_pcm"}})
        try:
            self.queue.put_nowait((packet, pcm.copy(), dict(options), now, key, session_id))
        except queue.Full:
            self.error = "録音キューが満杯です。保存先の速度を確認してください。"
            self.error_callback(self.error)

    def note_key(self, channel_id, session_id, key):
        """A result belongs only to this secret session, including after its last burst."""
        if self.error or not key or not valid_secret_key(key):
            return
        try:
            self.queue.put_nowait(_RecordingKeyNotice(channel_id, session_id, key))
        except queue.Full:
            self.error_callback("録音の鍵通知を保存できません。録音キューが満杯です。")

    def _note_key(self, notice):
        current = self.sessions.get(notice.channel_id)
        if current is not None and current.secret_session_id == notice.session_id:
            current.decryption_key = notice.key
        for _closed_at, recording in self.pending_repairs.pop((notice.channel_id, notice.session_id), []):
            recording.decryption_key = notice.key
            self.repairs.submit(recording)

    def _close_recording(self, channel, recording, discard=False):
        recording.close(discard=discard)
        if recording.radio is not None:
            source, saved = recording.radio
            source.end(saved, keep=recording.kept)
        from core.audio.repair_publish import repair_route
        route=repair_route(recording)
        if route==1:
            self.repairs.submit(recording)
        elif route==2:
            identity=(channel,recording.secret_session_id)
            self.pending_repairs.add(identity,time.monotonic(),recording)

    def _attach_radio(self, channel, recording, options):
        """Save the radio's audio with a RALCWI call on its frequency (one call at a time)."""
        source = self.radio_input
        if (source is None or recording.voice_codec != RALCWI or not frequency_matches(options, channel)
                or any(r.radio is not None for r in self.sessions.values())):
            return
        raw = recording.final_paths[0]
        path = recording.final_paths[2].with_name(raw.stem + "_radio.wav")
        try:
            recording.radio = (source, source.begin(path, {"raw": raw.name, "channel_id": channel,
                                                           "frequency_hz": recording.frequency}))
        except (OSError, ValueError) as exc:
            self.error_callback(f"無線機の受信音を保存できません: {exc}")

    def _expire_pending_repairs(self):
        self.pending_repairs.expire(time.monotonic() - 120, 256)

    def _expire_sessions(self,now):
        expired=(self.sessions.expired(now) if isinstance(self.sessions,IdleSessions)
                 else reference_expired(self.sessions,now))
        for channel,session in expired:
            del self.sessions[channel]
            self._safe_close(channel,session)

    def _close_sessions(self):
        for channel, session in self.sessions.items():
            self._safe_close(channel, session, discard=bool(self.error) and session.pending_dir is not None)
        self.sessions.clear()

    def _unexpected(self, where, channel=None):
        """A programming error in one call's handling must not end recording for every later call.

        2026-11-08: an exception other than OSError/ValueError ended this thread twice; the calls in
        progress stayed in .pending and nothing was recorded until the receiver was restarted.
        """
        detail = traceback.format_exc()
        try:
            with RECORDER_ERROR_LOG.open("a", encoding="utf-8") as stream:
                stream.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {where} channel={channel}\n{detail}\n")
        except OSError:
            pass
        self.error_callback(f"録音中にエラーが起きたため、この通話の録音を閉じました（録音は続けます）: "
                            f"{detail.strip().splitlines()[-1]}")

    def _safe_close(self, channel, recording, discard=False):
        try:
            self._close_recording(channel, recording, discard=discard)
        except (OSError, ValueError):
            raise
        except Exception:
            self._unexpected("close", channel)

    def _run(self):
        try:
            while True:
                try:
                    item = self.queue.get(timeout=.2)
                except queue.Empty:
                    item = ()
                if item is None:
                    break
                if self.error:
                    self._close_sessions()
                    continue
                self._expire_pending_repairs()
                if isinstance(item, _RecordingKeyNotice):
                    self._note_key(item)
                    item = ()
                if item:
                    try:
                        self._handle(item)
                    except (OSError, ValueError):
                        raise
                    except Exception:
                        channel = item[0].channel_id
                        self._unexpected("packet", channel)
                        broken = self.sessions.pop(channel, None)
                        if broken is not None:
                            self._safe_close(channel, broken)
                self._expire_sessions(time.time())
        except (OSError, ValueError) as exc:
            self.error = f"音声録音を停止しました: {exc}"
            self.error_callback(self.error)
        finally:
            self._close_sessions()

    def _handle(self, item):
        """One queued burst: open, switch or reject this channel's recording, then write it."""
        packet, pcm, options, now, key, session_id = item
        if not options.get("recording", True):
            self._close_sessions()
        elif packet.payload_format == 1 and len(packet.payload) == 36:
            # Free ended slots before deciding whether this call can
            # start. Rejected calls remain rejected until their own
            # boundary, instead of starting halfway through a call.
            self._expire_sessions(now)
            previous = self.sessions.get(packet.channel_id)
            frequency = options.get("frequencies",{}).get(str(packet.channel_id),0)
            quality = packet.quality or {}
            channel = packet.channel_id
            if self.control is not None:
                limit=options.get("max_recordings",0)
                if type(limit) is not int or not 0<=limit<=97:limit=maximum_recordings(limit)
                action=self.control.decide(self,packet,options,now,previous,frequency,quality,
                    limit,session_id)
                if action is not None:
                    self._apply_control(action,item,previous,frequency)
                    return
            trusted = trusted_voice_control(quality)
            # 秘話／平文・コーデック・UC の変化は、続けて 2 回観測してから区切る(1 フレームの誤読で
            # 1 つの送信が 2 つの録音に分かれていた: core/audio/call_boundary.py)。
            codec_changed = previous is not None and self.changes.observe(
                (channel, "codec"), previous.voice_codec, voice_codec(quality))
            user = trusted_user_code(quality, trusted)
            user_changed = previous is not None and self.changes.observe((channel, "uc"), previous.user_code, user)
            csm = str(quality.get("csm", "")).encode("utf-8")[:15]
            station_changed = previous and csm and previous.header[32:48].rstrip(b"\0") not in (b"", csm)
            flag = 2 if packet.call_stat == 1 else 1
            identity = (csm, flag if trusted else None)
            rejected = self.rejected_calls.get(packet.channel_id)
            if rejected and now - rejected[0] <= 2 and (not csm or not rejected[1][0] or csm == rejected[1][0]) and (identity[1] is None or rejected[1][1] is None or identity[1] == rejected[1][1]):
                self.rejected_calls[packet.channel_id] = (now, identity)
                return
            self.rejected_calls.pop(packet.channel_id, None)
            mode_changed = previous is not None and self.changes.observe(
                (channel, "mode"), previous.header[48] or None, flag if trusted else None)
            session_changed = (previous and previous.header[48] != 0 and session_id is not None
                               and previous.secret_session_id not in (None, session_id))
            if previous and (now-previous.last_at > 2 or station_changed or mode_changed or codec_changed or
                             user_changed or session_changed or
                             previous.data_dir != Path(options["data_dir"]) or previous.frequency != frequency):
                del self.sessions[packet.channel_id]
                self._safe_close(packet.channel_id, previous)
                self.changes.reset(channel)
            if packet.channel_id not in self.sessions:
                limit = maximum_recordings(options.get("max_recordings", 0))
                if limit and len(self.sessions) >= limit:
                    self.rejected_calls[packet.channel_id] = (now, identity)
                    self.skipped_calls += 1
                    return
                freq = options.get("frequencies",{}).get(str(packet.channel_id),0)
                self.sessions[packet.channel_id] = CallRecording(
                    options["data_dir"], packet, freq, now, options.get("min_recording_seconds", 0.0),
                    options.get("record_crc_min_percent", 0),
                    record_frame_bits=options.get("record_frame_bits", False),
                    ralcwi_audio=options.get("ralcwi_synth", False),
                    ralcwi_decode=options.get("ralcwi_decode", True))
                self._attach_radio(packet.channel_id, self.sessions[packet.channel_id], options)
            confirmed = not (self.changes.deviating((channel, "mode")) or self.changes.deviating((channel, "uc")))
            self.sessions[packet.channel_id].write(packet, pcm, now, key=key, session_id=session_id,
                                                 options=options, control_confirmed=confirmed)

    def _apply_control(self,action,item,previous,frequency):
        from core.audio.recording_control import REJECT,CLOSE,OPEN,CONFIRMED,SKIPPED
        packet,pcm,options,now,key,session_id=item
        channel=packet.channel_id
        if action&CLOSE:
            del self.sessions[channel]
            self._safe_close(channel,previous)
        if action&SKIPPED:self.skipped_calls+=1
        if action&REJECT:return
        if action&OPEN:
            self.sessions[channel]=CallRecording(options["data_dir"],packet,frequency,now,
                options.get("min_recording_seconds",0.0),options.get("record_crc_min_percent",0),
                record_frame_bits=options.get("record_frame_bits",False),
                ralcwi_audio=options.get("ralcwi_synth",False),ralcwi_decode=options.get("ralcwi_decode",True))
            self._attach_radio(channel,self.sessions[channel],options)
        self.sessions[channel].write(packet,pcm,now,key=key,session_id=session_id,
            options=options,control_confirmed=bool(action&CONFIRMED))

    def close(self):
        if self.thread.is_alive():
            try:
                self.queue.put(None, timeout=1)
            except queue.Full:
                self.error_callback("録音終了を待っています。保存先の応答がありません。")
            self.thread.join(timeout=5)
        if not self.thread.is_alive():
            self.repairs.close()
