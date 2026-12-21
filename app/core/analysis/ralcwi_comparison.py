# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RALCWI decoder comparison for one recording: the codebook (符合表(v5L)), RALCWI AI (neural v2 / v3) and CD-LUT-RALCWI v1 (table lookup).

Both run the 記録確認ツール's library path (core.audio.ralcwi_receiver.render_recording) on the same
packets with the same codec / privacy / data gates; only the decoder differs. Timings exclude the
neural worker's start-up (warmed first) and include its per-packet process round trip.
"""
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import time
from pathlib import Path

import numpy as np

from core.analysis.codec_comparison import signal_metrics, wav_bytes


@dataclass(frozen=True)
class Decoder:
    id: str
    label: str
    note: str


DECODERS = (
    Decoder("codebook_slots", "符合表(v5L)・実機スロット規則",
            "符合表(v5L)の合成に、DJ-DP10の4スロットごとのビット規則（音程 スロット1=XOR102・スロット2=XOR8・スロット3=XOR9、"
            "レベル スロット3=XOR28、有声 スロット3=反転）を戻してから通します。実機の16回の送信（既知の原音）で、原音の音程と"
            "0.04オクターブ以内に一致し、DJ-DP10での聴取は規則なし1.0→あり3.0〜3.5（実機の符号5.0）でした。"
            "音色（A,R,Q）と未解明の85ビットは変えません。符合表(v5L)との聴き比べ用（既定は従来どおり）。"),
    Decoder("codebook_radio", "符合表(実機測定表A)・実機スロット規則",
            "実機スロット規則に加えて、音色表をDJ-DP10の実測から作り直した表（2,040コードの実機出力から学習、"
            "app/vendor/ralcwi_v5L/ralcwi_radio_scan_a_20261119.npz）に差し替えます。DCR-PTTの送信側の既定表と同じ表です。"
            "表の学習が実機の出力に合わせてあるため、符合表(v5L)と比べて音色の傾向が変わります。聴き比べ用（既定は従来どおり）。"),
    Decoder("neural_v6", "ニューラルボコーダv6 (RALCWI AI)",
            "v5Lと同じ構造（hidden 512・GRU 3層・6ブロック）に、新規収集のv6データ（CV27日本語。収集時の音声経路が過去より劣り、無線機の符号との一致が弱い）を加えて再学習。"
            "開発群87発話でSTOI 0.7212、eSTOI 0.5547（v5Lは0.7228/0.554）で、v5Lを上回っていない。利用者の指示で別選択肢として実装。"
            "新testは未採点。処理量はv5Lと同じ。実機互換は未検証。"),
    Decoder("neural_v5b", "ニューラルボコーダv5b（日本語追加学習）",
            "ニューラルボコーダv6を初期重みとし、日本語短文・数字の実機VOXペアで追加学習した版。"),
    Decoder("neural_v5c", "ニューラルボコーダv5c（日本語追加学習）",
            "v5bを初期重みとし、追加の日本語音声と実機VOXペアで学習した版。"),
    Decoder("neural_v5d", "ニューラルボコーダv5d（日本語追加学習）",
            "v5cを初期重みとし、2時間の日本語VOX収録から採用した発話で追加学習した版。"),
    Decoder("neural_v5e", "ニューラルボコーダv5e（日本語追加学習）",
            "v5dを初期重みとし、実用語を含む日本語VOX収録から採用した発話で追加学習した版。"),
    Decoder("neural_v5f", "ニューラルボコーダv5f（日本語追加学習）",
            "v5eを初期重みとし、新規の日本語VOXペア約4時間で6,000ステップまで追加学習した版。"),
    Decoder("neural_v5g", "ニューラルボコーダv5g（日本語追加学習）",
            "v5fを初期重みとし、新規の日本語VOXペア約4時間で4,000ステップまで追加学習した版。"),
    Decoder("neural_v5h", "ニューラルボコーダv5h（日本語追加学習）",
            "v5gを初期重みとし、新規の日本語VOXペア約9時間で8,000ステップまで追加学習した版。"),
    Decoder("neural_v5i", "ニューラルボコーダv5i（日本語追加学習）",
            "v5hを初期重みとし、新規の日本語VOXペア約9時間で8,000ステップまで追加学習した版。"),
)
BY_ID = {decoder.id: decoder for decoder in DECODERS}
COUNTS = ("packets", "valid", "concealed", "voiced_subframes", "corrected", "silenced", "lost", "check_failed")


def decoder_options(name):
    if name not in BY_ID:
        raise ValueError(f"未知のRALCWIデコーダ: {name}")
    if name == "codebook_slots":
        return dict(ralcwi_ai=False, ralcwi_lut=False, ralcwi_v3=False, ralcwi_slot_rules=True)
    if name == "codebook_radio":
        return dict(ralcwi_ai=False, ralcwi_lut=False, ralcwi_v3=False, ralcwi_slot_rules=True,
                    ralcwi_model_path="app/vendor/ralcwi_v5L/ralcwi_radio_scan_a_20261119.npz")
    if name == "neural_v6":
        return dict(ralcwi_ai=True)
    if name in ("neural_v5b", "neural_v5c", "neural_v5d", "neural_v5e", "neural_v5f", "neural_v5g", "neural_v5h", "neural_v5i"):
        return dict(ralcwi_ai=True, ralcwi_ai_variant=name.removeprefix("neural_"))
    raise ValueError(f"未知のRALCWIデコーダ: {name}")


def decoder_status():
    """[(id, available, reason)] without starting any worker."""
    from core.audio import neural_ralcwi
    v6_usable, v6_problem = neural_ralcwi.available()
    return [("codebook_slots", True, None), ("codebook_radio", True, None),
            ("neural_v6", v6_usable, v6_problem),
            *((f"neural_{variant}", *neural_ralcwi.variant_available(variant)) for variant in neural_ralcwi.VARIANTS)]


def compare(path, decoder_ids, options=None, cancelled=lambda: False, progress=None, *, trial_key=None):
    from core.audio.ralcwi_receiver import render_recording
    decoder_ids = tuple(dict.fromkeys(decoder_ids))
    if not decoder_ids or any(name not in BY_ID for name in decoder_ids):
        raise ValueError("比較するデコーダを選んでください。")
    raw = Path(path).read_bytes()
    summary = {"recording": str(path), "raw_sha256": hashlib.sha256(raw).hexdigest(), "rate": 8000,
               "timing_scope": "録音の読み込みから8kHz PCMまで。ニューラルはワーカー起動を除き、パケットごとのプロセス間通信を含む。参考値。",
               "quality_note": "検査成立数・有声区切り・RMSは診断値で音質点数ではありません。正解音声がないため聴感で判断してください。"}
    if trial_key is not None:
        summary.update(trial_key=trial_key, reference_key=1)
    results = []
    for name in decoder_ids:
        if cancelled():
            return None
        if progress:
            progress(BY_ID[name].label)
        row = {"id": name, "label": BY_ID[name].label, "note": BY_ID[name].note}
        settings = {**(options or {}), **decoder_options(name)}
        try:
            if name == "neural_v6":
                from core.audio import neural_ralcwi
                usable, problem = neural_ralcwi.available()
                if not usable:
                    raise RuntimeError(f"ニューラルボコーダv6を使えません: {problem}")
                row["provenance"] = neural_ralcwi.status()[1]
                neural_ralcwi.shared_worker()         # start-up outside the timer
            elif variant := settings.get("ralcwi_ai_variant") if settings.get("ralcwi_ai") else None:
                from core.audio import neural_ralcwi
                usable, problem = neural_ralcwi.variant_available(variant)
                if not usable:
                    raise RuntimeError(f"{variant}を使えません: {problem}")
                row["provenance"] = neural_ralcwi.status(variant=variant)[1]
                neural_ralcwi.shared_variant_worker(variant)
            started = time.perf_counter()
            pcm, report = render_recording(path, cancelled=cancelled, options=settings, trial_key=trial_key)
            seconds = time.perf_counter() - started
            if pcm is None:
                return None
            if report.get("error"):
                raise RuntimeError(report["error"])
            duration = len(pcm) / 8000
            packets = report.get("packets") or 0
            row.update(pcm=np.asarray(pcm, np.int16), seconds=seconds, metrics=signal_metrics(pcm),
                       ms_per_80ms=seconds * 1000 / packets if packets else None,
                       rtf=seconds / duration if duration else None,
                       counts={key: report.get(key, 0) for key in COUNTS},
                       actions=dict(Counter(report.get("subframe_actions", ()))),
                       decoder_label=report.get("label"),
                       pcm_sha256=hashlib.sha256(np.asarray(pcm, "<i2").tobytes()).hexdigest())
            summary.setdefault("packets", packets)
            summary.setdefault("duration_seconds", duration)
        except Exception as exc:
            row["error"] = f"{type(exc).__name__}: {exc}"
        results.append(row)
    summary.setdefault("duration_seconds", 0.0)
    summary["input_sha256"] = summary["raw_sha256"]     # name used by the anonymous A/B window
    return {"summary": summary, "codecs": results}


def export_comparison(result, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    report = {**result, "codecs": []}
    for row in result["codecs"]:
        saved = {k: v for k, v in row.items() if k != "pcm"}
        if "pcm" in row:
            saved["wav"] = row["id"] + ".wav"
            (directory / saved["wav"]).write_bytes(wav_bytes(row["pcm"]))
        report["codecs"].append(saved)
    path = directory / "ralcwi_comparison.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False, default=str), encoding="utf-8")
    return path
