# Copyright (C) 2026 RALCWI test codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""Bit layout, check bits and tables of one 80-ms RALCWI packet (36 bytes, 4 subframes of 20 ms).

Research state (research/ralcwi, ALINCO DJ-DP10 measurements only), not a RALCWI specification:
per subframe a 7-bit pitch index (5-bit code + 2 fine bits), a 5-bit level (8 loudest .. 30 silent), a
voicing bit and a 14-bit timbre codeword (A 5 + R 4 + Q 5 bits); 96 empirical parity checks over the 288
bits. The other 84 bits have no known meaning; the encoder keeps them from a donor packet the radio
decoded on the bench and recomputes 95 check bits.
"""
import json
from pathlib import Path
import threading

import numpy as np

DATA = Path(__file__).with_name("ralcwi_v1.npz")
DATA_VERSION = "ralcwi_v1"
RATE = 8000
SUB = 160                       # 20-ms subframe
PACKET = 4*SUB                  # 80 ms = one STD-T98 voice frame
PAYLOAD_BYTES = 36
PITCH_A, PITCH_B = 8.644665, 0.023631     # radio output f0 = 2^(A - B*idx) Hz (research pitch7_20261030)
UNVOICED_MAX_CODE = 3           # pitch codes (idx >> 2) up to 3 mean unvoiced
LOUDEST_LEVEL, SILENT_LEVEL = 8, 30
TIMBRE_BAND_HZ = (200.0, 3600.0)          # bands the encoder matches

_model = None
_lock = threading.Lock()


def model():
    global _model
    with _lock:
        if _model is None:
            _model = Model(DATA)
        return _model


def gf2_left_solver(m):
    """T (rows x rows) with T @ m = [I; 0] over GF(2) for a full-column-rank m."""
    rows, cols = m.shape
    a = np.concatenate([m % 2, np.eye(rows, dtype=np.uint8)], 1).astype(np.uint8)
    r = 0
    for c in range(cols):
        p = np.flatnonzero(a[r:, c])
        if not len(p):
            raise ValueError("check bits are not independent")
        a[[r, r+p[0]]] = a[[r+p[0], r]]
        others = np.flatnonzero(a[:, c])
        a[others[others != r]] ^= a[r]
        r += 1
    return a[:, cols:]


def idx_to_f0(idx):
    return 2**(PITCH_A-PITCH_B*np.asarray(idx, float))


class Slot:
    """Decoded parameters of one packet position (received, concealed or silent)."""

    def __init__(self, valid, code, idx, level, env, noise_env, concealed=False, mix=None):
        self.valid, self.code, self.idx, self.level = valid, code, idx, level
        self.env, self.noise_env, self.concealed = env, noise_env, concealed
        # ralcwi_v5L: harmonic share per subframe (1 voiced, partial_mix partial, 0 unvoiced)
        self.mix = np.where(np.asarray(code) > UNVOICED_MAX_CODE, 1.0, 0.0) if mix is None else mix

    def copy(self, concealed=True):
        return Slot(True, self.code.copy(), self.idx.copy(), self.level.copy(), self.env, self.noise_env, concealed,
                    self.mix.copy())

    def voiced(self):
        return self.valid & (self.code > UNVOICED_MAX_CODE) & (self.level < SILENT_LEVEL)

    def gains(self):
        db = np.where(self.level < SILENT_LEVEL, -1.25*(self.level-8), -np.inf)  # VOX encoder scale
        g = np.where(self.valid, 10**(db/20), 0.)
        voiced = self.code > UNVOICED_MAX_CODE
        h = np.where(voiced, self.mix, 0.)
        return np.where(voiced, g*h, 0.), np.where(voiced, g*np.sqrt(np.maximum(0., 1-h*h)), g)


class Model:
    def __init__(self, path=DATA):
        z = np.load(path)
        self.path = Path(path)
        self.table = z["table"]                                   # float32 (A, R, Q, bands) dB re the base
        self.edges = z["bands_hz"].astype(np.float64)
        self.base_abs_db = z["base_abs_db"].astype(np.float64)
        self.floor_shape = z["floor_shape_db"].astype(np.float64)
        self.pitch_positions, self.pitch_weights = z["pitch_positions"], z["pitch_weights"]
        self.level_positions, self.level_weights = z["level_positions"], z["level_weights"]
        self.fine1, self.fine2, self.voicing = z["fine1"], z["fine2"], z["voicing_order"]
        self.groups = {n: (z[f"group_{n}"], z[f"base_{n}"]) for n in "ARQ"}
        self.matrix = z["check_matrix"].astype(np.uint8) % 2
        self.parity = z["check_parity"].astype(np.uint8)
        self.pivots = z["pivots"].astype(np.int64)
        self.base_payload = np.unpackbits(z["base_payload"]).astype(np.uint8)
        self.quiet_payload = bytes(z["quiet_payload"])            # the radio's own silent packet (level 30)
        self.edit_groups, self.edit_bits = z["edit_groups"], z["edit_bits"]
        self.provenance = json.loads(str(z["provenance"]))
        self.partial_mix = float(np.clip(z["partial_voicing_mix"], 0, 1)) if "partial_voicing_mix" in z.files else 0.0
        self.shape = self.table.shape[:3]
        self.nb = self.table.shape[3]
        self.log_centres = np.log2(np.sqrt(self.edges[:-1]*self.edges[1:]))
        self.density = self.base_abs_db-10*np.log10(np.diff(self.edges))
        self.solver = gf2_left_solver(self.matrix[:, self.pivots])
        centres = np.sqrt(self.edges[:-1]*self.edges[1:])
        self.band_mask = (centres >= TIMBRE_BAND_HZ[0]) & (centres <= TIMBRE_BAND_HZ[1])
        flat = self.table.reshape(-1, self.nb).astype(np.float64)[:, self.band_mask]
        self.cells = flat-flat.mean(1, keepdims=True)              # encoder: mean-removed table rows
        self.cell_norm = (self.cells**2).sum(1)
        q2 = (np.arange(flat.shape[0]) % self.shape[2] >> 2) & 1
        self.q2_mask = [q2 == 0, q2 == 1]

    # ---- bits -----------------------------------------------------------------------------------
    def bits(self, payload):
        bits = np.unpackbits(np.frombuffer(bytes(payload), np.uint8)).astype(np.int64)
        if len(bits) != 8*PAYLOAD_BYTES:
            raise ValueError("RALCWI payload must be 36 bytes")
        return bits

    def check_ok(self, bits):
        return not ((self.matrix.astype(np.int64)@bits) % 2 ^ self.parity).any()

    def solve(self, bits):
        """Recompute the check bits (pivots) so that the packet satisfies every check."""
        bits = np.asarray(bits, np.uint8).copy()
        bits[self.pivots] = 0
        syndrome = (self.matrix.astype(np.int64)@bits+self.parity) % 2
        t = (self.solver.astype(np.int64)@syndrome) % 2
        if t[len(self.pivots):].any():
            raise ValueError("parameters break a check over field bits only (Q bit 2 of subframes 0 and 1)")
        bits[self.pivots] = t[:len(self.pivots)]
        return bits

    def pack(self, idx, level, voiced, cells):
        """Four subframes of (7-bit idx, 5-bit level, voicing, (A, R, Q)) -> 36 bytes."""
        bits = self.base_payload.copy()
        for s in range(4):
            code = int(idx[s]) >> 2
            for positions, weights, value in ((self.pitch_positions, self.pitch_weights, code),
                                              (self.level_positions, self.level_weights, int(level[s]))):
                for k, w in enumerate(weights):
                    bits[positions[k, s]] = (value // int(w)) & 1
            bits[self.fine1[s]] = (int(idx[s]) >> 1) & 1
            bits[self.fine2[s]] = int(idx[s]) & 1
            bits[self.voicing[s]] = int(bool(voiced[s]))
            for name, value in zip("ARQ", cells[s]):
                group, base = self.groups[name]
                for k in range(len(base)):
                    bits[group[k, s]] = ((int(value) >> k) & 1) ^ int(base[k])
        return np.packbits(self.solve(bits)).tobytes()

    def unpack(self, payload):
        """36 bytes -> per-subframe parameters (as packed) and whether the checks hold."""
        bits = self.bits(payload)
        code = (bits[self.pitch_positions]*self.pitch_weights[:, None]).sum(0)
        out = {"valid": self.check_ok(bits), "idx": code*4+2*bits[self.fine1]+bits[self.fine2],
               "level": (bits[self.level_positions]*self.level_weights[:, None]).sum(0),
               "voiced": bits[self.voicing].astype(bool)}
        for name in "ARQ":
            group, base = self.groups[name]
            out[name] = sum((bits[group[k]] ^ int(base[k])) << k for k in range(len(base)))
        return out

    # ---- decoder view -----------------------------------------------------------------------------
    def analyse(self, payload):
        """36 bytes -> Slot for the test synthesis (pitch code 0 when unvoiced, timbre envelope per subframe)."""
        p = self.unpack(payload)
        code = p["idx"] >> 2
        partial = (~p["voiced"]) & (code > UNVOICED_MAX_CODE) & (self.partial_mix > 0)
        mix = np.where(p["voiced"], 1.0, np.where(partial, self.partial_mix, 0.0))
        code = np.where(p["voiced"], np.maximum(code, UNVOICED_MAX_CODE+1), np.where(partial, code, 0))
        env = self.density+self.table[p["A"], p["R"], p["Q"]].astype(np.float64)   # 4 x bands, dB per Hz
        noise_env = 10*np.log10(np.mean(10**(env/10), 0))
        return Slot(p["valid"], code, p["idx"].astype(float), p["level"], env, noise_env, mix=mix)

    def silent(self):
        return Slot(False, np.zeros(4, int), np.zeros(4), np.full(4, SILENT_LEVEL), np.zeros((4, self.nb)),
                    np.zeros(self.nb))
