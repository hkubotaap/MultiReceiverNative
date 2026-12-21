# Copyright (C) 2026 RALCWI test codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""RALCWI test encoder: 8 kHz PCM (int16 scale) -> one 36-byte payload per 80 ms.

Per 20-ms subframe: level from the RMS (VOX bench scale: 8 at -3 dBFS RMS, 1.25 dB per step, 30 silent),
pitch and voicing from a 40-ms autocorrelation, and the timbre codeword whose bench-measured radio output
envelope is closest to the input's (mean removed, 200-3600 Hz). Q bit 2 of subframe 1 follows subframe 0
(an empirical check covers only those two bits). Reference implementation; ralcwi.fast has the C port.

2026-11-03, after the first on-air test (VOICEVOX "本日は晴天なり" came out as "セイテテテテ…"):
- pitch is searched up to 500 Hz and a voice above the codec's top (idx 0 = 400 Hz; 308 Hz before the bench
  showed idx 0..15 are voiced pitches too) is held at the top, instead of alternating with an octave below;
- inside a voiced run the octave candidate (x2, /2) closest to the previous subframe wins when it is nearly as
  strong, so the pitch does not jump by octaves;
- the timbre pays for changing codeword (distance to the previous subframe's codeword), so it no longer flips
  between unrelated codewords every 20 ms;
- a packet whose four subframes are silent is the radio's own silent packet, and silent subframes take that
  packet's parameters (the radio kept sounding at -45..-53 dB on the old silent subframes).
"""
import numpy as np

from .model import (LOUDEST_LEVEL, PACKET, PITCH_A, PITCH_B, RATE, SILENT_LEVEL, SUB, UNVOICED_MAX_CODE,
                    model)

# The whole 7-bit index is voiced pitch: on the bench (2026-11-03 07:01) the DJ-DP10 played idx 0..15 with the
# voicing bit set as clean tones at the formula's 313..400 Hz (within 0.3 Hz). Index 0 = 400 Hz is the top.
MIN_VOICED_IDX = 0
F0_MIN, F0_MAX = 60.0, 500.0    # search range; above the codec's top (400 Hz) the index stays at the top
VOICING_THRESHOLD = 0.45        # normalised autocorrelation at the pitch lag
OCTAVE_KEEP = 0.8               # an octave candidate this strong (vs the best) may win for continuity
# Level: 1.25 dB per step (VOX bench), 30 = silent. The reference puts typical speech where the radio's own calls
# sit: over 44,900 subframes of DJ-DP10 calls (research corpus) the non-silent levels are p10/50/90 = 5/17/27 and
# 15.7 % are silent; with level 8 at -3 dBFS RMS (the bench tone scale) VOICEVOX speech came out at 21/25/28 with
# 48 % silent, i.e. about 10 dB too low and chopped into silence. Level 8 = -13 dBFS RMS, values down to 0 allowed.
LEVEL_REF_DBFS = -13.0
LEVEL_STEP_DB = 1.25
MIN_LEVEL = 0
TIMBRE_RANGE_DB = 45.0          # bands further below the strongest count as this far down
TIMBRE_CONTINUITY = 0.5         # weight of |codeword - previous codeword|^2 (mean-removed table rows)
NFFT = 512


def f0_to_idx(f0):
    return int(np.clip(round((PITCH_A-np.log2(f0))/PITCH_B), MIN_VOICED_IDX, 127))


def level_value(rms_dbfs):
    value = LOUDEST_LEVEL+(LEVEL_REF_DBFS-rms_dbfs)/LEVEL_STEP_DB
    return SILENT_LEVEL if value >= SILENT_LEVEL-.5 else int(np.clip(round(value), MIN_LEVEL, SILENT_LEVEL-1))


def _peak(r, c):
    """Index of the largest r in c-1..c+1 (inside r)."""
    a = max(c-1, 0)
    return a+int(np.argmax(r[a:c+2]))


def pitch(window, prev_f0=0.0):
    """(f0 Hz, normalised autocorrelation) of a 40-ms window. The shortest strong lag is the period;
    with prev_f0 > 0 (previous subframe voiced) the x2 / /2 candidate closest to it wins if nearly as strong."""
    x = window-window.mean()
    n = len(x)
    energy = float(np.dot(x, x))
    if energy <= 0:
        return 0.0, 0.0
    lo, hi = int(RATE/F0_MAX), int(RATE/F0_MIN)
    lags = np.arange(lo, hi+1)
    ac = np.array([np.dot(x[:n-k], x[k:]) for k in lags])
    r = ac/energy*n/(n-lags)                           # unbiased: long lags not penalised by the overlap
    nl = len(r)
    # The shortest-lag local peak within 85 % of the strongest: a periodic voice also peaks at 2x, 3x, 5x... its
    # period, and a high voice (e.g. 440 Hz) can peak strongest at 5x its period.
    top = float(r.max())
    best = int(np.argmax(r))
    for k in range(nl):
        if r[k] >= .85*top and (k == 0 or r[k] >= r[k-1]) and (k == nl-1 or r[k] >= r[k+1]):
            best = k
            break
    if prev_f0 > 0:
        candidates = [best]
        for mult in (2.0, 0.5):
            c = int(round((best+lo)*mult))-lo
            if 0 <= c < nl:
                candidates.append(_peak(r, c))
        floor = OCTAVE_KEEP*r[best]
        chosen, distance = best, np.inf
        for c in candidates:
            d = abs(np.log2(RATE/(c+lo)/prev_f0))
            if r[c] >= floor and d < distance:
                chosen, distance = c, d
        best = chosen
    k = best
    shift = 0.0
    if 0 < k < nl-1:                                    # parabolic refinement of the lag
        a, b, c = r[k-1], r[k], r[k+1]
        den = a-2*b+c
        shift = .5*(a-c)/den if den else 0.0
    return RATE/(k+lo+shift), float(r[k])


class Encoder:
    """Streaming: encode(640 samples at 8 kHz, int16 scale) -> 36 bytes. Keeps one subframe of history."""

    def __init__(self, m=None):
        self.m = m or model()
        self.window = np.hanning(2*SUB)
        hz = np.arange(NFFT//2+1)*(RATE/NFFT)
        e = self.m.edges
        self.band_bins = [(hz >= lo) & (hz < hi) for lo, hi in zip(e[:-1], e[1:])]
        q = self.m.unpack(self.m.quiet_payload)
        self.quiet = ([int(i) for i in q["idx"]], [bool(v) for v in q["voiced"]],
                      [(int(a), int(r), int(c)) for a, r, c in zip(q["A"], q["R"], q["Q"])])
        self.reset()

    def reset(self):
        self.history = np.zeros(SUB)
        self.prev_f0 = 0.0                                # f0 of the previous subframe if it was voiced
        self.prev_cell = -1                               # flat table index of the previous subframe's codeword
        self.last = None                                  # parameters of the last packet (idx, level, voiced, cells)

    def analyse(self, pcm):
        pcm = np.asarray(pcm, np.float64).reshape(-1)
        if len(pcm) != PACKET or not np.isfinite(pcm).all():
            raise ValueError("RALCWI encoder needs 640 finite samples at 8 kHz")
        idx, level, voiced, cells = [], [], [], []
        joined = np.concatenate((self.history, pcm))
        for s in range(4):
            sub = joined[SUB+s*SUB:SUB+(s+1)*SUB]
            win = joined[s*SUB:s*SUB+2*SUB]
            rms = np.sqrt(np.mean(sub**2))/32768
            lv = level_value(20*np.log10(rms) if rms > 0 else -200.0)
            level.append(lv)
            if lv == SILENT_LEVEL:                       # the radio's own silent subframe
                idx.append(self.quiet[0][s])
                voiced.append(bool(self.quiet[1][s]))
                a, r, q = self.quiet[2][s]
                if s == 1:
                    q = (q & ~4) | (cells[0][2] & 4)
                cells.append((a, r, q))
                self.prev_f0 = 0.0
                continue
            f0, r = pitch(win, self.prev_f0)
            v = r >= VOICING_THRESHOLD and F0_MIN <= f0 <= F0_MAX
            idx.append(f0_to_idx(f0) if v else 0)
            voiced.append(bool(v))
            self.prev_f0 = f0 if v else 0.0
            cells.append(self.timbre(win, None if s != 1 else (cells[0][2] >> 2) & 1))
        self.history = pcm[-SUB:].copy()
        self.last = (idx, level, voiced, cells)
        return idx, level, voiced, cells

    def timbre(self, win, q2=None):
        m = self.m
        spec = np.abs(np.fft.rfft(win*self.window, NFFT))**2
        power = np.array([spec[b].sum() for b in self.band_bins])
        db = 10*np.log10(power/np.diff(m.edges)+1e-12)
        db = np.maximum(db, db.max()-TIMBRE_RANGE_DB)
        target = (db-m.density)[m.band_mask]
        target = target-target.mean()
        score = m.cell_norm-2*m.cells@target             # |target - cell|^2 minus a constant
        if self.prev_cell >= 0:
            p = self.prev_cell
            score = score+TIMBRE_CONTINUITY*(m.cell_norm-2*m.cells@m.cells[p]+m.cell_norm[p])
        if q2 is not None:
            score = np.where(m.q2_mask[q2], score, np.inf)
        best = int(np.argmin(score))
        self.prev_cell = best
        a, r, q = np.unravel_index(best, m.shape)
        return int(a), int(r), int(q)

    def encode(self, pcm):
        idx, level, voiced, cells = self.analyse(pcm)
        if all(lv == SILENT_LEVEL for lv in level):
            return self.m.quiet_payload
        return self.m.pack(idx, level, voiced, cells)
