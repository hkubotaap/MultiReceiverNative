# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Stage 1: empirical candidate correction and invertible model coordinates."""
import numpy as np

from dual_code_structure import affine_kernel
from linear_constraints import syndrome
from ordered_fec import OrderedCandidateDecoder
from .contracts import FrameBatch


class AffineCoordinates:
    """An arbitrary systematic coordinate chart, never a vendor source bitmap."""
    def __init__(self, matrix, expected):
        self.matrix = np.asarray(matrix)
        self.expected = np.asarray(expected)
        generator, self.origin = affine_kernel(self.matrix, self.expected)
        h = self.matrix.astype(np.uint8, copy=True)
        pivots, row = [], 0
        for col in range(h.shape[1]):
            candidates = np.flatnonzero(h[row:, col])
            if not len(candidates):
                continue
            other = row + int(candidates[0])
            h[[row, other]] = h[[other, row]]
            mask = h[:, col].astype(bool)
            mask[row] = False
            h[mask] ^= h[row]
            pivots.append(col)
            row += 1
            if row == len(h):
                break
        free = [i for i in range(h.shape[1]) if i not in set(pivots)]
        self.covered = self.matrix.any(axis=0)
        positions = [p for p in free if self.covered[p]] + [p for p in free if not self.covered[p]]
        lookup = {p: i for i, p in enumerate(free)}
        self.positions = np.asarray(positions, int)
        self.generator = generator[[lookup[p] for p in positions]]
        self.protected_count = sum(bool(self.covered[p]) for p in positions)

    def extract(self, payloads):
        return np.unpackbits(payloads, axis=1)[:, self.positions]

    def reconstruct(self, coordinates):
        values = np.asarray(coordinates)
        if values.ndim != 2 or values.shape[1] != len(self.positions) or not np.isin(values, [0, 1]).all():
            raise ValueError("Invalid empirical coordinates")
        bits = ((values.astype(np.uint8) @ self.generator) & 1) ^ self.origin
        return np.packbits(bits, axis=1)

    def inventory(self, associations):
        result = []
        for index, position in enumerate(self.positions):
            result.append({"coordinate": index, "physical_position": int(position),
                           "empirically_covered": bool(self.covered[position]),
                           "category": "unknown", "direct_candidate_associations": associations.get(int(position), []),
                           "vendor_information_bit_identified": False})
        return result


class EmpiricalFrameDecoder:
    def __init__(self, matrix, expected, mode="soft_candidates", matrix_sha256=None):
        if mode not in ("check_only", "soft_candidates"):
            raise ValueError("Unknown frame decoder mode")
        self.coordinate_map = AffineCoordinates(matrix, expected)
        self.mode = mode
        self.candidate = OrderedCandidateDecoder(matrix, expected)
        self.matrix_sha256 = matrix_sha256

    def decode(self, payloads, packet_seconds, *, soft_values=None, control_ok=None, agreement=None):
        data = np.asarray(payloads)
        times = np.asarray(packet_seconds, float)
        if (data.dtype != np.uint8 or data.ndim != 2 or data.shape[1] != 36 or times.shape != (len(data),)
                or not np.isfinite(times).all() or np.any(np.diff(times) < .079)):
            raise ValueError("Expected distinct ordered 80-ms packets and finite timestamps")
        masks = []
        for mask in (control_ok, agreement):
            if mask is None:
                masks.append(None)
            else:
                mask = np.asarray(mask, bool)
                if mask.shape != times.shape:
                    raise ValueError("Quality mask length differs from packet count")
                masks.append(mask)
        control_ok, agreement = masks
        output = data.copy()
        statuses = np.zeros(len(data), np.uint8)
        reports = [{"status": "check_only_no_correction"} for _ in data]
        used_soft = self.mode == "soft_candidates" and soft_values is not None
        if used_soft:
            output, statuses, reports = self.candidate.decode(data, soft_values)
        valid = ~syndrome(output, self.candidate.matrix, self.candidate.expected).any(axis=1)
        reasons = []
        for i in range(len(data)):
            failed = []
            if not valid[i] or statuses[i] >= 2:
                failed.append("empirical_candidate_rejected")
            if control_ok is None:
                failed.append("control_not_checked")
            elif not control_ok[i]:
                failed.append("control_error")
            if agreement is not None and not agreement[i]:
                failed.append("cross_demod_disagreement")
            reasons.append("|".join(failed) if failed else ("empirical_soft_candidate" if statuses[i] == 1 else "empirical_syndrome_zero"))
            valid[i] &= not failed
        coordinates = self.coordinate_map.extract(output)
        if not np.array_equal(self.coordinate_map.reconstruct(coordinates[valid]), output[valid]):
            raise AssertionError("Accepted coordinate round trip changed coded data")
        return FrameBatch(output, data.copy(), times, valid, reasons, coordinates, self.coordinate_map.positions.copy(),
                          self.coordinate_map.protected_count, reports,
                          {"matrix_sha256": self.matrix_sha256, "soft_candidate_search_used": used_soft,
                           "soft_metric_is_calibrated_llr": False, "globally_optimal_soft_search": False,
                           "uncovered_bits_verified": False, "vendor_information_bitmap_identified": False,
                           "cross_demod_checked": agreement is not None, "coordinate_chart": "empirical_affine_free_columns",
                           "speech_decoder_complete": False})

