# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Read-only comparison of the user-labelled DJ-DP10 OFF/32767 bench fixture.

The two recordings are NOT assumed to contain aligned or identical audio.
No XOR between them is interpreted as a keystream. No RF or playback occurs.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))
from core.analysis.ralcwi_recording import privacy_control
from vendor.ralcwi.model import Model


def rank_gf2(rows):
    work = np.array(rows, dtype=np.uint8, copy=True) % 2
    rank = 0
    for col in range(work.shape[1]):
        found = np.flatnonzero(work[rank:, col])
        if not len(found):
            continue
        pivot = rank + int(found[0])
        work[[rank, pivot]] = work[[pivot, rank]]
        indices = np.flatnonzero(work[:, col])
        indices = indices[indices != rank]
        work[indices] ^= work[rank]
        rank += 1
        if rank == len(work):
            break
    return rank


def stats(values):
    values = np.asarray(values)
    if not values.size:
        return None
    return dict(count=int(values.size), min=int(values.min()),
                median=float(np.median(values)), mean=float(values.mean()), max=int(values.max()))


def bit_stats(bits):
    p = bits.mean(axis=0)
    interior = (p > 0) & (p < 1)
    entropy = np.zeros_like(p)
    entropy[interior] = -p[interior] * np.log2(p[interior]) - (1-p[interior]) * np.log2(1-p[interior])
    return dict(frames=len(bits), ones_fraction=float(bits.mean()),
                unique_packets=len(np.unique(bits, axis=0)),
                constant_positions=np.flatnonzero(~interior).tolist(),
                bit_one_probabilities=p.tolist(),
                mean_marginal_bit_entropy=float(entropy.mean()),
                affine_rank=rank_gf2(bits[1:] ^ bits[0]),
                adjacent_selected_packet_hamming=stats(np.sum(bits[1:] ^ bits[:-1], axis=1)))


def analyse(sample, model):
    raw = bytes.fromhex(sample["raw_hex"])
    if hashlib.sha256(raw).hexdigest() != sample["raw_sha256"]:
        raise ValueError("Fixture raw SHA256 mismatch")
    if (raw[:8] != b"T98RAW03" or raw[49] != 1
            or struct.unpack_from("<II", raw, 24) != (4, 9) or (len(raw)-52) % 36):
        raise ValueError("Invalid RALCWI framing")
    rows = [r for r in sample["rows"] if r.get("type") == "frame" and r.get("F") == 1]
    bits = np.unpackbits(np.frombuffer(raw[52:], dtype=np.uint8)).reshape(-1, 288)
    if len(rows) != len(bits):
        raise ValueError("Unaligned metadata")
    # RICH parity validates the allocation label, not the 288 voice bits.
    voice = np.array([(r.get("rich") or {}).get("parityOK") is True
                      and (r.get("rich") or {}).get("M") == 3
                      and r.get("codec") == "ralcwi" for r in rows])
    if not voice.any():
        raise ValueError("No positively identified full voice packets")
    checked = bits[voice]
    syndrome = (checked.astype(np.int64) @ model.matrix.T.astype(np.int64) + model.parity) % 2
    good = ~syndrome.any(axis=1)
    signature = Counter(privacy_control(row) for row in rows)
    controls = Counter(tuple((r.get("sacch") or {}).get(k) for k in
                             ("msgType", "crcOK", "callStat", "userCode", "makerCode")) for r in rows)
    out = dict(source=sample["source"], raw_sha256=sample["raw_sha256"],
               sha256_verified=True, header_secret=bool(raw[48]), total_frames=len(bits),
               checked_frame_indices=np.flatnonzero(voice).tolist(),
               full_voice_frames=int(voice.sum()), omitted_unknown_allocation=int((~voice).sum()),
               recorded_duration_ms=len(bits)*80,
               privacy_signatures={str(k): v for k, v in signature.items()},
               controls=[dict(fields=list(k), count=v) for k, v in controls.items()],
               empirical_checks=dict(equations=len(model.matrix), matrix_rank=rank_gf2(model.matrix),
                                     covered_bits=int(np.any(model.matrix, axis=0).sum()),
                                     passing_frames=int(good.sum()), failing_frames=int((~good).sum()),
                                     syndrome_weight=stats(syndrome.sum(axis=1)),
                                     distinct_syndromes=len(np.unique(syndrome, axis=0)),
                                     most_common_syndrome_count=Counter(map(bytes, syndrome.astype(np.uint8))).most_common(1)[0][1]),
               all_voice=bit_stats(checked),
               passing_voice=bit_stats(checked[good]) if good.any() else None,
               per_frame=[dict(index=int(i), failed_empirical_checks=int(s.sum()),
                               privacy_signature=privacy_control(row),
                               sacch_crc_ok=(row.get("sacch") or {}).get("crcOK"))
                          for i, row, s in zip(np.flatnonzero(voice), np.asarray(rows, dtype=object)[voice], syndrome)])
    return out, checked, checked[good]


def cross_stats(a, b):
    # Descriptive distance only; this does not pair plaintext and ciphertext.
    distance = (a[:, None, :] ^ b[None, :, :]).sum(axis=2)
    shared = set(map(bytes, a)) & set(map(bytes, b))
    return dict(all_pairs_hamming=stats(distance), identical_packet_patterns=len(shared))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=ROOT / "app/tests/fixtures/ralcwi_privacy_20261103.json")
    parser.add_argument("--output", type=Path, default=ROOT / "diagnostics/ralcwi_privacy_20261115/comparison.json")
    args = parser.parse_args()
    # Small exact sanity checks for the GF(2) routine used in the report.
    assert rank_gf2(np.zeros((0, 3), dtype=np.uint8)) == 0
    assert rank_gf2([[1, 0], [0, 1], [1, 1]]) == 2
    assert rank_gf2([[1, 1], [1, 1]]) == 1
    samples = json.loads(args.fixture.read_text(encoding="utf-8"))
    model = Model()
    result = dict(scope="user-labelled DJ-DP10 bench recordings only", known_code=32767,
                  code_provenance="Existing user-labelled 2026-11-03 bench comment in core/analysis/ralcwi_recording.py; not decoded from the RF payload",
                  identical_audio_confirmed=False, cross_call_frame_alignment=False,
                  limitations=["Different calls, channels, durations and unknown source audio",
                               "96 empirical model checks are not a complete RALCWI FEC specification or a BER measurement",
                               "SACCH CRC and RICH parity do not validate every voice payload bit",
                               "Finite-sample marginal bit entropy is not cryptographic security or entropy-rate evidence"],
                  fixture_sha256=hashlib.sha256(args.fixture.read_bytes()).hexdigest(),
                  model_sha256=hashlib.sha256(model.path.read_bytes()).hexdigest(), calls={})
    arrays = {}
    for name in ("plain", "secret"):
        result["calls"][name], *arrays[name] = analyse(samples[name], model)
        call = result["calls"][name]
        marked = [row for row in call["per_frame"] if row["privacy_signature"] is not None]
        call["privacy_marked_voice"] = dict(frames=len(marked),
                                            passing_empirical_checks=sum(row["failed_empirical_checks"] == 0 for row in marked))
    result["cross_call"] = dict(all_voice=cross_stats(arrays["plain"][0], arrays["secret"][0]),
                               passing_voice=cross_stats(arrays["plain"][1], arrays["secret"][1]))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for name, call in result["calls"].items():
        print(json.dumps(dict(name=name, frames=call["total_frames"],
                              privacy_signatures=call["privacy_signatures"],
                              empirical_checks=call["empirical_checks"],
                              all_voice={k:v for k,v in call["all_voice"].items() if k not in ("bit_one_probabilities", "constant_positions")},
                              constants=len(call["all_voice"]["constant_positions"])), ensure_ascii=True))
    print(json.dumps(result["cross_call"], ensure_ascii=True))
    print(str(args.output))


if __name__ == "__main__":
    main()
