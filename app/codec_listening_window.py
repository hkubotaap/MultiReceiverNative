# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Anonymous A/B preference trial with matched excerpt levels."""
import hashlib
import random
import tkinter as tk
from tkinter import ttk

from core.analysis.codec_quality import matched_listening_pcm


class CodecListeningWindow(tk.Toplevel):
    def __init__(self, master, result, play, stop, on_vote=None, rng=None, volume_var=None):
        super().__init__(master)
        self.title("AMBE+2 音量をそろえた匿名A/B試聴")
        self.geometry("780x420")
        self.minsize(720, 390)
        self.rows = {row["id"]: row for row in result["codecs"] if "pcm" in row}
        if len(self.rows) < 2:
            super().destroy()
            raise ValueError("試聴できる実装を2つ以上選んで比較してください。")
        self.result, self._play, self._stop, self._on_vote = result, play, stop, on_vote
        self._rng = rng or random.SystemRandom()
        self._closed = False
        self._mapping = None
        self._samples = None
        self._trial = None
        self._voted = False
        names = list(self.rows)
        defaults = next((list(pair) for pair in (("independent-phase", "independent-phase-shelf"),
                                                ("independent-baseline", "independent-phase"))
                         if all(k in self.rows for k in pair)), names[:2])
        self.left_var = tk.StringVar(self, self.rows[defaults[0]]["label"])
        self.right_var = tk.StringVar(self, self.rows[defaults[1]]["label"])
        self.start_var = tk.StringVar(self, "0")
        self.duration_var = tk.StringVar(self, "3")
        self.vote_var = tk.StringVar(self, "差なし")
        host = ttk.Frame(self, padding=12)
        host.pack(fill=tk.BOTH, expand=True)
        ttk.Label(host, text="候補を選び「新しい試聴」を押すと、A/Bへの割当てをランダムにします。",
                  wraplength=720).pack(anchor="w")
        labels = [row["label"] for row in self.rows.values()]
        for var in (self.left_var, self.right_var):
            box = ttk.Combobox(host, values=labels, textvariable=var, state="readonly", width=55)
            box.pack(anchor="w", pady=3)
            box.bind("<<ComboboxSelected>>", self._invalidate)
        interval = ttk.Frame(host)
        interval.pack(fill=tk.X, pady=7)
        for label, var in (("開始秒", self.start_var), ("長さ秒", self.duration_var)):
            ttk.Label(interval, text=label).pack(side=tk.LEFT)
            entry = ttk.Entry(interval, textvariable=var, width=6)
            entry.pack(side=tk.LEFT, padx=(4, 12))
            entry.bind("<KeyRelease>", self._invalidate)
        ttk.Button(interval, text="新しい試聴", command=self._new_trial).pack(side=tk.LEFT)
        audio = ttk.Frame(host)
        audio.pack(fill=tk.X, pady=6)
        for symbol in ("A", "B"):
            ttk.Button(audio, text=f"{symbol}を試聴", command=lambda s=symbol: self._audition(s)).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(audio, text="停止", command=self._stop).pack(side=tk.LEFT)
        if volume_var is not None:   # shared with the comparison window
            from codec_compare_window import volume_slider
            volume_slider(audio, volume_var).pack(side=tk.LEFT, padx=(18, 0))
        choices = ttk.Frame(host)
        choices.pack(fill=tk.X, pady=8)
        ttk.Label(choices, text="聞き取りやすさ：").pack(side=tk.LEFT)
        for choice in ("A", "B", "差なし"):
            ttk.Radiobutton(choices, text=choice, value=choice, variable=self.vote_var).pack(side=tk.LEFT, padx=6)
        ttk.Button(host, text="判定を記録して実装名を表示", command=self._record).pack(anchor="w")
        self.status = ttk.Label(host, text="", wraplength=720, justify=tk.LEFT)
        self.status.pack(fill=tk.X, pady=8)
        ttk.Label(host, text="試聴区間のRMSを同じにし、両方が飽和しない固定倍率で再生します。"
                  "元のWAV・測定値は保持します。判定は親画面の評価JSONに保存できます。",
                  wraplength=720).pack(anchor="w")
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._new_trial()

    def _invalidate(self, _event=None):
        self._stop()
        self._samples = None
        self.status.configure(text="条件が変わりました。「新しい試聴」を押してください。")

    def _new_trial(self):
        self._invalidate()
        try:
            ids = [next(name for name, row in self.rows.items() if row["label"] == var.get())
                   for var in (self.left_var, self.right_var)]
            if ids[0] == ids[1]:
                raise ValueError("別の実装を2つ選んでください。")
            start, duration = float(self.start_var.get()), float(self.duration_var.get())
            if not (0 <= start < self.result["summary"]["duration_seconds"] and 0 < duration <= 60):
                raise ValueError("開始は音声範囲内、長さは0より大きく60秒以内です。")
            rate = self.result["summary"]["rate"]
            lo, hi = int(start * rate), int((start + duration) * rate)
            self._rng.shuffle(ids)
            samples, adjustment = matched_listening_pcm(*(self.rows[name]["pcm"][lo:hi] for name in ids))
            self._mapping = dict(zip(("A", "B"), ids))
            self._samples = dict(zip(("A", "B"), samples))
            self._trial = {"input_sha256": self.result["summary"]["input_sha256"],
                           "start_sample": lo, "sample_count": len(samples[0]), "rate": rate,
                           "mapping": dict(self._mapping), "level_matching": adjustment,
                           "listening_pcm_sha256": {s: hashlib.sha256(p.astype("<i2").tobytes()).hexdigest()
                                                    for s, p in self._samples.items()}}
            self._voted = False
            self.vote_var.set("差なし")
            note = "（無音の候補があり、音量一致はできません）" if any(adjustment["silent_inputs"]) else ""
            self.status.configure(text=f"{len(samples[0]) / rate:.2f}秒の匿名試聴を準備しました。{note}")
        except (ValueError, StopIteration, OverflowError) as exc:
            self.status.configure(text=f"試聴できません: {exc}")

    def _audition(self, symbol):
        if self._samples is not None:
            self._play(self._samples[symbol])

    def _record(self):
        if self._samples is None or self._voted:
            return
        vote = self.vote_var.get()
        record = {**self._trial, "preference": vote,
                  "preferred_codec": self._mapping.get(vote), "criterion": "聞き取りやすさの主観評価"}
        if self._on_vote:
            self._on_vote(record)
        self._voted = True
        self.status.configure(text="記録しました。 " + " / ".join(f"{s}: {self.rows[k]['label']}" for s, k in self._mapping.items()) +
                              "\n再度匿名で比べるには「新しい試聴」を押してください。")

    def destroy(self):
        if self._closed:
            return
        self._closed = True
        self._stop()
        super().destroy()
        # Destroyed widgets can remain in Python cycles. Release Tk variables
        # on the UI thread rather than a later comparison worker's GC pass.
        self.left_var = self.right_var = self.start_var = self.duration_var = self.vote_var = None
