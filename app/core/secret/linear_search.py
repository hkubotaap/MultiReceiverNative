# SPDX-License-Identifier: MIT; see ../crypto/native/LICENSE.
"""Application adapter for the C exhaustive temporal-agreement search.

Only input validation and result presentation live here; PN generation,
accumulation, candidate search and evidence calculation execute in C.
"""
import ctypes as ct
import math
import weakref

import numpy as np

from core.crypto.native_secret import Candidate, Counts, check, library

DEFAULT_THRESHOLD = 40.0
DEFAULT_MARGIN = 20.0


def _evidence(score, count):
    return library().t98_secret_evidence(int(score), int(count))


class SeriesSolver:
    def __init__(self, series=None):
        if series is not None and (type(series) is not int or not 0 <= series <= 15):
            raise ValueError("series must be None or 0..15")
        self.series = series

    def new_session(self, threshold=DEFAULT_THRESHOLD, margin=DEFAULT_MARGIN):
        return SeriesSession(self, threshold, margin)

    def assess(self, frames, valid=None, threshold=DEFAULT_THRESHOLD, margin=DEFAULT_MARGIN):
        with self.new_session(threshold, margin) as session:
            session.add(frames, valid)
            return session.snapshot()


class SeriesSession:
    def __init__(self, solver, threshold, margin):
        if not math.isfinite(threshold) or threshold <= 0 or not math.isfinite(margin) or margin < 0:
            raise ValueError("threshold must be finite and positive; margin finite and nonnegative")
        self.solver, self.threshold, self.margin = solver, threshold, margin
        self._lib = library()
        self._context = self._lib.t98_secret_create()
        if not self._context:
            raise MemoryError("Cannot allocate privacy search context")
        self._release = weakref.finalize(self, self._lib.t98_secret_destroy, self._context)

    def _pointer(self):
        if not self._release.alive:
            raise RuntimeError("Privacy search session is closed")
        return self._context

    def close(self):
        self._release()

    def __enter__(self):
        self._pointer()
        return self

    def __exit__(self, *exc):
        self.close()

    def reset(self):
        check(self._lib.t98_secret_reset(self._pointer()))

    def boundary(self):
        check(self._lib.t98_secret_boundary(self._pointer()))

    @property
    def previous(self):
        raise AttributeError("Frame history is held by C; use boundary() to break continuity")

    @previous.setter
    def previous(self, value):
        # Compatibility with the application and diagnostic session interface.
        if value is not None:
            raise ValueError("Only a continuity reset is supported")
        self.boundary()

    def add(self, bursts, valid=None):
        data = np.asarray(bursts)
        if data.size == 0 and data.ndim == 1:
            data = data.reshape(0, 4, 49)
        if (data.ndim != 3 or data.shape[1:] != (4, 49)
                or np.any((data != 0) & (data != 1))):
            raise ValueError("Expected binary (N, 4, 49) bursts")
        if len(data) > 0xffffffff:
            raise OverflowError("Too many bursts")
        flags = None
        if valid is not None:
            flags = np.asarray(valid)
            if flags.shape != (len(data), 4) or np.any((flags != 0) & (flags != 1)):
                raise ValueError("Expected four binary FEC flags per burst")
            flags = np.ascontiguousarray(flags, dtype=np.uint8)
        data = np.ascontiguousarray(data, dtype=np.uint8)
        byte_p = ct.POINTER(ct.c_uint8)
        check(self._lib.t98_secret_add(self._pointer(), data.ctypes.data_as(byte_p), len(data),
                                      None if flags is None else flags.ctypes.data_as(byte_p)))

    def _add(self, burst, valid=None):
        burst = np.asarray(burst)
        if burst.shape != (4, 49):
            raise ValueError("Expected one binary (4, 49) burst")
        flags = None if valid is None else np.asarray(valid)
        if flags is not None and flags.shape != (4,):
            raise ValueError("Expected four FEC flags")
        self.add(burst[None], None if flags is None else flags[None])

    def push(self, burst, valid=None):
        self._add(burst, valid)
        return self.snapshot()

    def snapshot(self):
        output, counts = (Candidate * 5)(), Counts()
        series = -1 if self.solver.series is None else self.solver.series
        check(self._lib.t98_secret_rank(self._pointer(), series, output, ct.byref(counts)))
        candidates = [dict(series=c.series, key=c.code, score=c.evidence)
                      for c in output[:counts.candidate_count]]
        top = candidates[0] if candidates else None
        gap = top["score"] - (candidates[1]["score"] if len(candidates) > 1 else 0) if top else 0.0
        accepted = bool(top and top["score"] >= self.threshold and gap >= self.margin)
        return dict(key=top["key"] if accepted else None,
                    series=top["series"] if accepted else None,
                    candidate=top["key"] if top else None,
                    candidate_series=top["series"] if top else None,
                    score=top["score"] if top else 0.0, margin=gap,
                    threshold=self.threshold, required_margin=self.margin,
                    bursts=counts.bursts, traffic_seconds=counts.bursts * .08,
                    transition_pairs=counts.transition_pairs, candidates=candidates)
