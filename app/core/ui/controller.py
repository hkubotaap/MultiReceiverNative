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
"""Qt-free receiver controller. Owns only the stack it explicitly starts.

Socket workers never run SDR operations. A single owner loop serializes all
start/stop/control requests, while slow clients receive coalesced display data.
"""
import io
import json
import math
import os
from pathlib import Path
import queue
import secrets
import socket
import struct
import threading
import time

from core.audio.channel_roles import ROLE_ACTIONS, ROLE_KEYS
from core.ui.audio_settings import AudioSettingsFile, VOLUME_RANGE
from core.ui.process_status import process_chip
from core.pipeline import stream_recorder   # opt-in recording of the traffic (STD_T98_STREAM_RECORD)
from core.ui import watch_logic   # the watching and settings logic in C (native_ui/src/watch_logic.c, settings_logic.c)
from core.ui.sleep_prevention import SleepInhibitor
from core.ui.replay import (HEADER, META3, CELL, DETAIL, STAMP, MAGIC, Channel, Cell, Frame,
                            _text, _validate_cell, frame_from_aggregator)

# Main-window view options kept in the original QSettings keys: name -> (default, allowed values).
# View options the native window keeps: default and allowed values (a float option: its (min, max) range).
VIEW_PREFERENCES = {'detail_cards_open': (False, (False, True)), 'cards_view': ('list', ('list', 'tiles')),
                    'card_zoom': (1.0, (0.1, 1.2))}
def _audio_schema():
    """Labels, tooltips and ranges of the 音声・録音設定 window, sent once per status."""
    from core.audio.channel_roles import CHANNEL_ROLES
    from core.ui import audio_options as options
    return dict(checks=[[name, label, options.CHECK_TIPS.get(name, '')] for name, label in options.CHECKS],
                fields=[field._asdict() for field in options.FIELDS],
                notify_desktop=list(options.NOTIFY_DESKTOP), notify_sound=list(options.NOTIFY_SOUND),
                notify_sounds=list(options.NOTIFY_SOUNDS), notify_categories=[list(c) for c in options.NOTIFY_CATEGORIES],
                notify_inherit=options.NOTIFY_INHERIT_LABEL,
                notify_csms=list(options.NOTIFY_CSMS), notify_user_codes=list(options.NOTIFY_USER_CODES),
                health_stall=list(options.HEALTH_STALL), channel_table_tip=options.CHANNEL_TABLE_TIP,
                folder_tip=options.FOLDER_TIP, frame_analysis_tip=options.FRAME_ANALYSIS_TIP,
                roles=[[role, title, options.ROLE_TIPS[role]] for role, title, _ in CHANNEL_ROLES])


AUDIO_SCHEMA = _audio_schema()
# App-wide receive options of the settings panel (main_window.py keys); they apply from the next start
# except the soft auto gain ones, which also go live (set_auto_gain_options).
OPTION_PREFERENCES = {'call_hold': 'gain/call_hold', 'gain_max': 'gain/max_db', 'weak_demod': 'demod/weak',
                      'dual_demod': 'demod/dual'}
GAIN_MAX_RANGE = (0, 100)
NOTICE_KEEP = 20            # notices kept in the status; the window shows each id once
AUDIO_RELOAD_SEC = 2.0
PERF_INTERVAL_SEC = 1.0     # 処理状況モニタ: one measurement (and one status) per second while it is on
PERF_LOG_LINES = 200        # stall / audio-dropout lines kept in the status
USAGE_ROWS = 500            # finished calls sent to an open 利用監視 window (newest first, after its filter)
USAGE_REFRESH_SEC = 1.0     # an open window's live call times advance once a second
USAGE_FILTERS = ('all', 'alerts', 'OK', 'VIOLATION', 'UNREGISTERED', 'UNVERIFIED', 'NO_CSM')
USAGE_TABS = ('calls', 'congestion', 'rules', 'quality', 'sync')
QUALITY_METRICS = ('loss', 'fec', 'valid', 'crc')
QUALITY_REFRESH_SEC = 5.0   # 受信品質 / 通話の頭 re-read the day logs this often while visible
RULES_REFRESH_SEC = 5.0     # the 許可設定 tab's call counts / last calls change slowly
RULE_FIELDS = 6             # CSM, UC, 秘話番号, ch, 秘話, 備考 (+ registered date or None)
CONGESTION_RANGES = (15, 60, 360, 1440)        # usage_monitor_window.WINDOWS, minutes
CONGESTION_SORTS = ('average', 'now', 'channel')
CONGESTION_BINS = 180       # minute strip columns sent per channel (a 24 h view is averaged into these)
CONGESTION_REFRESH_SEC = 2.0      # re-read audio_settings.json (the Qt dialog may share it) for the notify rules
STALLED_MESSAGE = 'RF受信処理から応答がありません（プロセスは動作中）。受信を停止して開始し直してください。'
MOCK_PROCESSES = tuple(dict(name=name, label=label, state='RUNNING', tone='running', text='', detail='',
                            pid=None, script='', silent=0.)
                       for name, label in (('backend', 'RF'), ('protocol', 'プロトコル'), ('audio', '音声')))

MAX_PACKET = 2 * 1024 * 1024


_DISPLAY_CODEC = []
_META_CACHE = []    # [(channels tuple, its META3 records)]: frozen Channels in a tuple never change


def _display_codec():
    """The cell records in C (native_ui/src/display_codec_py.c), or None (then the Python packing)."""
    if not _DISPLAY_CODEC:
        try:
            from core.native_settings import load_installed
            codec = load_installed('display_codec.json', '_display_codec', 'T98_DISPLAY_REFERENCE')
        except (ImportError, OSError, ValueError):
            codec = None
        _DISPLAY_CODEC.append(codec if codec is not None and hasattr(codec, 'encode_cells') else None)
    return _DISPLAY_CODEC[0]


def _channel_records(channels):
    """The validated META3 records of the channels (remembered for the same tuple of frozen Channels)."""
    if _META_CACHE and _META_CACHE[0][0] is channels:
        return _META_CACHE[0][1]
    if len({c.slot for c in channels}) != len(channels) or any(
        not 1 <= c.slot <= 65535 or not 1 <= c.number <= 65535 or not math.isfinite(c.frequency) or c.frequency <= 0 for c in channels
    ):
        raise ValueError('Invalid channel metadata')
    records = b''.join(META3.pack(c.slot, c.number, _text(c.group, 32), c.frequency) for c in channels)
    if type(channels) is tuple and all(type(c) is Channel for c in channels):
        _META_CACHE[:] = [(channels, records)]
    return records


def encode_snapshot(channels, frame, center, rate):
    """One v3 display trace in memory; identical to write_trace(version=3)."""
    import numpy as np
    db = np.asarray(frame.spectrum, dtype='<f4')
    if not 1 <= len(channels) <= 512 or len(frame.cells) != len(channels) or not 16 <= len(db) <= 65536:
        raise ValueError('Invalid snapshot dimensions')
    if not np.all(np.isfinite(db)) or not math.isfinite(frame.seconds) or frame.seconds < 0:
        raise ValueError('Invalid snapshot values')
    if db.ndim != 1 or not all(math.isfinite(v) and v > 0 for v in (center, rate)):
        raise ValueError('Invalid snapshot metadata')
    records = _channel_records(channels)
    result = io.BytesIO()
    result.write(HEADER.pack(MAGIC, 3, len(channels), len(db), 1, 0, center, rate))
    result.write(records)
    result.write(STAMP.pack(frame.seconds))
    codec = _display_codec()
    cells = codec.encode_cells(frame.cells) if codec is not None else NotImplemented
    if cells is not NotImplemented:     # the same bytes; anything unusual is the Python code's below
        result.write(cells)
        result.write(db.tobytes())
        return result.getvalue()
    for c in frame.cells:
        _validate_cell(c)
        result.write(CELL.pack(c.receiving, c.playing, c.mode, c.encrypted, c.crc, c.user, c.maker, _text(c.csm, 16)))
        d = c.details
        result.write(DETAIL.pack(d is not None, d.age if d else 0.,
                                 *(_text(getattr(d, name) if d else '', 256) for name in ('protocol', 'audio', 'secret', 'sacch'))))
    result.write(db.tobytes())
    return result.getvalue()


# アイパターン view preferences (QSettings eye/...): default, type, low (or choices), high.
EYE_KEEP_CHOICES = (("1分", 60), ("5分", 300), ("30分", 1800), ("消さない", 0))
EYE_PREFERENCES = {'only_calls': (True, bool, None, None), 'include_idle': (False, bool, None, None),
                   'persistence': (60, int, 0, 90), 'tile_size': ('M', str, ('S', 'M', 'L'), None), 'tile_width': (0, int, 80, 640),
                   'keep_seconds': (300, int, 0, 1800)}


class _NoDevices:
    """Stands in for sounddevice when PortAudio is missing: no inputs or outputs."""
    @staticmethod
    def query_devices():
        return []


def packet(kind, payload):
    body = bytes([kind]) + payload
    if not 1 <= len(body) <= MAX_PACKET:
        raise ValueError('Invalid controller packet size')
    return struct.pack('<I', len(body)) + body


def receive(sock, stop=None):
    def exact(size):
        data = bytearray()
        while len(data) < size:
            try:
                block = sock.recv(size-len(data))
            except socket.timeout:
                if stop is None:
                    raise
                if stop.is_set():
                    raise EOFError()
                continue
            if not block:
                raise EOFError()
            data.extend(block)
        return bytes(data)
    size = struct.unpack('<I', exact(4))[0]
    if not 1 <= size <= MAX_PACKET:
        raise ValueError('Invalid controller packet size')
    body = exact(size)
    return body[0], body[1:]


def shutdown_controller(session, timeout=3):
    """Half-close and drain so Windows does not reset unread status packets."""
    with socket.create_connection(('127.0.0.1', session['port']), timeout=timeout) as client:
        client.sendall(packet(1, json.dumps(dict(token=session['token'])).encode()))
        client.sendall(packet(1, b'{"action":"shutdown"}'))
        client.shutdown(socket.SHUT_WR)
        while client.recv(65536):
            pass


DISTRIBUTION_ROOT = Path(__file__).resolve().parents[3]
SETTINGS_PATH = DISTRIBUTION_ROOT / 'config' / 'settings.json'
# Settings that hold a file path: kept relative to the distribution when they lie inside it, so the folder can move.
PATH_PREFERENCES = ('profile_path',)


class Preferences:
    """The receiver's settings in config/settings.json (the keys of the old QSettings registry entries).

    Values are stored as text, as the registry did ("true"/"false" for booleans), so every reader that
    parsed the registry strings keeps working.
    """
    def __init__(self, memory=False, path=None):
        self.memory = memory
        self.path = Path(path) if path is not None else SETTINGS_PATH
        self.lock = threading.Lock()
        self.values = {} if memory else self._load()

    def _load(self):
        from core import settings_files
        return settings_files.read_object(self.path)

    def get(self, name, default=None):
        with self.lock:
            value = self.values.get(name, default)
        if name in PATH_PREFERENCES and isinstance(value, str) and value and not Path(value).is_absolute():
            value = str(DISTRIBUTION_ROOT / value)
        return value

    def set(self, name, value):
        if self.memory:
            with self.lock:
                self.values[name] = value
            return
        text = str(value).lower() if isinstance(value, bool) else str(value)
        if name in PATH_PREFERENCES and text:
            try:
                text = Path(text).resolve().relative_to(DISTRIBUTION_ROOT).as_posix()
            except ValueError:
                pass   # a file chosen outside the distribution stays absolute
        from core import settings_files
        with self.lock:
            self.values[name] = text
            data = settings_files.dumps(self.values, indent=1, sort_keys=True, crlf=settings_files.CRLF)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # A reader may hold the file for a moment on Windows: the replace is retried (in C).
            settings_files.save(self.path, self.path.with_suffix('.tmp'), data,
                                policy=settings_files.RETRY_REPLACE_DENIED, attempts=25, delay=.02)


class Controller:
    def __init__(self, app_root, *, mock=False, preferences=None, profile_directory=None, factory=None, holder_check=None,
                 audio=None, sleep_inhibitor=None):
        self.app_root = Path(app_root)
        self.mock = mock
        self.preferences = preferences or Preferences(memory=mock)
        self.sleep_inhibitor = sleep_inhibitor if sleep_inhibitor is not None else SleepInhibitor(supported=os.name == 'nt' and not mock)
        # Memory preferences (mock, tests) must not touch the user's audio_settings.json either.
        self.audio = audio or AudioSettingsFile(self.app_root, self.preferences, memory=self.preferences.memory)
        self._vocoder_catalog = None
        self.processes = ()
        self.message = 'Stopped.'
        self._stalled = False
        from app.band_patrol import BandPatrol
        native = watch_logic.available()
        self.patrol = watch_logic.NativeBandPatrol() if native else BandPatrol()
        self.session_config = None   # backend config the running stack was started with
        self._receiving = False      # any channel receiving in the last sample (patrol hold)
        self.profile_directory = profile_directory
        self.factory = factory
        self.holder_check = holder_check
        self.commands = queue.Queue(maxsize=64)
        self.lock = threading.Lock()
        self.closed = threading.Event()
        self.token = secrets.token_urlsafe(32)
        self.state = 'stopped'
        self.error = ''
        self.follower_inbox = self.follower_calls = None   # set by native_controller.py --follower: packets in (deque), calls out (queue)
        self.serial_ack = 0   # the newest request serial this owner handled (a native controller relaying requests reads it back)
        self.supervisor = None
        self.status_sequence = self.snapshot_sequence = 0
        self.status_bytes = self.snapshot_bytes = b''
        self.eye_sequence, self.eye_bytes = 0, b''   # アイパターン packets (kind 3) while the window is open
        self.has_data = False
        self.profile = str(self.preferences.get('profile_path', '') or '')
        self.band = str(self.preferences.get('band', '351' if mock else '') or '')
        self.gain = 30.
        self.auto_gain = True
        self.hardware_agc = True
        self.squelch = -50.
        from app.call_notifier import CallNotifier
        from app.health_watch import HealthWatcher
        self.call_notifier = watch_logic.NativeCallNotifier() if native else CallNotifier()
        from app.iq_trigger import IqTrigger
        self.iq_trigger = watch_logic.NativeIqTrigger() if native else IqTrigger()
        self.iq_trigger_last = ''     # 条件付き記録: the last capture it started
        self.iq_seen_user_codes = {}  # 条件付き記録: user code -> slot it was last heard on (newest last)
        self._trigger_dirty = False
        self._key_tool_started = {}   # data folder -> (Popen, start time) of the tool we started
        self.iq_open_slots = frozenset()   # 条件付き記録: channels receiving a call right now
        self.health = watch_logic.NativeHealthWatcher() if native else HealthWatcher()
        self.notices = []            # [{id, title, body, slot, desktop, sound}], newest last
        self._notice_id = 0
        self._audio_read_at = 0.
        # 利用監視: collected and logged while receiving even with no window open, as in Qt.
        # A demo or a test (memory preferences) writes into a throw-away folder, never the user's call logs.
        from app.usage_recorder import DEFAULT_ALERT_COOLDOWN_MIN, UsageRecorder
        from app.dqpsk_overlay import DqpskActivity
        from app.station_quality import ChannelLevels
        # Memory preferences count too: a test may pair them with an audio settings file of its own.
        if mock or self.audio.memory or getattr(self.preferences, 'memory', False):
            import tempfile
            # A writer thread may still be saving there at exit; leftovers in %TEMP% are harmless.
            self._usage_folder = tempfile.TemporaryDirectory(prefix='t98-mock-usage-', ignore_cleanup_errors=True)
            usage_dir = lambda: Path(self._usage_folder.name)
        else:
            usage_dir = lambda: self.audio.data_dir
        self._data_dir = usage_dir     # usage logs and recordings (a temp folder for mock / memory preferences)
        self.usage = UsageRecorder(usage_dir, self._notify, enabled=self._bool_pref('usage_monitor_enabled', True),
                                   notify_alerts=self._bool_pref('usage_notify_enabled', True),
                                   cooldown_minutes=self._int_pref('usage_alert_cooldown_min', DEFAULT_ALERT_COOLDOWN_MIN))
        _rules, errors, _changed = self.usage.load_rules()
        self.rules_version = 1                     # bumps whenever the permit list in use changes
        self.rules_saves = 0                       # save attempts answered (the window waits for its own)
        self.rules_status = self._rules_loaded_text(errors)
        self.usage.restore_history()
        self.usage_view = None        # the open 利用監視 window's filter, None while it is closed
        self.usage_report = None      # the レポート出力 dialog's period (first, last dates) while it is open
        self._usage_shown = {}        # row id -> call, for 録音を再生
        # 交信一覧からの許可 (CallListDialog / RuleEditDialog / BulkRuleDialog)
        self.usage_selected = []      # selected call row ids, in display order
        self._permit_rules = []       # rules of the first selected call's CSM, as last shown (edit / delete by index)
        self._bulk = None             # (proposals, skipped) while まとめて許可に追加 is open
        self.permit_status = dict(text='', error=False, saves=0, dialog='')   # answer to the last change
        self.rule_merge = dict(saves=0, cells=None)   # この交信の値を加える
        self._usage_published = 0.
        from app.station_quality import QualityLog
        self.quality_log = QualityLog(lambda: self.usage.log_dir())
        self.native_quality = watch_logic.NativeQualityLog() if watch_logic.quality_available() else None   # the same view in C
        self.dqpsk_activity = watch_logic.NativeDqpskActivity() if watch_logic.settings_available() else DqpskActivity()
        self.channel_levels = ChannelLevels()
        self.playing_levels = []        # [{label, db, replay}] of the channels being played now (status bar)
        self._call_levels = {}          # slot -> [sum, count] of the level while the current call is received
        self._was_receiving = {}
        self._playing_published = 0.
        # データ整理: the window's inventory (built when it opens or after a clean) and the automatic clean-up,
        # which runs 1 min after start and hourly as in Qt. A demo or a test never touches the user's data.
        self.cleanup_open = False
        self.cleanup_inventory = None
        self.cleanup_message = ''
        self.cleanup_lock = threading.Lock()   # one clean at a time (manual or automatic)
        self.cleanup_result = None             # a finished background clean, picked up by the owner loop
        self._cleanup_next = time.monotonic() + 60
        self._cleanup_allowed = not (mock or self.audio.memory)
        # Profile tools: SDR detection runs on a worker (opening each unit to read its serial takes a moment).
        self.sdr_detect = dict(running=False, purpose='', devices=[], error='', note='')
        self._rf_probe = None          # (settings, None while connecting | (metadata, error)) for an IP client start
        self._remote_dir = None        # the client's temporary profile written from the server's metadata
        self._frames_raster = None     # (center, rate) of a frame-delivery client's display
        self.remote_format = None
        self._sdr_result = None
        self._preview_key = None
        self._preview = {}
        from app.gain_history import GainHistory
        self.gain_history = GainHistory()   # ゲインの動き: kept while receiving, sent while its window is open
        self.gain_view = False
        self.eye_open = False          # アイパターン window shown (not minimized)
        self._eye_pending = False      # the backend has not been told the window's channels yet
        self._eye_seen = {}            # channel index -> last eye serial relayed
        self._eye_calls = None         # OPEN channel indices last relayed
        self._mock_eye = ({}, 0, 0.)   # mock: (index -> (serial, payload), serial, next time)
        from app import gain_compare as gc
        # ゲイン比較 (app/gain_compare_dialog.py): the form, the run and its last result.
        self.compare_form = dict(candidates=gc.DEFAULT_CANDIDATES, dwell_min=5, rounds=2)
        self.compare_run = None        # GainCompareRun while comparing
        self._compare_settings = []    # the settings of the last run (選んだ設定を使う)
        self._compare_next = 0.        # the next 1 s tick
        self._compare_done = None      # (message, results, path, error) from the analysis worker
        self.compare_view = dict(status='', rows=[], best=None, summary='', analysing=False, labels=[])
        # π/4-DQPSK / RTCM3 受信・解析 (DqpskAnalysis): None while closed; a loaded session replaces the live table.
        self.dqpsk_view = None
        self._dqpsk_states = {}        # frequency -> the live receiver state last published
        self.capture = dict(active=False, text='')   # 受信信号の記録: recording, and the line after it
        self.band_manager_open = False   # 帯域の管理 (edited in native_ui/src/band_editor.cpp)
        # 音声設定「無線機の接続」: device lists while the tab is shown, the input meter and the test vowel.
        self.sound_devices = None      # sounddevice module (tests inject a fake)
        self.radio_bench = None        # dict(inputs, outputs) while the tab is shown
        self.radio_meter = self.radio_sound = None
        self.radio_text = dict(meter='—', output='—')
        self._radio_lists = None      # (inputs, outputs) from the listing worker
        self._radio_next = 0.
        self._dqpsk_published = 0.
        self._last_receiving = ()      # receiving flag per channel of the newest frame
        from app.perf_monitor import PerfMonitor
        self.perf = PerfMonitor(PERF_INTERVAL_SEC)
        self.perf_snapshot = None
        self.measuring_breakdown = False   # the stack was started with STD_T98_TIMING=1
        self._perf_at = 0.
        self.window_pid = None             # the native window's process, for its CPU row
        self.freq_estimate = None   # freq_error state of the running session (StatusAggregator.freq_error)
        self.estimate_band = None   # band that estimate was measured on
        self._retry = {}
        self._mock_index = 0
        self._started_at = time.monotonic()
        self._configure()
        self._publish_status()
        self._publish_idle()

    def _configure(self):
        from app.profile_store import list_profiles
        from core.rf.backend_config import BackendConfig, load_config_file, apply_band
        from core.rf.channel_plan import BANDS_BY_KEY, band_for_raster
        self.profiles = [{'name': p.name, 'path': str(p.path)} for p in list_profiles(self.profile_directory)]
        if self.mock and self.profile_directory is None:
            self.profiles = []  # A demo must not edit the user's actual profiles.
        if self.profile and Path(self.profile).is_file() and all(p['path'] != self.profile for p in self.profiles):
            self.profiles.append(dict(name=Path(self.profile).stem, path=self.profile))
        if self.profile and not Path(self.profile).is_file():
            self.error = '保存されたプロファイルが見つかりません。'
            self.profile = ''
        profile_config = load_config_file(self.profile) if self.profile else BackendConfig()
        config = profile_config
        if self.band:
            if self.band not in BANDS_BY_KEY:
                self.band = ''
            else:
                config = apply_band(config, self.band)
        self.config = config
        plan = BANDS_BY_KEY.get(self.band) or band_for_raster(config.sdr.center_freq, config.channelizer.channel_spacing, config.channelizer.num_channels)
        if plan:
            self.channels = tuple(Channel(c.slot_id, c.channel_number, c.group, c.frequency_hz) for c in plan.channels)
        else:
            count = config.channelizer.num_channels
            self.channels = tuple(Channel(i+1, i+1, 'CH', config.sdr.center_freq+(i-count//2)*config.channelizer.channel_spacing) for i in range(count))
        self.gain = float(config.sdr.tuner_gain)
        self.auto_gain = bool(config.sdr.auto_gain if config.sdr.auto_gain is not None else config.sdr.agc)
        self.hardware_agc = bool(config.sdr.agc)
        self.squelch = float(config.demod.squelch_threshold)
        if not self.profile:
            self.gain = float(self.preferences.get('gain/tuner_db', self.gain))
            self.squelch = float(self.preferences.get('demod/squelch', self.squelch))
            self.auto_gain = str(self.preferences.get('gain/auto', self.auto_gain)).lower() in ('true', '1')
            self.hardware_agc = str(self.preferences.get('gain/hw_agc', self.hardware_agc)).lower() in ('true', '1')
        from app.profile_store import read_sdr_settings
        # Per-profile tuner and calibration values (antenna, bias tee, freq_err_offset, freq_auto).
        # freq_err_offset is the saved one of the unit the profile names, when there is one.
        self.sdr_settings = read_sdr_settings(self.profile) if self.profile else {}
        self.freq_err = profile_config.sdr.freq_err_offset if self.profile else None
        self.hackrf_gains = config.sdr.resolved_hackrf_gains() if config.sdr.driver == 'hackrf' else None
        if self.hackrf_gains:
            self.gain = self.hackrf_gains.total_db
        # Roles are stored per raster frequency; the audio service maps channel ids (= slots)
        # with channel_frequencies() of the same arguments, so the window uses that map too.
        from core.audio.recordings import channel_frequencies
        raster = channel_frequencies(self._config_args())
        self.slot_frequency = {c.slot: int(raster.get(str(c.slot), round(c.frequency))) for c in self.channels}
        self._mock_frames = None

    def _config_args(self):
        args = []
        if self.profile:
            args += ['--config', self.profile]
        if self.band:
            args += ['--band', self.band]
        return args

    def _view_preferences(self):
        result = {}
        for name, (default, allowed) in VIEW_PREFERENCES.items():
            value = self.preferences.get(name, default)
            if isinstance(default, bool):
                value = str(value).lower() in ('true', '1')
            elif isinstance(default, float):
                try:
                    value = float(str(value))
                except ValueError:
                    value = default
                result[name] = value if allowed[0] <= value <= allowed[1] else default
                continue
            result[name] = value if value in allowed else default
        return result

    def _option(self, name):
        """An OPTION_PREFERENCES value as QSettings reads it (registry REG_SZ "true"/"12" or DWORD)."""
        value = self.preferences.get(OPTION_PREFERENCES[name], 0 if name == 'gain_max' else False)
        if name == 'gain_max':
            try:
                return min(max(int(str(value)), GAIN_MAX_RANGE[0]), GAIN_MAX_RANGE[1])
            except ValueError:
                return 0
        return str(value).lower() in ('true', '1')

    def _call_channels(self):
        """Channels whose calls hold the gain (MainWindow._call_channels): (raster Hz, only?)."""
        roles = self.audio.roles()
        skipped = roles['exclude'] | roles['mute']
        if roles['solo']:
            return sorted(roles['solo'] - skipped), True
        return sorted(skipped), False

    def _freq_scale(self, band):
        """Band Hz per profile Hz of calibration (MainWindow._profile_freq_scale)."""
        from core.rf.backend_config import BackendConfig, band_freq_scale, load_config_file
        try:
            config = load_config_file(self.profile) if self.profile else BackendConfig()
        except (OSError, ValueError):
            return 1.0
        return band_freq_scale(config, band or None)

    def _estimate_text(self):
        """The 推定ずれ line of the 周波数補正 tab (MainWindow._show_freq_estimate)."""
        state = self.freq_estimate
        if not state:
            return '推定ずれ: 受信中の交信から測定します'
        channels = int(state['channels'])
        note = '' if channels >= 3 else '（局が少ないため送信機自体のずれを含みます）'
        auto = ''
        if state.get('auto'):
            auto = f"\n自動補正中: 適用 {state['applied_hz']:+.0f} Hz・補正 {int(state.get('corrections', 0))} 回"
        suggested = int(round(state['suggested_hz'] / self._freq_scale(self.estimate_band)))
        return (f"推定ずれ {state['estimate_hz']:+.0f} Hz（{channels}ch・{int(state['samples'])}回・"
                f"ch間の幅 {state['spread_hz']:.0f} Hz）→ 補正値 {suggested:+d} Hz{note}{auto}")

    def _tuner_status(self):
        from app.profile_store import DEFAULT_ANTENNA_TEXT, KNOWN_ANTENNAS
        antenna = self.sdr_settings.get('antenna')
        antennas = [DEFAULT_ANTENNA_TEXT, *KNOWN_ANTENNAS.get(self.config.sdr.driver or 'rtlsdr', [])]
        if isinstance(antenna, str) and antenna not in antennas:
            antennas.append(antenna)
        return dict(antenna=antenna if isinstance(antenna, str) else DEFAULT_ANTENNA_TEXT, antennas=antennas,
                    bias_tee=bool(self.sdr_settings.get('bias_tee')),
                    call_hold=self._option('call_hold'), gain_max=self._option('gain_max'),
                    weak_demod=self._option('weak_demod'), dual_demod=self._option('dual_demod'),
                    freq_err='' if self.freq_err is None else f'{self.freq_err:g}',
                    freq_auto=bool(self.sdr_settings.get('freq_auto')),
                    estimate=self._estimate_text(), can_apply_estimate=bool(self.freq_estimate and self.profile))

    def _audio_status(self):
        """Current 音声・録音設定 values (core/ui/audio_options.py) and the channel table rows."""
        from core.rf.channel_plan import PLAN_BY_FREQUENCY, channel_labels
        from core.audio.channel_roles import CHANNEL_ROLES
        from core.audio.data_paths import data_dir_setting
        from core.ui import audio_options as options
        values = self.audio.values
        from core.audio.vocoders import catalog_snapshot
        self._vocoder_catalog, vocoders_loading, vocoders_error = catalog_snapshot()
        roles = self.audio.roles()
        raster = {str(slot): frequency for slot, frequency in self.slot_frequency.items()}
        labels = channel_labels(raster)
        rows = [dict(label=f'{labels[int(slot)]}  {frequency / 1e6:.5f} MHz', frequency=frequency)
                for slot, frequency in sorted(raster.items(), key=lambda item: int(item[0]))]
        known = set(raster.values())
        for frequency in sorted(set().union(*roles.values()) - known):
            info = PLAN_BY_FREQUENCY.get(frequency)
            prefix = f'{info.display}  ' if info else ''
            rows.append(dict(label=f'{prefix}{frequency / 1e6:.5f} MHz（現在の受信範囲外）', frequency=frequency))
        for row in rows:
            info = PLAN_BY_FREQUENCY.get(row['frequency'])
            if info is not None and info.block:
                row['tip'] = f'{info.display}  {info.block}'
        parts = [f'{title} {len(roles[role])}' for role, title, _ in CHANNEL_ROLES if roles[role]]
        csms, codes = options.notify_lists(values)
        buffer = options.field_value(values, 'playback_buffer_frames')
        sound_kind, sound_file = options.notification_sound(values)
        return dict(vocoders=self._vocoder_catalog,
                    vocoders_loading=vocoders_loading, vocoders_error=vocoders_error,
                    playback_mode=values.get('playback_mode', 'simultaneous'),
                    speaker_device=values.get('speaker_device', '') if isinstance(values.get('speaker_device', ''), str) else '',
                    playback_engine=values.get('playback_engine', 'auto'),
                    ralcwi_playback_engine=values.get('ralcwi_playback_engine', 'auto'),
                    checks={name: options.check_value(values, name) for name, _ in options.CHECKS},
                    enabled=options.check_enabled(values),
                    fields={field.name: options.field_value(values, field.name) for field in options.FIELDS},
                    listen=options.listen_extras(values),
                    notify_desktop=bool(values.get('notify_desktop', True)), notify_sound=bool(values.get('notify_sound', True)),
                    notify_sound_kind=sound_kind, notify_sound_file=sound_file,
                    notify_sound_overrides={category: dict(kind=kind, file=path) for category, (kind, path)
                                            in options.notification_sound_overrides(values).items()},
                    notify_entries=options.notification_entries(values),
                    notify_csms=csms, notify_user_codes=codes, health_stall=values.get('health_stall', True) is not False,
                    buffer_text=options.playback_buffer_text(buffer), channels=rows,
                    roles={role: sorted(frequencies) for role, frequencies in roles.items()},
                    summary='  ·  '.join(parts) if parts else '設定なし',
                    data_dir=data_dir_setting(self.audio.data_dir, self.app_root), data_dir_path=str(self.audio.data_dir))

    KEY_TOOL_STARTUP_SEC = 20.0    # a tool this young is still opening its window and its instance port

    def _key_tool_process(self, data_dir, *arguments):
        """Start the 記録確認ツール for ``data_dir`` as its own process: native_ui/bin/recording_tool_native.exe (C++) when it is
        built, including frame anatomy (STD_T98_KEYTOOL_NATIVE=0 keeps key_tool.py)."""
        import subprocess
        import sys
        native = self.app_root.parent / 'native_ui' / 'bin' / 'recording_tool_native.exe'
        if os.name == 'nt' and native.is_file() and os.environ.get('STD_T98_KEYTOOL_NATIVE') != '0':
            return subprocess.Popen([str(native), *arguments], cwd=self.app_root, env=dict(os.environ, STD_T98_DATA_DIR=str(data_dir)),
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        executable = Path(sys.executable)
        if os.name == 'nt' and executable.name.lower() == 'python.exe' and executable.with_name('pythonw.exe').exists():
            executable = executable.with_name('pythonw.exe')
        return subprocess.Popen([str(executable), str(self.app_root / 'key_tool.py'), *arguments],
                                cwd=self.app_root, env=dict(os.environ, STD_T98_DATA_DIR=str(data_dir)),
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def _key_tool_starting(self, data_dir):
        """Whether a tool we started for ``data_dir`` is still coming up (so do not start another)."""
        process, started = self._key_tool_started.get(str(data_dir), (None, 0.))
        return process is not None and process.poll() is None and time.monotonic() - started < self.KEY_TOOL_STARTUP_SEC

    def start_background_key_tool(self):
        """Keep a 記録確認ツール running hidden, so the button only has to show it.

        It is its own process, follows this one (--parent-pid) and is skipped when one is already
        running for the data folder or STD_T98_NO_RESIDENT_TOOL is set.
        """
        from core.audio.data_paths import resolve_data_dir
        from core.audio.tool_instance import running
        if self.mock or os.environ.get('STD_T98_NO_RESIDENT_TOOL'):
            return False
        data_dir = resolve_data_dir(self.audio.data_dir, self.app_root)
        if running(data_dir) or self._key_tool_starting(data_dir):
            return False
        try:
            process = self._key_tool_process(data_dir, '--background', '--parent-pid', str(os.getpid()))
        except OSError:
            return False
        self._key_tool_started[str(data_dir)] = (process, time.monotonic())
        return True

    def _launch_key_tool(self, *, data_directory=None, frame_anatomy=False, open_path=None):
        """Show the 記録確認ツール: the resident one when it runs (no new start), else start it.

        Each tool is a separate process. The フレーム解析 window is not resident and starts every time.
        """
        from core.audio.data_paths import resolve_data_dir
        data_dir = resolve_data_dir(data_directory or self.audio.data_dir, self.app_root)
        if self.mock:
            self.message = '模擬モードでは記録確認ツールを起動しません。'
            return
        if frame_anatomy:
            self._key_tool_process(data_dir, '--frame-anatomy')
            self.message = 'フレーム解析を開きました。'
            return
        from core.audio.tool_instance import send_open, send_show
        shown = send_open(data_dir, open_path) if open_path is not None else send_show(data_dir)
        if shown:
            self.message = (f'記録確認ツールで再生します: {Path(open_path).name}' if open_path is not None
                            else '記録確認ツールを開きました。')
            return   # the tool already running for this data folder shows it
        if self._key_tool_starting(data_dir):
            self.message = '記録確認ツールを起動しています。少し待ってからもう一度押してください。'
            return
        process = self._key_tool_process(data_dir, '--resident', '--parent-pid', str(os.getpid()),
                                         *(['--open', str(open_path)] if open_path is not None else []))
        self._key_tool_started[str(data_dir)] = (process, time.monotonic())
        self.message = (f'記録確認ツールで再生します: {Path(open_path).name}' if open_path is not None
                        else '記録確認ツールを開きました。')

    # --- notifications (MainWindow._check_notifications / _notify) ----------------------
    def _notify(self, title, body, slot=None, category='call', entries=()):
        """Queue a notice for the window: Windows notification and sound follow the 通知 tab.

        ``category`` picks the sound (通知タブの「通知ごとの音」); the test notice uses the 通話開始 one."""
        from core.ui.audio_options import notification_sound
        values = self.audio.values
        sound_kind, sound_file = notification_sound(values, category, entries)
        self._notice_id += 1
        self.notices = [*self.notices, dict(id=self._notice_id, title=title, body=body, slot=slot,
                                            desktop=bool(values.get('notify_desktop', True)),
                                            sound=bool(values.get('notify_sound', True)),
                                            sound_kind=sound_kind, sound_file=sound_file)][-NOTICE_KEEP:]

    def _notify_rules(self):
        from app.call_notifier import NotifyRules, parse_csm_list, parse_user_codes
        values = self.audio.values
        return NotifyRules(frozenset(self.audio.roles()['notify']),
                           frozenset(parse_csm_list(','.join(map(str, values.get('notify_csms', []))))),
                           frozenset(parse_user_codes(','.join(map(str, values.get('notify_user_codes', []))))))

    def _channel_title(self, slot):
        from core.rf.channel_plan import channel_labels
        frequency = self.slot_frequency.get(slot)
        label = channel_labels({str(k): v for k, v in self.slot_frequency.items()}).get(slot, f'CH {slot:02d}')
        return f'{label}  {frequency / 1e6:.5f} MHz' if frequency else label

    def _check_notifications(self, channels, now):
        """Call-start notices (CallNotifier) for the channel views {slot: view with rx_status/csm/sacch}."""
        if self.follower_inbox is not None:   # the C++ controller watches the calls and sends the notices over
            return False
        from core.ui.audio_options import field_value
        if not self.audio.memory and now - self._audio_read_at >= AUDIO_RELOAD_SEC:
            self.audio.reload()
            self._audio_read_at = now
        rules = self._notify_rules()
        if not rules or not channels:
            return False
        notices = self.call_notifier.update(channels, rules, self.slot_frequency.get, now,
                                            field_value(self.audio.values, 'notify_cooldown_seconds'))
        for notice in notices:
            parts = []
            if notice.csm:
                parts.append(f'CSM {notice.csm}')
            if notice.user_code is not None:
                parts.append(f'UC {notice.user_code}')
            parts.append('秘話' if notice.encrypted else '平文 / 未判定')
            parts.append('一致: ' + ' / '.join(notice.reasons))
            from core.ui.audio_options import entry_sound_key
            entries = [*([entry_sound_key('csm', notice.csm)] if 'CSM' in notice.reasons and notice.csm else []),
                       *([entry_sound_key('code', notice.user_code)]
                         if 'ユーザーコード' in notice.reasons and notice.user_code is not None else [])]
            self._notify(f'通話開始  {self._channel_title(notice.channel_id)}', '  ·  '.join(parts), notice.channel_id,
                         entries=entries)
        return bool(notices)

    def _check_health(self, now, backend_state, freq_error, active):
        if self.follower_inbox is not None:   # the C++ controller watches the receive health
            return False
        from app.health_watch import HealthSettings
        from core.ui.audio_options import field_value
        values = self.audio.values
        settings = HealthSettings(values.get('health_stall', True) is not False,
                                  field_value(values, 'health_freq_hz'), field_value(values, 'health_quiet_minutes'))
        alerts = self.health.update(now, settings, backend_state=backend_state, freq_error=freq_error, active=active)
        for alert in alerts:
            self._notify(alert.title, alert.body, category='health')
        return bool(alerts)

    # --- 処理状況モニタ (MainWindow._perf_tick) ---------------------------------------------
    def _bool_pref(self, name, default):
        return str(self.preferences.get(name, default)).lower() in ('true', '1')

    def _int_pref(self, name, default):
        try:
            return int(str(self.preferences.get(name, default)))
        except ValueError:
            return default

    # --- 利用監視 (UsageMonitorWindow.feed, fed from MainWindow._refresh_from_state) -------------
    def _usage_columns(self):
        from app.channel_column import Column
        return [Column(c.slot, c.number, c.group, c.frequency) for c in self.channels]

    def _feed_usage(self, views, now, aggregator=None):
        """One poll of the usage monitor: DQPSK bursts count as channel activity, open channels get their level."""
        usage = self.usage
        if not usage.enabled or self.follower_inbox is not None:   # the C++ controller owns the usage monitor beside a follower
            return
        if usage.rules_file_changed(time.monotonic()):
            self._reload_rules('別のツールでの変更を反映しました')   # edited elsewhere (記録確認ツール, the Qt window)
        from dataclasses import replace
        from app.dqpsk_overlay import with_dqpsk
        columns = self._usage_columns()
        timeline = views
        if aggregator is not None:
            timeline = with_dqpsk(views, columns, self.dqpsk_activity.update(getattr(aggregator, 'dqpsk', {}) or {}, now))
            levels = self.channel_levels.levels(getattr(aggregator, 'spectrum', None), columns)
            if levels:
                timeline = {cid: replace(view, signal_db=levels.get(cid))
                            if view.rx_status == 'OPEN' and getattr(view, 'signal_db', None) is None else view
                            for cid, view in timeline.items()}
        alerts = usage.feed(timeline, columns, time.time(), receiving=True)
        tab = (self.usage_view or {}).get('tab')
        refresh = {'congestion': CONGESTION_REFRESH_SEC, 'rules': RULES_REFRESH_SEC, 'quality': QUALITY_REFRESH_SEC,
                   'sync': QUALITY_REFRESH_SEC}.get(tab, USAGE_REFRESH_SEC)
        if alerts or (self.usage_view is not None and now - self._usage_published >= refresh):
            self._publish_status()

    def _usage_row(self, call, now):
        """One 適合監視 table row, as UsageMonitorWindow._fill_calls shows it."""
        from app.usage_monitor import ALERT_VERDICTS, VERDICT_LABELS
        from core.crypto.secret_key import format_secret_key
        duration = max(0.0, now - call.started) if not call.ended else call.duration
        key = ('—' if call.key is None else f'{format_secret_key(call.key)}(推定)' if call.key_estimated
               else format_secret_key(call.key))
        self._usage_shown[id(call)] = call
        return dict(id=id(call), start=time.strftime('%H:%M:%S', time.localtime(call.started)),
                    ch=call.channel_label.replace(' CH', ''), csm=call.csm or '—', alias=self.usage.aliases.get(call.csm or '', ''),
                    uc='データ' if call.data else '—' if call.user_code is None else f'{call.user_code:03d}',
                    secret='DQPSK' if call.data else '—' if call.encrypted is None else 'ON' if call.encrypted else 'OFF',
                    key=key, verdict=call.verdict, verdict_label=VERDICT_LABELS[call.verdict],
                    reasons=' / '.join(call.reasons) or call.rule_note, seconds=f'{duration:.0f}',
                    alert=call.verdict in ALERT_VERDICTS)

    def _usage_status(self):
        from app.usage_monitor import ALERT_VERDICTS, UNVERIFIED
        usage = self.usage
        counts = dict(usage.monitor.counts) if usage.enabled else {}
        live = usage.monitor.live() if usage.enabled else []
        for call in live:
            counts[call.verdict] = counts.get(call.verdict, 0) + 1
        result = dict(enabled=usage.enabled, notify=usage.notify_alerts, cooldown=usage.cooldown_minutes,
                      live=len(live), counts=counts, log_dir=str(usage.log_dir()))
        view = self.usage_view
        if view is not None:
            now = time.time()
            self._usage_published = time.monotonic()
            if view['tab'] == 'congestion':
                result.update(congestion=self._congestion_status(view, now))
            elif view['tab'] == 'rules':
                result.update(rules=self._rules_view())
            elif view['tab'] == 'quality':
                from app.usage_views import quality_view
                by_channel = view['group'] == 'ch'
                arguments = dict(days=view['days'], by_channel=by_channel, metric=view['metric'],
                                 terms=view['search'].lower().split(), min_calls=view['min_calls'], measured_only=view['measured_only'],
                                 shared_axis=view['shared_axis'], shared_level=view['shared_level'], selected=view['selected'], now=now)
                if self.native_quality is not None:
                    result.update(quality=self.native_quality.view(usage.log_dir(), usage.aliases, **arguments))
                else:
                    stations = (self.quality_log.channels if by_channel else self.quality_log.stations)(now - view['days'] * 86400, now)
                    result.update(quality=quality_view(stations, usage.aliases, **arguments))
            elif view['tab'] == 'sync':
                from app.usage_views import sync_view
                result.update(sync=sync_view(Path(usage.data_dir_of()), view['sync_days'], now))
            elif view['tab'] == 'calls':
                self._usage_shown = {}
                history = usage.monitor.history() if usage.enabled else []
                if view['filter'] == 'alerts':
                    history = [call for call in history if call.verdict in ALERT_VERDICTS | {UNVERIFIED}]
                elif view['filter'] != 'all':
                    history = [call for call in history if call.verdict == view['filter']]
                result.update(view=view['filter'], history_total=len(history),
                              live_calls=[self._usage_row(call, now) for call in live],
                              history=[self._usage_row(call, now) for call in history[:USAGE_ROWS]])
                result.update(permit=self._permit_status(), permit_status=self.permit_status, rule_merge=self.rule_merge,
                              bulk=self._bulk_status())
            if self.usage_report is not None:
                result.update(report=self._report_status())
        return result

    # --- 交信一覧からの許可 (CallListDialog) ------------------------------------------------------
    def _selected_calls(self):
        """The selected calls still in the lists, in display order (live first, then the log)."""
        order = {row_id: n for n, row_id in enumerate(self._usage_shown)}
        ids = sorted((i for i in self.usage_selected if i in self._usage_shown), key=order.get)
        return [self._usage_shown[i] for i in ids]

    def _permit_status(self):
        """PERMIT panel: the rules of the first selected call's CSM and how that call matches each."""
        from app import usage_rule_edit as ure
        from app.usage_monitor import OK, VERDICT_LABELS, VIOLATION, evaluate, format_last_call
        calls = self._selected_calls()
        call = calls[0] if calls else None
        usage = self.usage
        rules = usage.monitor.rules_for(call.csm) if call is not None and call.csm else []
        self._permit_rules = list(rules)
        if call is None:
            caption = 'PERMIT — 交信を選ぶと、そのCSMの許可設定を表示します'
        elif not call.csm:
            caption = 'PERMIT — この交信はCSMが受信できていないため、許可と照合できません'
        else:
            alias = usage.aliases.get(call.csm, '')
            count, last = usage.stats.get(call.csm)
            caption = (f"PERMIT — CSM {call.csm}{f'（{alias}）' if alias else ''}  通話 {count}回・最終 {format_last_call(last)}"
                       f"  の許可設定 {len(rules)}件" + ('（未登録）' if not rules else ''))
        rows = []
        for rule in rules:
            verdict, reasons, _ = evaluate(call, {rule.csm: [rule]}, call.channel_keys)
            cells = rule.cells()
            rows.append(dict(cells=[*cells[:4], cells[4] or '任意', rule.note],
                             edit=list(cells), match='一致' if verdict == OK else ' / '.join(reasons) or VERDICT_LABELS[verdict],
                             tint='ok' if verdict == OK else 'violation' if verdict == VIOLATION else 'other',
                             delete=ure.rule_delete_text(rule)))
        with_csm = sum(1 for item in calls if item.csm)
        return dict(caption=caption, rows=rows, columns=list(ure.RULE_LIST_COLUMNS), selected=len(calls), with_csm=with_csm,
                    csm=call.csm if call is not None else '', fields=[list(item) for item in ure.FIELDS],
                    secret_choices=list(ure.SECRET_CHOICES), merge_tip=ure.MERGE_TIP, bulk_tip=ure.BULK_TIP,
                    add=list(ure.call_rule_cells(call, usage.aliases.get(call.csm, ''))) if call is not None and call.csm else None)

    def _bulk_status(self):
        from app import usage_rule_edit as ure
        if self._bulk is None:
            return None
        proposals, skipped = self._bulk
        rows = []
        for proposal in proposals:
            text, tip = proposal.existing_text()
            actions = proposal.actions()
            cells = {str(action): list((proposal.merged_cells(action) if isinstance(action, int) else proposal.cells)[1:])
                     for _label, action in actions}
            rows.append(dict(csm=proposal.cells[0], existing=text, existing_tip=tip, has_existing=bool(proposal.existing),
                             actions=[[label, str(action)] for label, action in actions],
                             default=str(proposal.default_action), cells=cells, calls=len(proposal.calls)))
        return dict(intro=ure.bulk_intro(proposals, skipped), columns=list(ure.BULK_COLUMNS),
                    fields=[[name, index] for name, index in ure.BULK_FIELDS], rows=rows)

    def _permit_answer(self, ok, message, changed=(), dialog=''):
        """The panel's status line; ``dialog`` names the dialog that stays open to show an error."""
        from app import usage_rule_edit as ure
        from app.usage_monitor import VERDICT_LABELS
        self.permit_status = dict(text=ure.report_text(ok, message, list(changed), VERDICT_LABELS), error=not ok,
                                  saves=self.permit_status['saves'] + 1, dialog='' if ok else dialog)

    def _rules_file_changed(self):
        """The rules file was changed from the call list: the monitor follows it (UsageMonitorWindow._apply_file_rules).
        The native 許可設定 tab sees the new version and keeps unsaved edits there. Returns the re-judged calls."""
        _rules, errors, changed = self.usage.load_rules()
        self.rules_version += 1
        self.rules_status = self._rules_loaded_text(errors)
        self.rules_status['text'] += '　— 交信一覧での変更を反映しました'
        return changed

    def _permit_rule(self, request):
        index = request.get('index')
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(self._permit_rules):
            raise ValueError('その許可は見つかりません。一覧を更新してください。')
        return self._permit_rules[index]

    def _permit_change(self, action, request):
        """許可を追加 / 編集 / 削除 from the call list (one rule, on the file as saved)."""
        from app import usage_rule_edit as ure
        from app.usage_monitor import PermitRule
        dialog = action.removeprefix('usage_rule_')
        old = None if action == 'usage_rule_add' else self._permit_rule(request)
        new = None
        if action != 'usage_rule_delete':
            cells = self._rule_cells(request)
            try:
                new = PermitRule.parse(*cells[:4], '' if cells[4] == '任意' else cells[4], cells[5])
            except ValueError as exc:
                self._permit_answer(False, str(exc), dialog=dialog)
                return
            if new == old:
                self._permit_answer(True, '変更はありません。')
                return
        ok, message = ure.change_rule_file(self.usage.rules_path(), old, new)
        self._permit_answer(ok, message, self._rules_file_changed() if ok else (), dialog=dialog)

    def _bulk_apply(self, request):
        """まとめて許可に追加: the dialog's rows → one save."""
        from app import usage_rule_edit as ure
        if self._bulk is None:
            raise ValueError('まとめて許可に追加の画面が開いていません。')
        proposals, _skipped = self._bulk
        rows, fields = request.get('rows'), request.get('fields')
        if (not isinstance(rows, list) or len(rows) != len(proposals) or not isinstance(fields, list)
                or len(fields) != len(ure.BULK_FIELDS) or not all(isinstance(f, bool) for f in fields)):
            raise ValueError('Invalid bulk request')
        parsed = []
        for proposal, row in zip(proposals, rows):
            choices = {str(action): action for _label, action in proposal.actions()}
            if not isinstance(row, dict) or row.get('action') not in choices:
                raise ValueError('Invalid bulk request')
            parsed.append((choices[row['action']], tuple(self._rule_cells(row, 5))))
        try:
            operations = ure.bulk_operations(proposals, parsed, {index: on for (_n, index), on in zip(ure.BULK_FIELDS, fields)})
        except ValueError as exc:
            self._permit_answer(False, str(exc), dialog='bulk')
            return
        ok, message = ure.apply_bulk_file(self.usage.rules_path(), operations)
        self._permit_answer(ok, message, self._rules_file_changed() if ok else (), dialog='bulk')
        if ok:
            self._bulk = None

    @staticmethod
    def _rule_cells(request, count=6):
        cells = request.get('cells')
        if not isinstance(cells, list) or len(cells) != count or not all(isinstance(c, str) and len(c) <= 512 for c in cells):
            raise ValueError('Invalid permit rule')
        return cells

    # --- profiles, SDR detection and the 詳細 tab (MainWindow profile row / _update_preview) -------
    # --- 音声設定「無線機の接続」(AudioControls._build_radio_input_tab) ------------------------------
    def _sd(self):
        if self.sound_devices is None:
            import sounddevice
            self.sound_devices = sounddevice
        return self.sound_devices

    def _radio_values(self):
        """The audio settings with the channel raster the ① channel list is built from."""
        return dict(self.audio.values, frequencies={str(slot): freq for slot, freq in self.slot_frequency.items()})

    def _radio_devices(self):
        """List the PC's inputs and outputs on a worker (PortAudio takes about 0.5 s); _radio_tick publishes them."""
        from core.ui import radio_bench_options as rbo
        values = self._radio_values()
        if self.radio_bench is None:
            self.radio_bench = dict(inputs=[], outputs=[], loading=True)
        else:
            self.radio_bench['loading'] = True

        def work():
            try:
                sd = self._sd()
            except Exception:   # no PortAudio: the lists hold the fixed entries only
                sd = None
            sd = sd or _NoDevices
            self._radio_lists = (rbo.input_choices(values, sd)[0], rbo.output_choices(values, sd)[0])
        threading.Thread(target=work, name='radio-devices', daemon=True).start()

    def _radio_status(self):
        from core.ui import radio_bench_options as rbo
        if self.radio_bench is None:
            return dict(open=False)
        if self.radio_bench.get('loading') and not self.radio_bench['inputs']:
            return dict(open=False, loading=True)
        values = self._radio_values()
        frequencies, frequency = rbo.frequency_choices(values)
        inputs = [list(item) for item in self.radio_bench['inputs']]
        outputs = [list(item) for item in self.radio_bench['outputs']]
        selected_input = rbo.stored_input(values)
        if selected_input and selected_input not in {key for _l, key in inputs}:
            inputs.append([f"{selected_input.split('|')[0]}（見つかりません）", selected_input])
        selected_output = values.get('radio_output_device', '') or ''
        if selected_output and selected_output not in {key for _l, key in outputs}:
            outputs.append([f"{selected_output.split('|')[0]}（見つかりません）", selected_output])
        texts = {name.lower(): getattr(rbo, name) for name in (
            'NOTE', 'RECEIVE_TITLE', 'RECEIVE_NOTE', 'DEVICE_TIP', 'INPUT_REFRESH_TIP', 'CHANNEL_TIP', 'FREQUENCY_TIP',
            'METER_TIP', 'SEND_TITLE', 'SEND_WARNING', 'OUTPUT_TIP', 'OUTPUT_REFRESH_TIP', 'LEVEL_TIP', 'TEST_TIP',
            'TEST_CONFIRM')}
        return dict(open=True, texts=texts, inputs=inputs, input=selected_input,
                    channels=[list(item) for item in rbo.CHANNELS], channel=values.get('radio_input_channel') or rbo.RAW,
                    frequencies=[list(item) for item in frequencies], frequency=frequency,
                    outputs=outputs, output=selected_output, level=rbo.output_level(values), level_range=rbo.LEVEL_RANGE,
                    seconds_range=rbo.TEST_SECONDS_RANGE, meter=self.radio_meter is not None,
                    meter_text=self.radio_text['meter'], playing=self.radio_sound is not None,
                    output_text=self.radio_text['output'])

    def _radio_setting(self, request):
        from core.ui import radio_bench_options as rbo
        values = self._radio_values()
        field, value = request.get('field'), request.get('value')
        if field in ('input', 'channel', 'frequency'):
            device = rbo.stored_input(values)
            channel = values.get('radio_input_channel') or rbo.RAW
            frequency = values.get('radio_input_frequency', 0) or 0
            if field == 'input':
                if not isinstance(value, str) or len(value) > 512:
                    raise ValueError('Invalid radio input')
                device = value
            elif field == 'channel':
                if value not in dict((key, label) for label, key in rbo.CHANNELS):
                    raise ValueError('Invalid radio input channel')
                channel = value
            else:
                if isinstance(value, bool) or not isinstance(value, int) or value not in {f for _l, f in rbo.frequency_choices(values)[0]}:
                    raise ValueError('Invalid radio channel')
                frequency = value
            self.audio.update(**rbo.input_values(device, channel, frequency))
        elif field == 'output':
            if not isinstance(value, str) or len(value) > 512:
                raise ValueError('Invalid radio output')
            self.audio.update(radio_output_device=value)
        elif field == 'level':
            low, high = rbo.LEVEL_RANGE
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError('Invalid radio output level')
            self.audio.update(radio_output_level_db=float(value))
        else:
            raise ValueError('Invalid radio setting')

    def _radio_meter(self, on):
        from core.ui import radio_bench_options as rbo
        if not isinstance(on, bool):
            raise ValueError('Invalid radio meter request')
        if self.radio_meter is not None:
            self.radio_meter.close()
            self.radio_meter = None
        if not on:
            self.radio_text['meter'] = '—'
            return
        values = self._radio_values()
        device = rbo.stored_input(values)
        if not device:
            self.radio_text['meter'] = '入力を選んでください'
            return
        if self.mock and self.sound_devices is None:
            raise ValueError('模擬モードでは音声機器を開きません。')
        from core.audio.radio_bench import InputMeter
        try:
            self.radio_meter = InputMeter(device, values.get('radio_input_channel') or rbo.RAW, self._sd())
            self.radio_text['meter'] = '測定中…'
        except Exception as exc:
            self.radio_text['meter'] = f'開けません: {exc}'

    def _radio_test(self, request):
        from core.ui import radio_bench_options as rbo
        if request.get('stop'):
            self._radio_close('止めました', meter=False)
            return
        seconds = request.get('seconds')
        low, high = rbo.TEST_SECONDS_RANGE
        if isinstance(seconds, bool) or not isinstance(seconds, int) or not low <= seconds <= high:
            raise ValueError('Invalid test sound length')
        if self.radio_sound is not None:
            raise ValueError('試験音を再生中です。')
        values = self._radio_values()
        key = values.get('radio_output_device', '') or ''
        if not key:
            self.radio_text['output'] = '出力を選んでください'
            return
        if self.mock and self.sound_devices is None:
            raise ValueError('模擬モードでは音声機器を開きません。')
        from core.audio.radio_bench import ProbeSound
        try:
            self.radio_sound = ProbeSound(key, seconds, rbo.output_level(values), self._sd())
        except Exception as exc:
            self.radio_sound = None
            self.radio_text['output'] = '鳴らせません'
            raise ValueError(str(exc)) from None
        self.radio_text['output'] = '再生中…'

    def _radio_close(self, message, meter=True):
        """Stop the test sound (and the meter): the tab was hidden or 止める was pressed."""
        if self.radio_sound is not None:
            self.radio_sound.stop()
            self.radio_sound = None
            self.radio_text['output'] = message
        if meter and self.radio_meter is not None:
            self.radio_meter.close()
            self.radio_meter = None
            self.radio_text['meter'] = '—'

    def _radio_tick(self, now):
        """The device lists from the worker; every 0.2 s the meter and the test sound (AudioControls._update_radio_meters)."""
        lists, self._radio_lists = self._radio_lists, None
        if lists is not None and self.radio_bench is not None:
            self.radio_bench = dict(inputs=lists[0], outputs=lists[1], loading=False)
            self._publish_status()
        if (self.radio_meter is None and self.radio_sound is None) or now < self._radio_next:
            return
        from core.ui import radio_bench_options as rbo
        self._radio_next = now + .2
        before = dict(self.radio_text)
        if self.radio_meter is not None:
            reading = self.radio_meter.meter.read()
            if reading:
                self.radio_text['meter'] = rbo.level_text(reading)
        sound = self.radio_sound
        if sound is not None:
            reading = sound.meter.read()
            if sound.finished.is_set():
                self._radio_close(f'終わりました（{sound.seconds_played:.1f} 秒）', meter=False)
            elif reading:
                self.radio_text['output'] = f'再生中 {sound.seconds_played:.0f} 秒  {rbo.level_text(reading)}'
        if self.radio_text != before or sound is not None and self.radio_sound is None:
            self._publish_status()

    # --- 帯域の管理 (native_ui/src/band_editor.cpp edits; this supplies the bands and reloads) --------
    def _bands_path(self):
        """custom_bands.json — in the data folder of a mock / memory-preference controller (never the user's);
        None when user bands are disabled (STD_T98_CUSTOM_BANDS="")."""
        from core.rf import channel_plan as plan
        if self.mock or self.audio.memory:
            return Path(self._data_dir()) / 'custom_bands.json'
        return plan.custom_bands_path()

    def _band_catalog(self):
        """What the native 帯域の管理 needs: the built-in bands (shown, copied, names taken), the user bands
        as loaded, and where to save them."""
        from core.rf import channel_plan as plan
        builtin = [dict(key=b.key, name=b.name, first_hz=b.channels[0].frequency_hz,
                        last_hz=b.channels[-1].frequency_hz, center_hz=b.center_hz, count=b.count,
                        group=b.channels[0].group, first_number=b.channels[0].channel_number,
                        first_label=b.channels[0].label, last_label=b.channels[-1].label)
                   for b in plan.BUILTIN_BANDS]
        path = self._bands_path()
        return dict(builtin=builtin, custom=[spec.to_dict() for spec in plan.CUSTOM_SPECS],
                    path=None if path is None else str(path))

    def _bands_saved(self, saved_keys):
        """The native window saved custom_bands.json (MainWindow._on_bands_edited): reload it; a deleted band
        leaves the selection, the cards follow an edited band while stopped."""
        from core.rf import channel_plan as plan
        path = self._bands_path()
        if path is None:
            raise ValueError('ユーザー定義の帯域は保存できません（STD_T98_CUSTOM_BANDS が空）')
        plan.reload_bands(path)
        if self.band and self.band not in plan.BANDS_BY_KEY:
            self.band = ''
            self.preferences.set('band', '')
        if self.state == 'stopped':
            self._configure()
        elif self.band in saved_keys:
            self.message = '受信中の帯域の変更は、帯域を選び直すと反映します。'

    # --- 受信信号の記録 (MainWindow capture row) ----------------------------------------------------
    def _capture_seconds(self):
        from app import iq_capture
        try:
            value = int(str(self.preferences.get('capture_seconds', iq_capture.DEFAULT_SECONDS)))
        except ValueError:
            value = iq_capture.DEFAULT_SECONDS
        low, high = iq_capture.SECONDS_RANGE
        return min(high, max(low, value))

    def _trigger_settings(self):
        """条件付き記録 (on, user codes, frequencies in Hz, files kept) from the preferences."""
        from app import iq_trigger
        get = self.preferences.get
        try:
            keep = int(str(get('capture_trigger_keep', iq_trigger.DEFAULT_KEEP)))
        except ValueError:
            keep = iq_trigger.DEFAULT_KEEP
        low, high = iq_trigger.KEEP_RANGE
        return (str(get('capture_trigger', 'false')).lower() in ('true', '1'),
                iq_trigger.parse_user_codes(str(get('capture_trigger_uc', ''))),
                iq_trigger.parse_frequencies(str(get('capture_trigger_freq', '')), self.slot_frequency),
                min(high, max(low, keep)))

    def _note_trigger_candidates(self, channels):
        """Remember the user codes heard and the channels open now, so 条件付き記録 can offer them."""
        from app.call_notifier import parse_user_codes  # noqa: F401  (same module the rules use)
        open_slots = set()
        before = (frozenset(self.iq_open_slots), tuple(self.iq_seen_user_codes))
        for slot, view in channels.items():
            if getattr(view, 'rx_status', '') != 'OPEN':
                continue
            open_slots.add(slot)
            code = (getattr(view, 'sacch', None) or {}).get('UserCode')
            if isinstance(code, int) and not isinstance(code, bool):
                self.iq_seen_user_codes.pop(code, None)
                self.iq_seen_user_codes[code] = slot
        while len(self.iq_seen_user_codes) > 60:
            del self.iq_seen_user_codes[next(iter(self.iq_seen_user_codes))]
        self.iq_open_slots = frozenset(open_slots)
        return before != (self.iq_open_slots, tuple(self.iq_seen_user_codes))

    def _check_iq_trigger(self, channels, now):
        """Start a 受信信号の記録 when a call matching the trigger's UC / frequency begins."""
        if self.follower_inbox is not None:   # the C++ controller records beside a follower
            return False
        from app import iq_capture, iq_trigger
        # The screen lists these: republish once the poll's other updates are in (see _poll).
        self._trigger_dirty |= self._note_trigger_candidates(channels)
        on, user_codes, frequencies, keep = self._trigger_settings()
        if not on or not self._band_reception().iq_trigger:
            self.iq_trigger.update({}, (), (), self.slot_frequency.get, now)
            return False
        notice = self.iq_trigger.update(channels, user_codes, frequencies, self.slot_frequency.get, now)
        if (notice is None or self.capture['active'] or self.mock or self.supervisor is None
                or self.session_config is None):
            return False
        tag = iq_trigger.file_tag(notice, self.slot_frequency.get(notice.channel_id))
        path = iq_capture.new_path(self._data_dir(), tag)
        if not self.supervisor.capture_iq(path, float(self._capture_seconds())):
            return False
        self.capture = dict(active=True, text=iq_capture.STARTING_TEXT)
        self.iq_trigger_last = path.name
        iq_trigger.prune(path.parent, keep)
        return True

    def _capture_status(self):
        from app import iq_capture, iq_trigger
        seconds = self._capture_seconds()
        local = self.state == 'running' and not self.mock and self.session_config is not None
        text = self.capture['text'] or iq_capture.estimate_text(iq_capture.capture_rate(self.session_config) if local else None,
                                                             seconds)
        on, user_codes, frequencies, keep = self._trigger_settings()
        freq_text = str(self.preferences.get('capture_trigger_freq', ''))
        from core.rf.channel_plan import channel_labels
        labels = channel_labels({str(k): v for k, v in self.slot_frequency.items()})
        selected, extra = iq_trigger.parse_targets(freq_text)
        chosen = [slot for slot in selected if slot in self.slot_frequency]
        trigger = dict(on=on, user_codes=','.join(map(str, user_codes)),
                       frequencies=iq_trigger.format_targets(freq_text),
                       keep=keep, range=list(iq_trigger.KEEP_RANGE), last=self.iq_trigger_last,
                       channels=[dict(slot=slot, mhz=hz / 1e6, active=slot in self.iq_open_slots,
                                      label=labels.get(slot, f'CH{slot:02d}'))
                                 for slot, hz in sorted(self.slot_frequency.items())],
                       selected=selected,
                       selected_user_codes=list(user_codes),
                       seen_user_codes=[dict(code=code, slot=slot) for code, slot in
                                        reversed(list(self.iq_seen_user_codes.items()))],
                       extra_frequencies=', '.join(f"{hz / 1e6:.6f}".rstrip('0').rstrip('.') for hz in extra),
                       summary=iq_trigger.summary_text(user_codes, chosen, extra, labels),
                       warning=iq_trigger.warning_text(on, user_codes, chosen, extra))
        return dict(seconds=seconds, range=iq_capture.SECONDS_RANGE, can=local and not self.capture['active'],
                    active=self.capture['active'], text=text, label=iq_capture.LABEL, tip=iq_capture.TIP,
                    trigger=trigger)

    def _capture_tick(self):
        """Follow the backend's {"iq_capture": ...} reports (MainWindow._poll_iq_capture)."""
        if self.follower_inbox is not None:
            return
        from app import iq_capture
        state = getattr(getattr(self.supervisor, 'aggregator', None), 'iq_capture', None) if self.supervisor else None
        shown = iq_capture.state_text(state)
        if shown is None:
            return
        text, recording = shown
        if recording and (text != self.capture['text'] or not self.capture['active']):
            self.capture = dict(active=True, text=text)
            self._publish_status()
        elif not recording and self.capture['active']:
            self.capture = dict(active=False, text=text)
            self.message = f"受信信号を記録しました: {state.get('path')}"
            self._publish_status()

    # --- データ受信の解析 (DqpskAnalysis in app/dqpsk_controls.py; native_ui/src/dqpsk_window.cpp) ---------
    def _dqpsk_view_status(self):
        from app import dqpsk_analysis as da
        view = self.dqpsk_view
        if view is None:
            return dict(open=False)
        session = view['session']
        states = [session['state']] if session else list(self._dqpsk_states.values())
        rows = []
        for state in states:
            try:
                rows.append(dict(values=da.row_values(state), details=da.details(state)))
            except (KeyError, TypeError, ValueError):
                continue   # a state without a frequency is not shown
        message = view['message']
        return dict(open=True, title=da.TITLE, headers=list(da.HEADERS), note=da.NOTE, messages_tip=da.MESSAGES_TIP,
                    empty=da.EMPTY_TEXT, whole=da.WHOLE_SESSION, saved=session is not None,
                    mode=session['folder'] if session else da.LIVE_TEXT, rows=rows,
                    messages=[da.message_label(event) for event in view['events']], message=message,
                    message_details=da.details(view['events'][message]) if 0 <= message < len(view['events']) else '')

    def _dqpsk_view_tick(self, now):
        """Live receiver states (aggregator.dqpsk) for the open window, at most once a second."""
        if self.dqpsk_view is None or now - self._dqpsk_published < 1.:
            return
        aggregator = getattr(self.supervisor, 'aggregator', None) if self.supervisor is not None else None
        states = dict(getattr(aggregator, 'dqpsk', None) or {})
        if states != self._dqpsk_states:
            self._dqpsk_states = states
            self._dqpsk_published = now
            if self.dqpsk_view['session'] is None:
                self._publish_status()

    # --- ゲイン比較 (app/gain_compare_dialog.py; native_ui/src/compare_window.cpp) ---------------
    def _compare_status(self):
        from app import gain_compare as gc
        form = self.compare_form
        return dict(self.compare_view, running=self.compare_run is not None, form=form,
                    total=gc.total_text(form['candidates'], form['dwell_min'], form['rounds']),
                    can_run=self._compare_can_run(), intro=gc.INTRO, headers=list(gc.HEADERS), table_tip=gc.TABLE_TIP,
                    candidates_tip=gc.CANDIDATES_TIP, dwell_tip=gc.DWELL_TIP, rounds_tip=gc.ROUNDS_TIP,
                    dwell_range=gc.DWELL_RANGE, rounds_range=gc.ROUNDS_RANGE)

    def _compare_can_run(self):
        """As MainWindow's host.running(): receiving locally or as a server (an IP client has no SDR)."""
        return self.state == 'running' and (self.mock or self.supervisor is not None) and self._rf_values()['mode'] != 'client'

    def _compare_start(self):
        from app import gain_compare as gc
        if self.compare_run is not None:
            raise ValueError('比較は既に実行中です。')
        if not self._compare_can_run():
            raise ValueError('受信を開始してから実行してください。')
        form = self.compare_form
        settings = gc.check_start(form['candidates'])
        self._compare_settings = settings
        self.compare_run = gc.GainCompareRun(settings, form['dwell_min'] * 60, form['rounds'])
        self.compare_view = dict(status='', rows=[], best=None, summary='', analysing=False, labels=[])
        self._compare_next = 0.
        self._compare_tick(time.monotonic())

    def _compare_gain(self, setting):
        """Switch live (MainWindow._apply_compare_gain): 自動 means whatever the panel's 方式 says."""
        if not self.mock:
            self._retry['gain'] = (bool(setting.auto), float(setting.gain_db), self.hardware_agc, None)
        label = setting.label
        if setting.auto:
            label += '・受信機のAGC' if self.hardware_agc else '・ソフト自動調整'
        self.message = f'ゲイン比較: {label} で受信しています'

    def _compare_tick(self, now):
        """Once a second on the owner loop: step the run, collect the finished analysis."""
        if self.follower_inbox is not None:   # the C++ controller runs the comparison
            return
        done, self._compare_done = self._compare_done, None
        if done is not None:
            from app import gain_compare as gc
            message, results, path, error = done
            if error is not None:
                self.compare_view.update(status=f'{message} 集計できませんでした: {error}', analysing=False)
            else:
                self.compare_view = dict(status=message + ' 元のゲイン設定に戻しました。', rows=gc.result_rows(results),
                                         best=gc.best_index(results), summary=gc.summary_text(message, results, path),
                                         analysing=False, labels=[r.label for r in results])
            self._publish_status()
        run = self.compare_run
        if run is None or now < self._compare_next:
            return
        self._compare_next = now + 1.
        if not self._compare_can_run():
            self._compare_finish('受信が止まったため中止しました。')
            return
        from app import gain_compare as gc
        aggregator = getattr(self.supervisor, 'aggregator', None) if self.supervisor is not None else None
        setting = run.tick(now, floor_db=gc.spectrum_floor_db(getattr(aggregator, 'spectrum', None)))
        if setting is not None:
            self._compare_gain(setting)
        if run.finished:
            self._compare_finish('比較が終わりました。')
            return
        self.compare_view['status'] = gc.progress_text(run, now)
        self._publish_status()

    def _compare_finish(self, message):
        """Back to the user's gain, then analyse the windows on a worker."""
        from app import gain_compare as gc
        run, self.compare_run = self.compare_run, None
        if self.state == 'running' and not self.mock:
            self._retry['gain'] = (self.auto_gain, self.gain, self.hardware_agc, self.hackrf_gains)
        if self.message.startswith('ゲイン比較:'):
            self.message = ''
        self.compare_view.update(status=message + ' 元のゲイン設定に戻しました。集計しています…', analysing=True)
        self._publish_status()
        if run is None:
            return
        windows, data_dir = list(run.windows), self._data_dir()

        def work():
            try:
                results = gc.analyze(data_dir, windows)
                path = gc.save_results(Path(data_dir) / 'gain_compare', windows, results)
                self._compare_done = (message, results, path, None)
            except Exception as exc:   # show it instead of losing the run silently
                self._compare_done = (message, [], None, exc)
        threading.Thread(target=work, name='gain-compare', daemon=True).start()

    # --- アイパターン (app/eye_pattern_window.py; the window itself is native_ui/src/eye_window.cpp) ---
    def _eye_labels(self):
        """Backend channel index (slot - 1) -> (label, Hz) of the cards' raster."""
        from core.rf.channel_plan import channel_labels
        raster = {c.slot: int(round(c.frequency)) for c in self.channels}
        labels = channel_labels(raster)
        return {slot - 1: (labels[slot], frequency) for slot, frequency in raster.items()}

    def _eye_raster_key(self):
        ordered = sorted(int(round(c.frequency)) for c in self.channels)
        return f'{ordered[0]}_{len(ordered)}' if ordered else 'none'

    def _eye_preference(self, key):
        default, kind, low, _high = EYE_PREFERENCES[key]
        value = self.preferences.get(f'eye/{key}', default)
        if kind is bool:
            return value if isinstance(value, bool) else str(value).lower() in ('true', '1')
        if kind is int:
            try:
                return int(str(value))
            except ValueError:
                return default
        return value if value in low else default

    def _eye_selection(self):
        labels = self._eye_labels()
        value = self.preferences.get(f'eye/channels/{self._eye_raster_key()}', None)
        if value is None:
            return sorted(labels)   # every channel until the user chooses
        try:
            chosen = {int(part) for part in str(value).split(',') if part}
        except ValueError:
            return sorted(labels)
        return sorted(chosen & set(labels))

    def _eye_source(self):
        """ok / stopped / client (frame delivery: no waveform) / server: what the backend can draw."""
        if self.state not in ('running', 'starting'):
            return 'stopped'
        if self.mock:
            return 'ok'
        mode = self._rf_values()['mode']
        if mode == 'server':
            return 'server'
        from core.rf.remote_iq import FRAME_FORMAT
        return 'client' if mode == 'client' and self.remote_format == FRAME_FORMAT else 'ok'

    def _eye_status(self):
        if not self.eye_open:
            return dict(open=False)
        prefs = {key: self._eye_preference(key) for key in EYE_PREFERENCES}
        return dict(open=True, source=self._eye_source(), selection=self._eye_selection(),
                    labels=[[index, label, frequency] for index, (label, frequency) in sorted(self._eye_labels().items())],
                    keep_choices=[list(item) for item in EYE_KEEP_CHOICES], **prefs)

    def _eye_tick(self):
        """Tell the backend the wanted channels, relay new eyes and the OPEN channels (kind 3)."""
        if self.follower_inbox is not None:   # the C++ controller draws the eye patterns
            return
        source = self._eye_source()
        if self._eye_pending and source == 'ok':
            wanted = (tuple(self._eye_selection()), self._eye_preference('include_idle')) if self.eye_open else ((), False)
            send = getattr(self.supervisor, 'set_eye_channels', None) if self.supervisor is not None else None
            if self.mock or (send is not None and send(*wanted)):
                self._eye_pending = False
        if not self.eye_open or source != 'ok' or self.state != 'running':
            return
        import numpy as np
        from core.rf.eye_pattern import decode_payload
        if self.mock:
            eyes = self._mock_eyes()
        else:
            eyes = getattr(getattr(self.supervisor, 'aggregator', None), 'eye', None) or {}
        selection = set(self._eye_selection())
        records = []
        for index, (serial, payload) in list(eyes.items()):
            if self._eye_seen.get(index) == serial:
                continue
            self._eye_seen[index] = serial
            decoded = decode_payload(payload)
            if decoded is None or index not in selection:
                continue
            image, figures = decoded
            height, width = image.shape
            records.append(struct.pack('<HHHffffB', index, width, height, figures['open'], figures['spread'],
                                       figures['offset_hz'], figures['range'], int(figures['active']))
                           + np.ascontiguousarray(image, dtype=np.uint8).tobytes())
        calls = tuple(sorted(c.slot - 1 for c, receiving in zip(self.channels, self._cells_receiving()) if receiving))
        if not records and calls == self._eye_calls:
            return
        self._eye_calls = calls
        body = struct.pack('<BH', 1, len(calls)) + struct.pack(f'<{len(calls)}H', *calls) + \
            struct.pack('<H', len(records)) + b''.join(records)
        stream_recorder.record(stream_recorder.UI_EYE, body)
        data = packet(3, body)
        with self.lock:
            self.eye_bytes = data
            self.eye_sequence += 1

    def _cells_receiving(self):
        return self._last_receiving or (False,) * len(self.channels)

    def _mock_eyes(self):
        """Mock receiver: eyes of the receiving channels every 0.25 s, cleaner on lower channels."""
        import numpy as np
        from core.rf.eye_pattern import eye_image_python, eye_payload
        eyes, serial, due = self._mock_eye
        now = time.monotonic()
        if now < due:
            return eyes
        rng = np.random.default_rng(int(now * 4))
        selection = set(self._eye_selection())
        for c, receiving in zip(self.channels, self._cells_receiving()):
            index = c.slot - 1
            if not receiving or index not in selection:
                continue
            sps = 26
            symbols = rng.choice((-3., -1., 1., 3.), 480)
            trace = np.convolve(np.repeat(symbols, sps), np.hanning(sps) / np.hanning(sps).sum(), mode='same')
            noise = 0.15 + 0.6 * ((index * 37) % 97) / 97.
            eye = eye_image_python(trace + rng.normal(0., noise, trace.size) + 0.1, sps)
            if eye is not None:
                serial += 1
                eyes[index] = (serial, eye_payload(eye, True)['eye'])
        self._mock_eye = (eyes, serial, now + 0.25)
        return eyes

    def _rf_values(self):
        from app import rf_settings
        read = watch_logic.rf_read if watch_logic.settings_available() else rf_settings.read   # C: native_ui/src/settings_logic.c
        return read(lambda name, default: self.preferences.get(name, default))

    def _rf_status(self):
        from app import rf_settings
        values = self._rf_values()
        network = getattr(getattr(self.supervisor, 'aggregator', None), 'rf_network', None) if self.supervisor else None
        native = watch_logic.settings_available()
        hint, host_tip = (watch_logic.rf_hint, watch_logic.rf_host_tip) if native else (rf_settings.hint, rf_settings.host_tip)
        return dict(values, hint=hint(values['mode'], values['iq_format']), host_tip=host_tip(values['mode']),
                    modes=[list(item) for item in rf_settings.MODES], formats=[list(item) for item in rf_settings.IQ_FORMATS],
                    mode_tip=rf_settings.MODE_TIP, correct_tip=rf_settings.CORRECT_TIP, format_tip=rf_settings.FORMAT_TIP,
                    network=network if isinstance(network, dict) else None, remote_format=self.remote_format)

    def _dqpsk_values(self):
        from app import dqpsk_settings
        read = watch_logic.dqpsk_read if watch_logic.settings_available() else dqpsk_settings.read
        return read(lambda name, default: self.preferences.get(name, default))

    def _band_reception(self, band_key=None):
        """What the profile says to receive and keep on a band (core.rf.reception_plan.Resolved, the switches)."""
        from core.rf import reception_plan
        from core.rf.channel_plan import BANDS_BY_KEY
        key = self.band if band_key is None else band_key
        band = BANDS_BY_KEY.get(key) if key else None
        plan = reception_plan.load_or_default(self.profile) if self.profile else reception_plan.ReceptionPlan()
        frequency = band.channels[0].frequency_hz if band is not None and band.channels else None
        return reception_plan.resolve(plan, band, frequency)

    def _reception_signature(self, band_key=None):
        """The switches a running backend cannot change without a restart: 4値FSK, DQPSK, the channel IQ."""
        resolved = self._band_reception(band_key)
        return (resolved.fsk, resolved.dqpsk, resolved.iq_channel)

    def _effective_dqpsk_values(self):
        """データ受信 with the band's switches: DQPSK on for the band watches all its channels."""
        values = dict(self._dqpsk_values())
        resolved = self._band_reception()
        if resolved.dqpsk:
            values.update(enabled=True, scan=True)
        values['save_iq'] = values['save_iq'] and resolved.iq_channel
        return values

    def _profile_tools(self):
        from app.config_preview import list_device_presets, preview_config
        from app.profile_store import device_serial, is_managed_profile
        driver = self.sdr_settings.get('driver') or 'rtlsdr'
        serial = device_serial(self.sdr_settings.get('device_args')) if self.profile else None
        device = (f'{driver}・シリアル {serial}' if serial else f'{driver}（つながっている最初の1台）' if self.profile
                  else '既定の設定（機器は指定なし）')
        try:
            stamp = Path(self.profile).stat().st_mtime_ns if self.profile else None
        except OSError:
            stamp = None
        key = (self.profile, stamp, self.band, self.freq_err)
        if key != self._preview_key:   # read the profile again only when something it depends on changed
            preview = preview_config(self.profile or '', freq_err_offset_override=self.freq_err, band=self.band or None)
            if not preview.ok:
                self._preview = dict(summary='', note=preview.error, level='error')
            else:
                self._preview = dict(summary=preview.summary, level='warn' if preview.warnings else 'ok',
                                     note='⚠ ' + '\n⚠ '.join(preview.warnings) if preview.warnings else '')
            self._preview_key = key
        # The status goes out several times a second: read the presets again only when a file in the folder
        # was added, removed or changed, and resolve the profile's folder once per profile.
        devices = self.app_root / 'devices'
        try:
            preset_key = tuple(sorted((entry.name, entry.stat().st_mtime_ns, entry.stat().st_size)
                                      for entry in os.scandir(devices) if entry.name.lower().endswith('.toml')))
        except OSError:
            preset_key = None
        cached = getattr(self, '_presets_cache', None)
        if preset_key is None or cached is None or cached[0] != preset_key:
            cached = self._presets_cache = (preset_key, [
                dict(name=preset.name, path=str(preset.path), description=preset.description)
                for preset in list_device_presets(devices)])
        presets = [dict(item) for item in cached[1]]
        managed_key = (self.profile, self.profile_directory)
        managed = getattr(self, '_managed_cache', None)
        if managed is None or managed[0] != managed_key:
            managed = self._managed_cache = (managed_key, bool(self.profile) and is_managed_profile(
                self.profile, self.profile_directory))
        reception_key = (self.profile, stamp, self.band)
        if getattr(self, '_reception_key', None) != reception_key:   # 受信方式 tab: only when the profile or band changed
            from core.rf.reception_plan import overview
            self._reception_key, self._reception = reception_key, overview(self.profile, self.band or None)
        return dict(managed=managed[1], reception=self._reception,
                    device=device, serial=serial, presets=presets, detect=self.sdr_detect,
                    preview=self._preview, backend_args=str(self.preferences.get('backend_args', '') or ''))

    def _select_profile(self, path):
        """Use ``path`` (a new, renamed or opened profile; '' for none) as the 'profile' action does."""
        old = self.profile
        self.profile = str(path) if path else ''
        try:
            self._configure()
        except Exception:
            self.profile = old
            self._configure()
            raise
        self.preferences.set('profile_path', self.profile)
        self._publish_idle()

    def _profile_name(self, request):
        from app.profile_store import profile_name_error
        name = request.get('name')
        if not isinstance(name, str):
            raise ValueError('プロファイル名を入力してください。')
        name = name.strip()
        error = profile_name_error(name, self.profile_directory)
        if error:
            raise ValueError(error)
        return name

    def _detect_start(self, purpose):
        from app.config_preview import detect_sdrs
        if self.sdr_detect['running']:
            return
        if self.mock:
            self.sdr_detect = dict(running=False, purpose=purpose, devices=[], error='模擬モードではSDRを検出しません。', note='')
            return
        self.sdr_detect = dict(running=True, purpose=purpose, devices=[], error='', note='')

        def work():
            try:
                devices, error = detect_sdrs()
            except Exception as exc:
                devices, error = None, str(exc)
            self._sdr_result = (purpose, devices, error)

        threading.Thread(target=work, name='sdr-detect', daemon=True).start()

    def _detect_tick(self):
        """Report a finished detection (MainWindow._detect_sdrs / _assign_device texts)."""
        result, self._sdr_result = self._sdr_result, None
        if result is None:
            return
        purpose, devices, error = result
        listed = [dict(driver=d.driver, label=d.label, serial=d.serial) for d in devices or []]
        note = ''
        driver = self.sdr_settings.get('driver') or 'rtlsdr'
        if devices is None:
            pass
        elif purpose == 'assign':
            listed = [d for d in listed if d['driver'] == driver and d['serial']]
            if not listed:
                error = (f'このプロファイルの種類（{driver}）で、シリアル番号を持つ機器が見つかりません。\n'
                         '接続と、他のプログラムが使っていないかを確認してください。' + (f'\n\n{error}' if error else ''))
        elif not devices:
            error = error or 'RTL-SDR / HackRFの機器が見つかりません。'
        elif self.profile:
            present = {d.driver for d in devices}
            note = (f'プロファイルの種類（{driver}）の機器がつながっています。' if driver in present else
                    f'⚠ プロファイルの種類（{driver}）の機器が見つかりません（見つかった種類: {", ".join(sorted(present))}）。')
        self.sdr_detect = dict(running=False, purpose=purpose, devices=listed, error=error or '', note=note)
        self._publish_status()

    # --- データ整理 (DataCleanupWindow / AutoCleaner) --------------------------------------------
    def _cleanup_layout(self):
        from core.audio.data_cleanup import DataLayout
        from core.audio.data_paths import resolve_data_dir
        dqpsk = str(self.preferences.get('dqpsk/directory', 'data/dqpsk') or 'data/dqpsk')
        return DataLayout(self.audio.data_dir, resolve_data_dir(dqpsk, self.app_root))

    def _cleanup_policy(self):
        from app.data_cleanup_service import policy_from
        return policy_from(lambda name, default: self.preferences.get(name, default))

    def _cleanup_refresh(self):
        from core.audio import data_cleanup as dc
        self.cleanup_inventory = dc.Inventory(self._cleanup_layout())

    def _cleanup_start(self, plan, automatic):
        """Move ``plan`` [(kind, day)] to the recycle bin on a worker; the owner loop reports the result."""
        from core.audio import data_cleanup as dc
        if not self._cleanup_allowed:
            raise ValueError('模擬モードではデータを削除しません。')
        if not plan or not self.cleanup_lock.acquire(blocking=False):
            return False
        layout = self._cleanup_layout()

        def work():
            try:
                result = dc.clean(layout, plan)
            except Exception as exc:   # no recycle bin, …
                result = {'moved': [], 'errors': [('', str(exc))], 'skipped': 0, 'files': 0, 'bytes': 0}
            finally:
                self.cleanup_lock.release()
            result['automatic'] = automatic
            self.cleanup_result = result

        self.cleanup_message = 'ごみ箱へ移しています…'
        threading.Thread(target=work, name='data-cleanup', daemon=True).start()
        return True

    def _cleanup_tick(self, now):
        """The automatic clean-up when it is due, and a finished clean's report."""
        from app.data_cleanup_service import failure_detail, summary_text
        from core.audio import data_cleanup as dc
        result, self.cleanup_result = self.cleanup_result, None
        if result is not None:
            text = summary_text(result)
            if result.get('automatic'):
                self.preferences.set('cleanup/last_run', time.strftime('%Y-%m-%d %H:%M') + '\u3000' + text)
                self.message = '自動削除: ' + text
            self.cleanup_message = text + (('\n' + failure_detail(result)) if result['errors'] else '')
            if self.cleanup_open:
                self._cleanup_refresh()
            self._publish_status()
        if not self._cleanup_allowed or now < self._cleanup_next:
            return
        self._cleanup_next = now + 3600
        enabled, policy = self._cleanup_policy()
        if enabled and policy.active():
            plan = dc.plan_auto(dc.Inventory(self._cleanup_layout()), policy)
            self._cleanup_start(plan, automatic=True)

    def _cleanup_status(self):
        from app import data_cleanup_service as service
        from core.audio import data_cleanup as dc
        enabled, policy = self._cleanup_policy()
        result = dict(open=self.cleanup_open, auto=enabled, keep_days=dict(policy.keep_days),
                      cap_gb=round(policy.cap_bytes / (1 << 30), 1), cap_kinds=list(policy.cap_kinds),
                      last_run=str(self.preferences.get('cleanup/last_run', '') or ''), busy=self.cleanup_lock.locked(),
                      message=self.cleanup_message, allowed=self._cleanup_allowed,
                      kinds=[[kind, dc.KIND_LABELS[kind], service.KIND_SHORT[kind]] for kind in dc.KINDS])
        inventory = self.cleanup_inventory
        if not self.cleanup_open or inventory is None:
            return result
        plan = dc.plan_auto(inventory, policy) if policy.active() else []
        rows = []
        for day in inventory.days():
            usage = {kind: inventory.usage(kind, day) for kind in dc.KINDS}
            rows.append(dict(day=day, counts={kind: u.count for kind, u in usage.items()},
                             bytes={kind: u.bytes for kind, u in usage.items()},
                             sizes={kind: dc.format_bytes(u.bytes) for kind, u in usage.items()},
                             total=dc.format_bytes(sum(usage[k].bytes for k in service.CAP_KINDS))))
        result.update(folder=inventory.layout.data_dir if hasattr(inventory, 'layout') else str(self.audio.data_dir),
                      total=service.total_text(inventory), rows=rows, preview=service.plan_preview(inventory, policy, plan),
                      plan=[list(item) for item in plan], plan_lines=service.plan_lines(inventory, plan))
        return result

    def _cleanup_selection(self, items):
        if not isinstance(items, list) or len(items) > 100000:
            raise ValueError('Invalid selection')
        from core.audio import data_cleanup as dc
        selection = []
        for item in items:
            if (not isinstance(item, list) or len(item) != 2 or item[0] not in dc.KINDS or not isinstance(item[1], str)
                    or len(item[1]) != 10):
                raise ValueError('Invalid selection')
            if self.cleanup_inventory is not None and self.cleanup_inventory.targets(item[0], item[1]):
                selection.append((item[0], item[1]))
        return selection

    # --- レポート出力 (UsageReportDialog) ------------------------------------------------------
    def _report_collect(self):
        from app import usage_report
        first, last = self.usage_report['first'], self.usage_report['last']
        since, until = usage_report.day_range(first, last)
        if watch_logic.report_available():   # collected in C (native_ui/src/usage_report.c): (since, until, NativeReport)
            return since, until, watch_logic.NativeReport(self.usage.log_dir(), since, until, self.usage.monitor.rules,
                                                          self.usage.aliases)
        calls = usage_report.read_logged_calls(self.usage.log_dir(), since, until)
        stations, unknown = usage_report.build_report(calls, self.usage.monitor.rules, self.usage.aliases)
        return since, until, calls, stations, unknown

    def _report_status(self):
        from app import usage_report
        report = self.usage_report
        collected = self._report_collect()
        stamp = usage_report.period_text(collected[0], collected[1]).replace(' ～ ', '_')
        return dict(preset=report['preset'], first=report['first'].isoformat(), last=report['last'].isoformat(),
                    summary=(collected[2].summary() if len(collected) == 3 else usage_report.report_summary(*collected)),
                    folder=str(self.usage.log_dir()),
                    name=f'usage_report_{stamp}')

    def _report_period(self, request):
        """(preset, first, last) from a request: a preset name, or 期間を指定 with YYYY-MM-DD dates."""
        import datetime
        from app import usage_report
        preset = request.get('preset', '直近7日')
        if preset not in usage_report.PRESETS:
            raise ValueError('Invalid report period')
        if preset != '期間を指定':
            first, last = usage_report.preset_dates(preset)
        else:
            try:
                first, last = (datetime.date.fromisoformat(request.get(key, '')) for key in ('first', 'last'))
            except (TypeError, ValueError):
                raise ValueError('日付は YYYY-MM-DD で指定してください。') from None
        first, last = sorted((first, last))
        return dict(preset=preset, first=first, last=last)

    # --- 許可設定 (UsageMonitorWindow rules tab) -------------------------------------------
    def _rules_loaded_text(self, errors=()):
        path = self.usage.rules_path()
        text = (f'{len(self.usage.monitor.rules)}件を読み込みました（{path}）' if path.exists()
                else f'許可リストは未作成です（保存先: {path}）')
        return dict(text=text + ('\n読み込めなかった行: ' + ' / '.join(errors) if errors else ''), error=bool(errors))

    def _reload_rules(self, note=''):
        _rules, errors, _changed = self.usage.load_rules()
        self.rules_version += 1
        self.rules_status = self._rules_loaded_text(errors)
        if note:
            self.rules_status['text'] += f'　— {note}'

    def _rules_view(self):
        """The permit list in use, with each CSM's alias, call count and last call (表示のみの列)."""
        from app.usage_monitor import format_last_call
        usage = self.usage
        rows = [[*rule.cells(), rule.registered or None] for rule in usage.monitor.rules]
        info = {}
        for rule in usage.monitor.rules:
            count, last = usage.stats.get(rule.csm)
            info[rule.csm] = [usage.aliases.get(rule.csm, ''), count, format_last_call(last)]
        examples = ', '.join(c.label.replace(' CH', '') for c in self._usage_columns()[:6])
        return dict(version=self.rules_version, saves=self.rules_saves, rows=rows, info=info, status=self.rules_status,
                    path=str(usage.rules_path()), ch_example=f'例: {examples} …' if examples else '')

    def _save_rules(self, rows):
        """Validate and save the window's table (UsageMonitorWindow._table_rules / _save_rules)."""
        from app.usage_monitor import PermitRule, save_rules
        if not isinstance(rows, list) or len(rows) > 10000:
            raise ValueError('Invalid permit list')
        rules, errors = [], []
        for number, row in enumerate(rows, 1):
            if (not isinstance(row, list) or len(row) != RULE_FIELDS + 1
                    or not all(isinstance(cell, str) and len(cell) <= 512 for cell in row[:RULE_FIELDS])
                    or not (row[RULE_FIELDS] is None or isinstance(row[RULE_FIELDS], str))):
                raise ValueError('Invalid permit list row')
            csm, uc, key, ch, secret, note = row[:RULE_FIELDS]
            registered = row[RULE_FIELDS]
            if not any(text.strip() for text in (csm, uc, key, ch, note)):
                continue
            try:
                rule = PermitRule.parse(csm, uc, key, ch, secret, note, registered or '')
                rules.append(rule if registered is not None else rule.registered_from())
            except ValueError as exc:
                errors.append(f'{number}行目: {exc}')
        if errors:
            self.rules_status = dict(text='保存していません。\n' + '\n'.join(errors), error=True)
            return False
        path = self.usage.rules_path()
        try:
            save_rules(path, rules)
        except OSError as exc:
            self.rules_status = dict(text=f'保存できませんでした: {exc}', error=True)
            return False
        self.usage.monitor.set_rules(rules)
        self.usage.rules_stamp = self.usage.file_stamp()
        self.rules_version += 1
        self.rules_status = dict(text=f'{len(rules)}件を保存して適用しました（{path}）', error=False)
        return True

    def _congestion_status(self, view, now):
        """The 混雑度 tab (UsageMonitorWindow._render_congestion): rows sorted and filtered, minute strips averaged
        into at most CONGESTION_BINS columns (percent, -1 = not watched)."""
        import numpy as np
        usage = self.usage
        minutes = view['range']
        loads = usage.tracker.loads(now, minutes) if usage.channel_ids else []
        rows = [(usage.labels.get(load.channel_id, str(load.channel_id)), load, load.channel_id in usage.open_ids)
                for load in loads]
        if view['active_only']:
            rows = [row for row in rows if row[1].calls or row[1].average > 0 or row[2]]
        if view['sort'] == 'average':
            rows.sort(key=lambda row: (-row[1].average, row[1].channel_id))
        elif view['sort'] == 'now':
            rows.sort(key=lambda row: (-row[1].now, -row[1].average, row[1].channel_id))
        bins = min(CONGESTION_BINS, minutes)
        edges = [round(minutes * i / bins) for i in range(bins + 1)]

        def strip(shares):
            out = []
            for start, end in zip(edges, edges[1:]):
                part = shares[start:end]
                watched = part[~np.isnan(part)]
                out.append(int(round(float(watched.mean()) * 100)) if watched.size else -1)
            return out

        percent = lambda value: round(value * 100)
        busiest = max(loads, key=lambda load: load.average, default=None)
        used = [load for load in loads if load.calls or load.average > 0]
        return dict(range=minutes, edges=edges, start=(int(now) // 60 - minutes + 1) * 60, onair=len(usage.open_ids),
                    busiest=usage.labels.get(busiest.channel_id, busiest.channel_id) if busiest and busiest.average > 0 else '—',
                    busiest_avg=f'{percent(busiest.average)}%' if busiest and busiest.average > 0 else '—',
                    overall=f'{percent(sum(load.average for load in used) / len(used))}%' if used else '—',
                    calls=sum(load.calls for load in loads),
                    rows=[dict(label=label, receiving=receiving, now=percent(load.now), average=percent(load.average),
                               peak=percent(load.peak), low=percent(load.low), calls=load.calls, noise=percent(load.noise),
                               peak_minute=time.strftime('%H:%M', time.localtime(load.peak_minute)) if load.peak_minute else '-',
                               minutes=strip(np.asarray(load.minutes, dtype=float)))
                          for label, load, receiving in rows])

    def _perf_enabled(self):
        return str(self.preferences.get('perf_monitor/on', False)).lower() in ('true', '1')

    def _perf_notify(self):
        return str(self.preferences.get('perf_monitor/notify', True)).lower() in ('true', '1')

    def _perf_tick(self, now, spectrum=None, timing=None, channels=None):
        """Measure once a second while the monitor is on (CPU sampling and a log read cost CPU)."""
        if self.follower_inbox is not None or not self._perf_enabled() or now - self._perf_at < PERF_INTERVAL_SEC:   # the C++ controller measures beside a follower
            return
        self._perf_at = now
        roles = dict(getattr(self.supervisor, 'process_pids', {}) or {}) if self.supervisor is not None else {}
        roles['controller'] = os.getpid()
        if self.window_pid:
            roles['gui'] = self.window_pid
        snapshot = self.perf.update(now, spectrum, running=True, roles=roles, timing=timing, channels=channels)
        self.perf_snapshot = snapshot
        quality_alert = self.perf.quality_alert(now, snapshot)
        if quality_alert and self._perf_notify():
            if quality_alert == 'low':
                self._notify('受信品質が下がっています', f'{snapshot.quality.value}（直近5分）。{snapshot.diagnosis}', category='quality')
            else:
                self._notify('受信品質が戻りました', snapshot.quality.value, category='quality')
        alert = self.perf.alert(now, snapshot)
        if alert and self._perf_notify():
            if alert == 'bad':
                self._notify('処理落ちしています', f'RF処理が実時間の {snapshot.rf.value} です（取りこぼしあり）。'
                                                   '処理状況モニタで原因を確かめてください。', category='perf')
            else:
                self._notify('処理落ちが解消しました', f'RF処理 {snapshot.rf.value}', category='perf')
        self._publish_status()

    def _perf_status(self):
        from app import perf_monitor as pm
        result = dict(enabled=self._perf_enabled(), notify=self._perf_notify(), measuring=self.measuring_breakdown,
                      log_path=str(pm.LOG_PATH), gui_warn=pm.GUI_WARN_SEC, gui_bad=pm.GUI_BAD_SEC)
        snapshot = self.perf_snapshot
        if not result['enabled'] or self.state != 'running' or snapshot is None:
            return result
        now = time.monotonic()
        item = lambda value: None if value is None else dict(level=value.level, value=value.value, detail=value.detail, word=value.word)
        cpu = item(snapshot.cpu)
        if snapshot.cpu_roles:   # readable process names instead of the role keys (backend, gui, ...)
            labels = {**pm.PROCESS_LABELS, 'gui': '画面', 'controller': '管理'}
            cpu['detail'] = 'PC全体。プロセス別（1コア=100%）: ' + '・'.join(
                f'{labels.get(name, name)} {value:.0f}%' for name, value in sorted(snapshot.cpu_roles.items(), key=lambda kv: -kv[1]))
        result.update(rf=item(snapshot.rf), audio=item(snapshot.audio), cpu=cpu,
                      quality=item(snapshot.quality), load=item(snapshot.load), diagnosis=snapshot.diagnosis,
                      cause=dict(zip(('kind', 'word'), self.perf.cause(snapshot))),
                      rf_ratio=snapshot.rf_ratio, cpu_total=snapshot.cpu_total,
                      history=[[round(now - at, 1), None if rf is None else round(rf * 100, 1),
                                None if cpu is None else round(cpu, 1), None if backend is None else round(backend, 1)]
                               for at, rf, cpu, backend in self.perf.history],
                      breakdown=[[label, round(lag), round(gc_ms), None if slowest is None else [slowest[0], round(slowest[1])], extra]
                                 for label, lag, gc_ms, slowest, extra in self.perf.breakdown.rows()],
                      stall_warn_ms=pm.STALL_EVENT_MS,
                      stalls=[[time.strftime('%H:%M:%S', time.localtime(at)), text]
                              for at, text in list(self.perf.breakdown.events)[-PERF_LOG_LINES:]],
                      audio_log=[line for _, _, line in list(self.perf.audio.events)[-PERF_LOG_LINES:]])
        return result

    def _send_call_channels(self):
        if self.state == 'running' and self.supervisor is not None and not self.hackrf_gains:
            self.supervisor.set_call_channels(*self._call_channels())

    def _require_profile(self, stopped=False):
        if not self.profile:
            raise ValueError('プロファイルを選んでから設定してください（機器ごとの値はプロファイルに保存します）。')
        if stopped and self.state != 'stopped':
            raise ValueError('受信を停止してから変更してください。')

    def _save_auto_correction(self):
        """On stop: keep the last automatically applied correction for next time (MainWindow._save_auto_correction)."""
        state = self.freq_estimate
        if not state or not state.get('auto') or not self.profile:
            return
        from app.profile_store import write_freq_err_offset
        applied = int(round(state['applied_hz'] / self._freq_scale(self.estimate_band)))
        if self.freq_err == applied:
            return
        try:
            write_freq_err_offset(self.profile, applied)
        except OSError:
            return
        self.freq_err = applied
        self.message = f'自動補正の値 {applied:+d} Hz をプロファイルに保存しました。' + self._remember_calibration(applied)

    def _remember_calibration(self, value):
        """Also keep the correction for the unit the profile names (core.rf.device_calibration).

        Returns a sentence for the status message ('' when the profile names no unit)."""
        from core.rf.backend_config import load_config_file
        from core.rf.device_calibration import device_serial, save_offset_hz
        try:
            sdr = load_config_file(self.profile).sdr
            if save_offset_hz(sdr, value):
                return f'（シリアル {device_serial(sdr.device_args)} の機器の補正値としても記憶しました）'
        except (OSError, ValueError):
            pass
        return ''

    @staticmethod
    def _config_for(args):
        """The BackendConfig the RF backend resolves from these arguments (main_window._config_from_backend_args)."""
        import argparse
        from core.rf.backend_config import add_config_arguments, load_config
        parser = argparse.ArgumentParser(add_help=False)
        add_config_arguments(parser)
        parsed, _ = parser.parse_known_args(args)
        return load_config(parsed)

    def _band_name(self):
        from core.rf.channel_plan import BANDS_BY_KEY
        return BANDS_BY_KEY[self.band].name if self.band else '帯域：プロファイルの設定'

    def _patrol_status(self):
        from dataclasses import asdict
        from app.band_patrol import DWELL_RANGE, HANG_RANGE, MAX_STAY_RANGE, NOTE, load_patrol
        from core.rf.channel_plan import BANDS
        return dict(asdict(load_patrol(self.preferences)), all_bands=[[band.key, band.name] for band in BANDS],
                    dwell_range=DWELL_RANGE, hang_range=HANG_RANGE, max_stay_range=MAX_STAY_RANGE, note=NOTE)

    def _patrol_on(self):
        return str(self.preferences.get('patrol/on', False)).lower() in ('true', '1')

    def _switch_band_live(self):
        """Retune the running backend to self.band (MainWindow._switch_band_live); False when it needs a restart."""
        if self.mock:
            self.session_config = self.config
            self._mock_frames = None
        else:
            from core.rf.backend_config import live_band_switchable, with_band_argument
            supervisor = self.supervisor
            if (supervisor is None or self.session_config is None or getattr(supervisor, 'services_only', False)
                    or getattr(supervisor, 'rf_mode', 'local') != 'local'):
                return False
            if getattr(self, '_session_signature', None) != self._reception_signature():
                return False   # 4値FSK / DQPSK / the channel IQ differ on the other band: the backend starts again
            args = with_band_argument(supervisor.backend_args, self.band or None)
            try:
                target = self._config_for(args)
            except (OSError, ValueError):
                return False
            if not live_band_switchable(self.session_config, target):
                return False
            if not supervisor.set_band(target.sdr.center_freq, target.channelizer.num_channels, args):
                return False
            self.session_config = target
            # Persists the new raster; the audio service re-reads it within 0.5 s.
            self.audio.configure_backend(args)
        self._receiving = False
        self.freq_estimate, self.estimate_band = None, self.band
        self.health.reset(time.monotonic())   # the new band's stations are measured afresh
        self.message = f'受信帯域を切り替えました: {self._band_name()}'
        return True

    def _patrol_tick(self, now):
        """While patrolling, move to the next band once this one has been heard long enough (MainWindow._patrol_tick)."""
        if self.follower_inbox is not None or not self._patrol_on() or self.state != 'running' or self.session_config is None:   # the C++ controller patrols beside a follower
            return
        from app.band_patrol import load_patrol
        settings = load_patrol(self.preferences)
        if not self.patrol.due(now, settings, self._receiving):
            return
        target = self.patrol.next_band(self.band or None, settings)
        if target is None:
            return
        previous = self.band
        self.band = target
        self._configure()
        if self._switch_band_live():
            self.preferences.set('band', target)
            self.message = f'巡回: {self._band_name()} を受信しています'
        else:
            # Needs a restart (other sample rate / channelizer): leave it out of this session's patrol.
            self.band = previous
            self._configure()
            self.patrol.skipped.add(target)
            from core.rf.channel_plan import BANDS_BY_KEY
            self.message = f'巡回: {BANDS_BY_KEY[target].name} は受信を止めずに切り替えられないため、巡回から外しました'
        self.patrol.arrive(now)
        self._publish_status()

    def _role_slots(self):
        roles = self.audio.roles()
        return {role: [slot for slot, frequency in self.slot_frequency.items() if frequency in roles[role]] for role in ROLE_KEYS}

    def _publish_status(self, **extra):
        from core.rf.channel_plan import BANDS
        prevent_sleep = self._bool_pref('power/prevent_sleep', True)
        self.sleep_inhibitor.update(prevent_sleep and self.state == 'running')
        value = dict(state=self.state, error=self.error, serial_ack=self.serial_ack, mock=self.mock, profile=self.profile, band=self.band,
                     power=dict(prevent_sleep=prevent_sleep, active=self.sleep_inhibitor.active,
                                error=self.sleep_inhibitor.error),
                     profiles=self.profiles, bands=[dict(key=b.key, name=b.name) for b in BANDS],
                     gain=self.gain, auto_gain=self.auto_gain, hardware_agc=self.hardware_agc,
                     squelch=self.squelch, driver=self.config.sdr.driver, channels=len(self.channels),
                     has_data=self.has_data, volume=self.audio.volume, voice_output=self.audio.voice_output,
                     processes=list(self.processes), message=self.message, roles=self._role_slots(),
                     role_menu=[list(action) for action in ROLE_ACTIONS], view=self._view_preferences(),
                     patrol=self._patrol_on(), patrol_settings=self._patrol_status(), tuner=self._tuner_status(), audio=self._audio_status(),
                     audio_schema=AUDIO_SCHEMA, notices=self.notices, perf=self._perf_status(),
                     usage=self._usage_status(), cleanup=self._cleanup_status(),
                     gain_monitor=self.gain_history.view(time.monotonic()) if self.gain_view else None,
                     profile_tools=self._profile_tools(), dqpsk=self._dqpsk_values(), rf=self._rf_status(),
                     eye=self._eye_status(), gain_compare=self._compare_status(), dqpsk_view=self._dqpsk_view_status(),
                     iq_capture=self._capture_status(),
                     band_manager=dict(open=True, **self._band_catalog()) if self.band_manager_open else dict(open=False),
                     spectrum_note='フレーム配信のクライアントのため、スペクトラムとRF履歴は表示しません（IQを受信しないため）。'
                     if self._frames_raster and self.state == 'running' else '',
                     radio_bench=self._radio_status(),
                     playing_levels=self.playing_levels if self.state == 'running' else [],
                     **extra)
        data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
        stream_recorder.record(stream_recorder.UI_STATUS, data)
        with self.lock:
            self.status_bytes = packet(1, data)
            self.status_sequence += 1

    def _playing_tick(self, frame, spectrum, now):
        """再生中のチャンネルと受信レベル(dB・雑音床との差、使用状況の「受信レベル」と同じ値)を、
        ステータスバー用に配信する。変化があったときだけ、0.4秒以上あけて発行する。

        順次再生などで、通話の受信が終わったあとに再生しているチャンネルは、今の電波ではなく
        その通話を受信していた間の平均レベルを出す(replay=True)。"""
        pairs = list(zip(self.channels, frame.cells))
        playing = [(channel, cell) for channel, cell in pairs if cell.playing]
        levels = self.channel_levels.levels(spectrum, self._usage_columns()) if playing or any(c.receiving for _, c in pairs) else {}
        for channel, cell in pairs:                       # the call's mean level while it is received
            stat = self._call_levels.get(channel.slot)
            if cell.receiving:
                if not self._was_receiving.get(channel.slot) or stat is None:
                    stat = self._call_levels[channel.slot] = [0., 0]
                level = levels.get(channel.slot)
                if level is not None and math.isfinite(level):
                    stat[0] += level
                    stat[1] += 1
            self._was_receiving[channel.slot] = cell.receiving
        items = []
        if playing:
            from core.rf.channel_plan import channel_labels
            labels = channel_labels({str(slot): freq for slot, freq in self.slot_frequency.items()})
            for channel, cell in playing[:4]:
                stat = self._call_levels.get(channel.slot)
                if cell.receiving or not stat or not stat[1]:
                    level, replay = levels.get(channel.slot), False
                else:
                    level, replay = stat[0] / stat[1], True
                items.append(dict(label=labels.get(channel.slot, f'CH{channel.number:02d}'), replay=replay,
                                  db=None if level is None or not math.isfinite(level) else round(level)))
        if items != self.playing_levels and now - self._playing_published >= .4:
            self.playing_levels = items
            self._playing_published = now
            self._publish_status()

    def _publish_frame(self, frame, center, rate):
        body = encode_snapshot(self.channels, frame, center, rate)
        stream_recorder.record(stream_recorder.UI_SNAPSHOT, body)
        data = packet(2, body)
        with self.lock:
            self.snapshot_bytes = data
            self.snapshot_sequence += 1

    def _publish_idle(self):
        import numpy as np
        self.has_data = False
        self._publish_frame(Frame(0., tuple(Cell() for _ in self.channels), np.full(4096, -120.)), self.config.sdr.center_freq, 800000.)

    def enqueue(self, request):
        if not isinstance(request, dict) or not isinstance(request.get('action'), str):
            raise ValueError('Invalid controller request')
        stream_recorder.record(stream_recorder.UI_REQUEST, json.dumps(request, ensure_ascii=False).encode('utf-8'))
        self.commands.put_nowait(request)

    def _start(self):
        if self.state != 'stopped':
            raise ValueError('受信は既に開始中または動作中です。')
        self.state, self.error = 'starting', ''
        self._publish_status()
        if self.mock:
            self._mock_index = 0
            self._finish_start()
            return
        from app import rf_settings
        rf = self._rf_values()
        (watch_logic.rf_validate if watch_logic.settings_available() else rf_settings.validate)(rf)
        rf_settings.check_server_args(rf, self._extra_args())
        if rf['mode'] == 'client':
            self._probe_start(rf)   # the server's format and channel raster first; _rf_tick goes on
            return
        from core.pipeline.sdr_holders import find_holders
        holders = (self.holder_check or find_holders)()
        if holders:
            raise RuntimeError('別の受信プロセスがSDRを使用している可能性があります。先にそちらの受信を停止してください。')
        args = self._config_args()
        args += ['--gain', str(self.gain), '--squelch', str(self.squelch)]
        args += ['--auto-gain' if self.auto_gain else '--manual-gain', '--agc' if self.hardware_agc else '--no-agc']
        if self.hackrf_gains:
            args += ['--lna-gain', str(self.hackrf_gains.lna), '--vga-gain', str(self.hackrf_gains.vga),
                     '--amp' if self.hackrf_gains.amp else '--no-amp']
        else:
            # ソフト自動調整の詳細, as MainWindow._gain_backend_args.
            if self._option('call_hold'):
                args.append('--auto-gain-call-hold')
            if self._option('gain_max') > 0:
                args += ['--auto-gain-max', str(self._option('gain_max'))]
            frequencies, only = self._call_channels()
            if frequencies or only:
                args += ['--auto-gain-call-only' if only else '--auto-gain-call-ignore',
                         ','.join(str(frequency) for frequency in frequencies)]
        # A server demodulates only when it sends frames; an IQ server leaves it to its clients.
        server = rf['mode'] == 'server'
        args += self._demod_args(demodulates=not server or rf['iq_format'] == 'frames', dual=not server)
        if server:
            if self._dqpsk_values()['enabled']:
                self.message = ('RFデータ配信サーバではデータ受信（π/4-DQPSK）を行いません。'
                                'IQ配信を受けるクライアント側で有効にしてください。')
        else:
            # データ受信 (π/4-DQPSK・RTCM3), as MainWindow.start_stack: the fixed frequencies must lie in the band.
            from app import dqpsk_settings
            values = self._effective_dqpsk_values()
            data_args = (watch_logic.dqpsk_backend_args if watch_logic.settings_available() else dqpsk_settings.backend_args)(values)
            if data_args:
                dqpsk_settings.validate_for(values, args)
            args += data_args
            if not self._band_reception().fsk:
                args.append('--no-fsk')   # 4値FSK off for this band: the channel chains stay off
        args += self._extra_args() + (watch_logic.rf_start_arguments if watch_logic.settings_available() else rf_settings.start_arguments)(rf)
        self._launch(args, rf)
        self._retry['gain'] = (self.auto_gain, self.gain, self.hardware_agc, self.hackrf_gains)
        self._retry['squelch'] = (self.squelch,)
        self._finish_start()

    def _demod_args(self, demodulates, dual):
        """The C channel bank and front end are always on in the native path; 両方式 takes precedence over 弱い局向け in the backend."""
        if not demodulates:
            return []
        args = ['--c-chanbank', '--c-frontend']
        if self._option('weak_demod'):
            args.append('--weak-demod')
        if dual and self._option('dual_demod'):
            args.append('--dual-demod')
        return args

    def _extra_args(self):
        import shlex
        args = [] if self._rf_values()['correct_iq'] else ['--no-correct-iq']
        try:
            return args + shlex.split(str(self.preferences.get('backend_args', '') or ''))
        except ValueError as exc:
            raise ValueError(f'追加引数を読み取れません: {exc}') from None

    def _launch(self, args, rf):
        from core.pipeline.stack_supervisor import StackSupervisor
        # As the Qt window: the audio service follows audio_settings.json (volume, roles, recording).
        if rf['mode'] != 'server':
            self.audio.configure_backend(args)
        self.measuring_breakdown = self._perf_enabled()
        os.environ['STD_T98_TIMING'] = '1' if self.measuring_breakdown else '0'
        options = dict(backend_args=args, channel_count=len(self.channels), service_python=os.sys.executable,
                       backend_python=os.sys.executable, no_secret=os.environ.get('STD_T98_NO_SECRET', '0') == '1',
                       audio_args=self.audio.service_args())
        if rf['mode'] != 'local':
            options.update(rf_mode=rf['mode'], rf_token=rf['token'])
        supervisor = (self.factory or StackSupervisor)(self.app_root, **options)
        self.supervisor = supervisor
        self._session_signature = self._reception_signature()
        self.session_config = self._config_for(args) if rf['mode'] == 'local' else None
        supervisor.start()

    def _finish_start(self):
        if self.mock:
            self.session_config = self.config
        self.patrol.reset(time.monotonic())
        self.patrol.skipped.clear()
        self._receiving = False
        self.freq_estimate, self.estimate_band = None, self.band   # a new session measures afresh
        self.health.reset(time.monotonic())
        self.perf.reset()
        self.perf_snapshot = None
        self.gain_history.clear()   # a new backend counts its reports from 1 again
        self.capture = dict(active=False, text='')
        self._eye_pending, self._eye_calls = True, None   # a new backend draws nothing until told
        self._eye_seen.clear()
        self._mock_eye = ({}, 0, 0.)
        self.processes = MOCK_PROCESSES if self.mock else self._process_chips()
        self.message = (self.message if self.message.startswith('RFデータ配信サーバでは') else
                        f"Running ({'mock' if self.mock else getattr(self.supervisor, 'mode_label', 'full-stack')}).")
        self._stalled = False
        self.state = 'running'
        self._started_at = time.monotonic()
        self._mock_frames = None
        self._publish_status()

    # --- RF接続: IPクライアント (RemoteRFWindow._start_rf_probe / _rf_metadata_ready) ---------
    def _probe_start(self, rf):
        from core.rf.remote_iq import fetch_metadata
        host, port, token = rf['client_host'].strip(), rf['port'], rf['token']
        self.message = f'RFサーバへ接続中… {host}:{port}'
        self._rf_probe = (rf, None)

        def work():
            try:
                result = (fetch_metadata(host, port, token), '')
            except Exception as exc:
                result = (None, str(exc))
            self._rf_probe = (rf, result)

        threading.Thread(target=work, name='rf-probe', daemon=True).start()
        self._publish_status()

    def _rf_tick(self):
        """Start the client stack once the server answered (on the owner thread)."""
        probe = self._rf_probe
        if probe is None or probe[1] is None:
            return
        self._rf_probe = None
        if self.state != 'starting':
            return   # stopped while connecting
        rf, (metadata, error) = probe
        try:
            if error:
                raise ValueError(f'RFサーバへ接続できません。接続・アクセスキーを確認してください。\n{error}')
            import tempfile
            from app import dqpsk_settings, rf_settings
            from core.rf.remote_iq import FRAME_FORMAT, write_client_profile
            self._remote_dir = tempfile.TemporaryDirectory(prefix='std-t98-remote-profile-')
            profile = Path(self._remote_dir.name) / 'remote.toml'
            config = write_client_profile(profile, metadata)
            self._use_remote_raster(config)
            self.remote_format = metadata['format']
            # Frame delivery sends no IQ: the channels show over a flat spectrum (MainWindow shows a note).
            self._frames_raster = ((float(metadata['center_freq']), float(metadata['sample_rate']))
                                   if self.remote_format == FRAME_FORMAT else None)
            self.squelch = float(config.demod.squelch_threshold)
            args = (watch_logic.rf_start_arguments if watch_logic.settings_available() else rf_settings.start_arguments)(rf, profile, int(self.squelch)) + self._demod_args(True, True)
            values = self._dqpsk_values()
            data_args = (watch_logic.dqpsk_backend_args if watch_logic.settings_available() else dqpsk_settings.backend_args)(values)
            if data_args and self.remote_format == FRAME_FORMAT:
                raise ValueError('復調済みフレーム配信にはDQPSK用IQがありません。IQ配信を使用してください。')
            if data_args:
                dqpsk_settings.validate_for(values, args)
            args += data_args + self._extra_args()
            self._launch(args, rf)
            self._finish_start()
        except Exception as exc:
            self._stop()
            self.error = str(exc)
            self.message = 'RFサーバへの接続失敗'
            self._publish_status()

    def _use_remote_raster(self, config):
        """The server's channel raster for the channels, snapshots and audio roles (RemoteRFWindow._set_remote_columns)."""
        from core.rf.channel_plan import band_for_raster
        geometry = config.channelizer
        band = band_for_raster(config.sdr.center_freq, geometry.channel_spacing, geometry.num_channels)
        if band:
            self.channels = tuple(Channel(c.slot_id, c.channel_number, c.group, c.frequency_hz) for c in band.channels)
        else:
            count = geometry.num_channels
            self.channels = tuple(Channel(i + 1, i + 1, 'CH', config.sdr.center_freq + (i - count // 2) * geometry.channel_spacing)
                                  for i in range(count))
        self.slot_frequency = {c.slot: int(round(c.frequency)) for c in self.channels}

    def _stop(self):
        if self.state == 'stopped':
            return
        self.state = 'stopping'
        self._publish_status()
        if self.supervisor is not None:
            self.supervisor.stop()
            self.supervisor = None
        self._retry.clear()
        self._rf_probe = None
        if self.capture['active']:   # a recording ends with the backend
            self.capture = dict(active=False, text='')
        if self._remote_dir is not None:   # back to the profile's own raster after an IP client session
            self._remote_dir.cleanup()
            self._remote_dir, self.remote_format, self._frames_raster = None, None, None
            self._configure()
        self.usage.finish_live_calls()
        self.usage.save_state()
        self.session_config = None
        self.perf_snapshot = None
        self.measuring_breakdown = False
        self.processes = ()
        self.message = 'Stopped.'
        self._save_auto_correction()
        self.state = 'stopped'
        self._publish_idle()
        self._publish_status()

    def _process_chips(self):
        return tuple(process_chip(view) for view in getattr(self.supervisor, 'process_views', ()))

    def _apply(self, request):
        action = request['action']
        if action == 'start':
            self._start()
        elif action == 'stop':
            self._stop()
        elif action in ('profile', 'band'):
            # The band also changes while receiving (live retune, or reopen), as the Qt band combo.
            if self.state != 'stopped' and not (action == 'band' and self.state == 'running'):
                raise ValueError('受信を停止してから変更してください。')
            value = request.get('value', '')
            if not isinstance(value, str):
                raise ValueError('Invalid selection')
            if action == 'profile' and value and value not in [p['path'] for p in self.profiles]:
                raise ValueError('Unknown profile')
            from core.rf.channel_plan import BANDS_BY_KEY
            if action == 'band' and value and value not in BANDS_BY_KEY:
                raise ValueError('Unknown band')
            old = getattr(self, action)
            setattr(self, action, value)
            try:
                self._configure()
            except Exception:
                setattr(self, action, old)
                self._configure()
                raise
            self.preferences.set('profile_path' if action == 'profile' else 'band', value)
            if self.state == 'running':
                self.patrol.arrive(time.monotonic())   # a hand-picked band gets a full dwell too
                if not self._switch_band_live():
                    # Not reachable by retuning the running flowgraph: reopen on the new band.
                    self._stop()
                    self._start()
            else:
                self._publish_idle()
        elif action in ('gain', 'squelch'):
            value = request.get('value')
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
                raise ValueError('Invalid numeric control')
            if action == 'squelch':
                if not -100 <= value <= 0:
                    raise ValueError('Squelch is outside -100..0 dB')
                from app.profile_store import write_squelch_threshold
                if self.profile:
                    write_squelch_threshold(self.profile, value)
                else:
                    self.preferences.set('demod/squelch', value)
                self.squelch = float(value)
                self._retry['squelch'] = (value,)
            else:
                if not 0 <= value <= 113:
                    raise ValueError('Gain is outside 0..113 dB')
                auto, hardware = request.get('auto', self.auto_gain), request.get('hardware_agc', self.hardware_agc)
                if not isinstance(auto, bool) or not isinstance(hardware, bool):
                    raise ValueError('Invalid AGC option')
                from core.rf.hackrf_gain import HackRFGains
                from app.profile_store import write_gain_settings
                gains = HackRFGains.from_total(value, bool(self.config.sdr.amp)) if self.config.sdr.driver == 'hackrf' else None
                if self.profile:
                    write_gain_settings(self.profile, auto, gains.total_db if gains else value, gains, hardware_agc=hardware)
                else:
                    for name, item in [('gain/auto', auto), ('gain/tuner_db', value), ('gain/hw_agc', hardware)]:
                        self.preferences.set(name, item)
                self.gain, self.auto_gain, self.hardware_agc = float(gains.total_db if gains else value), auto, hardware
                self.hackrf_gains = gains
                self._retry['gain'] = (auto, self.gain, hardware, gains)
        elif action == 'role':
            role, slots, enabled = request.get('role'), request.get('slots'), request.get('enabled')
            if role not in ROLE_KEYS or not isinstance(enabled, bool) or not isinstance(slots, list) or not slots:
                raise ValueError('Invalid channel role')
            if any(isinstance(slot, bool) or slot not in self.slot_frequency for slot in slots):
                raise ValueError('Unknown channel')
            self.audio.set_role([self.slot_frequency[slot] for slot in slots], role, enabled)
            self._send_call_channels()
        elif action == 'clear_role':
            if request.get('role') not in ROLE_KEYS:
                raise ValueError('Invalid channel role')
            self.audio.clear_role(request['role'])
            self._send_call_channels()
        elif action == 'patrol_settings':
            from app.band_patrol import PatrolSettings, check_patrol, save_patrol
            from core.rf.channel_plan import BANDS
            bands = request.get('bands')
            if not isinstance(bands, list) or any(key not in {band.key for band in BANDS} for key in bands):
                raise ValueError('Invalid patrol bands')
            hold = request.get('hold')
            if not isinstance(hold, bool):
                raise ValueError('Invalid patrol setting')
            patrol = PatrolSettings(tuple(band.key for band in BANDS if band.key in bands), request.get('dwell_sec'), hold,
                                    request.get('hang_sec'), request.get('max_stay_sec'))
            check_patrol(patrol)
            save_patrol(self.preferences, patrol)
            self.message = '巡回の設定を保存しました。'
        elif action == 'patrol':
            value = request.get('value')
            if not isinstance(value, bool):
                raise ValueError('Invalid patrol option')
            from app.band_patrol import load_patrol
            if value and len(load_patrol(self.preferences).bands) < 2:
                raise ValueError('巡回する帯域を2つ以上選んでください（「…」で設定します）。')
            self.preferences.set('patrol/on', value)
            self.patrol.reset(time.monotonic())
            self.patrol.skipped.clear()
            self.message = ('帯域の巡回を止めました（今の帯域で受信を続けます）' if not value else
                            '帯域の巡回を始めました' if self.state == 'running' else
                            '帯域の巡回をオンにしました（受信を開始すると巡回します）')
        elif action == 'view':
            name, value = request.get('name'), request.get('value')
            if name not in VIEW_PREFERENCES:
                raise ValueError('Invalid view option')
            default, allowed = VIEW_PREFERENCES[name]
            if isinstance(default, float):
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not allowed[0] <= value <= allowed[1]:
                    raise ValueError('Invalid view option')
                value = round(float(value), 2)
            elif type(value) is not type(default) or value not in allowed:
                raise ValueError('Invalid view option')
            self.preferences.set(name, value)
        elif action == 'volume':
            value = request.get('value')
            if isinstance(value, bool) or not isinstance(value, int) or not VOLUME_RANGE[0] <= value <= VOLUME_RANGE[1]:
                raise ValueError('Volume is outside 0..200 %')
            self.audio.update(volume=value/100)
        elif action == 'voice_output':
            value = request.get('value')
            if not isinstance(value, bool):
                raise ValueError('Invalid voice output option')
            self.audio.update(voice_output=value)
        elif action == 'antenna':
            from app.profile_store import DEFAULT_ANTENNA_TEXT, write_sdr_value
            self._require_profile(stopped=True)
            value = request.get('value')
            if not isinstance(value, str) or len(value) > 64:
                raise ValueError('Invalid antenna')
            value = value.strip()
            value = None if value in ('', DEFAULT_ANTENNA_TEXT) else value
            if self.sdr_settings.get('antenna') != value:
                write_sdr_value(self.profile, 'antenna', value)
                self._configure()
        elif action == 'bias_tee':
            from app.profile_store import write_sdr_value
            self._require_profile(stopped=True)
            value = request.get('value')
            if not isinstance(value, bool):
                raise ValueError('Invalid bias tee option')
            write_sdr_value(self.profile, 'bias_tee', True if value else None)
            self._configure()
        elif action == 'auto_gain_options':
            call_hold, gain_max = request.get('call_hold'), request.get('gain_max')
            if (not isinstance(call_hold, bool) or isinstance(gain_max, bool) or not isinstance(gain_max, int)
                    or not GAIN_MAX_RANGE[0] <= gain_max <= GAIN_MAX_RANGE[1]):
                raise ValueError('Invalid auto gain option')
            self.preferences.set(OPTION_PREFERENCES['call_hold'], call_hold)
            self.preferences.set(OPTION_PREFERENCES['gain_max'], gain_max)
            if self.state == 'running' and self.supervisor is not None and not self.hackrf_gains:
                self.supervisor.set_auto_gain_options(call_hold, float(gain_max))
        elif action == 'demod':
            values = {name: request.get(name) for name in ('weak_demod', 'dual_demod')}
            if not all(isinstance(value, bool) for value in values.values()):
                raise ValueError('Invalid demodulation option')
            changed = [name for name, value in values.items() if value != self._option(name)]
            for name in changed:
                self.preferences.set(OPTION_PREFERENCES[name], values[name])
            if changed and self.state == 'running':
                label = {'weak_demod': '弱い局向けの復調', 'dual_demod': '両方式で復調'}[changed[0]] if len(changed) == 1 else '復調方式'
                self.message = f'{label}は、受信を停止して開始し直すと切り替わります。'
        elif action == 'prevent_sleep':
            value = request.get('value')
            if not isinstance(value, bool):
                raise ValueError('Invalid sleep prevention option')
            self.preferences.set('power/prevent_sleep', value)
        elif action == 'freq_err':
            from app.profile_store import write_freq_err_offset
            self._require_profile(stopped=True)   # as Qt: the next start reads it
            value = request.get('value')
            if not isinstance(value, str):
                raise ValueError('Invalid frequency correction')
            try:
                number = float(value) if value.strip() else None
            except ValueError:
                raise ValueError('周波数補正は数値（Hz）か空欄にしてください。') from None
            if number is not None and (not math.isfinite(number) or abs(number) > 1e6):
                raise ValueError('周波数補正は ±1000000 Hz 以内にしてください。')
            write_freq_err_offset(self.profile, number)
            self.freq_err = number
            self.message = '周波数補正を保存しました。次回の受信開始から反映されます。' + self._remember_calibration(number)
        elif action == 'apply_estimate':
            from app.profile_store import write_freq_err_offset
            self._require_profile()
            if not self.freq_estimate:
                raise ValueError('推定値がまだありません（受信中の交信から測定します）。')
            suggested = int(round(self.freq_estimate['suggested_hz'] / self._freq_scale(self.estimate_band)))
            write_freq_err_offset(self.profile, suggested)
            self.freq_err = suggested
            self.message = f'周波数補正を {suggested} Hz に保存しました。次回の受信開始から反映されます。' + self._remember_calibration(suggested)
        elif action == 'freq_auto':
            from app.profile_store import write_sdr_value
            self._require_profile()
            value = request.get('value')
            if not isinstance(value, bool):
                raise ValueError('Invalid automatic correction option')
            write_sdr_value(self.profile, 'freq_auto', True if value else None)
            self.sdr_settings['freq_auto'] = value
            if self.state == 'running' and self.supervisor is not None:
                self.supervisor.set_freq_auto(value)
        elif action == 'audio_check':
            from core.ui.audio_options import CHECKS
            name, value = request.get('name'), request.get('value')
            if name not in dict(CHECKS) or not isinstance(value, bool):
                raise ValueError('Invalid audio option')
            self.audio.update(**{name: value})
        elif action == 'audio_playback_mode':
            if request.get('value') not in ('simultaneous', 'sequential'):
                raise ValueError('Invalid playback mode')
            self.audio.update(playback_mode=request['value'])
        elif action == 'audio_speaker':
            # リアルタイム再生のスピーカー ("" = the default output). Saved at once: the audio service follows the file.
            value = request.get('value')
            if not isinstance(value, str) or len(value) > 512:
                raise ValueError('Invalid speaker')
            self.audio.update(speaker_device=value)
        elif action == 'audio_engine':
            from core.audio.vocoders import engine_ids, catalog_snapshot
            name = request.get('name')
            kinds = {'playback_engine': 'ambe', 'ralcwi_playback_engine': 'ralcwi'}
            value = request.get('value')
            if name not in kinds or not isinstance(value, str) or value not in engine_ids(kinds[name]):
                raise ValueError('Invalid playback engine')
            self._vocoder_catalog = catalog_snapshot()[0]
            rows = self._vocoder_catalog.get(kinds[name], [])
            row = next((row for row in rows if row['id'] == value), None)
            if row is not None and not row['available']:
                raise ValueError(row.get('error') or 'Playback engine unavailable')
            self.audio.update(**{name: value})
        elif action == 'refresh_audio_engines':
            from core.audio.vocoders import catalog_snapshot
            catalog_snapshot(refresh=True)
        elif action == 'audio_field':
            from core.ui.audio_options import FIELDS_BY_NAME, parse_field
            name = request.get('name')
            if name not in FIELDS_BY_NAME:
                raise ValueError('Invalid audio option')
            value = parse_field(name, request.get('value'))
            self.audio.update(remove=('crc_min_percent',) if name == 'playback_quality_min_percent' else (), **{name: value})
        elif action == 'audio_choice':
            from core.audio.listening_enhance import AGC_RELEASE_SECONDS
            if request.get('name') != 'agc_speed' or request.get('value') not in AGC_RELEASE_SECONDS:
                raise ValueError('Invalid audio option')
            self.audio.update(agc_speed=request['value'])
        elif action == 'audio_listen_reset':
            from core.audio.listening_enhance import TONE_KEYS
            self.audio.update(remove=TONE_KEYS)
        elif action == 'notify':
            from app.call_notifier import parse_csm_list, parse_user_codes
            changes = {}
            for key in ('notify_desktop', 'notify_sound', 'health_stall'):
                if key in request:
                    if not isinstance(request[key], bool):
                        raise ValueError('Invalid notification option')
                    changes[key] = request[key]
            for key, parse in (('notify_csms', parse_csm_list), ('notify_user_codes', parse_user_codes)):
                if key in request:
                    if not isinstance(request[key], str) or len(request[key]) > 4096:
                        raise ValueError('Invalid notification list')
                    changes[key] = parse(request[key])
            if 'notify_sound_kind' in request or 'notify_sound_file' in request:
                from core.ui.audio_options import (_sound_keys, notification_entries, notification_sound,
                                                   notification_sound_overrides, parse_notification_sound)
                entry = request.get('entry')
                category = request.get('category', 'call')
                if entry is not None:   # the sound of one notified CSM / user code
                    row = next((r for r in notification_entries(self.audio.values) if r['key'] == entry), None)
                    if row is None:
                        raise ValueError('Invalid notification entry')
                    kind, filename = parse_notification_sound(request.get('notify_sound_kind', row['kind']),
                                                             request.get('notify_sound_file', row['file']), allow_inherit=True)
                    saved = self.audio.values.get('notify_entry_sounds')
                    saved = dict(saved) if isinstance(saved, dict) else {}
                    saved[entry] = dict(kind=kind, file=filename)
                    changes['notify_entry_sounds'] = saved
                else:
                    if not isinstance(category, str):
                        raise ValueError('Invalid notification category')
                    kind_key, file_key = _sound_keys(category)
                    if category == 'call':
                        kind, filename = notification_sound(self.audio.values)
                    else:   # keep the saved WAV path while the category follows the 通話開始 sound
                        kind, filename = notification_sound_overrides(self.audio.values)[category]
                        raw = self.audio.values.get(file_key, '')
                        filename = filename or (raw if isinstance(raw, str) and '\0' not in raw else '')
                    kind, filename = parse_notification_sound(request.get('notify_sound_kind', kind),
                                                             request.get('notify_sound_file', filename),
                                                             allow_inherit=category != 'call')
                    changes.update({kind_key: kind, file_key: filename})
            if not changes:
                raise ValueError('Invalid notification option')
            self.audio.update(**changes)
        elif action == 'role_frequencies':
            role, frequencies, enabled = request.get('role'), request.get('frequencies'), request.get('enabled')
            if (role not in ROLE_KEYS or not isinstance(enabled, bool) or not isinstance(frequencies, list) or not frequencies
                    or any(isinstance(f, bool) or not isinstance(f, int) or not 0 < f < 10**10 for f in frequencies)):
                raise ValueError('Invalid channel role')
            self.audio.set_role(frequencies, role, enabled)
            self._send_call_channels()
        elif action == 'clear_all_roles':
            self.audio.update(**{key: [] for key in ROLE_KEYS.values()})
            self._send_call_channels()
        elif action == 'data_dir':
            from core.audio.data_paths import data_dir_setting, resolve_data_dir
            value = request.get('value')
            if not isinstance(value, str) or not value.strip():
                raise ValueError('Invalid folder')
            directory = resolve_data_dir(value, self.app_root)
            stored = data_dir_setting(directory, self.app_root)
            mode = 'absolute' if Path(stored).is_absolute() else 'relative'
            self.audio.update(data_dir=stored, data_dir_mode=mode)
            self.audio.data_dir = directory
            self.preferences.set('record_dir', stored)
            self.preferences.set('record_dir_mode', mode)
            self.message = f'録音の保存先を {stored} にしました。' + ('（受信中の録音は次の受信開始から）' if self.state == 'running' else '')
        elif action == 'key_tool':
            folder, frame_anatomy = request.get('data_directory'), request.get('frame_anatomy', False)
            if (folder is not None and not isinstance(folder, str)) or not isinstance(frame_anatomy, bool):
                raise ValueError('Invalid tool request')
            self._launch_key_tool(data_directory=folder, frame_anatomy=frame_anatomy)
        elif action == 'notice':   # a notice the C++ controller decided on: queued here, where the notice ids and sounds live
            title, body, slot, category, entries = (request.get(key) for key in ('title', 'body', 'slot', 'category', 'entries'))
            if (not isinstance(title, str) or not isinstance(body, str) or not (slot is None or (isinstance(slot, int) and not isinstance(slot, bool)))
                    or not isinstance(category, str) or not isinstance(entries, list) or not all(isinstance(entry, str) for entry in entries)):
                raise ValueError('Invalid notice')
            if not self.audio.memory:
                self.audio.reload()   # the sound settings may have changed since the last notice
            self._notify(title, body, slot, category=category, entries=entries)
        elif action == 'open_recording':   # 録音を再生 from the C++ controller's call list
            path = request.get('path')
            if not isinstance(path, str) or not path:
                raise ValueError('Invalid recording')
            self._launch_key_tool(open_path=path)
        elif action == 'perf':

            changed = False
            for key, name in (('enabled', 'perf_monitor/on'), ('notify', 'perf_monitor/notify')):
                if key in request:
                    if not isinstance(request[key], bool):
                        raise ValueError('Invalid monitor option')
                    self.preferences.set(name, request[key])
                    changed = True
            if not changed:
                raise ValueError('Invalid monitor option')
            if request.get('enabled'):
                self.perf.reset()
                self.perf_snapshot, self._perf_at = None, 0.
        elif action == 'usage':
            changed = False
            if 'enabled' in request:
                if not isinstance(request['enabled'], bool):
                    raise ValueError('Invalid usage monitor option')
                self.usage.set_enabled(request['enabled'])
                self.preferences.set('usage_monitor_enabled', request['enabled'])
                changed = True
            if 'notify' in request:
                if not isinstance(request['notify'], bool):
                    raise ValueError('Invalid usage monitor option')
                self.usage.notify_alerts = request['notify']
                self.preferences.set('usage_notify_enabled', request['notify'])
                changed = True
            if 'cooldown' in request:
                value = request['cooldown']
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 240:
                    raise ValueError('Invalid usage monitor option')
                self.usage.cooldown_minutes = value
                self.preferences.set('usage_alert_cooldown_min', value)
                changed = True
            if not changed:
                raise ValueError('Invalid usage monitor option')
        elif action == 'usage_view':
            if not isinstance(request.get('open'), bool):
                raise ValueError('Invalid usage view')
            view = None
            if request['open']:
                from app.usage_views import QUALITY_RANGE_DAYS
                view = dict(filter=request.get('filter', 'all'), tab=request.get('tab', 'calls'),
                            range=request.get('range', 60), sort=request.get('sort', 'average'),
                            active_only=request.get('active_only', True),
                            # 受信品質: range, unit, chart metric, filter and the selected station (CSM or ch)
                            days=request.get('days', 7), group=request.get('group', 'csm'), metric=request.get('metric', 'loss'),
                            search=request.get('search', ''), min_calls=request.get('min_calls', 0),
                            measured_only=request.get('measured_only', False), shared_axis=request.get('shared_axis', True),
                            shared_level=request.get('shared_level', True), selected=request.get('selected'),
                            sync_days=request.get('sync_days', 7))
                flags = ('active_only', 'measured_only', 'shared_axis', 'shared_level')
                if (view['filter'] not in USAGE_FILTERS or view['tab'] not in USAGE_TABS or view['range'] not in CONGESTION_RANGES
                        or isinstance(view['range'], bool) or view['sort'] not in CONGESTION_SORTS
                        or not all(isinstance(view[name], bool) for name in flags)
                        or view['days'] not in QUALITY_RANGE_DAYS or isinstance(view['days'], bool)
                        or view['sync_days'] not in QUALITY_RANGE_DAYS or isinstance(view['sync_days'], bool)
                        or view['group'] not in ('csm', 'ch') or view['metric'] not in QUALITY_METRICS
                        or not isinstance(view['search'], str) or len(view['search']) > 256
                        or isinstance(view['min_calls'], bool) or not isinstance(view['min_calls'], int)
                        or not 0 <= view['min_calls'] <= 9999
                        or not (view['selected'] is None or (isinstance(view['selected'], str) and len(view['selected']) <= 64))):
                    raise ValueError('Invalid usage view')
                columns = self._usage_columns()
                if [c.channel_id for c in columns] != list(self.usage.channel_ids):
                    self.usage.set_columns(columns)   # as the Qt window does when opened: the saved congestion history loads
            self.usage_view = view
        elif action == 'usage_play':
            call = self._usage_shown.get(request.get('id'))
            if call is None:
                raise ValueError('その交信は一覧から消えました。')
            from app.usage_monitor import find_recording
            path = find_recording(self.usage.data_dir_of(), call)
            if path is None:
                self.message = ('π/4-DQPSKのデータ通信には音声の録音がありません。' if call.data else
                                'この交信の録音が見つかりません（自動録音がオフ、または最短録音時間・'
                                '録音するCRC成功率の条件を満たさず保存されなかった可能性があります）。')
            else:
                self._launch_key_tool(open_path=path)
        elif action == 'usage_select':
            ids = request.get('ids')
            if not isinstance(ids, list) or len(ids) > 10000 or any(isinstance(i, bool) or not isinstance(i, int) for i in ids):
                raise ValueError('Invalid selection')
            self.usage_selected = ids
        elif action in ('usage_rule_add', 'usage_rule_edit', 'usage_rule_delete'):
            self._permit_change(action, request)
        elif action == 'usage_rule_merge':
            from app import usage_rule_edit as ure
            cells = self._rule_cells(request)
            calls = self._selected_calls()
            if not calls:
                raise ValueError('交信を選んでください。')
            self.rule_merge = dict(saves=self.rule_merge['saves'] + 1,
                                   cells=list(ure.merge_call_into_cells(tuple(cells), calls[0])))
        elif action == 'usage_bulk_open':
            from app import usage_rule_edit as ure
            selected = self._selected_calls()
            calls = [call for call in selected if call.csm]
            if not calls:
                raise ValueError('CSMが受信できている交信を選んでください。')
            proposals = ure.bulk_proposals(calls, self.usage.aliases, self.usage.monitor.rules_for)
            self._bulk = (proposals, len(selected) - len(calls))
        elif action == 'usage_bulk_close':
            self._bulk = None
        elif action == 'usage_bulk_apply':
            self._bulk_apply(request)
        elif action == 'usage_rules_save':
            try:
                self._save_rules(request.get('rows'))
            finally:
                self.rules_saves += 1
        elif action == 'usage_rules_reload':
            self._reload_rules()
        elif action == 'usage_report':
            self.usage_report = self._report_period(request) if request.get('open', True) else None
        elif action == 'usage_report_export':
            from app import usage_report
            path, kind = request.get('path'), request.get('format')
            if self.usage_report is None or not isinstance(path, str) or not path.strip() or kind not in ('html', 'csv'):
                raise ValueError('Invalid report request')
            target = Path(path)
            if target.suffix.lower() != f'.{kind}':
                target = target.with_name(target.name + f'.{kind}')
            target.parent.mkdir(parents=True, exist_ok=True)
            collected = self._report_collect()
            if len(collected) == 3:   # the C report writes its own files
                writer = collected[2].write_html if kind == 'html' else collected[2].write_csv
                args = (target,)
            else:
                writer = usage_report.write_html if kind == 'html' else usage_report.write_csv
                args = (target, *collected)
            try:
                writer(*args)
            except OSError as exc:
                raise ValueError(f'書き出せませんでした: {exc}') from None
            self.message = f'レポートを書き出しました: {target}'
            if kind == 'html' and not self.mock and os.name == 'nt':
                os.startfile(str(target))   # the printable report opens in the browser, as the Qt dialog does
        elif action == 'eye':
            # アイパターン: window shown, chosen channels (saved per raster), view preferences.
            changes = {key: request[key] for key in EYE_PREFERENCES if key in request}
            for key, value in changes.items():
                kind, low, high = EYE_PREFERENCES[key][1:]
                if kind is bool and not isinstance(value, bool) or kind is int and (
                        isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high) or \
                        kind is str and value not in low:
                    raise ValueError('Invalid eye pattern setting')
            opened, selection = request.get('open'), request.get('selection')
            if opened is not None and not isinstance(opened, bool):
                raise ValueError('Invalid eye pattern setting')
            if selection is not None and (not isinstance(selection, list) or any(
                    isinstance(i, bool) or not isinstance(i, int) or i not in self._eye_labels() for i in selection)):
                raise ValueError('Invalid eye pattern channels')
            for key, value in changes.items():
                self.preferences.set(f'eye/{key}', value)
            if selection is not None:
                self.preferences.set(f'eye/channels/{self._eye_raster_key()}', ','.join(str(i) for i in sorted(set(selection))))
            if opened is not None:
                if opened and not self.eye_open:
                    self._eye_seen.clear()
                    self._eye_calls = None
                self.eye_open = opened
            if opened is not None or selection is not None or 'include_idle' in changes:
                self._eye_pending = True
                self._eye_tick()
        elif action == 'gain_compare_form':
            from app import gain_compare as gc
            form = dict(self.compare_form)
            for key, (low, high) in (('dwell_min', gc.DWELL_RANGE), ('rounds', gc.ROUNDS_RANGE)):
                if key in request:
                    value = request[key]
                    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                        raise ValueError('Invalid gain comparison setting')
                    form[key] = value
            if 'candidates' in request:
                if not isinstance(request['candidates'], str) or len(request['candidates']) > 200:
                    raise ValueError('Invalid gain comparison setting')
                form['candidates'] = request['candidates']
            if self.compare_run is not None:
                raise ValueError('比較中は変更できません。')
            self.compare_form = form
        elif action == 'gain_compare_start':
            self._compare_start()
        elif action == 'gain_compare_stop':
            if self.compare_run is not None and not self.compare_run.finished:
                self.compare_run.stop()
                self._compare_finish('中止しました。ここまでの結果を表示します。')
        elif action == 'gain_compare_use':
            row = request.get('row')
            labels = self.compare_view['labels']
            if isinstance(row, bool) or not isinstance(row, int) or not 0 <= row < len(labels):
                raise ValueError('表で使う設定の行を選んでください。')
            setting = next((item for item in self._compare_settings if item.label == labels[row]), None)
            if setting is None:
                raise ValueError('その設定は見つかりません。')
            self._apply(dict(action='gain', value=float(setting.gain_db) if not setting.auto else self.gain,
                             auto=bool(setting.auto), hardware_agc=self.hardware_agc))
            self.compare_view['status'] = f'ゲインを「{setting.label}」にしました（プロファイルにも保存しました）。'
        elif action == 'gain_compare_folder':
            folder = Path(self._data_dir()) / 'gain_compare'
            if self.mock:
                raise ValueError('模擬モードではフォルダを開きません。')
            folder.mkdir(parents=True, exist_ok=True)
            if os.name == 'nt':
                os.startfile(str(folder))
        elif action == 'band_manager':
            if not isinstance(request.get('open'), bool):
                raise ValueError('Invalid band manager request')
            self.band_manager_open = request['open']
        elif action == 'bands_saved':
            keys = request.get('keys')
            if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
                raise ValueError('Invalid bands saved request')
            self._bands_saved(set(keys))
        elif action == 'radio_bench_view':
            if not isinstance(request.get('open'), bool):
                raise ValueError('Invalid radio bench request')
            if request['open']:
                if self.radio_bench is None:
                    self._radio_devices()
            else:
                self._radio_close('止めました')
                self.radio_bench = None
        elif action == 'radio_bench_refresh':
            self._radio_devices()
        elif action == 'radio_setting':
            self._radio_setting(request)
        elif action == 'radio_meter':
            self._radio_meter(request.get('on'))
        elif action == 'radio_test':
            self._radio_test(request)
        elif action == 'iq_capture_seconds':
            from app import iq_capture
            value = request.get('value')
            low, high = iq_capture.SECONDS_RANGE
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise ValueError('Invalid capture length')
            self.preferences.set('capture_seconds', value)
        elif action == 'iq_trigger':
            from app import iq_trigger
            if 'on' in request:
                if not isinstance(request['on'], bool):
                    raise ValueError('Invalid capture trigger')
                self.preferences.set('capture_trigger', request['on'])
            for key, name in (('user_codes', 'capture_trigger_uc'), ('frequencies', 'capture_trigger_freq')):
                if key in request:
                    if not isinstance(request[key], str) or len(request[key]) > 1024:
                        raise ValueError('Invalid capture trigger list')
                    if key == 'frequencies':
                        self.preferences.set(name, iq_trigger.format_targets(request[key]))
                    else:
                        self.preferences.set(name, ','.join(map(str, iq_trigger.parse_user_codes(request[key]))))
            if 'toggle_user_code' in request:
                code = request['toggle_user_code']
                if isinstance(code, bool) or not isinstance(code, int) or not 0 <= code <= 0xFFFF:
                    raise ValueError('Invalid user code')
                codes = set(iq_trigger.parse_user_codes(str(self.preferences.get('capture_trigger_uc', ''))))
                self.preferences.set('capture_trigger_uc', ','.join(map(str, sorted(codes ^ {code}))))
            if 'add_user_codes' in request:
                if not isinstance(request['add_user_codes'], str) or len(request['add_user_codes']) > 1024:
                    raise ValueError('Invalid user code list')
                codes = set(iq_trigger.parse_user_codes(str(self.preferences.get('capture_trigger_uc', ''))))
                codes |= set(iq_trigger.parse_user_codes(request['add_user_codes']))
                self.preferences.set('capture_trigger_uc', ','.join(map(str, sorted(codes))))
            if 'set_channels' in request:
                mode = request['set_channels']
                if mode not in ('all', 'none', 'active'):
                    raise ValueError('Invalid channel selection')
                slots, hertz = iq_trigger.parse_targets(str(self.preferences.get('capture_trigger_freq', '')))
                if mode == 'all':
                    slots = sorted(self.slot_frequency)
                elif mode == 'none':
                    slots = []
                else:
                    slots = sorted(set(slots) | (set(self.iq_open_slots) & set(self.slot_frequency)))
                self.preferences.set('capture_trigger_freq', iq_trigger.format_targets(
                    ' '.join([f'CH{n}' for n in slots] + [str(hz) for hz in hertz])))
            if 'extra_frequencies' in request:
                if not isinstance(request['extra_frequencies'], str) or len(request['extra_frequencies']) > 1024:
                    raise ValueError('Invalid frequency list')
                slots, _ = iq_trigger.parse_targets(str(self.preferences.get('capture_trigger_freq', '')))
                _, hertz = iq_trigger.parse_targets(request['extra_frequencies'])
                self.preferences.set('capture_trigger_freq', iq_trigger.format_targets(
                    ' '.join([f'CH{n}' for n in slots] + [str(hz) for hz in hertz])))
            if request.get('clear_all') is True:
                self.preferences.set('capture_trigger_uc', '')
                self.preferences.set('capture_trigger_freq', '')
            if 'channels' in request:   # right-click on the history: add/remove the picked channels' calls
                picked, enabled = request['channels'], request.get('enabled')
                if (not isinstance(enabled, bool) or not isinstance(picked, list) or not picked or len(picked) > 256
                        or any(isinstance(s, bool) or not isinstance(s, int) or s not in self.slot_frequency for s in picked)):
                    raise ValueError('Invalid channels')
                slots, hertz = iq_trigger.parse_targets(str(self.preferences.get('capture_trigger_freq', '')))
                slots = sorted(set(slots) | set(picked) if enabled else set(slots) - set(picked))
                self.preferences.set('capture_trigger_freq', iq_trigger.format_targets(
                    ' '.join([f'CH{n}' for n in slots] + [str(hz) for hz in hertz])))
            if 'toggle_channel' in request:
                slot = request['toggle_channel']
                if isinstance(slot, bool) or slot not in self.slot_frequency:
                    raise ValueError('Invalid channel')
                text = str(self.preferences.get('capture_trigger_freq', ''))
                slots, hertz = iq_trigger.parse_targets(text)
                slots = sorted(set(slots) ^ {slot})
                self.preferences.set('capture_trigger_freq', iq_trigger.format_targets(
                    ' '.join([f'CH{n}' for n in slots] + [str(hz) for hz in hertz])))
            if 'keep' in request:
                low, high = iq_trigger.KEEP_RANGE
                if isinstance(request['keep'], bool) or not isinstance(request['keep'], int) or not low <= request['keep'] <= high:
                    raise ValueError('Invalid number of captures to keep')
                self.preferences.set('capture_trigger_keep', request['keep'])
        elif action == 'iq_capture':
            from app import iq_capture
            if self.capture['active']:
                raise ValueError('記録中です。')
            if self.mock or self.supervisor is None or self.session_config is None:
                raise ValueError(iq_capture.NOT_READY)
            if not self._band_reception().iq_manual:
                raise ValueError('この帯域では広帯域IQの手動録音をオフにしています（帯域の管理で変更できます）。')
            slots = request.get('slots')   # channels picked in the history (right-click): named in the file
            tag = None
            if slots is not None:
                if (not isinstance(slots, list) or not slots or len(slots) > 256
                        or any(isinstance(s, bool) or not isinstance(s, int) or s not in self.slot_frequency for s in slots)):
                    raise ValueError('Invalid capture channels')
                tag = iq_capture.selection_tag(self.slot_frequency[s] for s in slots)
            path = iq_capture.new_path(self._data_dir(), tag)
            if not self.supervisor.capture_iq(path, float(self._capture_seconds())):
                raise ValueError(iq_capture.SEND_FAILED)
            self.capture = dict(active=True, text=iq_capture.STARTING_TEXT)
            if tag:
                self.message = f'受信信号の記録を始めました（{self._capture_seconds()} 秒・{tag[4:]}）。全チャンネル分を記録します。'
        elif action == 'dqpsk_view':
            if not isinstance(request.get('open'), bool):
                raise ValueError('Invalid data analysis request')
            if not request['open']:
                self.dqpsk_view = None
            elif self.dqpsk_view is None:
                self.dqpsk_view = dict(session=None, events=[], message=-1)
        elif action in ('dqpsk_load', 'dqpsk_live', 'dqpsk_message'):
            from app import dqpsk_analysis as da
            view = self.dqpsk_view
            if view is None:
                raise ValueError('解析画面が開いていません。')
            if action == 'dqpsk_load':
                path = request.get('path')
                if not isinstance(path, str) or not path.strip():
                    raise ValueError('Invalid session file')
                try:
                    state, events = da.load_session(path)
                except (OSError, ValueError) as exc:
                    raise ValueError(f'読み込み失敗: {exc}') from None
                view.update(session=dict(folder=str(Path(path).parent), state=state), events=events, message=-1)
            elif action == 'dqpsk_live':
                view.update(session=None, events=[], message=-1)
            else:
                index = request.get('index')
                if isinstance(index, bool) or not isinstance(index, int) or not -1 <= index < len(view['events']):
                    raise ValueError('Invalid message')
                view['message'] = index
        elif action == 'gain_view':
            if not isinstance(request.get('open'), bool):
                raise ValueError('Invalid gain monitor request')
            self.gain_view = request['open']
        elif action in ('profile_create', 'profile_open', 'profile_rename', 'profile_duplicate', 'profile_delete',
                        'profile_assign'):
            from app import profile_store as store
            if self.state != 'stopped':
                raise ValueError('受信を停止してから変更してください。')
            if action == 'profile_create':
                template = request.get('template')
                presets = {item['path'] for item in self._profile_tools()['presets']}
                if template not in presets:
                    raise ValueError('Unknown device template')
                name = str(request.get('name', '')).strip()
                target = (Path(self.profile_directory) if self.profile_directory else store.profiles_dir()) / f'{name}.toml'
                if request.get('overwrite') is True and target.exists():
                    target.unlink()
                self._select_profile(store.create_profile(template, self._profile_name(request), self.profile_directory))
                self.message = f'プロファイル「{name}」を作りました。'
            elif action == 'profile_open':
                path = request.get('path')
                if not isinstance(path, str) or not path.lower().endswith('.toml') or not Path(path).is_file():
                    raise ValueError('プロファイル（.toml）を選んでください。')
                self._select_profile(path)
            elif not self.profile:
                raise ValueError('プロファイルを選んでください。')
            elif action == 'profile_duplicate':
                self._select_profile(store.duplicate_profile(self.profile, self._profile_name(request), self.profile_directory))
            elif action == 'profile_assign':
                serial = request.get('serial')
                if serial is not None and (not isinstance(serial, str) or not serial.strip() or len(serial) > 128):
                    raise ValueError('Invalid serial')
                previous = store.device_serial(self.sdr_settings.get('device_args'))
                store.assign_device(self.profile, serial)
                self._configure()
                self.message = (f'シリアル {serial} の機器をプロファイルに割り当てました。' if serial else '機器の割り当てを解除しました。')
                from core.rf.device_calibration import saved_offset_hz
                remembered = saved_offset_hz(self.config.sdr) if serial else None
                if remembered is not None:
                    self.message += f'　この機器の記憶済みの周波数補正（{self.freq_err:+g} Hz）を使います。'
                elif serial and previous and previous != serial and self.freq_err:
                    self.message += (f'　今の周波数補正（{self.freq_err:+g} Hz）は前の機器（シリアル {previous}）の値です。'
                                     'この機器で受信して「推定値を反映」で測り直してください。')
            elif not store.is_managed_profile(self.profile, self.profile_directory):
                raise ValueError('プロファイルフォルダ内のプロファイルだけ変更できます。')
            elif action == 'profile_rename':
                self._select_profile(store.rename_profile(self.profile, self._profile_name(request), self.profile_directory))
            else:
                moved = store.delete_profile(self.profile, self.profile_directory)
                self._select_profile('')
                self.message = f'削除しました（{moved} へ移動）。'
        elif action == 'reception_plan':
            from core.rf import reception_plan
            if not self.profile:
                raise ValueError('プロファイルを選んでください。')
            band, name, value = request.get('band', ''), request.get('field'), request.get('value')
            if not isinstance(band, str) or not isinstance(name, str) or not isinstance(value, str):
                raise ValueError('Invalid reception setting')
            try:
                reception_plan.write(self.profile, band, name, value)
            except ValueError as exc:
                raise ValueError(str(exc)) from None
            self._reception_key = None
            if self.state == 'running' and self.supervisor is not None and not self.mock:
                self.audio.configure_backend(self.supervisor.backend_args)   # codecs apply live
                self.message = '受信方式を変更しました。コーデックは受信中のchへすぐ反映します（変調方式は次の受信開始から）。'
            else:
                self.message = '受信方式を保存しました（次の受信開始から反映）。'
        elif action == 'sdr_detect':
            purpose = request.get('purpose', 'list')
            if purpose not in ('list', 'assign'):
                raise ValueError('Invalid detection request')
            self._detect_start(purpose)
        elif action == 'rf_settings':
            from app import rf_settings
            changes = {key: request[key] for key in rf_settings.DEFAULTS if key in request}
            valid = {'mode': lambda v: v in dict((m, l) for l, m in rf_settings.MODES),
                     'iq_format': lambda v: v in dict((f, l) for l, f in rf_settings.IQ_FORMATS),
                     'correct_iq': lambda v: isinstance(v, bool),
                     'port': lambda v: not isinstance(v, bool) and isinstance(v, int) and 1 <= v <= 65535,
                     'max_clients': lambda v: not isinstance(v, bool) and isinstance(v, int) and 1 <= v <= 16}
            if not changes or not all(valid.get(k, lambda v: isinstance(v, str) and len(v) <= 256)(v) for k, v in changes.items()):
                raise ValueError('Invalid RF connection setting')
            if set(changes) - {'correct_iq'} and self.state != 'stopped':
                raise ValueError('受信を停止してから変更してください。')
            for key, value in changes.items():
                self.preferences.set(rf_settings.KEYS[key], value.strip() if isinstance(value, str) and key != 'token' else value)
            if 'correct_iq' in changes and self.supervisor is not None:
                setter = getattr(self.supervisor, 'set_correct_iq', None)
                if setter is not None and not setter(changes['correct_iq']):
                    self.message = 'Correct IQ：バックエンドの接続待ちです。設定は次の起動にも反映します。'
        elif action == 'dqpsk_settings':
            from app.dqpsk_settings import DEFAULTS, FLAGS
            changes = {key: request[key] for key in DEFAULTS if key in request}
            if not changes or any((not isinstance(v, bool)) if k in FLAGS else (not isinstance(v, str) or len(v) > 512)
                                  for k, v in changes.items()):
                raise ValueError('Invalid data reception setting')
            if 'enabled' in changes and self.state != 'stopped':
                raise ValueError('受信を停止してから変更してください。')
            if 'frequencies' in changes and changes['frequencies'].strip():
                from core.rf.dqpsk_options import parse_frequencies
                parse_frequencies(changes['frequencies'])   # refuse what the start could not use
            for key, value in changes.items():
                self.preferences.set('dqpsk/' + key, value.strip() if isinstance(value, str) else value)
        elif action == 'backend_args':
            import shlex
            value = request.get('value')
            if not isinstance(value, str) or len(value) > 2000:
                raise ValueError('Invalid backend arguments')
            shlex.split(value)   # refuse what the start could not parse
            self.preferences.set('backend_args', value.strip())
        elif action == 'cleanup_view':
            if not isinstance(request.get('open'), bool):
                raise ValueError('Invalid data cleanup request')
            self.cleanup_open = request['open']
            if self.cleanup_open:
                self._cleanup_refresh()
            else:
                self.cleanup_inventory = None
        elif action == 'cleanup_refresh':
            self._cleanup_refresh()
        elif action == 'cleanup_settings':
            from core.audio import data_cleanup as dc
            from app.data_cleanup_service import CAP_KINDS
            changes = {}
            if 'auto' in request:
                if not isinstance(request['auto'], bool):
                    raise ValueError('Invalid data cleanup setting')
                changes['cleanup/auto'] = request['auto']
            for kind, days in (request.get('keep_days') or {}).items():
                if kind not in dc.KINDS or isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= 3650:
                    raise ValueError('Invalid data cleanup setting')
                changes[f'cleanup/keep_days/{kind}'] = days
            if 'cap_gb' in request:
                cap = request['cap_gb']
                if isinstance(cap, bool) or not isinstance(cap, (int, float)) or not 0 <= cap <= 100000:
                    raise ValueError('Invalid data cleanup setting')
                changes['cleanup/cap_gb'] = round(float(cap), 1)
            for kind, on in (request.get('cap') or {}).items():
                if kind not in CAP_KINDS or not isinstance(on, bool):
                    raise ValueError('Invalid data cleanup setting')
                changes[f'cleanup/cap/{kind}'] = on
            if not changes:
                raise ValueError('Invalid data cleanup setting')
            for name, value in changes.items():
                self.preferences.set(name, value)
        elif action == 'cleanup_delete':
            selection = self._cleanup_selection(request.get('items'))
            if not selection:
                raise ValueError('削除するデータがありません。')
            self._cleanup_start(selection, automatic=False)
        elif action == 'cleanup_run_now':
            from core.audio import data_cleanup as dc
            enabled, policy = self._cleanup_policy()
            plan = dc.plan_auto(self.cleanup_inventory or dc.Inventory(self._cleanup_layout()), policy) if policy.active() else []
            if not plan:
                raise ValueError('今の設定で削除されるものはありません。')
            self._cleanup_start(plan, automatic=False)
        elif action == 'usage_reset':
            self.usage.monitor.reset_counts()
        elif action == 'window':
            pid = request.get('pid')
            if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
                raise ValueError('Invalid window process')
            self.window_pid = pid
        elif action == 'test_notification':
            from core.ui.audio_options import NOTIFY_CATEGORIES
            category = request.get('category', 'call')
            if category not in dict(NOTIFY_CATEGORIES):
                raise ValueError('Invalid notification category')
            label = dict(NOTIFY_CATEGORIES)[category]
            entry = request.get('entry')
            if entry is not None:   # a notified CSM / user code
                from core.ui.audio_options import notification_entries
                row = next((r for r in notification_entries(self.audio.values) if r['key'] == entry), None)
                if row is None:
                    raise ValueError('Invalid notification entry')
                label = row['label']
            self._notify('テスト通知' if category == 'call' and entry is None else f'テスト通知（{label}）',
                         '通知の表示と通知音を確認しています。', category=category,
                         entries=(entry,) if entry is not None else ())
        elif action == 'shutdown':
            self.closed.set()
        elif action != 'status':
            raise ValueError('Unknown action')
        self.error = ''
        self._publish_status()

    def _poll(self):
        if self.state != 'running':
            return
        if self.mock:
            if self._mock_frames is None:
                from core.ui.demo import demo_frames
                self._mock_frames = iter(demo_frames(self.channels, seconds=300., center=self.config.sdr.center_freq))
            try:
                frame = next(self._mock_frames)
            except StopIteration:
                self._mock_frames = None
                return
            self._publish_frame(frame, self.config.sdr.center_freq, 800000.)
            self._last_receiving = tuple(cell.receiving for cell in frame.cells)
            self._receiving = any(self._last_receiving)
            from types import SimpleNamespace
            views = {c.slot: SimpleNamespace(rx_status='OPEN' if cell.receiving else 'CLOSE', csm=cell.csm or None, sacch={},
                                             audio_status='', crc_percent=None if cell.crc < 0 else cell.crc, secret_key=None,
                                             secret_status='', signal_db=None, reception_quality=None)
                     for c, cell in zip(self.channels, frame.cells)}
            if self._check_notifications(views, time.monotonic()):
                self._publish_status()
            self._feed_usage(views, time.monotonic())
            self._perf_tick(time.monotonic())
            if not self.has_data:
                self.has_data = True
                self._publish_status()
        else:
            supervisor = self.supervisor
            supervisor.poll(0)
            if getattr(supervisor, 'exit_message', ''):
                message = supervisor.exit_message
                self._stop()
                self.error = message
                self._notify('受信が停止しました', '受信プロセスが終了しました。画面の詳細を確認してください。', category='stopped')
                self.message = 'A process exited.'
                self._publish_status()
                return
            for action, args in list(self._retry.items()):
                if action == 'squelch':
                    done = supervisor.set_squelch(*args)
                else:
                    auto, value, hardware, gains = args
                    done = supervisor.set_hackrf_gain(auto, gains.lna, gains.vga, gains.amp) if gains else supervisor.set_gain(auto, value, hardware)
                if done:
                    self._retry.pop(action, None)
            estimate = getattr(getattr(supervisor, 'aggregator', None), 'freq_error', None)
            if estimate is not None and estimate != self.freq_estimate:
                self.freq_estimate = estimate
                self._publish_status()
            chips = self._process_chips()
            backend = next((chip for chip in chips if chip['name'] == 'backend'), None)
            stalled = backend is not None and backend['state'] == 'STALLED'
            message = self.message
            if stalled and not self._stalled:
                message = STALLED_MESSAGE
            elif not stalled and self._stalled:
                message = f"Running ({getattr(supervisor, 'mode_label', 'full-stack')})."
            self._stalled = stalled
            if chips != self.processes or message != self.message:
                self.processes, self.message = chips, message
                self._publish_status()
            now = time.monotonic()
            views = getattr(getattr(supervisor, 'aggregator', None), 'channels', None) or {}
            notified = self._check_notifications(views, now)
            notified |= self._check_iq_trigger(views, now)
            notified |= self._check_health(now, backend['state'] if backend else None, estimate,
                                           any(getattr(v, 'rx_status', '') == 'OPEN' for v in views.values()))
            if notified:
                self._publish_status()
            aggregator = getattr(supervisor, 'aggregator', None)
            if self.gain_history.feed(getattr(aggregator, 'gain_state', None), now) and self.gain_view and self.follower_inbox is None:
                self._publish_status()
            self._feed_usage(views, now, aggregator)
            if self._trigger_dirty:
                self._trigger_dirty = False
                self._publish_status()
            self._perf_tick(now, getattr(aggregator, 'spectrum', None), getattr(aggregator, 'timing', None), views)
            from core.rf.channel_plan import call_stat_verified
            follower = self.follower_inbox is not None   # the C++ controller owns the display frame and the playing levels
            sample = frame_from_aggregator(supervisor.aggregator, self.channels, time.monotonic()-self._started_at,
                                           time.monotonic(), call_stat_verified=call_stat_verified(self.channels[0].frequency),
                                           no_spectrum=self._frames_raster, spectrum_needed=not follower)   # the follower reads only the receiving flags
            if sample:
                if not follower:
                    self._publish_frame(*sample)
                    self._playing_tick(sample[0], getattr(aggregator, 'spectrum', None), time.monotonic())
                self._last_receiving = tuple(cell.receiving for cell in sample[0].cells)
                self._receiving = any(self._last_receiving)
                if not self.has_data:
                    self.has_data = True
                    self._publish_status()
        self._eye_tick()
        if not self.mock:
            self._capture_tick()
        self._patrol_tick(time.monotonic())

    def run(self):
        next_sample = 0.
        try:
            self.start_background_key_tool()
        except Exception as exc:
            print(f'記録確認ツールの常駐起動に失敗: {exc}', flush=True)
        # 診断: STD_T98_CONTROLLER_PROFILE=<file> profiles this loop (cProfile), the stats written every 60 s.
        profile_path = os.environ.get('STD_T98_CONTROLLER_PROFILE')
        profiler = next_dump = None
        if profile_path:
            import cProfile
            profiler, next_dump = cProfile.Profile(), time.monotonic() + 60
            profiler.enable()
        try:
            while not self.closed.is_set():
                if profiler is not None and time.monotonic() >= next_dump:
                    profiler.disable()
                    try:
                        profiler.dump_stats(profile_path)
                    except OSError:
                        pass
                    profiler.enable()
                    next_dump = time.monotonic() + 60
                try:
                    request = self.commands.get(timeout=.02)
                    if isinstance(request.get('serial'), int):
                        self.serial_ack = request['serial']
                    try:
                        self._apply(request)
                    except Exception as exc:
                        if self.state == 'starting':
                            try:
                                self._stop()
                            except Exception:
                                pass
                        self.error = str(exc)
                        self._publish_status()
                except queue.Empty:
                    pass
                if time.monotonic() >= next_sample:
                    try:
                        self._poll()
                        self._cleanup_tick(time.monotonic())   # also while stopped, as Qt's timer
                        self._detect_tick()
                        self._rf_tick()
                        self._compare_tick(time.monotonic())
                        self._dqpsk_view_tick(time.monotonic())
                        self._radio_tick(time.monotonic())
                    except Exception as exc:
                        self.error = str(exc)
                        self._publish_status()
                    next_sample = time.monotonic()+.1
        finally:
            self.closed.set()
            try:
                self._stop()
            finally:
                self.sleep_inhibitor.close()


class ControllerServer:
    def __init__(self, controller):
        self.controller = controller
        self.socket = socket.socket()
        self.socket.bind(('127.0.0.1', 0))
        self.socket.listen(4)
        self.socket.settimeout(.2)
        self.port = self.socket.getsockname()[1]
        self.threads = []

    def client(self, sock):
        closed = threading.Event()
        try:
            sock.settimeout(3)
            kind, raw = receive(sock)
            request = json.loads(raw)
            if kind != 1 or not secrets.compare_digest(str(request.get('token', '')), self.controller.token):
                return
            sock.settimeout(.02)
            status_seq = snapshot_seq = eye_seq = -1
            # Request receiver owns framing; independent send loop can coalesce snapshots.
            def read_commands():
                try:
                    sock.settimeout(2)
                    while not closed.is_set() and not self.controller.closed.is_set():
                        try:
                            kind, body = receive(sock, closed)
                        except socket.timeout:
                            continue
                        if self.controller.follower_inbox is not None and kind in (4, 5):
                            # the C++ controller feeds a follower: service status packets (4) and the process chips (5)
                            self.controller.follower_inbox.append((kind, body if kind == 4 else json.loads(body)))
                            continue
                        if kind != 1:
                            raise ValueError('Expected JSON control')
                        self.controller.enqueue(json.loads(body))
                except (OSError, EOFError, ValueError, queue.Full):
                    closed.set()
            reader = threading.Thread(target=read_commands, daemon=True)
            reader.start()
            while not closed.is_set() and not self.controller.closed.is_set():
                with self.controller.lock:
                    a,b=self.controller.status_sequence,self.controller.snapshot_sequence
                    status,snapshot=self.controller.status_bytes,self.controller.snapshot_bytes
                    e,eye=self.controller.eye_sequence,self.controller.eye_bytes
                if a != status_seq:
                    sock.sendall(status);status_seq=a
                if b != snapshot_seq:
                    sock.sendall(snapshot);snapshot_seq=b
                if e != eye_seq:
                    if eye:
                        sock.sendall(eye)
                    eye_seq=e
                if self.controller.follower_calls is not None:
                    while True:
                        try:
                            call = self.controller.follower_calls.get_nowait()
                        except queue.Empty:
                            break
                        sock.sendall(packet(6, json.dumps(call).encode()))
                closed.wait(.02)
        except (OSError, EOFError, ValueError):
            pass
        finally:
            closed.set()
            sock.close()

    def run(self):
        owner = threading.Thread(target=self.controller.run, daemon=True)
        owner.start()
        try:
            while not self.controller.closed.is_set():
                try:
                    client, _ = self.socket.accept()
                except socket.timeout:
                    continue
                worker=threading.Thread(target=self.client,args=(client,),daemon=True)
                worker.start()
                self.threads = [t for t in self.threads if t.is_alive()]
                self.threads.append(worker)
        finally:
            self.controller.closed.set()
            self.socket.close()
            owner.join(60)
