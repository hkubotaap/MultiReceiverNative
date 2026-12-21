# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Bounded library lookup: registered key, local evidence, nearby recordings."""
from dataclasses import dataclass, field
from time import perf_counter

import numpy as np

from core.crypto.pn_sequence import generate_pn_sequence_196
from core.crypto.secret_key import pack_secret_key
from core.crypto.secret_voice import THUMBDV_MAP
from core.secret.recording_evidence import checkpoint
from core.secret.linear_search import _evidence


class VerifiedCandidate(tuple):
    def __new__(cls, key, match, score, speech, pairs=0):
        result = super().__new__(cls, (key, match, score, speech))
        result.pairs = pairs
        return result


def insufficient_speech(candidate):
    return candidate[3] is None or getattr(candidate, "pairs", 10) < 10


@dataclass(frozen=True)
class SearchProgress:
    phase: str
    message: str
    done: int | None = None
    total: int | None = None
    elapsed: float = 0.


@dataclass
class SearchOutcome:
    candidates: list = field(default_factory=list)
    key: int | None = None
    play: bool = False
    checked: bool = False
    blocks: int = 0
    sources: list = field(default_factory=list)
    reason: str = ""
    metrics: dict = field(default_factory=dict)
    timings: list = field(default_factory=list)


def supports_key(evidence, key, hybrid_logits=None):
    """Validate an already discovered key using independent received runs.

    This cannot discover/adopt a key by itself. Speech verification is also
    required. It permits verification of fragmented target audio without
    inventing missing frames or temporal transitions.
    """
    mask = np.asarray(generate_pn_sequence_196(key), dtype=np.uint8).reshape(4, 49)[:, THUMBDV_MAP]
    same = total = 0
    windows = []
    for run in evidence.runs():
        clear = (run.bits ^ mask).reshape(-1, 49)
        same += int(np.count_nonzero(clear[1:] == clear[:-1]))
        total += max(0, len(clear) - 1) * 49
        if len(clear) >= 20 and len(windows) < 4:
            windows.append(clear[-20:].reshape(980))
    if total < 10 * 49:
        return False
    score = _evidence(2 * same - total, total)
    if score >= 40.:
        return True
    # A key already established in another recording can be checked against
    # one genuine model window here. Discovery still requires two windows (or
    # the stricter short-run verdict), and independent speech is also required.
    if score < 20. or not windows or not callable(hybrid_logits):
        return False
    logits = hybrid_logits(np.stack(windows).astype(np.float32))
    if not np.isfinite(logits).all():
        raise RuntimeError("Hybrid produced non-finite logits")
    margins = logits[:, 0] - logits[:, 1]
    if not np.isfinite(margins).all():
        raise RuntimeError("Hybrid produced non-finite margins")
    return bool(np.mean(margins) >= 6. and np.count_nonzero(margins > 0) * 3 >= 2 * len(margins))


class RecordingSearch:
    MAX_SOURCES = 8
    POOL_SECONDS = 2.
    MAX_LOCAL_BURSTS = 256
    MAX_TARGET_VERIFY_BURSTS = 1024

    def __init__(self, cracker, verify, *, progress=None, cancelled=None, clock=perf_counter):
        self.cracker, self.verify = cracker, verify
        self.progress, self.cancelled, self.clock = progress, cancelled, clock
        self.started = clock()
        self.timings = []
        self._verified = {}

    def report(self, phase, message, done=None, total=None):
        checkpoint(self.cancelled)
        elapsed = self.clock() - self.started
        self.timings.append(dict(phase=phase, elapsed_ms=round(elapsed * 1000, 3)))
        if self.progress:
            self.progress(SearchProgress(phase, message, done, total, elapsed))

    def scan(self, evidence, count=64, *, source_number=None):
        phase = "pool_quality" if source_number is not None else "quality"
        message = (f"補完録音{source_number}の正常音声を確認中（80msバースト）" if source_number is not None
                   else "必要な正常音声と途中欠落を確認中（80msバースト）")
        self.report(phase, message,
                    evidence.metrics()["scanned"], len(evidence.frames))
        evidence.scan(count, cancelled=self.cancelled,
                      progress=lambda done, total: self.report(phase, message, done, total))

    def search(self, blocks, force=False):
        checkpoint(self.cancelled)
        if not blocks:
            return [], dict(accepted=False, key=None)
        candidates = self.cracker.search_all_series(blocks, force=force, recording=True)
        checkpoint(self.cancelled)
        return candidates, self.cracker.last_series_result

    def check_speech(self, target, candidate):
        frames = target.verification_frames()
        identity = candidate[0], tuple(frames), tuple(sorted(frames.boundaries))
        if identity not in self._verified:
            self.report("verify", "候補の鍵を選択した録音で音声検証中…")
            checkpoint(self.cancelled)
            checked = self.verify(frames, [candidate])
            checkpoint(self.cancelled)
            self._verified[identity] = checked[0] if checked else (*candidate, None)
        checked = self._verified[identity]
        pairs = getattr(checked, "pairs", 10 if checked[3] is not None else 0)
        self.report("verify", f"音声検証：有声比較対{pairs}対（最低10対）")
        return checked, checked[3] is not None and checked[3] >= .45 and pairs >= 10

    def run(self, target, *, preferred_key=0, force=False, autoplay=True, manual_pool=False,
            pool_sources=None, user_code=None):
        outcome = SearchOutcome()
        self.scan(target)
        tried = set()
        latest_result = dict(accepted=False, key=None)
        local_confirmed = None

        def finish(key=None, reason="", checked=None, sources=()):
            outcome.key = key
            outcome.play = bool(autoplay and key is not None)
            outcome.reason, outcome.metrics = reason, target.metrics()
            outcome.sources = list(sources)
            if checked is not None:
                outcome.candidates = [checked] + [c for c in outcome.candidates if c[0] != checked[0]]
                outcome.checked = True
            voice = next((c for c in outcome.candidates if c[3] is not None),
                         outcome.candidates[0] if outcome.candidates else None)
            if voice is not None:
                outcome.metrics.update(speech_score=voice[3],
                                       speech_pairs=getattr(voice, "pairs", 10 if voice[3] is not None else 0))
            self.report("ready" if key is not None else "held", reason)
            outcome.timings = list(self.timings)
            return outcome

        blocks = target.blocks(4)
        if preferred_key and blocks and not force and not manual_pool:
            self.report("registered", "登録済みの鍵を正常な音声区間で確認中…", 0, min(4, len(blocks)))
            result = self.cracker.check_recording_key(blocks, preferred_key)
            checkpoint(self.cancelled)
            if result["accepted"]:
                candidate = result["candidates"][0]
                checked, good = self.check_speech(target, (candidate["key"], candidate["match"], candidate["score"]))
                if good:
                    outcome.blocks = min(4, len(blocks))
                    return finish(preferred_key, "登録済みの鍵と音声を確認。先頭から再生します。", checked)
            self.report("route", "登録済みの鍵は適合・証拠が不十分。通常秘話・拡張秘話を確認します。")

        # Grow the inspected part only when existing evidence cannot decide.
        while True:
            for limit in (2, 4, 8):
                blocks = target.blocks(limit)
                signature = target.metrics()["scanned"], tuple(b.shape for b in blocks)
                if not blocks or signature in tried:
                    continue
                tried.add(signature)
                outcome.blocks = len(blocks)
                self.report("local", "この録音の正常区間で通常秘話・拡張秘話を探索中…",
                            len(blocks), max(limit, len(blocks)))
                candidates, latest_result = self.search(blocks, force)
                outcome.candidates = [(*c, None) for c in candidates]
                if latest_result.get("accepted") and latest_result.get("key") is not None:
                    key = latest_result["key"]
                    if key == 0 and not manual_pool:
                        return finish(0, "正常区間で平文を確認。再生します。")
                    candidate = next((c for c in candidates if c[0] == key), None)
                    if candidate:
                        checked, good = self.check_speech(target, candidate)
                        outcome.candidates = [checked] + [(*c, None) for c in candidates if c[0] != key]
                        outcome.checked = True
                        if good and not manual_pool:
                            return finish(key, "鍵と選択した録音の音声を確認。先頭から再生します。", checked)
                        if good:
                            local_confirmed = key, checked
                if manual_pool:
                    break
            metrics = target.metrics()
            if (target.complete or metrics["scanned"] >= self.MAX_LOCAL_BURSTS or manual_pool
                    or self.clock() - self.started > .4):
                break
            self.scan(target)

        metrics = target.metrics()
        loss = "不明" if metrics["loss_pct"] is None else f"{metrics['loss_pct']:.1f}%"
        reason = (f"確認{metrics['scanned']}/{metrics['total']}バースト中、正常音声{metrics['good_bursts80']}・最長{metrics['longest_run80']}連続"
                  f"／欠落{loss}。同じCH＋UCの録音を確認します。")
        self.report("route", reason)
        if type(user_code) is not int or not 0 <= user_code <= 511:
            return finish(reason="UCが不明のため同じCH＋UCの自動補完を行えません。候補は手動で試聴できます。")
        if pool_sources is None:
            return finish(reason="単体の証拠が不足し、補完録音を取得できません。")

        deadline = self.clock() + self.POOL_SECONDS
        groups, discovered, seen_sources, confirmations = {}, set(), [], {}
        # The provider validates files only as requested, never preloads a pool.
        checkpoint(self.cancelled)
        sources = iter(pool_sources())
        for number in range(1, self.MAX_SOURCES + 1):
            checkpoint(self.cancelled)
            if self.clock() >= deadline:
                break
            try:
                source = next(sources)
            except StopIteration:
                break
            checkpoint(self.cancelled)
            seen_sources.append(source.path)
            self.report("pool", f"近い時刻の補完録音を確認中（上限{self.MAX_SOURCES}件）", number, self.MAX_SOURCES)
            self.scan(source, source_number=number)
            source_blocks = source.blocks(8)
            candidates, result = self.search(source_blocks, force)
            key = result.get("key") if result.get("accepted") else None
            # Weak short calls may add evidence only to the same independently
            # suggested key, keeping both recording and temporal boundaries.
            linear = result.get("linear") or {}
            suggested = (pack_secret_key(linear["candidate_series"], linear["candidate"])
                         if linear.get("candidate") is not None else None)
            group_key = key if key is not None else suggested
            if group_key is not None and source_blocks:
                combined = groups.setdefault(group_key, [])
                combined.extend(source_blocks)
                if key is None and len(combined) > len(source_blocks):
                    candidates, result = self.search(combined[:8], force)
                    key = result.get("key") if result.get("accepted") else None
            if key is not None:
                discovered.add(key)
                confirmations[key] = confirmations.get(key, 0) + 1
            if key is None or key == 0:
                continue
            candidate = next((c for c in candidates if c[0] == key), None)
            if candidate is None:
                continue
            checked, good = self.check_speech(target, candidate)
            while (insufficient_speech(checked) and not target.complete and self.clock() < deadline
                   and target.metrics()["scanned"] < self.MAX_TARGET_VERIFY_BURSTS):
                # More target audio can resolve a lack of voice pairs; more
                # copies of the same key from other calls cannot create them.
                self.scan(target)
                checked, good = self.check_speech(target, candidate)
            outcome.candidates = [checked] + [c for c in outcome.candidates if c[0] != key]
            outcome.checked = True
            outcome.blocks = max(outcome.blocks, len(source_blocks))
            if good and supports_key(target, key, getattr(self.cracker, "_hybrid_logits", None)):
                return finish(key, f"補完{number}件と選択した録音の音声で鍵を確認。先頭から再生します。",
                              checked, seen_sources)
            if insufficient_speech(checked) and target.complete and confirmations[key] >= 2:
                break

        if len(discovered) > 1:
            reason = "同じCH＋UCで異なる鍵の候補が競合しています。自動再生を保留しました。"
        elif local_confirmed is not None:
            key, checked = local_confirmed
            return finish(key, "選択した録音では鍵と音声を確認済みです。候補から試聴できます。", checked, seen_sources)
        elif discovered:
            if outcome.candidates and not insufficient_speech(outcome.candidates[0]):
                reason = ("補完録音では鍵候補を確認。元録音の音声検証が低スコアのため、自動再生を保留しました。"
                          if outcome.candidates[0][3] < .45 else
                          "補完録音では鍵候補を確認。元録音で鍵の適合を確認できず、自動再生を保留しました。")
            else:
                reason = "補完録音では鍵候補を確認。元録音は有声比較対が不足し、自動再生を保留しました。"
        elif not seen_sources:
            reason = "単体の証拠が不足し、同じCH＋UCの補完録音がありません。"
        else:
            reason = f"補完{len(seen_sources)}件を確認しましたが鍵を確定できません。候補は手動で試聴できます。"
        return finish(reason=reason, sources=seen_sources)
