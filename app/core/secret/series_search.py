# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Linear shortlist across all 16 series, verified with the existing hybrid.

The independent C engine exhaustively scans states using weighted Hamming
tables. Search operates on complete 5-burst blocks; constraints never cross blocks from
different recordings. Two blocks and a hybrid margin of 6 are needed to adopt
a key automatically. Candidate scores are logits, not probabilities.

Library replay explicitly opts into score_recording: four-burst minimum,
using linear-only evidence when two complete model blocks are unavailable.
"""
import math

import numpy as np

from core.crypto.pn_sequence import generate_pn_sequence_196
from core.crypto.secret_key import pack_secret_key, split_secret_key
from core.crypto.secret_voice import THUMBDV_MAP
from core.secret.linear_search import DEFAULT_MARGIN, DEFAULT_THRESHOLD, SeriesSolver, _evidence


class SeriesSearch:
    def __init__(self, hybrid_logits):
        self.solver = SeriesSolver()
        self.hybrid_logits = hybrid_logits

    def check_recording_key(self, blocks, key):
        """Check a registered key before blind search, using at most four blocks.

        Require strong temporal evidence and the normal hybrid margin/vote
        floor. Short recordings fall through to blind search, which compares
        competing linear keys. Never join transitions between blocks.
        """
        series, _code = split_secret_key(key)
        blocks = blocks[:4]
        rejected = dict(key=None, candidates=[], accepted=False, verification="registered")
        if (not key or len(blocks) < 2
                or any(np.asarray(block).shape != (20, 49) for block in blocks)):
            return rejected
        mask = np.asarray(generate_pn_sequence_196(key), dtype=np.uint8).reshape(4, 49)[:, THUMBDV_MAP]
        clear = [(np.asarray(block, dtype=np.uint8).reshape(5, 4, 49) ^ mask).reshape(20, 49)
                 for block in blocks]
        same = sum(int(np.count_nonzero(group[1:] == group[:-1])) for group in clear)
        total = len(clear) * 19 * 49
        # Without a measured lead over unknown runners, demand the normal
        # evidence floor plus the entire lead. Weaker matches need blind search.
        evidence = _evidence(2 * same - total, total)
        if evidence < DEFAULT_THRESHOLD + DEFAULT_MARGIN:
            return rejected
        inputs = np.stack(clear).reshape(len(clear), 980).astype(np.float32)
        logits = self.hybrid_logits(inputs)
        if not np.isfinite(logits).all():
            raise RuntimeError("Hybrid produced non-finite logits")
        values = logits[:, 0] - logits[:, 1]
        if not np.isfinite(values).all():
            raise RuntimeError("Hybrid produced non-finite logits")
        score = float(np.mean(values))
        positives = int(np.count_nonzero(values > 0))
        accepted = score >= 6.0 and positives >= max(2, math.ceil(2 * len(clear) / 3))
        candidate = dict(key=key, series=series, score=score, positive_blocks=positives,
                         match=positives / len(clear))
        return dict(key=key if accepted else None, candidates=[candidate], accepted=accepted,
                    verification="registered", evidence=evidence)

    def score_recording(self, blocks, *, force=False):
        """Library replay only: accept short runs without padding/repetition.

        Keep the existing hybrid verdict when two five-burst blocks exist.
        Otherwise the linear solver's own defaults (40 evidence / 20 lead)
        decide, with at least one run of four consecutive FEC-valid bursts
        required. Shorter runs contribute their own temporal evidence without
        inventing transitions across a failed burst or recording boundary.
        """
        if len(blocks) >= 2 and all(np.asarray(b).shape == (20, 49) for b in blocks):
            return self.score(blocks, force=force)
        groups = [np.asarray(b, dtype=np.uint8).reshape(-1, 4, 49) for b in blocks]
        if (not groups or any(not len(group) for group in groups)
                or not any(len(group) >= 4 for group in groups)):
            return dict(key=None, candidates=[], linear=None, accepted=False)
        session = self.solver.new_session()
        for group in groups:
            session.previous = None
            for burst in group:
                session._add(burst)
        linear = session.snapshot()
        ranking = []
        for candidate in linear["candidates"]:
            if candidate["score"] < session.threshold or (force and candidate["key"] == 0):
                continue
            key = pack_secret_key(candidate["series"], candidate["key"])
            mask = np.asarray(generate_pn_sequence_196(key), dtype=np.uint8).reshape(4, 49)[:, THUMBDV_MAP]
            same, total = 0, 0
            for group in groups:
                clear = (group ^ mask).reshape(-1, 49)
                same += int(np.count_nonzero(clear[1:] == clear[:-1]))
                total += (len(clear) - 1) * 49
            ranking.append(dict(key=key, series=candidate["series"], score=candidate["score"],
                                match=same / total))
        accepted = linear["key"] is not None and not (force and linear["key"] == 0)
        key = pack_secret_key(linear["series"], linear["key"]) if accepted else None
        return dict(key=key, candidates=ranking, linear=linear, accepted=accepted,
                    verification="linear")

    def score(self, blocks, *, force=False, threshold=20.0, margin=6.0):
        session = self.solver.new_session(threshold, 0)
        for block in blocks:
            # Blocks may be tail-first or belong to separate PTTs. Do not
            # invent a temporal transition across their boundary.
            session.previous = None
            for burst in np.asarray(block, dtype=np.uint8).reshape(5, 4, 49):
                session._add(burst)
        linear = session.snapshot()
        shortlist = [c for c in linear["candidates"] if c["score"] >= threshold
                     and (not force or c["key"] != 0)]
        ranking = []
        if shortlist and len(blocks) >= 2:
            keys = [pack_secret_key(c["series"], c["key"]) for c in shortlist]
            masks = np.stack([np.asarray(generate_pn_sequence_196(k), dtype=np.uint8)
                              .reshape(4, 49)[:, THUMBDV_MAP] for k in keys])
            scores = []
            for block in blocks:
                inputs = (np.asarray(block, dtype=np.uint8).reshape(1, 5, 4, 49)
                          ^ masks[:, None]).reshape(len(keys), 980).astype(np.float32)
                logits = self.hybrid_logits(inputs)
                values = logits[:, 0] - logits[:, 1]
                if not np.isfinite(values).all():
                    raise RuntimeError("Hybrid produced non-finite logits")
                scores.append(values)
            scores = np.stack(scores, axis=1)
            for key, candidate, values in zip(keys, shortlist, scores):
                ranking.append(dict(key=key, series=candidate["series"],
                                    score=float(np.mean(values)),
                                    positive_blocks=int(np.count_nonzero(values > 0)),
                                    match=float(np.mean(values > 0))))
            ranking.sort(key=lambda c: (-c["score"], c["key"]))
        top = ranking[0] if ranking else None
        runner = max(0.0, ranking[1]["score"]) if len(ranking) > 1 else 0.0
        accepted = bool(top and top["score"] > 0 and top["score"] - runner >= margin
                        and top["positive_blocks"] >= max(2, math.ceil(2 * len(blocks) / 3)))
        return dict(key=top["key"] if accepted else None,
                    candidates=ranking, linear=linear, accepted=accepted)
