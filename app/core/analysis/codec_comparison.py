# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Controlled AMBE+2 synthesis comparison and the shared decoder catalog.

All codecs receive identical INFO49 and hard/soft FEC distances. Missing bursts,
unrecorded blocks and non-voice assignments are omitted from *all* streams;
this measures synthesis, not a codec's native FEC or missing-frame concealment.
"""
from collections import Counter
import ctypes as C
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import statistics
import threading
import time
import wave

import numpy as np

from core.analysis.ambe_voice import AnalysisCancelled, VoiceBurst, parse_trial_key
from core.analysis.codec_quality import waveform_diagnostics, apply_listening_gain
from core.crypto.pn_sequence import generate_pn_sequence_196
from core.crypto.secret_voice import descramble_burst
from vendor.ambe2 import bitio
from vendor.ambe2.decoder import Decoder, InputInvalid, NumericInvalid

APP = Path(__file__).resolve().parents[2]
NATIVE = APP / "vendor/codec_compare"
# Original mbelib uses the C runtime RNG. Serialize whole comparisons so seeding
# and sequential synthesis cannot interfere between comparison windows.
_RUN_LOCK = threading.Lock()


@dataclass(frozen=True)
class Codec:
    id: str
    label: str
    note: str
    default_selected: bool = True
    live_supported: bool = True
    live_reason: str = ""


CODECS = (
    Codec("independent-c", "独自AMBE+2 (C・参照・軽量化)", "従来と同じPCM。再生用の付帯処理を軽量化。", False),
    Codec("independent-python", "独自AMBE+2 (Python参照)", "独自C版と同じ仕様の参照実装。", False),
    Codec("independent-baseline", "独自AMBE+2 (変更前C版)", "2026-10-17保存のソース・DLL・呼出し処理。"),
    Codec("independent-phase", "独自AMBE+2 (位相再構成・補正OFF)", "高域補正をOFFにした位相合成。比較用。"),
    Codec("independent-c-shelf", "独自AMBE+2 (参照C＋高域補正)", "参照合成に2.5〜3.8kHzの高域シェルフを追加。", False),
    Codec("independent-phase-shelf", "独自AMBE+2 (位相再構成＋高域補正・既定)", "Multi Receiver・通常再生・WAV録音の既定。最大+2.5dBの高域シェルフ。"),
    Codec("mbelib", "mbelib", "szechyjs/mbelib、uvquality=3。旧APIへe0とe0+e1を渡す。"),
    Codec("mbelib-neo", "mbelib-neo", "arancormonk/mbelib-neo、共通INFO49・C0/C1品質を入力。"),
    Codec("opendmr", "OpenDMR 復号部", "MW0MWZ/OpenDMR内のmbelib-neo派生。公開72bit APIのFECは経由せず、旧APIへe0とe0+e1を渡す。"),
    Codec("ambe2-c", "ambe2-c (blip25-vocoder C移植)",
          "tallcat4/ambe2-c の2450bpsデコーダ(AMBE-3000R互換、blip25-vocoderとビット一致)。共通INFO49・C0/C1品質を入力。FEC訂正数を状態に、訂正不能(e0=4)は欠落扱い。"),
    Codec("neural-gpu", "ニューラルボコーダ (ambe_ai・GPU/CPU)",
          "同梱ambe_aiの学習済みニューラル復号器。INFO49から合成。CUDA対応GPUを優先し、CPUでも同じ採用モデルを使用。別プロセス。"),
    Codec("neural-gpu-v2", "ニューラルボコーダ v2 (ambe_ai・GPU/CPU)",
          "neural-gpuと同じ学習済み推定器の特徴と符号から、小型の因果ニューラルボコーダで波形を生成。未来フレームなし・元表は不使用。算法遅延36ms。聴感確認用。",
          default_selected=False, live_supported=False,
          live_reason="区間一括復号専用です。1フレームずつの逐次復号は20ms以内を保証できません。比較試聴で利用できます。"),
    Codec("ncd-stream", "NCD-Stream (ニューラルコードブック・GPU/CPU)",
          "ニューラルコードブック・ストリーム復号。CUDA対応GPUを優先し、使えない場合はCPUで逐次実行。未来フレーム・元表は不使用。"),
    Codec("ncd-lut", "NCD-LUT v2 (学習コードブック・C/CPU)",
          "日本語重点版の固定済み倍音係数表と線形予測・C版DSP。受信時ニューラル推論なし。未来フレーム・元表は不使用。", False),
    Codec("ncd-lut-v3", "声織（こえおり / Koeori） (NCD-LUT v3・CPU)",
          "原音から学習した表で正常なINFO49を8 kHzの音声に戻します。1フレーム全体をCで処理し、受信時のニューラル推論はありません。"),
    Codec("koeori-c", "声織 C版（Python不要の復号ワーカー）",
          "学習表・音声合成・雑音生成をCで実行。正常INFO49を逐次復号。雑音生成器の変更を含む比較候補。", False),
    Codec("ambe2-neurodec", "ambe2-neurodec (ニューラル復号器・GPU/CPU)",
          "tallcat4/ambe2-neurodec ambe49_causal_v1。INFO49と参照復号(ambe2-c)の出力から音声を再構成。1フレーム先読み、CUDA対応GPUを優先しCPUでも実行。",
          live_supported=False, live_reason="区間一括復号専用です。現在の接続にはリアルタイム逐次復号APIがありません。補助解析で利用できます。"),
)
BY_ID = {codec.id: codec for codec in CODECS}
_WORKER_MODULES = {"neural-gpu": "neural_vocoder", "neural-gpu-v2": "neural_vocoder_v2",
                   "ncd-stream": "ncd_stream", "ncd-lut": "ncd_lut",
                   "ncd-lut-v3": "ncd_lut_v3", "koeori-c": "koeori_c", "ambe2-neurodec": "neurodec"}


@lru_cache(maxsize=None)
def _library(name):
    # Keep directory handles alive for all dependent DLLs, using only bundled
    # paths. No PATH changes and no dependency on a developer's radioconda.
    handle = os.add_dll_directory(str(NATIVE)) if os.name == "nt" else None
    try:
        lib = C.CDLL(str(NATIVE / f"{name}.dll"))
        lib.cc_create.restype = C.c_void_p
        lib.cc_create.argtypes = []
        lib.cc_free.argtypes = [C.c_void_p]
        lib.cc_free.restype = None
        lib.cc_info.argtypes = [C.c_void_p, C.c_char_p, C.c_int, C.c_int,
                                C.POINTER(C.c_int16), C.POINTER(C.c_int)]
        lib.cc_info.restype = C.c_int
        lib._directory_handle = handle
        return lib
    except Exception:
        if handle:
            handle.close()
        raise


def codec_status():
    """Availability and provenance; importing this module never loads a codec."""
    try:
        manifest = json.loads((NATIVE / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {}
    status = []
    for codec in CODECS:
        error = None
        provenance = manifest.get(codec.id, {})
        try:
            if codec.id in ("independent-c", "independent-c-shelf"):
                from vendor.ambe2.fast import available
                if not available():
                    raise ImportError("同梱C版DLLがありません。Python参照を選択できます。")
            elif codec.id in ("independent-phase", "independent-phase-shelf"):
                from vendor.ambe2.fast import available
                if not available(phase=True):
                    raise ImportError("位相再構成DLLがありません。")
            elif codec.id == "independent-baseline":
                from vendor.ambe2_baseline.fast import available
                if not available():
                    raise ImportError("変更前の保存DLLがありません。")
            elif codec.id in _WORKER_MODULES:
                module = importlib.import_module("core.analysis." + _WORKER_MODULES[codec.id])
                problem, provenance = module.status()
                if problem:
                    raise ImportError(problem)
            elif codec.id != "independent-python":
                _library(codec.id)
        except (OSError, ImportError, AttributeError) as exc:
            error = str(exc)
        if codec.id.startswith("independent-"):
            package = "ambe2_baseline" if codec.id == "independent-baseline" else "ambe2"
            files = ["bitio.py", "decoder.py", "_tables.py"]
            if codec.id == "independent-baseline":
                files += ["fast.py", "_ambe2c.dll"]
            elif codec.id != "independent-python":
                from vendor.ambe2 import fast
                dll = fast._PHASE_LIB_PATH if codec.id.startswith("independent-phase") else fast._LIB_PATH
                files += ["fast.py", dll.name, dll.with_suffix(".build.json").name]
            provenance = {"profile": "HR-PUBLIC-ALLFRAMES-v1", "files_sha256": {
                filename: hashlib.sha256((APP / "vendor" / package / filename).read_bytes()).hexdigest()
                for filename in files if (APP / "vendor" / package / filename).is_file()}}
            if codec.id.startswith("independent-phase"):
                provenance["profile"] = "HR-EXPERIMENTAL-REGENERATED-PHASE-v1"
            if codec.id.endswith("-shelf"):
                from vendor.ambe2 import HIGH_BAND_GAIN, SHELF_PROFILE_ID
                provenance.update(render_profile=SHELF_PROFILE_ID, shelf=HIGH_BAND_GAIN)
        status.append({"id": codec.id, "label": codec.label, "note": codec.note,
                       "available": error is None, "error": error,
                       "default_selected": codec.default_selected,
                       "provenance": provenance})
    return status


class _NativeDecoder:
    def __init__(self, name):
        self.lib = _library(name)
        self.handle = self.lib.cc_create()
        if not self.handle:
            raise MemoryError(f"{name}: デコーダの初期化に失敗")
        self.pcm = (C.c_int16 * 160)()
        self.flags = C.c_int()

    def decode(self, frame):
        rc = self.lib.cc_info(self.handle, frame.bits, frame.e0, frame.e1,
                              self.pcm, C.byref(self.flags))
        if rc < 0:
            raise ValueError(f"codec returned {rc} at {frame.burst}/{frame.block}")
        flags = self.flags.value
        action = next((name for mask, name in ((128, "MUTED"), (64, "REPEAT"), (32, "ERASURE"),
                                               (16, "TONE"), (256, "SILENCE")) if flags & mask), "VOICE")
        return np.ctypeslib.as_array(self.pcm).copy(), action

    def close(self):
        if self.handle:
            self.lib.cc_free(self.handle)
            self.handle = None


class _IndependentDecoder:
    def __init__(self, backend):
        cls = Decoder
        self.errors = (InputInvalid, NumericInvalid)
        if backend != "independent-python":
            package = "vendor.ambe2_baseline" if backend == "independent-baseline" else "vendor.ambe2"
            module = importlib.import_module(package + ".fast")
            cls = module.Decoder
            usable = module.available(phase=True) if backend.startswith("independent-phase") else module.available()
            if not usable:
                raise ImportError("独自C版DLLがありません。")
            model = importlib.import_module(package + ".decoder")
            self.errors = (model.InputInvalid, model.NumericInvalid)
        kwargs = {}
        if backend.startswith("independent-phase"):
            kwargs["phase"] = True
        if backend.endswith("-shelf"):
            kwargs["shelf"] = True
        self.decoder = cls(**kwargs)
        self.decode_fn = getattr(self.decoder, "decode_playback", self.decoder.decode)

    def decode(self, frame):
        try:
            result = self.decode_fn(frame.info, "INFO49", quality=(frame.e0, frame.e1, frame.failure))
        except self.errors:
            result = self.decode_fn(missing=True)
        return result.pcm, result.action if hasattr(result, "action") else result.meta["action"]

    def close(self):
        # Fast Decoder owns its state via __del__; dropping it releases the C state.
        self.decoder = None
        self.decode_fn = None


class _NeuralDecoder:
    """ambe_ai CPU/GPU decoder; a new instance resets the shared worker's stream.

    The worker serves clean-speech INFO49 only: tone, erasure and reserved frames come back as silence
    marked UNSUPPORTED, without advancing its state. Timing includes the per-frame process round trip.
    """
    def __init__(self, worker=None, module=None, isolated=False, memory_mb=768):
        from core.analysis import neural_vocoder
        self.module = module or neural_vocoder
        # Live channels own their state. A shared comparison worker must never
        # be reset by another channel (or by the recording decoder).
        self._owns_worker = isolated and worker is None
        if self._owns_worker:
            from core.audio.worker_guard import check_worker_memory
            check_worker_memory(memory_mb)
        self.worker = worker or (self.module.Worker() if isolated else self.module.shared_worker())
        if self._owns_worker:
            self.worker.request_timeout = 5.0
        try:
            self.worker.reset()
        except Exception:
            if self._owns_worker:
                self.worker.close()
            raise
        self.runtime_info = dict(getattr(self.worker, "info", {}))

    def decode(self, frame):
        values, kind = self.worker.decode(frame.bits)
        return self.module.to_pcm16(values), self.module.ACTIONS.get(kind, "ERROR")

    def decode_many(self, frames):
        """Pass each reset segment in order; the worker retains causal decoder state."""
        return [(self.module.to_pcm16(values), self.module.ACTIONS.get(kind, "ERROR"))
                for values, kind in self.worker.decode_many([frame.bits for frame in frames])]

    def close(self):
        if self._owns_worker and self.worker is not None:
            self.worker.close()
        self.worker = None


def create_decoder(name, *, isolated=False):
    if name not in BY_ID:
        raise ValueError(f"未知のコーデック: {name}")
    if isolated and not BY_ID[name].live_supported:
        raise ValueError(BY_ID[name].live_reason)
    if name in _WORKER_MODULES:
        module = importlib.import_module("core.analysis." + _WORKER_MODULES[name])
        return _NeuralDecoder(module=module, isolated=isolated,
                              memory_mb=128 if name in ("ncd-lut", "ncd-lut-v3", "koeori-c") else 768)
    return _IndependentDecoder(name) if name.startswith("independent-") else _NativeDecoder(name)


# Kept for existing comparison callers and development tools.
_decoder = create_decoder


@dataclass(frozen=True)
class InputFrame:
    burst: int
    block: int
    info: bytes
    bits: bytes  # 49 bytes, one bit per byte (native API)
    e0: int
    e1: int
    failure: bool
    reset: bool


def _check(cancelled):
    if cancelled and cancelled():
        raise AnalysisCancelled()


def prepare(bursts, key=0, use_soft=False, cancelled=None):
    """Do FEC and key permutation once; preserve each physical PN196 offset."""
    key = parse_trial_key(key)
    pn = generate_pn_sequence_196(key)
    frames, counts, pending_reset = [], Counter(), True
    digest = hashlib.sha256()
    for index, burst in enumerate(bursts):
        _check(cancelled)
        if len(burst.blocks) != 4:
            raise ValueError("比較には1フレーム4個のAMBE3600ブロックが必要です。")
        if isinstance(burst.missed, bool) or not isinstance(burst.missed, int) or not 0 <= burst.missed <= 10000:
            raise ValueError("missedの値が不正です。")
        counts["omitted_missing_20ms"] += burst.missed * 4
        if burst.F == 0 and burst.parity_ok:
            pending_reset = True
        for block, raw in enumerate(burst.blocks):
            if not (burst.parity_ok and burst.F == 1 and burst.mode in ((2, 3) if block < 2 else (1, 3))):
                counts["omitted_nonvoice_or_unknown_20ms"] += 1
                continue
            if raw is None:
                counts["omitted_unrecorded_20ms"] += 1
                continue
            if not isinstance(raw, bytes) or len(raw) != 9:
                raise ValueError("AMBE3600ブロックは9byteで指定してください。")
            words = bitio.dibit36_to_c(raw)
            report = bitio.fec_decode(words)
            if use_soft:
                soft = burst.soft_blocks[block] if len(burst.soft_blocks) == 4 else None
                if soft is None:
                    counts["soft_unavailable_20ms"] += 1
                else:
                    try:
                        report = bitio.soft_fec_decode(words, bitio.dibit36_to_c(soft))
                        counts["soft_used_20ms"] += 1
                    except (InputInvalid, ValueError, TypeError):
                        counts["soft_rejected_20ms"] += 1
            info = bitio.u_to_info49(report.u)
            if key:
                t49 = bitio.info49_to_t49(info)
                info = bitio.t49_to_info49(descramble_burst([t49] * 4, pn)[block])
            unpacked = bytes(bitio.bytes_to_bits(info, 49))
            frame = InputFrame(index, block, info, unpacked, report.e0, report.e1,
                               bool(report.failure), pending_reset)
            frames.append(frame)
            digest.update(unpacked + bytes((report.e0, report.e1, bool(report.failure), pending_reset)))
            counts["fec_untrusted_20ms"] += bool(report.failure or report.e0 == 4 or (report.e0 >= 2 and report.e0 + report.e1 >= 6))
            pending_reset = False
    if not frames:
        raise ValueError("比較できる受信音声ブロックがありません。")
    return frames, {"key": key, "soft_requested": bool(use_soft), "received_20ms": len(frames),
                    "duration_seconds": len(frames) * .02, "input_sha256": digest.hexdigest(),
                    "counts": dict(counts), "policy": "共通INFO49・FEC距離。欠落・非音声・未記録を全方式で除外。制御フレームで状態初期化。"}


def signal_metrics(pcm):
    values = np.asarray(pcm, dtype=np.float64)
    rms = float(np.sqrt(np.mean(values * values))) if len(values) else 0.0
    return {"rms": rms, "dbfs": 20 * math.log10(rms / 32768) if rms else None,
            "peak": int(np.max(np.abs(values))) if len(values) else 0,
            "clipped_samples": int(np.count_nonzero((values >= 32767) | (values <= -32768))),
            "zero_samples": int(np.count_nonzero(values == 0)), **waveform_diagnostics(pcm)}


def compare(bursts, codec_ids, key=0, use_soft=False, repeats=1, cancelled=None, progress=None):
    if isinstance(repeats, bool) or not isinstance(repeats, int) or not 1 <= repeats <= 10:
        raise ValueError("測定回数は1〜10です。")
    codec_ids = tuple(dict.fromkeys(codec_ids))
    if not codec_ids or any(name not in BY_ID for name in codec_ids):
        raise ValueError("比較するコーデックを選んでください。")
    started = time.perf_counter()
    frames, summary = prepare(bursts, key, use_soft, cancelled)
    summary["preparation_seconds"] = time.perf_counter() - started
    summary["repeats"] = repeats
    summary["rate"] = 8000
    summary["postprocessing"] = "なし（AGC・AI強調・ピーク正規化なし）"
    summary["timing_scope"] = "初期化・共通FEC・後処理を除く、Python呼出し・PCMコピーを含む復号ループの実時間。制御フレームによる状態初期化も計時から除外。RTF=処理秒/音声秒。参考値。"
    summary["quality_note"] = "RMS・飽和・補間回数は診断値であり音質点数ではありません。正解音声がないため聴感評価が必要です。OpenDMRは復号部のみ、mbelib-neo派生です。ambe2-neurodecは参照復号(ambe2-c)の出力も入力に使い、1フレーム先読みします。各方式のaction定義は異なります。"
    statuses = {row["id"]: row for row in codec_status()}
    results = []
    # Allow cancelling while another window is synthesizing.
    while not _RUN_LOCK.acquire(timeout=.05):
        _check(cancelled)
    try:
        for name in codec_ids:
            _check(cancelled)
            if progress:
                progress(BY_ID[name].label)
            row = {"id": name, "label": BY_ID[name].label, "note": BY_ID[name].note,
                   "provenance": statuses[name]["provenance"]}
            try:
                elapsed, pcm, actions, trace = [], None, None, None
                for repeat in range(repeats):
                    decoder, parts, events, details = None, [], Counter(), []
                    try:
                        decoder = _decoder(name)  # initialize DLL/FFT outside timer
                        runtime = getattr(decoder, "runtime_info", {})
                        if name in _WORKER_MODULES and runtime.get("device_type") in ("cpu", "cuda"):
                            if name == "ncd-stream":
                                row["label"] = "NCD-Stream (GPU)" if runtime["device_type"] == "cuda" else "NCD-Stream (CPU)"
                            elif name == "ambe2-neurodec":
                                row["label"] = "ambe2-neurodec (GPU)" if runtime["device_type"] == "cuda" else "ambe2-neurodec (CPU)"
                            elif name == "neural-gpu-v2":
                                row["label"] = "ニューラルボコーダ v2 (ambe_ai・GPU)" if runtime["device_type"] == "cuda" else "ニューラルボコーダ v2 (ambe_ai・CPU)"
                            elif name == "neural-gpu":
                                row["label"] = "ニューラルボコーダ (ambe_ai・GPU)" if runtime["device_type"] == "cuda" else "ニューラルボコーダ (ambe_ai・CPU)"
                            row["provenance"] = {**row["provenance"], "runtime": runtime,
                                                 "backend": runtime["backend"], "device": runtime["device"],
                                                 "device_type": runtime["device_type"],
                                                 "python": runtime.get("python", row["provenance"].get("python"))}
                            row["note"] = BY_ID[name].note + " 使用機器: " + runtime["device"]
                        # Warm a separate state so lazy FFT setup is excluded.
                        batch = hasattr(decoder, "decode_many")
                        if batch:
                            decoder.decode_many(frames[:8])
                        else:
                            decoder.decode(frames[0])
                        decoder.close()
                        decoder = _decoder(name)
                        reset_seconds = 0.0
                        t0 = time.perf_counter()
                        # A batch decoder takes each reset segment at once (offline: all frames are known).
                        segments = [[]]
                        for frame in frames:
                            if frame.reset and segments[-1]:
                                segments.append([])
                            segments[-1].append(frame)
                        for number, segment in enumerate(segments):
                            _check(cancelled)
                            if number:
                                reset_start = time.perf_counter()
                                decoder.close()
                                decoder = _decoder(name)
                                reset_seconds += time.perf_counter() - reset_start
                            decoded = decoder.decode_many(segment) if batch else (decoder.decode(f) for f in segment)
                            for block_pcm, action in decoded:
                                _check(cancelled)
                                if block_pcm.shape != (160,) or block_pcm.dtype != np.int16:
                                    raise ValueError("コーデックが160sampleのPCM16を返しませんでした。")
                                parts.append(block_pcm)
                                events[action] += 1
                                details.append(action)
                        elapsed.append(time.perf_counter() - t0 - reset_seconds)
                        if repeat == 0:
                            pcm, actions, trace = np.concatenate(parts), dict(events), details
                    finally:
                        if decoder is not None:
                            decoder.close()
                seconds = statistics.median(elapsed)
                row.update(pcm=pcm, actions=actions, trace=trace, timings_seconds=elapsed,
                           seconds=seconds, ms_per_20ms=seconds * 1000 / len(frames),
                           rtf=seconds / summary["duration_seconds"], metrics=signal_metrics(pcm),
                           pcm_sha256=hashlib.sha256(pcm.astype("<i2").tobytes()).hexdigest())
            except AnalysisCancelled:
                raise
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"
            results.append(row)
    finally:
        _RUN_LOCK.release()
    return {"summary": summary, "inputs": [{"burst": f.burst, "block": f.block, "info49": f.info.hex(),
            "e0": f.e0, "e1": f.e1, "failure": f.failure, "reset": f.reset} for f in frames], "codecs": results}


def load_recording(raw_path, edu_path=None):
    """Use raw voice bits; accept metadata only when it aligns exactly."""
    from post_decode import read_raw
    from core.audio.offline_render import load_edu_rows
    raw_path = Path(raw_path)
    before = raw_path.stat()
    edu_before = Path(edu_path).stat() if edu_path and Path(edu_path).is_file() else None
    _freq, frames, _csm, secret = read_raw(raw_path)
    if any(len(blocks) != 4 for blocks in frames):
        raise ValueError("比較には4×9byte形式のT98RAWが必要です。")
    rows = load_edu_rows(edu_path) if edu_path else None
    aligned = rows is not None and len(rows) == len(frames)
    bursts = []
    for index, blocks in enumerate(frames):
        row = rows[index] if aligned else {}
        rich = row.get("rich") or {}
        soft = ()
        try:
            data = bytes.fromhex((row.get("soft_fec") or {}).get("blocks", ""))
            if len(data) == 36:
                soft = tuple(data[n:n + 9] for n in range(0, 36, 9))
        except (ValueError, TypeError, AttributeError):
            pass
        bursts.append(VoiceBurst(tuple(blocks), 1, rich.get("M", 3), bool(rich.get("parityOK", True)),
                                 row.get("missed", 0) or 0, secret, soft))
    raw_digest = hashlib.sha256(raw_path.read_bytes()).hexdigest()
    edu_digest = hashlib.sha256(Path(edu_path).read_bytes()).hexdigest() if edu_before else None
    after = raw_path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("録音ファイルが更新中です。録音終了後に再実行してください。")
    if edu_before:
        edu_after = Path(edu_path).stat()
        if (edu_before.st_size, edu_before.st_mtime_ns) != (edu_after.st_size, edu_after.st_mtime_ns):
            raise ValueError("付随メタデータが更新中です。録音終了後に再実行してください。")
    source = {"raw": str(raw_path.resolve()), "raw_sha256": raw_digest, "edu_sha256": edu_digest,
              "edu": str(edu_path) if edu_path else None, "metadata_aligned": aligned,
              "metadata_note": "対応するeduを使用" if aligned else "対応するeduなし／件数不一致。rawの4ブロックを音声として使用、欠落情報・軟判定なし。"}
    return tuple(bursts), source


def wav_bytes(pcm):
    import io
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        stream.writeframes(np.asarray(pcm, dtype="<i2").tobytes())
    return output.getvalue()


def export_comparison(result, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    report = {**result, "codecs": []}
    adjustment = result.get("audition_level_matching", {})
    for row in result["codecs"]:
        saved = {k: v for k, v in row.items() if k != "pcm"}
        if "pcm" in row:
            saved["wav"] = row["id"] + ".wav"
            (directory / saved["wav"]).write_bytes(wav_bytes(row["pcm"]))
            if adjustment.get("enabled") and row["id"] in adjustment.get("gains", {}):
                gain = adjustment["gains"][row["id"]]
                saved["audition_wav"] = row["id"] + "_matched.wav"
                saved["audition_gain"] = gain
                (directory / saved["audition_wav"]).write_bytes(wav_bytes(apply_listening_gain(row["pcm"], gain)))
        report["codecs"].append(saved)
    (directory / "comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    return directory / "comparison.json"
