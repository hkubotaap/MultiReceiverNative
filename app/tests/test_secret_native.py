# SPDX-License-Identifier: MIT; see ../core/crypto/native/LICENSE.
"""Independent numerical checks of the C engine, without a vendor oracle."""
import ctypes as ct
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

from core.crypto import native_secret as native
from core.crypto.pn_sequence import MASKS, OFFSETS, generate_pn_sequence_196
from core.crypto.secret_voice import THUMBDV_MAP, descramble_burst
from core.secret.linear_search import SeriesSolver


def raw_rank(session):
    candidates, counts = (native.Candidate * 5)(), native.Counts()
    series = -1 if session.solver.series is None else session.solver.series
    native.check(session._lib.t98_secret_rank(session._pointer(), series, candidates, ct.byref(counts)))
    return [(c.series, c.code, c.correlation) for c in candidates[:counts.candidate_count]]


@pytest.mark.parametrize("series", [0, 1, 10, 15])
def test_rank_matches_direct_numpy_scoring_of_every_state(series):
    # The reference generates every PN state then decrypts/counts transitions
    # directly. It uses neither Gray order nor weighted lookup tables.
    states = np.arange(32768, dtype=np.uint32)
    pn = np.empty((32768, 196), dtype=np.uint8)
    for index in range(196):
        pn[:, index] = states & 1
        feedback = np.zeros(32768, dtype=np.uint32)
        for bit in range(15):
            if MASKS[series] & (1 << bit):
                feedback ^= (states >> bit) & 1
        states = (states >> 1) | (feedback << 14)
    masks = pn.reshape(-1, 4, 49)[:, :, THUMBDV_MAP]
    rng = np.random.default_rng(125)
    groups = [rng.integers(0, 2, (3, 4, 49), dtype=np.uint8),
              rng.integers(0, 2, (2, 4, 49), dtype=np.uint8)]
    flags = [np.ones((3, 4), dtype=np.uint8), np.ones((2, 4), dtype=np.uint8)]
    flags[0][0, 3] = flags[0][2, 1] = flags[1][1, 0] = 0
    correlations = np.zeros(32768, dtype=np.int64)
    pairs = 0
    with SeriesSolver(series).new_session() as session:
        for group, valid in zip(groups, flags):
            session.boundary()
            session.add(group, valid)
            clear = (group[None] ^ masks[:, None]).reshape(32768, -1, 49)
            good = valid.ravel()
            for index in range(1, len(good)):
                if good[index] and good[index-1]:
                    same = np.count_nonzero(clear[:, index] == clear[:, index-1], axis=1)
                    correlations += 2 * same - 49
                    pairs += 1
        codes = np.arange(32768, dtype=np.int64)
        codes[1:] = (codes[1:] - OFFSETS[series] - 1) % 32767 + 1
        order = np.lexsort((codes, -correlations))[:5]
        assert raw_rank(session) == [(series, int(codes[i]), int(correlations[i])) for i in order]
        result = session.snapshot()
        assert result["transition_pairs"] == pairs
        assert result["bursts"] == 5


@pytest.mark.parametrize("series", range(16))
def test_c_xor_matches_bitwise_reference_and_discards_padding(series):
    rng = np.random.default_rng(series)
    frames = [rng.bytes(7) for _ in range(4)]
    pn = generate_pn_sequence_196(12345, series=series)
    expected = []
    for phase, frame in enumerate(frames):
        value = int.from_bytes(frame, "big") >> 7
        key = 0
        for index in THUMBDV_MAP:
            key = 2 * key + pn[phase*49 + index]
        expected.append(((value ^ key) << 7).to_bytes(7, "big"))
    assert descramble_burst(frames, pn) == expected
    assert descramble_burst(expected, pn) == [f[:6] + bytes([f[6] & 128]) for f in frames]
    inplace = (ct.c_uint8 * 28).from_buffer_copy(b"".join(frames))
    sequence = (ct.c_uint8 * 196)(*pn)
    native.check(native.library().t98_secret_xor(inplace, sequence, inplace))
    assert bytes(inplace) == b"".join(expected)


def test_c_rejects_invalid_input_atomically_and_reset_clears_counts():
    with SeriesSolver().new_session() as session:
        good = np.zeros((2, 4, 49), dtype=np.uint8)
        session.add(good)
        before = session.snapshot()
        assert before["transition_pairs"] == 7
        bad = (ct.c_uint8 * 196)()
        bad[195] = 2
        assert session._lib.t98_secret_add(session._pointer(), bad, 1, None) == -1
        assert session.snapshot() == before
        session.boundary()
        session.add(good[:1], [[0, 1, 0, 1]])
        assert session.snapshot()["transition_pairs"] == 7
        session.add(good[:1])
        assert session.snapshot()["transition_pairs"] == 11
        session.reset()
        empty = session.snapshot()
        assert empty["bursts"] == empty["transition_pairs"] == 0
        assert empty["key"] is None and not empty["candidates"]
    with pytest.raises(RuntimeError, match="closed"):
        session.snapshot()


def test_plaintext_is_a_single_candidate_across_all_series():
    result = SeriesSolver().assess(np.zeros((4, 4, 49), dtype=np.uint8))
    assert result["key"] == result["series"] == 0
    assert sum(c["key"] == 0 for c in result["candidates"]) == 1


def test_distinct_contexts_can_search_in_parallel():
    rng = np.random.default_rng(4)
    inputs = [rng.integers(0, 2, (5, 4, 49), dtype=np.uint8) for _ in range(3)]
    serial = [SeriesSolver().assess(data) for data in inputs]
    with ThreadPoolExecutor(max_workers=3) as pool:
        parallel = list(pool.map(lambda data: SeriesSolver().assess(data), inputs))
    assert parallel == serial


@pytest.mark.parametrize("value", [-1, 16, True, 1.5])
def test_invalid_series_is_rejected_before_ctypes_conversion(value):
    with pytest.raises(ValueError):
        SeriesSolver(value)


@pytest.mark.parametrize("threshold,margin", [(0, 20), (float("nan"), 0), (40, -1), (40, float("inf"))])
def test_invalid_thresholds_are_rejected(threshold, margin):
    with pytest.raises(ValueError):
        SeriesSolver().new_session(threshold, margin)


def test_invalid_shapes_and_nonbinary_values_do_not_reach_native_memory():
    with SeriesSolver().new_session() as session:
        for data in [np.zeros((4, 48)), np.full((1, 4, 49), 2), np.full((1, 4, 49), np.nan)]:
            with pytest.raises(ValueError):
                session.add(data)
        with pytest.raises(ValueError):
            session.add(np.zeros((1, 4, 49)), [[1, 1, 2, 1]])
        assert session.snapshot()["bursts"] == 0
    with pytest.raises(ValueError):
        descramble_burst([bytes(7)] * 3, [0] * 196)
    with pytest.raises(ValueError):
        descramble_burst([bytes(7)] * 4, [2] * 196)


def test_missing_library_reports_build_command(monkeypatch):
    def missing(*args):
        raise OSError("missing")
    monkeypatch.setattr(native.ct, "CDLL", missing)
    with pytest.raises(RuntimeError, match="tools/build_secret.py"):
        native.library.__wrapped__()


def test_shipped_binary_matches_source_manifest():
    folder = Path(native.__file__).with_name("native")
    manifest = json.loads((folder / "t98_secret.build.json").read_text())
    for name, expected in manifest["sources_sha256"].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == expected
    binary = folder / ("t98_secret.dll" if native.os.name == "nt" else "libt98_secret.so")
    assert hashlib.sha256(binary.read_bytes()).hexdigest() == manifest["dll_sha256"]
    assert native.library().t98_secret_abi() == manifest["abi"] == 1


def test_external_solver_imports_are_not_required_in_a_fresh_process():
    source = """
import importlib.abc
import sys
class BlockExternalSolver(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if 'std_t98_cracker' in fullname:
            raise RuntimeError('External solver dependency remains: ' + fullname)
sys.meta_path.insert(0, BlockExternalSolver())
import numpy as np
from core.secret.linear_search import SeriesSolver
from core.secret import series_search, recording_search, onnx_cracker
result = SeriesSolver().assess(np.zeros((4, 4, 49), dtype=np.uint8))
assert result['key'] == result['series'] == 0
"""
    result = subprocess.run([sys.executable, "-c", source],
                            cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
