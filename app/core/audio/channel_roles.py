# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Per-frequency listening roles (no Qt): shared by the Qt window and the native controller."""

# Role, short title (settings table column), audio_settings.json key.
CHANNEL_ROLES = (("exclude", "除外", "excluded_frequencies"),
                 ("mute", "聞かない", "mute_frequencies"),
                 ("solo", "ソロ", "solo_frequencies"),
                 ("priority", "優先", "priority_frequencies"),
                 ("notify", "通知", "notify_frequencies"))
ROLE_KEYS = {role: key for role, _, key in CHANNEL_ROLES}
# Turning a role on clears the roles that contradict it.
ROLE_CONFLICTS = {"exclude": {"mute", "solo", "priority", "notify"},
                  "mute": {"exclude", "solo", "priority"},
                  "solo": {"exclude", "mute"},
                  "priority": {"exclude", "mute"},
                  "notify": {"exclude"}}
# Right-click menu wording: role, label, tooltip.
ROLE_ACTIONS = (
    ("exclude", "受信・録音から除外", "再生・録音・秘話鍵探索を行いません。"),
    ("mute", "聞かない（再生しない・録音は継続）", "音声を再生しません。受信・録音・通知は続けます。"),
    ("solo", "ソロ（このチャンネルを聴く）", "ソロのチャンネルだけを再生します。録音は全チャンネル継続します。"),
    ("priority", "優先（通話中は他を小さく）", "このチャンネルの音声が出ている間、他のチャンネルの音量を下げます。"),
    ("notify", "通知（通話開始を知らせる）", "通話が始まったらデスクトップ通知 / 通知音で知らせます。"),
)


def apply_role(roles, frequency, role, enabled):
    """Enable/disable a role on ``roles`` (role -> set of Hz), clearing contradicting roles."""
    if not enabled:
        roles[role].discard(frequency)
        return
    roles[role].add(frequency)
    for other in ROLE_CONFLICTS[role]:
        roles[other].discard(frequency)
