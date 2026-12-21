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
"""audio_settings.json without Qt: the same file AudioControls writes.

The audio service re-reads the file every 0.5 s, so live volume / voice
output changes apply while receiving. Keys this module does not own are
kept as they are on disk. Reading, writing and the retried replace run in C
(core.settings_files).
"""
from pathlib import Path

from core import settings_files
from core.audio.channel_roles import ROLE_KEYS, apply_role
from core.audio.data_paths import restore_data_dir
from core.audio.recordings import channel_frequencies, default_data_dir, excluded_frequencies

SAVE_ATTEMPTS = 25
SAVE_RETRY_SEC = 0.02
VOLUME_RANGE = (0, 200)   # percent, as the Qt slider


def save_atomically(path, content):
    """Replace ``path`` in one step; Windows refuses the rename while the audio
    service has the file open, so retry briefly like the Qt QSaveFile path."""
    path = Path(path)
    try:
        settings_files.save(path, path.with_name(path.name + '.tmp'), content, policy=settings_files.RETRY_ALL,
                            attempts=SAVE_ATTEMPTS, delay=SAVE_RETRY_SEC)
    except OSError as error:
        raise OSError(f'設定を保存できませんでした: {error}') from None


class AudioSettingsFile:
    def __init__(self, repo_root, preferences, *, memory=False, path=None):
        self.repo_root = Path(repo_root)
        self.memory = memory
        self.path = Path(path) if path else default_data_dir(self.repo_root) / 'audio_settings.json'
        self.data_dir = restore_data_dir(preferences.get('record_dir', 'data') or 'data',
                                         self.repo_root, preferences.get('record_dir_mode', '') or '')
        self.values = {} if memory else self._read()

    def _read(self):
        return settings_files.read_object(self.path)

    @property
    def volume(self):
        value = self.values.get('volume', 1)
        try:
            percent = round(float(value) * 100)
        except (TypeError, ValueError):
            percent = 100
        return min(max(percent, VOLUME_RANGE[0]), VOLUME_RANGE[1])

    @property
    def voice_output(self):
        return bool(self.values.get('voice_output', True))

    def update(self, remove=(), **changes):
        # Re-read first: the audio settings window may have saved other keys.
        values = self.values if self.memory else self._read()
        values.update(changes)
        for key in remove:   # superseded keys, as AudioControls.save drops crc_min_percent
            values.pop(key, None)
        if not self.memory:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            save_atomically(self.path, settings_files.dumps(values))
        self.values = values

    def reload(self):
        """Pick up changes another window saved (keeps the last values if the file is unreadable)."""
        if not self.memory:
            values = self._read()
            if values or not self.path.exists():
                self.values = values

    def roles(self):
        """role -> set of Hz, normalized as the audio service reads them."""
        return {role: set(excluded_frequencies(self.values.get(key, []))) for role, key in ROLE_KEYS.items()}

    def set_role(self, frequencies, role, enabled):
        """As AudioControls.set_channels_role: only channels whose state changes are touched."""
        if not self.memory:
            self.values = self._read()
        roles = self.roles()
        changed = [f for f in frequencies if (f in roles[role]) != enabled]
        for frequency in changed:
            apply_role(roles, frequency, role, enabled)
        if changed:
            self.update(**{ROLE_KEYS[name]: sorted(values) for name, values in roles.items()})
        return bool(changed)

    def clear_role(self, role):
        self.update(**{ROLE_KEYS[role]: []})

    def configure_backend(self, backend_args):
        # Configured raster frequency excludes the radio's calibration correction.
        # channel_codecs: each channel's voice codec from the profile's 受信方式 (core.rf.reception_plan).
        from core.rf.reception_plan import channel_codecs
        self.update(frequencies=channel_frequencies(backend_args), channel_codecs=channel_codecs(backend_args))

    def service_args(self):
        return ('--audio-settings', str(self.path), '--record-dir', str(self.data_dir))
