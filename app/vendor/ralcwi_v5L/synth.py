# Copyright (C) 2026 RALCWI test codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""RALCWI test synthesis (試験合成): 36-byte payloads -> 8 kHz int16, one packet of look-ahead.

Not a RALCWI speech decoder. Renders the research state: 7-bit pitch and 5-bit level per 20-ms subframe,
voicing bits, and a timbre looked up from the bench-measured per-harmonic table (the radio's own output
through a speaker and microphone). Harmonics with fixed random phases and band-limited phase jitter above
1 kHz; consonant noise shaped by the same table; invalid or lost packets repeat the previous valid packet
for up to CONCEAL_PACKETS packets. Random numbers come from ralcwi.rng so the C port (ralcwi.fast) gives
the same audio. Moved from the STD-T98 receiver (app/core/audio/ralcwi_synth.py, 2026-11-01 state).
"""
import numpy as np

from .model import PACKET, RATE, SUB, idx_to_f0, model
from .rng import Rng
import sys as _sys

CONCEAL_PACKETS = 6
DESPIKE_STEPS = 12.            # pitch index steps (28.4 cents each) from the median of 5 voiced subframes
# Wired DJ-DP10 whisper calibration, 2026-11-05: +14.4dB on the unvoiced component.
# Selected on Zundamon; Shikoku Metan is a separate character check.
NOISE_DB = -0.6
APER_START_HZ, APER_DEPTH, APER_POINT_S = 1000., 2., 1/120.   # jitter points every ~8 ms (about 60 Hz wide)
ENV_SMOOTH = 640               # 80-ms Hann on the timbre track
GAIN_SMOOTH = 80               # 10-ms Hann on level and noise gain
HARMONIC_NORM = 0.1781         # research/ralcwi/calibrate_app_synth.py, 2026-11-01
OUTPUT_GAIN = 0.1926           # speech of the 4 calibration calls: -16 to -26 dBFS
HARMONICS = int((RATE/2-200)/50)+1                            # down to 50 Hz pitch
NOISE_LEN = PACKET+GAIN_SMOOTH


def _hann(n):
    k = np.hanning(n)
    return k/k.sum()


def _subframe_weights(width):
    """Weights (640 samples x 12 subframes) equal to a 'same' Hann convolution of a subframe-constant track
    over [previous, current, next] packet, read back over the current packet."""
    k = _hann(width)
    cols = []
    for s in range(12):
        ind = np.zeros(3*PACKET)
        ind[s*SUB:(s+1)*SUB] = 1
        cols.append(np.convolve(ind, k, mode="same")[PACKET:2*PACKET])
    return np.stack(cols, 1)


_mod = _sys.modules[__name__]      # HARMONIC_NORM / OUTPUT_GAIN read at render time (calibration overrides them)
ENV_WEIGHTS = _subframe_weights(ENV_SMOOTH)
GAIN_WEIGHTS = _subframe_weights(GAIN_SMOOTH)


class CallSynth:
    """One call. feed() a payload (or None for a frame known to be lost) with the number of frames
    lost just before it; returns the int16 audio ready so far (multiples of 640 samples at 8 kHz).
    background_db (dBFS, 0 = off) adds a steady floor shaped like the radio-output recordings."""

    def __init__(self, seed=0, background_db=0.0, m=None):
        self.m = m or model()
        self.nb = self.m.nb
        self.background_db = float(background_db)
        self.pending = []
        self.prev = self.m.silent()
        self.last_valid = None
        self.lost_run = 0
        self.voiced_history = []            # pitch index of the last two processed voiced subframes
        self.phase = 0.
        self.last_f0 = 120.
        self.rng = Rng(seed)
        self.harmonics = np.arange(1, HARMONICS+1)
        self.offsets = self.rng.uniform(-np.pi, np.pi, HARMONICS)
        self.jitter_points = self.rng.normal((HARMONICS, 2))
        self.jitter_pos = 0.
        self.noise_tail = np.zeros(GAIN_SMOOTH)
        self.background_tail = np.zeros(GAIN_SMOOTH)
        self.stats = {"packets": 0, "valid": 0, "concealed": 0, "lost": 0, "voiced_subframes": 0}
        self._harm_sq, self._harm_n = 0., 0  # rms of the unscaled harmonic sum (research calibrate_app_synth.py)

    # ---- input --------------------------------------------------------------------------------
    def feed(self, payload, missed=0):
        for _ in range(max(0, int(missed))):
            self._append(None)
        self._append(payload)
        out = []
        while len(self.pending) >= 2:
            out.append(self._render(self.pending.pop(0), self.pending[0]))
        return np.concatenate(out) if out else np.zeros(0, np.int16)

    def finish(self):
        out = []
        while self.pending:
            cur = self.pending.pop(0)
            out.append(self._render(cur, self.pending[0] if self.pending else None))
        return np.concatenate(out) if out else np.zeros(0, np.int16)

    def _append(self, payload):
        slot = None
        if payload is not None:
            self.stats["packets"] += 1
            slot = self.m.analyse(payload)
            if slot.valid:
                self.stats["valid"] += 1
                self.last_valid, self.lost_run = slot, 0
        else:
            self.stats["lost"] += 1
        if slot is None or not slot.valid:
            self.lost_run += 1
            if self.last_valid is not None and self.lost_run <= CONCEAL_PACKETS:
                slot = self.last_valid.copy()
                self.stats["concealed"] += 1
            elif slot is None:
                slot = self.m.silent()
        self.pending.append(slot)

    # ---- synthesis -----------------------------------------------------------------------------
    def _despike(self, cur, nxt):
        """A voiced subframe more than DESPIKE_STEPS from the median of itself, the two processed voiced
        subframes before it and the next two voiced ones is set to that median."""
        ahead = [v for s in ([cur]+([nxt] if nxt is not None else [])) for v, ok in zip(s.idx, s.voiced()) if ok]
        k = 0
        for j in range(4):
            if not cur.voiced()[j]:
                continue
            window = self.voiced_history[-2:]+ahead[k:k+3]
            med = float(np.median(window))
            if abs(cur.idx[j]-med) > DESPIKE_STEPS:
                cur.idx[j] = med
            self.voiced_history = (self.voiced_history+[cur.idx[j]])[-2:]
            k += 1
            self.stats["voiced_subframes"] += 1

    def _render(self, cur, nxt):
        self._despike(cur, nxt)
        win = [self.prev, cur, nxt if nxt is not None else self.m.silent()]
        f0 = np.zeros(3*PACKET)
        env_sub = np.concatenate([s.env for s in win])                  # 12 subframes x bands
        gains = [s.gains() for s in win]
        gain_sub = np.concatenate([g for g, _ in gains]); noise_sub = np.concatenate([n for _, n in gains])
        for p, s in enumerate(win):
            for j in np.flatnonzero(s.voiced()):
                a = p*PACKET+j*SUB
                f0[a:a+SUB] = idx_to_f0(s.idx[j])
        f0 = _interpolate_pitch(f0)[PACKET:2*PACKET]
        env = ENV_WEIGHTS@env_sub
        gain, noise_gain = GAIN_WEIGHTS@gain_sub, GAIN_WEIGHTS@noise_sub
        filled = f0.copy()
        for i in range(PACKET):           # hold the last pitch through unvoiced/silent samples
            if filled[i] > 0:
                self.last_f0 = filled[i]
            else:
                filled[i] = self.last_f0
        phase = self.phase+2*np.pi*np.cumsum(filled)/RATE
        self.phase = float(phase[-1] % (2*np.pi))
        harm = self._harmonics(filled, phase, env)
        self._harm_sq += float(harm@harm); self._harm_n += PACKET
        x = harm*gain/_mod.HARMONIC_NORM
        x += self._noise(cur)*noise_gain*10**(NOISE_DB/20)
        self.prev = cur
        y = x*_mod.OUTPUT_GAIN
        if self.background_db:
            y += self._background()*10**(self.background_db/20)
        knee = 10**(-1/20)
        over = np.abs(y) > knee*.8
        y[over] = np.sign(y[over])*(knee*.8+knee*.2*np.tanh((np.abs(y[over])-knee*.8)/(knee*.2)))
        return np.clip(np.round(y*32767), -32768, 32767).astype(np.int16)

    def _harmonics(self, filled, phase, env):
        jitter = self._jitter()                                          # all rows: same RNG use every packet
        count = min(HARMONICS, int((RATE/2-200)/max(float(filled.min()), 1.))+1)   # audible ones only
        lc = self.m.log_centres
        h = self.harmonics[:count, None]
        fh = h*filled[None]                                              # harmonics x samples
        lf = np.clip(np.log2(np.maximum(fh, 1.)), lc[0], lc[-1])
        j = np.clip(np.searchsorted(lc, lf)-1, 0, self.nb-2)
        w = (lf-lc[j])/(lc[j+1]-lc[j])
        rows = np.arange(PACKET)[None]
        db = env[rows, j]*(1-w)+env[rows, j+1]*w
        db -= 12*np.maximum(0, np.log2(300/np.maximum(fh, 1.)))+12*np.maximum(0, np.log2(np.maximum(fh, 1.)/3400))
        amp = np.where(fh < RATE/2-200, 10**(db/20), 0.)
        depth = APER_DEPTH*np.clip((fh-APER_START_HZ)/(4000-APER_START_HZ), 0, None)
        return (amp*np.sin(h*phase[None]+self.offsets[:count, None]+depth*jitter[:count])).sum(0)

    def _jitter(self):
        """Band-limited phase jitter per harmonic: cosine interpolation between independent random points
        (one every ~8 ms, about 60 Hz wide), continuous across packets, unit variance."""
        step = APER_POINT_S*RATE
        pos = self.jitter_pos+np.arange(PACKET)/step
        need = int(np.floor(pos[-1]))+2
        if self.jitter_points.shape[1] < need:
            extra = self.rng.normal((HARMONICS, need-self.jitter_points.shape[1]))
            self.jitter_points = np.hstack([self.jitter_points, extra])
        i = np.floor(pos).astype(int)
        w = (1-np.cos(np.pi*(pos-i)))/2
        out = self.jitter_points[:, i]*(1-w)+self.jitter_points[:, i+1]*w
        nxt = self.jitter_pos+PACKET/step
        drop = int(np.floor(nxt))
        self.jitter_points, self.jitter_pos = self.jitter_points[:, drop:], nxt-drop
        return out/np.sqrt(.75)        # cosine interpolation of unit points has variance 0.75

    def _noise(self, slot):
        """Consonant noise shaped by the slot's table envelope, 10-ms crossfade into the next packet."""
        out, self.noise_tail = _shaped_block(self.rng, slot.noise_env, self.m.log_centres, self.noise_tail)
        return out

    def _background(self):
        """Steady background floor (unit rms) with the shape measured on the radio-output recordings."""
        out, self.background_tail = _shaped_block(self.rng, self.m.floor_shape, self.m.log_centres,
                                                  self.background_tail, rolloff=False)
        return out


def _shaped_block(rng, env_db, log_centres, tail, rolloff=True):
    """80 ms (+10-ms crossfade) of unit-rms noise shaped by a band envelope; returns (block, new tail)."""
    n = NOISE_LEN
    spec = np.fft.rfft(rng.normal(n))
    hz = np.fft.rfftfreq(n, 1/RATE)
    db = np.interp(np.log2(np.maximum(hz, 1.)), log_centres, env_db)
    if rolloff:
        db -= 12*np.maximum(0, np.log2(300/np.maximum(hz, 1.)))+6*np.maximum(0, np.log2(np.maximum(hz, 1.)/3400))
    block = np.fft.irfft(spec*10**(db/20), n)
    block /= np.std(block)+1e-12
    ramp = np.linspace(0, 1, GAIN_SMOOTH)
    block[:GAIN_SMOOTH] *= ramp
    block[-GAIN_SMOOTH:] *= ramp[::-1]
    out = block[:PACKET].copy()
    out[:GAIN_SMOOTH] += tail
    return out, block[PACKET:]


def _interpolate_pitch(f0):
    """Linear log-f0 between subframe centres inside voiced runs; run edges hold their subframe value."""
    voiced = f0 > 0
    if not voiced.any():
        return f0
    edges = np.flatnonzero(np.diff(np.r_[0, voiced.astype(int), 0]))
    out = f0.copy()
    for a, b in zip(edges[::2], edges[1::2]):
        anchors = np.arange(a+SUB//2, b, SUB)
        if len(anchors) < 2:
            continue
        xp = np.r_[a, anchors, b-1]
        out[a:b] = np.exp(np.interp(np.arange(a, b), xp, np.log(np.r_[f0[a], f0[anchors], f0[b-1]])))
    return out
