# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RALCWI AI (D:\\ai\\RALCWI_AI) neural RALCWI decoder: live audio, recorded WAVs and library playback.

The selected model and inference code are packaged in vocoders/ralcwi_ai, with
RALCWI_AI_ROOT retained as an explicit development override. One worker
process (``python -m ralcwi_ai stdio``) serves every recording as a separate session, so the model
loads once per tool. The host keeps codec identification, privacy and data gates (VoicePlayback).

The receiver's 1-2 bit correction is applied before the packet is sent (setting ralcwi_fec).

Contract (RALCWI_AI AGENTS.md): 36 bytes per 80 ms in, 640 samples of 8 kHz mono int16 out, no
packet look-ahead. Research decoder trained on DCR-PTT test-encoder output; real-radio RALCWI
compatibility is unverified.
"""
import atexit
import base64
import hashlib
import itertools
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading

import numpy as np

DISTRIBUTION = Path(__file__).resolve().parents[3]
# The receiver's neural RALCWI decoder is the neural vocoder v6 (RALCWI_AI tmp/wave_release_ja_v6; hidden 512, 3 GRU layers,
# 6 blocks). The older decoders (v2/v3/v4a/v5L, CD-LUT) and their weights were removed at the user's request (2026-11-20).
CHECKPOINTS = ("tmp/wave_release_ja_v6/decoder.pt",)
CHECKPOINT = CHECKPOINTS[0]
VARIANTS = {
    "v5b": ("tmp/wave_release_ja_v5b/decoder.pt", "ニューラルボコーダv5b（日本語追加学習）"),
    "v5c": ("tmp/wave_release_ja_v5c/decoder.pt", "ニューラルボコーダv5c（日本語追加学習）"),
    "v5d": ("tmp/wave_release_ja_v5d/decoder.pt", "ニューラルボコーダv5d（日本語追加学習）"),
    "v5e": ("tmp/wave_release_ja_v5e/decoder.pt", "ニューラルボコーダv5e（日本語追加学習）"),
    "v5f": ("tmp/wave_release_ja_v5f/decoder.pt", "ニューラルボコーダv5f（日本語追加学習）"),
    "v5g": ("tmp/wave_release_ja_v5g/decoder.pt", "ニューラルボコーダv5g（日本語追加学習）"),
    "v5h": ("tmp/wave_release_ja_v5h/decoder.pt", "ニューラルボコーダv5h（日本語追加学習）"),
    "v5i": ("tmp/wave_release_ja_v5i/decoder.pt", "ニューラルボコーダv5i（日本語追加学習）"),
}
LABEL = "ニューラルボコーダv6 (RALCWI AI)"
MAX_GAP_PACKETS = 25
START_TIMEOUT_SECONDS = 60
REQUEST_TIMEOUT_SECONDS = 10


def project_root():
    from core.audio.vocoder_paths import project_root as resolve_root
    return resolve_root('ralcwi_ai', 'RALCWI_AI_ROOT', 'RALCWI_AI')


def checkpoint_path():
    chosen = os.environ.get("RALCWI_AI_CHECKPOINT")
    if chosen:
        return project_root() / chosen
    for candidate in CHECKPOINTS:
        if (project_root() / candidate).is_file():
            return project_root() / candidate
    return project_root() / CHECKPOINT


def variant_checkpoint_path(variant):
    relative, _ = VARIANTS[variant]
    candidate = project_root() / relative
    if candidate.is_file():
        return candidate
    return DISTRIBUTION / "vocoders" / "ralcwi_ai" / relative


def device():
    """CPU by default: the decoder's validated path (bit-identical to the direct API)."""
    return "cuda" if os.environ.get("RALCWI_AI_DEVICE", "cpu").lower() == "cuda" else "cpu"


def python_command():
    """Explicit interpreter, bundled CPU runtime, then development fallbacks."""
    chosen = os.environ.get("DCR_NEURAL_PYTHON")
    if chosen:
        return [chosen]
    from core.audio.vocoder_paths import bundled_python
    bundled = bundled_python()
    if bundled is not None:
        return [str(bundled)]
    try:
        configured = json.loads((project_root() / "runtime.json").read_text(encoding="utf-8")).get("python_executable")
        if configured and Path(configured).is_file():
            return [configured]
    except (OSError, ValueError, AttributeError):
        pass
    launcher = shutil.which("py")
    return [launcher, "-3.12"] if launcher else None


def bundle_files():
    """Selected inference artifacts, without any training recordings."""
    variants = (variant_checkpoint_path(variant) for variant in VARIANTS)
    return [checkpoint_path(), *(path for path in variants if path.is_file())]


def status(*, variant=None):
    """(error or None, provenance) from the files alone; never starts the worker."""
    root = project_root()
    checkpoint = variant_checkpoint_path(variant) if variant else checkpoint_path()
    provenance = {"decoder": f"ralcwi_ai_{variant or 'v6'}",
                  "ralcwi_ai_root": str(root), "device": device()}
    try:
        if not (root / "ralcwi_ai/stdio.py").is_file():
            raise FileNotFoundError(f"RALCWI_AIが見つかりません: {root}")
        if not checkpoint.is_file():
            raise FileNotFoundError(f"RALCWI AIの採用重みがありません: {checkpoint}")
        provenance.update(checkpoint=str(checkpoint.relative_to(root)) if checkpoint.is_relative_to(root) else str(checkpoint),
                          checkpoint_sha256=hashlib.sha256(checkpoint.read_bytes()).hexdigest())
        command = python_command()
        if command is None:
            raise FileNotFoundError("PyTorchのあるPythonが見つかりません（DCR_NEURAL_PYTHONで指定できます）。")
        provenance["python"] = " ".join(command)
    except OSError as exc:
        return str(exc), provenance
    return None, provenance


_available = (None, None)
_variant_available = {}


def available():
    """(True, None) or (False, reason) for library playback; DCR_RALCWI_AI=0 turns it off."""
    global _available
    if os.environ.get("DCR_RALCWI_AI", "1") == "0":
        return False, "DCR_RALCWI_AI=0 で無効"
    try:
        stat = checkpoint_path().stat()
        key = (str(checkpoint_path()), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = None
    if key is None or _available[0] != key:
        problem = status()[0]
        _available = (key, problem)
    problem = _available[1]
    return problem is None, problem


def variant_available(variant):
    if os.environ.get("DCR_RALCWI_AI", "1") == "0":
        return False, "DCR_RALCWI_AI=0"
    path = variant_checkpoint_path(variant)
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = None
    cached_key, problem = _variant_available.get(variant, (None, None))
    if key is None or key != cached_key:
        problem = status(variant=variant)[0]
        _variant_available[variant] = (key, problem)
    return problem is None, problem


def library_options(options):
    """Audio options for the 記録確認ツール's playback: RALCWI AI replaces the test synthesis."""
    choice = options.get("ralcwi_playback_engine", "auto")
    if choice != "auto":
        from core.analysis.ralcwi_comparison import decoder_options
        selected = decoder_options(choice)
        return {**options, **selected}
    usable, _ = available()
    return {**options, "ralcwi_ai": usable}


def library_label(options=None):
    choice = (options or {}).get("ralcwi_playback_engine", "auto")
    if choice != "auto":
        from core.analysis.ralcwi_comparison import BY_ID
        return BY_ID[choice].label
    usable, problem = available()
    if usable:
        return LABEL
    from core.audio.independent_ralcwi import LABEL as SYNTHESIS
    return f"{SYNTHESIS}（RALCWI AI利用不可: {problem}）"


def correct_errors(options):
    from core.audio.independent_ralcwi import correct_errors as receiver_setting
    return receiver_setting(options)


class WorkerError(OSError):
    pass


class Worker:
    """One ``ralcwi_ai stdio`` process (JSON lines); requests are serialized."""
    def __init__(self, command=None, root=None, checkpoint=None, arguments=None):
        command = command or python_command()
        if command is None:
            raise WorkerError("PyTorchのあるPythonが見つかりません。")
        root = Path(root or project_root())
        arguments = arguments or ["-m", "ralcwi_ai", "stdio", "--checkpoint", str(checkpoint or checkpoint_path()),
                                  "--device", device()]
        self.log = tempfile.TemporaryFile(prefix="dcr-ralcwi-ai-")
        self.process = subprocess.Popen([*command, "-B", *arguments], cwd=root, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=self.log,
                                        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.lock = threading.Lock()
        self.ids = itertools.count(1)
        self._lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.capabilities = self.request(dict(op="capabilities"), timeout=START_TIMEOUT_SECONDS)
        except BaseException:
            self.close()
            raise

    def _read(self):
        try:
            for line in self.process.stdout:
                self._lines.put(line)
        except (OSError, ValueError):
            pass
        finally:
            self._lines.put(None)

    def stderr_tail(self, size=800):
        try:
            self.log.seek(0)
            return self.log.read().decode("utf-8", "replace")[-size:].strip()
        except (OSError, ValueError):
            return ""

    def request(self, value, timeout=REQUEST_TIMEOUT_SECONDS):
        with self.lock:
            try:
                self.process.stdin.write((json.dumps(value) + "\n").encode("utf-8"))
                self.process.stdin.flush()
                raw = self._lines.get(timeout=timeout)
                if raw is None:
                    raise WorkerError("RALCWI AIのワーカーが終了しました。")
                response = json.loads(raw)
            except (OSError, queue.Empty, ValueError) as exc:
                detail = self.stderr_tail()
                self._kill()   # a late reply must never be taken as the next packet's audio
                raise WorkerError(f"RALCWI AIのワーカーと通信できません: {exc}" + (f" / {detail}" if detail else "")) from exc
        if not response.get("ok"):
            raise ValueError(response.get("error", "RALCWI AIのワーカーがエラーを返しました。"))
        return response

    def alive(self):
        return self.process.poll() is None

    def _kill(self):
        if self.process.poll() is None:
            self.process.kill()

    def close(self):
        if self.process.poll() is None:
            try:
                self.process.stdin.write(b'{"op":"shutdown"}\n')
                self.process.stdin.flush()
                self.process.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                self._kill()
        try:
            self.log.close()
        except OSError:
            pass


_shared, _shared_lock = None, threading.Lock()
_variant_workers = {}


def shared_worker():
    global _shared
    with _shared_lock:
        if _shared is None or not _shared.alive():
            _shared = Worker()
        return _shared


def shared_variant_worker(variant):
    with _shared_lock:
        worker = _variant_workers.get(variant)
        if worker is None or not worker.alive():
            worker = Worker(checkpoint=variant_checkpoint_path(variant))
            _variant_workers[variant] = worker
        return worker


_starting = None


def live_enabled(options):
    """RALCWI AI for the receiver's live audio and recorded WAVs too (audio setting ralcwi_ai_live,
    default on; DCR_RALCWI_AI_LIVE=0 or DCR_RALCWI_AI=0 turns it off)."""
    if os.environ.get("DCR_RALCWI_AI_LIVE", "1") == "0" or (options or {}).get("ralcwi_ai_live", True) is not True:
        return False
    return available()[0]


def live_worker_ready():
    """True once the shared worker runs. The first call starts it in the background (about 3 s) and
    gets the test synthesis meanwhile, so a live call never waits for PyTorch to load."""
    global _starting
    with _shared_lock:
        if _shared is not None and _shared.alive():
            return True
        if _starting is not None and _starting.is_alive():
            return False

        def start():
            try:
                shared_worker()
            except (OSError, ValueError):
                pass   # stays unavailable; the next call tries again
        _starting = threading.Thread(target=start, name="ralcwi-ai-start", daemon=True)
        _starting.start()
    return False


@atexit.register
def close_shared():
    global _shared
    with _shared_lock:
        if _shared is not None:
            _shared.close()
        _shared = None
        for worker in _variant_workers.values():
            worker.close()
        _variant_workers.clear()


class NeuralRalcwi:
    """IndependentRalcwi-compatible call: feed / finish / pending / metadata / packet_actions / last_actions."""
    def __init__(self, options=None, worker=None):
        # The receiver's 1-2 bit correction (ralcwi_fec, default on) runs before the network: the codebook's
        # 96 empirical checks are the same matrix RALCWI AI checks (verified 2026-11-08 on 51,906 packets).
        self.corrector = None
        from core.audio.independent_ralcwi import soft_correction
        self.soft_fec = soft_correction(options)
        if correct_errors(options):
            from core.audio.independent_ralcwi import _table
            self.corrector = _table(options)
            self.corrector.corrector()
        self.corrected = self.corrected_bits = 0
        self.variant = (options or {}).get("ralcwi_ai_variant")
        self.worker = worker or (shared_variant_worker(self.variant) if self.variant else shared_worker())
        self.session = f"call{next(self.worker.ids)}"
        self.worker.request(dict(op="open", session_id=self.session))
        self.closed = False
        self.received = 0
        self.last_actions, self.packet_actions, self.last_valid = [], [], False
        self.voiced_subframes = 0
        self._metadata = {}
        # Idle / silent slots are muted (core.audio.ralcwi_silence_gate); options["ralcwi_silence_gate"] = False turns it off.
        self.gate = None
        if (options or {}).get("ralcwi_silence_gate", True) is not False:
            from core.audio import ralcwi_codec
            from core.audio.ralcwi_silence_gate import SilenceGate
            self.gate = SilenceGate(ralcwi_codec.require().load_model())
        # The 80 ms packet notch of the neural output (core.audio.ralcwi_silence_gate.PacketRipple), options["ralcwi_ripple_fix"].
        self.ripple = None
        if (options or {}).get("ralcwi_ripple_fix", False) is True:
            from core.audio import ralcwi_codec
            from core.audio.ralcwi_silence_gate import PacketRipple
            self.ripple = PacketRipple(ralcwi_codec.require().load_model())

    @property
    def pending(self):
        return False     # no look-ahead: every packet's audio is returned at once

    @property
    def metadata(self):
        stats = dict(self._metadata)
        # The 記録確認ツール's report counts these like the test-synthesis decoder.
        stats["concealed"] = stats.get("lost", 0) + stats.get("check_failed", 0)
        stats["voiced_subframes"] = self.voiced_subframes
        stats["corrected"], stats["corrected_bits"] = self.corrected, self.corrected_bits
        stats["receiver_fec"] = self.corrector is not None
        stats["label"] = VARIANTS[self.variant][1] if self.variant else LABEL
        return stats

    def feed(self, payload, missed=0, soft=None):
        if type(missed) is not int or missed < 0:
            raise ValueError("RALCWIの欠落情報が不正です")
        if payload is not None and len(payload) != 36:
            raise ValueError("RALCWIペイロードは36バイト必要です")
        # VoicePlayback inserts the gap before a call's first packet itself.
        gap = min(missed, MAX_GAP_PACKETS) if self.received else 0
        if self.corrector is not None and payload is not None:
            payload, bits = (self.corrector.correct_soft(payload, soft) if self.soft_fec and soft is not None
                             else self.corrector.correct(payload))
            self.corrected += bits > 0
            self.corrected_bits += bits
        response = self.worker.request(dict(op="feed", session_id=self.session,
                                            payload_hex=None if payload is None else bytes(payload).hex(), missed=gap))
        self.received += 1
        self.last_actions = list(response["actions"])
        self.packet_actions = self.last_actions[-4:]
        self.last_valid = "CONCEALED" not in self.packet_actions
        self.voiced_subframes += self.last_actions.count("RESEARCH_VOICE")
        self._metadata = dict(response.get("metadata") or {})
        pcm = np.frombuffer(base64.b64decode(response["pcm_s16le_b64"], validate=True), dtype="<i2").copy()
        if len(pcm) != response.get("samples", len(pcm)) or len(pcm) % 160:
            raise ValueError("RALCWI AIの出力長が不正です")
        if self.ripple is not None:
            pcm = self.ripple.apply(pcm, payload if self.last_valid else None)
        if self.gate is not None:
            pcm = self.gate.apply(pcm, payload if self.last_valid else None)
        return pcm

    def finish(self):
        self.last_actions = []
        return np.zeros(0, np.int16)

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            if self.worker.alive():
                self.worker.request(dict(op="close", session_id=self.session))
        except (OSError, ValueError):
            pass

    def __del__(self):
        if hasattr(self, "closed"):
            self.close()
