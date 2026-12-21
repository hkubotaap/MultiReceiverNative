# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Offline AMBE+2 codec comparison, launched from the recording tool."""
import os
import math
from pathlib import Path
import queue
import tempfile
import threading
import tkinter as tk

import numpy as np
from tkinter import filedialog, ttk
from app.secret_key_entry import SecretKeyEntry

from core.analysis.ambe_voice import AnalysisCancelled, parse_trial_key
from core.analysis.codec_comparison import (codec_status, compare, export_comparison,
                                             load_recording, wav_bytes)
from core.ui.codec_compare_settings import ComparePreferences
from core.analysis.codec_quality import matched_listening_gains, apply_listening_gain

VOLUME_RANGE = (0, 400)    # 試聴音量 %（出力時に掛け、比較結果・保存WAVは変えない）


def volume_slider(parent, variable):
    """「試聴音量」0〜400%のスライダーと数値。variable は共有の IntVar（%）。"""
    frame = ttk.Frame(parent)
    ttk.Label(frame, text="試聴音量").pack(side=tk.LEFT)
    value = ttk.Label(frame, width=5, anchor="e")

    def moved(position):
        variable.set(int(round(float(position))))
    scale = ttk.Scale(frame, from_=VOLUME_RANGE[0], to=VOLUME_RANGE[1], orient=tk.HORIZONTAL, length=220,
                      command=moved, value=variable.get())
    scale.pack(side=tk.LEFT, padx=6)
    value.pack(side=tk.LEFT)

    def show(*_args):
        percent = variable.get()
        value.configure(text=f"{percent}%")
        if abs(float(scale.get()) - percent) >= .5:
            scale.set(percent)
    trace = variable.trace_add("write", show)

    def release(_event):
        try:
            variable.trace_remove("write", trace)
        except (tk.TclError, ValueError):
            pass
    frame.bind("<Destroy>", release)
    ttk.Button(frame, text="100%", width=5, command=lambda: variable.set(100)).pack(side=tk.LEFT, padx=(6, 0))
    show()
    return frame

CHOICE_NOTES = {
    "independent-c": "従来と同じ音。通常再生用の処理を軽量化。",
    "independent-python": "独自コーデックの仕様確認用参照実装。",
    "independent-baseline": "変更前の実装をそのまま保存。",
    "independent-phase": "高域補正OFF。位相合成のみの比較用。",
    "independent-c-shelf": "参照C版に最大+2.5dBの高域補正。",
    "independent-phase-shelf": "通常再生の既定。位相再構成と最大+2.5dBの高域補正。",
    "mbelib": "従来のAMBE互換復号器。",
    "mbelib-neo": "音声合成を最適化したAMBE互換復号器。",
    "opendmr": "mbelib-neo派生の復号部を比較。",
    "ambe2-c": "ambe2-c。AMBE-3000R互換のC実装（blip25-vocoder移植）。整数演算の2450bpsデコーダ。",
    "neural-gpu": "ambe_aiのニューラル復号器（GPU）。初回はモデル読込に数秒。トーン・消失フレームは対象外（無音）。",
    "neural-gpu-v2": "neural-gpuと同じ推定器の特徴＋符号から、小型の因果ニューラルボコーダで波形生成（v2）。算法遅延36ms・未来フレームなし。比較試聴専用。初回はモデル読込に数秒。トーン・消失フレームは対象外（無音）。",
    "ncd-stream": "ニューラルコードブック・ストリーム復号。CUDA対応GPUを自動使用し、使えない場合はCPUで復号。初回はモデル読込・コンパイル。トーン・消失フレームは対象外（無音）。",
    "ncd-lut": "v2日本語重点版・C版DSP。学習済み倍音係数表と線形予測でCPU復号。受信時のニューラル推論なし。初回は表とDLLを読込。一般トーン・消失フレームは対象外（無音）。",
    "ncd-lut-v3": "v3・v2と同じ学習表を1フレーム全体C処理でCPU復号（v2比 約15倍速、PCM差は最大1 LSB）。受信時のニューラル推論なし。一般トーン・消失フレームは対象外（無音）。",
    "ambe2-neurodec": "ambe2-neurodec（ambe49_causal_v1）。INFO49と参照復号の出力からニューラルで音声を再構成。CUDA対応GPUを自動使用、使えなければCPU。1フレーム(20ms)先読み。トーンは未評価。",
}


class CodecCompareWindow(tk.Toplevel):
    def __init__(self, master, raw_path=None, edu_path=None, bursts=None, key_var=None,
                 source=None, player_factory=None, settings_path=None):
        super().__init__(master)
        self.title("STD-T98 AMBE+2 コーデック比較")
        self.geometry("1120x740")
        self.minsize(900, 640)
        self.raw_path, self.edu_path, self.bursts = raw_path, edu_path, bursts
        self.source = source or {}
        self._preferences = ComparePreferences(settings_path)
        self.key_var = key_var if key_var is not None else tk.StringVar(self, "0")
        self.soft_var = tk.BooleanVar(self, self._preferences.soft_fec)
        self.match_volume_var = tk.BooleanVar(self, self._preferences.match_volume)
        self.repeats_var = tk.StringVar(self, str(self._preferences.repeats))
        self.volume_var = tk.IntVar(self, 100)
        self.volume_var.trace_add("write", self._volume_changed)
        self._player_factory = player_factory
        self._player = None
        self._fallback_path = None
        self._cancel = threading.Event()
        self._queue = queue.Queue()
        self._generation = 0
        self._closed = False
        self._result = None
        self._rows = {}
        self._audition_adjustment = {}
        self._listening_windows = []
        self.codec_vars = {}
        self._available_codecs = set()
        self._choice_traces = []
        self._build()
        for name, var in self.codec_vars.items():
            trace = var.trace_add("write", lambda *_args, codec=name: self._checkbox_changed(codec))
            self._choice_traces.append((var, trace))
        self._choice_traces.append((self.soft_var, self.soft_var.trace_add("write", lambda *_args: self._checkbox_changed())))
        self._choice_traces.append((self.match_volume_var, self.match_volume_var.trace_add("write", self._match_volume_changed)))
        self._key_trace = self.key_var.trace_add("write", self._settings_changed)
        self._poll = self.after(50, self._poll_result)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _build(self):
        outer = ttk.Frame(self, padding=12)
        outer.pack(fill=tk.BOTH, expand=True)
        title = Path(self.raw_path).name if self.raw_path else self.source.get("label", "フレーム解剖の記録全体")
        ttk.Label(outer, text=title, font=("Meiryo", 11, "bold")).pack(anchor="w")
        ttk.Label(outer, text="ここでの選択は比較試聴に使用します。チェック状態は変更時に保存します。",
                  wraplength=1000).pack(anchor="w", pady=(3, 8))
        choices = ttk.LabelFrame(outer, text="比較するAMBE+2実装", padding=4)
        choices.pack(fill=tk.X)
        description = ttk.Label(choices, text="項目にカーソルを重ねると説明を表示します。", wraplength=800)
        rows = codec_status()
        for index, row in enumerate(rows):
            var = tk.BooleanVar(self, row["available"] and self._preferences.checked(row["id"], row["default_selected"]))
            self.codec_vars[row["id"]] = var
            if row["available"]:
                self._available_codecs.add(row["id"])
            check = ttk.Checkbutton(choices, text=row["label"], variable=var)
            check.grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 15), pady=1)
            if not row["available"]:
                check.state(["disabled"])
            commit = row["provenance"].get("commit", "")[:12]
            detail = (("利用不可：" + (row.get("error") or "DLLまたは依存ファイルを確認してください。")) if not row["available"]
                      else (commit + "  " if commit else "") + CHOICE_NOTES.get(row["id"], row.get("note", "")))
            check.bind("<Enter>", lambda _e, text=detail: description.configure(text=text))
            check.bind("<FocusIn>", lambda _e, text=detail: description.configure(text=text))
        description.grid(row=(len(rows) + 1) // 2, column=0, columnspan=2, sticky="w", pady=(2, 0))
        choices.columnconfigure(0, weight=1)
        choices.columnconfigure(1, weight=1)
        choices.bind("<Configure>", lambda e: description.configure(wraplength=max(250, e.width - 25)))
        if os.environ.get("DCR_NEURAL_PREWARM", "1") != "0":
            from core.analysis import neural_vocoder, neural_vocoder_v2, ncd_stream, ncd_lut, ncd_lut_v3, neurodec
            for name, module in (("neural-gpu", neural_vocoder), ("neural-gpu-v2", neural_vocoder_v2),
                                 ("ncd-stream", ncd_stream), ("ncd-lut", ncd_lut),
                                 ("ncd-lut-v3", ncd_lut_v3), ("ambe2-neurodec", neurodec)):
                if name not in self.codec_vars or not self.codec_vars[name].get():
                    continue

                def prewarm(module=module):
                    try:
                        module.shared_worker()
                    except Exception:
                        pass  # the comparison reports the actual worker error
                threading.Thread(target=prewarm, name=name + "-prewarm", daemon=True).start()
        options = ttk.Frame(outer)
        options.pack(fill=tk.X, pady=10)
        ttk.Label(options, text="試聴キー（0=解除なし）").pack(side=tk.LEFT)
        self.key_entry = SecretKeyEntry(options, self.key_var, width=10)
        self.key_entry.pack(side=tk.LEFT, padx=(4, 15))
        ttk.Checkbutton(options, text="記録済み軟判定FEC", variable=self.soft_var).pack(side=tk.LEFT)
        ttk.Label(options, text="測定回数").pack(side=tk.LEFT, padx=(15, 4))
        spin = ttk.Spinbox(options, from_=1, to=10, textvariable=self.repeats_var, width=4,
                           command=self._settings_changed)
        spin.pack(side=tk.LEFT)
        spin.bind("<KeyRelease>", self._settings_changed)
        ttk.Button(options, text="比較を実行", command=self._request).pack(side=tk.LEFT, padx=12)
        ttk.Button(options, text="中止", command=self._cancel_work).pack(side=tk.LEFT)
        self.status = ttk.Label(outer, text="コーデックを選び「比較を実行」を押してください。", wraplength=1030)
        self.status.pack(fill=tk.X)
        columns = ("codec", "ms", "rtf", "rms", "gain", "clip", "actions")
        self.table = ttk.Treeview(outer, columns=columns, show="headings", selectmode="browse", height=7)
        for name, label, width in (("codec", "実装", 220), ("ms", "ms / 20ms（中央値）", 140),
                                    ("rtf", "RTF（小さいほど速い）", 150), ("rms", "元RMS dBFS", 90),
                                    ("gain", "試聴補正 dB", 100),
                                    ("clip", "飽和sample", 90), ("actions", "合成処理回数", 335)):
            self.table.heading(name, text=label)
            self.table.column(name, width=width, anchor="w", minwidth=70)
        # Reserve playback/export before the expanding table, including at high DPI.
        footer = ttk.Frame(outer)
        footer.pack(side=tk.BOTTOM, fill=tk.X)
        self.table.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
        scroll = ttk.Scrollbar(outer, orient=tk.HORIZONTAL, command=self.table.xview)
        scroll.pack(fill=tk.X)
        self.table.configure(xscrollcommand=scroll.set)
        self.table.bind("<Double-1>", lambda _e: self._play())
        self.details = ttk.Label(footer, text=(
            "全方式に同じ49bit・同じFEC距離を入力し、録音先頭から順に合成します。欠落・非音声区間は除外します。\n"
            "音量一致ONでは区間RMSをそろえて試聴し、音量一致版WAVも追加保存します。表のRMS・速度は元の合成結果です。\n"
            "RTF=処理秒/音声秒。共通FEC・初期化を除き、呼出し・PCMコピーを含む参考値です。\n"
            "RMS・飽和・補間回数は音質点数ではありません。action定義も異なるため、同じ区間を聴いて判断してください。"),
            wraplength=1030, justify=tk.LEFT)
        self.details.pack(fill=tk.X, pady=4)
        audition = ttk.Frame(footer)
        audition.pack(fill=tk.X, pady=(0, 4))
        ttk.Checkbutton(audition, text="音量をそろえる", variable=self.match_volume_var).pack(side=tk.LEFT)
        volume_slider(audition, self.volume_var).pack(side=tk.RIGHT)
        actions = ttk.Frame(footer)
        actions.pack(fill=tk.X)
        self.play_button = ttk.Button(actions, text="選択した実装を試聴", command=self._play, state="disabled")
        self.play_button.pack(side=tk.LEFT)
        ttk.Button(actions, text="停止", command=self._stop).pack(side=tk.LEFT, padx=6)
        self.export_button = ttk.Button(actions, text="全方式のWAV・評価JSONを保存…", command=self._export, state="disabled")
        self.export_button.pack(side=tk.LEFT, padx=8)
        self.listening_button = ttk.Button(actions, text="匿名A/B試聴…", command=self._open_listening, state="disabled")
        self.listening_button.pack(side=tk.LEFT, padx=5)
        outer.bind("<Configure>", lambda e: [w.configure(wraplength=max(250, e.width - 25))
                                             for w in (self.status, self.details)])

    def _checkbox_changed(self, codec=None):
        self._settings_changed()
        try:
            if codec is None:
                self._preferences.update(soft_fec=self.soft_var.get())
            elif codec in self._available_codecs:
                self._preferences.update(codec=codec, checked=self.codec_vars[codec].get())
        except OSError as exc:
            self.status.configure(text=f"チェック状態を保存できませんでした: {exc}")

    def _rebuild_audition_levels(self):
        rows = [row for row in self._rows.values() if "pcm" in row]
        enabled = self.match_volume_var.get()
        self._audition_adjustment = {"enabled": enabled, "codec_ids": [row["id"] for row in rows],
                                     "gains": {row["id"]: 1.0 for row in rows}}
        if enabled and rows:
            levels = matched_listening_gains([row["pcm"] for row in rows])
            self._audition_adjustment.update({key: value for key, value in levels.items() if key != "gains"})
            self._audition_adjustment["gains"] = {row["id"]: gain for row, gain in zip(rows, levels["gains"])}
        if self._result is not None:
            self._result["audition_level_matching"] = self._audition_adjustment

    def _gain_text(self, name):
        gain = self._audition_adjustment.get("gains", {}).get(name)
        return f"{20 * math.log10(gain):+.1f}" if self.match_volume_var.get() and gain else "—"

    def _match_volume_changed(self, *_args):
        self._stop()
        self._rebuild_audition_levels()
        for name in self.table.get_children():
            self.table.set(name, "gain", self._gain_text(name))
        try:
            self._preferences.update(match_volume=self.match_volume_var.get())
        except OSError as exc:
            self.status.configure(text=f"音量一致の設定を保存できませんでした: {exc}")

    def _settings_changed(self, *_args):
        for window in self._listening_windows:
            window.destroy()
        self._listening_windows.clear()
        self._cancel.set()
        self._generation += 1
        self._result = None
        self._rows = {}
        self._audition_adjustment = {}
        self._stop()
        self.table.delete(*self.table.get_children())
        self.play_button.state(["disabled"])
        self.export_button.state(["disabled"])
        self.listening_button.state(["disabled"])
        self.status.configure(text="条件が変わりました。「比較を実行」で再測定してください。")

    def _request(self):
        self._settings_changed()
        try:
            # The main tool shares an IntVar. Read entry text so an empty key
            # gives a useful validation error instead of raising TclError.
            key = parse_trial_key(self.key_entry.get())
            repeat_text = self.repeats_var.get()
            if not repeat_text.isascii() or not repeat_text.isdecimal():
                raise ValueError("測定回数は1〜10です。")
            repeats = int(repeat_text)
            if not 1 <= repeats <= 10:
                raise ValueError("測定回数は1〜10です。")
            names = [name for name, var in self.codec_vars.items() if var.get()]
            if not names:
                raise ValueError("比較するコーデックを選んでください。")
        except ValueError as exc:
            self.status.configure(text=str(exc))
            return
        self._cancel = threading.Event()
        cancel, generation = self._cancel, self._generation
        use_soft = self.soft_var.get()
        self.status.configure(text="共通入力を準備中…")
        # Pass plain data to the worker. Keeping the Tk window in its closure
        # can release GUI objects on the worker thread after the window closes.
        bursts, source = self.bursts, dict(self.source)
        raw_path, edu_path, output = self.raw_path, self.edu_path, self._queue

        def work():
            try:
                loaded, origin = bursts, source
                if loaded is None:
                    loaded, origin = load_recording(raw_path, edu_path)
                result = compare(loaded, names, key, use_soft, repeats, cancelled=cancel.is_set,
                                 progress=lambda label: output.put((generation, "progress", label)))
                result["source"] = origin
                output.put((generation, "done", result))
            except AnalysisCancelled:
                pass
            except Exception as exc:
                output.put((generation, "error", f"{type(exc).__name__}: {exc}"))
        threading.Thread(target=work, daemon=True).start()

    def _poll_result(self):
        try:
            while True:
                generation, kind, payload = self._queue.get_nowait()
                if generation != self._generation:
                    continue
                if kind == "progress":
                    self.status.configure(text=f"測定中: {payload}…")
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
        self._rows = {row["id"]: row for row in result["codecs"]}
        self._rebuild_audition_levels()
        for row in result["codecs"]:
            if "error" in row:
                values = (row["label"], "失敗", "", "", "", "", row["error"])
            else:
                dbfs = row["metrics"]["dbfs"]
                values = (row["label"], f"{row['ms_per_20ms']:.3f}", f"{row['rtf']:.4f}",
                          f"{dbfs:.1f}" if dbfs is not None else "−∞", row["metrics"]["clipped_samples"],
                          " / ".join(f"{name}:{count}" for name, count in row["actions"].items()))
            if "error" not in row:
                values = (*values[:4], self._gain_text(row["id"]), *values[4:])
            self.table.insert("", "end", iid=row["id"], values=values)
        usable = [name for name, row in self._rows.items() if "pcm" in row]
        if usable:
            self.table.selection_set(usable[0])
            self.play_button.state(["!disabled"])
        if len(usable) >= 2:
            self.listening_button.state(["!disabled"])
        self.export_button.state(["!disabled"])
        summary = result["summary"]
        counts = summary["counts"]
        self.status.configure(text=(f"比較完了: 受信音声 {summary['received_20ms']}×20ms / {summary['duration_seconds']:.2f}秒、"
            f"キー {summary['key']}、{'軟判定要求' if summary['soft_requested'] else '硬判定'}、{summary['repeats']}回測定。"
            f"除外: 欠落{counts.get('omitted_missing_20ms', 0)}、非音声・割当不明{counts.get('omitted_nonvoice_or_unknown_20ms', 0)}、"
            f"未記録{counts.get('omitted_unrecorded_20ms', 0)}個。"
            f"軟判定: 使用{counts.get('soft_used_20ms', 0)}、記録なし{counts.get('soft_unavailable_20ms', 0)}、"
            f"不適合{counts.get('soft_rejected_20ms', 0)}個。  " + result.get("source", {}).get("metadata_note", "")))

    def _play(self):
        selected = self.table.selection()
        row = self._rows.get(selected[0]) if selected else None
        if not row or "pcm" not in row:
            return
        gain = self._audition_adjustment.get("gains", {}).get(row["id"], 1.0)
        self._play_pcm(apply_listening_gain(row["pcm"], gain) if self.match_volume_var.get() else row["pcm"])

    def _open_listening(self):
        if self._result is None or len([row for row in self._rows.values() if "pcm" in row]) < 2:
            return
        from codec_listening_window import CodecListeningWindow
        result = self._result
        trials = result.setdefault("listening_trials", [])
        window = CodecListeningWindow(self, result, self._play_pcm, self._stop, on_vote=trials.append,
                                      volume_var=self.volume_var)
        self._listening_windows.append(window)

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
                if not self._player.playing:
                    raise RuntimeError("音声出力を開始できませんでした。")
            else:
                import winsound
                with tempfile.NamedTemporaryFile(suffix=".wav", prefix="std98_codec_", delete=False) as stream:
                    # winsound plays a file: the volume is applied to the copy (clipped like PCM16 output).
                    stream.write(wav_bytes(np.clip(np.asarray(pcm, np.float64) * self._volume(), -32768, 32767)))
                    self._fallback_path = stream.name
                winsound.PlaySound(self._fallback_path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        except Exception as exc:
            self.status.configure(text=f"試聴できませんでした: {exc}")

    def _volume(self):
        try:
            percent = self.volume_var.get()
        except (tk.TclError, AttributeError):
            percent = 100
        return max(VOLUME_RANGE[0], min(VOLUME_RANGE[1], percent)) / 100

    def _volume_changed(self, *_args):
        # Applied at output while playing; the comparison PCM and saved WAVs keep their level.
        if self._player is not None and hasattr(self._player, "set_volume"):
            self._player.set_volume(self._volume())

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
        self._settings_changed()
        self.status.configure(text="比較を中止しました。")

    def _export(self):
        if self._result is None:
            return
        directory = filedialog.askdirectory(parent=self, title="比較WAV・評価JSONの保存先")
        if directory:
            try:
                # A new subdirectory prevents replacing previous evaluations.
                path = tempfile.mkdtemp(prefix="ambe_compare_", dir=directory)
                report = export_comparison(self._result, path)
                self.status.configure(text=f"保存しました: {report}")
            except (OSError, ValueError) as exc:
                self.status.configure(text=f"保存できませんでした: {exc}")

    def _save_repeats(self):
        """測定回数は閉じるとき(アプリ終了でこの窓が壊されるときも)に保存する。1〜10 以外は保存しない。"""
        text = self.repeats_var.get().strip()
        if not (text.isascii() and text.isdecimal() and 1 <= int(text) <= 10) or int(text) == self._preferences.repeats:
            return
        try:
            self._preferences.update(repeats=int(text))
        except OSError:
            pass   # the window is closing: nowhere to report it

    def destroy(self):
        if self._closed:
            return
        self._closed = True
        try:
            self._save_repeats()
        except tk.TclError:
            pass   # the Tk interpreter is already gone
        for var, trace in self._choice_traces:
            var.trace_remove("write", trace)
        self._choice_traces.clear()
        for window in self._listening_windows:
            window.destroy()
        self._listening_windows.clear()
        self._cancel.set()
        self.after_cancel(self._poll)
        self.key_var.trace_remove("write", self._key_trace)
        self._stop()
        if self._player is not None:
            self._player.close()
        super().destroy()
        # Finalize Tk variables here on the UI thread, before a future worker's
        # cyclic GC can collect this destroyed window and its remaining widgets.
        self.codec_vars.clear()
        self.key_var = self.soft_var = self.repeats_var = self.match_volume_var = None
