# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Reproducible DJ-DP10 bitstream research. Does not claim speech decoding.

The app's AMBE/RALCWI audio paths are not modified by this laboratory tool.
Empirical parity relations are hypotheses, not a verified FEC specification.
"""
import argparse
from collections import defaultdict
import hashlib
import itertools
import json
import math
from pathlib import Path
import struct
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def gf2_rank(bits):
    basis = {}
    for row in np.asarray(bits, dtype=np.uint8):
        value = int.from_bytes(np.packbits(row).tobytes(), "big")
        while value:
            pivot = value.bit_length() - 1
            if pivot in basis:
                value ^= basis[pivot]
            else:
                basis[pivot] = value
                break
    return len(basis)


def load_raw(path):
    data = Path(path).read_bytes()
    if len(data) < 52 or data[:8] != b"T98RAW03" or data[49] != 1:
        raise ValueError("Expected a codec-marked T98RAW03 RALCWI recording")
    if struct.unpack_from("<II", data, 24) != (4, 9) or (len(data) - 52) % 36:
        raise ValueError("Truncated or unsupported recording payload")
    return (np.frombuffer(data[52:], np.uint8).reshape(-1, 36).copy(),
            {"path": str(Path(path).resolve()), "sha256": sha256(path),
             "frequency_Hz": struct.unpack_from("<q", data, 8)[0],
             "csm": data[32:48].rstrip(b"\0").decode("utf-8"), "bytes_per_packet": 36})


def export_capture(capture_folder, out, variants=("base", "rs1600rrc")):
    """Export normalized TCH bits and unquantized discriminator confidence."""
    from core.protocol.dewhiten import dewhiten, dewhiten_soft
    from core.protocol.frame_layout import parse_frame_symbols, soft_bit_values, split_soft_bits
    from core.protocol.tch import block_strings_to_payloads_3600, split_traffic_blocks

    prior = json.loads((capture_folder / "analysis.json").read_text(encoding="utf-8"))
    if sha256(prior["capture"]) != prior["sha256"]:
        raise ValueError("Original capture has changed")
    out.mkdir(parents=True, exist_ok=True)
    sources = {}
    for variant in variants:
        polarity = prior.get("polarity_normalization", -1)
        symbol_values = polarity*np.load(capture_folder / f"symbols_{variant}.npy", allow_pickle=False)
        payloads, soft_values, positions, control_errors = [], [], [], []
        rows = (capture_folder / f"normalized_frames_{variant}.jsonl").read_text(encoding="utf-8").splitlines()
        for line in rows:
            row = json.loads(line)
            if (row.get("rich", {}).get("F") != 1 or not row.get("rich", {}).get("Parity_OK")
                    or not row.get("sacch", {}).get("CRC_OK")):
                continue
            dibits = np.unpackbits(np.frombuffer(bytes.fromhex(row["normalized_frame_hex"]), np.uint8)).reshape(-1, 2) @ np.array([2, 1])
            hard = np.array([1, 3, -1, -3], np.int8)[dibits]
            fields = parse_frame_symbols(dewhiten(hard))
            payloads.append(b"".join(block_strings_to_payloads_3600(split_traffic_blocks(fields))))
            start = row["symbol_index"]
            soft_fields = split_soft_bits(soft_bit_values(dewhiten_soft(symbol_values[start:start+192])))
            soft_values.append(np.concatenate([soft_fields["TCH1"], soft_fields["TCH2"]]))
            positions.append(start)
            control_errors.append(row["sacch"]["BitErrors"])
        capture_id = Path(prior["capture"]).stem.split("_", 1)[-1]
        target = out / f"djdp10_{capture_id}_{variant}.npz"
        np.savez_compressed(target, payloads=np.frombuffer(b"".join(payloads), np.uint8).reshape(-1, 36),
                            soft_values=np.asarray(soft_values, np.float32).reshape(-1, 288),
                            symbol_indices=np.asarray(positions, np.int64), control_errors=np.asarray(control_errors, np.int16))
        sources[variant] = {"path": str(target), "packets": len(payloads), "source_iq": prior["capture"],
                            "source_sha256": prior["sha256"], "corpus_sha256": sha256(target),
                            "soft_sign": "positive=bit 0; negative=bit 1; uncalibrated confidence, not a physical LLR"}
    (out / "sources.json").write_text(json.dumps(sources, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    return sources


def profile(payloads):
    data = np.asarray(payloads, np.uint8)
    bits = np.unpackbits(data, axis=1)
    mean = bits.mean(axis=0)
    p = np.clip(mean, 1e-15, 1-1e-15)
    entropy = -p*np.log2(p) - (1-p)*np.log2(1-p)
    result = {"packets": len(data), "packet_bits": 288, "packet_ms": 80,
              "unique_packets": len({r.tobytes() for r in data}),
              "gf2_rank": gf2_rank(bits), "affine_rank": gf2_rank(bits[1:] ^ bits[0]),
              "constant_positions": np.flatnonzero((mean == 0) | (mean == 1)).tolist(),
              "one_probability": mean.tolist(), "bit_entropy": entropy.tolist(), "partitions": {}}
    for width in (36, 18, 9):
        rows = np.unpackbits(data.reshape(-1, width), axis=1)
        result["partitions"][str(width)] = {"rows": len(rows), "bits": width*8,
                                             "rank": gf2_rank(rows), "affine_rank": gf2_rank(rows[1:] ^ rows[0])}
    result["interpretation_limit"] = "Rank is affected by channel errors and restricted speech content. It does not identify the codec bit rate or a generator polynomial."
    return result


def find_parities(payloads, validation=None, train_count=128, max_checks=256, max_weight=5):
    """Find small affine parity relations and score strictly separate rows.

    A relation fits training only. Held-out/fresh rows never participate in
    proposing it. No candidate is applied to correct user recordings.
    """
    bits = np.unpackbits(np.asarray(payloads, np.uint8), axis=1)
    if bits.shape[1] != 288 or not 16 <= train_count < len(bits):
        raise ValueError("Need 36-byte packets and 16 <= training rows < total rows")
    train, held = bits[:train_count], bits[train_count:]
    fresh = np.unpackbits(np.asarray(validation, np.uint8), axis=1) if validation is not None else None
    signatures = [int.from_bytes(np.packbits(col).tobytes(), "big") for col in (train[1:] ^ train[0]).T]
    dynamic = [i for i, s in enumerate(signatures) if s]
    columns = defaultdict(list)
    for i in dynamic:
        columns[signatures[i]].append(i)
    pairs = defaultdict(list)
    checks, seen = [], set()

    def add(indices):
        key = tuple(sorted(indices))
        if len(set(key)) != len(key) or key in seen or len(checks) >= max_checks:
            return
        seen.add(key)
        expected = int(np.bitwise_xor.reduce(train[0, list(key)]))
        held_fail = int(np.count_nonzero(np.bitwise_xor.reduce(held[:, key], axis=1) != expected))
        fresh_fail = (int(np.count_nonzero(np.bitwise_xor.reduce(fresh[:, key], axis=1) != expected))
                      if fresh is not None and len(fresh) else None)
        checks.append({"positions": list(key), "weight": len(key), "expected_parity": expected,
                       "training_failures": 0, "heldout_failures": held_fail,
                       "heldout_rows": len(held), "fresh_failures": fresh_fail,
                       "fresh_rows": 0 if fresh is None else len(fresh)})

    for values in columns.values():
        for a, b in itertools.combinations(values, 2):
            add((a, b))
    for a, b in itertools.combinations(dynamic, 2):
        sig = signatures[a] ^ signatures[b]
        if max_weight >= 3:
            for c in columns.get(sig, ()):
                add((a, b, c))
        if max_weight >= 4:
            for c, d in pairs.get(sig, ()):
                add((a, b, c, d))
        # Keep all pair alternatives; a set overlap is rejected in add().
        pairs[sig].append((a, b))
    tested = 0
    if max_weight >= 5 and len(checks) < max_checks:
        for a, b, c in itertools.combinations(dynamic, 3):
            tested += 1
            for d, e in pairs.get(signatures[a] ^ signatures[b] ^ signatures[c], ()):
                add((a, b, c, d, e))
            if len(checks) >= max_checks:
                break
    if max_weight >= 6 and len(checks) < max_checks:
        # Meet in the middle: equal three-column signatures give a six-bit
        # relation. Two 64-bit words retain the full training signature.
        if train_count > 129:
            raise ValueError("Weight-six search currently supports at most 129 training rows")
        count = math.comb(len(dynamic), 3)
        triples = np.empty(count, dtype=[("low", "<u8"), ("high", "<u8"), ("positions", "<u4")])
        low = np.array([s & ((1 << 64)-1) for s in signatures], np.uint64)
        high = np.array([s >> 64 for s in signatures], np.uint64)
        at = 0
        for pos, a in enumerate(dynamic[:-2]):
            rest = np.asarray(dynamic[pos+1:], np.uint32)
            left, right = np.triu_indices(len(rest), 1)
            b, c = rest[left], rest[right]
            end = at+len(b)
            triples["low"][at:end] = low[a] ^ low[b] ^ low[c]
            triples["high"][at:end] = high[a] ^ high[b] ^ high[c]
            triples["positions"][at:end] = (np.uint32(a) << 18) | (b << 9) | c
            at = end
        triples.sort(order=["low", "high"])
        same = (triples["low"][1:] == triples["low"][:-1]) & (triples["high"][1:] == triples["high"][:-1])
        matches = np.flatnonzero(same)
        for index in matches:
            if triples["low"][index] == 0 and triples["high"][index] == 0:
                continue  # XORs of already identified weight-three relations
            a = int(triples["positions"][index])
            b = int(triples["positions"][index+1])
            add((a >> 18, (a >> 9) & 511, a & 511, b >> 18, (b >> 9) & 511, b & 511))
            if len(checks) >= max_checks:
                break
    exact = [r for r in checks if r["heldout_failures"] == 0]
    fresh_exact = [r for r in exact if r["fresh_rows"] and r["fresh_failures"] == 0]
    matrix = np.zeros((len(exact), 288), np.uint8)
    for i, row in enumerate(exact):
        matrix[i, row["positions"]] = 1
    return {"training_rows": train_count, "heldout_rows": len(held), "fresh_rows": 0 if fresh is None else len(fresh),
            "max_weight": max_weight, "triples_examined": tested, "candidate_count": len(checks),
            "zero_failure_heldout_checks": len(exact), "zero_failure_fresh_checks": len(fresh_exact),
            "independent_heldout_checks": gf2_rank(matrix), "checks": checks,
            "status": "empirical hypotheses; not a verified FEC decoder or speech codec"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    export = sub.add_parser("export-capture")
    export.add_argument("capture_folder", type=Path)
    export.add_argument("--out", type=Path, required=True)
    export.add_argument("--variants", default="base,rs1600rrc")
    inspect = sub.add_parser("inspect")
    inspect.add_argument("corpus", type=Path)
    inspect.add_argument("--out", type=Path, required=True)
    fit = sub.add_parser("parity")
    fit.add_argument("corpus", type=Path)
    fit.add_argument("--fresh-raw", type=Path, nargs="*", default=[])
    fit.add_argument("--train", type=int, default=128)
    fit.add_argument("--max-weight", type=int, choices=[4, 5, 6], default=5)
    fit.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "export-capture":
        print(json.dumps(export_capture(args.capture_folder, args.out, args.variants.split(",")), ensure_ascii=False, indent=2))
        return
    data = np.load(args.corpus, allow_pickle=False)["payloads"]
    if args.action == "inspect":
        result = profile(data)
        print({k: result[k] for k in ("packets", "gf2_rank", "affine_rank", "constant_positions")})
    else:
        fresh, sources = [], []
        for source in args.fresh_raw:
            packets, metadata = load_raw(source)
            if metadata["csm"] != "200100001":
                raise ValueError("Validation recording is not the expected DJ-DP10 source")
            fresh.append(packets)
            sources.append(metadata)
        result = find_parities(data, np.concatenate(fresh) if fresh else None, args.train, max_weight=args.max_weight)
        result["fresh_sources"] = sources
        print({k: v for k, v in result.items() if k not in ("checks", "fresh_sources")})
    result["corpus"] = str(args.corpus.resolve())
    result["corpus_sha256"] = sha256(args.corpus)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
