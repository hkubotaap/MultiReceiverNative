# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""
ONNX inference for standard privacy and ALINCO enhanced series 1..15.
The linear series solver shortlists candidates; the hybrid classifier owns
the verdict. The FFNN helpers remain available for legacy diagnostic callers.
There is no torch dependency in the real-time key-search worker.

Requires the ONNX models produced by export_secret_models_onnx.py
(ambe2_ffnn.onnx, ambe2_hybrid.onnx) next to the .safetensors files.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import onnxruntime as ort

from core.crypto.secret_key import split_secret_key
from core.secret.series_search import SeriesSearch

from ipc.message_schema import (
    SECRET_BURST_BYTES_AMBE_2450,
    SECRET_RESULT_CURRENT_KEY,
    SECRET_RESULT_FULL_SEARCH,
    SECRET_RESULT_GLOBAL_CACHE,
    SECRET_RESULT_NONE,
)

BITS_PER_FRAME = 49
FRAMES_PER_BURST = 4
BURSTS_PER_BLOCK = 5
FRAMES_PER_BLOCK = FRAMES_PER_BURST * BURSTS_PER_BLOCK
INPUT_DIM = BITS_PER_FRAME * FRAMES_PER_BLOCK
LABEL_PLAIN = 0
LABEL_ENCRYPTED = 1
MAX_KEY = 32767
HYBRID_BATCH_SIZE = 512

_THUMBDV_MAP = np.array(
    [
        0, 18, 36, 1, 19, 37, 2, 20, 38,
        3, 21, 39, 4, 22, 40, 5, 23, 41,
        6, 24, 42, 7, 25, 43, 8, 26, 44,
        9, 27, 45, 10, 28, 46, 11, 29, 47,
        12, 30, 48, 13, 31, 14, 32, 15, 33,
        16, 34, 17, 35,
    ],
    dtype=np.intp,
)


@dataclass(frozen=True)
class SecretResolution:
    resolved_key: int
    result_source: int
    cache_keys: tuple[int, ...]

    @property
    def series(self):
        return split_secret_key(self.resolved_key)[0]

    @property
    def code(self):
        return split_secret_key(self.resolved_key)[1]


def _generate_all_pn_sequences() -> np.ndarray:
    states = np.arange(1, MAX_KEY + 1, dtype=np.uint32)
    all_pn = np.empty((MAX_KEY, 196), dtype=np.uint8)
    for i in range(196):
        all_pn[:, i] = (states & 1).astype(np.uint8)
        feedback = (states & 1) ^ ((states >> 1) & 1)
        states >>= 1
        states |= feedback << 14
    return all_pn


def _burst_payload_to_raw_bits(burst_payload: bytes) -> np.ndarray:
    frames = np.zeros((FRAMES_PER_BURST, BITS_PER_FRAME), dtype=np.uint8)
    for frame_index in range(FRAMES_PER_BURST):
        offset = frame_index * 7
        payload = burst_payload[offset : offset + 7]
        bits = []
        for byte_val in payload:
            for shift in range(7, -1, -1):
                bits.append((byte_val >> shift) & 1)
        frames[frame_index] = bits[:BITS_PER_FRAME]
    return frames


def _payload_to_blocks(payload: bytes, burst_count: int) -> list[np.ndarray]:
    bursts = [
        payload[index * SECRET_BURST_BYTES_AMBE_2450 : (index + 1) * SECRET_BURST_BYTES_AMBE_2450]
        for index in range(burst_count)
    ]
    raw_bursts = [_burst_payload_to_raw_bits(burst_payload) for burst_payload in bursts]

    # Take blocks tail-first: the freshest 5 bursts, then the preceding 5.
    # A short transmission often follows other traffic still sitting in the
    # rolling buffer; the live signal is at the tail, so a tail-aligned block is
    # far more likely to be a clean single-station block than a head-aligned one.
    # Result is [freshest, older] (<=2, non-overlapping); [] if <5 bursts.
    blocks = []
    end = len(raw_bursts)
    while end >= BURSTS_PER_BLOCK and len(blocks) < 2:
        blocks.append(np.vstack(raw_bursts[end - BURSTS_PER_BLOCK : end]))
        end -= BURSTS_PER_BLOCK
    return blocks


def _softmax_plain(logits: np.ndarray) -> np.ndarray:
    m = logits.max(axis=1, keepdims=True)
    e = np.exp(logits - m)
    return (e / e.sum(axis=1, keepdims=True))[:, LABEL_PLAIN]


class SecretCracker:
    def __init__(
        self,
        ffnn_model_path,
        hybrid_model_path,
        *,
        batch_size: int = 4096,
        global_cache_limit: int = 16,
        cache_verify_limit: int = 2,
    ):
        self.batch_size = batch_size
        self.global_cache_limit = global_cache_limit
        self.cache_verify_limit = cache_verify_limit

        so = ort.SessionOptions()
        # Cap threads so a search does not saturate every core and starve SDR#'s
        # real-time audio/DSP that shares this machine (half the cores, >=1).
        so.intra_op_num_threads = max(1, (os.cpu_count() or 4) // 2)
        providers = ["CPUExecutionProvider"]
        self.ffnn = ort.InferenceSession(_onnx_path(ffnn_model_path), sess_options=so, providers=providers)
        self.hybrid = ort.InferenceSession(_onnx_path(hybrid_model_path), sess_options=so, providers=providers)
        self.ffnn_in = self.ffnn.get_inputs()[0].name
        self.hybrid_in = self.hybrid.get_inputs()[0].name

        # PN bits per key already split into the 4 frames of a burst and put in
        # ThumbDV order, so a key range can be descrambled one batch at a time
        # instead of materialising every key at once (2 x 128 MB float32).
        self.pn_mapped = np.ascontiguousarray(
            _generate_all_pn_sequences().reshape(MAX_KEY, FRAMES_PER_BURST, BITS_PER_FRAME)[:, :, _THUMBDV_MAP]
        )
        self.global_cache: list[int] = []

    # ---- model helpers ----
    def _ffnn_logits(self, x: np.ndarray) -> np.ndarray:
        return self.ffnn.run(None, {self.ffnn_in: np.ascontiguousarray(x, dtype=np.float32)})[0]

    def _hybrid_logits(self, x: np.ndarray) -> np.ndarray:
        return self.hybrid.run(None, {self.hybrid_in: np.ascontiguousarray(x, dtype=np.float32)})[0]

    def resolve_key(self, current_key: int, burst_payload: bytes, burst_count: int) -> SecretResolution:
        blocks_raw = _payload_to_blocks(burst_payload, burst_count)
        return self.resolve_blocks(current_key, blocks_raw)

    def resolve_blocks(self, current_key, blocks_raw, *, recording=False):
        result = (self._series_result(blocks_raw, recording=True) if recording
                  else self._series_result(blocks_raw))
        resolved_key = result["key"]
        source = SECRET_RESULT_NONE
        if resolved_key:
            source = (SECRET_RESULT_CURRENT_KEY if resolved_key == current_key else
                      SECRET_RESULT_GLOBAL_CACHE if resolved_key in self.global_cache else
                      SECRET_RESULT_FULL_SEARCH)
            self._remember_key(resolved_key)
        return SecretResolution(resolved_key or 0, source, tuple(self.global_cache))

    def _remember_key(self, key: int) -> None:
        if key <= 0:
            return
        self.global_cache = [cached for cached in self.global_cache if cached != key]
        self.global_cache.insert(0, key)
        del self.global_cache[self.global_cache_limit :]

    def _verify_cached_candidates(self, blocks_raw, candidate_keys) -> int:
        # A stale cached key must satisfy the same all-series verdict as a new
        # key. The lightweight classifier alone can accept an incorrect series.
        result = self._series_result(blocks_raw)
        return result["key"] if result["key"] in candidate_keys else 0

    def _series_result(self, blocks_raw, *, force=False, recording=False):
        if not hasattr(self, "_series_search"):
            self._series_search = SeriesSearch(self._hybrid_logits)
        if recording:
            return self._series_search.score_recording(blocks_raw, force=force)
        return self._series_search.score(blocks_raw, force=force)

    def search_all_series(self, blocks_raw, *, force=False, recording=False):
        result = self._series_result(blocks_raw, force=force, recording=recording)
        # Manual exploration can inspect competing candidates. Automatic
        # playback/search uses only a verdict with sufficient evidence.
        self.last_series_result = result
        return [(c["key"], c["match"], c["score"]) for c in result["candidates"]
                if c["key"] != 0 or result["accepted"]]

    def check_recording_key(self, blocks_raw, key):
        if not hasattr(self, "_series_search"):
            self._series_search = SeriesSearch(self._hybrid_logits)
        self.last_series_result = self._series_search.check_recording_key(blocks_raw, key)
        return self.last_series_result

    def _score_candidate_with_ffnn(self, blocks_raw, candidate_key: int):
        plain_votes = 0
        best_margin = float("-inf")
        for block in blocks_raw:
            descrambled = self._descrambled(block, slice(candidate_key - 1, candidate_key))
            logits = self._ffnn_logits(descrambled)[0]
            if int(np.argmax(logits)) == LABEL_PLAIN:
                plain_votes += 1
            margin = float(logits[LABEL_PLAIN] - logits[LABEL_ENCRYPTED])
            best_margin = max(best_margin, margin)
        return plain_votes, best_margin

    def _full_search(self, blocks_raw) -> int:
        return self._series_result(blocks_raw)["key"] or 0

    def _standard_full_search(self, blocks_raw) -> int:
        init_x = blocks_raw[0].reshape(1, -1).astype(np.float32)
        init_logits = self._hybrid_logits(init_x)[0]
        if int(np.argmax(init_logits)) == LABEL_PLAIN:
            return 0

        candidate_mask = self.ffnn_plain_mask(blocks_raw[0])
        if len(blocks_raw) > 1:
            candidate_mask |= self.ffnn_plain_mask(blocks_raw[1])

        candidates = np.where(candidate_mask)[0]
        if len(candidates) == 0:
            return 0

        scores_stage2, probs_stage2 = self.hybrid_plain_scores(blocks_raw[0], candidates)
        survivors = np.where(scores_stage2 > 0)[0]
        if len(survivors) < 5:
            survivors = np.argsort(scores_stage2)[::-1][: min(5, len(scores_stage2))]
        if len(survivors) == 0:
            return 0

        stage2_candidates = candidates[survivors]
        stage2_scores = scores_stage2[survivors]
        stage2_probs = probs_stage2[survivors]

        if len(blocks_raw) == 1:
            best_index = int(np.argmax(stage2_scores))
            return int(stage2_candidates[best_index] + 1)

        scores_stage3, probs_stage3 = self.hybrid_plain_scores(blocks_raw[1], stage2_candidates)
        ranking = sorted(
            range(len(stage2_candidates)),
            key=lambda index: (scores_stage3[index] > 0, stage2_scores[index], stage2_probs[index], probs_stage3[index]),
            reverse=True,
        )
        if not ranking:
            return 0
        return int(stage2_candidates[ranking[0]] + 1)

    def _descrambled(self, raw_frames_block: np.ndarray, key_rows) -> np.ndarray:
        """float32 model input (n, INPUT_DIM): the block XORed with the PN of
        each key at key_rows (index key - 1)."""
        pn = self.pn_mapped[key_rows]
        bursts = raw_frames_block.reshape(BURSTS_PER_BLOCK, FRAMES_PER_BURST, BITS_PER_FRAME)
        return (bursts[np.newaxis] ^ pn[:, np.newaxis]).reshape(len(pn), -1).astype(np.float32)

    def ffnn_plain_mask(self, raw_frames_block: np.ndarray) -> np.ndarray:
        """Per key (index key - 1): does the FFNN call this block plain under it?"""
        mask = np.empty(MAX_KEY, dtype=bool)
        for start in range(0, MAX_KEY, self.batch_size):
            end = min(start + self.batch_size, MAX_KEY)
            logits = self._ffnn_logits(self._descrambled(raw_frames_block, slice(start, end)))
            mask[start:end] = np.argmax(logits, axis=1) == LABEL_PLAIN
        return mask

    def hybrid_plain_scores(self, raw_frames_block: np.ndarray, key_rows: np.ndarray):
        """Hybrid (plain - encrypted) logit margin and plain probability of the
        block descrambled with each key at key_rows."""
        if len(key_rows) == 0:
            return np.empty(0, dtype=np.float32), np.empty(0, dtype=np.float32)
        parts = []
        for start in range(0, len(key_rows), HYBRID_BATCH_SIZE):
            rows = key_rows[start : start + HYBRID_BATCH_SIZE]
            parts.append(self._hybrid_logits(self._descrambled(raw_frames_block, rows)))
        logits = np.concatenate(parts, axis=0)
        probs = _softmax_plain(logits)
        scores = (logits[:, LABEL_PLAIN] - logits[:, LABEL_ENCRYPTED]).astype(np.float32)
        return scores, probs


def _onnx_path(model_path) -> str:
    # Accept either the .safetensors path (swap suffix) or the .onnx path.
    p = Path(model_path)
    return str(p if p.suffix == ".onnx" else p.with_suffix(".onnx"))
