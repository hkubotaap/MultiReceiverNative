# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""記録確認ツールの「音量・聞き取り調整」ウィンドウ。

受信中のスピーカー再生(音声・録音設定の「再生」タブ)と同じ調整項目を持つが、値はこのツール専用で、
受信側の audio_settings.json には書かない。値の保存と再生への反映は呼び出し側(key_tool)が行う。
"""
import tkinter as tk
from tkinter import ttk

from core.audio.listening_enhance import (AGC_SPEEDS, LISTEN_RANGES, OFF_AT_MAXIMUM, TONE_KEYS, clean_speed,
                                          clean_value)
from core.ui.audio_options import FIELDS_BY_NAME

SECTIONS = (
    ("音量の自動調整（AGC）", "「受信と同じ処理」の試聴にだけ効きます。", ("agc_target_db", "agc_max_boost_db", "agc_speed", "agc_floor_db")),
    ("全体の音量", "", ("listen_gain_db",)),
    ("聞き取りやすくする", "どの試聴処理にも効きます。保存される録音は変わりません。",
     ("listen_noise_percent", "listen_low_cut_hz", "listen_high_cut_hz", "listen_clarity_db", "listen_compression")),
)
SIGNED = ("agc_max_boost_db", "listen_gain_db", "listen_clarity_db")


def value_text(name, value):
    """The right-hand label of a slider: the special text at its minimum, オフ at the far end of the cut."""
    field = FIELDS_BY_NAME[name]
    if value == field.minimum and field.special:
        return field.special
    if name in OFF_AT_MAXIMUM and value == field.maximum:
        return "オフ"
    return f"{'+' if name in SIGNED and value > 0 else ''}{value}{field.suffix}"


class ListenTuningWindow(tk.Toplevel):
    """``values``: the stored settings (only what was ever changed). ``on_change(name, value)`` is called
    when a slider is released or a speed is chosen; ``on_reset()`` for 初期値に戻す."""

    def __init__(self, master, values, on_change, on_reset):
        super().__init__(master)
        self.title("音量・聞き取り調整（記録確認ツール専用）")
        self.resizable(False, False)
        self.transient(master)
        self._on_change, self._on_reset = on_change, on_reset
        self._vars, self._labels = {}, {}
        self._speed = tk.StringVar(value=clean_speed(values.get("agc_speed")))
        body = ttk.Frame(self, padding=10)
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(0, weight=1)
        row = 0
        for title, note, names in SECTIONS:
            box = ttk.LabelFrame(body, text=title, padding=(8, 4, 8, 6))
            box.grid(row=row, column=0, sticky="ew", pady=(0, 8))
            box.columnconfigure(1, weight=1)
            line = 0
            for name in names:
                line = self._add_row(box, line, name, values)
            if title == "聞き取りやすくする":
                ttk.Button(box, text="初期値に戻す", command=self._reset).grid(row=line, column=0, sticky="w", pady=(4, 0))
                line += 1
            if note:
                ttk.Label(box, text=note, foreground="#5b6573", wraplength=420).grid(row=line, column=0, columnspan=3, sticky="w", pady=(4, 0))
            row += 1
        ttk.Label(body, text="受信中のスピーカー再生とは別の値です。変更は離したときに保存し、再生中の音にも掛け直します。",
                  foreground="#5b6573", wraplength=440).grid(row=row, column=0, sticky="w")
        ttk.Button(body, text="閉じる", command=self.destroy).grid(row=row + 1, column=0, sticky="e", pady=(8, 0))
        self.bind("<Escape>", lambda _e: self.destroy())

    def _add_row(self, box, line, name, values):
        if name == "agc_speed":
            ttk.Label(box, text="合わせる速さ").grid(row=line, column=0, sticky="w", pady=2)
            holder = ttk.Frame(box)
            holder.grid(row=line, column=1, columnspan=2, sticky="w", padx=6)
            for speed, label in AGC_SPEEDS:
                ttk.Radiobutton(holder, text=label, value=speed, variable=self._speed,
                                command=lambda: self._on_change("agc_speed", self._speed.get())).pack(side=tk.LEFT, padx=(0, 10))
            return line + 1
        field = FIELDS_BY_NAME[name]
        ttk.Label(box, text=field.label).grid(row=line, column=0, sticky="w", pady=2)
        var = tk.IntVar(value=clean_value(name, values.get(name, LISTEN_RANGES[name][2])))
        self._vars[name] = var
        scale = tk.Scale(box, from_=field.minimum, to=field.maximum, resolution=field.step, orient=tk.HORIZONTAL, variable=var,
                         showvalue=False, length=240, highlightthickness=0, command=lambda _v, n=name: self._show(n))
        scale.grid(row=line, column=1, sticky="ew", padx=6)
        label = ttk.Label(box, width=9, anchor="e")
        label.grid(row=line, column=2, sticky="e")
        self._labels[name] = label
        self._show(name)
        # Save on release (mouse or keys), not on every step of the drag: each save re-renders the sound.
        scale.bind("<ButtonRelease-1>", lambda _e, n=name: self._commit(n))
        scale.bind("<KeyRelease>", lambda _e, n=name: self._commit(n))
        return line + 1

    def _show(self, name):
        self._labels[name].configure(text=value_text(name, int(self._vars[name].get())))

    def _commit(self, name):
        self._on_change(name, int(self._vars[name].get()))

    def _reset(self):
        for name in TONE_KEYS:
            self._vars[name].set(LISTEN_RANGES[name][2])
            self._show(name)
        self._on_reset()
