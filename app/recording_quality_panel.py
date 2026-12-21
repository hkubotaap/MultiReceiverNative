# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Asynchronous, read-only recording diagnostics for the listening tool."""
from pathlib import Path
import threading
import tkinter as tk
from tkinter import ttk

from core.analysis.recording_quality import analyze_frames, load_rows
from core.analysis.ralcwi_recording import analyze_frames as analyze_ralcwi_frames, read_frames as read_ralcwi_frames
from core.protocol.voice_codec import AMBE2, RALCWI
from core.audio.radio_reference import recorded_radio_path


STATES = {
    "received": ("受信", "#3b82a0"), "missing": ("内部欠落", "#c23b32"),
    "fec_bad": ("FEC信頼不可", "#d58a18"), "suppressed": ("補間・抑制", "#9b60b1"),
    "nonvoice": ("非音声", "#cbd5df"), "unknown": ("割当・検査不明", "#6b7280"),
    "ralcwi_bad": ("RALCWI検査不成立", "#d58a18"),
}
# 凡例の定義。時間軸の1マスは音声20ms(AMBE+2の1ブロック: 情報49ビット)。1フレーム=80ms=4ブロック。
STATE_NOTES = {
    "received": "FECの誤りが基準内で、録音時も通常どおり合成された20ms。訂正したビット誤りを含むことがあり、"
                "FECで保護されない25ビット(49ビット中、c2・c3)の誤りは検出できません。",
    "missing": "受信できなかった80msフレーム(音声20ms×4)。同期・フレーム検出に失敗した時間で、"
               "受信フレームに記録された直前の欠落数から描きます。",
    "fec_bad": "Golay符号の誤り距離が基準を超えた20ms(e0≥4、e0≥2かつe0+e1≥6、または復号失敗。"
               "e0・e1はc0(24,12)・c1(23,12)の誤り距離)。復号器はこの20msを使わず、前の音の反復か消音にします。",
    "suppressed": "FECは基準内でも、録音時の合成が反復(REPEAT)・消音になった20ms。消音は誤り率の移動平均"
                  "R>0.096(MUTED)、または受信品質の下限・鍵待ち・データ区間(FORCED_MUTE)によるものです。",
    "nonvoice": "RICH(フレーム種別)がデータ・制御に割り当てた20ms。欠落ではありません。",
    "unknown": "RICHのパリティ不一致などで音声かどうか判定できない20ms、または符号語の記録が不完全な20ms。",
    "ralcwi_bad": "RALCWIの80msパケットで、経験的な検査式が成立しない区間。AMBE+2のFEC判定とは別の基準です。",
}
LEGEND = {AMBE2: ("received", "missing", "fec_bad", "suppressed", "nonvoice", "unknown"),
          RALCWI: ("received", "missing", "ralcwi_bad", "suppressed", "nonvoice", "unknown")}


class RecordingQualityPanel(ttk.Frame):
    def __init__(self, master, post, on_result=None):
        super().__init__(master, padding=8)
        self._post = post
        self._on_result = on_result   # 解析結果(またはNone)が変わったときに呼ぶ。試聴タブの時間軸用
        self._generation = 0
        self.result = None
        self.columnconfigure((0, 1), weight=1)
        self.status = ttk.Label(self, text="録音を選択すると品質を解析します。", wraplength=470)
        self.status.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.values = {}
        self.cards = {}
        for index, (key, title) in enumerate((("loss", "内部欠落率"), ("gap", "最長欠落"),
                                             ("fec", "音声FEC信頼不可率"), ("actions", "録音時の補間・抑制率"))):
            card = ttk.LabelFrame(self, text=title, padding=8)
            card.grid(row=1 + index // 2, column=index % 2, sticky="nsew", padx=3, pady=3)
            value = ttk.Label(card, text="—", font=("", 15, "bold"))
            value.pack(anchor="w")
            self.values[key] = value
            self.cards[key] = card
        self.counts = ttk.Label(self, text="", wraplength=470, justify="left")
        self.counts.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 5))
        ttk.Label(self, text="欠落を含む記録上の時間軸", font=("", 10, "bold")).grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.timeline = tk.Canvas(self, height=88, background="#f3f6fa", highlightthickness=0)
        self.timeline.grid(row=5, column=0, columnspan=2, sticky="ew", pady=4)
        self.timeline.bind("<Configure>", lambda event: self._draw())
        self.timeline.bind("<Motion>", self._hover)
        legend = ttk.Frame(self)
        legend.grid(row=6, column=0, columnspan=2, sticky="ew")
        legend.columnconfigure(1, weight=1)
        self.legend_rows = {}
        self.legend_notes = []
        for key, (title, color) in STATES.items():
            mark = tk.Label(legend, text="■", foreground=color)
            name = ttk.Label(legend, text=title, font=("", 9, "bold"))
            note = ttk.Label(legend, text=STATE_NOTES[key], wraplength=360, justify="left")
            self.legend_rows[key] = (mark, name, note)
            self.legend_notes.append(note)
        self._show_legend(AMBE2)
        self.position = ttk.Label(self, text="時間軸にマウスを合わせると位置を確認できます。", wraplength=470)
        self.position.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(5, 8))
        self.notes = ttk.Label(self, text="", wraplength=470, justify="left", foreground="#5b6573")
        self.notes.grid(row=8, column=0, columnspan=2, sticky="ew")
        self.bind("<Configure>", self._resize)

    def _resize(self, event):
        width = max(230, event.width - 20)
        for label in (self.status, self.counts, self.notes, self.position):
            label.configure(wraplength=width)
        for note in self.legend_notes:
            note.configure(wraplength=max(200, width - 40))

    def _show_legend(self, codec):
        """色・名前・定義を1行ずつ。そのコーデックの時間軸に出る状態だけを表示する。"""
        shown = LEGEND.get(codec, LEGEND[AMBE2])
        for widgets in self.legend_rows.values():
            for widget in widgets:
                widget.grid_remove()
        for index, key in enumerate(shown):
            mark, name, note = self.legend_rows[key]
            mark.grid(row=2 * index, column=0, sticky="w")
            name.grid(row=2 * index, column=1, sticky="w")
            note.grid(row=2 * index + 1, column=1, sticky="w", pady=(0, 5))

    def clear(self, text="録音を読み込み中…"):
        self._generation += 1
        self.result = None
        self.status.configure(text=text)
        for value in self.values.values():
            value.configure(text="—")
        self.counts.configure(text="")
        self.notes.configure(text="")
        self.position.configure(text="")
        self._draw()
        self._notify()

    def _notify(self):
        if self._on_result is not None:
            try:
                self._on_result(self.result)
            except Exception:
                pass

    def load(self, raw_path, frames, edu_path, *, evidence_cache=None, on_evidence=None, codec=AMBE2):
        self.clear("品質を解析中…")
        self._show_legend(codec)
        self.cards["fec"].configure(text="RALCWIパケット検査不成立率" if codec == RALCWI else "音声FEC信頼不可率")
        generation = self._generation
        if not edu_path:
            self.status.configure(text="品質不明：対応する付随記録（EDU）がありません。")
            self.notes.configure(text="欠落情報がない録音を、欠落0として扱うことはできません。")
            return

        def work():
            try:
                paths = (Path(raw_path), Path(edu_path))
                before = [(p.stat().st_size, p.stat().st_mtime_ns) for p in paths]
                cancelled = lambda: generation != self._generation
                if codec == RALCWI:
                    ralcwi_frames = read_ralcwi_frames(raw_path) if frames is None else frames
                    rows, malformed = load_rows(edu_path)
                    result = analyze_ralcwi_frames(ralcwi_frames, rows, malformed, cancelled)
                    if result is not None:
                        result["radio_audio"] = recorded_radio_path(raw_path)
                else:
                    evidence = evidence_cache.get(raw_path, edu_path, frames=frames, cancelled=cancelled) if evidence_cache else None
                    rows, malformed = (evidence.all_rows, evidence.malformed) if evidence else load_rows(edu_path)
                    if evidence:
                        result = analyze_frames(frames, rows, malformed, cancelled, evidence=evidence)
                        evidence.scan(len(frames), cancelled=cancelled)
                        if on_evidence:
                            on_evidence(evidence)
                    else:
                        result = analyze_frames(frames, rows, malformed, cancelled)
                after = [(p.stat().st_size, p.stat().st_mtime_ns) for p in paths]
                if before != after:
                    raise ValueError("録音が更新されました。選択し直して解析してください。")
                if result is not None:
                    self._post(lambda: self._ready(generation, result))
            except Exception as exc:
                self._post(lambda error=str(exc): self._failed(generation, error))

        threading.Thread(target=work, name="recording-quality", daemon=True).start()

    def _failed(self, generation, error):
        if generation == self._generation:
            self.status.configure(text="品質解析を完了できませんでした：" + error)

    def _ready(self, generation, result):
        if generation != self._generation:
            return
        self.result = result
        self._notify()
        self._show_legend(RALCWI if result.get("codec") == RALCWI else AMBE2)
        self.cards["fec"].configure(text="RALCWIパケット検査不成立率" if result.get("codec") == RALCWI else "音声FEC信頼不可率")
        self.cards["actions"].configure(text="試験合成の補間・抑制率" if result.get("codec") == RALCWI else "録音時の補間・抑制率")
        if not result["aligned"]:
            self.status.configure(text="品質不明：RAWとEDUの対応不一致、または記録の破損があります。")
            return
        if result.get("codec") == RALCWI:
            self._ready_ralcwi(result)
            return
        counts, summary = result["counts"], result["summary"]
        loss, fec = result["loss_pct"], result["fec_pct"]
        findings = []
        if result.get("wav_key_restored"):
            findings.append("鍵判明後にWAVを先頭から再復号済み")
        if loss is None:
            findings.append("欠落情報に未記録あり")
        elif loss > 0:
            findings.append("内部欠落あり")
        if fec is not None and fec > 0:
            findings.append("音声FECに信頼不可あり")
        if counts.get("unknown"):
            findings.append("音声割当て不明あり")
        if counts.get("action_bad"):
            findings.append("録音時の補間・抑制あり")
        if not counts.get("voice_blocks"):
            findings.append("解析可能な音声割当てなし")
        self.status.configure(text=" / ".join(findings) if findings else "記録上の欠落・音声FEC拒否なし。音質は試聴で確認してください。")
        self.values["loss"].configure(text="不明" if loss is None else f"{loss:.1f}%")
        self.values["gap"].configure(text="不明" if result["max_gap_ms"] is None else f"{result['max_gap_ms']:,} ms")
        self.values["fec"].configure(text=("不明" if counts.get("unknown") else "音声なし") if fec is None else f"{fec:.1f}%")
        action_pct = result["action_pct"]
        self.values["actions"].configure(text="未記録" if action_pct is None else f"{action_pct:.1f}%")
        lines = [f"受信 {summary['bursts']:,} ×80ms / 記録された内部欠落 {summary['lost']:,} ×80ms",
                 f"音声FEC：信頼不可 {counts.get('fec_bad', 0):,} / 音声 {counts.get('voice_blocks', 0):,} ×20ms",
                 f"FEC訂正あり（ビット誤りあり）{counts.get('fec_distance_nonzero', 0):,} / 音声 "
                 f"{counts.get('voice_blocks', 0):,} ×20ms",
                 f"非音声 {counts.get('nonvoice', 0):,} / 割当不明 {counts.get('unknown', 0):,} ×20ms"]
        if action_pct is not None:
            lines.append(f"録音時の補間・抑制 {counts.get('action_bad', 0):,} / {counts.get('action_known', 0):,} ×20ms"
                         f" / 最長 {result['max_action_ms']:,} ms")
        elif counts.get("action_known"):
            lines.append(f"録音時の処理は一部のみ記録（{counts['action_known']:,} ×20ms）。割合は不明です。")
        self.counts.configure(text="\n".join(lines))
        notes = ["指標の分母: 内部欠落率 = 欠落80ms ÷ (受信+欠落)80ms。音声FEC信頼不可率・録音時の補間・抑制率 = "
                 "該当する20ms ÷ 受信した音声20ms。補間・抑制率は録音WAVを作ったときの合成の記録です。",
                 "欠落0%でも音が悪いのは、主にビット誤りが多いときです。FECが訂正できた誤りは「受信」に数え、"
                 "保護されない25ビットの誤りは検出できないため、欠落にもFEC信頼不可にも出ずに音がひずみます。"
                 "その目安が「FEC訂正あり」(e0・e1が0でない20ms)の割合で、大半が該当する録音は誤りの多い受信です。",
                 "FECは記録済みの軟判定符号語を優先し、合わない・未記録のときは硬判定です。e0・e1は受信語と採用した"
                 "符号語の距離で、ビット誤り率や音質の点数ではありません。",
                 "欠落数は保存時の上限・リセットの影響を受けます。語頭・語尾が欠けたか、スピーカーで実際に鳴ったかは判定できません。",
                 "WAVでは欠落時間が詰まることがあるため、上図と再生位置は一致しないことがあります。"]
        if not result["timeline_complete"]:
            notes.insert(0, "欠落が未記録の区間は時間幅が不明です。図は確認できた範囲のみです。")
        if action_pct is None:
            notes.append("補間・抑制率は録音時の処理記録が必要です。過去の録音では未記録のまま表示します。")
        self.notes.configure(text="\n\n".join(notes))
        self.position.configure(text="時間軸にマウスを合わせると位置を確認できます。")
        self._draw()

    def _ready_ralcwi(self, result):
        counts, summary = result["counts"], result["summary"]
        loss, check, action = result["loss_pct"], result["packet_check_pct"], result["action_pct"]
        findings = ["RALCWI"]
        if result.get("radio_audio"):
            findings.append("無線機音声の録音あり")
        if loss is None:
            findings.append("欠落情報に未記録あり")
        elif loss:
            findings.append("内部欠落あり")
        if check is None:
            findings.append("パケット検査は不明")
        elif check:
            findings.append("パケット検査に不成立あり")
        if counts.get("action_bad"):
            findings.append("録音時の補間・抑制あり")
        self.status.configure(text=" / ".join(findings))
        self.values["loss"].configure(text="不明" if loss is None else f"{loss:.1f}%")
        self.values["gap"].configure(text="不明" if result["max_gap_ms"] is None else f"{result['max_gap_ms']:,} ms")
        self.values["fec"].configure(text="不明" if check is None else f"{check:.1f}%")
        self.values["actions"].configure(text="未評価" if action is None else f"{action:.1f}%")
        lines = [f"受信 {summary['bursts']:,} ×80ms / 記録された内部欠落 {summary['lost']:,} ×80ms",
                 f"RALCWIパケット検査：不成立 {counts.get('packet_bad', 0):,} / 検査 {counts.get('packet_checked', 0):,} ×80ms",
                 f"非音声 {counts.get('nonvoice', 0):,} / 割当・検査不明 {counts.get('unknown', 0):,} ×20ms"]
        if action is not None:
            lines.append(f"録音時の補間・抑制 {counts.get('action_bad', 0):,} / {counts.get('action_known', 0):,} ×20ms"
                         f" / 最長 {result['max_action_ms']:,} ms")
        elif counts.get("action_known"):
            lines.append(f"録音時の処理は一部のみ記録（{counts['action_known']:,} ×20ms）。割合は不明です。")
        if counts.get("unavailable"):
            lines.append(f"ソフト復号なしの記録 {counts['unavailable']:,} ×20ms（補間・抑制率から除外）")
        self.counts.configure(text="\n".join(lines))
        notes = ["RALCWIの経験的な検査式を80msパケット単位で確認しています。AMBEのFEC拒否率、ビット誤り率、音質点数ではありません。",
                 "検査式はパケットの一部を対象とし、成立しても全ビットの正しさや秘話の復号成功を示しません。",
                 "補間・抑制率はソフト合成の処理記録です。旧記録のUNAVAILABLEは音声の欠落を測定していないため除外します。",
                 "無線機音声は別の入力から保存した実音です。RFパケットの欠落・検査結果から、その録音の途切れや音質は判定できません。",
                 "欠落を含む記録上の時間軸です。語頭・語尾の完全性や実際のスピーカー再生状態は判定できません。"]
        if result.get("packet_check_error"):
            notes.insert(0, "RALCWIの検査モデルを利用できません。欠落情報と録音時の処理記録を表示しています。")
        if not result["timeline_complete"]:
            notes.append("欠落が未記録の区間は時間幅が不明です。図は確認できた範囲のみです。")
        self.notes.configure(text="\n\n".join(notes))
        self.position.configure(text="時間軸にマウスを合わせると位置を確認できます。")
        self._draw()

    def _draw(self):
        canvas = self.timeline
        canvas.delete("all")
        if not self.result or not self.result.get("runs"):
            return
        width, height = max(1, canvas.winfo_width() - 24), 32
        duration = max(1, self.result["duration_ms"] / 20)
        for start, end, state in self.result["runs"]:
            x = 12 + start / duration * width
            canvas.create_rectangle(x, 16, max(x + 1, 12 + end / duration * width), 16 + height,
                                    fill=STATES[state][1], outline="")
        for fraction in (0, .25, .5, .75, 1):
            x = 12 + width * fraction
            canvas.create_text(x, 63, text=f"{duration * .02 * fraction:.2f}s",
                               anchor="w" if fraction == 0 else "e" if fraction == 1 else "center",
                               fill="#465265")

    def _hover(self, event):
        if not self.result or not self.result.get("runs"):
            return
        fraction = max(0, min(1, (event.x - 12) / max(1, self.timeline.winfo_width() - 24)))
        position = min(self.result["duration_ms"] / 20 - 1, fraction * self.result["duration_ms"] / 20)
        for start, end, state in self.result["runs"]:
            if start <= position < end:
                self.position.configure(text=f"{start * .02:.2f}〜{end * .02:.2f}s：{STATES[state][0]}")
                break

    def destroy(self):
        self._generation += 1
        super().destroy()
