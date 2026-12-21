# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RALCWI decoder comparison (codebook test synthesis vs RALCWI AI), launched from 補助解析."""
import os
from pathlib import Path
import queue
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, ttk

import numpy as np

from codec_compare_window import VOLUME_RANGE, volume_slider
from core.analysis.codec_comparison import wav_bytes
from core.analysis.ralcwi_comparison import BY_ID, compare, decoder_status, export_comparison


class RalcwiCompareWindow(tk.Toplevel):
    def __init__(self, master, raw_path, options=None, player_factory=None, *, trial_key=None):
        super().__init__(master)
        self.title("STD-T98 RALCWI デコーダ比較（符号表 / ニューラル / CD-LUT）")
        self.geometry("1040x560")
        self.minsize(820, 460)
        self.raw_path, self.options = raw_path, dict(options or {})
        self.trial_key = trial_key
        self._player_factory, self._player, self._fallback_path = player_factory, None, None
        self._queue, self._cancel, self._generation = queue.Queue(), threading.Event(), 0
        self._closed, self._result, self._rows, self._listening_windows = False, None, {}, []
        self.volume_var = tk.IntVar(self, 100)
        self.volume_var.trace_add("write", self._volume_changed)
        self.decoder_vars = {}
        self._build()
        self._poll = self.after(50, self._poll_result)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _build(self):
        outer = ttk.Frame(self, padding=12)
        outer.pack(fill=tk.BOTH, expand=True)
        ttk.Label(outer, text=Path(self.raw_path).name, font=("Meiryo", 11, "bold")).pack(anchor="w")
        if self.trial_key is not None:
            ttk.Label(outer, text=f"試験試聴キー {self.trial_key:05d}（00001基準）").pack(anchor="w")
        ttk.Label(outer, text="同じRALCWI録音を、記録確認の再生と同じ経路（秘話・データ判定も同じ）で選んだデコーダに通して比べます。"
                  "両方とも今の音声設定の1〜2ビット訂正を通し、符号表側は欠落の補い方の設定も使います。", wraplength=980).pack(anchor="w", pady=(3, 8))
        choices = ttk.LabelFrame(outer, text="比較するデコーダ", padding=4)
        choices.pack(fill=tk.X)
        for index, (name, usable, problem) in enumerate(decoder_status()):
            var = tk.BooleanVar(self, usable)
            self.decoder_vars[name] = var
            check = ttk.Checkbutton(choices, text=BY_ID[name].label + ("" if usable else f"（利用不可: {problem}）"),
                                    variable=var, command=self._invalidate)
            check.grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 20), pady=1)
            if not usable:
                check.state(["disabled"])
        actions = ttk.Frame(outer)
        actions.pack(fill=tk.X, pady=8)
        ttk.Button(actions, text="比較を実行", command=self._request).pack(side=tk.LEFT)
        ttk.Button(actions, text="中止", command=self._cancel_work).pack(side=tk.LEFT, padx=6)
        self.status = ttk.Label(outer, text="デコーダを選び「比較を実行」を押してください。", wraplength=980)
        self.status.pack(fill=tk.X)
        columns = ("decoder", "valid", "concealed", "voiced", "rms", "peak", "ms", "rtf")
        self.table = ttk.Treeview(outer, columns=columns, show="headings", selectmode="browse", height=5)
        for name, label, width in (("decoder", "デコーダ", 230), ("valid", "検査成立 / パケット", 130),
                                    ("concealed", "補い・無音化", 100), ("voiced", "音声を出した20ms", 120),
                                    ("rms", "RMS dBFS", 80), ("peak", "ピーク", 70),
                                    ("ms", "ms / 80ms", 90), ("rtf", "RTF", 80)):
            self.table.heading(name, text=label)
            self.table.column(name, width=width, anchor="w", minwidth=60)
        footer = ttk.Frame(outer)
        footer.pack(side=tk.BOTTOM, fill=tk.X)
        self.table.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
        self.table.bind("<Double-1>", lambda _e: self._play())
        ttk.Label(footer, text=("検査成立・音声を出した区間・RMSは診断値で、音質の点数ではありません。正解の音声がないため聴いて判断してください。\n"
                                "ニューラルとCD-LUTは訂正後も検査が不成立のパケットと欠落を無音にします（前の音で補いません）。"
                                "RALCWI AIは試験符号器の出力、CD-LUTは実機の符号で学習した研究版で、どちらもメーカー復号器との互換は未検証です。"),
                  wraplength=980, justify=tk.LEFT).pack(fill=tk.X, pady=4)
        buttons = ttk.Frame(footer)
        buttons.pack(fill=tk.X)
        self.play_button = ttk.Button(buttons, text="選択したデコーダを試聴", command=self._play, state="disabled")
        self.play_button.pack(side=tk.LEFT)
        ttk.Button(buttons, text="停止", command=self._stop).pack(side=tk.LEFT, padx=6)
        self.listening_button = ttk.Button(buttons, text="匿名A/B試聴…", command=self._open_listening, state="disabled")
        self.listening_button.pack(side=tk.LEFT, padx=5)
        self.export_button = ttk.Button(buttons, text="WAV・評価JSONを保存…", command=self._export, state="disabled")
        self.export_button.pack(side=tk.LEFT, padx=5)
        volume_slider(buttons, self.volume_var).pack(side=tk.RIGHT)

    def _invalidate(self):
        for window in self._listening_windows:
            window.destroy()
        self._listening_windows.clear()
        self._cancel.set()
        self._generation += 1
        self._result, self._rows = None, {}
        self._stop()
        self.table.delete(*self.table.get_children())
        for button in (self.play_button, self.listening_button, self.export_button):
            button.state(["disabled"])

    def _request(self):
        self._invalidate()
        names = [name for name, var in self.decoder_vars.items() if var.get()]
        if not names:
            self.status.configure(text="比較するデコーダを選んでください。")
            return
        self._cancel = threading.Event()
        cancel, generation, output = self._cancel, self._generation, self._queue
        path, options, trial_key = self.raw_path, dict(self.options), self.trial_key
        self.status.configure(text="比較中…")

        def work():
            try:
                result = compare(path, names, options, cancelled=cancel.is_set, trial_key=trial_key,
                                 progress=lambda label: output.put((generation, "progress", label)))
                if result is not None:
                    output.put((generation, "done", result))
            except Exception as exc:
                output.put((generation, "error", f"{type(exc).__name__}: {exc}"))
        threading.Thread(target=work, name="ralcwi-compare", daemon=True).start()

    def _poll_result(self):
        try:
            while True:
                generation, kind, payload = self._queue.get_nowait()
                if generation != self._generation:
                    continue
                if kind == "progress":
                    self.status.configure(text=f"復号中: {payload}…")
                elif kind == "error":
                    self.status.configure(text=payload)
                else:
                    self._show_result(payload)
        except queue.Empty:
            pass
        if not self._closed:
            self._poll = self.after(50, self._poll_result)

    def _show_result(self, result):
        self._result = result
        for row in result["codecs"]:
            self._rows[row["id"]] = row
            if "error" in row:
                values = (row["label"], "失敗", row["error"], "", "", "", "", "")
            else:
                c, m = row["counts"], row["metrics"]
                values = (row["label"], f"{c['valid']} / {c['packets']}" + (f"（訂正 {c['corrected']}）" if c.get("corrected") else ""),
                          c["concealed"] + c.get("silenced", 0), row["actions"].get("RESEARCH_VOICE", 0),
                          f"{m['dbfs']:.1f}" if m["dbfs"] is not None else "−∞", m["peak"],
                          f"{row['ms_per_80ms']:.2f}" if row["ms_per_80ms"] is not None else "",
                          f"{row['rtf']:.4f}" if row["rtf"] is not None else "")
            self.table.insert("", "end", iid=row["id"], values=values)
        usable = [name for name, row in self._rows.items() if "pcm" in row]
        if usable:
            self.table.selection_set(usable[0])
            self.play_button.state(["!disabled"])
            self.export_button.state(["!disabled"])
        if len(usable) >= 2:
            self.listening_button.state(["!disabled"])
        summary = result["summary"]
        self.status.configure(text=f"比較完了: {summary.get('packets', 0)}パケット / {summary['duration_seconds']:.2f}秒。"
                                   "表の行をダブルクリックで試聴します。")

    def _play(self):
        selected = self.table.selection()
        row = self._rows.get(selected[0]) if selected else None
        if row and "pcm" in row:
            self._play_pcm(row["pcm"])

    def _open_listening(self):
        if self._result is None:
            return
        from codec_listening_window import CodecListeningWindow
        trials = self._result.setdefault("listening_trials", [])
        try:
            window = CodecListeningWindow(self, self._result, self._play_pcm, self._stop, on_vote=trials.append,
                                          volume_var=self.volume_var)
        except ValueError as exc:
            self.status.configure(text=str(exc))
            return
        window.title("RALCWI 音量をそろえた匿名A/B試聴")
        self._listening_windows.append(window)

    def _volume(self):
        try:
            percent = self.volume_var.get()
        except (tk.TclError, AttributeError):
            percent = 100
        return max(VOLUME_RANGE[0], min(VOLUME_RANGE[1], percent)) / 100

    def _volume_changed(self, *_args):
        if self._player is not None and hasattr(self._player, "set_volume"):
            self._player.set_volume(self._volume())

    def _play_pcm(self, pcm):
        self._stop()
        parent = self.master
        while parent is not None:
            stop = getattr(parent, "_stop_play", None)
            if stop:
                stop()
            parent = getattr(parent, "master", None)
        try:
            if self._player is None:
                if self._player_factory is None:
                    from key_tool import SeekPlayer
                    self._player_factory = SeekPlayer
                self._player = self._player_factory()
            if self._player.available:
                self._player.load(pcm, 8000)
                self._volume_changed()
                self._player.play()
            else:
                import winsound
                with tempfile.NamedTemporaryFile(suffix=".wav", prefix="std98_ralcwi_", delete=False) as stream:
                    stream.write(wav_bytes(np.clip(np.asarray(pcm, np.float64) * self._volume(), -32768, 32767)))
                    self._fallback_path = stream.name
                winsound.PlaySound(self._fallback_path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        except Exception as exc:
            self.status.configure(text=f"試聴できませんでした: {exc}")

    def _stop(self):
        if self._player is not None:
            self._player.stop()
        if self._fallback_path:
            import winsound
            winsound.PlaySound(None, 0)
            try:
                os.unlink(self._fallback_path)
            except OSError:
                pass
            self._fallback_path = None

    def _cancel_work(self):
        self._invalidate()
        self.status.configure(text="比較を中止しました。")

    def _export(self):
        if self._result is None:
            return
        directory = filedialog.askdirectory(parent=self, title="比較WAV・評価JSONの保存先")
        if directory:
            try:
                path = tempfile.mkdtemp(prefix="ralcwi_compare_", dir=directory)
                self.status.configure(text=f"保存しました: {export_comparison(self._result, path)}")
            except (OSError, ValueError) as exc:
                self.status.configure(text=f"保存できませんでした: {exc}")

    def destroy(self):
        if self._closed:
            return
        self._closed = True
        for window in self._listening_windows:
            window.destroy()
        self._listening_windows.clear()
        self._cancel.set()
        self.after_cancel(self._poll)
        self._stop()
        if self._player is not None:
            self._player.close()
        super().destroy()
        self.decoder_vars.clear()
