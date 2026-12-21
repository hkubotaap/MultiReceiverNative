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
"""The controller's watching logic on the C functions (native_ui/src/watch_logic.c, in protocol_core).

Same names, arguments and results as app/iq_trigger.py, band_patrol.py, call_notifier.py and health_watch.py,
which stay as the reference. ``available()`` is False when protocol_core has no wl_* functions (an older build);
the app modules then keep their Python classes.
"""
import ctypes
import json
from pathlib import Path

from app.band_patrol import BandPatrol
from app.call_notifier import Notice
from app.health_watch import HealthAlert, HealthWatcher
from app.iq_trigger import IqTrigger

_NATIVE = Path(__file__).resolve().parents[1] / "native"
_TEXT = 40
_c_int, _i64, _dbl, _chr = ctypes.c_int, ctypes.c_int64, ctypes.c_double, ctypes.c_char


class _View(ctypes.Structure):
    _fields_ = [("channel_id", _c_int), ("open", _c_int), ("has_freq", _c_int), ("freq_hz", _i64),
                ("has_csm", _c_int), ("csm", _chr * _TEXT), ("has_uc", _c_int), ("user_code", _i64),
                ("call_stat_secret", _c_int), ("audio_key_wait", _c_int)]


class _Notice(ctypes.Structure):
    _fields_ = [("channel_id", _c_int), ("reasons", _c_int), ("has_csm", _c_int), ("csm", _chr * _TEXT),
                ("has_uc", _c_int), ("user_code", _i64), ("encrypted", _c_int)]


class _Patrol(ctypes.Structure):
    _fields_ = [("arrived", _dbl), ("last_active", _dbl), ("has_last_active", _c_int)]


class _Health(ctypes.Structure):
    _fields_ = [("stalled", _c_int), ("has_freq_since", _c_int), ("freq_alerted", _c_int), ("quiet_alerted", _c_int),
                ("freq_since", _dbl), ("last_active", _dbl)]


_library = []


def library():
    if not _library:
        lib = None
        try:
            manifest = _NATIVE / "protocol_core.json"
            lib = ctypes.CDLL(str(_NATIVE / json.loads(manifest.read_text(encoding="utf-8"))["library"]))
            if not hasattr(lib, "wl_parse_targets"):
                lib = None
            else:
                vp, cp, ip = ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(_c_int)
                lib.wl_parse_targets.argtypes = [cp, vp, _c_int, ip, vp, _c_int, ip]
                lib.wl_format_targets.argtypes = [cp, vp, _c_int]
                lib.wl_parse_user_codes.argtypes = [cp, vp, _c_int]
                lib.wl_summary_text.argtypes = [vp, _c_int, vp, vp, _c_int, vp, _c_int, vp, _c_int]
                lib.wl_warning_text.argtypes = [_c_int, _c_int, _c_int, _c_int, vp, _c_int]
                lib.wl_file_tag.argtypes = [_c_int, _i64, _i64, vp, _c_int]
                lib.wl_patrol_reset.argtypes = [vp, _dbl]
                lib.wl_patrol_due.argtypes = [vp, _dbl, _c_int, _c_int, _c_int, _c_int, _c_int]
                lib.wl_notifier_new.restype = vp
                lib.wl_notifier_free.argtypes = [vp]
                lib.wl_notifier_clear_calls.argtypes = [vp]
                lib.wl_notifier_update.argtypes = [vp, vp, _c_int, vp, _c_int, vp, _c_int, vp, _c_int, _dbl, _dbl, vp, _c_int]
                lib.wl_health_reset.argtypes = [vp, _dbl]
                lib.wl_health_update.argtypes = [vp, _dbl, _c_int, _c_int, _c_int, _c_int, _c_int, _c_int, _dbl, _c_int,
                                                 vp, vp, vp, _c_int]
        except (OSError, KeyError, ValueError):
            lib = None
        _library.append(lib)
    return _library[0]


def available():
    return library() is not None


def _text(function, *arguments, size=2048):
    buffer = ctypes.create_string_buffer(size)
    length = function(*arguments, buffer, size)
    if length < 0:
        raise ValueError("text too long")
    return buffer.raw[:length].decode("utf-8")


# --- the target lists ---------------------------------------------------------------------------
def parse_targets(text):
    lib = library()
    slots, hz = (_c_int * 256)(), (_i64 * 256)()
    slot_count, hz_count = _c_int(), _c_int()
    lib.wl_parse_targets(str(text).encode("utf-8"), slots, 256, ctypes.byref(slot_count), hz, 256, ctypes.byref(hz_count))
    return list(slots[:slot_count.value]), list(hz[:hz_count.value])


def format_targets(text):
    return _text(library().wl_format_targets, str(text).encode("utf-8"))


def parse_user_codes(text):
    codes = (_i64 * 256)()
    count = library().wl_parse_user_codes(str(text).encode("utf-8"), codes, 256)
    return list(codes[:count])


def summary_text(user_codes, slots, frequencies_hz, labels=None):
    codes, slot_array, hz = (_i64 * max(1, len(user_codes)))(*user_codes), (_c_int * max(1, len(slots)))(*slots), \
        (_i64 * max(1, len(frequencies_hz)))(*[int(value) for value in frequencies_hz])
    names = (ctypes.c_char_p * max(1, len(slots)))(*[((labels or {}).get(slot) or "").encode("utf-8") for slot in slots])
    return _text(library().wl_summary_text, codes, len(user_codes), slot_array, names, len(slots), hz, len(frequencies_hz))


def warning_text(on, user_codes, slots, frequencies_hz):
    return _text(library().wl_warning_text, int(bool(on)), len(user_codes), len(slots), len(frequencies_hz), size=256)


def file_tag(notice, frequency_hz):
    uc = notice.user_code
    return _text(library().wl_file_tag, int(uc is not None), int(uc or 0), int(frequency_hz or 0), size=256)


# --- patrol ------------------------------------------------------------------------------------
class NativeBandPatrol(BandPatrol):
    """BandPatrol with ``due`` evaluated in C (the state fields stay Python attributes)."""

    def due(self, now, settings, active):
        state = _Patrol(self.arrived, self.last_active or 0.0, self.last_active is not None)
        result = library().wl_patrol_due(ctypes.byref(state), now, int(settings.dwell_sec), int(bool(settings.hold)),
                                         int(settings.hang_sec), int(settings.max_stay_sec), int(bool(active)))
        self.last_active = state.last_active if state.has_last_active else None
        return bool(result)


# --- call notifier / IQ trigger ----------------------------------------------------------------
class _Calls:
    def __init__(self, notifier):
        self._notifier = notifier

    def clear(self):
        library().wl_notifier_clear_calls(self._notifier._handle)


class NativeCallNotifier:
    def __init__(self):
        self._handle = library().wl_notifier_new()
        self.calls = _Calls(self)

    def __del__(self):
        handle, self._handle = getattr(self, "_handle", None), None
        if handle:
            library().wl_notifier_free(handle)

    def update(self, channels, rules, frequency_of, now, cooldown=60):
        views = (_View * max(1, len(channels)))()
        count = 0
        for channel_id, view in channels.items():
            slot = views[count]
            slot.channel_id, slot.open = channel_id, int(view.rx_status == "OPEN")
            frequency = frequency_of(channel_id)
            slot.has_freq, slot.freq_hz = (1, int(frequency)) if frequency is not None else (0, 0)
            csm = view.csm or None
            slot.has_csm = int(csm is not None)
            slot.csm = (csm or "").encode("utf-8")[:_TEXT - 1]
            sacch = view.sacch or {}
            code = sacch.get("UserCode")
            slot.has_uc, slot.user_code = (1, int(code)) if code is not None else (0, 0)
            slot.call_stat_secret = int(sacch.get("CallStat") == 1)
            slot.audio_key_wait = int(view.audio_status in ("Key required", "Replaying from start"))
            count += 1
        frequencies = sorted(int(value) for value in rules.frequencies)
        codes = sorted(int(value) for value in rules.user_codes)
        csms = sorted(rules.csms)
        freq_array, code_array = (_i64 * max(1, len(frequencies)))(*frequencies), (_i64 * max(1, len(codes)))(*codes)
        csm_array = (ctypes.c_char_p * max(1, len(csms)))(*[value.encode("utf-8") for value in csms])
        out = (_Notice * 64)()
        written = library().wl_notifier_update(self._handle, views, count, freq_array, len(frequencies), code_array,
                                               len(codes), csm_array, len(csms), now, float(cooldown or 0), out, 64)
        names = {1: "周波数", 2: "CSM", 4: "ユーザーコード"}
        return [Notice(item.channel_id, tuple(names[bit] for bit in (1, 2, 4) if item.reasons & bit),
                       item.csm.decode("utf-8") if item.has_csm else None, item.user_code if item.has_uc else None,
                       bool(item.encrypted)) for item in out[:written]]


class NativeIqTrigger(IqTrigger):
    def __init__(self):
        self.notifier = NativeCallNotifier()


# --- health ------------------------------------------------------------------------------------
class NativeHealthWatcher(HealthWatcher):
    def __init__(self):
        self._state = _Health()
        self.reset(0.0)

    def reset(self, now):
        library().wl_health_reset(ctypes.byref(self._state), now)

    def update(self, now, settings, *, backend_state=None, freq_error=None, active=False):
        has_error, channels, estimate = 0, 0, 0.0
        if isinstance(freq_error, dict):
            try:
                channels, estimate, has_error = int(freq_error.get("channels", 0)), float(freq_error["estimate_hz"]), 1
            except (KeyError, TypeError, ValueError):
                has_error = 0
        keys, titles, bodies = (_c_int * 8)(), ((_chr * 96) * 8)(), ((_chr * 256) * 8)()
        count = library().wl_health_update(ctypes.byref(self._state), now, int(bool(settings.stall)), int(settings.freq_hz),
                                           int(settings.quiet_minutes), int(backend_state == "STALLED"), has_error,
                                           channels, estimate, int(bool(active)), keys, titles, bodies, 8)
        names = {1: "stall", 2: "stall_recovered", 3: "freq", 4: "quiet"}
        return [HealthAlert(names[keys[i]], titles[i].value.decode("utf-8"), bodies[i].value.decode("utf-8"))
                for i in range(count)]


# =================================================================================================
# Connection settings (native_ui/src/settings_logic.c): app/rf_settings.py, dqpsk_settings.py and dqpsk_overlay.DqpskActivity
# =================================================================================================
class _Raw(ctypes.Structure):
    _fields_ = [("tag", _c_int), ("flag", _c_int), ("text", _chr * 320)]


class _Rf(ctypes.Structure):
    _fields_ = [("mode", _chr * 16), ("client_host", _chr * 256), ("listen_host", _chr * 256), ("iq_format", _chr * 16),
                ("token", _chr * 320), ("correct_iq", _c_int), ("port", _i64), ("max_clients", _i64)]


class _Dqpsk(ctypes.Structure):
    _fields_ = [("enabled", _c_int), ("scan", _c_int), ("save_data", _c_int), ("save_iq", _c_int),
                ("frequencies", _chr * 320), ("directory", _chr * 320)]


_settings_ready = []


def settings_library():
    """protocol_core with the sl_* functions, or None."""
    lib = library()
    if lib is not None and not _settings_ready:
        _settings_ready.append(hasattr(lib, "sl_rf_read"))
        if _settings_ready[0]:
            vp, cp = ctypes.c_void_p, ctypes.c_char_p
            lib.sl_rf_read.argtypes = [vp, vp]
            lib.sl_rf_validate.argtypes = [vp]
            lib.sl_rf_hint.argtypes = [cp, cp, vp, _c_int]
            lib.sl_rf_host_tip.argtypes = [cp, vp, _c_int]
            lib.sl_rf_start_arguments.argtypes = [vp, cp, cp, vp, _c_int]
            lib.sl_dqpsk_read.argtypes = [vp, vp]
            lib.sl_dqpsk_backend_args.argtypes = [vp, vp, _c_int]
            lib.sl_activity_new.restype = vp
            lib.sl_activity_free.argtypes = [vp]
            lib.sl_activity_clear.argtypes = [vp]
            lib.sl_activity_update.argtypes = [vp, vp, vp, vp, _c_int, _dbl, vp]
    return lib if lib is not None and _settings_ready[0] else None


def settings_available():
    return settings_library() is not None


def _raw(value):
    """A stored preference as the C reader takes it: tag 0 None, 1 bool, 2 anything else (its str())."""
    item = _Raw()
    if value is None:
        item.tag = 0
    elif isinstance(value, bool):
        item.tag, item.flag, item.text = 1, int(value), str(value).encode("utf-8")[:319]
    else:
        item.tag, item.text = 2, str(value).encode("utf-8")[:319]
    return item


def _args(count, buffer):
    return [part.decode("utf-8") for part in buffer.raw.split(b"\0")[:count]]


def rf_read(get):
    from app import rf_settings
    keys = rf_settings.KEYS
    names = ("mode", "correct_iq", "client_host", "listen_host", "port", "max_clients", "iq_format", "token")
    raw = (_Raw * 8)(*[_raw(get(keys[name], rf_settings.DEFAULTS[name])) for name in names])
    out = _Rf()
    settings_library().sl_rf_read(raw, ctypes.byref(out))
    return dict(mode=out.mode.decode(), correct_iq=bool(out.correct_iq), client_host=out.client_host.decode("utf-8"),
                listen_host=out.listen_host.decode("utf-8"), port=out.port, max_clients=out.max_clients,
                iq_format=out.iq_format.decode(), token=out.token.decode("utf-8"))


def _rf_struct(values):
    out = _Rf()
    out.mode, out.client_host, out.listen_host = (values["mode"].encode(), values["client_host"].encode("utf-8"),
                                                  values["listen_host"].encode("utf-8"))
    out.iq_format, out.token, out.correct_iq = values["iq_format"].encode(), values["token"].encode("utf-8"), int(values["correct_iq"])
    out.port, out.max_clients = int(values["port"]), int(values["max_clients"])
    return out


def rf_validate(values):
    """rf_settings.validate: raises ValueError as the Python does (the token message is the same text)."""
    code = settings_library().sl_rf_validate(ctypes.byref(_rf_struct(values)))
    if code == 1:
        raise ValueError("RF access token must contain at least 16 bytes")
    if code == 2:
        raise ValueError("IP / ホスト名を入力してください")


def rf_hint(mode, iq_format):
    return _text(settings_library().sl_rf_hint, mode.encode(), iq_format.encode())


def rf_host_tip(mode):
    buffer = ctypes.create_string_buffer(512)
    length = settings_library().sl_rf_host_tip(mode.encode(), buffer, 512)
    return buffer.raw[:length].decode("utf-8")


def rf_start_arguments(values, remote_profile=None, squelch=None):
    buffer = ctypes.create_string_buffer(2048)
    count = settings_library().sl_rf_start_arguments(ctypes.byref(_rf_struct(values)), str(remote_profile).encode("utf-8"),
                                                     str(squelch).encode("utf-8"), buffer, 2048)
    return _args(count, buffer)


def dqpsk_read(get):
    from app import dqpsk_settings
    names = ("enabled", "frequencies", "scan", "directory", "save_data", "save_iq")
    raw = (_Raw * 6)(*[_raw(get("dqpsk/" + name, dqpsk_settings.DEFAULTS[name])) for name in names])
    out = _Dqpsk()
    settings_library().sl_dqpsk_read(raw, ctypes.byref(out))
    return dict(enabled=bool(out.enabled), frequencies=out.frequencies.decode("utf-8"), scan=bool(out.scan),
                directory=out.directory.decode("utf-8"), save_data=bool(out.save_data), save_iq=bool(out.save_iq))


def dqpsk_backend_args(values):
    item = _Dqpsk()
    item.enabled, item.scan, item.save_data, item.save_iq = (int(values["enabled"]), int(values["scan"]),
                                                             int(values["save_data"]), int(values["save_iq"]))
    item.frequencies, item.directory = values["frequencies"].encode("utf-8"), values["directory"].encode("utf-8")
    buffer = ctypes.create_string_buffer(2048)
    count = settings_library().sl_dqpsk_backend_args(ctypes.byref(item), buffer, 2048)
    if count == -1:
        raise ValueError("対象周波数をMHzで1～8件指定してください（カンマ区切り）。")
    if count < 0:
        raise ValueError("DQPSK arguments too long")
    return _args(count, buffer)


class NativeDqpskActivity:
    def __init__(self):
        self._handle = settings_library().sl_activity_new()

    def __del__(self):
        handle, self._handle = getattr(self, "_handle", None), None
        if handle:
            settings_library().sl_activity_free(handle)

    def update(self, states, now):
        items = list(states.items())
        n = max(1, len(items))
        frequencies, bursts, seconds = (_i64 * n)(), (_i64 * n)(), (_dbl * n)()
        for index, (frequency, state) in enumerate(items):
            frequencies[index] = int(frequency)
            bursts[index] = int(state.get("confirmed_bursts", 0))
            seconds[index] = float(state.get("burst_seconds") or 0.0)
        on_air = (_c_int * n)()
        settings_library().sl_activity_update(self._handle, frequencies, bursts, seconds, len(items), now, on_air)
        return {frequency: state for index, (frequency, state) in enumerate(items) if on_air[index]}

    def clear(self):
        settings_library().sl_activity_clear(self._handle)


# =================================================================================================
# Permit rules (native_ui/src/permit_rules.c): app/usage_monitor.py channel_key, PermitRule.parse / cells, evaluate,
# load_rules / save_rules. The results are the Python PermitRule objects the rest of the application uses.
# =================================================================================================
_PR_TEXT = 512


class _Channel(ctypes.Structure):
    _fields_ = [("is_hz", _c_int), ("hz", _i64), ("text", _chr * 48)]


class _Rule(ctypes.Structure):
    _fields_ = [("csm", _chr * _PR_TEXT), ("has_uc", _c_int), ("uc", ctypes.c_uint8 * 64), ("key_count", _c_int),
                ("keys", ctypes.c_int32 * 64), ("channel_count", _c_int), ("channels", _Channel * 64), ("secret", _c_int),
                ("note", _chr * _PR_TEXT), ("registered", _chr * 16)]


class _Call(ctypes.Structure):
    _fields_ = [("has_csm", _c_int), ("ended", _c_int), ("data", _c_int), ("has_uc", _c_int), ("user_code", _i64),
                ("encrypted", _c_int), ("has_key", _c_int), ("key", _i64), ("key_estimated", _c_int),
                ("channel_count", _c_int), ("channels", _Channel * 64)]


_permit_ready = []


def permit_library():
    lib = library()
    if lib is not None and not _permit_ready:
        _permit_ready.append(hasattr(lib, "pr_parse"))
        if _permit_ready[0]:
            vp, cp = ctypes.c_void_p, ctypes.c_char_p
            lib.pr_channel_key.argtypes = [cp, vp]
            lib.pr_parse.argtypes = [cp, cp, cp, cp, cp, cp, cp, vp, vp, _c_int]
            lib.pr_cells.argtypes = [vp, vp, _c_int]
            lib.pr_equal.argtypes = [vp, vp]
            lib.pr_evaluate.argtypes = [vp, vp, _c_int, vp, _c_int, ctypes.POINTER(_c_int), vp, _c_int]
            lib.pr_load.argtypes = [cp, vp, _c_int, vp, _c_int, ctypes.POINTER(_c_int)]
            lib.pr_save.argtypes = [cp, vp, _c_int]
    return lib if lib is not None and _permit_ready[0] else None


def permit_available():
    return permit_library() is not None


def _channel_value(item):
    return item.hz if item.is_hz else item.text.decode("utf-8")


def channel_key(text):
    out = _Channel()
    return _channel_value(out) if permit_library().pr_channel_key(str(text).encode("utf-8"), ctypes.byref(out)) else None


def _rule_from_struct(item):
    from app.usage_monitor import PermitRule
    codes = frozenset(index for index in range(512) if item.uc[index >> 3] & (1 << (index & 7))) if item.has_uc else None
    return PermitRule(item.csm.decode("utf-8"), codes, frozenset(item.keys[:item.key_count]) or None,
                      frozenset(_channel_value(item.channels[i]) for i in range(item.channel_count)) or None,
                      None if item.secret < 0 else bool(item.secret), item.note.decode("utf-8"), item.registered.decode("utf-8"))


def _channel_struct(slot, value):
    if isinstance(value, int):
        slot.is_hz, slot.hz = 1, value
    else:
        slot.is_hz, slot.text = 0, str(value).encode("utf-8")[:47]


def _rule_to_struct(rule):
    item = _Rule()
    item.csm, item.note, item.registered = rule.csm.encode("utf-8"), rule.note.encode("utf-8"), rule.registered.encode("utf-8")
    if rule.user_codes:
        item.has_uc = 1
        for code in rule.user_codes:
            item.uc[code >> 3] |= 1 << (code & 7)
    keys = sorted(rule.keys or ())
    item.key_count = len(keys)
    for index, key in enumerate(keys):
        item.keys[index] = key
    channels = sorted(rule.channels or (), key=lambda v: (isinstance(v, int), v if isinstance(v, int) else 0, "" if isinstance(v, int) else v))
    item.channel_count = len(channels)
    for index, value in enumerate(channels):
        _channel_struct(item.channels[index], value)
    item.secret = -1 if rule.secret is None else int(rule.secret)
    return item


def parse_rule(csm, uc="", key="", ch="", secret="", note="", registered=""):
    """PermitRule.parse in C: the PermitRule, or ValueError with the Python's text."""
    item, error = _Rule(), ctypes.create_string_buffer(1024)
    arguments = [str(value if value is not None else "").encode("utf-8") for value in
                 (csm, uc, key, ch, "" if secret is None else secret, note or "", registered or "")]
    if permit_library().pr_parse(*arguments, ctypes.byref(item), error, 1024):
        raise ValueError(error.value.decode("utf-8"))
    return _rule_from_struct(item)


def rule_cells(rule):
    buffer = ctypes.create_string_buffer(8192)
    length = permit_library().pr_cells(ctypes.byref(_rule_to_struct(rule)), buffer, 8192)
    return tuple(part.decode("utf-8") for part in buffer.raw[:length].split(b"\0")[:6])


def evaluate_call(call, rules_by_csm, channel_keys):
    """usage_monitor.evaluate in C: (verdict, reasons, note)."""
    from app import usage_monitor as um
    item = _Call()
    item.has_csm, item.ended, item.data = int(call.csm is not None), int(bool(call.ended)), int(bool(getattr(call, "data", False)))
    item.has_uc, item.user_code = (1, int(call.user_code)) if call.user_code is not None else (0, 0)
    item.encrypted = -1 if call.encrypted is None else int(bool(call.encrypted))
    item.has_key, item.key = (1, int(call.key)) if call.key is not None else (0, 0)
    item.key_estimated = int(bool(call.key_estimated))
    keys = list(channel_keys)[:64]
    item.channel_count = len(keys)
    for index, value in enumerate(keys):
        _channel_struct(item.channels[index], value)
    rules = rules_by_csm.get(call.csm) if call.csm is not None else None
    rules = list(rules or [])
    array = (_Rule * max(1, len(rules)))(*[_rule_to_struct(rule) for rule in rules])
    reasons, note, count = ctypes.create_string_buffer(2048), ctypes.create_string_buffer(1024), _c_int()
    verdict = permit_library().pr_evaluate(ctypes.byref(item), array, len(rules), reasons, 2048, ctypes.byref(count), note, 1024)
    names = {0: um.PENDING, 1: um.OK, 2: um.VIOLATION, 3: um.UNREGISTERED, 4: um.UNVERIFIED, 5: um.NO_CSM}
    return (names[verdict], tuple(part.decode("utf-8") for part in reasons.raw.split(b"\0")[:count.value]),
            note.value.decode("utf-8"))


def load_permit_rules(path):
    """usage_monitor.load_rules in C: (rules, errors)."""
    rules, errors, count = (_Rule * 1024)(), ctypes.create_string_buffer(65536), _c_int()
    total = permit_library().pr_load(str(path).encode("utf-8"), rules, 1024, errors, 65536, ctypes.byref(count))
    if total < 0:
        raise OSError(f"cannot read {path}")
    return ([_rule_from_struct(rules[i]) for i in range(total)],
            [part.decode("utf-8") for part in errors.raw.split(b"\0")[:count.value]])


def save_permit_rules(path, rules):
    array = (_Rule * max(1, len(rules)))(*[_rule_to_struct(rule) for rule in rules])
    if permit_library().pr_save(str(path).encode("utf-8"), array, len(rules)):
        raise OSError(f"cannot write {path}")


# =================================================================================================
# The daily call log (native_ui/src/call_log.c): app/usage_monitor.py call_log_row, parse_log_stamp, read_call_log
# =================================================================================================
class _ClCall(ctypes.Structure):
    _fields_ = [("label", _chr * 128), ("has_freq", _c_int), ("frequency_hz", _dbl), ("started", _dbl), ("last_open", _dbl),
                ("has_csm", _c_int), ("csm", _chr * 96), ("has_uc", _c_int), ("user_code", _i64), ("encrypted", _c_int),
                ("has_key", _c_int), ("key", _i64), ("key_estimated", _c_int), ("verdict", _c_int), ("reasons", _chr * 512),
                ("data", _c_int), ("level_sum", _dbl), ("crc_sum", _dbl), ("level_count", _c_int), ("crc_count", _c_int),
                ("has_reception", _c_int), ("reception", _i64 * 8), ("channel_count", _c_int), ("channels", _Channel * 2)]


_log_ready = []


def log_library():
    lib = library()
    if lib is not None and not _log_ready:
        _log_ready.append(hasattr(lib, "cl_row"))
        if _log_ready[0]:
            vp, cp = ctypes.c_void_p, ctypes.c_char_p
            lib.cl_row.argtypes = [vp, _dbl, cp, vp, _c_int]
            lib.cl_parse_stamp.argtypes = [cp, vp]
            lib.cl_from_row.argtypes = [vp, _c_int, vp]
            lib.cl_open.argtypes = [cp]
            lib.cl_open.restype = vp
            lib.cl_next.argtypes = [vp, vp]
            lib.cl_close.argtypes = [vp]
    return lib if lib is not None and _log_ready[0] else None


def log_available():
    return log_library() is not None


_VERDICTS = ("PENDING", "OK", "VIOLATION", "UNREGISTERED", "UNVERIFIED", "NO_CSM")


def log_row(call, wall_start, aliases=None):
    """usage_monitor.call_log_row in C: the 22 CSV fields (the Python one returns a tuple of mixed str / int)."""
    from core.audio.reception_quality import COUNT_FIELDS
    item = _ClCall()
    item.label = call.channel_label.encode("utf-8")[:127]
    item.has_freq, item.frequency_hz = (1, float(call.frequency_hz)) if call.frequency_hz else (0, 0.0)
    item.started, item.last_open = call.started, call.last_open
    item.has_csm, item.csm = int(bool(call.csm)), (call.csm or "").encode("utf-8")[:95]
    item.has_uc, item.user_code = (1, int(call.user_code)) if call.user_code is not None else (0, 0)
    item.encrypted = -1 if call.encrypted is None else int(bool(call.encrypted))
    item.has_key, item.key = (1, int(call.key)) if call.key is not None else (0, 0)
    item.key_estimated = int(bool(call.key_estimated))
    item.verdict = _VERDICTS.index(call.verdict)
    item.reasons = " / ".join(call.reasons).encode("utf-8")[:511]
    item.data = int(bool(call.data))
    item.level_sum, item.level_count, item.crc_sum, item.crc_count = call.level_sum, call.level_count, call.crc_sum, call.crc_count
    if call.reception:
        item.has_reception = 1
        for index, name in enumerate(COUNT_FIELDS + ("max_gap_ms",)):
            item.reception[index] = int(call.reception.get(name, 0))
    alias = (aliases or {}).get(call.csm or "", "")
    buffer = ctypes.create_string_buffer(4096)
    length = log_library().cl_row(ctypes.byref(item), wall_start, alias.encode("utf-8"), buffer, 4096)
    if length < 0:
        raise ValueError("call log row too long")
    return tuple(part.decode("utf-8") for part in buffer.raw[:length].split(b"\0")[:22])


def parse_log_stamp(text):
    value = _dbl()
    if not log_library().cl_parse_stamp(str(text).encode("utf-8"), ctypes.byref(value)):
        raise ValueError(f"time data {text!r} does not match format '%Y-%m-%d %H:%M:%S'")
    return value.value


def _call_from_struct(item):
    from app.usage_monitor import CallRecord
    from core.audio.reception_quality import COUNT_FIELDS
    keys = {_channel_value(item.channels[i]) for i in range(item.channel_count)}
    reception = dict(zip(COUNT_FIELDS + ("max_gap_ms",), item.reception[:8])) if item.has_reception else None
    return CallRecord(
        0, item.label.decode("utf-8"), item.frequency_hz if item.has_freq else None, item.started, item.last_open,
        item.csm.decode("utf-8") if item.has_csm else None, item.user_code if item.has_uc else None,
        None if item.encrypted < 0 else bool(item.encrypted), item.key if item.has_key else None, ended=True, alerted=True,
        channel_keys=frozenset(keys), key_estimated=bool(item.key_estimated), data=bool(item.data),
        level_sum=item.level_sum, level_count=item.level_count, crc_sum=item.crc_sum, crc_count=item.crc_count,
        reception=reception)


def read_log(path):
    """usage_monitor.read_call_log in C: the ended CallRecords of a daily log, oldest first ([] when unreadable)."""
    handle = log_library().cl_open(str(path).encode("utf-8"))
    if not handle:
        return []
    calls, item = [], _ClCall()
    try:
        while log_library().cl_next(handle, ctypes.byref(item)):
            calls.append(_call_from_struct(item))
    finally:
        log_library().cl_close(handle)
    return calls


# =================================================================================================
# The 受信品質 tab (native_ui/src/quality_view.c): app/station_quality.py + app/usage_views.py quality_view in one call
# =================================================================================================
_quality_ready = []


def quality_library():
    lib = library()
    if lib is not None and not _quality_ready:
        _quality_ready.append(hasattr(lib, "qv_view"))
        if _quality_ready[0]:
            vp, cp = ctypes.c_void_p, ctypes.c_char_p
            lib.qv_new.restype = vp
            lib.qv_free.argtypes = [vp]
            lib.qv_view.restype = vp
            lib.qv_view.argtypes = [vp, cp, _dbl, _c_int, _c_int, cp, vp, _c_int, _c_int, _c_int, _c_int, _c_int, cp, vp, _c_int]
            lib.qv_free_text.argtypes = [vp]
    return lib if lib is not None and _quality_ready[0] else None


def quality_available():
    return quality_library() is not None


class NativeQualityLog:
    """The daily logs read incrementally and viewed in C (one handle keeps the parsed days)."""

    def __init__(self):
        self._handle = quality_library().qv_new()

    def __del__(self):
        handle, self._handle = getattr(self, "_handle", None), None
        if handle:
            quality_library().qv_free(handle)

    def view(self, log_dir, aliases, *, days, by_channel, metric, terms, min_calls, measured_only, shared_axis, shared_level,
             selected, now):
        lib = quality_library()
        words = [str(term).encode("utf-8") for term in terms]
        pairs = [text.encode("utf-8") for csm, alias in aliases.items() for text in (csm, alias)]
        word_array = (ctypes.c_char_p * max(1, len(words)))(*words)
        pair_array = (ctypes.c_char_p * max(1, len(pairs)))(*pairs)
        pointer = lib.qv_view(self._handle, str(log_dir).encode("utf-8"), now, int(days), int(bool(by_channel)), metric.encode(),
                              word_array, len(words), int(min_calls), int(bool(measured_only)), int(bool(shared_axis)),
                              int(bool(shared_level)), selected.encode("utf-8") if selected else None, pair_array, len(aliases))
        if not pointer:
            raise MemoryError("quality view")
        try:
            return json.loads(ctypes.string_at(pointer).decode("utf-8"))
        finally:
            lib.qv_free_text(pointer)


# =================================================================================================
# The usage report (native_ui/src/usage_report.c): app/usage_report.py build_report / report_summary / write_csv / write_html
# =================================================================================================
_report_ready = []


def report_library():
    lib = library()
    if lib is not None and not _report_ready:
        _report_ready.append(hasattr(lib, "ur_build"))
        if _report_ready[0]:
            vp, cp = ctypes.c_void_p, ctypes.c_char_p
            lib.ur_build.restype = vp
            lib.ur_build.argtypes = [cp, _dbl, _dbl, vp, _c_int, vp, _c_int]
            lib.ur_free.argtypes = [vp]
            lib.ur_summary.restype = vp
            lib.ur_summary.argtypes = [vp]
            lib.ur_free_text.argtypes = [vp]
            lib.ur_write_csv.argtypes = [vp, cp]
            lib.ur_write_html.argtypes = [vp, cp, _dbl]
    return lib if lib is not None and _report_ready[0] else None


def report_available():
    return report_library() is not None


class NativeReport:
    """A report collected in C: the summary line and the two files."""

    def __init__(self, log_dir, since, until, rules, aliases):
        lib = report_library()
        rule_items = [text.encode("utf-8") for rule in rules for text in (rule.csm, rule.note)]
        alias_items = [text.encode("utf-8") for csm, alias in aliases.items() for text in (csm, alias)]
        rule_array = (ctypes.c_char_p * max(1, len(rule_items)))(*rule_items)
        alias_array = (ctypes.c_char_p * max(1, len(alias_items)))(*alias_items)
        self._handle = lib.ur_build(str(log_dir).encode("utf-8"), since, until, rule_array, len(rules), alias_array, len(aliases))
        if not self._handle:
            raise MemoryError("usage report")

    def __del__(self):
        handle, self._handle = getattr(self, "_handle", None), None
        if handle:
            report_library().ur_free(handle)

    def summary(self):
        lib = report_library()
        pointer = lib.ur_summary(self._handle)
        try:
            return ctypes.string_at(pointer).decode("utf-8")
        finally:
            lib.ur_free_text(pointer)

    def write_csv(self, path):
        if report_library().ur_write_csv(self._handle, str(path).encode("utf-8")):
            raise OSError(f"cannot write {path}")
        return path

    def write_html(self, path, now=None):
        import time
        if report_library().ur_write_html(self._handle, str(path).encode("utf-8"), time.time() if now is None else now):
            raise OSError(f"cannot write {path}")
        return path


# =================================================================================================
# Occupancy (native_ui/src/occupancy.c): app/usage_monitor.OccupancyTracker
# =================================================================================================
class _OcLoad(ctypes.Structure):
    _fields_ = [("channel_id", _i64), ("now", _dbl), ("average", _dbl), ("peak", _dbl), ("low", _dbl), ("peak_minute", _dbl),
                ("noise", _dbl), ("has_peak_minute", _c_int), ("calls", _i64)]


_occupancy_ready = []


def occupancy_library():
    lib = library()
    if lib is not None and not _occupancy_ready:
        _occupancy_ready.append(hasattr(lib, "oc_new"))
        if _occupancy_ready[0]:
            vp = ctypes.c_void_p
            lib.oc_new.restype = vp
            lib.oc_free.argtypes = [vp]
            lib.oc_reset.argtypes = [vp, vp, _c_int]
            lib.oc_update.argtypes = [vp, vp, _c_int, vp, _c_int, _dbl]
            lib.oc_pause.argtypes = [vp]
            lib.oc_started.argtypes = [vp, vp]
            lib.oc_loads.argtypes = [vp, _dbl, _c_int, vp, vp]
            lib.oc_get.argtypes = [vp, vp, vp, vp, vp, vp]
            lib.oc_set.argtypes = [vp, vp, vp, vp, vp, vp]
    return lib if lib is not None and _occupancy_ready[0] else None


def occupancy_available():
    return occupancy_library() is not None


class NativeOccupancyTracker:
    """OccupancyTracker's interface on the C state."""
    SECOND_SLOTS = 60
    MINUTE_SLOTS = 24 * 60
    STATE_VERSION = 1

    def __init__(self, channel_ids=()):
        self._handle = occupancy_library().oc_new()
        self.reset(channel_ids)

    def __del__(self):
        handle, self._handle = getattr(self, "_handle", None), None
        if handle:
            occupancy_library().oc_free(handle)

    def reset(self, channel_ids):
        self.channel_ids = tuple(channel_ids)
        ids = (_i64 * max(1, len(self.channel_ids)))(*self.channel_ids)
        occupancy_library().oc_reset(self._handle, ids, len(self.channel_ids))

    @property
    def started_at(self):
        value = _dbl()
        return value.value if occupancy_library().oc_started(self._handle, ctypes.byref(value)) else None

    def update(self, open_ids, now, confirmed_ids=None):
        opened = list(open_ids)
        confirmed = None if confirmed_ids is None else list(confirmed_ids)
        open_array = (_i64 * max(1, len(opened)))(*opened)
        confirmed_array = None if confirmed is None else (_i64 * max(1, len(confirmed)))(*confirmed)
        occupancy_library().oc_update(self._handle, open_array, len(opened), confirmed_array,
                                      0 if confirmed is None else len(confirmed), now)

    def pause(self):
        occupancy_library().oc_pause(self._handle)

    def _arrays(self):
        import numpy as np
        n = len(self.channel_ids)
        arrays = dict(min_busy=np.zeros((n, self.MINUTE_SLOTS)), min_calls=np.zeros((n, self.MINUTE_SLOTS), dtype=np.int32),
                      min_seen=np.zeros(self.MINUTE_SLOTS), min_stamp=np.zeros(self.MINUTE_SLOTS, dtype=np.int64),
                      min_noise=np.zeros((n, self.MINUTE_SLOTS)))
        occupancy_library().oc_get(self._handle, *(arrays[name].ctypes.data for name in
                                                    ("min_busy", "min_calls", "min_seen", "min_stamp", "min_noise")))
        return arrays

    def save(self, path):
        import numpy as np
        from pathlib import Path
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        arrays = self._arrays()
        with tmp.open("wb") as handle:
            np.savez_compressed(handle, version=self.STATE_VERSION, channel_ids=np.array(self.channel_ids), **arrays)
        tmp.replace(path)

    def load(self, path):
        import numpy as np
        try:
            with np.load(path) as data:
                if int(data["version"]) != self.STATE_VERSION or tuple(data["channel_ids"]) != self.channel_ids:
                    return False
                arrays = {name: data[name] for name in ("min_busy", "min_calls", "min_seen", "min_stamp", "min_noise")}
        except (OSError, KeyError, ValueError):
            return False
        n = len(self.channel_ids)
        if arrays["min_busy"].shape != (n, self.MINUTE_SLOTS):
            return False
        kinds = dict(min_busy=np.float64, min_calls=np.int32, min_seen=np.float64, min_stamp=np.int64, min_noise=np.float64)
        typed = {name: np.ascontiguousarray(value.astype(kinds[name])) for name, value in arrays.items()}
        occupancy_library().oc_set(self._handle, *(typed[name].ctypes.data for name in
                                                    ("min_busy", "min_calls", "min_seen", "min_stamp", "min_noise")))
        return True

    def loads(self, now, window_minutes=60):
        import numpy as np
        from app.usage_monitor import ChannelLoad
        n, w = len(self.channel_ids), int(window_minutes)
        out, shares = (_OcLoad * max(1, n))(), np.zeros((n, w))
        occupancy_library().oc_loads(self._handle, now, w, out, shares.ctypes.data)
        return [ChannelLoad(item.channel_id, item.now, item.average, item.peak, item.low,
                            item.peak_minute if item.has_peak_minute else None, item.calls, shares[row], item.noise)
                for row, item in enumerate(out[:n])]


# =================================================================================================
# The data cleanup inventory (native_ui/src/data_inventory.c): core/audio/data_cleanup.Inventory
# =================================================================================================
class _DiRecord(ctypes.Structure):
    _fields_ = [("root", _c_int), ("day", _chr * 12), ("path", _chr * 1040), ("bytes", _i64), ("count", _i64),
                ("newest", _dbl), ("file_count", _i64), ("is_folder", _c_int)]


_inventory_ready = []


def inventory_library():
    lib = library()
    if lib is not None and not _inventory_ready:
        _inventory_ready.append(hasattr(lib, "di_scan"))
        if _inventory_ready[0]:
            cp = ctypes.c_char_p
            lib.di_scan.restype = ctypes.POINTER(_DiRecord)
            lib.di_scan.argtypes = [cp, cp, cp, cp, cp, cp, cp, ctypes.POINTER(_c_int)]
            lib.di_free.argtypes = [ctypes.c_void_p]
    return lib if lib is not None and _inventory_ready[0] else None


def inventory_available():
    import os
    return os.name == "nt" and inventory_library() is not None


class LazyEntry:
    """data_cleanup.Entry whose ``files`` (the tuples of every file in a folder) are listed only when asked for:
    the 370,000 tuples of a real data folder are 60 MB nobody reads until a day is selected for deletion."""
    __slots__ = ("path", "bytes", "count", "newest", "_files", "_folder")

    def __init__(self, path, size, count, newest, folder):
        self.path, self.bytes, self.count, self.newest, self._folder, self._files = path, size, count, newest, folder, None

    @property
    def files(self):
        if self._files is None:
            from core.audio import data_cleanup
            self._files = data_cleanup._walk(self.path) if self._folder else []
        return self._files


def native_inventory_class():
    from core.audio import data_cleanup

    class NativeInventory(data_cleanup.Inventory):
        def __init__(self, layout):
            self.layout = layout
            self.entries = {}
            self.audio_counts = {}
            count = _c_int()
            lib = inventory_library()
            paths = [text.encode("utf-8") for text in (layout.raw, layout.edu, layout.rec, layout.dqpsk, layout.monitor,
                                                       layout.iq_capture, layout.gain_compare)]
            records = lib.di_scan(*paths, ctypes.byref(count))
            try:
                kinds = ("audio", "audio", "wav", "dqpsk", "monitor", "iq")
                for index in range(count.value):
                    record = records[index]
                    day = record.day.decode("ascii")
                    if record.root == 0:
                        self.audio_counts[day] = self.audio_counts.get(day, 0) + record.count
                    self.entries.setdefault((kinds[record.root], day), []).append(
                        LazyEntry(record.path.decode("utf-8"), record.bytes, record.count, record.newest, bool(record.is_folder)))
            finally:
                lib.di_free(records)

    return NativeInventory
