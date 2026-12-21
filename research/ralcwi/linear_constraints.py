# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Explore sparse dual-code relations with strict held-out validation.

Random column orders change a binary elimination basis, not the observations.
This finds hypotheses, not a complete code, interleaver, or speech decoder.
"""
import argparse
import json
from pathlib import Path

import numpy as np

from ralcwi_lab import gf2_rank, sha256


def sparse_relations(training, heldout, iterations=500, max_weight=12, seed=20261029):
    training = np.asarray(training, np.uint8)
    heldout = np.asarray(heldout, np.uint8)
    if training.ndim != 2 or training.shape[1] != 288 or len(training) < 2:
        raise ValueError("Expected at least two 288-bit training rows")
    if heldout.ndim != 2 or heldout.shape[1] != 288 or not len(heldout):
        raise ValueError("Independent held-out rows are required")
    delta = training[1:] ^ training[0]
    signatures = [int.from_bytes(np.packbits(col).tobytes(), "big") for col in delta.T]
    dynamic = np.asarray([i for i, sig in enumerate(signatures) if sig], dtype=int)
    rng = np.random.default_rng(seed)
    found = set()
    for _ in range(iterations):
        basis = {}
        for i in rng.permutation(dynamic):
            i = int(i)
            value, combination = signatures[i], 1 << i
            while value:
                pivot = value.bit_length()-1
                if pivot not in basis:
                    basis[pivot] = (value, combination)
                    break
                vector, positions = basis[pivot]
                value ^= vector
                combination ^= positions
            if not value and combination.bit_count() <= max_weight:
                found.add(combination)
    relations = []
    for combination in sorted(found, key=lambda c: (c.bit_count(), c)):
        positions = [i for i in range(288) if combination & (1 << i)]
        expected = int(np.bitwise_xor.reduce(training[0, positions]))
        failures = np.flatnonzero(np.bitwise_xor.reduce(heldout[:, positions], axis=1) != expected)
        relations.append({"positions": positions, "weight": len(positions), "expected_parity": expected,
                          "training_failures": 0, "heldout_failures": len(failures),
                          "heldout_failure_indices": failures.tolist()})
    kept = [r for r in relations if not r["heldout_failures"]]
    matrix = np.zeros((len(kept), 288), np.uint8)
    for i, row in enumerate(kept):
        matrix[i, row["positions"]] = 1
    return {"training_rows": len(training), "heldout_rows": len(heldout),
            "training_affine_rank": gf2_rank(delta),
            "iterations": iterations, "max_weight": max_weight, "seed": seed,
            "training_constant_positions": np.flatnonzero(~delta.any(axis=0)).tolist(),
            "candidate_count": len(relations), "zero_failure_heldout_checks": len(kept),
            "independent_heldout_checks": gf2_rank(matrix),
            "supported_positions": sorted({i for r in kept for i in r["positions"]}),
            "weight_distribution": {str(w): sum(r["weight"] == w for r in kept)
                                    for w in sorted({r["weight"] for r in kept})},
            "checks": relations,
            "heldout_role": "Used to screen hypotheses, not an independent final assessment of the selected model.",
            "status": "Empirical relations only; not a verified FEC decoder. No input bits are corrected."}


def check_matrix(result, training, heldout):
    """An independent basis of observed constraints, including constant bits.

    Constants may be speech-content restrictions rather than channel coding.
    The returned basis must be checked on a new transmission before use as FEC.
    """
    candidates = [(r["positions"], r["expected_parity"]) for r in result["checks"]
                  if not r["heldout_failures"]]
    for i in result["training_constant_positions"]:
        if np.all(heldout[:, i] == training[0, i]):
            candidates.append(([i], int(training[0, i])))
    basis, rows, expected = {}, [], []
    for positions, parity in sorted(candidates, key=lambda pair: (len(pair[0]), pair[0])):
        value = sum(1 << i for i in positions)
        reduced = value
        while reduced:
            pivot = reduced.bit_length()-1
            if pivot not in basis:
                basis[pivot] = reduced
                row = np.zeros(288, np.uint8)
                row[positions] = 1
                rows.append(row)
                expected.append(parity)
                break
            reduced ^= basis[pivot]
    return np.asarray(rows, np.uint8).reshape(-1, 288), np.asarray(expected, np.uint8)


def syndrome(payloads, matrix, expected):
    bits = np.unpackbits(np.asarray(payloads, np.uint8), axis=1)
    matrix = np.asarray(matrix, np.uint8)
    expected = np.asarray(expected, np.uint8)
    if bits.ndim != 2 or bits.shape[1] != 288 or matrix.ndim != 2 or matrix.shape[1] != 288 or expected.shape != (len(matrix),):
        raise ValueError("Expected 36-byte packets, a binary check matrix and matching parity")
    return ((bits @ matrix.T) & 1) ^ expected


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("corpora", type=Path, nargs="+")
    parser.add_argument("--iterations", type=int, default=500)
    parser.add_argument("--max-weight", type=int, default=12)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--matrix-out", type=Path)
    args = parser.parse_args()
    training, heldout, sources = [], [], []
    for path in args.corpora:
        data = np.load(path, allow_pickle=False)
        # Select by independently decoded control error count before looking at
        # any candidate syndrome. This does not prove error-free voice bits.
        selected = np.flatnonzero(data["control_errors"] == 0)
        bits = np.unpackbits(data["payloads"], axis=1)
        training.append(bits[selected[::2]])
        heldout.append(bits[selected[1::2]])
        sources.append({"path": str(path.resolve()), "sha256": sha256(path),
                        "training_packet_indices": selected[::2].tolist(),
                        "heldout_packet_indices": selected[1::2].tolist(),
                        "excluded_control_error_indices": np.flatnonzero(data["control_errors"] != 0).tolist()})
    training, heldout = np.concatenate(training), np.concatenate(heldout)
    result = sparse_relations(training, heldout,
                              args.iterations, args.max_weight)
    result["sources"] = sources
    result["validation_limit"] = "Temporal neighbours and repeated probes are correlated. This split cannot replace a new independent transmission."
    if args.matrix_out:
        matrix, expected = check_matrix(result, training, heldout)
        args.matrix_out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(args.matrix_out, matrix=matrix, expected_parity=expected)
        result["matrix"] = {"path": str(args.matrix_out.resolve()), "sha256": sha256(args.matrix_out),
                            "independent_checks": len(matrix),
                            "positions_in_constraints": np.flatnonzero(matrix.any(axis=0)).tolist(),
                            "training_failures": int(np.count_nonzero(((training @ matrix.T) & 1) ^ expected)),
                            "heldout_failures": int(np.count_nonzero(((heldout @ matrix.T) & 1) ^ expected)),
                            "status": "Empirical corpus constraints, including possibly content-specific constants. Not a verified FEC matrix."}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k not in ("checks", "sources", "supported_positions", "training_constant_positions")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
